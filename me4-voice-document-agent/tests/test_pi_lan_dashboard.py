"""HTTPS dashboard login and Pi voice control without providers or audio hardware."""

import asyncio
import json
from pathlib import Path
import ssl
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

import aiohttp
from aiohttp.test_utils import TestClient, TestServer

from me4_voice import voice_server


TOKEN = "example-test-token-" * 3
PCM = b"\x11\x00" * 100
ANSWER = {"status": "answered", "answer": "Wait 73 seconds.",
          "sources": [{"path": "/sources/Harbor handbook.pdf", "locator": "page 2", "quote": "Wait 73 seconds."}]}


class FakeTranscriber:
    def __init__(self, session_id, *_):
        self.trace = {"session_id": session_id, "request_id": uuid4().hex}
        self.timings = {}
        self.errors = []
        self.received = bytearray()

    async def start(self):
        pass

    async def send(self, data):
        self.received.extend(data)

    async def finish(self):
        self.timings["stt_finalize_ms"] = 50
        return "How long should the relay wait?"

    def usage(self):
        return {"bytes": len(self.received)}

    async def close(self):
        pass


class PiLanDashboardTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = Path(self.enterContext(TemporaryDirectory()))
        cert, key = tmp / "cert.pem", tmp / "key.pem"
        subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256",
                        "-nodes", "-subj", "/CN=localhost", "-keyout", str(key), "-out", str(cert)],
                       check=True, capture_output=True)
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(cert, key)
        connector = aiohttp.TCPConnector(ssl=False)
        self.audio = bytearray()
        self.enterContext(patch.object(voice_server.dg, "api_key", return_value="test-only"))
        self.enterContext(patch.object(voice_server.SpeechPair, "transcriber", side_effect=FakeTranscriber))
        self.ask = self.enterContext(patch.object(voice_server.agent, "ask_sync", return_value=ANSWER))
        self.route = self.enterContext(patch.object(
            voice_server.openrouter, "request_completion", return_value=({"choices": [{
                "finish_reason": "stop", "message": {"content": json.dumps({
                    "route": "documents", "document_query": "How long should the relay wait?",
                    "web_clause": 0, "answer": "",
                })},
            }]}, 2.0)))
        async def speak(*args):
            yield PCM
            yield {"audio_bytes": len(PCM)}
        self.enterContext(patch.object(voice_server.SpeechPair, "synthesize", speak))
        testcase = self

        class Speaker:
            async def __aenter__(self):
                return self
            async def __aexit__(self, *exc):
                pass
            async def write(self, pcm):
                testcase.audio.extend(pcm)
            async def finish(self):
                pass
        async def capture(send, wait, microphone, listening):
            self.assertEqual(microphone, "fake mic")
            await send(PCM)
            await listening()
            await wait()
            return voice_server.perf_counter(), len(PCM)

        self.enterContext(patch.object(voice_server.pi_ptt, "Speaker", return_value=Speaker()))
        self.enterContext(patch.object(voice_server.pi_ptt, "capture", capture))
        app = voice_server.build_app("unused.sqlite", token=TOKEN, pi_devices=("fake mic", "fake speaker"))
        server = TestServer(app, scheme="https")
        self.client = TestClient(server, connector=connector)
        self.addAsyncCleanup(self.client.close)
        await server.start_server(ssl=tls)
        self.origin = str(self.client.make_url("/")).rstrip("/")

    async def login(self):
        login = await self.client.post("/login", data={"token": TOKEN}, headers={"Origin": self.origin},
                                       allow_redirects=False)
        self.assertEqual(login.status, 303)
        cookie = login.headers["Set-Cookie"]
        for attr in ("__Host-me4_voice=", "Secure", "HttpOnly", "SameSite=Strict", "Path=/", "Max-Age=2592000"):
            self.assertIn(attr, cookie)

    async def recv(self, ws):
        return await ws.receive_json(timeout=2)

    async def test_login_and_remote_voice_only_controls(self):
        client = self.client
        self.assertEqual((await client.get("/")).status, 401)
        self.assertEqual((await client.get("/?token=" + TOKEN)).status, 401)
        self.assertEqual((await client.get("/api/status")).status, 401)
        self.assertEqual((await client.post("/api/turn", json={"question": "Ask"},
                                           headers={"Origin": self.origin})).status, 401)
        self.assertEqual((await client.post("/login", data={"token": TOKEN},
                                           headers={"Origin": "https://outside.test"})).status, 403)
        await self.login()
        page = await client.get("/")
        self.assertEqual(page.status, 200)
        self.assertIn("microphone=()", page.headers["Permissions-Policy"])
        self.assertEqual((await client.get("/api/status")).status, 200)
        self.assertEqual((await client.post("/api/ask", json={"question": "Ask"},
                                           headers={"Origin": "https://outside.test"})).status, 403)
        self.assertEqual((await client.post("/api/turn", json={"question": "Ask"},
                                           headers={"Origin": "https://outside.test"})).status, 403)
        with self.assertRaises(aiohttp.WSServerHandshakeError) as refused:
            await client.ws_connect("/ws", headers={"Origin": "https://outside.test"})
        self.assertEqual(refused.exception.status, 403)
        async with (client.ws_connect("/ws", headers={"Origin": self.origin}) as socket,
                    client.ws_connect("/ws", headers={"Origin": self.origin}) as other):
            await socket.send_json({"type": "arm"})
            self.assertEqual((await self.recv(socket))["stage"], "wake_unconfigured")
            await socket.send_json({"type": "start"})
            self.assertEqual((await self.recv(socket))["type"], "pi_listening")
            await other.send_json({"type": "start"})
            self.assertEqual((await self.recv(other))["stage"], "pi_busy")
            await socket.send_json({"type": "stop"})
            received = [await self.recv(socket) for _ in range(5)]
            self.assertEqual([msg["type"] for msg in received],
                             ["pi_answering", "transcript", "answer", "done", "pi_idle"])
            self.assertEqual(received[2]["result"]["sources"], ANSWER["sources"])
            self.assertEqual(received[3]["errors"], [])
            self.assertEqual(self.audio, PCM)
            self.ask.assert_called_once()
            await other.send_bytes(b"rejected browser audio")
            self.assertEqual((await other.receive(timeout=2)).data, 1008)

    async def test_typed_and_pi_transcript_share_route_with_same_context(self):
        await self.login()
        previous = "Which relay is covered by the Harbor handbook?"
        response = await self.client.post("/api/turn", headers={"Origin": self.origin}, json={
            "question": "How long should the relay wait?", "previous_question": previous})
        self.assertEqual(response.status, 200)
        typed = await response.json()
        async with self.client.ws_connect("/ws", headers={"Origin": self.origin}) as socket:
            await socket.send_json({"type": "start", "previous_question": previous})
            self.assertEqual((await self.recv(socket))["type"], "pi_listening")
            await socket.send_json({"type": "stop"})
            received = [await self.recv(socket) for _ in range(5)]
        voice = received[2]["result"]
        self.assertEqual((voice["route"], voice["answer"], voice["sources"]),
                         (typed["route"], typed["answer"], typed["sources"]))
        self.assertIn("That is from Harbor handbook, page 2", received[2]["spoken_text"])
        self.assertEqual(self.route.call_count, 2)
        payloads = [json.loads(call.args[1]) for call in self.route.call_args_list]
        self.assertEqual(payloads[0], payloads[1])
        self.assertEqual(payloads[1]["recent_turns"], [{"user": previous, "swift": "", "status": "answered"}])

    async def test_server_context_survives_reconnects_and_is_shared_by_typed_and_pi_turns(self):
        await self.login()
        conversation, headers = uuid4().hex, {"Origin": self.origin}
        first = "Which relay is covered by the Harbor handbook?"
        response = await self.client.post("/api/turn", headers=headers,
                                          json={"question": first, "conversation_id": conversation})
        self.assertEqual(response.status, 200)
        # A new socket (a reconnect) carries only the ID; the server supplies the earlier question.
        async with self.client.ws_connect("/ws", headers=headers) as socket:
            await socket.send_json({"type": "start", "conversation_id": conversation})
            self.assertEqual((await self.recv(socket))["type"], "pi_listening")
            await socket.send_json({"type": "stop"})
            [await self.recv(socket) for _ in range(5)]
        payloads = [json.loads(call.args[1]) for call in self.route.call_args_list]
        self.assertEqual(payloads[0]["recent_turns"], [])
        self.assertEqual([t["user"] for t in payloads[1]["recent_turns"]], [first])
        view = await (await self.client.get(f"/api/conversations/{conversation}", headers=headers)).json()
        self.assertEqual([t["user"] for t in view["turns"]], [first, "How long should the relay wait?"])
        self.assertEqual([t["status"] for t in view["turns"]], ["answered", "answered"])
        status = await (await self.client.get("/api/status", headers=headers)).json()
        self.assertEqual(status["context"]["turns"], 2)
        self.assertEqual((await self.client.delete(f"/api/conversations/{conversation}", headers=headers)).status, 200)
        view = await (await self.client.get(f"/api/conversations/{conversation}", headers=headers)).json()
        self.assertEqual(view["turns"], [])
        for bad in ("not-hex", "A" * 32):
            response = await self.client.post("/api/turn", headers=headers, json={"question": first, "conversation_id": bad})
            self.assertEqual(response.status, 400)
        self.assertEqual((await self.client.get("/api/conversations/not-hex", headers=headers)).status, 400)

    async def test_invalid_context_never_starts_capture_or_routing(self):
        await self.login()
        response = await self.client.post("/api/turn", headers={"Origin": self.origin}, json={
            "question": "How long should the relay wait?", "previous_question": 1})
        self.assertEqual(response.status, 400)
        async with self.client.ws_connect("/ws", headers={"Origin": self.origin}) as socket:
            await socket.send_json({"type": "start", "previous_question": "a" * (voice_server.agent.MAX_QUESTION + 1)})
            self.assertEqual((await socket.receive(timeout=2)).data, 1008)
        self.route.assert_not_called()

    async def test_disconnect_releases_microphone_without_answer_replay(self):
        await self.login()
        socket = await self.client.ws_connect("/ws", headers={"Origin": self.origin})
        await socket.send_json({"type": "start"})
        await self.recv(socket)
        await socket.close()
        async with self.client.ws_connect("/ws", headers={"Origin": self.origin}) as recovered:
            for _ in range(20):
                await recovered.send_json({"type": "start"})
                if (await self.recv(recovered))["type"] == "pi_listening":
                    break
                await asyncio.sleep(.02)
            else:
                self.fail("Pi voice owner was not released after disconnect")
        self.ask.assert_not_called()
