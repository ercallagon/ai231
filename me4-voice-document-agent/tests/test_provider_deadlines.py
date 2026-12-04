"""Total deadlines on the provider route (a real local server that is slow or trickles), the one fresh attempt,
the router's recovery, and side-by-side document searches in an agent step. Mock provider: no external calls."""
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import threading
from time import perf_counter, sleep
import unittest
from unittest.mock import patch

from me4_voice import agent, agent_loop, openrouter
from me4_voice.index import ingest

REPLY = {"choices": [{"finish_reason": "stop", "message": {"content": "{}"}}], "usage": {"cost": 0.0001}}


class Provider(BaseHTTPRequestHandler):
    plan, served = [], 0

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        kind = type(self).plan.pop(0) if type(self).plan else "ok"
        type(self).served += 1
        try:
            if kind == "refuse":
                self.send_response(429)
                self.end_headers()
                return
            if kind == "silent":
                sleep(1.5)
                return
            self.send_response(200)
            self.end_headers()
            if kind in {"trickle", "keepalive"}:  # a byte at a time keeps any socket timeout from ever firing
                for _ in range(30):
                    self.wfile.write(b" " if kind == "trickle" else b": OPENROUTER PROCESSING\n")
                    self.wfile.flush()
                    sleep(0.1)
                return
            if kind == "stream-stall":
                chunk = {"choices": [{"delta": {"content": "Hel"}}]}
                self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
                for _ in range(30):
                    self.wfile.write(b": still\n")
                    self.wfile.flush()
                    sleep(0.1)
                return
            if kind == "stream-ok":
                chunk = {"choices": [{"delta": {"content": "Hello"}, "finish_reason": "stop"}], "usage": {"cost": 1e-4}}
                self.wfile.write(f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n".encode())
                return
            self.wfile.write(json.dumps(REPLY).encode())
        except OSError:
            pass

    def log_message(self, *args):
        pass


class DeadlineTests(unittest.TestCase):
    def setUp(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.enterContext(patch.dict(os.environ, {
            "ME4_OPENROUTER_BASE": f"http://127.0.0.1:{server.server_port}/v1", "ME4_OPENROUTER_API_KEY": "test",
            "no_proxy": "127.0.0.1"}))
        self.enterContext(patch.object(openrouter, "ROUTE_DEADLINES", (0.4, 0.8)))
        Provider.plan, Provider.served = [], 0

    def route(self):
        return openrouter.request_completion("p", "c", "swift_route", {})

    def test_a_trickling_reply_is_cut_at_the_deadline_and_asked_once_more(self):
        Provider.plan = ["trickle"]
        started = perf_counter()
        data, _ = self.route()
        self.assertEqual((data["usage"], Provider.served), ({"cost": 0.0001}, 2))
        self.assertLess(perf_counter() - started, 1.2)

    def test_two_slow_attempts_end_in_a_timeout_within_the_total(self):
        Provider.plan = ["silent", "trickle"]
        started = perf_counter()
        with self.assertRaises(RuntimeError) as caught:
            self.route()
        self.assertEqual((caught.exception.cause, Provider.served), ("timeout", 2))
        self.assertLess(perf_counter() - started, 2.0)

    def test_a_refusal_is_never_repeated(self):
        Provider.plan = ["refuse"]
        with self.assertRaises(RuntimeError) as caught:
            self.route()
        self.assertEqual((caught.exception.cause, Provider.served), ("rate_limited", 1))

    def test_a_silent_stream_is_retried_but_a_heard_one_is_not_repeated(self):
        heard = []
        Provider.plan = ["keepalive", "stream-ok"]
        data, _ = openrouter.stream_completion("p", "c", "swift_route", {}, heard.append)
        self.assertEqual((data["choices"][0]["message"]["content"], heard, Provider.served), ("Hello", ["Hello"], 2))
        heard.clear()
        Provider.plan, Provider.served = ["stream-stall"], 0
        with self.assertRaises(RuntimeError) as caught:
            openrouter.stream_completion("p", "c", "swift_route", {}, heard.append)
        self.assertEqual((caught.exception.cause, heard, Provider.served), ("timeout", ["Hel"], 1))

    def corpus(self):
        base = Path(self.enterContext(TemporaryDirectory())).resolve()
        (base / "docs").mkdir()
        (base / "docs" / "pump.md").write_text("# Pump\n\nThe amber pump restart waits forty seconds after a fault.\n")
        with closing(sqlite3.connect(base / "index.sqlite")) as db, db:
            ingest(db, base / "docs")
        return base / "index.sqlite"

    def test_a_dead_router_still_answers_from_strong_local_evidence_or_says_it_is_slow(self):
        db = self.corpus()
        asked = []
        local = lambda *args, **kwargs: (asked.append(args[1]), agent.outcome("answered", "Forty seconds."))[1]
        with patch.object(agent, "ask_sync", side_effect=local), patch.object(agent, "fast_documents",
                                                                               return_value=None):
            Provider.plan = ["silent", "silent"]
            result = agent.turn(db, "Tell me how long the amber pump restart waits", web=False)
            self.assertEqual((result["route"], result["status"]), ("documents", "answered"))
            self.assertEqual(result["model_errors"], ["timeout", "timeout"])
        Provider.plan = ["silent", "silent", "silent", "silent"]
        result = agent.turn(db, "What should we cook tonight?", web=False)
        self.assertEqual(result["status"], "abstained")


class DirectBuildTests(unittest.TestCase):
    def test_only_a_build_command_with_named_evidence_skips_the_router(self):
        for command in ("Build a website from my uploaded report.",
                        "Please create a dashboard from the indexed spreadsheet",
                        "Research Mars rovers online and build a website about them"):
            self.assertTrue(agent.direct_build(command), command)
        for other in ("How do I make a website from my uploaded report?", "Build a website about otters.",
                      "What does my report say about the website?", "Create a repository called demo.",
                      "Research the history of the web."):
            self.assertFalse(agent.direct_build(other), other)

    def test_a_direct_build_reaches_the_agent_without_a_routing_call(self):
        done = agent.outcome("answered", "queued")
        with TemporaryDirectory() as base, patch.object(agent, "compose", return_value=done) as compose, \
                patch.object(openrouter, "post", side_effect=AssertionError("routed")):
            result = agent.turn(Path(base) / "none.sqlite", "Build a website from my uploaded report.", web=False)
        self.assertEqual((result["route"], result["status"], compose.call_count), ("agent", "answered", 1))


class SourceReferenceTests(unittest.TestCase):
    def test_an_exact_returned_location_is_not_a_figure_in_either_order(self):
        state = agent_loop.Loop("unused", web=False)
        state.sources = [{"path": "/x/docs/review.pptx", "locator": "slide 2", "quote": "Headcount reached 142."}]
        state.ground("Headcount reached 142.")
        for goal in ("Headcount reached 142 (review.pptx, slide 2).",
                     "Headcount reached 142 (Source: slide 2 of /x/docs/review.pptx)."):
            self.assertEqual(state.unverified(state.site_goal_facts(goal), ""), set(), goal)
        for goal in ("Headcount reached 142 (slide 7 of review.pptx).", "There are 2 offices (slide 2 of review.pptx).",
                     "Headcount reached 142 (slide 2 of other.pptx).", "Revenue was 142, up from slide 2 levels."):
            self.assertTrue(state.unverified(state.site_goal_facts(goal), ""), goal)


class ParallelSearchTests(unittest.TestCase):
    def loop(self):
        return agent_loop.Loop("unused", web=False)

    def test_one_steps_searches_run_together_and_keep_their_order_and_guards(self):
        running, peak, calls = [], [0], []

        def ask(db, query, model, **kwargs):
            calls.append(query)
            running.append(query)
            peak[0] = max(peak[0], len(running))
            sleep(0.2)
            running.remove(query)
            return agent.outcome("answered", f"about {query}") | {"usage": {"cost": 0.001}}

        state = self.loop()
        with patch.object(agent, "ask_sync", side_effect=ask), patch.object(agent, "visual_answers_enabled",
                                                                           return_value=False):
            started = perf_counter()
            state.prefetch(["alpha", "beta", "gamma", "beta"])
            outputs = [state.use("search_documents", {"query": q}, "question") for q in ("alpha", "beta", "gamma")]
            elapsed = perf_counter() - started
            repeated = state.use("search_documents", {"query": "alpha"}, "question")
        self.assertEqual([o["answer"] for o in outputs], ["about alpha", "about beta", "about gamma"])
        self.assertEqual((sorted(calls), peak[0]), (["alpha", "beta", "gamma"], 3))
        self.assertLess(elapsed, 0.45)
        self.assertEqual((repeated["answer"], len(state.tool_usage)), ("about alpha", 3), "a repeat is not paid again")

    def test_an_abstained_search_may_be_asked_again(self):
        state = self.loop()
        with patch.object(agent, "ask_sync", return_value=agent.outcome("abstained", "no", "insufficient_evidence")) as ask:
            for _ in range(2):
                state.use("search_documents", {"query": "alpha"}, "question")
        self.assertEqual(ask.call_count, 2)


if __name__ == "__main__":
    unittest.main()
