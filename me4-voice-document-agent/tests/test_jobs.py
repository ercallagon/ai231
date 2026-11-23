import json
import os
from pathlib import Path
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from me4_voice import jobs

try:
    from me4_voice import voice_server
except ImportError:  # aiohttp is in requirements-voice.txt
    voice_server = None


SRC = Path(__file__).resolve().parents[1] / "src"
URL = "https://www.python.org/downloads/release/python-3140/?x=1#notes"
QUOTE = "Release date: Oct. 7, 2025"
EVIDENCE = [{"id": "W1", "url": URL, "text": f"Python 3.14.0 {QUOTE} is the newest major release."}]

# Runs a real worker process whose fake provider step blocks, so the test can SIGKILL it mid-call.
CRASHING_WORKER = """
import json, sys, time
from pathlib import Path
from me4_voice import jobs
db, calls, block = sys.argv[1], Path(sys.argv[2]), sys.argv[3]
EVIDENCE = json.loads(sys.argv[4])
def record(step):
    with calls.open("a") as f: f.write(step + "\\n")
    if step == block:
        Path(str(calls) + ".blocked").touch()
        time.sleep(600)
def gather(question, domains):
    record("search"); return {"evidence": EVIDENCE, "search_ms": 1.0, "usage": {"credits": 1}}
def select(question, evidence):
    record("select"); raise AssertionError("unreachable")
jobs.Worker(db, gather, select).serve()
"""


class Fakes:
    def __init__(self):
        self.calls = []

    def gather(self, question, domains):
        self.calls.append(("search", question, domains))
        return {"evidence": EVIDENCE, "search_ms": 1.0, "usage": {"credits": 1}}

    def select(self, question, evidence):
        self.calls.append(("select", question))
        return ({"status": "answered", "answer": QUOTE, "sources": [{"id": "W1", "url": URL, "quote": QUOTE}]},
                2.0, {"cost": 0.0001})


class JobTests(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(TemporaryDirectory())
        self.db = str(Path(self.tmp) / "jobs.sqlite")
        jobs.initialize(self.db)

    def events(self, job_id):
        return [e["event"] for e in jobs.get(self.db, job_id, events=True)["events"]]

    def crash_worker_during(self, step):
        calls = Path(self.tmp) / "calls.txt"
        process = subprocess.Popen([sys.executable, "-c", CRASHING_WORKER, self.db, str(calls), step,
                                    json.dumps(EVIDENCE)], env={**os.environ, "PYTHONPATH": str(SRC)})
        try:
            deadline = monotonic() + 20
            while not Path(f"{calls}.blocked").exists():
                self.assertIsNone(process.poll(), "worker exited before reaching the provider call")
                self.assertLess(monotonic(), deadline)
                sleep(0.02)
        finally:
            process.send_signal(signal.SIGKILL)
            process.wait()
        return calls.read_text().split()

    def test_submission_returns_durable_id_and_completes_with_exact_citation(self):
        job_id = jobs.submit(self.db, "  When was Python 3.14.0 released? ", ("python.org",))
        self.assertEqual(jobs.get(self.db, job_id)["status"], "queued")
        fakes = Fakes()
        jobs.Worker(self.db, fakes.gather, fakes.select).serve(once=True)
        job = jobs.get(self.db, job_id)
        self.assertEqual(job["status"], "completed")
        self.assertEqual(job["result"]["sources"], [{"id": "W1", "url": URL, "quote": QUOTE}])
        self.assertEqual(job["result"]["usage"], {"tavily": {"credits": 1}, "openrouter": {"cost": 0.0001}})
        self.assertEqual(fakes.calls, [("search", "When was Python 3.14.0 released?", ("python.org",)),
                                       ("select", "When was Python 3.14.0 released?")])
        self.assertEqual(self.events(job_id), ["submitted", "claimed", "dispatch_search", "search_stored",
                                               "dispatch_select", "completed"])

    def test_killed_during_select_is_not_repeated_until_retry_then_reuses_search(self):
        job_id = jobs.submit(self.db, "When was Python 3.14.0 released?")
        self.assertEqual(self.crash_worker_during("select"), ["search", "select"])
        self.assertEqual((jobs.get(self.db, job_id)["status"], jobs.get(self.db, job_id)["inflight"]),
                         ("running", "select"))

        restarted = Fakes()
        jobs.Worker(self.db, restarted.gather, restarted.select).serve(once=True)
        job = jobs.get(self.db, job_id)
        self.assertEqual((job["status"], job["reason"], job["search_stored"]),
                         ("interrupted", "select_outcome_unknown", True))
        self.assertEqual(restarted.calls, [], "an unknown provider outcome must not be retried blindly")

        self.assertEqual(jobs.retry(self.db, job_id)["status"], "queued")
        jobs.Worker(self.db, restarted.gather, restarted.select).serve(once=True)
        job = jobs.get(self.db, job_id)
        self.assertEqual((job["status"], job["runs"]), ("completed", 2))
        self.assertEqual(job["result"]["sources"][0]["url"], URL)
        self.assertEqual([c[0] for c in restarted.calls], ["select"], "the stored search is reused")
        self.assertIn("search_reused", self.events(job_id))

    def test_killed_during_search_waits_for_explicit_retry(self):
        job_id = jobs.submit(self.db, "When was Python 3.14.0 released?")
        self.assertEqual(self.crash_worker_during("search"), ["search"])
        restarted = Fakes()
        jobs.Worker(self.db, restarted.gather, restarted.select).serve(once=True)
        self.assertEqual(jobs.get(self.db, job_id)["reason"], "search_outcome_unknown")
        self.assertEqual(restarted.calls, [])
        self.assertIsNone(jobs.retry(self.db, "wr-missing"))

    def test_stop_between_steps_resumes_automatically_without_new_search(self):
        job_id = jobs.submit(self.db, "When was Python 3.14.0 released?")
        with jobs.connect(self.db) as db:  # state left by a stop after search was stored, before select
            jobs.update(db, job_id, status="running", runs=1, inflight=None,
                        gathered=json.dumps({"evidence": EVIDENCE, "search_ms": 1.0, "usage": None}))
        fakes = Fakes()
        jobs.Worker(self.db, fakes.gather, fakes.select).serve(once=True)
        self.assertEqual(jobs.get(self.db, job_id)["status"], "completed")
        self.assertEqual([c[0] for c in fakes.calls], ["select"])
        self.assertIsNone(jobs.retry(self.db, job_id), "completed jobs cannot be retried")

    def test_worker_heartbeat_and_counts_are_visible_to_the_server(self):
        self.assertEqual(jobs.worker_status(self.db), {"running": False, "last_heartbeat_s": None})
        jobs.submit(self.db, "When?")
        fakes = Fakes()
        jobs.Worker(self.db, fakes.gather, fakes.select).serve(once=True)
        status = jobs.worker_status(self.db)
        self.assertTrue(status["running"])
        self.assertLess(status["last_heartbeat_s"], 5)
        self.assertEqual(jobs.counts(self.db), {"completed": 1})
        with jobs.connect(self.db) as db:
            db.execute("UPDATE worker_heartbeat SET beat_at = beat_at - ?", (jobs.STALE_SECONDS + 1,))
        self.assertFalse(jobs.worker_status(self.db)["running"])

    def test_provider_error_is_failed_not_interrupted(self):
        job_id = jobs.submit(self.db, "When?")
        def broken(question, domains):
            raise RuntimeError("Tavily returned HTTP 432.")
        jobs.Worker(self.db, broken, Fakes().select).serve(once=True)
        job = jobs.get(self.db, job_id)
        self.assertEqual((job["status"], job["inflight"], job["reason"]),
                         ("failed", None, "RuntimeError: Tavily returned HTTP 432."))


def request(body, **match):
    return SimpleNamespace(content_type="application/json", json=AsyncMock(return_value=body), match_info=match)


@unittest.skipIf(voice_server is None, "voice requirements not installed")
class JobRouteTests(unittest.IsolatedAsyncioTestCase):
    async def test_submit_returns_queued_id_without_calling_providers(self):
        with TemporaryDirectory() as tmp:
            routes = voice_server.JobRoutes(str(Path(tmp) / "jobs.sqlite"))
            with patch.object(jobs.research, "gather") as gather, patch.object(jobs.research, "select") as select:
                response = await routes.submit(request({"question": "When?", "domain": "python.org"}))
                job = json.loads(response.text)
                self.assertEqual((response.status, job["status"], job["request"]["domains"]),
                                 (202, "queued", ["python.org"]))
                fetched = await routes.one(request(None, job_id=job["id"]))
                self.assertEqual(json.loads(fetched.text)["events"][0]["event"], "submitted")
                rejected = await routes.submit(request({"question": " "}))
                self.assertEqual(rejected.status, 400)
                conflict = await routes.retry(request(None, job_id=job["id"]))
                self.assertEqual(conflict.status, 409)
            gather.assert_not_called()
            select.assert_not_called()

    async def test_jobs_disabled_without_database(self):
        response = await voice_server.JobRoutes(None).submit(request({"question": "When?"}))
        self.assertEqual(response.status, 503)
