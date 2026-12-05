"""GitHub tasks: one instruction, a validated plan, authorization from the user's own words, and verified writes
(offline: a loopback GitHub REST double and a scripted planner; no model and no network)."""

import json
import os
from pathlib import Path
import tempfile
import unittest

from unittest.mock import patch

from aiohttp.test_utils import TestClient, TestServer

from github_doubles import TOKEN, FakeGitHub
from me4_voice import agent, github_task, jobs, mcp_reads, research, site_task, voice_server
from test_agent_loop import Script, call


class Planner:
    """Returns the given operations (arguments as JSON text, as the model does) and records what it was shown."""

    def __init__(self, *operations, summary="Do what was asked."):
        self.operations, self.summary, self.seen = list(operations), summary, []

    def __call__(self, request, facts):
        self.seen.append(facts)
        return {"summary": self.summary, "operations": [
            {"op": op, "repository": repo, "arguments": json.dumps(args)} for op, repo, args in self.operations]}


class GitHubTaskTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.tmp.name) / "jobs.sqlite")
        jobs.initialize(self.db)
        self.fake = FakeGitHub()
        self.env = {"ME4_GITHUB_TOKEN": TOKEN, "ME4_GITHUB_API": self.fake.url, "ME4_GITHUB_MCP_COMMAND": "",
                    "ME4_GITHUB_ENV_FILE": str(Path(self.tmp.name) / "none.env")}
        self.saved = {k: os.environ.get(k) for k in self.env}
        os.environ.update(self.env)

    def tearDown(self):
        for key, value in self.saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self.fake.close()
        self.tmp.cleanup()

    def submit(self, instruction, origin="typed", context=()):
        return jobs.submit_task(self.db, github_task.KIND, {"instruction": instruction, "origin": origin,
                                                            "context_repositories": list(context)})

    def run_worker(self, planner):
        handler = github_task.Handler(planner=planner, poll_s=0)
        jobs.Worker(self.db, handlers={github_task.KIND: handler}).serve(once=True)
        return jobs.get(self.db, self.job_id)

    def start(self, instruction, planner, **kwargs):
        self.job_id = self.submit(instruction, **kwargs)
        return self.run_worker(planner)

    def test_one_typed_instruction_creates_commits_and_opens_an_issue_without_asking_again(self):
        readme = "# Demo notes\n\nA small notes app.\n"
        job = self.start("Create a public GitHub repository called demo-notes with a README describing it, then open "
                         "an issue titled Add tests", Planner(
                             ("create_repository", "demo-notes", {"name": "demo-notes", "private": False,
                                                                  "description": "Notes"}),
                             ("write_files", "demo-notes", {"branch": "", "message": "Add README",
                                                            "files": [{"path": "README.md", "content": readme}]}),
                             ("create_issue", "demo-notes", {"title": "Add tests", "body": "Cover the parser."})))
        self.assertEqual(job["status"], "completed", job["error"])
        repo = self.fake.repos["swift-test/demo-notes"]
        self.assertFalse(repo["private"])
        self.assertEqual(self.fake.blobs[self.fake.files_at("swift-test/demo-notes")["README.md"]].decode(), readme)
        self.assertEqual([i["title"] for i in repo["issues"]], ["Add tests"])
        result = job["result"]
        self.assertEqual([r["op"] for r in result["receipts"]], ["create_repository", "write_files", "create_issue"])
        self.assertIn("https://github.example/swift-test/demo-notes", result["answer"])
        self.assertIn("authorized_by_instruction", [e["event"] for e in jobs.get(self.db, self.job_id, True)["events"]])

    def test_a_spoken_instruction_waits_for_one_approval_and_writes_nothing_before_it(self):
        planner = Planner(("create_repository", "voice-demo", {"name": "voice-demo", "private": True}))
        job = self.start("Create a private repository called voice-demo", planner, origin="voice")
        self.assertEqual(job["status"], "awaiting_approval")
        self.assertEqual(self.fake.writes(), [])
        self.assertEqual(job["approval"]["plan"]["actions"], ["Create private repository swift-test/voice-demo"])
        jobs.decide(self.db, self.job_id, job["approval"]["id"], True)
        job = self.run_worker(planner)
        self.assertEqual(job["status"], "completed", job["error"])
        self.assertTrue(self.fake.repos["swift-test/voice-demo"]["private"])
        self.assertEqual(len(planner.seen), 1, "the approved plan is reused, not re-planned")

    def test_one_approval_binds_public_research_branch_path_and_bytes(self):
        instruction = ("Research cloud computing news this week and publish a Markdown report to a new public "
                       "GitHub repository named example-weekly on branch briefs- as reports/week.md. Ask me for approval.")
        planner = Planner()
        sources = [{"url": f"https://news.example/{i}", "quote": f"Release {i} shipped.",
                    "published_date": "2026-12-04"} for i in range(3)]
        with patch.object(research, "gather", return_value={"evidence": [], "usage": {"credits": 1}}) as gather, \
                patch.object(research, "select", return_value=(
                    {"status": "answered", "sources": sources}, 1, None)) as select:
            job = self.start(instruction, planner, origin="voice")
            self.assertEqual(job["status"], "awaiting_approval", job["error"])
            self.assertEqual(self.fake.writes(), [])
            destination = job["approval"]["plan"]["destination"]
            self.assertEqual((destination["repository"], destination["branch"], destination["private"]),
                             ("swift-test/example-weekly", "briefs-", False))
            jobs.decide(self.db, self.job_id, job["approval"]["id"], True)
            job = self.run_worker(planner)
            self.assertEqual(job["status"], "completed", job["error"])
            gather.assert_called_once()
            select.assert_called_once()
        self.assertEqual(planner.seen, [])
        file = job["result"]["receipts"][0]["files"][0]
        self.assertEqual(file["path"], "reports/week.md")
        self.assertNotIn(file["path"], self.fake.files_at("swift-test/example-weekly"))
        branch = self.fake.files_at("swift-test/example-weekly", "briefs-")
        content = self.fake.blobs[branch[file["path"]]].decode()
        self.assertTrue(all(row["url"] in content and row["quote"] in content for row in sources))

    def test_research_publication_reconciles_creation_after_502(self):
        instruction = ("Research cloud computing updates and publish a Markdown report to a new public "
                       "GitHub repository named interrupted-research on branch notes as week.md.")
        planner = Planner()
        self.fake.faults["POST", r"/user/repos"] = 1
        result = {"status": "answered", "sources": [{"url": "https://example.org/notice", "quote": "A release shipped."}]}
        with patch.object(research, "gather", return_value={"evidence": [], "usage": {}}) as gather, \
                patch.object(research, "select", return_value=(result, 1, None)) as select:
            job = self.start(instruction, planner)
            self.assertEqual(job["status"], "failed", job)
            self.assertNotIn("week.md", self.fake.files_at("swift-test/interrupted-research"))
            jobs.retry(self.db, self.job_id)
            job = self.run_worker(planner)
            self.assertEqual(job["status"], "completed", job["error"])
            gather.assert_called_once()
            select.assert_called_once()
        self.assertEqual(sum(method == "POST" and path == "/user/repos"
                             for method, path, *_ in self.fake.log), 1)

    def test_branch_receipt_reports_an_existing_branch_without_claiming_creation(self):
        self.fake.add_repo("swift-test/app")
        job = self.start("Create branch main in repository app.",
                         Planner(("create_branch", "app", {"branch": "main", "from_branch": ""})))
        self.assertEqual(job["status"], "completed", job["error"])
        receipt = job["result"]["receipts"][0]
        self.assertFalse(receipt["created"])
        self.assertIn("Verified existing branch main", job["result"]["answer"])
        self.assertEqual(self.fake.writes(), [])

    def test_ambiguous_publication_fails_without_writes(self):
        with self.assertRaisesRegex(ValueError, "one repository"):
            self.submit("Research computing news and publish a report to repository alpha or repository beta.")
        job = self.start("Publish a report to GitHub", Planner(summary="Which repository?"))
        self.assertEqual((job["status"], job["error"]["code"]), ("failed", "publication_unresolved"))
        self.assertEqual(self.fake.writes(), [])

    def test_pages_configuration_needs_explicit_intent_and_verifies_only_settings(self):
        self.fake.add_repo("swift-test/site")
        planner = Planner(("enable_pages", "site", {"branch": "main"}))
        refused = self.start("Show me the GitHub Pages settings for swift-test/site", planner)
        self.assertEqual((refused["status"], refused["error"]["code"]), ("failed", "plan_refused"))
        self.assertEqual(self.fake.writes(), [])

        pending = self.start("Turn on GitHub Pages for swift-test/site from main", planner, origin="voice")
        self.assertEqual(pending["status"], "awaiting_approval")
        self.assertEqual(pending["approval"]["plan"]["actions"],
                         ["Turn on GitHub Pages for swift-test/site from the root of main"])
        self.assertEqual(self.fake.writes(), [])
        jobs.decide(self.db, self.job_id, pending["approval"]["id"], True)
        done = self.run_worker(planner)
        self.assertEqual(done["status"], "completed", done["error"])
        self.assertEqual(done["result"]["receipts"][0]["publication_status"], "configuration_verified")
        self.assertFalse(any(entry[1].startswith("/site/") for entry in self.fake.log))

    def test_operations_outside_the_named_scope_or_without_their_verb_change_nothing(self):
        self.fake.add_repo("swift-test/site")
        self.fake.add_repo("swift-test/private-notes")
        self.fake.add_repo("octo/lib")
        cases = [
            ("Open an issue in site about the footer", ("create_issue", "private-notes", {"title": "x", "body": ""}),
             "not a repository the instruction names"),
            ("Tidy up the site repository", ("merge_pull_request", "site", {"number": 1, "method": "merge"}),
             "does not ask to merge"),
            ("Tidy up the site repository", ("delete_repository", "site", {"confirm_name": "site"}),
             "does not ask to delete"),
            ("Update the README in octo/lib", ("write_files", "octo/lib", {"branch": "", "message": "m", "files": [
                {"path": "README.md", "content": "hi"}]}), "belongs to another account"),
            ("Add a config file to site", ("write_files", "site", {"branch": "", "message": "m", "files": [
                {"path": "config.txt", "content": "token " + TOKEN}]}), "contains a credential"),
            ("Add a file to site", ("write_files", "site", {"branch": "", "message": "m", "files": [
                {"path": ".github/workflows/x.yml", "content": "on: push"}]}), "outside what the instruction asks"),
            ("Close issue 3 in site", ("close_issue", "site", {"number": 0}), "number from the facts"),
        ]
        for instruction, operation, reason in cases:
            with self.subTest(instruction=instruction, op=operation[0]):
                job = self.start(instruction, Planner(operation))
                self.assertEqual((job["status"], job["error"]["code"]), ("failed", "plan_refused"))
                self.assertIn(reason, job["error"]["message"])
                self.assertFalse(job["error"]["retryable"])
        self.assertEqual(self.fake.writes(), [])

    def test_explicit_verbs_allow_merge_close_release_and_settings_on_named_repositories(self):
        repo = self.fake.add_repo("swift-test/site")
        repo["issues"].append({"number": 1, "title": "Footer typo", "state": "open",
                               "html_url": "https://github.example/swift-test/site/issues/1"})
        repo["pulls"].append({"number": 2, "title": "Fix footer", "state": "open", "merged": False,
                              "head": {"ref": "fix", "owner": "swift-test"}, "base": {"ref": "main"},
                              "html_url": "https://github.example/swift-test/site/pull/2"})
        planner = Planner(("merge_pull_request", "site", {"number": 2, "method": "squash"}),
                          ("close_issue", "site", {"number": 1}),
                          ("create_release", "site", {"tag": "v1.0.0", "name": "First", "body": "Ready."}),
                          ("update_repository", "site", {"description": "Swift's site", "topics": ["demo", "swift"]}))
        job = self.start("In site, merge PR 2, close issue 1, publish release v1.0.0 and set the description and "
                         "topics", planner)
        self.assertEqual(job["status"], "completed", job["error"])
        self.assertTrue(repo["pulls"][0]["merged"])
        self.assertEqual(repo["issues"][0]["state"], "closed")
        self.assertEqual([r["tag_name"] for r in repo["releases"]], ["v1.0.0"])
        self.assertEqual((repo["description"], repo["topics"]), ("Swift's site", ["demo", "swift"]))
        facts = planner.seen[0]["repositories"]["swift-test/site"]
        self.assertEqual((facts["open_issues"][0]["number"], facts["open_pull_requests"][0]["number"]), (1, 2))

    def test_a_follow_up_renames_the_conversation_s_repository_and_survives_an_unknown_outcome(self):
        self.fake.add_repo("swift-test/demo-notes")
        self.fake.faults = {("PATCH", "/repos/swift-test/demo-notes"): 1}  # applied, then a 502
        planner = Planner(("update_repository", "swift-test/demo-notes", {"new_name": "notes-app"}))
        job = self.start("Rename it to notes-app", planner, context=["swift-test/demo-notes"])
        self.assertEqual(job["status"], "failed")
        self.assertIn("swift-test/notes-app", self.fake.repos, "the rename was applied before the error")
        jobs.retry(self.db, self.job_id)
        job = self.run_worker(planner)
        self.assertEqual(job["status"], "completed", job["error"])
        self.assertEqual(job["result"]["receipts"][0]["full_name"], "swift-test/notes-app")
        self.assertEqual([m for m, p in self.fake.writes()].count("PATCH"), 1, "the retry read back, no second rename")

    def test_a_rename_never_takes_over_another_repository_with_the_new_name(self):
        self.fake.add_repo("swift-test/old")
        self.fake.add_repo("swift-test/taken")
        job = self.start("Rename old to taken", Planner(("update_repository", "old", {"new_name": "taken"})))
        self.assertEqual((job["status"], job["error"]["code"]), ("failed", "name_taken"))

    def test_an_issue_is_not_duplicated_when_a_retry_follows_an_unknown_outcome(self):
        self.fake.add_repo("swift-test/site")
        self.fake.faults = {("POST", "/repos/swift-test/site/issues"): 1}
        planner = Planner(("create_issue", "site", {"title": "Broken link", "body": "On the home page."}))
        job = self.start("Open an issue in site called Broken link", planner)
        self.assertEqual(job["status"], "failed")
        jobs.retry(self.db, self.job_id)
        job = self.run_worker(planner)
        self.assertEqual(job["status"], "completed", job["error"])
        self.assertEqual(len(self.fake.repos["swift-test/site"]["issues"]), 1)

    def test_generated_binary_is_durable_after_an_unknown_ref_update(self):
        import base64
        import hashlib

        self.fake.add_repo("swift-test/site")
        self.fake.faults = {("PATCH", "/repos/swift-test/site/git/refs/heads/main"): 1}
        data = b"PK\x03\x04\x00\xff"
        planner = Planner(("write_files", "site", {"files": [
            {"path": "out/results.xlsx", "content": github_task.DATASET_SLOTS["xlsx"]},
            {"path": "out/results.csv", "content": github_task.DATASET_SLOTS["csv"]}]}))
        with patch.object(github_task, "computed_dataset", return_value={
                "csv": "Value\n3\n", "xlsx": base64.b64encode(data).decode(), "rows": 1,
                "columns": ["Value"], "notes": []}) as compute:
            job = self.start("Export the dataset as CSV and XLSX and commit to the site repository", planner)
            self.assertEqual(job["status"], "failed", job)
            jobs.retry(self.db, self.job_id)
            job = self.run_worker(planner)
            self.assertEqual(compute.call_count, 1)
        self.assertEqual(job["status"], "completed", job.get("error"))
        self.assertEqual(len(planner.seen), 1)
        receipt = job["result"]["receipts"][0]
        self.assertEqual(receipt["changed"], [])
        self.assertEqual(receipt["files"][0]["sha256"], hashlib.sha256(data).hexdigest())
        self.assertEqual(self.fake.blobs[self.fake.files_at("swift-test/site")["out/results.xlsx"]], data)

    def test_organization_content_write_requires_explicit_scope_and_push_permission(self):
        repo = self.fake.add_repo("octo/lib")
        operation = ("write_files", "octo/lib", {"files": [{"path": "docs/notes.md", "content": "Synthetic."}]})
        denied = self.start("Commit docs/notes.md to octo/lib", Planner(operation))
        self.assertEqual(denied["error"]["code"], "plan_refused")
        repo["permissions"] = {"push": True}
        read_intent = self.start("Show the contents of docs/notes.md in octo/lib", Planner(operation))
        self.assertEqual(read_intent["error"]["code"], "plan_refused")
        permitted = self.start("Commit docs/notes.md to octo/lib", Planner(operation))
        self.assertEqual(permitted["status"], "completed", permitted.get("error"))

    def test_deleting_always_waits_for_approval_and_must_name_the_exact_repository(self):
        self.fake.add_repo("swift-test/scratch-demo")
        job = self.start("Delete scratch-demo", Planner(("delete_repository", "scratch-demo",
                                                         {"confirm_name": "other"})))
        self.assertIn("exact repository", job["error"]["message"])
        planner = Planner(("delete_repository", "scratch-demo", {"confirm_name": "scratch-demo"}))
        job = self.start("Delete the disposable repository scratch-demo", planner)
        self.assertEqual(job["status"], "awaiting_approval", "typed, but a deletion still asks once")
        self.assertIn("swift-test/scratch-demo", self.fake.repos)
        jobs.decide(self.db, self.job_id, job["approval"]["id"], True)
        job = self.run_worker(planner)
        self.assertEqual(job["status"], "completed", job["error"])
        self.assertNotIn("swift-test/scratch-demo", self.fake.repos)

    def test_stale_issue_and_release_are_rejected_before_deletion_approval(self):
        self.fake.add_repo("swift-test/scratch-demo")
        delete = ("delete_repository", "scratch-demo", {"confirm_name": "scratch-demo"})
        stale = [("create_issue", "scratch-demo", {"title": "Old work"}),
                 ("create_release", "scratch-demo", {"tag": "v2.2.2"})]
        for operation in stale:
            with self.subTest(operation=operation[0]):
                job = self.start("Delete scratch-demo", Planner(operation, delete),
                                 context=["swift-test/scratch-demo"])
                self.assertEqual(job["error"]["code"], "plan_refused")
                self.assertIn("current instruction does not authorize", job["error"]["message"])
                self.assertNotIn("awaiting_approval", [e["event"] for e in jobs.get(self.db, self.job_id, True)["events"]])
        job = self.start('Open an issue in scratch-demo titled "Publish release v2.2.2"', Planner(*stale))
        self.assertEqual(job["error"]["code"], "plan_refused")
        self.assertEqual(self.fake.writes(), [])

    def test_issues_comments_and_forks_reach_a_named_public_repository_of_another_owner(self):
        upstream = self.fake.add_repo("octo/lib")
        upstream["issues"].append({"number": 4, "title": "Docs", "state": "open",
                                   "html_url": "https://github.example/octo/lib/issues/4"})
        job = self.start("Fork octo/lib, then comment on issue 4 in octo/lib that the docs link is fixed", Planner(
            ("fork_repository", "octo/lib", {}), ("comment", "octo/lib", {"number": 4, "body": "Docs link fixed."})))
        self.assertEqual(job["status"], "completed", job["error"])
        self.assertTrue(self.fake.repos["swift-test/lib"]["fork"])
        self.assertEqual([c["body"] for c in upstream["comments"][4]], ["Docs link fixed."])

    def test_branch_pull_request_and_workflow_run_are_read_back(self):
        self.fake.add_repo("swift-test/app")
        planner = Planner(("create_branch", "app", {"branch": "docs", "from_branch": ""}),
                          ("write_files", "app", {"branch": "docs", "message": "Docs", "files": [
                              {"path": "docs/USAGE.md", "content": "Run it.\n"}]}),
                          ("create_pull_request", "app", {"head": "docs", "base": "", "title": "Add usage docs",
                                                          "body": ""}),
                          ("run_workflow", "app", {"workflow": "ci.yml", "ref": "docs"}))
        job = self.start("In app, add usage docs on a docs branch, open a pull request and run the ci workflow",
                         planner)
        self.assertEqual(job["status"], "completed", job["error"])
        repo = self.fake.repos["swift-test/app"]
        self.assertIn("docs", repo["refs"])
        self.assertEqual(repo["pulls"][0]["title"], "Add usage docs")
        self.assertEqual(job["result"]["receipts"][3]["run_status"], "queued")

    def test_an_ambiguous_instruction_asks_instead_of_acting(self):
        job = self.start("Sort out my GitHub", Planner(summary="Which repository, and what should change?"))
        self.assertEqual((job["status"], job["result"]["status"]), ("completed", "clarify"))
        self.assertEqual(self.fake.writes(), [])

    def test_no_credential_fails_clearly_without_planning(self):
        os.environ["ME4_GITHUB_TOKEN"] = ""
        planner = Planner()
        job = self.start("Create a public repository called x", planner)
        self.assertEqual(job["error"]["code"], "github_not_configured")
        self.assertEqual(planner.seen, [])

    def test_the_token_never_reaches_the_task_record(self):
        self.fake.add_repo("swift-test/site")
        self.start("Open an issue in site called Hello", Planner(("create_issue", "site", {"title": "Hello",
                                                                                          "body": ""})))
        self.assertNotIn(TOKEN.encode(), Path(self.db).read_bytes())


OFFICIAL_MCP = os.environ.get("ME4_TEST_GITHUB_MCP", "")


@unittest.skipUnless(OFFICIAL_MCP and Path(OFFICIAL_MCP).exists(), "the official github-mcp-server binary is not available")
class OfficialServerGitHubTaskTests(GitHubTaskTests):
    """The same tasks with writes through the official github-mcp-server (v2.1.0) where it has the tool."""

    def setUp(self):
        super().setUp()
        os.environ["ME4_GITHUB_MCP_COMMAND"] = f"{OFFICIAL_MCP} stdio"

    def test_writes_use_the_official_tools_and_are_read_back_over_rest(self):
        repo = self.fake.add_repo("swift-test/app")
        repo["issues"].append({"number": 1, "title": "Docs", "state": "open",
                               "html_url": "https://github.example/swift-test/app/issues/1"})
        job = self.start("In app, create a docs branch, open an issue called Usage, comment on issue 1 and open a "
                         "pull request from docs", Planner(
                             ("create_branch", "app", {"branch": "docs", "from_branch": "main"}),
                             ("create_issue", "app", {"title": "Usage", "body": "Explain usage."}),
                             ("comment", "app", {"number": 1, "body": "Working on it."}),
                             ("create_pull_request", "app", {"head": "docs", "base": "main", "title": "Docs",
                                                             "body": ""})))
        self.assertEqual(job["status"], "completed", job["error"])
        calls = job["result"]["calls"]
        for tool in ("create_branch", "issue_write", "add_issue_comment", "create_pull_request"):
            self.assertIn(f"mcp:{tool}", calls)
        self.assertIn("docs", repo["refs"])
        self.assertEqual([i["title"] for i in repo["issues"]], ["Docs", "Usage"])


ROUTE = {"route": "agent", "answer": "", "document_query": "", "web_clause": 0, "task_goal": "", "task_publish": False,
         "task_edit": False, "action": "", "action_value": "", "task_op": "", "task_ref": "", "task_repository": ""}
DASHBOARD_TOKEN = "d" * 40


class GitHubTaskApiTests(unittest.IsolatedAsyncioTestCase):
    """Typed turns through /api/turn: the agent's tool hands the user's own words to a durable GitHub task."""

    async def asyncSetUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.fake = FakeGitHub()
        self.addCleanup(self.fake.close)
        self.enterContext(patch.dict(os.environ, {"ME4_GITHUB_TOKEN": TOKEN, "ME4_GITHUB_API": self.fake.url,
                                                  "ME4_GITHUB_MCP_COMMAND": "",
                                                  "ME4_TASK_WORKSPACES": str(Path(self.tmp) / "work")}))
        docs = Path(self.tmp) / "docs"
        docs.mkdir()
        (docs / "notes.md").write_text("# Notes\n\nNothing about repositories.\n")
        from contextlib import closing
        import sqlite3
        from me4_voice.index import ingest
        self.db = Path(self.tmp) / "documents.sqlite"
        with closing(sqlite3.connect(self.db)) as connection:
            ingest(connection, docs)
        self.jobs_db = str(Path(self.tmp) / "jobs.sqlite")
        self.enterContext(patch.object(agent, "web_available", return_value=False))
        self.routes = []

    async def client(self, token):
        client = TestClient(TestServer(voice_server.build_app(self.db, jobs_db=self.jobs_db, token=token)))
        await client.start_server()
        self.addAsyncCleanup(client.close)
        return client

    async def turn(self, client, question, route, script, token=None):
        router = ({"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(ROUTE | route)}}],
                   "usage": {"total_tokens": 300}}, 4.0)
        with patch.object(agent.openrouter, "request_completion", return_value=router), \
                patch.object(agent.openrouter, "request_tools", side_effect=script):
            response = await client.post("/api/turn", json={"question": question, "conversation_id": "ab" * 16},
                                         headers={"Authorization": f"Bearer {token}"} if token else {})
        self.assertEqual(response.status, 200)
        return await response.json()

    def work(self, planner):
        jobs.Worker(self.jobs_db, handlers={github_task.KIND: github_task.Handler(planner=planner, poll_s=0)}).serve(
            once=True)

    async def test_a_signed_in_typed_request_runs_and_a_follow_up_reaches_the_same_repository(self):
        client = await self.client(DASHBOARD_TOKEN)
        question = "Create a public GitHub repository called demo-notes and open an issue titled Add tests"
        script = Script([call("start_github_task", goal="Create public repo demo-notes with an issue Add tests")],
                        "Started.")
        first = await self.turn(client, question, {}, script, DASHBOARD_TOKEN)
        self.assertEqual((first["route"], first["task"]["kind"]), ("agent", github_task.KIND), first)
        self.assertNotIn("approval", first["answer"])
        job = jobs.get(self.jobs_db, first["task"]["id"])
        self.assertEqual((job["request"]["instruction"], job["request"]["origin"]), (question, "typed"))
        self.work(Planner(("create_repository", "demo-notes", {"name": "demo-notes", "private": False}),
                          ("create_issue", "demo-notes", {"title": "Add tests", "body": ""})))
        self.assertEqual(jobs.get(self.jobs_db, job["id"])["status"], "completed")

        follow = Script([call("start_github_task", goal="Rename demo-notes to notes-app")], "Started.")
        second = await self.turn(client, "Now rename it to notes-app", {}, follow, DASHBOARD_TOKEN)
        job = jobs.get(self.jobs_db, second["task"]["id"])
        self.assertEqual(job["request"]["context_repositories"], ["swift-test/demo-notes"])
        self.work(Planner(("update_repository", "swift-test/demo-notes", {"new_name": "notes-app"})))
        self.assertEqual(jobs.get(self.jobs_db, job["id"])["status"], "completed")
        self.assertIn("swift-test/notes-app", self.fake.repos)

    async def test_without_a_dashboard_token_the_same_request_waits_for_approval(self):
        client = await self.client(None)
        script = Script([call("start_github_task", goal="Create public repo demo-notes")], "Started.")
        result = await self.turn(client, "Create a public GitHub repository called demo-notes", {}, script)
        self.assertIn("approval", result["answer"])
        self.work(Planner(("create_repository", "demo-notes", {"name": "demo-notes", "private": False})))
        self.assertEqual(jobs.get(self.jobs_db, result["task"]["id"])["status"], "awaiting_approval")
        self.assertEqual(self.fake.writes(), [])

    async def test_typed_site_publishing_is_authorized_only_when_the_user_asks_to_publish(self):
        client = await self.client(DASHBOARD_TOKEN)
        site = {"route": "task", "task_goal": "A tide clock page", "task_publish": True}
        asked = await self.turn(client, "Build a tide clock page and publish it on GitHub Pages", site, Script(),
                                DASHBOARD_TOKEN)
        self.assertTrue(jobs.get(self.jobs_db, asked["task"]["id"])["request"].get("authorized"))
        self.assertIn("publish it to GitHub as you asked", asked["answer"])
        # The router's flag alone (no publishing word from the user) never authorizes a write.
        unasked = await self.turn(client, "Build a tide clock page", site, Script(), DASHBOARD_TOKEN)
        request = jobs.get(self.jobs_db, unasked["task"]["id"])["request"]
        self.assertNotIn("authorized", request)
        self.assertFalse(request["publish"])


    async def test_a_new_repository_name_in_the_users_words_names_the_new_site(self):
        # Live 2026-11-29: the model put the new name in "repository", which means an existing one to change.
        client = await self.client(DASHBOARD_TOKEN)
        question = ("Create a public GitHub repository called tide-clock-x containing a page that shows the next "
                    "tide, test it and publish it with GitHub Pages")
        script = Script([call("start_site_task", goal="A page that shows the next tide", publish=True, edit=False,
                              repository="tide-clock-x")], "Started.")
        result = await self.turn(client, question, {}, script, DASHBOARD_TOKEN)
        request = jobs.get(self.jobs_db, result["task"]["id"])["request"]
        self.assertEqual(request["repository"], "tide-clock-x")
        self.assertNotIn("source_repository", request)
        self.assertTrue(request.get("authorized"))
        # Naming an existing repository to change still reads it first.
        script = Script([call("start_site_task", goal="Add a dark mode", publish=True, edit=False,
                              repository="notes-site")], "Started.")
        result = await self.turn(client, "Create a dark mode in my repository notes-site and publish it", {},
                                 script, DASHBOARD_TOKEN)
        self.assertEqual(jobs.get(self.jobs_db, result["task"]["id"])["request"]["source_repository"], "notes-site")


class TypedFollowUpAuthorizationTests(unittest.TestCase):
    """Live 2026-11-29: a typed "also show Kelvin on that page" after an authorized, published build rebuilt only
    locally, then needed two more attempts and an approval. The authorization is scoped, never blanket."""

    def setUp(self):
        self.db = str(Path(self.enterContext(tempfile.TemporaryDirectory())) / "jobs.sqlite")
        jobs.initialize(self.db)

    def base(self, **request):
        job_id = jobs.submit_task(self.db, "site_task", {"goal": "Temperature converter", "repository": "temp-x",
                                                         "visibility": "public", "publish": True,
                                                         "conversation_id": "c", **request})
        with jobs.connect(self.db) as db:
            jobs.update(db, job_id, status="completed")
        return job_id

    def follow(self, instruction, origin="typed", conversation="c"):
        task = {"goal": "Also show Kelvin", "publish": False, "edit": True, "instruction": instruction}
        return voice_server.submit_site_task(self.db, conversation, task, origin)["request"]

    def test_a_typed_change_to_the_conversations_authorized_site_keeps_publishing_it(self):
        base = self.base(authorized=True)
        request = self.follow("Also show Kelvin on that page")
        self.assertEqual((request["base_task"], request["repository"]), (base, "temp-x"))
        self.assertTrue(request["publish"] and request.get("authorized"))

    def test_spoken_local_unauthorized_or_other_conversation_changes_still_wait(self):
        self.base(authorized=True)
        self.assertNotIn("authorized", self.follow("Also show Kelvin on that page", origin="voice"))
        self.assertNotIn("authorized", self.follow("Also show Kelvin, but keep it local"))
        with self.assertRaises(ValueError):
            self.follow("Also show Kelvin on that page", conversation="other")
        self.base()  # a newer build of this conversation that was approved, not authorized by typed words
        self.assertNotIn("authorized", self.follow("Also show Kelvin on that page"))


class LateFailureFollowUpTests(unittest.TestCase):
    def test_a_site_that_failed_after_its_repository_step_is_still_the_conversations_repository(self):
        # Live 2026-11-29: Pages answered 403 after the push, so "change that page" found no site to change.
        db = str(Path(self.enterContext(tempfile.TemporaryDirectory())) / "jobs.sqlite")
        jobs.initialize(db)
        conversation = "cd" * 16

        def site(status, steps):
            job = jobs.submit_task(db, site_task.KIND, {"goal": "A converter page", "repository": "temp-page",
                                                        "conversation_id": conversation})
            with jobs.connect(db) as connection:
                connection.execute("UPDATE jobs SET status=? WHERE id=?", (status, job))
                connection.executemany("INSERT INTO job_steps (job_id, step, status) VALUES (?, ?, 'done')",
                                       [(job, step) for step in steps])
            return job

        site("failed", ["generate", "test"])  # failed before GitHub: produced nothing
        self.assertEqual(jobs.conversation_repositories(db, conversation), [])
        with self.assertRaises(ValueError):
            voice_server.submit_site_task(db, conversation, {"goal": "Add Kelvin", "publish": False, "edit": True})
        site("failed", ["generate", "test", "plan", "repository", "push"])
        self.assertEqual(jobs.conversation_repositories(db, conversation), ["temp-page"])
        job = voice_server.submit_site_task(db, conversation, {"goal": "Add Kelvin", "publish": False, "edit": True},
                                            "typed")
        self.assertEqual(job["request"]["source_repository"], "temp-page")
        self.assertNotIn("authorized", job["request"])  # no publishing words: the change waits for approval
        # "Rename it" then reaches it on the connected account, and only there.
        request = github_task.validate_request({"instruction": "Rename it to temp-page-2", "origin": "typed",
                                                "context_repositories": jobs.conversation_repositories(
                                                    db, conversation)})
        self.assertEqual(request["context_repositories"], ["temp-page"])
        plan = {"operations": [{"op": "update_repository", "repository": "swift-test/temp-page",
                                "arguments": json.dumps({"new_name": "temp-page-2"})}]}
        facts = {"account": "swift-test", "repositories": {"swift-test/temp-page": {"exists": True}}}
        self.assertEqual([o["repository"] for o in github_task.checked_plan(plan, request, "swift-test", facts)[
            "operations"]], ["swift-test/temp-page"])
        with self.assertRaises(ValueError):
            github_task.checked_plan(plan | {"operations": [plan["operations"][0] | {
                "repository": "someone-else/temp-page"}]}, request, "swift-test", facts)

class ReadSelectionTests(unittest.TestCase):
    def test_each_request_is_offered_only_the_read_groups_its_words_ask_for(self):
        self.assertEqual(mcp_reads.selected("What are my latest repositories?"),
                         set(mcp_reads.CORE) | {"get_commit", "search_commits"})
        issues = mcp_reads.selected("Which issues are open in octo/lib and why is the CI failing?")
        self.assertTrue({"search_issues", "list_issues", "issue_read", "actions_list", "get_job_logs"} <= issues)
        self.assertNotIn("search_pull_requests", issues)
        self.assertEqual(mcp_reads.selected(None), set(mcp_reads.ALLOW))


class RequestTests(unittest.TestCase):
    def test_origin_defaults_to_spoken_and_context_must_be_repository_names(self):
        request = github_task.validate_request({"instruction": "x", "origin": "admin",
                                                "context_repositories": ["a/b", "not a repo", "c/d"]})
        self.assertEqual((request["origin"], request["context_repositories"]), ("voice", ["a/b", "c/d"]))

    def test_mentions_cover_full_names_urls_and_called_names(self):
        self.assertEqual(github_task.mentioned("Fork https://github.com/octo/lib.git and create a repo called demo-x",
                                               ["me/old"]), ["octo/lib", "demo-x", "me/old"])


if __name__ == "__main__":
    unittest.main()


def test_draft_pull_request_reaches_both_the_official_tool_and_rest():
    # Overnight 2026-12-04: the authorized qualification asks for a draft pull request.
    from unittest.mock import patch as patched
    from me4_voice import github, github_task

    assert github_task.checked_arguments("create_pull_request", {"head": "q", "title": "T", "draft": True}, "")["draft"] is True
    assert github_task.checked_arguments("create_pull_request", {"head": "q", "title": "T", "draft": "yes"}, "")["draft"] is False
    client = github.GitHub.__new__(github.GitHub)
    with patched.object(github.GitHub, "write") as write:
        client.create_pull_request("o", "r", "q", "main", "T", "B", draft=True)
    (tool, mcp_args, method, path, rest_body), _ = write.call_args
    assert tool == "create_pull_request" and mcp_args["draft"] is True and rest_body["draft"] is True
