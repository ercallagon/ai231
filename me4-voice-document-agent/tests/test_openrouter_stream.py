"""openrouter.stream_completion against a loopback server-sent-events endpoint (offline)."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
import time
import unittest
from unittest.mock import patch

from me4_voice import agent, openrouter

REPLY = json.dumps({"route": "direct", "answer": "Tides follow the moon. They rise twice a day.", "document_query": ""})


class Server:
    def __init__(self, status=200, events=(), gap=0.0):
        self.bodies, server = [], self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                server.bodies.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                self.send_response(status)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                for event in events:
                    self.wfile.write(event.encode())
                    self.wfile.flush()
                    time.sleep(gap)

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.http.server_port}/api/v1/chat/completions"

    def close(self):
        self.http.shutdown()
        self.http.server_close()


def sse(reply, size=9):
    chunks = [reply[i:i + size] for i in range(0, len(reply), size)]
    events = [": OPENROUTER PROCESSING\n\n"]
    events += [f"data: {json.dumps({'choices': [{'delta': {'content': c}, 'finish_reason': None}]})}\n\n"
               for c in chunks]
    events.append(f"data: {json.dumps({'choices': [{'delta': {}, 'finish_reason': 'stop'}]})}\n\n")
    events.append(f"data: {json.dumps({'choices': [], 'usage': {'total_tokens': 42, 'cost': 0.00001}})}\n\n")
    return events + ["data: [DONE]\n\n"]


class StreamCompletionTests(unittest.TestCase):
    def serve(self, **options):
        server = Server(**options)
        self.addCleanup(server.close)
        self.enterContext(patch.object(openrouter, "URL", server.url))
        self.enterContext(patch.object(openrouter, "api_key", return_value="loopback-only"))
        return server

    def test_text_arrives_as_it_streams_and_the_result_matches_a_whole_completion(self):
        server, seen = self.serve(events=sse(REPLY), gap=0.02), []
        started = time.perf_counter()
        completion, ms = openrouter.stream_completion(agent.ROUTE_PROMPT, "{}", "swift_route", agent.ROUTE_SCHEMA,
                                                      lambda text: seen.append((time.perf_counter(), text)))
        self.assertEqual(completion["choices"], [{"finish_reason": "stop", "message": {"content": REPLY}}])
        self.assertEqual(completion["usage"], {"total_tokens": 42, "cost": 0.00001}, "metered with cost")
        self.assertEqual(seen[-1][1], REPLY)
        self.assertLess(seen[0][0] - started, ms / 1000 - 0.1, "the first text arrived well before the end")
        whole = openrouter.completion_body(agent.ROUTE_PROMPT, "{}", "swift_route", agent.ROUTE_SCHEMA, 1024)
        self.assertEqual(server.bodies, [whole | {"stream": True}], "the qualified body, pinned route, plus stream")
        streamed = [agent.streamed_answer(text) for _, text in seen]
        self.assertEqual([t for t in streamed if t][-1], ("Tides follow the moon. They rise twice a day.", True))

    def test_every_request_keeps_the_model_and_falls_back_only_from_ai_studio_to_vertex(self):
        policy = {"order": ["google-ai-studio", "google-vertex"], "only": ["google-ai-studio", "google-vertex"],
                  "allow_fallbacks": True, "require_parameters": True}
        server = self.serve(events=sse(REPLY))
        openrouter.stream_completion(agent.ROUTE_PROMPT, "{}", "swift_route", agent.ROUTE_SCHEMA, lambda text: None)
        sent = []
        with patch.object(openrouter, "post", side_effect=lambda body, timeout: (sent.append(body), ({}, 1.0))[1]):
            openrouter.request_completion("p", "c", "n", {"type": "object"})
            openrouter.request_tools([{"role": "user", "content": "q"}], [])
        for body in server.bodies + sent:
            self.assertEqual((body["model"], body["provider"]), ("google/gemini-3.1-flash-lite", policy))

    def test_a_failure_is_one_request_and_a_plain_error(self):
        for options in ({"status": 500}, {"events": ['data: {"error": {"message": "provider detail"}}\n\n']}):
            with self.subTest(options=options):
                server = self.serve(**options)
                with self.assertRaises(RuntimeError) as raised:
                    openrouter.stream_completion("p", "{}", "swift_route", agent.ROUTE_SCHEMA, lambda _: None)
                self.assertEqual(len(server.bodies), 1)
                self.assertNotIn("provider detail", str(raised.exception))

    def test_a_provider_refusal_keeps_only_its_cause_code_for_the_turn(self):
        from contextlib import closing
        import sqlite3
        import tempfile
        from pathlib import Path
        from me4_voice.index import ingest

        refusal = json.dumps({"error": {"message": "Provider returned error", "metadata": {
            "raw": "User location is not supported for the API use. account-detail-123"}}})
        server = self.serve(status=400, events=[refusal])
        with self.assertRaises(RuntimeError) as raised:
            openrouter.request_completion("p", "{}", "swift_route", agent.ROUTE_SCHEMA)
        self.assertEqual(str(raised.exception), "OpenRouter returned HTTP 400 (provider_location_refused).")
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "docs").mkdir()
            (Path(tmp) / "docs" / "note.md").write_text("# Note\n\nThe pump runs at 6 bar.\n")
            with closing(sqlite3.connect(Path(tmp) / "index.sqlite")) as connection:
                ingest(connection, Path(tmp) / "docs")
            with self.assertRaises(RuntimeError) as routed:  # the router failed: the caller reports it
                agent.turn(str(Path(tmp) / "index.sqlite"), "Tell me a fact about tides.", web=False)
        self.assertEqual(routed.exception.model_errors, ["provider_location_refused"])
        self.assertNotIn("account-detail", str(routed.exception), "no provider text is kept")
        self.assertEqual(len(server.bodies), 2, "one request each: no retry")
        self.assertIsNone(openrouter.FAILURES.get(), "the collector is reset after the turn")

        def caught(*args, **kwargs):  # an agent step failed and the turn abstained, as the harnesses do
            try:
                openrouter.request_tools([{"role": "user", "content": "x"}], [])
            except RuntimeError:
                return agent.outcome("abstained", "The language model was unavailable.", "model_unavailable")
        with patch.object(agent, "routed_turn", side_effect=caught):
            self.assertEqual(agent.turn("db", "q")["model_errors"], ["provider_location_refused"])
        with patch.object(agent, "routed_turn", return_value=agent.outcome("answered", "ok")):
            self.assertNotIn("model_errors", agent.turn("db", "q"))


if __name__ == "__main__":
    unittest.main()
