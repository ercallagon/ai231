"""Monitor-free Pi push-to-talk over the existing ME4 voice WebSocket."""

import argparse
import asyncio
from contextlib import suppress
import math
import os
from pathlib import Path
import signal
import struct
from time import perf_counter
from urllib.parse import urlsplit

import aiohttp

from .pi_client import (EXIT_UNAUTHORIZED, IN_RATE, OUT_RATE, Unauthorized,
                        connect, log, ms, read_token, server_url, session_for)


INPUT_EVENT = struct.Struct("@llHHi")  # Linux input_event, in the host ABI
F8 = 66
MAX_CAPTURE_S = 20
PIPEWIRE = "pipewire:"
# Communication role: this Pi's WirePlumber stores the Music role at 0.027 gain. No fallback to another device.
STREAM_PROPS = "{ media.role = Communication node.dont-fallback = true node.dont-reconnect = true }"


def pipewire_node(device):
    """Node name for a "pipewire:<node.name>" device, such as the echo-cancel source or sink; else None."""
    return device.removeprefix(PIPEWIRE) if device.startswith(PIPEWIRE) else None


def capture_command(microphone, continuous=False):
    if node := pipewire_node(microphone):
        return ("pw-record", "--target", node, "-P", STREAM_PROPS, "--raw", "--format", "s16",
                "--rate", str(IN_RATE), "--channels", "1", "-")
    duration = () if continuous else ("-d", str(MAX_CAPTURE_S))
    return ("arecord", "-q", "-D", microphone, "-t", "raw", "-f", "S16_LE",
            "-r", str(IN_RATE), "-c", "1", *duration)


class Button:
    def __init__(self, path, code):
        self.path, self.code = path, code
        self.pressed = asyncio.Event()
        self.removed = False
        self.pending = bytearray()

    def __enter__(self):
        self.fd = os.open(self.path, os.O_RDONLY | os.O_NONBLOCK)
        self.loop = asyncio.get_running_loop()
        self.loop.add_reader(self.fd, self.read)
        return self

    def __exit__(self, *exc):
        self.loop.remove_reader(self.fd)
        os.close(self.fd)

    def read(self):
        try:
            data = os.read(self.fd, INPUT_EVENT.size * 16)
        except BlockingIOError:
            return
        except OSError:
            data = b""
        if not data:
            self.removed = True
            self.loop.remove_reader(self.fd)
            self.pressed.set()
            return
        self.pending.extend(data)
        count = len(self.pending) // INPUT_EVENT.size * INPUT_EVENT.size
        for _, _, kind, key, value in INPUT_EVENT.iter_unpack(self.pending[:count]):
            if kind == 1 and key == self.code and value == 1:
                self.pressed.set()
        del self.pending[:count]

    async def wait(self):
        await self.pressed.wait()
        self.clear()

    def clear(self):
        self.pressed.clear()
        if self.removed:
            raise OSError("Trigger disconnected; waiting for the supervisor to restart the client.")


async def ready(session, url, token):
    parts = urlsplit(url)
    scheme = "https" if parts.scheme == "wss" else "http"
    status_url = f"{scheme}://{parts.netloc}/api/status"
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    async with session.get(status_url, headers=headers, timeout=aiohttp.ClientTimeout(total=2)) as response:
        if response.status in {401, 403}:
            raise Unauthorized("The voice server rejected the client.")
        if response.status != 200:
            return False
        documents = (await response.json()).get("documents", {})
        return documents.get("available") and documents.get("state") in {"ready", "enriching", "indexing"}


def playback_command(speaker):
    if node := pipewire_node(speaker):
        return ("pw-play", "--target", node, "-P", STREAM_PROPS, "--raw", "--format", "s16",
                "--rate", str(OUT_RATE), "--channels", "1", "-")
    return ("aplay", "-q", "-D", speaker, "-t", "raw", "-f", "S16_LE",
            "-r", str(OUT_RATE), "-c", "1")


def cue_pcm(notes=(660, 880), duration=.12):
    samples = []
    count = round(OUT_RATE * duration)
    for frequency in notes:
        samples.extend(int(5500 * math.sin(math.pi * i / count)
                           * math.sin(2 * math.pi * frequency * i / OUT_RATE)) for i in range(count))
    return struct.pack(f"<{len(samples)}h", *samples)


SCHEDULE_CUES = {"timer": cue_pcm((880, 660, 880)), "alarm": cue_pcm((880, 440, 880, 440), .15)}


async def schedule_cue(device, audio):
    async with asyncio.timeout(3), Speaker(device) as speaker:
        await speaker.write(audio)
        await speaker.finish()


async def cue(speaker):
    samples = [int(6500 * math.sin(2 * math.pi * 880 * i / OUT_RATE))
               for i in range(OUT_RATE // 6)]
    tone = struct.pack(f"<{len(samples)}h", *samples)
    player = await asyncio.create_subprocess_exec(*playback_command(speaker),
                                                   stdin=asyncio.subprocess.PIPE)
    await player.communicate(tone)
    if player.returncode:
        raise OSError("USB speaker cue failed.")


async def capture(send, stop, microphone, on_listening=None, *, continuous=False):
    pipewire = pipewire_node(microphone) is not None
    recorder = await asyncio.create_subprocess_exec(
        *capture_command(microphone, continuous),
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )

    async def forward():
        count = 0
        while True:
            async with asyncio.timeout(3 if continuous or pipewire else None):
                data = await recorder.stdout.read(1280)
            if not data:
                break
            await send(data)
            count += len(data)
        return count

    forwarding = asyncio.create_task(forward())
    pressed = asyncio.create_task(stop())
    diagnostics = asyncio.create_task(recorder.stderr.read())
    try:
        if on_listening:
            await on_listening()
        # arecord ends itself after -d; pw-record has no duration, so the host applies the same limit.
        limit = MAX_CAPTURE_S if pipewire and not continuous else None
        done, _ = await asyncio.wait((pressed, forwarding), timeout=limit, return_when=asyncio.FIRST_COMPLETED)
        interrupted = False
        if pressed in done or not done:
            if pressed in done:
                pressed.result()
            if recorder.returncode is None:
                with suppress(ProcessLookupError):
                    recorder.send_signal(signal.SIGINT)
                    interrupted = True
        stopped = perf_counter()
        count = await forwarding
        code = await recorder.wait()
        stderr = await diagnostics
        # The Pi's arecord can report EINTR and exit 1 on an intentional Stop; pw-record exits 1 silently.
        expected_stop = interrupted and (code in {130, -signal.SIGINT}
                                         or (code == 1 and b"Interrupted system call" in stderr)
                                         or (pipewire and code in {0, 1} and not stderr.strip()))
        if (not count and not (continuous and interrupted)
                or (continuous and not interrupted) or (code != 0 and not expected_stop)):
            raise OSError("USB microphone capture failed.")
        return stopped, count
    finally:
        for task in (pressed, forwarding):
            if not task.done():
                task.cancel()
        await asyncio.gather(pressed, forwarding, return_exceptions=True)
        if recorder.returncode is None:
            with suppress(ProcessLookupError):
                recorder.kill()
            await recorder.wait()
        await diagnostics


class Speaker:
    def __init__(self, device):
        self.device = device
        self.player = None
        self.count = 0
        self.stopped = False

    async def __aenter__(self):
        return self

    async def write(self, pcm):
        if self.stopped:  # stale-audio fence: an interrupted reply never reaches the speaker again
            return
        if self.player is None:
            self.player = await asyncio.create_subprocess_exec(
                *playback_command(self.device), stdin=asyncio.subprocess.PIPE)
        if self.stopped:
            await self.stop()  # a barge-in may have arrived while the playback process was starting
            return
        try:
            self.player.stdin.write(pcm)
            await self.player.stdin.drain()
        except (BrokenPipeError, ConnectionResetError):
            if not self.stopped:
                raise
        if not self.stopped:
            self.count += len(pcm)

    async def finish(self):
        if self.stopped:
            return
        if self.player is None:
            raise OSError("No reply PCM received.")
        self.player.stdin.close()
        if await asyncio.wait_for(self.player.wait(), timeout=30) and not self.stopped:
            raise OSError("USB speaker playback failed.")

    async def __aexit__(self, *exc):
        await self.stop()

    async def stop(self):
        """Abort queued playback for this turn and reap the owned sink process."""
        self.stopped = True
        if self.player is not None and self.player.returncode is None:
            with suppress(ProcessLookupError):
                self.player.kill()
            await self.player.wait()


async def reply(ws, speaker, stopped):
    result = {}
    async with Speaker(speaker) as sink:
        while True:
            message = await ws.receive(timeout=40)
            if message.type == aiohttp.WSMsgType.BINARY:
                if not sink.count:
                    result["stop_to_first_pcm_ms"] = ms(stopped)
                await sink.write(message.data)
                continue
            if message.type != aiohttp.WSMsgType.TEXT:
                raise ConnectionError("Voice connection closed before completion.")
            event = message.json()
            if event["type"] == "transcript":
                result.update(transcript=event["text"], stop_to_transcript_ms=ms(stopped))
            elif event["type"] == "answer":
                result.update(answer=event["result"], spoken_text=event["spoken_text"])
            elif event["type"] == "error":
                raise ConnectionError(f"Voice error at {event.get('stage', 'unknown')}.")
            elif event["type"] == "done":
                result.update(errors=event["errors"], usage=event["usage"])
                break
        await sink.finish()
        return result | {"audio_out_bytes": sink.count, "stop_to_playback_drain_ms": ms(stopped)}


async def serve(args):
    started = perf_counter()
    url, token = server_url(args.server), read_token(args.token_file)
    async with session_for() as session:
        with Button(args.trigger, args.key) as button:
            while True:
                try:
                    online = await ready(session, url, token)
                except (aiohttp.ClientError, TimeoutError):
                    online = False
                if not online:
                    log("waiting_for_server")
                    while not online:
                        await asyncio.sleep(1)
                        button.clear()
                        try:
                            online = await ready(session, url, token)
                        except (aiohttp.ClientError, TimeoutError):
                            continue
                button.clear()
                log("ready", startup_ms=ms(started))
                await button.wait()
                try:
                    ws, _ = await connect(session, url, token, attempts=1)
                    async with ws:
                        await ws.send_json({"type": "start"})
                        event = await ws.receive_json(timeout=8)
                        if event["type"] != "ready":
                            raise ConnectionError(f"Microphone stream unavailable at {event.get('stage', 'start')}.")
                        await cue(args.speaker)
                        button.clear()
                        log("listening")
                        stopped, count = await capture(ws.send_bytes, button.wait, args.microphone)
                        await ws.send_json({"type": "stop"})
                        result = await reply(ws, args.speaker, stopped)
                        log("turn_finished", audio_in_bytes=count, **result)
                except (aiohttp.ClientError, TimeoutError, OSError, RuntimeError) as error:
                    log("turn_failed", kind=type(error).__name__, reason=str(error))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server", default="127.0.0.1:8765")
    parser.add_argument("--trigger", required=True, type=Path, help="/dev/input/by-id/…-event-kbd")
    parser.add_argument("--key", type=int, default=F8, help="Linux EV_KEY code, defaults to F8")
    parser.add_argument("--microphone", required=True, help="ALSA input device or pipewire:<node.name>")
    parser.add_argument("--speaker", required=True, help="ALSA output device or pipewire:<node.name>")
    parser.add_argument("--token-file", type=Path)
    try:
        asyncio.run(serve(parser.parse_args()))
    except Unauthorized:
        return EXIT_UNAUTHORIZED
    except OSError as error:
        log("device_unavailable", reason=str(error))
        return 1
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
