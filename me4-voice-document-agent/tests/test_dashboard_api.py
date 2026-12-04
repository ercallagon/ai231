from contextlib import closing
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

try:
    from aiohttp.test_utils import TestClient, TestServer
    from me4_voice import voice_server
except ImportError:  # aiohttp is in requirements-voice.txt
    voice_server = None

from me4_voice import jobs
from me4_voice.index import EVIDENCE_SCHEMA

ANSWER = {"status": "answered", "answer": "The Juniper pump waits 45 seconds before restart.",
          "sources": [{"path": "/d/03-runbook.md", "locator": "Commissioning / Restart (lines 9–9)",
                       "quote": "The Juniper pump waits 45 seconds before restart."}],
          "timings": {"answer_ms": 12.0}, "model": "m", "usage": {"cost": 0.0001}, "evidence": ["not exposed"]}


@unittest.skipIf(voice_server is None, "voice requirements not installed")
class DashboardApiTests(unittest.IsolatedAsyncioTestCase):
    async def client(self, jobs_db=None):
        tmp = self.enterContext(TemporaryDirectory())
        db = Path(tmp) / "documents.sqlite"
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute(EVIDENCE_SCHEMA)
            conn.executemany("INSERT INTO evidence VALUES (?,?,?,?,?)",
                             [("e1", "/d/a.md", "L1", "x", "alpha"), ("e2", "/d/a.md", "L2", "x", "beta"),
                              ("e3", "/d/b.pdf", "page 1", "y", "gamma")])
        self.enterContext(patch.object(voice_server.dg, "api_key", return_value="dg-secret-value"))
        self.enterContext(patch.object(voice_server.openrouter, "api_key", return_value="or-secret-value"))
        self.enterContext(patch.object(voice_server.web_research, "api_key", side_effect=ValueError("missing")))
        app = voice_server.build_app(db, keyterms=["Juniper"], jobs_db=jobs_db and str(Path(tmp) / jobs_db))
        client = TestClient(TestServer(app))
        await client.start_server()
        self.addAsyncCleanup(client.close)
        return client, tmp

    async def test_typed_document_question_uses_ask_and_returns_only_answer_fields(self):
        client, _ = await self.client()
        with patch.object(voice_server, "ask_sync", return_value=ANSWER) as ask:
            response = await client.post("/api/ask", json={"question": "How long does the Juniper pump wait?"})
            body = await response.json()
        self.assertEqual(response.status, 200)
        self.assertEqual(body["sources"], [ANSWER["sources"][0] | {"path": "03-runbook.md"}])
        self.assertNotIn("evidence", body)
        self.assertEqual(ask.call_args.args[1], "How long does the Juniper pump wait?")
        self.assertEqual(response.headers["Cache-Control"], "no-store")

    async def test_typed_document_question_validation_and_hidden_failures(self):
        client, _ = await self.client()
        with patch.object(voice_server, "ask_sync", side_effect=RuntimeError("OpenRouter returned HTTP 401.")) as ask:
            self.assertEqual((await client.post("/api/ask", json={"question": " "})).status, 400)
            self.assertEqual((await client.post("/api/ask", data="q", headers={"Content-Type": "text/plain"})).status, 415)
            failed = await client.post("/api/ask", json={"question": "When?"})
            self.assertEqual(failed.status, 502)
            self.assertNotIn("401", await failed.text())
        self.assertEqual(ask.call_count, 1)

    async def test_status_reports_configuration_and_liveness_without_secrets(self):
        client, tmp = await self.client(jobs_db="jobs.sqlite")
        jobs.submit(str(Path(tmp) / "jobs.sqlite"), "When?")
        response = await client.get("/api/status")
        text = await response.text()
        status = json.loads(text)
        self.assertEqual({k: status["documents"][k] for k in ("available", "files", "passages", "state")},
                         {"available": True, "files": 2, "passages": 3, "state": "ready"})
        self.assertEqual((status["answers"]["configured"], status["web"]["configured"]), (True, False))
        self.assertEqual(status["speech"]["keyterms"], 1)
        self.assertEqual(status["jobs"]["counts"], {"queued": 1})
        self.assertFalse(status["jobs"]["worker"]["running"])
        actions = status["actions"]
        self.assertTrue(actions["enabled"])
        self.assertEqual([t["name"] for t in actions["tools"] if t["consequential"]],
                         ["github.create_repository", "github.push_files", "github.configure_pages", "github.manage"])
        for secret in ("dg-secret-value", "or-secret-value"):
            self.assertNotIn(secret, text)

    async def test_page_and_assets_are_same_origin_with_strict_headers(self):
        client, _ = await self.client()
        page = await client.get("/")
        html = await page.text()
        self.assertIn('data-ui-build="me4-dashboard-2"', html)
        self.assertIn('id="view-documents"', html)
        self.assertIn('id="document-manager"', html)
        self.assertIn(f'maxlength="{voice_server.agent.MAX_QUESTION}"', html)
        csp = page.headers["Content-Security-Policy"]
        for directive in ("default-src 'self'", "script-src 'self'", "frame-ancestors 'none'", "object-src 'none'"):
            self.assertIn(directive, csp)
        self.assertNotIn("unsafe-inline", csp)
        self.assertNotIn("<script>", html)  # no inline script: everything loads from /static
        for asset, kind in (("dashboard.js", "javascript"), ("dashboard.css", "text/css"), ("capture-worklet.js", "javascript")):
            with self.subTest(asset=asset):
                response = await client.get(f"/static/{asset}")
                self.assertEqual(response.status, 200)
                self.assertIn(kind, response.headers["Content-Type"])
                self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual((await client.get("/static/../voice_server.py")).status, 404)
