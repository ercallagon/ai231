"""Focused loopback check with simulated evdev, devices, and cloud voice response."""

import asyncio
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import unittest

from aiohttp import web

from me4_voice.pi_ptt import F8, INPUT_EVENT


class PushToTalkTest(unittest.IsolatedAsyncioTestCase):
    async def test_late_server_and_one_key_controlled_turn(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        fifo = root / "keyboard"
        os.mkfifo(fifo)
        keys = os.open(fifo, os.O_RDWR | os.O_NONBLOCK)
        self.addCleanup(os.close, keys)
        # Emulate ALSA subprocess contracts without touching the host's audio devices.
        for name, script in {
            "arecord": ("import signal,sys,time\n"
                        "def interrupted(*args):\n"
                        " print('read error: Interrupted system call', file=sys.stderr); sys.exit(1)\n"
                        "signal.signal(signal.SIGINT, interrupted)\n"
                        "while True:\n"
                        " sys.stdout.buffer.write(bytes(640)); sys.stdout.buffer.flush(); time.sleep(.02)\n"),
            "aplay": ("import os,sys\n"
                      "with open(os.environ['PTT_TEST_AUDIO'], 'ab') as target: "
                      "target.write(sys.stdin.buffer.read())\n"),
        }.items():
            path = root / name
            path.write_text(f"#!{sys.executable}\n"+script)
            path.chmod(0o700)

        listener = socket.socket()
        self.addCleanup(listener.close)
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        sessions, model_calls = [], []
        reply = b"\x01\x00" * 120
        citation = {"path":"Field Package/Manuals/Harbor handbook.pdf","locator":"page 2"}
        async def voice(request):
            ws = web.WebSocketResponse()
            await ws.prepare(request)
            sessions.append(ws)
            assert (await ws.receive_json())["type"] == "start"
            await ws.send_json({"type":"ready"})
            captured = 0
            async for event in ws:
                if isinstance(event.data,bytes):
                    captured += len(event.data)
                    continue
                if json.loads(event.data)["type"] == "stop":
                    model_calls.append(captured)
                    await ws.send_json({"type":"transcript","text":"How long?"})
                    await ws.send_json({"type":"answer","result":{"answer":"73 seconds","sources":[citation]},
                                        "spoken_text":"73 seconds, page 2."})
                    await ws.send_bytes(reply)
                    await ws.send_json({"type":"done","errors":[],"usage":{}})
            return ws

        async def status(_):
            return web.json_response({"documents":{"available":True,"state":"ready"}})
        app = web.Application()
        app.add_routes([web.get("/api/status",status),web.get("/ws",voice)])
        runner = web.AppRunner(app)
        self.addAsyncCleanup(runner.cleanup)
        client = await asyncio.create_subprocess_exec(sys.executable, "-B", "-m", "me4_voice.pi_ptt",
            "--trigger", str(fifo), "--microphone", "test-input", "--speaker", "test-output",
            "--server", f"127.0.0.1:{port}", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            env=dict(os.environ, PATH=f"{root}:"+os.environ["PATH"], PTT_TEST_AUDIO=str(root/"audio")))
        async def stop():
            if client.returncode is None:
                client.terminate()
                await client.wait()
        self.addAsyncCleanup(stop)
        async def event(name):
            while True:
                line = await asyncio.wait_for(client.stdout.readline(),timeout=5)
                self.assertTrue(line, "client exited")
                payload = json.loads(line)
                if payload["event"] == name:
                    return payload
        def key(code=F8, value=1):
            os.write(keys, INPUT_EVENT.pack(0,0,1,code,value))
        await event("waiting_for_server")
        key()
        await asyncio.sleep(.25)
        await runner.setup()
        await web.SockSite(runner, listener).start()
        initial = await event("ready")
        self.assertGreaterEqual(initial["startup_ms"],250)
        key(value=2)  # Repeat events from holding the key must not trigger.
        key(code=F8+1)
        await asyncio.sleep(.15)
        self.assertFalse(sessions)
        key()
        await event("listening")
        await asyncio.sleep(.27)
        key(value=0)
        key()
        result = await event("turn_finished")
        self.assertEqual(len(model_calls),1)
        self.assertGreater(model_calls[0],0)
        self.assertEqual(result["answer"]["sources"],[citation])
        self.assertEqual(result["audio_out_bytes"],len(reply))
        self.assertTrue((root/"audio").read_bytes().endswith(reply))
        await event("ready")
        await asyncio.sleep(.15)
        self.assertEqual(len(sessions),1)
        print(f"Simulated late server became ready at {initial['startup_ms']} ms; "
              f"{model_calls[0]} simulated microphone bytes and {len(reply)} reply bytes.")


if __name__ == "__main__":
    unittest.main()
