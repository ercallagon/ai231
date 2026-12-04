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
import threading
import time
from tempfile import TemporaryDirectory
from types import SimpleNamespace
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
from tests.test_agent_turn import DOCUMENT_QUESTION, FOLLOWUP, WAIT, completion, route, streamed

OUTPUT = b"\x12\x00\x34\x00"
STALE = b"\x56\x00\x78\x00"  # TTS audio produced after an interruption
WAKE_REPLAY = ("ME4_TEST_WAKE_MODELS", "ME4_TEST_WAKE_KEYWORDS", "ME4_TEST_SILERO", "ME4_TEST_WAKE_WAVS")
TEST_CHILD = """
import asyncio

import sys
from me4_voice import deepgram, speech_service
deepgram.STT_URL, deepgram.TTS_URL = sys.argv[2:]
deepgram.STT_CONNECT_S = 1.0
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
        self.asr_attempts, self.stalled_opens, self.asr_audio = 0, 0, 0
        self.handshake_delay, self.close_idle, self.send_interims = 0, 0, False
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
        if self.handshake_delay:
            await asyncio.sleep(self.handshake_delay)
        if self.stalled_opens:
            self.stalled_opens -= 1
            await asyncio.sleep(2)  # never completes the handshake within the client's connect bound
        if self.fail_asr:
            return web.Response(status=503, text="private provider detail")
        self.assertEqual(request.query["sample_rate"], "16000")
        ws = web.WebSocketResponse()
        ws.headers["dg-request-id"] = "stub-asr"
        await ws.prepare(request)
        if self.close_idle:  # the provider drops a stream that waited without audio
            self.close_idle -= 1
            await ws.close()
            return ws
        pcm = bytearray()
        async for message in ws:
            if message.type == aiohttp.WSMsgType.BINARY:
                pcm.extend(message.data)
                self.asr_audio += len(message.data)
                if self.send_interims:
                    await ws.send_json({"type": "Results", "is_final": False,
                                        "channel": {"alternatives": [{"transcript": f"heard {len(pcm)} bytes"}]}})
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

        def model(_, content, schema, __, **___):
            body = json.loads(content)
            if schema == "swift_route":
                if body["question"] == FOLLOWUP:
                    self.assertEqual(body["recent_turns"][-1]["user"], DOCUMENT_QUESTION)
                else:
                    self.assertEqual(body["question"], DOCUMENT_QUESTION)
                return route("documents", doc=DOCUMENT_QUESTION), 0
            self.assertEqual(schema, "grounded_quotes")
            return completion({"abstain": False, "quotes": [{"id": body["evidence"][0]["id"], "quote": WAIT}]}), 0

        self.enterContext(patch.object(agent.openrouter, "request_completion", side_effect=model))
        self.enterContext(patch.object(agent.openrouter, "stream_completion", side_effect=streamed(model)))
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

    async def test_dashboard_speaker_readback_and_scheduled_pi_audio(self):
        from unittest.mock import AsyncMock
        from me4_voice import speaker_volume

        output = AsyncMock()
        with patch.object(voice_server.pi_ptt, "schedule_cue", output), \
                patch.object(speaker_volume, "status", return_value={"volume": 41, "muted": False}), \
                patch.object(speaker_volume, "update", return_value={"volume": 41, "muted": True}) as update:
            client, headers = await self.pi_https_client(self.root / "none.sqlite")
            current = await client.get("/api/speaker")
            self.assertEqual(await current.json(), {"volume": 41, "muted": False})
            self.assertEqual((await client.post("/api/speaker", json={"muted": True})).status, 403)
            self.assertEqual((await client.post("/api/speaker", headers=headers, json={"volume": 101})).status, 400)
            changed = await client.post("/api/speaker", headers=headers, json={"muted": True})
            self.assertEqual(await changed.json(), {"volume": 41, "muted": True})
            update.assert_called_once_with("fixture speaker", "set-mute", "1")

            devices = client.server.app[voice_server.VOICE].devices
            for kind in ("timer", "alarm"):
                devices.schedule(kind, kind, devices.clock())
                async with asyncio.timeout(4):
                    while output.await_count < (1 if kind == "timer" else 2):
                        await asyncio.sleep(.05)
                self.assertEqual(output.await_args.args, ("fixture speaker", voice_server.pi_ptt.SCHEDULE_CUES[kind]))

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
            self.assertIn("That is from Lumen handbook, Restart, line 3", self.spoken[0])
            self.assertEqual(json.loads(log.read_text())["request_id"], ready["request_id"])
            self.assertGreaterEqual(done["timings"]["tts_first_byte_ms"], 0)
            print(f"MCP replay ({'Pi controls' if pi else 'browser PCM'}) {len(self.pcm)} PCM bytes, "
                  f"health {health}, timings {done['timings']}")

    @unittest.skipUnless(all(os.getenv(name) for name in WAKE_REPLAY), "recorded wake replay assets are optional")
    async def test_recorded_wake_vad_and_followup_through_both_mcp(self):
        settings = [os.environ[name] for name in WAKE_REPLAY]
        gate = WakeVad(*settings[:3], session_idle_s=15)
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
                while message["type"] == "interim" or message.get("reason") == "speech_started":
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
            self.assertEqual((self.captured, self.asr_audio, self.asr_attempts), ([], 0, 0), "no stream before the wake")

            await feed(read_pcm(recordings / "wake.wav") + silence)
            self.assertEqual((await receive("pi_handsfree"))["reason"], "wake_detected")
            self.assertEqual(self.captured, [])
            await feed(16 * silence)
            self.assertEqual((await receive("pi_handsfree"))["reason"], "idle_timeout")
            self.assertEqual((self.captured, self.asr_audio), ([], 0))
            self.assertLessEqual(self.asr_attempts, 1, "the wake opens at most one stream; idling closes it unused")
            for _ in range(100):
                if (await self.speech.asr.health())["active"] == 0:
                    break
                await asyncio.sleep(.02)
            self.assertEqual((await self.speech.asr.health())["active"], 0)
            opened_before = self.asr_attempts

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
            self.assertEqual(self.asr_audio, sum(map(len, self.captured)))
            self.assertEqual(self.asr_attempts - opened_before, 3, "the wake, the follow-up, and the next spare")
            self.assertTrue(all(len(segment) >= 32000 for segment in self.captured))
            for name, segment in zip(("immediate", "followup"), self.captured):
                # The followup is fed after silence; its onset audio may come from that silence.
                original_pcm = (silence if name == "followup" else b"") + read_pcm(recordings / (name + ".wav")) + silence
                start = original_pcm.find(segment)
                self.assertGreaterEqual(start, 0, "ASR must receive unchanged source PCM from the command")
                print(f"ASR {name}: start={start / 32000:.3f}s, duration={len(segment) / 32000:.3f}s")
            from me4_voice import voice_pipeline
            cues = bytes(played).count(voice_pipeline.WAKE_CUE)
            self.assertEqual(cues, 2, "one wake cue per detected wake, and none on the follow-up")
            self.assertEqual(bytes(played), voice_pipeline.WAKE_CUE * cues + OUTPUT * 2, "only cues before the replies")
            health = (await (await client.get("/api/status")).json())["speech"]
            self.assertEqual((health["handsfree"]["state"], health["microphone_owner"]), ("speech", "handsfree"))
            answering, cancelled = asyncio.Event(), asyncio.Event()

            async def waiting_to_answer(*args, **kwargs):
                answering.set()
                try:
                    await asyncio.Event().wait()
                finally:
                    cancelled.set()

            with patch.object(voice_server.VoiceApp, "turn", waiting_to_answer):
                await feed(silence + read_pcm(recordings / "followup.wav") + silence)
                self.assertEqual((await receive("pi_handsfree"))["reason"], "vad_endpoint")
                await receive("pi_answering")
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
            # The STT service finalizes at the endpoint, before the turn starts, so the follow-up cancelled by the
            # disarm was transcribed; the timed-out command never reached Finalize.
            self.assertEqual(len(self.captured), 3)
            await ws.close()
            await asyncio.wait_for(released.wait(), 2)
            self.assertEqual(captures, 2)

    @unittest.skipUnless(all(os.getenv(name) for name in WAKE_REPLAY), "recorded wake replay assets are optional")
    async def test_handsfree_start_listens_without_a_browser_and_a_dashboard_only_watches(self):
        settings = [os.environ[name] for name in WAKE_REPLAY]
        gate = WakeVad(*settings[:3], session_idle_s=15)
        recordings = Path(settings[3])
        db, _ = await self.grounded_fixture()
        packets, released, opened = asyncio.Queue(), asyncio.Event(), []

        async def capture(send, stop, microphone, listening, *, continuous=False):
            opened.append(microphone)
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

        async def feed(pcm):
            consumed = asyncio.Event()
            await packets.put((pcm, consumed))
            await asyncio.wait_for(consumed.wait(), 8)

        self.enterContext(patch.object(voice_server.pi_ptt, "capture", capture))
        log = self.root / "voice.jsonl"
        client, headers = await self.pi_https_client(db, wake=gate, log_path=log, warm_start=True,
                                                     start_mode="handsfree")
        status = await (await client.get("/api/status")).json()
        self.assertEqual(status["lifecycle"]["hands_free"]["state"], "listening for Hey Swift",
                         "the start opened the microphone; no browser had connected")
        self.assertEqual((status["speech"]["handsfree"]["unattended"], status["speech"]["microphone_owner"]),
                         (True, "handsfree"))
        self.assertEqual(opened, ["fixture mic"])
        silence = b"\x00" * 32000
        await feed(read_pcm(recordings / "wake.wav") + silence)  # still nobody connected
        for _ in range(100):
            if '"wake_detected"' in log.read_text():
                break
            await asyncio.sleep(.05)
        self.assertIn('"wake_detected"', log.read_text(), "the wake phrase is heard with no dashboard open")
        async with client.ws_connect("/ws", headers=headers) as ws:
            joined = await ws.receive_json(timeout=4)
            self.assertEqual((joined["type"], joined["reason"]), ("pi_handsfree", "unattended"))
            await ws.send_json({"type": "start"})
            self.assertEqual((await ws.receive_json(timeout=4))["stage"], "pi_busy", "one microphone owner")
        await asyncio.sleep(.3)
        self.assertFalse(released.is_set(), "closing the tab keeps the Pi listening")
        async with client.ws_connect("/ws", headers=headers) as ws:
            await ws.receive_json(timeout=4)
            await ws.send_json({"type": "disarm"})
            message = await ws.receive_json(timeout=4)
            while message.get("state") != "idle":
                message = await ws.receive_json(timeout=4)
            await asyncio.wait_for(released.wait(), 2)
            await ws.send_json({"type": "arm"})  # arming from a dashboard is unattended too in this mode
            message = await ws.receive_json(timeout=4)
            self.assertEqual(message["state"], "wake")
        await asyncio.sleep(.3)
        self.assertFalse(released.is_set())
        self.assertEqual(len(opened), 2)
        await client.close()  # Swift stops: the shutdown releases the microphone
        await asyncio.wait_for(released.wait(), 4)

    async def test_text_mode_refuses_pi_audio(self):
        db, _ = await self.grounded_fixture()
        client, headers = await self.pi_https_client(db, start_mode="text")
        async with client.ws_connect("/ws", headers=headers) as ws:
            for kind in ("arm", "start"):
                await ws.send_json({"type": kind, **({"conversation_id": "a" * 32} if kind == "start" else {})})
                self.assertEqual((await ws.receive_json(timeout=4))["stage"], "text_only")

    async def scripted_session(self, **options):
        """Duplex hands-free with scripted gate events, real MCP children, and the real agent turn.

        Markers: W wake phrase, U endpointed utterance, B confirmed speech onset (barge-in only
        while answering, like the echo-cancelled WakeVad), I session inactivity. A turn can also
        stream in parts: S speech start with the first half, A audio with the rest, E endpoint,
        T speech timeout.
        """
        db, original = await self.grounded_fixture()
        packets, released = asyncio.Queue(), asyncio.Event()
        session = SimpleNamespace(sinks=[], previous=[], statuses=[], original=original, released=released,
                                  agent_gate=None)
        command = self.pcm

        class ScriptedGate:
            duplex, session_idle_s = True, 60

            def reset(self):
                self.state = "wake"

            seek_wake = reset

            def resume(self):
                self.state = "speech"

            def feed(self, pcm):
                half = len(command) // 2
                kind = {b"W": "wake", b"U": "utterance", b"B": "barge_in", b"I": "idle_timeout", b"S": "speech_start",
                        b"A": "audio", b"Z": "audio", b"E": "utterance", b"T": "speech_timeout"}[pcm[:1]]
                if (kind == "barge_in" and self.state != "answering") or (kind != "wake" and self.state == "wake"):
                    return []
                if pcm[:1] in b"SAZE":
                    self.state = "answering" if pcm[:1] == b"E" else "speech"
                    return [(kind, 0, {b"S": command[:half], b"A": command[half:], b"Z": bytes(1280),
                                       b"E": command}[pcm[:1]])]
                if kind == "speech_timeout":
                    self.state = "wake"
                self.state = {"utterance": "answering", "idle_timeout": "wake"}.get(kind, "speech")
                if kind == "utterance":  # a whole turn streams in one block here
                    return [("speech_start", 0, command), ("utterance", 0, command)]
                return [(kind, 0, b"")]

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
                session.sinks.append(self)

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                await self.stop()

            async def write(self, pcm):
                from me4_voice.voice_pipeline import WAKE_CUE
                if pcm == WAKE_CUE:
                    session.sinks.remove(self)
                    return
                (self.stale if self.stopped else self.played).extend(pcm)

            async def finish(self):
                pass

            async def stop(self):
                self.stopped = True

        original_turn = voice_server.VoiceApp.agent_turn

        async def agent_turn(app, question, previous="", conversation="", request_id=None, **options):
            # The server-held context the agent receives: the latest earlier question, if any.
            history = app.conversations.history(conversation)
            session.previous.append(history[-1]["user"] if history else previous)
            session.statuses.append([turn["status"] for turn in history])
            if session.agent_gate is not None:  # hold the agent so a barge-in lands before reply audio
                gate, session.agent_gate = session.agent_gate, None
                gate[0].set()
                await gate[1].wait()
            return await original_turn(app, question, previous, conversation, request_id, **options)

        async def feed(marker):
            consumed = asyncio.Event()
            await packets.put((marker * 1280, consumed))
            await asyncio.wait_for(consumed.wait(), 8)

        self.enterContext(patch.object(voice_server.pi_ptt, "capture", capture))
        self.enterContext(patch.object(voice_server.pi_ptt, "Speaker", Sink))
        self.enterContext(patch.object(voice_server.VoiceApp, "agent_turn", agent_turn))
        client, headers = await self.pi_https_client(db, wake=ScriptedGate(), log_path=self.root / "voice.jsonl",
                                                     **options)
        ws = await client.ws_connect("/ws", headers=headers)
        self.addAsyncCleanup(ws.close)

        async def receive_any():
            return await ws.receive_json(timeout=8)

        async def receive(kind, **expected):
            message = await ws.receive_json(timeout=8)
            # Live interims and turn starts interleave; tests that check them ask for them.
            while ((message["type"] == "interim" and kind != "interim")
                   or (message.get("reason") == "speech_started" and expected.get("reason") != "speech_started")):
                message = await ws.receive_json(timeout=8)
            self.assertEqual(message["type"], kind, message)
            for key, value in expected.items():
                self.assertEqual(message[key], value, message)
            return message

        async def idle_mcp(spare=1):
            for _ in range(100):  # in a session, only the pre-opened stream for the next turn stays open
                health = [(await service.health())["active"] for service in (self.speech.asr, self.speech.tts)]
                if health == [spare, 0]:
                    return
                await asyncio.sleep(.02)
            self.fail(f"speech MCP operations still active: {health}")

        async def finished_turn(expected_text):
            endpoint = await receive("pi_handsfree", reason="vad_endpoint")
            await receive("pi_answering")
            await receive("transcript", text=expected_text)
            answer = await receive("answer")
            done = await receive("done", request_id=endpoint["request_id"])
            self.assertEqual(done["errors"], [])
            await receive("pi_handsfree", reason="turn_finished")
            return endpoint, answer["result"], done

        session.update = lambda **values: session.__dict__.update(values)
        session.__dict__.update(client=client, ws=ws, feed=feed, receive=receive, idle_mcp=idle_mcp,
                                receive_any=receive_any, command=command,
                                finished_turn=finished_turn)
        await ws.send_json({"type": "arm"})
        await receive("pi_handsfree", state="wake")
        return session

    async def slow_session(self, work_s, *, cached=True, interrupt=False):
        """One slow web turn. Records when the work started and when each player started and ended."""
        from me4_voice import pi_ptt, voice_pipeline

        seen, phrase, begun = {}, b"\x01\x02" * 400, threading.Event()

        def slow_turn(db_path, question, *args, on_route=None, **options):
            on_route("web")
            seen["work"] = time.perf_counter()
            begun.set()
            time.sleep(work_s)
            seen["done"] = time.perf_counter()
            return {"status": "answered", "route": "web", "answer": "The square is open.", "sources": []}

        s = await self.scripted_session()
        app = s.client.server.app[voice_server.VOICE]
        await self.speech.health()  # as after a start: the TTS child is already running
        if cached:
            app.acknowledgements[voice_pipeline.ACKNOWLEDGEMENTS["web"]] = phrase
        base, players = pi_ptt.Speaker, []

        class Timed(base):
            async def write(self, pcm):
                if pcm == phrase:
                    self.phrase, seen["ack"] = True, time.perf_counter()
                    players.append(self)
                elif pcm != voice_pipeline.WAKE_CUE:
                    seen.setdefault("answer", time.perf_counter())
                await super().write(pcm)

            async def finish(self):  # the phrase takes 0.4 s to play
                end = time.perf_counter() + .4
                while getattr(self, "phrase", False) and not self.stopped and time.perf_counter() < end:
                    await asyncio.sleep(.01)
                if getattr(self, "phrase", False):
                    seen["ack_end"] = time.perf_counter()

        self.transcripts = ["Hey Swift, Is the public square open today?", "Stop."]
        with patch.object(pi_ptt, "Speaker", Timed), patch.object(voice_server.agent, "turn", side_effect=slow_turn):
            await s.feed(b"W")
            await s.receive("pi_handsfree", reason="wake_detected")
            await s.feed(b"U")
            if interrupt:
                for _ in range(300):
                    if players:
                        break
                    await asyncio.sleep(.01)
                await s.feed(b"B")
                for _ in range(100):
                    barge = await s.receive_any()
                    if barge.get("reason") == "barge_in":
                        break
                seen["stopped"], seen["barge"] = players[0].stopped, barge
                await s.feed(b"U")
                await s.receive("pi_handsfree", reason="vad_endpoint")
                await asyncio.sleep(work_s)
                return seen, None, app
            _, _, done = await s.finished_turn("Is the public square open today?")
        await s.ws.send_json({"type": "disarm"})
        await s.receive("pi_handsfree", state="idle")
        return seen, done["timings"], app

    async def test_work_runs_while_the_acknowledgement_plays_and_the_answer_follows_it(self):
        seen, timings, _ = await self.slow_session(1.6)
        self.assertLess(seen["work"], seen["ack"], "the work starts before the phrase")
        self.assertLess(seen["ack_end"], seen["done"], "and runs through it")
        self.assertLess(seen["done"], seen["answer"])
        self.assertLess(timings["acknowledgement_ms"], timings["first_audio_sent_ms"])
        self.assertEqual(timings["answer_held_ms"], 0.0)

    async def test_an_answer_ready_during_the_phrase_waits_only_for_its_end(self):
        seen, timings, _ = await self.slow_session(.8)
        self.assertLess(seen["ack"], seen["done"])
        self.assertGreaterEqual(seen["answer"], seen["ack_end"], "no overlapping speech")
        self.assertLess(seen["answer"] - seen["ack_end"], .3)
        self.assertGreater(timings["answer_held_ms"], 0)

    async def test_quick_work_says_nothing_extra(self):
        seen, timings, _ = await self.slow_session(.05)
        self.assertNotIn("ack", seen)
        self.assertNotIn("acknowledgement_ms", timings)

    async def test_an_uncached_phrase_never_delays_the_turn_and_is_prepared_for_later(self):
        seen, timings, app = await self.slow_session(1.2, cached=False)
        self.assertNotIn("acknowledgement_ms", timings)
        await asyncio.wait_for(app.acknowledging, 8)
        self.assertEqual(app.acknowledgements["Let me check that."], OUTPUT)

    async def test_a_barge_in_stops_the_phrase_and_the_dropped_answer_never_plays(self):
        seen, _, _ = await self.slow_session(1.6, interrupt=True)
        self.assertTrue(seen["stopped"])
        self.assertIsNotNone(seen["barge"]["speaker_stop_ms"])
        self.assertNotIn("answer", seen)

    async def test_speech_barge_in_stops_reply_fences_stale_audio_and_keeps_question_context(self):
        s = await self.scripted_session()
        status = (await (await s.client.get("/api/status")).json())["speech"]["handsfree"]
        self.assertEqual((status["duplex"], status["echo_control"], status["session_idle_s"]),
                         (True, "pipewire-webrtc", 60))
        sent, release = asyncio.Event(), asyncio.Event()
        self.tts_hold = (sent, release)
        self.transcripts = [f"Hey Swift, {DOCUMENT_QUESTION}", FOLLOWUP]
        await s.feed(b"B")  # no reply is playing: speech here is an ordinary question, not a barge-in
        await s.feed(b"W")
        wake = await s.receive("pi_handsfree", reason="wake_detected")
        await s.feed(b"U")
        first = await s.receive("pi_handsfree", reason="vad_endpoint")
        await s.receive("pi_answering")
        await s.receive("transcript", text=DOCUMENT_QUESTION)
        await s.receive("answer")
        await asyncio.wait_for(sent.wait(), 8)
        for _ in range(100):  # the first TTS chunk is playing; the reply is still streaming
            if s.sinks and s.sinks[0].played:
                break
            await asyncio.sleep(.02)
        self.assertEqual(bytes(s.sinks[0].played), OUTPUT)

        await s.feed(b"B")  # natural speech onset, no wake phrase
        barge = await s.receive("pi_handsfree", state="speech", reason="barge_in", session_id=wake["session_id"],
                                interrupted_request_id=first["request_id"])
        self.assertIsNotNone(barge["speaker_stop_ms"])
        self.assertTrue(s.sinks[0].stopped)
        release.set()  # the provider keeps streaming after the interruption
        await s.idle_mcp()
        self.assertEqual(bytes(s.sinks[0].stale), b"", "an interrupted reply must not write more audio")

        self.tts_hold = None
        await s.feed(b"U")
        # Nothing from the interrupted request arrives in between; the follow-up needs no wake phrase.
        second, result, done = await s.finished_turn(FOLLOWUP)
        self.assertEqual(second["session_id"], wake["session_id"])
        self.assertNotEqual(second["request_id"], first["request_id"])
        self.assertEqual(result["sources"][0]["path"], str(s.original))
        self.assertEqual(bytes(s.sinks[1].played), OUTPUT)
        # The interrupted reply is dropped, but the user's finalized question stays follow-up context.
        self.assertEqual(s.previous, ["", DOCUMENT_QUESTION])
        self.assertEqual(s.statuses, [[], ["interrupted"]], "the unheard reply is dropped from context")
        self.assertEqual(len(self.captured), 2)
        records = [json.loads(line) for line in (self.root / "voice.jsonl").read_text().splitlines()]
        stopped = [r for r in records if r.get("request_id") == first["request_id"] and "transcript" in r]
        self.assertEqual(len(stopped), 1, "the interrupted turn is logged once")
        self.assertTrue(stopped[0]["interrupted"])
        self.assertEqual(stopped[0]["transcript"], DOCUMENT_QUESTION)
        self.assertEqual(stopped[0]["result"]["sources"][0]["path"], str(s.original), "its answer and route are kept")
        self.assertIn("total_ms", stopped[0]["timings"])
        print(f"Barge-in speaker stop {barge['speaker_stop_ms']} ms; recovered turn timings {done['timings']}")
        await s.ws.send_json({"type": "disarm"})
        await s.receive("pi_handsfree", state="idle")
        await asyncio.wait_for(s.released.wait(), 2)

    async def test_repeated_interruptions_before_and_during_reply_audio(self):
        s = await self.scripted_session()
        self.transcripts = [DOCUMENT_QUESTION] * 3
        await s.feed(b"W")
        await s.receive("pi_handsfree", reason="wake_detected")
        thinking, resume = asyncio.Event(), asyncio.Event()
        s.update(agent_gate=(thinking, resume))
        await s.feed(b"U")
        first = await s.receive("pi_handsfree", reason="vad_endpoint")
        await s.receive("pi_answering")
        await s.receive("transcript")
        await asyncio.wait_for(thinking.wait(), 8)
        await s.feed(b"B")  # the user keeps talking while Swift is still thinking
        early = await s.receive("pi_handsfree", reason="barge_in", interrupted_request_id=first["request_id"])
        self.assertEqual(bytes(s.sinks[0].played), b"", "no reply audio had started")
        self.assertTrue(s.sinks[0].stopped)
        resume.set()  # the agent finishes after the interruption; its answer must not be spoken

        sent, release = asyncio.Event(), asyncio.Event()
        self.tts_hold = (sent, release)
        await s.feed(b"U")
        second = await s.receive("pi_handsfree", reason="vad_endpoint")
        await s.receive("pi_answering")
        await s.receive("transcript")
        await s.receive("answer", request_id=second["request_id"])
        await asyncio.wait_for(sent.wait(), 8)
        for _ in range(100):
            if s.sinks[-1].played:
                break
            await asyncio.sleep(.02)
        await s.feed(b"B")
        late = await s.receive("pi_handsfree", reason="barge_in", interrupted_request_id=second["request_id"])
        self.assertIsNotNone(late["speaker_stop_ms"])
        release.set()
        await s.idle_mcp()

        self.tts_hold = None
        await s.feed(b"U")
        third, _, _ = await s.finished_turn(DOCUMENT_QUESTION)
        self.assertEqual(len({first["request_id"], second["request_id"], third["request_id"]}), 3)
        speakers = [sink for sink in s.sinks if sink.played or sink.stale]
        self.assertEqual([bytes(sink.stale) for sink in s.sinks], [b""] * len(s.sinks))
        self.assertEqual([bytes(sink.played) for sink in speakers], [OUTPUT, OUTPUT])
        self.assertEqual(len(self.spoken), 2, "the reply interrupted while thinking was never synthesized")
        self.assertEqual(len(self.captured), 3)

    async def test_spoken_session_controls_and_idle_reset(self):
        s = await self.scripted_session()
        self.transcripts = [DOCUMENT_QUESTION, "Stop.", "Okay. Stop. Goodbye.", DOCUMENT_QUESTION]
        await s.feed(b"W")
        wake = await s.receive("pi_handsfree", reason="wake_detected")
        await s.feed(b"U")
        await s.finished_turn(DOCUMENT_QUESTION)
        spoken = len(self.spoken)
        for text, control in (("Stop.", "Stopped."), ("Okay. Stop. Goodbye.", "Session ended.")):
            await s.feed(b"U")
            endpoint = await s.receive("pi_handsfree", reason="vad_endpoint", session_id=wake["session_id"])
            await s.receive("pi_answering")
            await s.receive("transcript", text=text)
            result = (await s.receive("answer"))["result"]
            self.assertEqual(result["status"], "control")
            self.assertTrue(result["answer"].startswith(control))
            await s.receive("done", request_id=endpoint["request_id"])
            if text == "Stop.":
                await s.receive("pi_handsfree", state="speech", reason="turn_finished")
        await s.receive("pi_handsfree", state="wake", reason="session_ended")
        self.assertEqual(len(self.spoken), spoken, "controls are not spoken")
        self.assertEqual(s.previous, [""], "controls never reach the agent")
        await s.feed(b"U")  # after goodbye, speech without the wake phrase is ignored
        await s.feed(b"W")
        again = await s.receive("pi_handsfree", reason="wake_detected")
        self.assertNotEqual(again["session_id"], wake["session_id"])
        await s.feed(b"U")
        await s.finished_turn(DOCUMENT_QUESTION)
        self.assertEqual(s.previous, ["", ""], "a new session starts without follow-up context")
        await s.feed(b"I")
        await s.receive("pi_handsfree", state="wake", reason="idle_timeout")
        await s.idle_mcp(spare=0)  # no provider stream is held while waiting for the wake
        self.assertEqual(len(self.captured), 4)

    async def test_handsfree_streams_live_into_the_pre_opened_stream(self):
        s = await self.scripted_session()
        self.transcripts, self.send_interims = [DOCUMENT_QUESTION], True
        await s.feed(b"W")
        await s.receive("pi_handsfree", reason="wake_detected")
        await s.idle_mcp()  # the stream opened when armed is ready before the user speaks
        opened = self.asr_attempts
        await s.feed(b"S")
        await s.receive("pi_handsfree", reason="speech_started")
        await s.feed(b"A")
        for _ in range(5):  # the user's trailing silence keeps streaming, as 40 ms capture blocks do
            await asyncio.sleep(.05)
            await s.feed(b"Z")
        interim = await s.receive("interim")  # live text before the endpoint
        self.assertTrue(interim["text"].startswith("heard "))
        streamed = len(s.command) + 5 * 1280
        for _ in range(100):
            if self.asr_audio == streamed:
                break
            await asyncio.sleep(.02)
        self.assertEqual(self.asr_audio, streamed, "the whole turn streamed before its endpoint")
        self.assertEqual(self.asr_attempts, opened, "no stream opened between onset and audio")
        await s.feed(b"E")
        while (endpoint := await s.receive_any())["type"] == "interim":
            pass
        self.assertEqual((endpoint["type"], endpoint["reason"]), ("pi_handsfree", "vad_endpoint"))
        await s.receive("pi_answering")
        await s.receive("transcript", text=DOCUMENT_QUESTION)
        await s.receive("answer")
        done = await s.receive("done", request_id=endpoint["request_id"])
        self.assertEqual(done["errors"], [])
        self.assertEqual(self.captured, [s.command + bytes(5 * 1280)])
        print(f"Streamed turn timings {done['timings']}")

    async def test_a_slow_or_dropped_pre_opened_stream_loses_no_audio(self):
        s = await self.scripted_session()
        self.transcripts = [DOCUMENT_QUESTION] * 2
        # The provider drops the stream opened at the wake before the user speaks: it is replaced at
        # onset, the replacement is slow to open, and the turn still arrives whole and in order.
        self.close_idle = 1
        await s.feed(b"W")
        await s.receive("pi_handsfree", reason="wake_detected")
        for _ in range(100):
            if self.asr_attempts and not self.close_idle:
                break
            await asyncio.sleep(.02)
        await asyncio.sleep(.2)
        self.handshake_delay = 0.8  # the replacement stream is slow to open (within the connect bound)
        await s.feed(b"S")
        began = asyncio.get_running_loop().time()
        await s.feed(b"A")
        self.assertLess(asyncio.get_running_loop().time() - began, 0.4, "capture never waits for a stream open")
        await s.feed(b"E")
        endpoint, _, done = await s.finished_turn(DOCUMENT_QUESTION)
        self.assertEqual(self.captured, [s.command], "audio queued during the open reaches the provider in order")
        self.handshake_delay = 0
        # A speech timeout closes the turn's stream without a transcript.
        await s.feed(b"W")
        await s.receive("pi_handsfree", reason="wake_detected")
        await s.feed(b"S")
        await s.receive("pi_handsfree", reason="speech_started")
        await s.feed(b"T")
        await s.receive("pi_handsfree", state="wake", reason="speech_timeout")
        await s.idle_mcp(spare=0)
        self.assertEqual(len(self.captured), 1)

    async def test_default_children_inherit_the_host_import_path(self):
        src = str(Path(voice_server.__file__).resolve().parents[1])
        with patch.dict(os.environ, {"PYTHONPATH": os.pathsep.join(["/opt/deps", src, ""])}):
            pair = SpeechPair()
        for child in (pair.asr, pair.tts):
            self.assertEqual(child.params.env["PYTHONPATH"], os.pathsep.join([src, "/opt/deps"]))
            self.assertEqual(child.params.args[-2:], ["me4_voice.speech_service", child.role])

    async def test_a_stalled_provider_open_is_retried_once(self):
        self.stalled_opens = 1
        stream = self.speech.transcriber(uuid4().hex, None, [])
        await stream.start()
        self.assertEqual((self.asr_attempts, stream.timings["stt_connect_attempts"]), (2, 2))
        await stream.close()
        self.stalled_opens = 2
        stream = self.speech.transcriber(uuid4().hex, None, [])
        with self.assertRaises(SpeechError) as stalled:
            await stream.start()
        self.assertEqual((stalled.exception.step, stalled.exception.code), ("asr_open", "provider_timeout"))
        self.assertEqual(self.asr_attempts, 4)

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
