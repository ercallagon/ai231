import asyncio
import json
from pathlib import Path
import socket
from tempfile import TemporaryDirectory
from time import monotonic
import unittest
import wave

try:
    from aiohttp import WSMsgType, web
    from aiohttp.abc import AbstractResolver
    from me4_voice import pi_client
except ImportError:  # aiohttp is in requirements-voice.txt
    pi_client = None

SOURCE = {"path": "/docs/03-runbook.md", "locator": "Commissioning / Restart (lines 9–9)",
          "quote": "The Juniper pump waits 45 seconds before restart."}
TOKEN = "t" * 40


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def fixture(directory, name, seconds=0.2):
    path = Path(directory) / name
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(16000)
        w.writeframes(b"\x01\x00" * int(16000 * seconds))
    return path


async def until(predicate, timeout=15):
    deadline = monotonic() + timeout
    while not predicate():
        if monotonic() > deadline:
            raise AssertionError("condition not reached")
        await asyncio.sleep(0.05)


if pi_client is not None:
    class SwitchableResolver(AbstractResolver):
        """Stands in for DNS: the backend name can move to another address between connections."""

        def __init__(self, address):
            self.address, self.lookups = address, 0

        async def resolve(self, host, port=0, family=socket.AF_INET):
            self.lookups += 1
            return [{"hostname": host, "host": self.address, "port": port, "family": socket.AF_INET,
                     "proto": 0, "flags": socket.AI_NUMERICHOST}]

        async def close(self):
            pass


@unittest.skipIf(pi_client is None, "voice requirements not installed")
class PiClientTests(unittest.IsolatedAsyncioTestCase):
    async def serve(self, port, behaviour=lambda n: "normal", host="127.0.0.1", token=None):
        """Fake of voice_server's /ws protocol. behaviour(turn_number) picks normal/drop/stt_error."""
        state = {"turns": 0, "connections": 0, "received": [], "sockets": set()}

        async def socket_handler(request):
            if token and request.headers.get("Authorization") != f"Bearer {token}":
                return web.json_response({"error": "Unauthorized"}, status=401)
            ws = web.WebSocketResponse()
            await ws.prepare(request)
            state["connections"] += 1
            state["sockets"].add(ws)
            received = 0
            async for message in ws:
                if message.type == WSMsgType.BINARY:
                    received += len(message.data)
                elif message.json()["type"] == "start":
                    state["turns"] += 1
                    if behaviour(state["turns"]) == "stt_error":
                        await ws.send_json({"type": "error", "stage": "stt_connect", "error": "ClientConnectorError"})
                        continue
                    await ws.send_json({"type": "ready", "prewarmed": True})
                elif message.json()["type"] == "stop":
                    state["received"].append(received)
                    received = 0
                    if behaviour(state["turns"]) == "drop":
                        await ws.close()
                        break
                    await ws.send_json({"type": "transcript", "text": "How long does the Juniper pump wait before restart?"})
                    await ws.send_json({"type": "answer", "spoken_text": "…", "result": {
                        "status": "answered", "answer": SOURCE["quote"], "sources": [SOURCE]}})
                    await ws.send_bytes(b"\x00\x01" * 2400)
                    await ws.send_bytes(b"\x00\x01" * 2400)
                    await ws.send_json({"type": "done", "timings": {"qa_ms": 1.0}, "errors": []})
            return ws

        async def going_away(app):  # like voice_server: shutdown closes connected clients
            for ws in list(state["sockets"]):
                await ws.close()

        app = web.Application()
        app.on_shutdown.append(going_away)
        app.add_routes([web.get("/ws", socket_handler)])
        runner = web.AppRunner(app)
        await runner.setup()
        await web.TCPSite(runner, host, port).start()
        self.addAsyncCleanup(runner.cleanup)
        state["runner"] = runner
        return state

    def test_server_setting_accepts_names_and_urls_without_fixed_addresses(self):
        self.assertEqual(pi_client.server_url("laptop.lan"), "ws://laptop.lan:8765/ws")
        self.assertEqual(pi_client.server_url("laptop.local:9000"), "ws://laptop.local:9000/ws")
        self.assertEqual(pi_client.server_url("wss://voice.example/ws"), "wss://voice.example/ws")
        for bad in ("http://laptop/ws", "ws://user:pw@laptop/ws", "ws:///ws"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                pi_client.server_url(bad)

    async def test_retries_until_server_starts_then_completes_turn(self):
        port = free_port()
        with TemporaryDirectory() as tmp:
            wav = fixture(tmp, "q.wav")
            client = asyncio.create_task(pi_client.run(f"ws://127.0.0.1:{port}/ws", [wav], tmp, realtime=False))
            await asyncio.sleep(0.8)  # first attempts are refused
            state = await self.serve(port)
            [record] = await client
            self.assertGreater(record["connect_attempts"], 1)
            self.assertIn("ClientConnectorError", record["connect_errors"])
            self.assertEqual((record["status"], record["sources"], record["errors"]), ("answered", [SOURCE], []))
            self.assertEqual(record["audio_out_bytes"], 9600)
            self.assertEqual(state["received"], [6400])  # every input byte reached the server
            with wave.open(record["reply_wav"]) as w:
                self.assertEqual((w.getframerate(), w.getnframes()), (24000, 4800))

    async def test_unavailable_backend_gives_up_after_bounded_attempts(self):
        with TemporaryDirectory() as tmp:
            [record] = await pi_client.run(f"ws://127.0.0.1:{free_port()}/ws", [fixture(tmp, "a.wav")],
                                           realtime=False, attempts=3)
        self.assertIn("unreachable after 3 attempts", record["errors"][0]["error"])

    async def test_token_is_sent_and_a_rejected_token_is_not_retried(self):
        port = free_port()
        state = await self.serve(port, token=TOKEN)
        url = f"ws://127.0.0.1:{port}/ws"
        for token in (None, "w" * 40):
            with self.subTest(token=token), self.assertRaises(pi_client.Unauthorized):
                await pi_client.check(url, token, attempts=5)
        self.assertEqual(state["connections"], 0)
        self.assertEqual((await pi_client.check(url, TOKEN))["connect_attempts"], 1)
        with TemporaryDirectory() as tmp:
            [record] = await pi_client.run(url, [fixture(tmp, "a.wav")], realtime=False, token=TOKEN)
        self.assertEqual((record["status"], record["audio_out_bytes"]), ("answered", 9600))

    async def test_mid_turn_drop_is_reported_not_replayed_and_next_turn_reconnects(self):
        port = free_port()
        state = await self.serve(port, lambda n: "drop" if n == 1 else "normal")
        with TemporaryDirectory() as tmp:
            first, second = await pi_client.run(f"ws://127.0.0.1:{port}/ws", [fixture(tmp, "a.wav"), fixture(tmp, "b.wav")],
                                                realtime=False)
        self.assertEqual(first["errors"][0]["stage"], "connection")
        self.assertNotIn("status", first)
        self.assertEqual(second["status"], "answered")
        self.assertEqual((state["turns"], state["connections"]), (2, 2))

    async def test_server_stt_error_ends_the_turn_without_hanging(self):
        port = free_port()
        await self.serve(port, lambda n: "stt_error")
        with TemporaryDirectory() as tmp:
            [record] = await asyncio.wait_for(
                pi_client.run(f"ws://127.0.0.1:{port}/ws", [fixture(tmp, "a.wav")], realtime=False), 10)
        self.assertEqual(record["errors"], [{"stage": "stt_connect", "error": "ClientConnectorError"}])

    async def test_service_follows_a_backend_that_moves_to_a_new_address(self):
        port = free_port()
        first = await self.serve(port, host="127.0.0.1", token=TOKEN)
        resolver = SwitchableResolver("127.0.0.1")
        with TemporaryDirectory() as tmp:
            state = Path(tmp)
            service = asyncio.create_task(pi_client.watch(f"ws://voice-backend.test:{port}/ws", state, TOKEN,
                                                          realtime=False, resolver=resolver, max_delay=0.2))
            try:
                await until(lambda: (state / "inbox").is_dir())
                fixture(state / "inbox", "q1.wav")
                await until(lambda: (state / "done" / "q1.json").exists())
                await first["runner"].cleanup()  # laptop goes away ...
                await asyncio.sleep(0.6)  # ... and the client keeps retrying the name
                resolver.address = "127.0.0.2"  # ... then the name resolves to a new address
                second = await self.serve(port, host="127.0.0.2", token=TOKEN)
                fixture(state / "inbox", "q2.wav")
                await until(lambda: (state / "done" / "q2.json").exists())
            finally:
                service.cancel()
                await asyncio.gather(service, return_exceptions=True)
            results = [json.loads((state / "done" / f"q{n}.json").read_text()) for n in (1, 2)]
            self.assertEqual([r["status"] for r in results], ["answered", "answered"])
            self.assertEqual((first["turns"], second["turns"]), (1, 1))
            self.assertGreaterEqual(resolver.lookups, 3, "the name is resolved again on every attempt")
            with wave.open(str(state / "replies" / "q2-reply.wav")) as w:
                self.assertEqual(w.getnframes(), 4800)

    async def test_service_moves_failed_turns_aside_without_replaying_them(self):
        port = free_port()
        server = await self.serve(port, lambda n: "drop" if n == 1 else "normal")
        with TemporaryDirectory() as tmp:
            state = Path(tmp)
            (state / "inbox").mkdir()
            fixture(state / "inbox", "a1.wav")
            fixture(state / "inbox", "a2.wav")
            (state / "inbox" / "a3.wav").write_bytes(b"not a wav")
            await asyncio.wait_for(pi_client.watch(f"ws://127.0.0.1:{port}/ws", state, realtime=False,
                                                   max_delay=0.2, stop_when_idle=True), 20)
            failed = {p.name for p in (state / "failed").glob("*.wav")}
            done = {p.name for p in (state / "done").glob("*.wav")}
            self.assertEqual((failed, done), ({"a1.wav", "a3.wav"}, {"a2.wav"}))
            self.assertEqual(json.loads((state / "failed" / "a1.json").read_text())["errors"][0]["stage"], "connection")
            self.assertEqual(json.loads((state / "failed" / "a3.json").read_text())["errors"][0]["stage"], "input")
            self.assertEqual(server["turns"], 2, "the dropped turn was not sent again")
