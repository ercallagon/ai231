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
        self.pending_builds = 0  # builds reported as "building" before "built"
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

    def files_at(self, repo):
        head = self.repos[repo]["refs"][self.repos[repo]["default_branch"]]
        return self.trees[self.commits[head]["tree"]]

    def handler(self):
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, status, value=None, raw=None):
                body = raw if raw is not None else (b"" if value is None else json.dumps(value).encode())
                self.send_response(status)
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
                        _, _, owner, name = path.rstrip("/").split("/")[:4]
                        repo = fake.repos.get(f"{owner}/{name}")
                        if not repo or f"{owner}/{name}" not in fake.pages:
                            return self.reply(404)
                        return self.reply(200, raw=fake.blobs[fake.files_at(f"{owner}/{name}")["index.html"]])
                    if not authorized:
                        return self.reply(401, {"message": "Bad credentials"})
                    body = self.body() if method in {"POST", "PATCH", "PUT"} else None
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
        if path == "/user/repos" and method == "POST":
            full = f"{self.login}/{body['name']}"
            if full in self.repos:
                return 422, {"message": "name already exists on this account"}
            tree = uuid.uuid4().hex
            self.trees[tree] = {"README.md": self.blob(f"# {body['name']}\n".encode())} if body.get("auto_init") else {}
            head = self.commit(tree, [], "Initial commit")
            self.repos[full] = {"private": bool(body.get("private")), "default_branch": "main", "refs": {"main": head}}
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
        if (rest.startswith("/contents/") or rest == "/contents") and method == "GET":
            return self.contents(full, rest[len("/contents/"):].strip("/"))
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
            self.pages[full] = {"html_url": f"{self.url}/site/{owner}/{name}/", "source": body["source"]}
            return 201, self.pages[full]
        if rest == "/pages/builds/latest" and method == "GET":
            if full not in self.pages:
                return 404, {"message": "Not Found"}
            if self.pending_builds:
                self.pending_builds -= 1
                return 200, {"status": "building", "commit": repo["refs"][repo["default_branch"]]}
            return 200, {"status": "built", "commit": repo["refs"][repo["default_branch"]]}
        return 404, {"message": "Not Found"}

    def contents(self, full, path):
        """GitHub's contents API: a file object with base64 content, or a directory listing."""
        files = self.files_at(full)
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
        return {"full_name": full, "owner": {"login": full.split("/")[0]}, "private": repo["private"],
                "default_branch": repo["default_branch"], "html_url": f"https://github.example/{full}"}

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
