from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

try:
    import aiohttp
    from aiohttp.test_utils import TestClient, TestServer
    from me4_voice import voice_server
except ImportError:  # aiohttp is in requirements-voice.txt
    voice_server = None

TOKEN = "s" * 40


class FakeTranscriber:
    """Stands in for the Deepgram stream that the server pre-opens when a socket connects."""

    def __init__(self, *args):
        self.ws = self

    async def start(self):
        pass

    async def close(self):
        pass


@unittest.skipIf(voice_server is None, "voice requirements not installed")
class VoiceAuthTests(unittest.IsolatedAsyncioTestCase):
    async def client(self, token):
        self.enterContext(patch.object(voice_server.dg, "api_key", return_value="unused"))
        self.enterContext(patch.object(voice_server.SpeechPair, "transcriber", side_effect=FakeTranscriber))
        self.research = self.enterContext(patch.object(voice_server, "research"))
        client = TestClient(TestServer(voice_server.build_app("unused.sqlite", token=token)))
        await client.start_server()
        self.addAsyncCleanup(client.close)
        return client

    async def test_without_token_localhost_browser_works_and_cross_site_sockets_are_refused(self):
        client = await self.client(None)
        self.assertEqual((await client.get("/")).status, 200)
        self.assertEqual((await client.get("/api/jobs")).status, 503)  # passes the guard; jobs not enabled
        with self.assertRaises(aiohttp.WSServerHandshakeError) as refused:
            await client.ws_connect("/ws", headers={"Origin": "https://evil.example"})
        self.assertEqual(refused.exception.status, 403)
        ws = await client.ws_connect("/ws", headers={"Origin": f"http://{client.host}:{client.port}"})
        await ws.close()

    async def test_with_token_every_route_rejects_unauthenticated_requests(self):
        client = await self.client(TOKEN)
        self.assertEqual((await client.get("/")).status, 401)
        response = await client.post("/api/research", json={"question": "When?"})
        self.assertEqual(response.status, 401)
        self.assertEqual((await client.get("/api/jobs", headers={"Authorization": "Bearer " + "x" * 40})).status, 401)
        for headers in ({}, {"Authorization": "Bearer wrong"}):
            with self.subTest(headers=headers), self.assertRaises(aiohttp.WSServerHandshakeError) as refused:
                await client.ws_connect("/ws", headers=headers)
            self.assertEqual(refused.exception.status, 401)
        self.assertEqual((await client.get("/?token=wrong")).status, 401)
        self.research.assert_not_called()

    async def test_bearer_token_opens_the_pi_socket(self):
        client = await self.client(TOKEN)
        ws = await client.ws_connect("/ws", headers={"Authorization": f"Bearer {TOKEN}"})
        self.assertFalse(ws.closed)
        await ws.close()
        self.assertEqual((await client.get("/api/jobs", headers={"Authorization": f"Bearer {TOKEN}"})).status, 503)

    async def test_browser_signs_in_once_with_an_httponly_strict_cookie(self):
        client = await self.client(TOKEN)
        login = await client.get(f"/?token={TOKEN}", allow_redirects=False)
        self.assertEqual((login.status, login.headers["Location"]), (303, "/"))
        cookie = login.headers["Set-Cookie"]
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)
        self.assertEqual((await client.get("/")).status, 200)  # the cookie jar now carries the token
        ws = await client.ws_connect("/ws")
        await ws.close()

    def test_lan_bind_without_token_is_refused_and_short_tokens_rejected(self):
        with TemporaryDirectory() as tmp:
            db = Path(tmp) / "documents.sqlite"
            db.touch()
            with (patch.object(voice_server, "voice_token", return_value=None),
                  patch("sys.argv", ["voice_server", "--db", str(db), "--host", "0.0.0.0"]),
                  patch.object(voice_server.web, "run_app") as run_app,
                  self.assertRaises(SystemExit)):
                voice_server.main()
            run_app.assert_not_called()
        self.assertTrue(voice_server.is_loopback("127.0.0.1") and voice_server.is_loopback("::1"))
        self.assertFalse(voice_server.is_loopback("0.0.0.0") or voice_server.is_loopback("192.168.0.10"))
        with patch.dict("os.environ", {"ME4_VOICE_TOKEN": "short"}), self.assertRaises(ValueError):
            voice_server.voice_token()
