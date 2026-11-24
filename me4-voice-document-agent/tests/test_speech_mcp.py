"""Exercise real MCP children and Deepgram adapters against loopback providers."""

import asyncio
from base64 import b64encode
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import ssl
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4
import wave

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from mcp import StdioServerParameters

from me4_voice import agent, voice_server
from me4_voice.index import ingest
from me4_voice.speech import SpeechError, SpeechPair
from me4_voice.wake import WakeVad
from tests.test_agent_turn import DOCUMENT_QUESTION, FOLLOWUP, WAIT, completion, route

OUTPUT = b"\x12\x00\x34\x00"
STALE = b"\x56\x00\x78\x00"  # TTS audio produced after an interruption
WAKE_REPLAY = ("ME4_TEST_WAKE_MODELS", "ME4_TEST_WAKE_KEYWORDS", "ME4_TEST_SILERO", "ME4_TEST_WAKE_WAVS")
TEST_CHILD = """
import asyncio

import sys
from me4_voice import deepgram, speech_service
deepgram.STT_URL, deepgram.TTS_URL = sys.argv[2:]
asyncio.run(speech_service.serve(sys.argv[1]))
"""


def fixture_pcm(root):
    if not (path := os.getenv("ME4_TEST_SPEECH_WAV")):
        path = str(root / "synthetic.wav")
        with wave.open(path, "wb") as clip:
            clip.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            clip.writeframes(b"\x10\x00" * 1600)
    return read_pcm(path)


def read_pcm(path):
    with wave.open(str(path), "rb") as clip:
        assert (clip.getnchannels(), clip.getsampwidth(), clip.getframerate()) == (1, 2, 16000)
        return clip.readframes(clip.getnframes())


class SpeechMCPTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.pcm = fixture_pcm(self.root)
        self.captured, self.spoken = [], []
        self.asr_attempts = 0
        self.transcripts = []
        self.fail_asr, self.fail_tts = False, False
        self.tts_hold = None  # (first chunk sent, release) events for a reply still streaming at barge-in
        provider = web.Application()
        provider.add_routes([web.get("/listen", self.listen), web.post("/speak", self.speak)])
        stub = TestServer(provider)
        await stub.start_server()
        self.addAsyncCleanup(stub.close)

        def parameters(role):
            return StdioServerParameters(
                command=sys.executable,
                args=["-B", "-c", TEST_CHILD, role, str(stub.make_url("/listen").with_scheme("ws")),
                      str(stub.make_url("/speak"))],
                env={"PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
                     "ME4_DEEPGRAM_API_KEY": "loopback-only"},
            )

        self.speech = SpeechPair(parameters=parameters)
        self.addAsyncCleanup(self.speech.asr.close)
        self.addAsyncCleanup(self.speech.tts.close)

    async def listen(self, request):
        self.asr_attempts += 1
        if self.fail_asr:
            return web.Response(status=503, text="private provider detail")
        self.assertEqual(request.query["sample_rate"], "16000")
        ws = web.WebSocketResponse()
        ws.headers["dg-request-id"] = "stub-asr"
        await ws.prepare(request)
        pcm = bytearray()
        async for message in ws:
            if message.type == aiohttp.WSMsgType.BINARY:
                pcm.extend(message.data)
            elif message.type == aiohttp.WSMsgType.TEXT:
                command = message.json()["type"]
                if command == "Finalize":
                    self.captured.append(bytes(pcm))
                    text = self.transcripts.pop(0) if self.transcripts else DOCUMENT_QUESTION
                    await ws.send_json({"type": "Results", "is_final": True, "from_finalize": True,
                                        "channel": {"alternatives": [{"transcript": text}]}})
                elif command == "CloseStream":
                    await ws.send_json({"type": "Metadata", "duration": len(pcm) / 32000})
                    break
        await ws.close()
        return ws

    async def speak(self, request):
        self.spoken.append((await request.json())["text"])
        if self.fail_tts:
            return web.Response(status=503, text="private provider detail")
        self.assertEqual(request.query["sample_rate"], "24000")
        if self.tts_hold is None:
            return web.Response(body=OUTPUT, headers={"dg-request-id": "stub-tts"})
        sent, release = self.tts_hold
        response = web.StreamResponse(headers={"dg-request-id": "stub-tts"})
        await response.prepare(request)
        await response.write(OUTPUT)
        sent.set()
        await release.wait()
        await response.write(STALE)
        await response.write_eof()
        return response

    async def test_recorded_audio_through_mcp_and_real_grounded_agent(self):
        await self.replay()

    async def test_recorded_audio_through_authenticated_pi_controls(self):
        await self.replay(pi=True)

    async def grounded_fixture(self):
        docs = self.root / "docs"
        docs.mkdir()
        original = docs / "Lumen handbook.md"
        original.write_text(f"# Restart\n\n{WAIT}\n", encoding="utf-8")
        db = self.root / "documents.sqlite"
        with closing(sqlite3.connect(db)) as connection:
            ingest(connection, docs)

        def model(_, content, schema, __):
            body = json.loads(content)
            if schema == "swift_route":
                if body["question"] == FOLLOWUP:
                    self.assertEqual(body["previous_user_question"], DOCUMENT_QUESTION)
                else:
                    self.assertEqual(body["question"], DOCUMENT_QUESTION)
                return route("documents", doc=DOCUMENT_QUESTION), 0
            self.assertEqual(schema, "grounded_quotes")
            return completion({"abstain": False, "quotes": [{"id": body["evidence"][0]["id"], "quote": WAIT}]}), 0

        self.enterContext(patch.object(agent.openrouter, "request_completion", side_effect=model))
        return db, original

    async def pi_https_client(self, db, **options):
        cert, key = self.root / "cert.pem", self.root / "key.pem"
        subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256",
                        "-nodes", "-subj", "/CN=localhost", "-keyout", str(key), "-out", str(cert)],
                       check=True, capture_output=True)
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(cert, key)
        token = "fixture-token" * 4
        app = voice_server.build_app(db, token=token, pi_devices=("fixture mic", "fixture speaker"),
                                     speech=self.speech, **options)
        server = TestServer(app, scheme="https")
        client = TestClient(server, connector=aiohttp.TCPConnector(ssl=False))
        self.addAsyncCleanup(client.close)
        await server.start_server(ssl=tls)
        headers = {"Origin": str(client.make_url("/")).rstrip("/")}
        login = await client.post("/login", data={"token": token}, headers=headers, allow_redirects=False)
        self.assertEqual(login.status, 303)
        return client, headers

    async def replay(self, pi=False):
        db, original = await self.grounded_fixture()
        log = self.root / "voice.jsonl"
        played = bytearray()
        ws_headers = {}
        if pi:
            async def capture(send, stop, microphone, listening):
                self.assertEqual(microphone, "fixture mic")
                await listening()
                for offset in range(0, len(self.pcm), 1280):
                    await send(self.pcm[offset:offset + 1280])
                await stop()
                return voice_server.perf_counter(), len(self.pcm)

            class Sink:
                async def __aenter__(self):
                    return self

                async def __aexit__(self, *exc):
                    pass

                async def write(self, data):
                    played.extend(data)

                async def finish(self):
                    pass

            self.enterContext(patch.object(voice_server.pi_ptt, "capture", capture))
            self.enterContext(patch.object(voice_server.pi_ptt, "Speaker", return_value=Sink()))
            client, ws_headers = await self.pi_https_client(db, log_path=log)
        else:
            app = voice_server.build_app(db, log_path=log, speech=self.speech)
            client = TestClient(TestServer(app))
            self.addAsyncCleanup(client.close)
            await client.start_server()
        health = (await (await client.get("/api/status")).json())["speech"]["mcp"]
        self.assertEqual({key: entry["state"] for key, entry in health.items()}, {"asr": "ready", "tts": "ready"})
        self.assertEqual((self.captured, self.spoken), ([], []))
        async with client.ws_connect("/ws", headers=ws_headers) as ws:
            await ws.send_json({"type": "start"})
            ready = await ws.receive_json(timeout=8)
            self.assertEqual(ready["type"], "pi_listening" if pi else "ready", ready)
            if not pi:
                for offset in range(0, len(self.pcm), 1280):
                    await ws.send_bytes(self.pcm[offset:offset + 1280])
            await ws.send_json({"type": "stop"})
            if pi:
                self.assertEqual((await ws.receive_json(timeout=8))["type"], "pi_answering")
            transcript = await ws.receive_json(timeout=8)
            answer = await ws.receive_json(timeout=8)
            if not pi:
                self.assertEqual((await ws.receive(timeout=8)).data, OUTPUT)
            done = await ws.receive_json(timeout=8)
            self.assertEqual(done["type"], "done")
            if pi:
                self.assertEqual(bytes(played), OUTPUT)
                self.assertEqual((await ws.receive_json(timeout=8))["type"], "pi_idle")
            self.assertEqual(transcript["text"], DOCUMENT_QUESTION)
            self.assertEqual(answer["result"]["sources"][0]["path"], str(original))
            self.assertEqual(answer["result"]["sources"][0]["locator"], "Restart (lines 3–3)")
            self.assertEqual(answer["result"]["sources"][0]["quote"], original.read_text().splitlines()[2])
            self.assertEqual(done["errors"], [])
            for stage in (transcript, answer, done):
                self.assertEqual((stage["session_id"], stage["request_id"]), (ready["session_id"], ready["request_id"]))
            self.assertEqual(done["usage"]["stt"]["request_id"], "stub-asr")
            self.assertEqual(done["usage"]["tts"]["request_id"], "stub-tts")
            self.assertEqual(self.captured, [self.pcm])
            self.assertIn("Lumen handbook.md, Restart, line 3", self.spoken[0])
            self.assertEqual(json.loads(log.read_text())["request_id"], ready["request_id"])
            self.assertGreaterEqual(done["timings"]["tts_first_byte_ms"], 0)
            print(f"MCP replay ({'Pi controls' if pi else 'browser PCM'}) {len(self.pcm)} PCM bytes, "
                  f"health {health}, timings {done['timings']}")

    @unittest.skipUnless(all(os.getenv(name) for name in WAKE_REPLAY), "recorded wake replay assets are optional")
    async def test_recorded_wake_vad_and_followup_through_both_mcp(self):
        settings = [os.environ[name] for name in WAKE_REPLAY]
        gate = WakeVad(*settings[:3])
        recordings = Path(settings[3])
        db, original = await self.grounded_fixture()
        packets = asyncio.Queue()
        released = asyncio.Event()
        played = bytearray()
        captures = 0
        self.transcripts = [f"Hey Swift, {DOCUMENT_QUESTION}", FOLLOWUP]

        async def capture(send, stop, microphone, listening, *, continuous=False):
            nonlocal captures
            self.assertEqual(microphone, "fixture mic")
            self.assertTrue(continuous)
            captures += 1
            released.clear()
            end = asyncio.create_task(stop())
            try:
                await listening()
                while not end.done():
                    try:
                        pcm, consumed = await asyncio.wait_for(packets.get(), 0.05)
                    except TimeoutError:
                        continue
                    for offset in range(0, len(pcm), 1280):
                        await send(pcm[offset:offset + 1280])
                    consumed.set()
            finally:
                end.cancel()
                await asyncio.gather(end, return_exceptions=True)
                released.set()

        class Sink:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                pass

            async def write(self, pcm):
                played.extend(pcm)

            async def finish(self):
                pass

        async def feed(pcm):
            consumed = asyncio.Event()
            await packets.put((pcm, consumed))
            await asyncio.wait_for(consumed.wait(), 8)

        self.enterContext(patch.object(voice_server.pi_ptt, "capture", capture))
        self.enterContext(patch.object(voice_server.pi_ptt, "Speaker", side_effect=lambda *_: Sink()))
        client, headers = await self.pi_https_client(db, wake=gate, log_path=self.root / "voice.jsonl")
        silence = b"\x00" * 32000
        async with client.ws_connect("/ws", headers=headers) as ws, client.ws_connect("/ws", headers=headers) as other:
            async def receive(kind):
                message = await ws.receive_json(timeout=8)
                self.assertEqual(message["type"], kind, message)
                return message

            await ws.send_json({"type": "arm"})
            self.assertEqual((await receive("pi_handsfree"))["state"], "wake")
            for kind in ("start", "arm"):
                await other.send_json({"type": kind})
                self.assertEqual((await other.receive_json(timeout=2))["stage"], "pi_busy")
            self.assertEqual(captures, 1)
            await feed(silence + read_pcm(recordings / "negative.wav") + silence)
            self.assertEqual(gate.state, "wake")
            self.assertEqual(self.captured, [])
            self.assertEqual(self.asr_attempts, 0)

            await feed(read_pcm(recordings / "wake.wav") + silence)
            self.assertEqual((await receive("pi_handsfree"))["reason"], "wake_detected")
            self.assertEqual(self.captured, [])
            await feed(16 * silence)
            self.assertEqual((await receive("pi_handsfree"))["reason"], "idle_timeout")
            self.assertEqual(self.captured, [])
            self.assertEqual(self.asr_attempts, 0)

            await feed(read_pcm(recordings / "immediate.wav") + silence)
            wake = await receive("pi_handsfree")
            self.assertEqual(wake["reason"], "wake_detected")
            for expected in (DOCUMENT_QUESTION, FOLLOWUP):
                endpoint = await receive("pi_handsfree")
                self.assertEqual(endpoint["reason"], "vad_endpoint")
                self.assertEqual(endpoint["session_id"], wake["session_id"])
                await receive("pi_answering")
                self.assertEqual((await receive("transcript"))["text"], expected)
                result = (await receive("answer"))["result"]
                self.assertEqual(result["sources"][0]["path"], str(original))
                self.assertEqual(result["sources"][0]["locator"], "Restart (lines 3–3)")
                self.assertEqual(result["sources"][0]["quote"], WAIT)
                done = await receive("done")
                self.assertEqual(done["request_id"], endpoint["request_id"])
                self.assertEqual(done["errors"], [])
                print(f"Hands-free endpoint sample {endpoint['sample']}; timings {done['timings']}")
                self.assertEqual((await receive("pi_handsfree"))["reason"], "turn_finished")
                if expected == DOCUMENT_QUESTION:
                    await feed(silence + read_pcm(recordings / "followup.wav") + silence)

            self.assertEqual(len(self.captured), 2)
            self.assertEqual(self.asr_attempts, 2)
            self.assertTrue(all(len(segment) >= 32000 for segment in self.captured))
            for name, segment in zip(("immediate", "followup"), self.captured):
                original_pcm = read_pcm(recordings / (name + ".wav")) + silence
                start = original_pcm.find(segment)
                self.assertGreaterEqual(start, 0, "ASR must receive unchanged source PCM from the command")
                print(f"ASR {name}: start={start / 32000:.3f}s, duration={len(segment) / 32000:.3f}s")
            self.assertEqual(bytes(played), OUTPUT * 2)
            health = (await (await client.get("/api/status")).json())["speech"]
            self.assertEqual((health["handsfree"]["state"], health["microphone_owner"]), ("speech", "handsfree"))
            answering, cancelled = asyncio.Event(), asyncio.Event()

            async def waiting_to_answer(*args, **kwargs):
                answering.set()
                try:
                    await asyncio.Event().wait()
                finally:
                    cancelled.set()

            with patch.object(voice_server.VoiceApp, "pi_answer", waiting_to_answer):
                await feed(silence + read_pcm(recordings / "followup.wav") + silence)
                self.assertEqual((await receive("pi_handsfree"))["reason"], "vad_endpoint")
                await asyncio.wait_for(answering.wait(), 8)
                await ws.send_json({"type": "disarm"})
                self.assertEqual((await receive("pi_handsfree"))["state"], "idle")
                self.assertTrue(cancelled.is_set())
                self.assertEqual((await self.speech.asr.health())["active"], 0)
            await asyncio.wait_for(released.wait(), 2)
            await ws.send_json({"type": "arm"})
            self.assertEqual((await receive("pi_handsfree"))["state"], "wake")
            with patch("me4_voice.wake.MAX_SPEECH_S", 1):
                await feed(read_pcm(recordings / "immediate.wav") + silence)
                self.assertEqual((await receive("pi_handsfree"))["reason"], "wake_detected")
                self.assertEqual((await receive("pi_handsfree"))["reason"], "speech_timeout")
            self.assertEqual(len(self.captured), 2)
            await ws.close()
            await asyncio.wait_for(released.wait(), 2)
            self.assertEqual(captures, 2)

    async def test_hey_swift_barge_in_stops_reply_fences_stale_audio_and_recovers(self):
        """Deterministic duplex flow: scripted gate events, real MCP children, real agent turn."""
        db, original = await self.grounded_fixture()
        packets, released = asyncio.Queue(), asyncio.Event()
        sinks, previous_seen = [], []
        command = self.pcm

        class ScriptedGate:
            """Emits the events the echo-cancelled WakeVad would; barge-in only while answering."""
            duplex = True

            def reset(self):
                self.state = "wake"

            def resume(self):
                self.state = "speech"

            def feed(self, pcm):
                kind = {b"W": "wake", b"U": "utterance", b"B": "barge_in"}[pcm[:1]]
                if kind == "barge_in" and self.state != "answering":
                    return []
                self.state = "answering" if kind == "utterance" else "speech"
                return [(kind, 0, command if kind == "utterance" else b"")]

        async def capture(send, stop, microphone, listening, *, continuous=False):
            self.assertTrue(continuous)
            end = asyncio.create_task(stop())
            try:
                await listening()
                while not end.done():
                    try:
                        pcm, consumed = await asyncio.wait_for(packets.get(), 0.05)
                    except TimeoutError:
                        continue
                    await send(pcm)
                    consumed.set()
            finally:
                end.cancel()
                released.set()

        class Sink:
            def __init__(self, *_):
                self.played, self.stale, self.stopped = bytearray(), bytearray(), False
                sinks.append(self)

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                await self.stop()

            async def write(self, pcm):
                (self.stale if self.stopped else self.played).extend(pcm)

            async def finish(self):
                pass

            async def stop(self):
                self.stopped = True

        original_turn = voice_server.VoiceApp.agent_turn

        async def agent_turn(app, question, previous=""):
            previous_seen.append(previous)
            return await original_turn(app, question, previous)

        async def feed(marker):
            consumed = asyncio.Event()
            await packets.put((marker * 1280, consumed))
            await asyncio.wait_for(consumed.wait(), 8)

        self.enterContext(patch.object(voice_server.pi_ptt, "capture", capture))
        self.enterContext(patch.object(voice_server.pi_ptt, "Speaker", Sink))
        self.enterContext(patch.object(voice_server.VoiceApp, "agent_turn", agent_turn))
        gate = ScriptedGate()
        client, headers = await self.pi_https_client(db, wake=gate, log_path=self.root / "voice.jsonl")
        status = (await (await client.get("/api/status")).json())["speech"]["handsfree"]
        self.assertEqual((status["duplex"], status["echo_control"]), (True, "pipewire-webrtc"))
        sent, release = asyncio.Event(), asyncio.Event()
        self.tts_hold = (sent, release)
        self.transcripts = [f"Hey Swift, {DOCUMENT_QUESTION}", f"hey swift {DOCUMENT_QUESTION}"]
        async with client.ws_connect("/ws", headers=headers) as ws:
            async def receive(kind):
                message = await ws.receive_json(timeout=8)
                self.assertEqual(message["type"], kind, message)
                return message

            await ws.send_json({"type": "arm"})
            self.assertEqual((await receive("pi_handsfree"))["state"], "wake")
            await feed(b"B")  # no reply is playing: a spotted phrase here is not a barge-in
            await feed(b"W")
            wake = await receive("pi_handsfree")
            self.assertEqual(wake["reason"], "wake_detected")
            await feed(b"U")
            first = await receive("pi_handsfree")
            self.assertEqual(first["reason"], "vad_endpoint")
            await receive("pi_answering")
            self.assertEqual((await receive("transcript"))["text"], DOCUMENT_QUESTION)
            await receive("answer")
            await asyncio.wait_for(sent.wait(), 8)
            for _ in range(100):  # first TTS chunk reaches the speaker; the reply is still streaming
                if sinks and sinks[0].played:
                    break
                await asyncio.sleep(.02)
            self.assertEqual(bytes(sinks[0].played), OUTPUT)

            await feed(b"B")
            barge = await receive("pi_handsfree")
            self.assertEqual((barge["state"], barge["reason"]), ("speech", "barge_in"))
            self.assertEqual(barge["interrupted_request_id"], first["request_id"])
            self.assertEqual(barge["session_id"], wake["session_id"])
            self.assertIsNotNone(barge["speaker_stop_ms"])
            self.assertTrue(sinks[0].stopped)
            release.set()  # the provider keeps streaming after the interruption
            for _ in range(100):
                if (await self.speech.tts.health())["active"] == 0:
                    break
                await asyncio.sleep(.02)
            self.assertEqual((await self.speech.tts.health())["active"], 0)
            self.assertEqual((await self.speech.asr.health())["active"], 0)
            self.assertEqual(bytes(sinks[0].stale), b"", "an interrupted reply must not write more audio")

            self.tts_hold = None
            await feed(b"U")
            second = await receive("pi_handsfree")
            self.assertEqual(second["reason"], "vad_endpoint")
            self.assertNotEqual(second["request_id"], first["request_id"])
            await receive("pi_answering")  # nothing from the interrupted request arrives in between
            self.assertEqual((await receive("transcript"))["text"], DOCUMENT_QUESTION)
            result = (await receive("answer"))["result"]
            self.assertEqual(result["sources"][0]["path"], str(original))
            done = await receive("done")
            self.assertEqual((done["request_id"], done["errors"]), (second["request_id"], []))
            self.assertEqual((await receive("pi_handsfree"))["reason"], "turn_finished")
            self.assertEqual(bytes(sinks[1].played), OUTPUT)
            self.assertEqual(previous_seen, ["", ""], "an interrupted reply does not become follow-up context")
            self.assertEqual(len(self.captured), 2)
            print(f"Barge-in speaker stop {barge['speaker_stop_ms']} ms; recovered turn timings {done['timings']}")
            await ws.send_json({"type": "disarm"})
            self.assertEqual((await receive("pi_handsfree"))["state"], "idle")
        await asyncio.wait_for(released.wait(), 2)

    async def test_sequence_cancel_failures_and_recovery(self):
        self.fail_asr = True
        session = uuid4().hex
        stream = self.speech.transcriber(session, None, [])
        with self.assertRaises(SpeechError) as rejected:
            await stream.start()
        self.assertEqual((rejected.exception.role, rejected.exception.step), ("asr", "asr_open"))
        self.assertEqual((rejected.exception.code, rejected.exception.http_status), ("provider_http_error", 503))
        self.assertEqual(rejected.exception.request_id, stream.trace["request_id"])
        self.assertNotIn("private", str(rejected.exception))
        self.fail_asr = False
        await stream.start()
        args = stream.op | {"sequence": 1, "pcm_b64": b64encode(self.pcm[:1280]).decode("ascii")}
        with self.assertRaisesRegex(SpeechError, "invalid_sequence"):
            await self.speech.asr.call("asr_append", args)
        await stream.send(self.pcm[:1280])
        await stream.close()
        with self.assertRaisesRegex(SpeechError, "unknown_operation"):
            await stream.finish()
        self.assertEqual((await self.speech.asr.health())["active"], 0)
        # Closing the child transport fences old operation handles and reconnects only on demand.
        await self.speech.asr.close()
        fresh = self.speech.transcriber(session, None, [])
        await fresh.start()
        await fresh.send(self.pcm[:1280])
        self.assertEqual(await fresh.finish(), DOCUMENT_QUESTION)
        self.fail_tts = True
        with self.assertRaises(SpeechError) as rejected:
            async for _ in self.speech.synthesize("test", fresh.trace):
                self.fail("A failed TTS call must not produce PCM")
        self.assertEqual((rejected.exception.role, rejected.exception.step), ("tts", "tts_next"))
        self.assertEqual((rejected.exception.code, rejected.exception.http_status), ("provider_http_error", 503))
        self.assertEqual(rejected.exception.request_id, fresh.trace["request_id"])
        self.assertNotIn("private", str(rejected.exception))
        self.assertEqual((await self.speech.tts.health())["active"], 0)
