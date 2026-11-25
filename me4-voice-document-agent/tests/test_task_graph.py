"""The LangGraph task engine (ME4_TASK_ENGINE=graph): real SIGKILLs at every site-task step, approvals bound to the
plan digest, the engine-version guard and owner-only checkpoints. Offline doubles only (fake GitHub on loopback)."""

import importlib.util
import json
import os
from pathlib import Path
import signal
import stat
import subprocess
import sys
import tempfile
from time import monotonic, sleep
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from github_doubles import TOKEN, FakeGitHub  # noqa: E402
from me4_voice import jobs, site_task  # noqa: E402
from test_site_task import Generator  # noqa: E402

GRAPH = importlib.util.find_spec("langgraph") is not None

# A real worker process that blocks at one point (after the fake API applied a write, for push and pages) so the
# test can SIGKILL it there. Each point it passes is appended to the marks file.
WORKER = """
import sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[4])
from github_doubles import TOKEN
from me4_voice import github as gh, jobs, site_task
from test_site_task import Generator
db, marks, block = sys.argv[1], Path(sys.argv[2]), sys.argv[3]
def mark(point):
    with marks.open("a") as f: f.write(point + "\\n")
    if point == block:
        Path(f"{marks}.blocked").touch(); time.sleep(600)
class Marked(Generator):
    def __call__(self, *args):
        mark("generate"); return super().__call__(*args)
tests = site_task.run_tests
site_task.run_tests = lambda *args: (mark("test"), tests(*args))[1]
class GitHub(gh.GitHub):
    def push_files(self, *args):
        super().push_files(*args); mark("push")
    def enable_pages(self, *args):
        super().enable_pages(*args); mark("pages")
handler = site_task.Handler(generator=Marked(), poll_s=0, polls=2, github=lambda: GitHub(TOKEN))
jobs.Worker(db, handlers={site_task.KIND: handler}).serve()
"""


@unittest.skipUnless(GRAPH, "LangGraph is not installed in this environment")
class TaskGraphTests(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.db = str(Path(self.tmp) / "jobs.sqlite")
        jobs.initialize(self.db)
        self.fake = FakeGitHub()
        self.addCleanup(self.fake.close)
        self.env = {"ME4_GITHUB_TOKEN": TOKEN, "ME4_GITHUB_API": self.fake.url, "ME4_GITHUB_MCP_COMMAND": "",
                    "ME4_TASK_WORKSPACES": str(Path(self.tmp) / "work"), "ME4_TASK_ENGINE": "graph",
                    "LANGSMITH_TRACING": "false"}
        self.enterContext(patch.dict(os.environ, self.env))

    def submit(self):
        return jobs.submit_task(self.db, site_task.KIND, {"goal": "Make a tide clock page", "repository": "tide-clock",
                                                          "publish": True})

    def approve(self, job_id):
        job = jobs.get(self.db, job_id)
        self.assertEqual(job["status"], "awaiting_approval")
        return jobs.decide(self.db, job_id, job["approval"]["id"], True)

    def run_worker(self, generator=None):
        generator = generator or Generator()
        jobs.Worker(self.db, handlers={site_task.KIND: site_task.Handler(generator=generator, poll_s=0,
                                                                         polls=2)}).serve(once=True)
        return generator

    def kill_worker_at(self, point, job_id):
        marks = Path(self.tmp) / f"marks-{point}.txt"
        process = subprocess.Popen([sys.executable, "-c", WORKER, self.db, str(marks), point, str(HERE)],
                                   env={**os.environ, "PYTHONPATH": str(HERE.parent / "src")})
        try:
            deadline = monotonic() + 60
            while True:
                self.assertIsNone(process.poll(), "the worker exited before the kill point")
                self.assertLess(monotonic(), deadline, f"never reached {point}")
                status = jobs.get(self.db, job_id)["status"]
                if point == "approval" and status == "awaiting_approval":
                    break
                if status == "awaiting_approval":
                    self.approve(job_id)
                if Path(f"{marks}.blocked").exists():
                    break
                sleep(0.05)
        finally:
            process.send_signal(signal.SIGKILL)
            process.wait()
        return marks.read_text().split() if marks.exists() else []

    def writes(self, suffix, method="POST"):
        return sum(w[0] == method and w[1].endswith(suffix) for w in self.fake.writes())

    def test_sigkill_at_every_step_reuses_finished_steps_and_never_repeats_an_unknown_write(self):
        for point in ("generate", "test", "approval", "push", "pages"):
            with self.subTest(point=point):
                self.fake = FakeGitHub()  # a fresh account per kill point
                self.addCleanup(self.fake.close)
                os.environ["ME4_GITHUB_API"] = self.fake.url
                job_id = self.submit()
                passed = self.kill_worker_at(point, job_id)
                self.assertEqual(passed[-1], "test" if point == "approval" else point)

                restarted = self.run_worker()  # restart: recovery runs before any claim
                job = jobs.get(self.db, job_id)
                if point == "approval":  # nothing was in flight: the task still waits for the person
                    self.assertEqual(job["status"], "awaiting_approval")
                    self.approve(job_id)
                else:  # the outcome of the killed call is unknown: wait for an explicit retry
                    self.assertEqual((job["status"], job["reason"]), ("interrupted", f"{point}_outcome_unknown"))
                    self.assertEqual(restarted.calls, [], "an unknown outcome is never retried automatically")
                    self.assertEqual(jobs.retry(self.db, job_id)["status"], "queued")
                resumed = self.run_worker()
                job = jobs.get(self.db, job_id, events=True)
                if job["status"] == "awaiting_approval":  # killed before approval: approve the same plan once
                    self.approve(job_id)
                    resumed.calls += self.run_worker().calls
                    job = jobs.get(self.db, job_id, events=True)
                self.assertEqual(job["status"], "completed", job["error"])
                events = [e["event"] for e in job["events"]]
                self.assertEqual(len(resumed.calls), 1 if point == "generate" else 0,
                                 "finished model steps are reused from the checkpoint")
                if point != "generate":
                    self.assertIn("generate_reused", events)
                self.assertEqual(self.writes("/user/repos"), 1, "exactly one repository")
                self.assertEqual(self.writes("/tide-clock/pages"), 1, "Pages enabled once")
                receipts = job["result"]["receipts"]
                if point == "push":
                    self.assertTrue(receipts["push"]["already_current"], "the retry read the push back")
                self.assertEqual(events.count("approval_requested"), 1, "one approval for one plan")
                self.assertEqual(self.writes("/git/commits"), 1, "one commit, never repeated")
                self.assertIsNone(self.checkpoint(job_id), "a completed task's checkpoints are deleted")

    def checkpoint(self, job_id):
        from me4_voice import task_graph

        saver = task_graph.checkpoints(self.db)
        try:
            return saver.get_tuple({"configurable": {"thread_id": job_id}})
        finally:
            saver.conn.close()

    def test_checkpoints_are_owner_only_and_a_paused_task_resumes_with_its_plan(self):
        job_id = self.submit()
        first = self.run_worker()
        path = Path(self.db).with_suffix(".checkpoints.sqlite")
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertIsNotNone(self.checkpoint(job_id))
        self.approve(job_id)
        self.assertEqual(len(first.calls) + len(self.run_worker().calls), 1)
        self.assertEqual(jobs.get(self.db, job_id)["status"], "completed")
        rejected = self.submit()
        self.run_worker()
        job = jobs.get(self.db, rejected)
        jobs.decide(self.db, rejected, job["approval"]["id"], False)
        self.assertIsNone(self.checkpoint(rejected), "a rejected plan's checkpoints are deleted")

    def test_an_approval_of_another_plan_writes_nothing(self):
        job_id = self.submit()
        self.run_worker()
        self.approve(job_id)
        with jobs.connect(self.db) as db:  # the stored approval no longer matches the paused plan
            approval = json.loads(db.execute("SELECT approval FROM jobs WHERE id=?", (job_id,)).fetchone()[0])
            jobs.update(db, job_id, approval=json.dumps(approval | {"digest": "0" * 64}))
        self.run_worker()
        job = jobs.get(self.db, job_id)
        self.assertEqual((job["status"], job["error"]["code"]), ("failed", "approval_mismatch"))
        self.assertEqual(self.fake.writes(), [])

    def test_a_checkpoint_from_another_engine_version_is_never_resumed(self):
        from me4_voice import task_graph

        job_id = self.submit()
        self.run_worker()
        self.approve(job_id)
        with patch.object(task_graph, "GRAPH_VERSION", task_graph.GRAPH_VERSION + 1):
            self.run_worker()
            job = jobs.get(self.db, job_id)
            self.assertEqual((job["status"], job["error"]["code"]), ("failed", "engine_changed"))
            self.assertEqual(self.fake.writes(), [])
            jobs.retry(self.db, job_id)
            regenerated = self.run_worker()
            job = jobs.get(self.db, job_id, events=True)
            self.assertEqual((job["status"], len(regenerated.calls)), ("awaiting_approval", 1),
                             "a fresh run asks for approval again")
            self.assertNotIn("generate_reused", [e["event"] for e in job["events"]])


if __name__ == "__main__":
    unittest.main()
