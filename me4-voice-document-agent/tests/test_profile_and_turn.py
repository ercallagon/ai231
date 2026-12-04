"""The owner's local profile, personal-site requests, the whole-turn deadline and the context report (synthetic)."""
import json
import os
from pathlib import Path
import socket
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from me4_voice import agent, index, openrouter, profile, research, site_task

SYNTHETIC = {"display_name": "Mira Tallis", "current_role": "Hydrology technician",
             "background": "Eight years of reservoir monitoring", "preferences": ["metric units"],
             "home_address": "1 Secret Lane"}


class WithProfile(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file = Path(folder.name) / "profile.json"
        self.file.write_text(json.dumps(SYNTHETIC))
        self.file.chmod(0o600)
        self.db = Path(folder.name) / "none.sqlite"
        patcher = patch.dict(os.environ, {"ME4_PROFILE": str(self.file)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_only_named_fields_from_a_private_file(self):
        self.assertNotIn("home_address", profile.load())
        self.file.chmod(0o644)
        self.assertEqual(profile.load(), {})

    def test_identity_question_is_answered_without_a_model(self):
        with patch.object(openrouter, "post", side_effect=AssertionError("no model")):
            result = agent.turn(self.db, "What is my name?", web=False)
        self.assertIn("Mira Tallis", result["answer"])
        self.assertNotIn("Secret Lane", result["answer"])
        later = agent.recent_context([{"user": "What is my name?", "swift": result["answer"], "route": result["route"]}])
        self.assertNotIn("Mira", json.dumps(later))

    def test_personal_site_is_queued_with_known_facts_and_no_routing_call(self):
        jobs = []

        def submit(task):
            jobs.append(task)
            return {"id": "st-1", "kind": "site_task", "status": "queued", "request": task}

        with patch.object(openrouter, "post", side_effect=AssertionError("no model")):
            result = agent.turn(self.db, "Create my personal website", web=False, tasks=submit)
        self.assertEqual(result["route"], "task")
        self.assertIn("Mira Tallis", jobs[0]["goal"])
        self.assertIn("Hydrology technician", jobs[0]["goal"])
        self.assertNotIn("Secret Lane", jobs[0]["goal"])
        self.assertFalse(jobs[0]["publish"])
        self.assertEqual(site_task.site_title(jobs[0]["goal"]), "My personal website")

    def test_other_sites_do_not_receive_the_profile(self):
        for request in ("Build a website about bees", "Make me a website about bees",
                        "Create my website about tide tables", "Build a bakery website"):
            self.assertEqual(profile.site_goal("goal", request, 2000), "goal", request)
        for request in ("Create my personal website", "Build me a portfolio", "Make a website about me"):
            self.assertIn("Mira Tallis", profile.site_goal("goal", request, 2000), request)


class TurnDeadline(unittest.TestCase):
    def test_remaining_time_bounds_each_attempt_and_background_calls_keep_their_limits(self):
        self.assertEqual(openrouter.within(120), 120)
        with patch.dict(os.environ, {"ME4_TURN_DEADLINE_S": "5"}):
            token = openrouter.start_turn()
        try:
            self.assertLessEqual(openrouter.within(120), 5)
            self.assertEqual(openrouter.within(1), 1)
        finally:
            openrouter.TURN_END.reset(token)

    def test_spent_turn_dispatches_nothing(self):
        token = openrouter.TURN_END.set(0.0)
        try:
            with patch.object(openrouter, "Deadline", side_effect=AssertionError("dispatched")), patch.object(
                    openrouter, "api_key", return_value="k"):
                with self.assertRaises(RuntimeError) as caught:
                    openrouter.post({"messages": []}, 20)
                self.assertEqual(caught.exception.cause, "timeout")
                with patch.object(research, "api_key", return_value="k"), self.assertRaises(research.SearchError):
                    research.search("anything")
        finally:
            openrouter.TURN_END.reset(token)

    def test_slow_drip_reply_ends_with_the_turn(self):
        server = socket.socket()
        server.bind(("127.0.0.1", 0))
        server.listen(4)
        self.addCleanup(server.close)

        def drip():
            try:
                client, _ = server.accept()
                client.recv(65536)
                client.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 1000\r\n\r\n")
                for _ in range(100):
                    time.sleep(0.1)
                    client.sendall(b" ")
            except OSError:
                pass

        threading.Thread(target=drip, daemon=True).start()
        base = f"http://127.0.0.1:{server.getsockname()[1]}/v1"
        with patch.dict(os.environ, {"ME4_OPENROUTER_BASE": base, "ME4_TURN_DEADLINE_S": "1.5"}), \
                patch.object(openrouter, "api_key", return_value="k"):
            token = openrouter.start_turn()
            started = time.perf_counter()
            try:
                with self.assertRaises(RuntimeError):
                    openrouter.send({"messages": []}, (20, 25))
            finally:
                openrouter.TURN_END.reset(token)
        self.assertLess(time.perf_counter() - started, 4)

    def test_long_prose_passages_reach_the_model_and_table_groups_stay_short(self):
        text = "word " * 2000
        self.assertEqual(len(index.excerpt({"path": "/d/book.pdf", "text": text})["text"]), 6000)
        self.assertEqual(len(index.excerpt({"path": "/d/rows.CSV", "text": text})["text"]), 3000)

    def test_context_report(self):
        report = openrouter.context_report([{"name": "swift_route", "bytes": 10, "input_tokens": 2000},
                                            {"name": "tools", "bytes": 10, "input_tokens": 25_000}])
        self.assertTrue(report["over_budget"])
        self.assertEqual(report["input_tokens"], 27_000)


if __name__ == "__main__":
    unittest.main()
