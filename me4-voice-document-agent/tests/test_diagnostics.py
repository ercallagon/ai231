"""Failed requests are diagnosable from the journal without logging questions or document text."""
from contextlib import closing, redirect_stderr
import io
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from aiohttp.test_utils import TestClient, TestServer

from me4_voice import agent, voice_server
from me4_voice.index import EVIDENCE_SCHEMA

SECRET_QUESTION = "What is the confidential Lark-79 code?"


class DiagnosticsTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = self.enterContext(TemporaryDirectory())
        db = Path(tmp) / "documents.sqlite"
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute(EVIDENCE_SCHEMA)
        self.enterContext(patch.object(voice_server.openrouter, "api_key", side_effect=ValueError("missing")))
        self.enterContext(patch.object(voice_server.web_research, "api_key", side_effect=ValueError("missing")))
        self.client = TestClient(TestServer(voice_server.build_app(db)))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    async def post(self, error):
        stderr = io.StringIO()
        with patch.object(agent, "turn", side_effect=error), redirect_stderr(stderr):
            response = await self.client.post("/api/turn", json={"question": SECRET_QUESTION})
        lines = [json.loads(line) for line in stderr.getvalue().splitlines() if line.startswith('{"diag"')]
        return response, await response.json(), lines

    async def test_a_failed_turn_returns_its_request_id_and_logs_the_cause(self):
        response, body, lines = await self.post(sqlite3.OperationalError("database is locked"))
        self.assertEqual(response.status, 502)
        self.assertEqual(response.headers["X-Request-ID"], body["request_id"])
        [line] = lines
        self.assertEqual((line["diag"], line["request_id"], line["error_type"], line["error"]),
                         ("turn_failed", body["request_id"], "OperationalError", "database is locked"))
        self.assertIsInstance(line["elapsed_ms"], int)
        self.assertNotIn("Lark", json.dumps(lines))

    async def test_an_application_error_message_is_not_logged(self):
        _, _, [line] = await self.post(ValueError(f"Unsupported quote from {SECRET_QUESTION}"))
        self.assertEqual((line["error_type"], line["error"]), ("ValueError", None))
        self.assertNotIn("Lark", json.dumps(line))

    async def test_successful_turn_uses_the_http_identifier_for_execution(self):
        with patch.object(agent, "turn", return_value=agent.outcome("answered", "OK")) as turn:
            response = await self.client.post("/api/turn", json={"question": "Hello Swift"})
            self.assertEqual(response.status, 200)
        self.assertEqual(turn.call_args.kwargs["operation_id"], response.headers["X-Request-ID"])

    async def test_an_unhandled_error_is_a_diagnosed_500(self):
        response, body, [line] = await self.post(KeyError("boom"))
        self.assertEqual((response.status, line["diag"], line["error_type"], line["path"]),
                         (500, "unhandled", "KeyError", "/api/turn"))
        self.assertEqual(body["request_id"], line["request_id"])
