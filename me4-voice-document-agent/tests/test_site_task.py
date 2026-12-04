"""Site tasks end to end against offline doubles: no real GitHub, provider or network is touched."""

from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

from github_doubles import TOKEN, FakeGitHub  # noqa: E402
from me4_voice.report import MARKER as REPORT_MARKER  # noqa: E402
from me4_voice import github as gh, jobs, site_task  # noqa: E402

DOUBLE = Path(__file__).resolve().parent / "github_doubles.py"
# Headless Chromium for browser checks: ME4_TEST_CHROMIUM, else ME4_CHROMIUM, else one on PATH; else skipped.
CHROME = Path(os.environ.get("ME4_TEST_CHROMIUM") or os.environ.get("ME4_CHROMIUM") or shutil.which("chromium")
              or shutil.which("chromium-browser") or "/nonexistent/chromium")
INDEX = ('<!doctype html><html lang="en"><head><title>Tide clock</title><link rel="stylesheet" href="style.css">'
         '</head><body><h1>Tide clock</h1><p id="t"></p><button id="next">Next tide</button><script>'
         'document.getElementById("t").textContent = "High tide 06:40";'
         'document.getElementById("next").onclick = () => { document.getElementById("t").textContent = '
         '"High tide 18:55"; };</script></body></html>')
CHECKS = [{"click": "", "expect": "#t", "contains": "06:40"}, {"click": "#next", "expect": "#t", "contains": "18:55"}]
FILES = [{"path": "index.html", "content": INDEX}, {"path": "style.css", "content": "body{font-family:sans-serif}"}]


class Generator:
    def __init__(self, *outputs, checks=None):
        self.outputs, self.calls = list(outputs), []
        self.checks = CHECKS if checks is None else checks

    def __call__(self, goal, existing=None, failures=None):
        self.calls.append({"goal": goal, "existing": existing, "failures": failures})
        files = self.outputs.pop(0) if self.outputs else FILES
        return {"summary": "A one-page tide clock.", "files": site_task.checked_files(files), "model_ms": 1.0,
                "checks": self.checks, "usage": {"cost": 0.001}}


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

    def test_default_site_identity_uses_the_topic_and_private_visibility(self):
        request = site_task.validate_request({
            "goal": "Build a simple one-page website about the Kestrel-64 relay with a blue heading."})
        self.assertEqual(request["repository"], "kestrel-64-relay-site")
        self.assertEqual(request["visibility"], "private")

    def test_evidence_audit_blocks_bad_facts_and_survives_approval_resume(self):
        exact_url = "https://www.iea.org/about/mission/history-of-the-iea?x=1&y=2#history"
        evidence = [
            {"id": "E-test", "path": "/local/originals/minutes.md", "locator": "lines 3–3",
             "quote": "The board approved a reservoir inspection on 16 November 2026."},
            {"id": "W1", "url": exact_url, "quote": "The IEA was founded in 1974."},
        ]
        checked = []

        def independent(_, payload, name, schema, **kwargs):
            self.assertEqual(name, "artifact_grounding")
            request = json.loads(payload)
            self.assertEqual(request["sources"][1]["url"], exact_url)
            self.assertEqual(request["sources"][0]["locator"], "lines 3–3")
            content = request["artifact_files"][0]["content"]
            checked.append(content)
            issues = ["The page claims completion, but the minutes only approve the inspection."] if (
                "was conducted" in content) else []
            return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps({"issues": issues})}}]}, 1

        def builder(*sentences):
            return Generator(*[[{"path": "index.html", "content": (
                "<!doctype html><html><head><title>Fact sheet</title></head>"
                f"<body><main>{sentence} The IEA was founded in 1974.</main></body></html>")}] for sentence in sentences],
                checks=[{"click": "", "expect": "main", "contains": "16 November 2026"}])

        def handler(generator):
            return site_task.Handler(generator=generator, chromium=str(CHROME) if CHROME.exists() else None,
                                     poll_s=0, polls=2)

        with patch.object(site_task.openrouter, "request_completion", side_effect=independent):
            bad_id = self.submit(evidence=evidence)
            # A generator that keeps the unsupported claim after its one revision still fails, and writes nothing.
            bad = builder(*["The inspection was conducted on 16 November 2026."] * 2)
            self.run_worker(handler(bad))
            failed = jobs.get(self.db, bad_id)
            self.assertEqual((failed["status"], failed["error"]["code"]), ("failed", "artifact_evidence_unsupported"))
            self.assertIn("only approve the inspection", bad.calls[1]["failures"][0], "the revision saw the finding")
            self.assertIsNone(jobs.stored_files(self.db, bad_id))
            self.assertFalse(self.fake.writes())
            good_id = self.submit(evidence=evidence)
            good = builder(evidence[0]["quote"])
            self.run_worker(handler(good))
            pending = jobs.get(self.db, good_id)
            self.assertEqual(pending["request"]["evidence"], evidence)
            self.assertEqual(pending["status"], "awaiting_approval")
            self.assertFalse(self.fake.writes())
            self.approve(good_id)
            self.run_worker(handler(good))
        done = jobs.get(self.db, good_id)
        self.assertEqual(done["status"], "completed", done["error"])
        self.assertTrue(done["result"]["tests"]["evidence"]["passed"])
        self.assertEqual(len(checked), 3, "two reviews of the bad page (before and after its revision), one of the "
                                          "good page: the restarted worker reused the successful audit")
        self.assertEqual(len(good.calls), 1, "generation also resumes from its checkpoint")
        [page] = jobs.stored_files(self.db, good_id)["files"]
        self.assertIn('href="' + exact_url.replace("&", "&amp;") + '"', page["content"])
        self.assertIn("minutes.md · lines 3–3", page["content"])
        self.assertNotIn("/local/originals/", page["content"])

    def test_an_unsupported_claim_gets_one_revision_judged_by_the_original_checks_and_a_new_review(self):
        """Live 2026-12-02: the page added a date and a price scope its sources did not state, and the task ended."""
        evidence = [{"id": "W1", "url": "https://example.org/prices", "quote": "The 2GB Raspberry Pi 5 costs $50."}]
        reviews = []

        def independent(_, payload, name, schema, **kwargs):
            content = json.loads(payload)["artifact_files"][0]["content"]
            reviews.append(content)
            issues = ["'current as of 1 April 2026' is not in the source."] if "1 April" in content else []
            return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps({"issues": issues})}}]}, 1

        def page(text):
            return [{"path": "index.html", "content": f"<!doctype html><html><head><title>Prices</title></head>"
                                                      f"<body><main>{text}</main></body></html>"}]
        generator = Generator(page("The 2GB Raspberry Pi 5 costs $50, current as of 1 April 2026."),
                              page("The 2GB Raspberry Pi 5 costs $50."),
                              checks=[{"click": "", "expect": "main", "contains": "$50"}])
        handler = site_task.Handler(generator=generator, chromium=str(CHROME) if CHROME.exists() else None,
                                    poll_s=0, polls=2)
        with patch.object(site_task.openrouter, "request_completion", side_effect=independent):
            job_id = self.submit(evidence=evidence, authorized=True)
            self.run_worker(handler)
        job = jobs.get(self.db, job_id)
        self.assertEqual(job["status"], "completed", job["error"])
        self.assertEqual([s["step"] for s in job["steps"]][:6], ["generate", "test", "audit_evidence", "revise_evidence",
                                                                 "retest_evidence", "reaudit_evidence"])
        self.assertIn("1 April 2026", generator.calls[1]["failures"][0])
        self.assertEqual(len(reviews), 2)
        self.assertTrue(job["result"]["tests"]["evidence"]["passed"])
        self.assertNotIn("1 April", self.fake.blobs[self.fake.files_at("swift-test/tide-clock")["index.html"]].decode())

    def test_a_multiline_goal_becomes_a_one_line_repository_description(self):
        """Live 2026-12-02: GitHub refused a description with a line break, so the repository was never created."""
        self.assertEqual(gh.one_line("Prices\nof the\tRaspberry Pi 5\r\n models"), "Prices of the Raspberry Pi 5 models")
        handler = site_task.Handler(generator=Generator(), poll_s=0, polls=2)
        job_id = self.submit(goal="A page listing\nRaspberry Pi 5 prices", authorized=True)
        self.run_worker(handler)
        self.assertEqual(jobs.get(self.db, job_id)["status"], "completed", jobs.get(self.db, job_id)["error"])
        self.assertNotIn("\n", self.fake.repos["swift-test/tide-clock"].get("description", ""))

    def submit(self, **request):
        return jobs.submit_task(self.db, site_task.KIND, {"goal": "Make a tide clock page", "repository": "tide-clock",
                                                          "publish": True, "visibility": "public"} | request)

    def approve(self, job_id):
        job = jobs.get(self.db, job_id)
        self.assertEqual(job["status"], "awaiting_approval")
        return jobs.decide(self.db, job_id, job["approval"]["id"], True)

    def assert_secret_free(self):
        for path in Path(self.tmp.name).rglob("*"):
            if path.is_file():
                self.assertNotIn(TOKEN.encode(), path.read_bytes(), path.name)

    def test_publish_through_mcp_after_approval_with_verified_postconditions(self):
        # Swift gives MCP children a minimal environment; this Python double needs to find the mcp package.
        os.environ["ME4_GITHUB_MCP_COMMAND"] = (f"/usr/bin/env PYTHONPATH={os.pathsep.join(sys.path)} "
                                                f"{sys.executable} {DOUBLE}")
        handler = site_task.Handler(generator=Generator(), chromium=str(CHROME) if CHROME.exists() else None,
                                    poll_s=0, polls=4)
        self.fake.pending_builds = 2
        self.fake.pages_create_status = 204  # ME3's empty acknowledgement still needs a GET confirmation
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
        self.assertEqual(result["receipts"]["verify"]["artifact_sha256"], {
            f["path"]: sha256(f["content"].encode()).hexdigest() for f in FILES})
        self.assertEqual([s["step"] for s in job["steps"]],
                         ["generate", "test", "plan", "approval", "repository", "push", "pages", "verify"])
        public = [entry for entry in self.fake.log if entry[1].startswith("/site/")]
        self.assertTrue(public and not any(entry[3] for entry in public), "the live page is fetched anonymously")
        self.assertIn("/site/swift-test/tide-clock/style.css", {entry[1] for entry in public})
        self.assertIn("approval_used", [e["event"] for e in job["events"]])
        self.assert_secret_free()

    def test_a_missing_token_permission_is_permanent_and_names_the_permission(self):
        """Live 2026-11-29: Pages answered 403 and Swift kept only "HTTP 403", marked retryable. GitHub's reply
        (verified by a no-op probe 2026-12-02) names the permission, and repeating the call cannot succeed."""
        self.fake.refusals[("POST", r"/repos/swift-test/tide-clock/pages")] = (
            403, "Resource not accessible by personal access token", "pages=write,administration=write")
        handler = site_task.Handler(generator=Generator(), poll_s=0, polls=2)
        job_id = self.submit(authorized=True)
        self.run_worker(handler)
        job = jobs.get(self.db, job_id)
        self.assertEqual((job["status"], job["error"]["code"], job["error"]["step"]), ("failed", "github_http_403", "pages"))
        self.assertFalse(job["error"]["retryable"])
        self.assertIn("Resource not accessible by personal access token", job["error"]["message"])
        self.assertIn("needs pages=write", job["error"]["message"])
        self.assertIn("swift-test/tide-clock", self.fake.repos, "the steps before Pages stay done and verified")
        # A rate limit with the same status stays retryable.
        self.assertFalse(gh.permanent_failure(403, {"X-RateLimit-Remaining": "0"}, "API rate limit exceeded"))
        self.assertFalse(gh.permanent_failure(403, {"Retry-After": "60"}, "secondary rate limit"))
        self.assertTrue(gh.permanent_failure(422, {}, "Validation Failed"))
        self.assertFalse(gh.permanent_failure(502, {}, "bad gateway"))
        self.assert_secret_free()

        writes_after_refusal = self.fake.writes()
        self.fake.refusals.clear()  # simulate the owner granting only Pages write
        jobs.retry(self.db, job_id)
        self.run_worker(handler)
        done = jobs.get(self.db, job_id)
        self.assertEqual(done["status"], "completed", done["error"])
        self.assertEqual(self.fake.writes()[len(writes_after_refusal):], [("POST", "/repos/swift-test/tide-clock/pages")])

    def test_a_built_commit_with_a_stale_public_stylesheet_is_not_reported_as_published(self):
        self.fake.served_overrides["/site/swift-test/tide-clock/style.css"] = b"body{color:red}"
        handler = site_task.Handler(generator=Generator(), poll_s=0, polls=2)
        job_id = self.submit(authorized=True)
        self.run_worker(handler)
        failed = jobs.get(self.db, job_id)
        self.assertEqual((failed["status"], failed["error"]["code"], failed["error"]["step"]),
                         ("failed", "pages_content_mismatch", "verify"))
        self.assertIn("style.css", failed["error"]["message"])
        self.assertIsNone(failed["result"])
        writes = self.fake.writes()
        self.fake.served_overrides.clear()
        jobs.retry(self.db, job_id)
        self.run_worker(handler)
        done = jobs.get(self.db, job_id)
        self.assertEqual(done["status"], "completed", done["error"])
        self.assertEqual(self.fake.writes(), writes, "verification retries perform no further writes")

    def test_incompatible_pages_sources_are_rejected_before_approval_or_writes(self):
        full = "swift-test/tide-clock"
        self.fake.add_repo(full)
        handler = site_task.Handler(generator=Generator(), poll_s=0, polls=2)
        for branch, path, build in (("gh-pages", "/", "legacy"), ("main", "/docs", "legacy"), ("main", "/", "workflow")):
            with self.subTest(branch=branch, path=path, build=build):
                self.fake.pages[full] = {"source": {"branch": branch, "path": path}, "build_type": build}
                job_id = self.submit()
                self.run_worker(handler)
                job = jobs.get(self.db, job_id)
                self.assertEqual(job["status"], "failed")
                self.assertEqual((job["error"]["code"], job["error"]["step"]), ("pages_source_conflict", "plan"))
                self.assertIsNone(job["approval"])
                self.assertEqual(self.fake.writes(), [])

    def test_removing_pages_while_an_edit_waits_does_not_authorize_reenabling_it(self):
        full = "swift-test/tide-clock"
        self.fake.add_repo(full)
        self.fake.pages[full] = {"source": {"branch": "main", "path": "/"}, "build_type": "legacy"}
        handler = site_task.Handler(generator=Generator(), poll_s=0, polls=2)
        job_id = self.submit()
        self.run_worker(handler)
        del self.fake.pages[full]
        self.approve(job_id)
        self.run_worker(handler)
        job = jobs.get(self.db, job_id)
        self.assertEqual((job["status"], job["error"]["code"], job["error"]["step"]),
                         ("failed", "pages_configuration_changed", "push"))
        self.assertEqual(self.fake.writes(), [])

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
        self.assertEqual(jobs.get(self.db, again)["approval"]["plan"]["actions"], ["Commit nothing: every file is already current"])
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

    def seed(self, name, files, message="seed"):
        """Someone else's commit, made directly through the REST API (not through Swift's task)."""
        if self.fake.repos.get(f"swift-test/{name}") is None:
            self.fake.route("POST", "/user/repos", None, {"name": name, "auto_init": True})
        gh.GitHub(TOKEN, api=os.environ["ME4_GITHUB_API"], mcp_command="").push_files(
            "swift-test", name, "main", files, message)

    def test_a_rebuild_can_link_to_an_existing_file_it_leaves_in_place(self):
        self.seed("existing-notes", [{"path": "notes.md", "content": "# Original notes"}])
        job_id = self.submit(goal="Build a site with a link to the existing notes",
                             source_repository="swift-test/existing-notes", publish=False)
        generator = Generator([{"path": "index.html", "content": '<a href="notes.md">Notes</a>'}])
        self.run_worker(site_task.Handler(generator=generator, poll_s=0, polls=2))
        job = jobs.get(self.db, job_id)
        self.assertEqual(job["status"], "completed", job.get("error"))
        self.assertIn("notes.md", job["result"]["kept"])

    def test_a_rebuild_never_overwrites_a_kept_report_even_when_the_model_returns_one(self):
        kept = REPORT_MARKER + "\n# Verified report\n"
        self.seed("notes-report", [{"path": "report.md", "content": kept}])
        job_id = self.submit(goal="Build a page that links to report.md", source_repository="swift-test/notes-report",
                             publish=True, authorized=True)
        generator = Generator([*FILES, {"path": "report.md", "content": "# Invented replacement"}])
        self.run_worker(site_task.Handler(generator=generator, poll_s=0, polls=2))
        job = jobs.get(self.db, job_id)
        self.assertNotIn("report.md", [f["path"] for f in generator.calls[0]["existing"] or []])
        self.assertNotIn("report.md", [m["path"] for m in job["result"]["manifest"]])
        tree = self.fake.files_at("swift-test/notes-report")
        self.assertEqual(self.fake.blobs[tree["report.md"]], kept.encode(), job["error"])

    def test_a_follow_up_correction_changes_only_the_page(self):
        kept, readme = REPORT_MARKER + "\n# Verified report\n", "# Original readme\n"
        self.seed("notes-report", [{"path": "report.md", "content": kept}, {"path": "README.md", "content": readme}])
        self.fake.repos["swift-test/notes-report"]["private"] = False
        extra = [{"path": "report.md", "content": "# Other"}, {"path": "README.md", "content": "# Rewritten"},
                 {"path": "SUMMARY.md", "content": "# Unasked"}]
        first = self.submit(goal="Build a page that links to report.md".replace("report.md", "the report"),
                            source_repository="swift-test/notes-report", publish=True, authorized=True)
        self.run_worker(site_task.Handler(generator=Generator([*FILES, *extra]), poll_s=0, polls=2))
        jobs_before = len(jobs.recent(self.db, 50))
        # As Swift queues it: the base read its repository, so its stored request names no visibility.
        follow = self.submit(goal="Correct the page wording", base_task=first, repository="notes-report",
                             publish=True, authorized=True)
        changed = [{"path": "index.html", "content": FILES[0]["content"] + "<!-- corrected -->"}, *FILES[1:], *extra]
        generator = Generator(changed)
        self.run_worker(site_task.Handler(generator=generator, poll_s=0, polls=2))
        job = jobs.get(self.db, follow)
        tree = self.fake.files_at("swift-test/notes-report")
        self.assertEqual(self.fake.blobs[tree["report.md"]], kept.encode(), job["error"])
        self.assertEqual(self.fake.blobs[tree["README.md"]], readme.encode())
        self.assertEqual(job["status"], "completed", job["error"])
        self.assertIn(b"corrected", self.fake.blobs[tree["index.html"]])
        self.assertNotIn("SUMMARY.md", tree)
        self.assertEqual(len(jobs.recent(self.db, 50)), jobs_before + 1)

    def test_existing_repository_is_read_edited_and_pushed_only_where_changed(self):
        notes = ('<!doctype html><html lang="en"><head><title>Notes</title><link rel="stylesheet" href="css/site.css">'
                 '</head><body><h1>Notes</h1><img src="img/logo.png" alt="logo"><script src="js/app.js"></script>'
                 '</body></html>')
        original = [{"path": "index.html", "content": notes}, {"path": "css/site.css", "content": "h1{color:navy}"},
                    {"path": "js/app.js", "content": "document.title += '!';"}]
        self.seed("notes-site", original + [{"path": "img/logo.png", "content": "PNG-bytes"},
                                            {"path": "LICENSE", "content": "MIT"}])
        edited = [{"path": "index.html", "content": notes.replace("<h1>Notes</h1>", "<h1>Notes</h1><p id='m'>Dark</p>")},
                  *original[1:]]
        generator = Generator(edited, checks=[{"click": "", "expect": "#m", "contains": "Dark"}])
        handler = site_task.Handler(generator=generator, poll_s=0, polls=2)

        # Someone commits between Swift's read and the approved push: Swift refuses to overwrite it.
        raced = self.submit(goal="Add a dark mode note", source_repository="swift-test/notes-site")
        self.run_worker(handler)
        job = jobs.get(self.db, raced)
        self.assertEqual(sorted(f["path"] for f in generator.calls[0]["existing"]),
                         ["README.md", "css/site.css", "index.html", "js/app.js"], "text files, verified by blob SHA")
        plan = job["approval"]["plan"]
        self.assertEqual(plan["actions"][0], "Commit 1 changed file(s) to main: index.html")
        self.assertEqual(plan["repository"], "notes-site")
        self.seed("notes-site", [{"path": "NEWS.md", "content": "A colleague's change"}], "colleague")
        writes = len(self.fake.writes())
        self.approve(raced)
        self.run_worker(handler)
        job = jobs.get(self.db, raced)
        self.assertEqual((job["status"], job["error"]["code"], job["error"]["retryable"]),
                         ("failed", "repository_changed", False))
        self.assertEqual(len(self.fake.writes()), writes, "nothing written over the colleague's commit")

        # Asked again, Swift reads the new head and pushes only its change; other files stay untouched.
        generator = Generator(edited, checks=[{"click": "", "expect": "#m", "contains": "Dark"}])
        again = self.submit(goal="Add a dark mode note", source_repository="notes-site")
        handler = site_task.Handler(generator=generator, poll_s=0, polls=2)
        self.run_worker(handler)
        self.approve(again)
        self.run_worker(handler)
        job = jobs.get(self.db, again)
        self.assertEqual(job["status"], "completed", job["error"])
        self.assertEqual(job["result"]["receipts"]["push"]["changed"], ["index.html"])
        self.assertEqual(sorted(job["result"]["source"]["kept"]), ["LICENSE", "img/logo.png"],
                         "binary and unknown files are kept as they are; NEWS.md was read as text")
        self.assertEqual(sorted(self.fake.files_at("swift-test/notes-site")),
                         ["LICENSE", "NEWS.md", "README.md", "css/site.css", "img/logo.png", "index.html", "js/app.js"])
        self.assertIn(b"Dark", self.fake.blobs[self.fake.files_at("swift-test/notes-site")["index.html"]])
        self.assertTrue(job["result"]["url"])
        self.assertEqual(job["result"]["source"]["backend"], "mcp" if os.environ["ME4_GITHUB_MCP_COMMAND"] else "rest")
        self.assert_secret_free()

        # Repositories of other accounts, or missing ones, are refused before any generation.
        for source, code in (("octo-org/notes-site", "repository_not_owned"), ("no-such-repo", "repository_missing")):
            refused = self.submit(source_repository=source)
            self.run_worker(handler)
            self.assertEqual(jobs.get(self.db, refused)["error"]["code"], code)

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
        self.assertEqual(report["failures"], ["Page error: ReferenceError: missingFunction is not defined"])
        good = site_task.run_tests("st-0123456789abcdee", site_task.checked_files(FILES), str(CHROME), CHECKS)
        self.assertEqual((good["passed"], good["checks_run"], good["checks_passed"]), (True, 2, 2))
        # Behaviour is executed, not just rendered: a button that does nothing fails its check.
        inert = [{"path": "index.html", "content": INDEX.replace('"High tide 18:55"', '"High tide 06:40"')}, FILES[1]]
        bad = site_task.run_tests("st-0123456789abcded", site_task.checked_files(inert), str(CHROME), CHECKS)
        self.assertEqual(bad["failures"], ['Check 2 failed: #t shows "High tide 06:40", not "18:55"'])

    @unittest.skipUnless(CHROME.exists(), "headless Chromium not available")
    def test_a_check_that_clicks_a_link_to_another_file_stays_on_the_page(self):
        files = site_task.checked_files([
            {"path": "index.html", "content": "<!doctype html><title>x</title><body><p>142 employees</p>"
             '<a href="report.md"><b>Report</b></a><a href="#more">More</a><p id="more">more</p></body>'},
            {"path": "report.md", "content": "# Report"}])
        report = site_task.run_tests("st-0123456789abcdec", files, str(CHROME), [
            {"click": "a b", "expect": "body", "contains": "142 employees"},
            {"click": 'a[href="#more"]', "expect": "#more", "contains": "more"}])
        self.assertEqual((report["failures"], report["checks_passed"]), ([], 2))

    @unittest.skipUnless(CHROME.exists(), "headless Chromium not available")
    def test_browser_checks_leave_no_profile_or_process_behind(self):
        scratch = Path(self.tmp.name) / "tmp"
        scratch.mkdir()
        with patch.object(site_task.tempfile, "tempdir", str(scratch)):
            for number in range(3):
                report = site_task.run_tests(f"st-00000000000000a{number}", site_task.checked_files(FILES),
                                             str(CHROME), CHECKS)
                self.assertTrue(report["passed"], report)
        self.assertEqual(list(scratch.glob("me4-browser-*")), [], "the Pi's /tmp is RAM: nothing may accumulate")

    @unittest.skipUnless(CHROME.exists(), "headless Chromium not available: behaviour checks cannot fail")
    def test_failed_behaviour_is_repaired_once_and_judged_by_the_original_checks(self):
        inert = [{"path": "index.html", "content": INDEX.replace('"High tide 18:55"', '"High tide 06:40"')}, FILES[1]]
        generator = Generator(inert, FILES)
        job_id = jobs.submit_task(self.db, site_task.KIND, {"goal": "Tide clock with a Next tide button"})
        self.run_worker(site_task.Handler(generator=generator, chromium=str(CHROME)))
        job = jobs.get(self.db, job_id)
        self.assertEqual(job["status"], "completed", job["error"])
        self.assertEqual([s["step"] for s in job["steps"]], ["generate", "test", "repair", "retest"])
        self.assertEqual(generator.calls[1]["failures"], ['Check 2 failed: #t shows "High tide 06:40", not "18:55"'])
        self.assertEqual((job["result"]["tests"]["checks_run"], job["result"]["tests"]["checks_passed"]), (2, 2))
        # A repair that drops its checks is still judged by the original ones, and fails.
        weakened = Generator(inert, inert)
        weakened.checks = CHECKS
        failing = jobs.submit_task(self.db, site_task.KIND, {"goal": "Tide clock with a Next tide button"})
        def relaxing(goal, existing=None, failures=None):
            output = weakened(goal, existing, failures)
            return output | {"checks": []} if failures else output
        self.run_worker(site_task.Handler(generator=relaxing, chromium=str(CHROME)))
        self.assertEqual(jobs.get(self.db, failing)["error"]["code"], "artifact_test_failed")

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

    def router(self, prompt, content, name, schema, **_):
        body = json.loads(content)
        self.routes.append(body)
        reply = self.replies.pop(0)
        return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(
            {"route": "task", "answer": "", "document_query": "", "web_clause": 0} | reply)}}]}, 5.0

    async def turn(self, question):
        response = await self.client.post("/api/turn", json={"question": question, "conversation_id": self.conversation})
        self.assertEqual(response.status, 200)
        return await response.json()

    async def test_local_only_build_drops_inherited_repository_and_publish(self):
        self.replies = [{"task_goal": "A separate tide clock", "task_publish": False, "task_edit": False}]
        await self.turn("Make a tide clock webpage.")
        self.replies = [{"task_goal": "Local countdown webpage", "task_publish": True, "task_edit": True,
                         "task_repository": "swift-test/tide-clock"}]
        turn = await self.turn("Build a countdown webpage with a reset button. Keep it local.")
        self.assertEqual(turn["status"], "answered")
        self.assertEqual(self.routes[-1]["recent_turns"], [])
        job = jobs.get(self.jobs_db, turn["task"]["id"])
        self.assertFalse(job["request"]["publish"])
        self.assertNotIn("source_repository", job["request"])
        self.assertNotIn("authorized", job["request"])
        self.assertFalse(self.fake.writes())

    async def test_dependent_site_builds_use_verified_reads_before_queueing(self):
        import asyncio
        from contextlib import closing
        import sqlite3
        from time import monotonic
        from me4_voice.index import ingest
        from test_agent_loop import IRS, Script, call, quote_selector

        docs = Path(self.tmp) / "docs"
        (docs / "mileage.md").write_text("# Reimbursement\n\nThe rate is 0.65 dollars per mile.\n")
        with closing(sqlite3.connect(self.db)) as connection:
            ingest(connection, docs)
        cases = (
            ("Search the web for the business mileage rate. Build a webpage showing it and publish it.",
             ["web"], "Business rate: 76 cents per mile."),
            ("Build a webpage from our uploaded documents on the mileage rate. Keep it local.",
             ["documents"], "Local rate: 0.65 dollars per mile."),
            ("Build a webpage comparing our uploaded documents with public sources on the mileage rate.",
             ["documents", "web"], "Local rate: 0.65 dollars per mile. Business rate: 76 cents per mile."),
        )
        for question, kinds, body in cases:
            with self.subTest(question=question):
                publish = "publish it" in question
                # Even a prematurely classified simple task must enter the existing multi-tool route.
                self.replies = [{"task_goal": "Mileage rates", "task_publish": publish, "task_edit": False}]
                empty = call("start_site_task", goal="Mileage rates", publish=publish, edit=False, repository="")
                reads = [call("search_documents", query="mileage rate") if kind == "documents" else
                         call("web_research", query="business mileage rate") for kind in kinds]
                ready = call("start_site_task", goal=f"Mileage rates. {body}", publish=publish,
                             edit=False, repository="")
                script = Script([empty], reads, [ready], "The task receipt is ready.")
                calls = []

                def provider(prompt, content, name, schema, *args, **kwargs):
                    calls.append(name)
                    return (self.router(prompt, content, name, schema) if name == "swift_route" else
                            quote_selector(prompt, content, name, schema, **kwargs))

                start = monotonic()
                with patch.object(agent, "web_available", return_value=True), \
                        patch.object(agent.openrouter, "request_completion", side_effect=provider), \
                        patch.object(agent.openrouter, "request_tools", side_effect=script), \
                        patch.object(agent.research, "search", return_value=(
                            {"results": [IRS], "usage": {"credits": 1}}, 0)) as search:
                    turn = await self.turn(question)
                turn_ms = round((monotonic() - start) * 1000)
                self.assertEqual((turn["route"], turn["status"]), ("agent", "answered"), turn)
                self.assertIn("verified evidence", script.tool_outputs()[0]["error"])
                self.assertEqual(search.call_count, int("web" in kinds))
                self.assertEqual(len(script.seen), 4)
                self.assertEqual(len(calls), (not agent.direct_build(question)) + len(kinds))  # a direct build is unrouted
                self.assertEqual(len(turn["tools"]), len(kinds) + 2)
                self.assertEqual({"web" if "url" in row else "documents" for row in turn["sources"]}, set(kinds))
                job_id = turn["task"]["id"]

                citations = ("<p>mileage.md, Reimbursement, line 3</p>" if "documents" in kinds else "")
                if "web" in kinds:
                    citations += f'<a href="{IRS["url"]}">IRS mileage rate</a>'
                files = [{"path": "index.html", "content":
                          f'<!doctype html><html><head><title>Mileage rates</title></head>'
                          f'<body><main id="rates">{body}</main>{citations}</body></html>'}]
                generator = Generator(files, checks=[{"click": "", "expect": "#rates", "contains": body}])
                handler = site_task.Handler(generator=generator, chromium=str(CHROME) if CHROME.exists() else None,
                                            poll_s=0, polls=2)
                worker = lambda: jobs.Worker(self.jobs_db, handlers={site_task.KIND: handler}).serve(once=True)
                worker_start = monotonic()
                with patch.object(site_task.site_evidence, "audit", return_value={"passed": True}):
                    await asyncio.to_thread(worker)
                job = jobs.get(self.jobs_db, job_id)
                self.assertIn(body, generator.calls[0]["goal"])
                self.assertFalse(self.fake.writes())
                self.assertEqual(job["status"], "awaiting_approval" if publish else "completed", job)
                if publish:
                    response = await self.client.post(f"/api/jobs/{job_id}/approval", json={
                        "approval_id": job["approval"]["id"], "approve": True})
                    self.assertEqual(response.status, 200)
                    with patch.object(site_task.site_evidence, "audit", return_value={"passed": True}):
                        await asyncio.to_thread(worker)
                    job = jobs.get(self.jobs_db, job_id)
                    self.assertEqual(job["status"], "completed", job)
                    self.assertTrue(self.fake.writes())
                    self.fake.log.clear()
                self.assertTrue(job["result"]["tests"]["passed"])
                self.assertEqual(job["result"]["tests"]["browser"], CHROME.exists())
                artifact = await self.client.get(job["result"]["artifacts"][0]["url"])
                self.assertEqual(artifact.status, 200)
                self.assertIn(body, await artifact.text())
                print(json.dumps({"workflow": kinds, "turn_ms": turn_ms,
                                  "worker_ms": round((monotonic() - worker_start) * 1000),
                                  "model_calls": len(calls) + len(script.seen), "tool_calls": len(turn["tools"]),
                                  "browser": job["result"]["tests"]["browser"], "loopback_approval": publish}))

    async def test_agent_starts_edits_and_publishes_site_tasks_through_the_api(self):
        self.replies = [{"task_goal": "A one-page tide clock", "task_publish": False, "task_edit": False}]
        first = await self.turn("Make me a tide clock web page")
        self.assertEqual((first["route"], first["status"], first["task"]["kind"]), ("task", "answered", "site_task"))
        self.assertNotIn(first["task"]["id"], first["answer"], "task IDs stay in the result, not in speech")
        self.assertEqual(first["answer"], "I queued “Tide clock”.")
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
        self.assertIn(b"07:15", self.fake.blobs[self.fake.files_at("swift-test/tide-clock-site")["index.html"]])

        tools = await (await self.client.get("/api/tools")).text()
        status = await (await self.client.get("/api/status")).text()
        jobs_list = await (await self.client.get("/api/jobs")).text()
        for text in (tools, status, jobs_list):
            self.assertNotIn(TOKEN, text)
        self.assertTrue(json.loads(tools)["github"]["configured"])

    async def test_new_public_site_routes_to_creation_instead_of_reading_a_missing_repository(self):
        self.replies = [{"task_goal": "A tide clock website", "task_publish": True, "task_edit": False,
                         "task_repository": "launch-tide"}]
        turn = await self.turn("Create a public repository named launch-tide and publish a tide clock website on GitHub Pages.")
        request = jobs.get(self.jobs_db, turn["task"]["id"])["request"]
        self.assertEqual((request["repository"], request["visibility"], request["publish"]), ("launch-tide", "public", True))
        self.assertNotIn("source_repository", request)

    async def test_steering_mid_build_waits_and_named_repositories_are_edited_in_place(self):
        self.replies = [{"task_goal": "A one-page tide clock", "task_publish": False, "task_edit": False}]
        first = (await self.turn("Make me a tide clock web page"))["task"]["id"]
        self.replies = [{"task_goal": "Make the tide time text larger", "task_publish": False, "task_edit": True}]
        steer = await self.turn("Oh, and make the time bigger")
        self.assertIn("to follow the current build", steer["answer"])
        second = steer["task"]["id"]
        self.assertEqual(jobs.get(self.jobs_db, second)["request"]["base_task"], first)
        with jobs.connect(self.jobs_db) as db:
            jobs.update(db, first, status="running")
        self.assertIsNone(jobs.Worker(self.jobs_db, handlers={}).claim(), "the change waits for the build it steers")
        with jobs.connect(self.jobs_db) as db:
            jobs.update(db, first, status="queued")
        bigger = [{"path": "index.html", "content": INDEX.replace("<p id", "<p style='font-size:2em' id")}, FILES[1]]
        generator = Generator(FILES, bigger)
        jobs.Worker(self.jobs_db, handlers={site_task.KIND: site_task.Handler(generator=generator)}).serve(once=True)
        self.assertEqual([c["goal"] for c in generator.calls], ["A one-page tide clock", "Make the tide time text larger"])
        self.assertEqual(generator.calls[1]["existing"], site_task.checked_files(FILES), "built on the steered result")
        self.assertEqual(jobs.get(self.jobs_db, second)["status"], "completed")

        self.replies = [{"task_goal": "Add a footer with the year", "task_publish": True, "task_edit": False,
                         "task_repository": "swift-test/notes-site"}]
        named = await self.turn("Add a footer to my notes-site repo and push it")
        self.assertIn("I queued", named["answer"])
        self.assertIn("for swift-test/notes-site. Nothing is pushed until you approve", named["answer"])
        request = jobs.get(self.jobs_db, named["task"]["id"])["request"]
        self.assertEqual((request["source_repository"], request["repository"]), ("swift-test/notes-site", "notes-site"))
        for bad in ("../../etc", "notes site", "https://evil.example/x"):
            self.replies = [{"task_goal": "Add a footer", "task_publish": True, "task_edit": False,
                             "task_repository": bad}]
            self.assertEqual((await self.turn("Add a footer to that repo"))["route"], "clarify", bad)

    async def test_edit_without_an_earlier_site_and_no_worker_are_reported_truthfully(self):
        self.replies = [{"task_goal": "Make the title bigger", "task_publish": False, "task_edit": True}]
        result = await self.turn("Make the title bigger")
        self.assertEqual((result["status"], result["reason"]), ("abstained", "task_refused"))
        self.assertIn("couldn't find a site", result["answer"])
        self.assertEqual(agent.start_task({"goal": "x", "publish": False, "edit": False}, None)["reason"],
                         "tasks_unavailable")


OFFICIAL_MCP = os.environ.get("ME4_TEST_GITHUB_MCP", "")


@unittest.skipUnless(OFFICIAL_MCP and Path(OFFICIAL_MCP).exists(), "official github-mcp-server binary not configured")
class OfficialGitHubMcpTests(SiteTaskTests):
    """The released github/github-mcp-server binary performs the writes against the offline fake GitHub API."""

    def setUp(self):
        super().setUp()
        os.environ["ME4_GITHUB_API"] = self.fake.url + "/api/v3"  # Enterprise Server layout the binary uses
        os.environ["ME4_GITHUB_MCP_COMMAND"] = f"{OFFICIAL_MCP} stdio"

    def test_publish_through_mcp_after_approval_with_verified_postconditions(self):
        self.skipTest("covered by the official-server publish test below")

    def test_rest_fallback_retries_read_back_instead_of_repeating_writes(self):
        os.environ["ME4_GITHUB_MCP_COMMAND"] = ""  # the fallback, against the same Enterprise-layout API
        super().test_rest_fallback_retries_read_back_instead_of_repeating_writes()

    def test_real_discovery_is_least_privilege_and_has_no_pages_tool(self):
        client = gh.GitHub(TOKEN)
        self.assertEqual(client.mcp_tools(), {"get_me", "get_file_contents", "create_repository", "push_files",
                                              "create_branch", "create_pull_request", "merge_pull_request",
                                              "issue_write", "add_issue_comment", "fork_repository",
                                              "actions_run_trigger"})
        # v2.1.0 has no Pages, release-creation, repository-settings or deletion tool: those stay on REST.
        self.assertEqual((client.backend("push_files"), client.backend("enable_pages")), ("mcp", "rest"))
        self.assertTrue({"create_release", "update_repository", "delete_repository"}.isdisjoint(client.mcp_tools()))

    def test_official_server_publishes_and_retries_safely_after_unknown_outcomes(self):
        handler = site_task.Handler(generator=Generator(), poll_s=0, polls=3)
        self.fake.faults = {("POST", "/user/repos"): 1, ("PATCH", r"/repos/.*/git/refs/heads/main"): 1}
        job_id = self.submit()
        self.run_worker(handler)
        self.assertEqual(self.fake.writes(), [], "nothing is written before approval")
        self.approve(job_id)
        self.run_worker(handler)
        job = jobs.get(self.db, job_id)
        self.assertEqual((job["status"], job["error"]["code"], job["error"]["step"]),
                         ("failed", "github_mcp_tool_error", "repository"))
        for _ in range(2):
            jobs.retry(self.db, job_id)
            self.run_worker(handler)
        job = jobs.get(self.db, job_id)
        self.assertEqual(job["status"], "completed", job["error"])
        receipts = job["result"]["receipts"]
        self.assertFalse(receipts["repository"]["created"])
        self.assertTrue(receipts["push"]["already_current"])
        writes = self.fake.writes()
        self.assertEqual(sum(w == ("POST", "/user/repos") for w in writes), 1)
        self.assertEqual(sum(w[0] == "POST" and w[1].endswith("/git/commits") for w in writes), 1)
        self.assertEqual(sum(w[0] == "POST" and w[1].endswith("/git/trees") for w in writes), 1,
                         "the official server sent one tree with inline content")
        authorized = {entry[2] for entry in self.fake.log if not entry[1].startswith("/site/")}
        self.assertEqual(authorized, {True}, "every API request carried the one configured credential")
        self.assert_secret_free()

        # An edit through the official server pushes only the changed file in one commit.
        edited = Generator([{"path": "index.html", "content": INDEX.replace("06:40", "07:15")}, FILES[1]])
        second = self.submit(goal="Change the high tide time to 07:15", base_task=job_id)
        handler = site_task.Handler(generator=edited, poll_s=0, polls=3)
        self.run_worker(handler)
        self.assertEqual(jobs.get(self.db, second)["approval"]["plan"]["actions"],
                         ["Commit 1 changed file(s) to main: index.html"])
        self.approve(second)
        self.run_worker(handler)
        job = jobs.get(self.db, second)
        self.assertEqual((job["status"], job["result"]["receipts"]["push"]["changed"]), ("completed", ["index.html"]))
        self.assertIn("mcp:push_files", job["result"]["receipts"]["calls"])
