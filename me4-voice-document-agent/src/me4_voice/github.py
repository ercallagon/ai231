"""One GitHub credential, used through the official GitHub MCP server where it has the tool, else REST.

Writes (create repository, push files) prefer the official server (`github/github-mcp-server`, run as
`ME4_GITHUB_MCP_COMMAND`, e.g. ``/opt/github-mcp-server stdio``; qualified with v2.1.0, which has no Pages
tool in any toolset). The smallest REST fallback covers the
writes when no MCP command is configured, plus what that server does not offer (GitHub Pages) and every
postcondition readback. Readbacks deliberately go through REST: a write is verified on a separate path.

The token comes only from the process environment (the systemd EnvironmentFile on the Pi) or from a
private ``configs/github.local.env`` (mode 0600, owned by this user, not a symlink). It is sent only in the
Authorization header or the MCP child's environment, and redacted from every error this module raises.
"""

import asyncio
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import stat
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

TOKEN_NAMES = ("ME4_GITHUB_TOKEN",)
LOCAL_ENV = Path(__file__).resolve().parents[2] / "configs" / "github.local.env"
API = "https://api.github.com"
# Least privilege: only the official tools Swift calls (site and GitHub tasks); everything else is REST.
MCP_TOOLS = ("get_me,get_file_contents,create_repository,push_files,create_branch,create_pull_request,"
             "merge_pull_request,issue_write,add_issue_comment,fork_repository,actions_run_trigger")
OWNER_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
REPO_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$")
TOKEN_SHAPES = re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b")


class GitHubError(RuntimeError):
    """A failed GitHub operation. ``unknown`` means the write may have happened (read back first)."""

    def __init__(self, code, message, *, unknown=False, status=None, permanent=False):
        super().__init__(message)
        self.code, self.unknown, self.status, self.permanent = code, unknown, status, permanent


def one_line(text, limit=350):
    """GitHub rejects control characters in a repository description (live 2026-12-02: a site goal with a line break
    failed "description control characters are not allowed" at repository creation)."""
    return " ".join(str(text or "").split())[:limit]


def permanent_failure(status, headers, message):
    """GitHub's documented semantics: 401, 403 and 422 do not change by repeating the request (a missing token
    permission, a refused action, invalid input), except rate limits, which GitHub marks with
    x-ratelimit-remaining: 0, retry-after or a rate-limit message."""
    if status not in (401, 403, 422):
        return False
    lowered = {k.lower(): v for k, v in (headers or {}).items()}
    return not (lowered.get("x-ratelimit-remaining") == "0" or "retry-after" in lowered
                or "rate limit" in (message or "").casefold())


def read_token(environ=None, path=None):
    environ = os.environ if environ is None else environ
    for name in TOKEN_NAMES:
        if value := environ.get(name, "").strip():
            return value
    path = Path(environ.get("ME4_GITHUB_ENV_FILE") or path or LOCAL_ENV)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return None
    except OSError:
        raise GitHubError("github_credential_unsafe", "The GitHub credential file must not be a symlink.") from None
    with os.fdopen(fd) as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_size > 4096:
            raise GitHubError("github_credential_unsafe", "The GitHub credential file must be private (chmod 600).")
        for line in stream.read().splitlines():
            name, _, value = line.strip().removeprefix("export ").partition("=")
            if name.strip() in TOKEN_NAMES and value.strip():
                return value.strip().strip("\"'")
    return None


def blob_sha(content):
    """Git's blob ID, so a readback compares exactly what GitHub stored."""
    data = content.encode() if isinstance(content, str) else content
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def file_bytes(file):
    """Decode trusted generated artifacts and encode ordinary text as UTF-8."""
    if file.get("encoding") == "base64":
        return base64.b64decode(file["content"], validate=True)
    return file["content"].encode()


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def checked_pages_source(site, branch):
    """Confirm Swift is working with the intended branch-published root without changing its settings."""
    source = site.get("source")
    if (not isinstance(source, dict) or site.get("build_type") not in (None, "legacy")
            or source.get("branch") != branch or source.get("path") != "/"):
        raise GitHubError("pages_source_conflict", "GitHub Pages uses a different branch, folder or build workflow. "
                          "Swift needs the approved branch and its root for this publication.", permanent=True)
    return source


class GitHub:
    def __init__(self, token, *, api=None, mcp_command=None, timeout=20):
        if not token or len(token) > 4096:
            raise GitHubError("github_not_configured", "No GitHub credential is configured.")
        self._token = token
        self.api = (api or os.environ.get("ME4_GITHUB_API") or API).rstrip("/")
        command = os.environ.get("ME4_GITHUB_MCP_COMMAND", "") if mcp_command is None else mcp_command
        self.mcp_command = shlex.split(command) if command else []
        self.timeout = timeout
        self._mcp_tools = None
        self.calls = []  # (backend, operation): receipts and tests, never arguments

    def __repr__(self):
        return f"GitHub(api={self.api!r}, mcp={bool(self.mcp_command)})"

    @classmethod
    def from_environment(cls):
        token = read_token()
        return cls(token) if token else None

    def redact(self, text):
        text = str(text).replace(self._token, "[redacted]") if self._token else str(text)
        return TOKEN_SHAPES.sub("[redacted]", text)

    # ---------- REST ----------
    def rest(self, method, path, body=None, *, ok=(200, 201, 204), missing_ok=False):
        url = self.api + path
        data = None if body is None else json.dumps(body).encode()
        request = Request(url, data, method=method, headers={
            "Authorization": f"Bearer {self._token}", "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "swift-me4",
            **({"Content-Type": "application/json"} if data else {})})
        self.calls.append(("rest", f"{method} {re.sub(r'/contents/.*', '/contents/…', path)}"))
        headers = {}
        try:
            with build_opener(NoRedirect()).open(request, timeout=self.timeout) as response:
                status, raw = response.status, response.read()
        except HTTPError as error:
            status, raw, headers = error.code, error.read(), dict(error.headers or {})
        except (URLError, TimeoutError, OSError) as error:
            raise GitHubError("github_unreachable", self.redact(f"GitHub request failed ({type(error).__name__})."),
                              unknown=method != "GET") from None
        if status == 404 and missing_ok:
            return status, None
        if status not in ok:
            # Live 2026-11-29: "HTTP 403 for POST .../pages" was all Swift kept, and it was marked retryable. GitHub's
            # own reason and the permission it asks for are what the owner needs to fix it.
            try:
                reason = str((json.loads(raw) or {}).get("message") or "")[:160] if raw else ""
            except (ValueError, AttributeError):
                reason = ""
            needs = {k.lower(): v for k, v in headers.items()}.get("x-accepted-github-permissions", "")
            detail = "".join([f": {reason}" if reason else "", f" (needs {needs})" if needs else ""])
            raise GitHubError(f"github_http_{status}", self.redact(
                f"GitHub returned HTTP {status} for {method} {path.split('/contents/')[0]}{detail}."),
                unknown=status >= 500 and method != "GET", status=status,
                permanent=permanent_failure(status, headers, reason))
        try:
            return status, json.loads(raw) if raw else None
        except ValueError:
            raise GitHubError("github_bad_response", "GitHub returned invalid JSON.", unknown=method != "GET") from None

    # ---------- Official GitHub MCP server ----------
    def mcp_env(self):
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": os.environ.get("HOME", "/tmp"),
               "GITHUB_PERSONAL_ACCESS_TOKEN": self._token, "GITHUB_TOOLS": MCP_TOOLS}
        if self.api != API:  # GitHub Enterprise Server layout (REST under /api/v3); tests use a loopback host
            env["GITHUB_HOST"] = self.api.removesuffix("/api/v3")
        return env

    async def _mcp(self, name=None, arguments=None):
        from mcp import Client, StdioServerParameters

        params = StdioServerParameters(command=self.mcp_command[0], args=self.mcp_command[1:], env=self.mcp_env())
        async with Client(params, mode="legacy", cache=None, read_timeout_seconds=self.timeout) as client:
            if name is None:
                return [tool.name for tool in (await client.list_tools()).tools]
            reply = await client.call_tool(name, arguments, read_timeout_seconds=self.timeout)
            text = " ".join(getattr(part, "text", "") for part in reply.content)
            return reply.is_error, text

    async def _mcp_reads(self, owner, repo, ref, paths):
        """Read several files in one MCP session: {path: text or None}. The server returns file text as an
        embedded resource."""
        from mcp import Client, StdioServerParameters

        params = StdioServerParameters(command=self.mcp_command[0], args=self.mcp_command[1:], env=self.mcp_env())
        found = {}
        async with Client(params, mode="legacy", cache=None, read_timeout_seconds=self.timeout) as client:
            for path in paths:
                reply = await client.call_tool("get_file_contents", {"owner": owner, "repo": repo, "path": path,
                                                                     "ref": ref}, read_timeout_seconds=self.timeout)
                texts = [part.resource.text for part in reply.content
                         if isinstance(getattr(getattr(part, "resource", None), "text", None), str)]
                found[path] = None if reply.is_error or len(texts) != 1 else texts[0]
        return found

    def mcp_tools(self):
        """Discover the MCP server's tools once; an unavailable server means REST for everything."""
        if self._mcp_tools is None:
            if not self.mcp_command:
                self._mcp_tools = set()
            else:
                try:
                    self._mcp_tools = set(asyncio.run(asyncio.wait_for(self._mcp(), self.timeout)))
                except Exception:
                    self._mcp_tools = set()
        return self._mcp_tools

    def backend(self, tool):
        return "mcp" if tool in self.mcp_tools() else "rest"

    def mcp_call(self, name, arguments):
        self.calls.append(("mcp", name))
        try:
            failed, text = asyncio.run(asyncio.wait_for(self._mcp(name, arguments), self.timeout + 5))
        except Exception as error:
            raise GitHubError("github_mcp_unavailable", self.redact(f"GitHub MCP {name} failed "
                              f"({type(error).__name__})."), unknown=True) from None
        if failed:
            # The server reports GitHub's error, but a write may still have been applied (e.g. a 502 after
            # the change): the caller reads back before any retry.
            status = next((int(code) for code in re.findall(r"\b(401|403|422)\b", text or "")), None)
            raise GitHubError("github_mcp_tool_error", self.redact(f"GitHub MCP {name} reported: {text[:200]}"),
                              unknown=True, status=status, permanent=permanent_failure(status, {}, text))
        return text

    # ---------- Operations ----------
    def tree(self, owner, repo, ref):
        """Every file on a branch: [{path, sha, size}]. A truncated listing is refused, never silently partial."""
        _, value = self.rest("GET", f"/repos/{quote(owner)}/{quote(repo)}/git/trees/{quote(ref)}?recursive=1")
        if value.get("truncated"):
            raise GitHubError("repository_too_large", "The repository has too many files for Swift to edit.")
        return [{"path": e["path"], "sha": e["sha"], "size": e.get("size", 0)}
                for e in value.get("tree", []) if e.get("type") == "blob"]

    def read_files(self, owner, repo, ref, entries):
        """Text of the given tree entries, each verified against its git blob SHA (MCP get_file_contents, else
        the REST contents API). A file that does not read back exactly is an error, not a guess."""
        paths = [e["path"] for e in entries]
        if self.backend("get_file_contents") == "mcp":
            self.calls.append(("mcp", f"get_file_contents×{len(paths)}"))
            try:
                found = asyncio.run(asyncio.wait_for(self._mcp_reads(owner, repo, ref, paths),
                                                     self.timeout * (len(paths) + 1)))
            except Exception as error:
                raise GitHubError("github_mcp_unavailable", self.redact(
                    f"GitHub MCP get_file_contents failed ({type(error).__name__}).")) from None
        else:
            found = {}
            for path in paths:
                _, value = self.rest("GET", f"/repos/{quote(owner)}/{quote(repo)}/contents/{quote(path)}"
                                     f"?ref={quote(ref)}", missing_ok=True)
                try:
                    found[path] = base64.b64decode(value["content"]).decode() if isinstance(value, dict) else None
                except (KeyError, ValueError, UnicodeDecodeError):
                    found[path] = None
        files = []
        for entry in entries:
            text = found.get(entry["path"])
            if text is None or blob_sha(text) != entry["sha"]:
                raise GitHubError("read_unverified", f"{entry['path']} did not read back intact.")
            files.append({"path": entry["path"], "content": text})
        return files

    def me(self):
        return self.rest("GET", "/user")[1]["login"]

    def repository(self, owner, repo):
        return self.rest("GET", f"/repos/{quote(owner)}/{quote(repo)}", missing_ok=True)[1]

    def own_repositories(self):
        """Names of the account's most recently updated repositories (a request may name one bare)."""
        found = self.rest("GET", "/user/repos?affiliation=owner&sort=updated&per_page=100")[1] or []
        return [r["name"] for r in found if isinstance(r, dict) and r.get("name")]

    def create_repository(self, name, *, private, description=""):
        description = one_line(description)
        if self.backend("create_repository") == "mcp":
            self.mcp_call("create_repository", {"name": name, "description": description, "private": private,
                                                 "autoInit": True})
        else:
            self.rest("POST", "/user/repos", {"name": name, "description": description, "private": private,
                                              "auto_init": True})

    def file_sha(self, owner, repo, path, ref):
        _, value = self.rest("GET", f"/repos/{quote(owner)}/{quote(repo)}/contents/{quote(path)}?ref={quote(ref)}",
                             missing_ok=True)
        return value.get("sha") if isinstance(value, dict) else None

    def committed_bytes(self, owner, repo, path, commit):
        """Fetch the blob at an immutable commit and verify the bytes against its Git object ID."""
        sha = self.file_sha(owner, repo, path, commit)
        if not sha:
            raise GitHubError("push_unverified", f"{path} was missing from the committed tree.", unknown=True)
        _, blob = self.rest("GET", f"{self.repo_path(owner, repo)}/git/blobs/{quote(sha, safe='')}")
        try:
            data = base64.b64decode("".join(blob["content"].split()), validate=True)
            if blob["encoding"] == "base64" and blob_sha(data) == sha:
                return data
        except (ValueError, KeyError, TypeError, AttributeError):
            pass
        raise GitHubError("push_unverified", f"{path} did not read back as an intact blob.", unknown=True)

    def head(self, owner, repo, branch):
        _, value = self.rest("GET", f"/repos/{quote(owner)}/{quote(repo)}/git/ref/heads/{quote(branch)}")
        return value["object"]["sha"]

    def push_files(self, owner, repo, branch, files, message):
        if not any(f.get("encoding") for f in files) and self.backend("push_files") == "mcp":
            self.mcp_call("push_files", {"owner": owner, "repo": repo, "branch": branch, "message": message,
                                         "files": [{"path": f["path"], "content": f["content"]} for f in files]})
            return
        # REST: one commit through the Git data API (blobs, tree, commit, ref update).
        base = f"/repos/{quote(owner)}/{quote(repo)}/git"
        parent = self.head(owner, repo, branch)
        tree = self.rest("GET", f"{base}/commits/{parent}")[1]["tree"]["sha"]
        entries = []
        for f in files:
            blob = self.rest("POST", f"{base}/blobs", {"content": base64.b64encode(file_bytes(f)).decode("ascii"),
                                                       "encoding": "base64"})[1]["sha"]
            entries.append({"path": f["path"], "mode": "100644", "type": "blob", "sha": blob})
        new_tree = self.rest("POST", f"{base}/trees", {"base_tree": tree, "tree": entries})[1]["sha"]
        commit = self.rest("POST", f"{base}/commits", {"message": message, "tree": new_tree, "parents": [parent]})[1]
        self.rest("PATCH", f"{base}/refs/heads/{quote(branch)}", {"sha": commit["sha"]})

    # ---------- Repository management (GitHub tasks): the official tool when the server has it, else REST.
    # Every caller reads the result back over REST afterwards. ----------
    def write(self, tool, arguments, method, path, body=None, ok=(200, 201, 204)):
        if self.backend(tool) == "mcp":
            return self.mcp_call(tool, arguments)
        return self.rest(method, path, body, ok=ok)[1]

    def repo_path(self, owner, repo):
        return f"/repos/{quote(owner)}/{quote(repo)}"

    def branch(self, owner, repo, branch):
        return self.rest("GET", f"{self.repo_path(owner, repo)}/branches/{quote(branch)}", missing_ok=True)[1]

    def create_branch(self, owner, repo, branch, from_branch):
        sha = self.head(owner, repo, from_branch)
        self.write("create_branch", {"owner": owner, "repo": repo, "branch": branch, "from_branch": from_branch},
                   "POST", f"{self.repo_path(owner, repo)}/git/refs", {"ref": f"refs/heads/{branch}", "sha": sha})

    def pulls(self, owner, repo, head=None, state="open"):
        head = head if not head or ":" in head else f"{owner}:{head}"
        query = f"?state={state}" + (f"&head={quote(head)}" if head else "")
        return self.rest("GET", f"{self.repo_path(owner, repo)}/pulls{query}")[1] or []

    def pull(self, owner, repo, number):
        return self.rest("GET", f"{self.repo_path(owner, repo)}/pulls/{int(number)}", missing_ok=True)[1]

    def create_pull_request(self, owner, repo, head, base, title, body, draft=False):
        # Overnight 2026-12-04: the authorized qualification asked for a draft pull request (official MCP: draft).
        self.write("create_pull_request", {"owner": owner, "repo": repo, "head": head, "base": base, "title": title,
                                           "body": body, "draft": bool(draft)}, "POST",
                   f"{self.repo_path(owner, repo)}/pulls",
                   {"head": head, "base": base, "title": title, "body": body, "draft": bool(draft)})

    def merge_pull_request(self, owner, repo, number, method):
        self.write("merge_pull_request", {"owner": owner, "repo": repo, "pullNumber": int(number),
                                          "merge_method": method}, "PUT",
                   f"{self.repo_path(owner, repo)}/pulls/{int(number)}/merge", {"merge_method": method})

    def issues(self, owner, repo, state="open"):
        """Issues only (the REST list includes pull requests, which carry a pull_request key)."""
        found = self.rest("GET", f"{self.repo_path(owner, repo)}/issues?state={state}&per_page=50")[1] or []
        return [i for i in found if "pull_request" not in i]

    def issue(self, owner, repo, number):
        return self.rest("GET", f"{self.repo_path(owner, repo)}/issues/{int(number)}", missing_ok=True)[1]

    def create_issue(self, owner, repo, title, body):
        self.write("issue_write", {"method": "create", "owner": owner, "repo": repo, "title": title, "body": body},
                   "POST", f"{self.repo_path(owner, repo)}/issues", {"title": title, "body": body})

    def update_issue(self, owner, repo, number, state):
        # REST: the official issue_write update resolves the issue through GraphQL first; one PATCH is enough here.
        self.rest("PATCH", f"{self.repo_path(owner, repo)}/issues/{int(number)}", {"state": state})

    def comments(self, owner, repo, number):
        return self.rest("GET", f"{self.repo_path(owner, repo)}/issues/{int(number)}/comments?per_page=100")[1] or []

    def add_comment(self, owner, repo, number, body):
        self.write("add_issue_comment", {"owner": owner, "repo": repo, "issue_number": int(number), "body": body},
                   "POST", f"{self.repo_path(owner, repo)}/issues/{int(number)}/comments", {"body": body})

    def release(self, owner, repo, tag):
        return self.rest("GET", f"{self.repo_path(owner, repo)}/releases/tags/{quote(tag)}", missing_ok=True)[1]

    def releases(self, owner, repo):
        return self.rest("GET", f"{self.repo_path(owner, repo)}/releases?per_page=10")[1] or []

    def create_release(self, owner, repo, tag, name, body, target):
        # The official server reads releases but has no tool to create one (v2.1.0): REST.
        self.rest("POST", f"{self.repo_path(owner, repo)}/releases", {"tag_name": tag, "name": name, "body": body,
                                                                        "target_commitish": target}, ok=(201,))

    def update_repository(self, owner, repo, changes):
        """Rename, description, homepage or archive (the official server has no repository-settings tool)."""
        if "description" in changes:
            changes = changes | {"description": one_line(changes["description"])}
        return self.rest("PATCH", self.repo_path(owner, repo), changes)[1]

    def topics(self, owner, repo):
        return (self.rest("GET", f"{self.repo_path(owner, repo)}/topics")[1] or {}).get("names", [])

    def replace_topics(self, owner, repo, names):
        self.rest("PUT", f"{self.repo_path(owner, repo)}/topics", {"names": names})

    def delete_repository(self, owner, repo):
        self.rest("DELETE", self.repo_path(owner, repo), ok=(204,))

    def fork(self, owner, repo):
        self.write("fork_repository", {"owner": owner, "repo": repo}, "POST",
                   f"{self.repo_path(owner, repo)}/forks", {}, ok=(202,))

    def workflow_runs(self, owner, repo, workflow):
        path = f"{self.repo_path(owner, repo)}/actions/workflows/{quote(workflow)}/runs?per_page=5"
        return (self.rest("GET", path, missing_ok=True)[1] or {}).get("workflow_runs", [])

    def run_workflow(self, owner, repo, workflow, ref):
        self.write("actions_run_trigger", {"method": "run_workflow", "owner": owner, "repo": repo,
                                           "workflow_id": workflow, "ref": ref}, "POST",
                   f"{self.repo_path(owner, repo)}/actions/workflows/{quote(workflow)}/dispatches", {"ref": ref},
                   ok=(204,))

    def pages(self, owner, repo):
        return self.rest("GET", f"/repos/{quote(owner)}/{quote(repo)}/pages", missing_ok=True)[1]

    def enable_pages(self, owner, repo, branch):
        # ME3 observed a successful configuration with an empty acknowledgement; the caller verifies by GET.
        self.rest("POST", f"/repos/{quote(owner)}/{quote(repo)}/pages",
                  {"build_type": "legacy", "source": {"branch": branch, "path": "/"}}, ok=(201, 204, 409))

    def latest_build(self, owner, repo):
        return self.rest("GET", f"/repos/{quote(owner)}/{quote(repo)}/pages/builds/latest", missing_ok=True)[1]

    def public_fetch(self, url):
        """Fetch the published page anonymously (no credential) and return its bytes."""
        try:
            parts = urlsplit(url)
            loopback_test = self.api != API and parts.hostname in {"127.0.0.1", "localhost"}
            trusted = bool(parts.hostname and (parts.scheme == "https" or (parts.scheme == "http" and loopback_test))
                           and not (parts.username or parts.password or parts.query or parts.fragment))
        except (TypeError, ValueError):
            trusted = False
        if not trusted:
            raise GitHubError("pages_url_untrusted", "GitHub did not return a valid public Pages URL.", permanent=True)
        self.calls.append(("public", "GET pages"))
        try:
            with build_opener(NoRedirect()).open(Request(url, headers={"User-Agent": "swift-me4"}),
                                                 timeout=self.timeout) as response:
                if response.status != 200:
                    raise GitHubError("pages_not_live", f"The published page returned HTTP {response.status}.",
                                      status=response.status)
                return response.read(2 * 1024 * 1024)
        except HTTPError as error:
            raise GitHubError("pages_not_live", f"The published page returned HTTP {error.code}.",
                              status=error.code) from None
        except (URLError, TimeoutError, OSError) as error:
            raise GitHubError("pages_unreachable", f"The published page could not be fetched "
                              f"({type(error).__name__}).") from None
