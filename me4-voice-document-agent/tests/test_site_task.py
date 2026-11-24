"""Site tasks end to end against offline doubles: no real GitHub, provider or network is touched."""

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

from github_doubles import TOKEN, FakeGitHub  # noqa: E402
from me4_voice import github as gh, jobs, site_task  # noqa: E402

DOUBLE = Path(__file__).resolve().parent / "github_doubles.py"
CHROME = Path(os.environ.get("ME4_TEST_CHROMIUM", "/home/ej/ai231/me4-voice-document-agent/scratch/voice-browser/"
              "browsers/chromium_headless_shell-1248/chrome-headless-shell-linux64/chrome-headless-shell"))
INDEX = ('<!doctype html><html lang="en"><head><title>Tide clock</title><link rel="stylesheet" href="style.css">'
         '</head><body><h1>Tide clock</h1><p id="t"></p><script>document.getElementById("t").textContent = '
         '"High tide 06:40";</script></body></html>')
FILES = [{"path": "index.html", "content": INDEX}, {"path": "style.css", "content": "body{font-family:sans-serif}"}]


class Generator:
    def __init__(self, *outputs):
        self.outputs, self.calls = list(outputs), []

    def __call__(self, goal, existing=None, failures=None):
        self.calls.append({"goal": goal, "existing": existing, "failures": failures})
        files = self.outputs.pop(0) if self.outputs else FILES
        return {"summary": "A one-page tide clock.", "files": site_task.checked_files(files), "model_ms": 1.0,
                "usage": {"cost": 0.001}}


class SiteTaskTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = str(Path(self.tmp.name) / "jobs.sqlite")
        jobs.initialize(self.db)
        self.fake = FakeGitHub()
        self.addCleanup(self.fake.close)
        self.env = patch.dict(os.environ, {"ME4_GITHUB_TOKEN": TOKEN, "ME4_GITHUB_API": self.fake.url,
                                           "ME4_GITHUB_MCP_COMMAND": "",
                                           "ME4_TASK_WORKSPACES": str(Path(self.tmp.name) / "work")})
        self.env.start()
        self.addCleanup(self.env.stop)

    def run_worker(self, handler):
        jobs.Worker(self.db, handlers={site_task.KIND: handler}).serve(once=True)

    def submit(self, **request):
        return jobs.submit_task(self.db, site_task.KIND, {"goal": "Make a tide clock page", "repository": "tide-clock",
                                                          "publish": True} | request)

    def approve(self, job_id):
        job = jobs.get(self.db, job_id)
        self.assertEqual(job["status"], "awaiting_approval")
        return jobs.decide(self.db, job_id, job["approval"]["id"], True)

    def assert_secret_free(self):
        for path in Path(self.tmp.name).rglob("*"):
            if path.is_file():
                self.assertNotIn(TOKEN.encode(), path.read_bytes(), path.name)

    def test_publish_through_mcp_after_approval_with_verified_postconditions(self):
        os.environ["ME4_GITHUB_MCP_COMMAND"] = f"{sys.executable} {DOUBLE}"
        handler = site_task.Handler(generator=Generator(), chromium=str(CHROME) if CHROME.exists() else None,
                                    poll_s=0, polls=4)
        self.fake.pending_builds = 2
        job_id = self.submit()
        self.run_worker(handler)
        job = jobs.get(self.db, job_id)
        self.assertEqual(job["status"], "awaiting_approval")
        self.assertEqual(job["approval"]["plan"]["actions"], [
            "Create public repository swift-test/tide-clock", "Commit 2 file(s) to the default branch",
            "Turn on GitHub Pages from the default branch root"])
        self.assertEqual(self.fake.writes(), [], "nothing is written before approval")
        self.assertTrue(job["result"] is None and [s["step"] for s in job["steps"]] == ["generate", "test", "plan"])

        self.approve(job_id)
        self.run_worker(handler)
        job = jobs.get(self.db, job_id, events=True)
        self.assertEqual(job["status"], "completed", job["error"])
        result = job["result"]
        self.assertEqual(result["url"], f"{self.fake.url}/site/swift-test/tide-clock/")
        self.assertIn("mcp:create_repository", result["receipts"]["calls"])
        self.assertIn("mcp:push_files", result["receipts"]["calls"])
        self.assertEqual((result["receipts"]["repository"]["backend"], result["receipts"]["push"]["backend"]),
                         ("mcp", "mcp"))
        self.assertFalse(self.fake.repos["swift-test/tide-clock"]["private"])
        self.assertEqual(sorted(self.fake.files_at("swift-test/tide-clock")), ["README.md", "index.html", "style.css"])
        self.assertEqual(result["tests"]["browser"], CHROME.exists())
        self.assertNotIn("files", result, "contents stay out of job views")
        self.assertEqual([s["step"] for s in job["steps"]],
                         ["generate", "test", "plan", "approval", "repository", "push", "pages", "verify"])
        public = [entry for entry in self.fake.log if entry[1].startswith("/site/")]
        self.assertTrue(public and not any(entry[3] for entry in public), "the live page is fetched anonymously")
        self.assertIn("approval_used", [e["event"] for e in job["events"]])
        self.assert_secret_free()

    def test_rest_fallback_retries_read_back_instead_of_repeating_writes(self):
        handler = site_task.Handler(generator=Generator(), poll_s=0, polls=2)
        self.fake.faults = {("POST", "/user/repos"): 1, ("PATCH", r"/repos/.*/git/refs/heads/main"): 1}
        job_id = self.submit()
        self.run_worker(handler)
        self.approve(job_id)
        self.run_worker(handler)
        job = jobs.get(self.db, job_id)
        self.assertEqual((job["status"], job["error"]["code"], job["error"]["step"]),
                         ("failed", "github_http_502", "repository"))
        self.assertTrue(job["error"]["retryable"])
        for expected_step in ("push", None):
            jobs.retry(self.db, job_id)
            self.run_worker(handler)
            job = jobs.get(self.db, job_id)
            if expected_step:
                self.assertEqual((job["status"], job["error"]["step"]), ("failed", expected_step))
        self.assertEqual(job["status"], "completed", job["error"])
        receipts = job["result"]["receipts"]
        self.assertFalse(receipts["repository"]["created"], "the retry found the repository instead of re-creating")
        self.assertTrue(receipts["push"]["already_current"], "the retry found the commit instead of re-pushing")
        writes = self.fake.writes()
        self.assertEqual(sum(w == ("POST", "/user/repos") for w in writes), 1)
        self.assertEqual(sum(w[0] == "POST" and w[1].endswith("/git/commits") for w in writes), 1)
        self.assertNotIn("mcp", " ".join(receipts["calls"]))

        # The same site again: everything reads back as current, so no write happens and no approval of writes
        # that would not occur is requested beyond the commit check.
        again = self.submit()
        self.run_worker(handler)
        self.assertEqual(jobs.get(self.db, again)["approval"]["plan"]["actions"], ["Commit 2 file(s) to the default branch"])
        self.approve(again)
        before = len(self.fake.writes())
        self.run_worker(handler)
        self.assertEqual(jobs.get(self.db, again)["status"], "completed")
        self.assertEqual(len(self.fake.writes()), before)
        self.assert_secret_free()

    def test_restart_mid_push_recovers_by_readback(self):
        class DiesAfterPush(gh.GitHub):
            def push_files(self, *args):
                super().push_files(*args)
                raise SystemExit("worker killed")

        handler = site_task.Handler(generator=Generator(), poll_s=0, polls=2,
                                    github=lambda: DiesAfterPush(TOKEN))
        job_id = self.submit()
        self.run_worker(handler)
        self.approve(job_id)
        with self.assertRaises(SystemExit):
            self.run_worker(handler)
        jobs.recover(self.db)
        job = jobs.get(self.db, job_id)
        self.assertEqual((job["status"], job["reason"]), ("interrupted", "push_outcome_unknown"))
        jobs.retry(self.db, job_id)
        self.run_worker(site_task.Handler(generator=Generator(), poll_s=0, polls=2))
        job = jobs.get(self.db, job_id)
        self.assertEqual(job["status"], "completed", job["error"])
        self.assertTrue(job["result"]["receipts"]["push"]["already_current"])
        self.assertEqual(sum(w[0] == "POST" and w[1].endswith("/git/commits") for w in self.fake.writes()), 1)

    def test_edit_of_a_published_site_pushes_only_the_change(self):
        handler = site_task.Handler(generator=Generator(), poll_s=0, polls=2)
        first = self.submit()
        self.run_worker(handler)
        self.approve(first)
        self.run_worker(handler)
        edited = [{"path": "index.html", "content": INDEX.replace("06:40", "07:15")}, FILES[1]]
        generator = Generator(edited)
        second = self.submit(goal="Change the high tide time to 07:15", base_task=first)
        self.run_worker(site_task.Handler(generator=generator, poll_s=0, polls=2))
        self.assertEqual(generator.calls[0]["existing"], site_task.checked_files(FILES))
        self.approve(second)
        self.run_worker(site_task.Handler(generator=generator, poll_s=0, polls=2))
        job = jobs.get(self.db, second)
        self.assertEqual(job["status"], "completed", job["error"])
        self.assertEqual(job["result"]["receipts"]["push"]["changed"], ["index.html"])
        page = self.fake.blobs[self.fake.files_at("swift-test/tide-clock")["index.html"]]
        self.assertIn(b"07:15", page)

    def test_rejection_cancellation_and_refusals_write_nothing(self):
        handler = site_task.Handler(generator=Generator(), poll_s=0, polls=2)
        rejected = self.submit()
        self.run_worker(handler)
        approval = jobs.get(self.db, rejected)["approval"]
        self.assertIsNone(jobs.decide(self.db, rejected, "ap-wrong", True))
        job = jobs.decide(self.db, rejected, approval["id"], False)
        self.assertEqual((job["status"], job["error"]["code"]), ("cancelled", "approval_rejected"))
        cancelled = self.submit()
        self.run_worker(handler)
        self.assertEqual(jobs.cancel(self.db, cancelled)["status"], "cancelled")
        self.run_worker(handler)
        self.assertEqual(self.fake.writes(), [])

        # An existing repository with other visibility is never changed.
        self.fake.route("POST", "/user/repos", None, {"name": "private-one", "private": True, "auto_init": True})
        mismatch = self.submit(repository="private-one")
        self.run_worker(handler)
        self.approve(mismatch)
        self.run_worker(handler)
        job = jobs.get(self.db, mismatch)
        self.assertEqual((job["error"]["code"], job["error"]["retryable"]), ("repository_visibility_mismatch", False))
        self.assertEqual(self.fake.writes(), [])

        # A path outside the workspace is refused before anything is written to disk.
        escape = self.submit()
        self.run_worker(site_task.Handler(generator=lambda *a: {"summary": "", "files": site_task.checked_files(
            [{"path": "../escape.html", "content": "x"}])}))
        job = jobs.get(self.db, escape)
        self.assertEqual((job["status"], job["error"]["code"], job["error"]["retryable"]),
                         ("failed", "artifact_path_refused", False))
        self.assertFalse((Path(self.tmp.name) / "escape.html").exists())

    def test_failed_checks_get_one_repair_and_unconfigured_publishing_is_truthful(self):
        broken = [{"path": "index.html", "content": '<html><body><img src="missing.png"></body></html>'}]
        generator = Generator(broken, FILES)
        os.environ.pop("ME4_GITHUB_TOKEN")
        os.environ["ME4_GITHUB_ENV_FILE"] = str(Path(self.tmp.name) / "absent.env")
        job_id = self.submit()
        self.run_worker(site_task.Handler(generator=generator, poll_s=0, polls=2))
        job = jobs.get(self.db, job_id)
        self.assertEqual([s["step"] for s in job["steps"]], ["generate", "test", "repair", "retest"])
        self.assertEqual(generator.calls[1]["failures"],
                         ["index.html has no <title>.", "index.html links to missing file missing.png"])
        self.assertEqual((job["status"], job["error"]["code"]), ("failed", "github_not_configured"))
        local = jobs.submit_task(self.db, site_task.KIND, {"goal": "Make a tide clock page"})
        self.run_worker(site_task.Handler(generator=Generator(), poll_s=0, polls=2))
        job = jobs.get(self.db, local)
        self.assertEqual(job["status"], "completed")
        self.assertEqual([a["url"] for a in job["result"]["artifacts"]],
                         [f"/api/jobs/{local}/files/index.html", f"/api/jobs/{local}/files/style.css"])

    @unittest.skipUnless(CHROME.exists(), "headless Chromium not available")
    def test_browser_check_reports_page_errors_without_network(self):
        files = site_task.checked_files([{"path": "index.html", "content": (
            "<!doctype html><title>x</title><body><script>missingFunction();</script></body>")}])
        report = site_task.run_tests("st-0123456789abcdef", files, str(CHROME))
        self.assertTrue(report["browser"])
        self.assertEqual(report["failures"], ["Page error: Uncaught ReferenceError: missingFunction is not defined"])
        self.assertTrue(site_task.run_tests("st-0123456789abcdee", site_task.checked_files(FILES), str(CHROME))["passed"])

    def test_credential_file_must_be_private_and_is_redacted(self):
        path = Path(self.tmp.name) / "github.local.env"
        path.write_text(f"ME4_GITHUB_TOKEN={TOKEN}\n")
        path.chmod(0o644)
        with self.assertRaises(gh.GitHubError) as caught:
            gh.read_token({}, path)
        self.assertEqual(caught.exception.code, "github_credential_unsafe")
        path.chmod(0o600)
        self.assertEqual(gh.read_token({}, path), TOKEN)
        client = gh.GitHub(TOKEN, api=self.fake.url, mcp_command="")
        self.assertNotIn(TOKEN, repr(client))
        self.assertEqual(client.redact(f"failed with {TOKEN} and ghp_{'a' * 30}"), "failed with [redacted] and [redacted]")


if __name__ == "__main__":
    unittest.main()


try:
    from aiohttp.test_utils import TestClient, TestServer
    from me4_voice import agent, voice_server
except ImportError:  # aiohttp is in requirements-voice.txt
    voice_server = None


@unittest.skipIf(voice_server is None, "voice requirements not installed")
class SiteTaskAgentTests(unittest.IsolatedAsyncioTestCase):
    """The shared agent starts site tasks; the API approves, previews and lists tools without secrets."""

    async def asyncSetUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.fake = FakeGitHub()
        self.addCleanup(self.fake.close)
        self.enterContext(patch.dict(os.environ, {"ME4_GITHUB_TOKEN": TOKEN, "ME4_GITHUB_API": self.fake.url,
                                                  "ME4_GITHUB_MCP_COMMAND": "",
                                                  "ME4_TASK_WORKSPACES": str(Path(self.tmp) / "work")}))
        docs = Path(self.tmp) / "docs"
        docs.mkdir()
        (docs / "notes.md").write_text("# Notes\n\nNothing about websites.\n")
        self.db = Path(self.tmp) / "documents.sqlite"
        from contextlib import closing
        import sqlite3
        from me4_voice.index import ingest
        with closing(sqlite3.connect(self.db)) as connection:
            ingest(connection, docs)
        self.jobs_db = str(Path(self.tmp) / "jobs.sqlite")
        self.routes = []
        self.enterContext(patch.object(agent, "web_available", return_value=False))
        self.enterContext(patch.object(agent.openrouter, "request_completion", side_effect=self.router))
        self.client = TestClient(TestServer(voice_server.build_app(self.db, jobs_db=self.jobs_db)))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)
        self.conversation = "ab" * 16

    def router(self, prompt, content, name, schema):
        body = json.loads(content)
        self.routes.append(body)
        reply = self.replies.pop(0)
        return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(
            {"route": "task", "answer": "", "document_query": "", "web_clause": 0} | reply)}}]}, 5.0

    async def turn(self, question):
        response = await self.client.post("/api/turn", json={"question": question, "conversation_id": self.conversation})
        self.assertEqual(response.status, 200)
        return await response.json()

    async def test_agent_starts_edits_and_publishes_site_tasks_through_the_api(self):
        self.replies = [{"task_goal": "A one-page tide clock", "task_publish": False, "task_edit": False}]
        first = await self.turn("Make me a tide clock web page")
        self.assertEqual((first["route"], first["status"], first["task"]["kind"]), ("task", "answered", "site_task"))
        self.assertIn(first["task"]["id"], first["answer"])
        handler = site_task.Handler(generator=Generator(), poll_s=0, polls=2)
        jobs.Worker(self.jobs_db, handlers={site_task.KIND: handler}).serve(once=True)
        job = await (await self.client.get(f"/api/jobs/{first['task']['id']}")).json()
        self.assertEqual((job["status"], job["request"]["publish"]), ("completed", False))

        preview = await self.client.get(job["result"]["artifacts"][0]["url"])
        self.assertEqual(preview.status, 200)
        self.assertIn("sandbox allow-scripts", preview.headers["Content-Security-Policy"])
        self.assertIn("Tide clock", await preview.text())
        self.assertEqual((await self.client.get(f"/api/jobs/{job['id']}/files/../jobs.sqlite")).status, 404)

        # "Change it and publish it": an edit of this conversation's site, published after approval.
        self.replies = [{"task_goal": "Change the high tide time to 07:15", "task_publish": True, "task_edit": True}]
        second = await self.turn("Change the time to 07:15 and put it on GitHub Pages")
        self.assertIn("approval", second["answer"])
        self.assertEqual(self.routes[-1]["recent_turns"][-1]["user"], "Make me a tide clock web page")
        edited = Generator([{"path": "index.html", "content": INDEX.replace("06:40", "07:15")}, FILES[1]])
        handler = site_task.Handler(generator=edited, poll_s=0, polls=2)
        jobs.Worker(self.jobs_db, handlers={site_task.KIND: handler}).serve(once=True)
        self.assertEqual(edited.calls[0]["existing"], site_task.checked_files(FILES))
        job = await (await self.client.get(f"/api/jobs/{second['task']['id']}")).json()
        self.assertEqual((job["status"], job["request"]["base_task"]), ("awaiting_approval", first["task"]["id"]))
        bad = await self.client.post(f"/api/jobs/{job['id']}/approval", json={"approval_id": "ap-x", "approve": True})
        self.assertEqual(bad.status, 409)
        ok = await self.client.post(f"/api/jobs/{job['id']}/approval",
                                    json={"approval_id": job["approval"]["id"], "approve": True})
        self.assertEqual((await ok.json())["status"], "queued")
        jobs.Worker(self.jobs_db, handlers={site_task.KIND: handler}).serve(once=True)
        job = await (await self.client.get(f"/api/jobs/{job['id']}")).json()
        self.assertEqual(job["status"], "completed", job["error"])
        self.assertIn(b"07:15", self.fake.blobs[self.fake.files_at("swift-test/swift-a-one-page-tide")["index.html"]])

        tools = await (await self.client.get("/api/tools")).text()
        status = await (await self.client.get("/api/status")).text()
        jobs_list = await (await self.client.get("/api/jobs")).text()
        for text in (tools, status, jobs_list):
            self.assertNotIn(TOKEN, text)
        self.assertTrue(json.loads(tools)["github"]["configured"])

    async def test_edit_without_an_earlier_site_and_no_worker_are_reported_truthfully(self):
        self.replies = [{"task_goal": "Make the title bigger", "task_publish": False, "task_edit": True}]
        result = await self.turn("Make the title bigger")
        self.assertEqual((result["status"], result["reason"]), ("abstained", "task_refused"))
        self.assertIn("couldn't find a finished site", result["answer"])
        self.assertEqual(agent.start_task({"goal": "x", "publish": False, "edit": False}, None)["reason"],
                         "tasks_unavailable")
