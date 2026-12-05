import asyncio
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
from threading import Event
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

    def test_completed_jobs_can_be_archived_and_restored_with_diagnostics(self):
        identity = jobs.submit(self.db, "What changed?")
        self.assertIsNone(jobs.archive(self.db, identity))
        provider = Fakes()
        jobs.Worker(self.db, provider.gather, provider.select).serve(once=True)
        before = jobs.get(self.db, identity, events=True)
        self.assertEqual(before["status"], "completed")
        self.assertTrue(jobs.archive(self.db, identity)["archived_at"])
        self.assertEqual(jobs.recent(self.db), [])
        self.assertEqual(jobs.recent(self.db, archived=True)[0]["id"], identity)
        after = jobs.get(self.db, identity, events=True)
        self.assertEqual(before["result"], after["result"])
        self.assertEqual(before["events"], after["events"][:-1])
        self.assertIsNone(jobs.archive(self.db, identity, archived=False)["archived_at"])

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

    def test_cancel_during_the_last_step_is_honoured_when_it_returns(self):
        job_id = jobs.submit(self.db, "When was Python 3.14.0 released?")
        fakes = Fakes()

        def select(question, evidence):
            jobs.cancel(self.db, job_id)
            return fakes.select(question, evidence)

        jobs.Worker(self.db, fakes.gather, select).serve(once=True)
        job = jobs.get(self.db, job_id)
        self.assertEqual((job["status"], job["error"]["code"], job["result"]), ("cancelled", "cancelled", None))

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


    def test_cancel_queued_running_and_stopped_tasks_with_structured_errors(self):
        queued = jobs.submit(self.db, "When?")
        job = jobs.cancel(self.db, queued)
        self.assertEqual((job["status"], job["error"]["code"]), ("cancelled", "cancelled"))
        self.assertIsNone(jobs.cancel(self.db, queued), "a finished task cannot be cancelled again")
        self.assertIsNone(jobs.cancel(self.db, "wr-missing"))
        fakes = Fakes()
        jobs.Worker(self.db, fakes.gather, fakes.select).serve(once=True)
        self.assertEqual(fakes.calls, [], "a cancelled task never reaches a provider")

        # Cancelled while running: the search in flight finishes, the select step never starts.
        running = jobs.submit(self.db, "When was Python 3.14.0 released?")
        def gather(question, domains):
            jobs.cancel(self.db, running)
            self.assertTrue(jobs.get(self.db, running)["cancel_requested"])
            return fakes.gather(question, domains)
        jobs.Worker(self.db, gather, fakes.select).serve(once=True)
        job = jobs.get(self.db, running)
        self.assertEqual((job["status"], job["error"]["code"]), ("cancelled", "cancelled"))
        self.assertEqual([c[0] for c in fakes.calls], ["search"])
        self.assertEqual([(s["step"], s["status"]) for s in job["steps"]], [("search", "done")])
        # A retry resumes from the stored search.
        self.assertEqual(jobs.retry(self.db, running)["status"], "queued")
        jobs.Worker(self.db, fakes.gather, fakes.select).serve(once=True)
        job = jobs.get(self.db, running)
        self.assertEqual((job["status"], [c[0] for c in fakes.calls]), ("completed", ["search", "select"]))
        self.assertEqual((job["progress"]["done"], job["error"]), (2, None))

        # Cancel requested while the worker was down.
        stopped = jobs.submit(self.db, "When?")
        with jobs.connect(self.db) as db:
            jobs.update(db, stopped, status="running", inflight="search", cancel_requested=1)
        jobs.recover(self.db)
        self.assertEqual(jobs.get(self.db, stopped)["status"], "cancelled")

    def test_interruption_and_provider_failure_report_structured_errors(self):
        job_id = jobs.submit(self.db, "When was Python 3.14.0 released?")
        self.crash_worker_during("select")
        jobs.recover(self.db)
        job = jobs.get(self.db, job_id)
        self.assertEqual(job["error"], {"code": "outcome_unknown", "step": "select", "retryable": True,
                                        "message": "The worker stopped during select; retry explicitly to run it again."})
        self.assertEqual([(s["step"], s["status"]) for s in job["steps"]], [("search", "done"), ("select", "unknown")])
        failed = jobs.submit(self.db, "When?")
        def broken(question, domains):
            raise RuntimeError("Tavily returned HTTP 432.")
        jobs.Worker(self.db, broken, Fakes().select).serve(once=True)
        job = jobs.get(self.db, failed)
        self.assertEqual((job["error"]["code"], job["error"]["step"]), ("provider_error", "search"))
        self.assertEqual(job["steps"][0]["error"]["code"], "provider_error")

    def test_registered_task_kinds_share_the_step_interface_and_restart_recovery(self):
        calls = []
        with patch.dict(jobs.KINDS, {"demo": ("dm", lambda request: {"n": int(request["n"])})}):
            def handler(steps, request):
                first = steps.run("prepare", lambda: calls.append("prepare") or {"value": request["n"] * 2})
                second = steps.run("finish", lambda: calls.append("finish") or first["value"] + 1, done_event="finished")
                return {"status": "answered", "value": second}

            job_id = jobs.submit_task(self.db, "demo", {"n": "4"})
            self.assertTrue(job_id.startswith("dm-"))
            with jobs.connect(self.db) as db:  # a stop after the first step was stored
                jobs.update(db, job_id, status="running", runs=1)
                db.execute("INSERT INTO job_steps VALUES (?,?,?,?,?,?,?,?)",
                           (job_id, "prepare", "done", json.dumps({"value": 8}), None, 1, 1.0, 1.5))
            jobs.Worker(self.db, handlers={"demo": handler}).serve(once=True)
            job = jobs.get(self.db, job_id, events=True)
            self.assertEqual((job["status"], job["result"]["value"], calls), ("completed", 9, ["finish"]))
            self.assertEqual([s["step"] for s in job["steps"]], ["prepare", "finish"])
            self.assertIn("prepare_reused", [e["event"] for e in job["events"]])
            with self.assertRaises(ValueError):
                jobs.submit_task(self.db, "unknown", {})
            orphan = jobs.submit_task(self.db, "demo", {"n": 1})
        jobs.Worker(self.db).serve(once=True)
        self.assertEqual(jobs.get(self.db, orphan)["error"]["code"], "unknown_task_kind")

def request(body, **match):
    return SimpleNamespace(content_type="application/json", json=AsyncMock(return_value=body), match_info=match)


@unittest.skipIf(voice_server is None, "voice requirements not installed")
class JobRouteTests(unittest.IsolatedAsyncioTestCase):
    async def test_clear_finished_control_archives_terminal_tasks_only(self):
        from aiohttp.test_utils import TestClient, TestServer

        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "jobs.sqlite"
            app = voice_server.build_app(Path(tmp) / "index.sqlite", jobs_db=path)
            active = {state: jobs.submit(path, state) for state in jobs.LIVE}
            finished = {state: jobs.submit(path, state) for state in jobs.FINISHED}
            artifact = {"artifacts": [{"name": "report.md", "url": "/report.md"}]}
            with jobs.connect(path) as db:
                for state, identity in (active | finished).items():
                    jobs.update(db, identity, status=state, result=json.dumps(artifact))

            async with TestClient(TestServer(app)) as client:
                page = await (await client.get("/")).text()
                self.assertIn('id="clear-finished-tasks"', page)
                response = await client.post("/api/jobs/archive-finished", json={})
                self.assertEqual(await response.json(), {"archived": len(finished)})
                visible = await (await client.get("/api/jobs")).json()
                self.assertEqual({r["id"] for r in visible["jobs"]}, set(active.values()))
                for state, identity in finished.items():
                    result = await (await client.get(f"/api/jobs/{identity}")).json()
                    self.assertEqual(result["status"], state)
                    self.assertEqual(result["result"], artifact)
                    self.assertEqual([event["event"] for event in result["events"]], ["submitted", "archived"])

    async def test_conversational_research_runs_durably_without_blocking_another_turn(self):
        from aiohttp.test_utils import TestClient, TestServer

        from me4_voice import agent, openrouter, research

        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "jobs.sqlite"
            seen, release = Event(), Event()
            requests = []

            def search(question, domains=(), **options):
                requests.append((question, domains))
                seen.set()
                if not release.wait(5):
                    raise RuntimeError("test did not release the search")
                return {"results": [{"url": URL, "raw_content": f"Python 3.14.0\n{QUOTE}"}],
                        "usage": {"credits": 1}}, 1.0

            def provider(prompt, body, name, schema, **kwargs):
                if name == "swift_route":
                    value = {"route": "web", "answer": "", "document_query": "", "web_clause": 1}
                    return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(value)}}]}, 1.0
                self.assertEqual(name, "grounded_quotes")
                evidence = json.loads(body)["evidence"]
                value = {"abstain": False, "quotes": [{"id": evidence[0]["id"], "quote": QUOTE}]}
                return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(value)}}]}, 1.0

            app = voice_server.build_app(Path(tmp) / "index.sqlite", jobs_db=path)
            async with TestClient(TestServer(app)) as client:
                conversation = "a" * 32

                async def turn(question):
                    response = await client.post("/api/turn", json={"question": question, "conversation_id": conversation})
                    self.assertEqual(response.status, 200)
                    return await response.json()

                with patch.object(agent, "web_available", return_value=True), patch.object(
                        research, "api_key", return_value="offline-key"), patch.object(research, "search", side_effect=search), \
                        patch.object(openrouter, "request_completion", side_effect=provider) as model:
                    first = await turn("Could you look up when Python 3.14.0 was released while we keep talking? Use python.org.")
                    job_id = first["task"]["id"]
                    self.assertEqual(first["task"]["status"], "queued")
                    self.assertIn("keep talking", first["answer"])
                    self.assertEqual(requests, [])
                    model.assert_not_called()
                    worker = asyncio.create_task(asyncio.to_thread(jobs.Worker(path).serve, once=True))
                    try:
                        self.assertTrue(await asyncio.to_thread(seen.wait, 3))
                        other = await turn("What is 9 * 7?")
                        self.assertEqual(other["answer"], "63")
                        self.assertIn("is running: searching", (await turn("How is the research going?"))["answer"])
                        queued = await turn("Queue a search for the launch date of Artemis I.")
                        self.assertIn("Cancelled", (await turn("Could you call off the Artemis research?"))["answer"])
                        self.assertEqual(jobs.get(path, queued["task"]["id"])["status"], "cancelled")
                        self.assertFalse(worker.done())
                    finally:
                        release.set()
                        await worker
                    finished = await turn("What did you finish?")
                    self.assertIn("finished", finished["answer"])
                    job = await (await client.get(f"/api/jobs/{job_id}")).json()
                    self.assertEqual((job["status"], [s["step"] for s in job["steps"]]), ("completed", ["search", "select"]))
                    self.assertEqual(job["result"]["sources"][0]["quote"], QUOTE)
                    self.assertEqual(job["result"]["sources"][0]["url"], URL)
                    turns = await (await client.get(f"/api/conversations/{conversation}")).json()
                    self.assertEqual(turns["turns"][0]["task"], {"id": job_id, "kind": jobs.KIND, "status": "completed"})
                    before = len(jobs.recent(path))
                    foreground = await turn("When was Python 3.14.0 released? Use python.org.")
                    self.assertEqual((foreground["route"], foreground["answer"], len(jobs.recent(path))), ("web", QUOTE, before))
                    self.assertEqual(len(requests), 2)

    async def test_without_a_tavily_key_research_is_refused_up_front_and_the_worker_says_why(self):
        with TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "jobs.sqlite")
            routes = voice_server.JobRoutes(path)
            with patch.object(voice_server.agent, "web_available", return_value=False):
                refused = await routes.submit(request({"question": "Latest Artemis news?"}))
            self.assertEqual(refused.status, 503)
            self.assertIn("isn't configured", json.loads(refused.text)["error"])
            self.assertEqual(jobs.recent(path), [], "nothing queued that cannot run")
            job_id = jobs.submit(path, "Latest Artemis news?")  # e.g. queued before the key was removed
            with patch.object(jobs.research, "api_key", side_effect=ValueError("Configure ME4_TAVILY_API_KEY")):
                jobs.Worker(path).serve(once=True)
            job = jobs.get(path, job_id)
            self.assertEqual((job["status"], job["error"]["code"], job["error"]["message"]),
                             ("failed", "web_not_configured", jobs.WEB_NOT_CONFIGURED))
            self.assertTrue(job["error"]["retryable"], "retry works once a key is added")

    async def test_submit_returns_queued_id_without_calling_providers(self):
        with TemporaryDirectory() as tmp:
            routes = voice_server.JobRoutes(str(Path(tmp) / "jobs.sqlite"))
            with patch.object(jobs.research, "gather") as gather, patch.object(jobs.research, "select") as select, \
                    patch.object(voice_server.agent, "web_available", return_value=True):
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
