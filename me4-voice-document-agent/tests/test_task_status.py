"""Natural task awareness and lifecycle reliability (durable jobs database; provider doubles only)."""

import asyncio
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

from me4_voice import agent, jobs, site_task, task_status  # noqa: E402
from me4_voice.index import EVIDENCE_SCHEMA  # noqa: E402


def make(path, kind, request, status, inflight=None, done_steps=(), **fields):
    job_id = jobs.submit_task(path, kind, request)
    with jobs.connect(path) as db:
        jobs.update(db, job_id, status=status, inflight=inflight, **fields)
        for step in done_steps:
            db.execute("INSERT INTO job_steps (job_id, step, status, attempts, started_at, finished_at) "
                       "VALUES (?,?,?,?,?,?)", (job_id, step, "done", 1, 1.0, 2.0))
    return job_id


class Corpus(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.db = str(self.tmp / "jobs.sqlite")
        jobs.initialize(self.db)
        site = lambda goal: {"goal": goal, "conversation_id": "conv-a"}  # noqa: E731
        self.research = make(self.db, "web_research", {"question": "Who won the 2026 Tour de France?"}, "queued")
        result = {"answer": "Built", "manifest": [{"path": "index.html"}, {"path": "style.css"}],
                  "tests": {"passed": True, "checks_run": 2, "checks_passed": 2}}
        self.moon = make(self.db, "site_task", site("Moon phase page"), "completed", result=json.dumps(result))
        self.recipe = make(self.db, "site_task", site("Recipe card app"), "running", inflight="push",
                           done_steps=("generate", "test", "plan", "repository"))
        jobs.recover(self.db)  # the worker died mid-push: the recipe app is interrupted with an unknown write
        self.tide = make(self.db, "site_task", site("Tide clock website with a Next tide button"), "running",
                         inflight="test", done_steps=("generate",))  # the restarted worker is running it
        self.cancelled = make(self.db, "web_research", {"question": "Rainfall in Cebu last week"}, "cancelled")
        self.desk = task_status.Desk(self.db, "conv-a")

    def ask(self, text, desk=None):
        command = task_status.command(text)
        self.assertIsNotNone(command, text)
        return (desk or self.desk).run(*command, fast=True, question=text)


class TaskStatusTests(Corpus):
    def test_task_phrases_and_what_must_never_touch_tasks(self):
        cases = {"What's running?": ("status", ""), "Hey Swift, how's the website going?": ("status", "website"),
                 "What did you finish?": ("finished", ""), "Stop that task": ("cancel", "task"),
                 "cancel the tide clock website": ("cancel", "tide clock website"),
                 "Continue the last task.": ("continue", "last task"), "resume the research": ("continue", "research")}
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(task_status.command(text), expected)
        for text in ("stop", "Stop talking", "never mind", "stop it", "cancel", "What's the weather?",
                     "Build a website about tides"):
            with self.subTest(text=text):
                self.assertIsNone(task_status.command(text))
        self.assertIsNone(self.ask("How is the economy doing?"), "unknown references fall through to the router")

    def test_status_is_truthful_about_unfinished_work(self):
        answer = self.ask("What's running?")["answer"]
        self.assertIn("“Tide clock website with a Next tide button” is running: testing it in a browser, 1 step done.",
                      answer)
        self.assertIn("“Who won the 2026 Tour de France?” is queued", answer)
        self.assertIn("“Recipe card app” was interrupted while pushing the commit. It is not finished", answer)
        self.assertNotIn("Moon phase", answer)
        self.assertNotIn("finished and", answer)
        website = self.ask("How's the website going?")
        self.assertEqual([t["id"] for t in website["tasks"]], [self.tide, self.recipe])

    def test_the_newest_completed_task_leads_over_older_unfinished_ones(self):
        """Pi 1.3.10: a site task failed its checks, a newer one completed, and "How's the website going?" answered
        only about the failed one. With nothing running, the newest task leads (as ME3 lists newest first)."""
        db = str(self.tmp / "newest.sqlite")
        jobs.initialize(db)
        make(db, "site_task", {"goal": "Water-saving tips page", "conversation_id": "c"}, "failed",
             error=json.dumps({"step": "retest", "message": "Check 3 failed"}))
        result = {"answer": "Built", "manifest": [{"path": "index.html"}],
                  "tests": {"passed": True, "checks_run": 2, "checks_passed": 2}}
        make(db, "site_task", {"goal": "Kestrel-64 relay page", "conversation_id": "c"}, "completed",
             result=json.dumps(result))
        reply = self.ask("How's the website going?", task_status.Desk(db, "c"))
        self.assertTrue(reply["answer"].startswith(task_status.describe(next(
            job for job in jobs.overview(db) if job["status"] == "completed"))), reply["answer"])
        self.assertIn("Kestrel", reply["answer"])
        self.assertIn("Water", reply["answer"], "the older failure is still reported, after it")
        self.assertEqual([t["status"] for t in reply["tasks"]], ["completed", "failed"])
        running = self.ask("How's the website going?")  # the shared corpus: live work still leads
        self.assertNotIn("Moon", running["answer"].split(".")[0])

    def test_finished_lists_only_completed_work_and_names_the_rest(self):
        answer = self.ask("What did you finish?")["answer"]
        self.assertTrue(answer.startswith("The site task “Moon phase page” is finished: 2 files built and tested, "
                                          "2 of 2 behaviour checks passed. It is not published."), answer)
        self.assertIn("Not finished:", answer)
        self.assertIn("“Rainfall in Cebu last week” was cancelled and is not finished.", answer)
        self.assertNotIn("Tour de France", answer.split("Not finished:")[0])

    def test_one_verified_file_uses_singular_status(self):
        job = jobs.get(self.db, self.moon)
        job["result"]["manifest"] = [{"path": "index.html"}]
        self.assertIn("1 file built and tested", task_status.describe(job))

    def test_explicit_stop_is_scoped_and_never_guesses(self):
        ambiguous = self.ask("Stop that task")
        self.assertEqual(ambiguous["reason"], "ambiguous_task")
        self.assertEqual(jobs.get(self.db, self.tide)["cancel_requested"], False)
        stopped = self.ask("Stop the website task")
        self.assertIn("“Tide clock website with a Next tide button” to stop", stopped["answer"])
        self.assertTrue(jobs.get(self.db, self.tide)["cancel_requested"])
        self.assertEqual(jobs.get(self.db, self.recipe)["status"], "interrupted", "older unfinished work untouched")
        self.assertEqual(jobs.get(self.db, self.research)["status"], "queued")
        self.assertIn("is stopping at its next step", self.ask("How's the tide clock going?")["answer"])
        research = self.ask("cancel the research")
        self.assertIn("Cancelled the research task “Who won the 2026 Tour de France?”", research["answer"])

    def test_continue_resumes_the_interrupted_task_and_reuses_finished_steps(self):
        reply = self.ask("Continue the last task")
        self.assertIn("Continuing the site task “Recipe card app”", reply["answer"])
        self.assertIn("read back before any step is repeated", reply["answer"])
        job = jobs.get(self.db, self.recipe)
        self.assertEqual(job["status"], "queued")
        self.assertEqual([s["step"] for s in job["steps"]], ["generate", "test", "plan", "repository"])

    def test_awareness_survives_restart_and_a_new_conversation(self):
        later = task_status.Desk(self.db, "conv-after-session-timeout")
        self.assertIn("Tide clock", self.ask("What's running?", later)["answer"])
        self.assertEqual(later.context()[0].keys(), {"kind", "status", "about"}, "the router never sees task IDs")

    def test_two_workers_never_claim_the_same_job(self):
        for number in range(12):
            jobs.submit(self.db, f"Question {number}?")
        claimed, barrier = [], threading.Barrier(4)

        def claim_all():
            worker = jobs.Worker(self.db, handlers={})
            barrier.wait()
            while (row := worker.claim()) is not None:
                claimed.append(row["id"])

        threads = [threading.Thread(target=claim_all) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(len(claimed), len(set(claimed)))
        self.assertEqual(len(claimed), 13, "twelve new questions plus the queued research")


class AgentTaskTests(Corpus):
    def setUp(self):
        super().setUp()
        self.docs = self.tmp / "documents.sqlite"
        with closing(sqlite3.connect(self.docs)) as conn, conn:
            conn.execute(EVIDENCE_SCHEMA)
        self.enterContext(patch.object(agent, "web_available", return_value=False))

    def reply(self, **fields):
        value = {"route": "task_status", "answer": "", "document_query": "", "web_clause": 0, "task_goal": "",
                 "task_publish": False, "task_edit": False, "action": "", "action_value": "", "task_op": "",
                 "task_ref": ""} | fields
        return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(value)}}], "usage": {}}, 2.0

    def test_fresh_turn_cannot_resume_a_previous_job_even_if_router_requests_it(self):
        with patch.object(agent.openrouter, "request_completion",
                          return_value=self.reply(task_op="continue", task_ref="recipe")):
            response = agent.turn(str(self.docs), "Check the repository settings.", desk=self.desk)
        self.assertEqual(response["reason"], "continue_required")
        self.assertEqual(jobs.get(self.db, self.recipe)["status"], "interrupted")
        response = agent.turn(str(self.docs), "Could you resume the recipe task?", desk=self.desk)
        self.assertEqual(response["tasks"][0]["id"], self.recipe)
        self.assertEqual(jobs.get(self.db, self.recipe)["status"], "queued")

    def test_common_phrases_need_no_model_and_paraphrases_use_the_router(self):
        with patch.object(agent.openrouter, "request_completion", side_effect=AssertionError("model called")):
            fast = agent.turn(str(self.docs), "what's running", desk=self.desk)
        self.assertEqual(fast["route"], "task_status")
        with patch.object(agent.openrouter, "request_completion",
                          return_value=self.reply(task_op="status", task_ref="moon")) as router:
            routed = agent.turn(str(self.docs), "is that moon thing done yet?", desk=self.desk)
        self.assertIn("“Moon phase page” is finished", routed["answer"])
        sent = json.loads(router.call_args.args[1])["recent_tasks"]
        self.assertEqual({t["status"] for t in sent}, {"running", "interrupted", "completed", "cancelled", "queued"})
        self.assertNotIn(self.tide, json.dumps(sent))
        for bad in (self.reply(task_op=""), self.reply(route="direct", answer="ok", task_op="cancel")):
            with patch.object(agent.openrouter, "request_completion", return_value=bad):
                self.assertEqual(agent.turn(str(self.docs), "hmm", desk=self.desk)["route"], "clarify")
        self.assertFalse(jobs.get(self.db, self.tide)["cancel_requested"])


try:
    from me4_voice import voice_server
except ImportError:
    voice_server = None


@unittest.skipIf(voice_server is None, "voice requirements not installed")
class CancelConfirmationTests(AgentTaskTests):
    """Live A/B regression (2026-11-24): with a build just requested, the real router chose cancel for dismissals.
    Swift now stops work only on an explicit request, or on yes to its own question."""

    def routed(self, question, history=None, **fields):
        with patch.object(agent.openrouter, "request_completion", return_value=self.reply(**fields)) as model:
            result = agent.turn(str(self.docs), question, desk=self.desk, history=history or [])
        return result, model.call_count

    def test_dismissals_routed_as_cancel_only_ask_and_nothing_stops(self):
        for question in ("Okay, stop.", "Never mind, forget that.", "Ignore what I just said.", "Actually, don't bother.",
                         "No, leave it."):
            with self.subTest(question=question):
                result, _ = self.routed(question, task_op="cancel", task_ref="")
                self.assertEqual((result["route"], result["reason"]), ("clarify", "confirm_cancel"))
                self.assertTrue(result["answer"].startswith("Should I stop the site task “Tide clock website"))
                self.assertEqual(jobs.get(self.db, self.tide)["cancel_requested"], 0, "nothing was stopped")

    def test_yes_to_swifts_own_question_stops_exactly_that_task(self):
        asked, _ = self.routed("Okay, stop.", task_op="cancel", task_ref="")
        history = [{"user": "Okay, stop.", "swift": asked["answer"], "status": asked["status"]}]
        for no in ("No.", "No, keep going."):
            with self.subTest(no=no):
                kept, _ = self.routed(no, history, route="direct", answer="Okay.")
                self.assertEqual(jobs.get(self.db, self.tide)["cancel_requested"], 0)
        with patch.object(agent.openrouter, "request_completion", side_effect=AssertionError("model called")):
            done = agent.turn(str(self.docs), "Yes, please.", desk=self.desk, history=history)
        self.assertEqual(done["route"], "task_status")
        self.assertIn("Tide clock website", done["answer"])
        self.assertEqual(jobs.get(self.db, self.tide)["cancel_requested"], 1)
        again = agent.turn(str(self.docs), "Yes.", desk=self.desk, history=history)
        self.assertEqual(again["answer"], "That task isn't running any more, so there's nothing to stop.")

    def test_explicit_requests_still_stop_and_yes_alone_never_does(self):
        result, calls = self.routed("Please scrap the tide clock thing I asked for", task_op="cancel",
                                    task_ref="tide clock")
        self.assertEqual((result["route"], calls), ("task_status", 1))
        self.assertEqual(jobs.get(self.db, self.tide)["cancel_requested"], 1)

    def test_yes_without_swifts_question_is_routed_normally(self):
        history = [{"user": "Is it raining?", "swift": "I can't check that.", "status": "answered"}]
        result, calls = self.routed("Yes.", history, route="direct", answer="Okay.")
        self.assertEqual((result["route"], calls), ("direct", 1))
        self.assertEqual(jobs.get(self.db, self.tide)["cancel_requested"], 0)


class InterruptedTurnTests(unittest.IsolatedAsyncioTestCase):
    async def test_interrupting_the_reply_never_cancels_the_task_it_started(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        docs, db = Path(tmp) / "documents.sqlite", str(Path(tmp) / "jobs.sqlite")
        with closing(sqlite3.connect(docs)) as conn, conn:
            conn.execute(EVIDENCE_SCHEMA)
        app = voice_server.build_app(docs, jobs_db=db)
        voice = next(r.handler.__self__ for r in app.router.routes() if getattr(r.handler, "__name__", "") == "agent_query")
        started = threading.Event()
        task_route = AgentTaskTests.reply(None, route="task", task_goal="A tide clock page")

        def slow_router(*args, **kwargs):
            started.set()
            threading.Event().wait(0.3)  # the user barges in while Swift is still thinking
            return task_route

        with patch.object(agent, "web_available", return_value=False), \
                patch.object(agent.openrouter, "request_completion", side_effect=slow_router):
            turn = asyncio.create_task(voice.agent_turn("Build a tide clock page", conversation="conv-voice"))
            await asyncio.to_thread(started.wait, 2)
            turn.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await turn
            await asyncio.sleep(0.5)
        [job] = jobs.recent(db)
        self.assertEqual((job["kind"], job["status"], job["request"]["conversation_id"]),
                         ("site_task", "queued", "conv-voice"))
        with patch.object(agent.openrouter, "request_completion", side_effect=AssertionError("model called")):
            status = await voice.agent_turn("What's running?", conversation="conv-later")
        self.assertIn("“Tide clock page” is queued", status["answer"])
        self.assertEqual(site_task.KIND, job["kind"])
