"""Offline GitHub doubles: a REST + Pages + public-site server, and (run as a script) an MCP stdio server
that exposes the official github-mcp-server tool names and performs them against GITHUB_HOST (Enterprise Server layout, like the official server)."""

import base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import re
import sys
import threading
from urllib.parse import unquote, urlsplit
import uuid

TOKEN = "ghp_" + "T3stCredentialNeverShown0123456789"


class FakeGitHub:
    def __init__(self, login="swift-test"):
        self.login = login
        self.lock = threading.Lock()
        self.blobs, self.trees, self.commits = {}, {}, {}
        self.repos, self.pages = {}, {}
        self.log = []            # (method, path, authorized)
        self.faults = {}         # (method, path regex) -> remaining count: apply, then answer 502
        self.refusals = {}       # (method, path regex) -> (status, message, x-accepted-github-permissions or None)
        self.pending_builds = 0  # builds reported as "building" before "built"
        self.pages_create_status = 201
        self.served_overrides = {}
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self.handler())
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    # ----- git objects -----
    def blob(self, data):
        from me4_voice.github import blob_sha

        sha = blob_sha(data)
        self.blobs[sha] = data
        return sha

    def commit(self, tree, parents, message):
        sha = uuid.uuid4().hex + "00000000"
        self.commits[sha] = {"tree": tree, "parents": parents, "message": message}
        return sha

    def files_at(self, repo, branch=None):
        refs = self.repos[repo]["refs"]
        head = refs.get(branch) or (branch if branch in self.commits else refs[self.repos[repo]["default_branch"]])
        return self.trees[self.commits[head]["tree"]]

    def handler(self):
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, status, value=None, raw=None, headers=()):
                body = raw if raw is not None else (b"" if value is None else json.dumps(value).encode())
                self.send_response(status)
                for name, header in headers:
                    self.send_header(name, header)
                self.send_header("Content-Type", "text/html" if raw is not None else "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def body(self):
                length = int(self.headers.get("Content-Length") or 0)
                return json.loads(self.rfile.read(length)) if length else {}

            def handle_one(self, method):
                parts = urlsplit(self.path)
                path, query = unquote(parts.path), parts.query
                path = path.removeprefix("/api/v3")  # GitHub Enterprise Server layout used by the official server
                authorized = self.headers.get("Authorization") == f"Bearer {TOKEN}"
                with fake.lock:
                    fake.log.append((method, path, authorized, self.headers.get("Authorization") is not None))
                    if path.startswith("/raw/"):
                        owner, name, *rest_path = path[len("/raw/"):].split("/")
                        sha = fake.files_at(f"{owner}/{name}").get("/".join(rest_path)) \
                            if f"{owner}/{name}" in fake.repos else None
                        return self.reply(200, raw=fake.blobs[sha]) if sha else self.reply(404, {"message": "Not Found"})
                    if path.startswith("/site/"):
                        _, _, owner, name, *rest_path = path.rstrip("/").split("/")
                        full = f"{owner}/{name}"
                        if full not in fake.repos or full not in fake.pages:
                            return self.reply(404)
                        if path in fake.served_overrides:
                            return self.reply(200, raw=fake.served_overrides[path])
                        site = fake.pages[full]["source"]
                        asset = "/".join([*([site["path"].strip("/")] if site["path"] != "/" else []),
                                          *(rest_path or ["index.html"])])
                        sha = fake.files_at(full, site["branch"]).get(asset)
                        return self.reply(200, raw=fake.blobs[sha]) if sha else self.reply(404)
                    if not authorized:
                        return self.reply(401, {"message": "Bad credentials"})
                    body = self.body() if method in {"POST", "PATCH", "PUT"} else None
                    for (fm, pattern), (code, message, needs) in fake.refusals.items():
                        if fm == method and re.fullmatch(pattern, path):  # refused before anything is applied
                            return self.reply(code, {"message": message},
                                              headers=[("X-Accepted-GitHub-Permissions", needs)] if needs else ())
                    status, value = fake.route(method, path, query, body)
                    for (fm, pattern), count in list(fake.faults.items()):
                        if count and fm == method and re.fullmatch(pattern, path):
                            fake.faults[(fm, pattern)] = count - 1
                            return self.reply(502, {"message": "upstream reset after applying"})
                return self.reply(status, value)

            def do_GET(self):
                self.handle_one("GET")

            def do_POST(self):
                self.handle_one("POST")

            def do_PATCH(self):
                self.handle_one("PATCH")

            def do_PUT(self):
                self.handle_one("PUT")

            def do_DELETE(self):
                self.handle_one("DELETE")

            def do_HEAD(self):  # the official server reads token scopes from response headers at start
                self.send_response(200)
                self.send_header("X-OAuth-Scopes", "repo")
                self.send_header("Content-Length", "0")
                self.end_headers()

        return Handler

    def route(self, method, path, query, body):
        if path == "/user" and method == "GET":
            return 200, {"login": self.login}
        if path == "/user/repos" and method == "GET":
            return 200, [self.repo_json(f) for f in self.repos if f.startswith(self.login + "/")]
        if path == "/user/repos" and method == "POST":
            full = f"{self.login}/{body['name']}"
            if full in self.repos:
                return 422, {"message": "name already exists on this account"}
            if re.search(r"[\x00-\x1f\x7f]", body.get("description") or ""):  # as GitHub (live 2026-12-02)
                return 422, {"message": "Repository creation failed.",
                             "errors": [{"message": "description control characters are not allowed"}]}
            tree = uuid.uuid4().hex
            self.trees[tree] = {"README.md": self.blob(f"# {body['name']}\n".encode())} if body.get("auto_init") else {}
            head = self.commit(tree, [], "Initial commit")
            self.add_repo(full, private=bool(body.get("private")), head=head, description=body.get("description"))
            return 201, self.repo_json(full)
        match = re.fullmatch(r"/repos/([^/]+)/([^/]+)(/.*)?", path)
        if not match:
            return 404, {"message": "Not Found"}
        full, rest = f"{match[1]}/{match[2]}", match[3] or ""
        repo = self.repos.get(full)
        if repo is None:
            return 404, {"message": "Not Found"}
        if rest == "" and method == "GET":
            return 200, self.repo_json(full)
        managed = self.manage(full, repo, method, rest, query, body)
        if managed is not None:
            return managed
        if (rest.startswith("/contents/") or rest == "/contents") and method == "GET":
            ref = re.search(r"(?:^|&)ref=([^&]+)", query or "")
            return self.contents(full, rest[len("/contents/"):].strip("/"), unquote(ref[1]) if ref else None)
        if rest.startswith("/git/trees/") and method == "GET":
            files = self.files_at(full)
            return 200, {"sha": self.commits[repo["refs"][repo["default_branch"]]]["tree"], "truncated": False,
                         "tree": [{"path": k, "mode": "100644", "type": "blob", "sha": v, "size": len(self.blobs[v])}
                                  for k, v in sorted(files.items())]}
        if rest.startswith("/git/ref/heads/") and method == "GET":
            branch = rest[len("/git/ref/heads/"):]
            if branch not in repo["refs"]:
                return 404, {"message": "Not Found"}
            return 200, self.ref_json(branch, repo["refs"][branch])
        if rest.startswith("/git/commits/") and method == "GET":
            sha = rest[len("/git/commits/"):]
            return (200, self.commit_json(sha)) if sha in self.commits else (404, {"message": "Not Found"})
        if rest.startswith("/git/blobs/") and method == "GET":
            sha = rest[len("/git/blobs/"):]
            if sha not in self.blobs:
                return 404, {"message": "Not Found"}
            return 200, {"sha": sha, "encoding": "base64", "size": len(self.blobs[sha]),
                         "content": base64.b64encode(self.blobs[sha]).decode()}
        if rest == "/git/blobs" and method == "POST":
            return 201, {"sha": self.blob(base64.b64decode(body["content"]))}
        if rest == "/git/trees" and method == "POST":
            tree = dict(self.trees[body["base_tree"]])
            for entry in body["tree"]:  # go-github sends inline content; REST clients send blob SHAs
                tree[entry["path"]] = entry.get("sha") or self.blob(entry["content"].encode())
            sha = uuid.uuid4().hex
            self.trees[sha] = tree
            return 201, {"sha": sha, "truncated": False,
                         "tree": [{"path": k, "mode": "100644", "type": "blob", "sha": v} for k, v in tree.items()]}
        if rest == "/git/commits" and method == "POST":
            if body["tree"] not in self.trees or any(p not in self.commits for p in body["parents"]):
                return 422, {"message": "Tree or parent SHA is invalid"}
            return 201, self.commit_json(self.commit(body["tree"], body["parents"], body["message"]))
        if rest.startswith("/git/refs/heads/") and method == "PATCH":
            branch = rest[len("/git/refs/heads/"):]
            if body["sha"] not in self.commits:
                return 422, {"message": "Object does not exist"}
            repo["refs"][branch] = body["sha"]
            return 200, self.ref_json(branch, body["sha"])
        if rest == "/pages" and method == "GET":
            return (200, self.pages[full]) if full in self.pages else (404, {"message": "Not Found"})
        if rest == "/pages" and method == "POST":
            if full in self.pages:
                return 409, {"message": "Pages already enabled"}
            owner, name = full.split("/")
            self.pages[full] = {"html_url": f"{self.url}/site/{owner}/{name}/", "source": body["source"],
                                "build_type": body.get("build_type", "legacy")}
            return self.pages_create_status, self.pages[full] if self.pages_create_status != 204 else None
        if rest == "/pages/builds/latest" and method == "GET":
            if full not in self.pages:
                return 404, {"message": "Not Found"}
            if self.pending_builds:
                self.pending_builds -= 1
                return 200, {"status": "building", "commit": repo["refs"][repo["default_branch"]]}
            return 200, {"status": "built", "commit": repo["refs"][repo["default_branch"]]}
        return 404, {"message": "Not Found"}

    def add_repo(self, full, *, private=False, head=None, description=None, files=None, fork=False):
        if head is None:
            tree = uuid.uuid4().hex
            self.trees[tree] = {path: self.blob(data.encode()) for path, data in (files or {"README.md": "# x\n"}).items()}
            head = self.commit(tree, [], "Initial commit")
        self.next_id = getattr(self, "next_id", 1000) + 1
        self.repos[full] = {"id": self.next_id, "private": private, "default_branch": "main", "refs": {"main": head},
                            "description": description, "homepage": None, "archived": False, "fork": fork,
                            "topics": [], "issues": [], "pulls": [], "releases": [], "comments": {}, "runs": []}
        return self.repos[full]

    def manage(self, full, repo, method, rest, query, body):
        """Repository management endpoints (branches, pulls, issues, comments, releases, settings, forks, Actions)."""
        owner, name = full.split("/")
        url = f"https://github.example/{full}"
        params = dict(p.split("=", 1) for p in query.split("&") if "=" in p) if query else {}
        number = re.fullmatch(r"/(?:issues|pulls)/(\d+)(/.*)?", rest)
        if rest.startswith("/branches/") and method == "GET":
            branch = rest[len("/branches/"):]
            return (200, {"name": branch, "commit": {"sha": repo["refs"][branch]}}) if branch in repo["refs"] else (
                404, {"message": "Branch not found"})
        if rest == "/git/refs" and method == "POST":
            branch = body["ref"].removeprefix("refs/heads/")
            if branch in repo["refs"]:
                return 422, {"message": "Reference already exists"}
            repo["refs"][branch] = body["sha"]
            return 201, self.ref_json(branch, body["sha"])
        if rest == "/pulls" and method == "GET":
            head = unquote(params.get("head", ""))
            return 200, [p for p in repo["pulls"] if p["state"] == params.get("state", "open")
                         and (not head or f"{p['head']['owner']}:{p['head']['ref']}" == head)]
        if rest == "/pulls" and method == "POST":
            head_owner, _, head = body["head"].rpartition(":")
            pull = {"number": len(repo["issues"]) + len(repo["pulls"]) + 1, "title": body["title"], "state": "open",
                    "merged": False, "head": {"ref": head, "owner": head_owner or owner}, "base": {"ref": body["base"]},
                    "html_url": f"{url}/pull/{len(repo['issues']) + len(repo['pulls']) + 1}"}
            repo["pulls"].append(pull)
            return 201, pull
        if number and rest.startswith("/pulls/"):
            pull = next((p for p in repo["pulls"] if p["number"] == int(number[1])), None)
            if pull is None:
                return 404, {"message": "Not Found"}
            if number[2] is None and method == "GET":
                return 200, pull
            if number[2] == "/merge" and method == "PUT":
                pull.update(merged=True, state="closed", merge_commit_sha=uuid.uuid4().hex)
                return 200, {"merged": True, "sha": pull["merge_commit_sha"]}
        if rest == "/issues" and method == "GET":
            state = params.get("state", "open")
            return 200, [i for i in repo["issues"] if state == "all" or i["state"] == state]
        if rest == "/issues" and method == "POST":
            n = len(repo["issues"]) + len(repo["pulls"]) + 1
            issue = {"number": n, "title": body["title"], "body": body.get("body"), "state": "open",
                     "html_url": f"{url}/issues/{n}"}
            repo["issues"].append(issue)
            return 201, issue
        if number and rest.startswith("/issues/"):
            issue = next((i for i in repo["issues"] if i["number"] == int(number[1])), None)
            if issue is None:
                return 404, {"message": "Not Found"}
            if number[2] is None and method == "GET":
                return 200, issue
            if number[2] is None and method == "PATCH":
                issue.update({k: v for k, v in body.items() if k in {"state", "title", "body"}})
                return 200, issue
            comments = repo["comments"].setdefault(issue["number"], [])
            if number[2] == "/comments" and method == "GET":
                return 200, comments
            if number[2] == "/comments" and method == "POST":
                comment = {"id": len(comments) + 1, "body": body["body"],
                           "html_url": f"{url}/issues/{issue['number']}#c{len(comments) + 1}"}
                comments.append(comment)
                return 201, comment
        if rest == "/releases" and method == "GET":
            return 200, repo["releases"]
        if rest == "/releases" and method == "POST":
            if any(r["tag_name"] == body["tag_name"] for r in repo["releases"]):
                return 422, {"message": "already_exists"}
            release = {"tag_name": body["tag_name"], "name": body.get("name"), "body": body.get("body"),
                       "target_commitish": body.get("target_commitish"),
                       "html_url": f"{url}/releases/tag/{body['tag_name']}"}
            repo["releases"].append(release)
            return 201, release
        if rest.startswith("/releases/tags/") and method == "GET":
            tag = rest[len("/releases/tags/"):]
            found = next((r for r in repo["releases"] if r["tag_name"] == tag), None)
            return (200, found) if found else (404, {"message": "Not Found"})
        if rest == "" and method == "PATCH":
            if repo["archived"]:
                return 403, {"message": "Repository was archived so is read-only."}
            for key in ("description", "homepage", "archived"):
                if key in body:
                    repo[key] = body[key]
            if body.get("name") and body["name"] != name:
                new = f"{owner}/{body['name']}"
                if new in self.repos:
                    return 422, {"message": "name already exists on this account"}
                self.repos[new] = self.repos.pop(full)
                if full in self.pages:
                    self.pages[new] = self.pages.pop(full)
                return 200, self.repo_json(new)
            return 200, self.repo_json(full)
        if rest == "" and method == "DELETE":
            del self.repos[full]
            return 204, None
        if rest == "/topics" and method == "GET":
            return 200, {"names": repo["topics"]}
        if rest == "/topics" and method == "PUT":
            repo["topics"] = list(body["names"])
            return 200, {"names": repo["topics"]}
        if rest == "/forks" and method == "POST":
            fork = f"{self.login}/{name}"
            if fork not in self.repos:
                self.add_repo(fork, head=repo["refs"]["main"], fork=True, description=repo["description"])
            return 202, self.repo_json(fork)
        if re.fullmatch(r"/actions/workflows/[^/]+/dispatches", rest) and method == "POST":
            repo["runs"].insert(0, {"id": len(repo["runs"]) + 1, "status": "queued",
                                    "html_url": f"{url}/actions/runs/{len(repo['runs']) + 1}"})
            return 204, None
        if re.fullmatch(r"/actions/workflows/[^/]+/runs", rest) and method == "GET":
            return 200, {"workflow_runs": repo["runs"]}
        return None

    def contents(self, full, path, ref=None):
        """GitHub's contents API: a file object with base64 content, or a directory listing."""
        files = self.files_at(full, ref)
        if path in files:
            sha = files[path]
            return 200, {"type": "file", "name": path.rsplit("/", 1)[-1], "path": path, "sha": sha,
                         "size": len(self.blobs[sha]), "encoding": "base64",
                         "content": base64.b64encode(self.blobs[sha]).decode(),
                         "url": f"{self.url}/c/{path}", "html_url": f"{self.url}/h/{path}",
                         "download_url": f"{self.url}/raw/{full}/{path}"}
        prefix = path + "/" if path else ""
        children = {}
        for name in files:
            if name.startswith(prefix):
                head, _, tail = name[len(prefix):].partition("/")
                children[head] = "dir" if tail else "file"
        if not children:
            return 404, {"message": "Not Found"}
        return 200, [{"type": kind, "name": head, "path": prefix + head,
                      "sha": files.get(prefix + head, "0" * 40), "size": len(self.blobs.get(files.get(prefix + head), b"")),
                      "url": f"{self.url}/c/{prefix + head}", "html_url": f"{self.url}/h/{prefix + head}",
                      "download_url": f"{self.url}/raw/{full}/{prefix + head}" if kind == "file" else None}
                     for head, kind in sorted(children.items())]

    def ref_json(self, branch, sha):
        return {"ref": f"refs/heads/{branch}", "node_id": "REF_x", "url": f"{self.url}/ref",
                "object": {"sha": sha, "type": "commit", "url": f"{self.url}/commit/{sha}"}}

    def commit_json(self, sha):
        commit = self.commits[sha]
        return {"sha": sha, "node_id": "C_x", "url": f"{self.url}/c/{sha}", "html_url": f"{self.url}/h/{sha}",
                "message": commit["message"], "tree": {"sha": commit["tree"], "url": f"{self.url}/t"},
                "parents": [{"sha": p, "url": f"{self.url}/c/{p}"} for p in commit["parents"]],
                "author": {"name": "swift", "email": "swift@example.invalid", "date": "2026-11-24T00:00:00Z"},
                "committer": {"name": "swift", "email": "swift@example.invalid", "date": "2026-11-24T00:00:00Z"}}

    def repo_json(self, full):
        repo = self.repos[full]
        return {"id": repo.get("id"), "name": full.split("/")[1], "full_name": full,
                "owner": {"login": full.split("/")[0]}, "private": repo["private"],
                "default_branch": repo["default_branch"], "html_url": f"https://github.example/{full}",
                "description": repo.get("description"), "homepage": repo.get("homepage"),
                "archived": repo.get("archived", False), "fork": repo.get("fork", False),
                "permissions": repo.get("permissions", {})}

    def writes(self):
        return [(m, p) for m, p, *_ in self.log if m != "GET"]


def serve_mcp():
    """The MCP double: official tool names and argument shapes, performed through the GitHub API."""
    from mcp.server import MCPServer

    from me4_voice.github import GitHub

    api = GitHub(os.environ["GITHUB_PERSONAL_ACCESS_TOKEN"], api=os.environ["GITHUB_HOST"] + "/api/v3", mcp_command="")
    server = MCPServer("github-mcp-server", log_level="WARNING")

    def get_me() -> str:
        return json.dumps({"login": api.me()})

    def create_repository(name: str, description: str = "", private: bool = False, autoInit: bool = False) -> str:
        api.create_repository(name, private=private, description=description)
        return json.dumps({"name": name})

    def push_files(owner: str, repo: str, branch: str, files: list[dict], message: str) -> str:
        api.push_files(owner, repo, branch, files, message)
        return json.dumps({"ref": f"refs/heads/{branch}"})

    def get_file_contents(owner: str, repo: str, path: str = "/", ref: str = "") -> str:
        return json.dumps({"sha": api.file_sha(owner, repo, path, ref or "main")})

    for function in (get_me, create_repository, push_files, get_file_contents):
        server.tool(name=function.__name__)(function)
    server.run()


if __name__ == "__main__":
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
    serve_mcp()
