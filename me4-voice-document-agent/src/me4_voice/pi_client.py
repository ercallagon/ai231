"""Headless voice client for the laptop voice server (intended for the Raspberry Pi).

The Pi always initiates the connection to ``me4_voice.voice_server``'s /ws protocol and
streams recorded PCM16 mono 16 kHz speech at real-time pace. The backend is a URL or
``host[:port]`` (no fixed IPs); the name is resolved afresh on every connection attempt.

  One-off turns:  python -m me4_voice.pi_client --server laptop.lan:8765 --wav q.wav --out-dir replies/
  Service mode:   python -m me4_voice.pi_client --server laptop.lan:8765 --watch /var/lib/me4-voice
  Diagnostics:    python -m me4_voice.pi_client --server laptop.lan:8765 --check

Service mode keeps one connection open and answers each ``inbox/*.wav`` (write ``x.wav.part``
then rename). The question moves to ``done/`` or ``failed/`` with a JSON result beside it,
and the spoken reply goes to ``replies/``. A turn is never replayed: if the connection drops
mid-turn the question goes to ``failed/`` and the client reconnects for the next one.

Token: ``--token-file``, else systemd credential ``voice-token``, else ``ME4_VOICE_TOKEN``.
Exit status 3 means the server rejected the token (do not restart-loop on it).
Only aiohttp is required (requirements-voice.txt).
"""

import argparse
import asyncio
import json
import os
from pathlib import Path
import platform
import sys
from time import perf_counter, time
from urllib.parse import urlsplit
import wave

import aiohttp


IN_RATE, OUT_RATE = 16000, 24000
FRAME_BYTES = 640  # 20 ms of PCM16 at 16 kHz, like a microphone callback
TURN_TIMEOUT_S = 60
IDLE_POLL_S = 0.25
EXIT_UNAUTHORIZED = 3


class Unauthorized(Exception):
    pass


def server_url(value):
    """'laptop.lan', 'laptop.lan:8765', 'ws://…/ws' or 'wss://…/ws' -> a WebSocket URL."""
    value = value.strip()
    if "://" not in value:
        value = f"ws://{value if ':' in value.rsplit(']', 1)[-1] else value + ':8765'}/ws"
    parts = urlsplit(value)
    if parts.scheme not in ("ws", "wss") or not parts.hostname or parts.username or parts.password:
        raise ValueError("--server must be host[:port] or a ws:// or wss:// URL without credentials")
    return value if parts.path not in ("", "/") else value.rstrip("/") + "/ws"


def read_token(token_file=None):
    candidates = [Path(token_file)] if token_file else []
    if os.getenv("CREDENTIALS_DIRECTORY"):
        candidates.append(Path(os.environ["CREDENTIALS_DIRECTORY"]) / "voice-token")
    for path in candidates:
        if path.is_file():
            if token_file and path.stat().st_mode & 0o077:
                raise ValueError(f"{path} must be readable by its owner only (chmod 600)")
            return path.read_text().strip() or None
    return os.getenv("ME4_VOICE_TOKEN", "").strip() or None


def read_wav(path):
    try:
        with wave.open(str(path)) as w:
            if (w.getnchannels(), w.getsampwidth(), w.getframerate()) != (1, 2, IN_RATE):
                raise ValueError(f"{Path(path).name}: need mono PCM16 at {IN_RATE} Hz")
            return w.readframes(w.getnframes())
    except (wave.Error, EOFError) as error:
        raise ValueError(f"{Path(path).name}: not a readable WAV ({error})") from None


def write_wav(path, pcm):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(OUT_RATE)
        w.writeframes(pcm)


def ms(start):
    return round((perf_counter() - start) * 1000, 1)


def log(event, **detail):
    print(json.dumps({"at": round(time(), 3), "event": event, **detail}, ensure_ascii=False), flush=True)


def session_for(resolver=None):
    # No DNS cache: every (re)connect resolves the backend name again, so a changed address is followed.
    return aiohttp.ClientSession(connector=aiohttp.TCPConnector(use_dns_cache=False, resolver=resolver))


async def connect(session, url, token=None, attempts=6, first_delay=0.5, max_delay=8.0, on_retry=None):
    """Open the socket with capped exponential backoff. attempts=None retries until cancelled."""
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    delay, errors, attempt = min(first_delay, max_delay), [], 0
    while True:
        attempt += 1
        started = perf_counter()
        try:
            ws = await session.ws_connect(url, headers=headers, heartbeat=20,
                                          timeout=aiohttp.ClientWSTimeout(ws_close=5))
            return ws, {"connect_ms": ms(started), "connect_attempts": attempt, "connect_errors": errors}
        except aiohttp.WSServerHandshakeError as error:
            if error.status in (401, 403):
                raise Unauthorized(f"server rejected the client (HTTP {error.status})") from None
            errors.append(f"HTTP {error.status}")
        except (aiohttp.ClientError, OSError, asyncio.TimeoutError) as error:
            errors.append(type(error).__name__)
        if attempts is not None and attempt >= attempts:
            raise ConnectionError(f"voice server unreachable after {attempt} attempts: {errors[-1]}")
        if on_retry:
            on_retry(attempt, errors[-1], delay)
        await asyncio.sleep(delay)
        delay = min(delay * 2, max_delay)
        errors = errors[-5:]


async def turn(ws, pcm, realtime=True):
    """One push-to-talk turn. Returns (summary, reply PCM); raises ConnectionError if the socket drops."""
    record = {"audio_in_s": round(len(pcm) / 2 / IN_RATE, 3), "audio_out_bytes": 0, "errors": []}
    audio = bytearray()
    await ws.send_json({"type": "start"})
    started = perf_counter()
    for i in range(0, len(pcm), FRAME_BYTES):
        await ws.send_bytes(pcm[i:i + FRAME_BYTES])
        if realtime:
            await asyncio.sleep(max(0.0, started + (i + FRAME_BYTES) / 2 / IN_RATE - perf_counter()))
    stop = perf_counter()
    await ws.send_json({"type": "stop"})
    while True:
        message = await ws.receive(timeout=TURN_TIMEOUT_S)
        if message.type == aiohttp.WSMsgType.BINARY:
            if not audio:
                record["stop_to_first_audio_ms"] = ms(stop)
            audio += message.data
            continue
        if message.type != aiohttp.WSMsgType.TEXT:
            raise ConnectionError(f"socket ended mid-turn ({message.type.name})")
        data = json.loads(message.data)
        kind = data.get("type")
        if kind == "ready":
            record["ready_ms"] = ms(started)
        elif kind == "transcript":
            record.update(transcript=data.get("text", ""), stop_to_transcript_ms=ms(stop))
        elif kind == "answer":
            result = data.get("result") or {}
            record.update(status=result.get("status"), answer=result.get("answer"), spoken_text=data.get("spoken_text"),
                          sources=[{k: s.get(k) for k in ("path", "locator", "quote")} for s in result.get("sources") or []],
                          stop_to_answer_ms=ms(stop))
        elif kind == "error":  # e.g. the laptop could not open its STT stream; nothing more will follow
            record["errors"].append({"stage": data.get("stage"), "error": data.get("error")})
            break
        elif kind == "done":
            record.update(stop_to_done_ms=ms(stop), server_timings=data.get("timings"))
            record["errors"] += data.get("errors") or []
            break
    record["audio_out_bytes"] = len(audio)
    record["audio_out_s"] = round(len(audio) / 2 / OUT_RATE, 3)
    return record, bytes(audio)


def host_info():
    return {"machine": platform.machine(), "python": platform.python_version(), "aiohttp": aiohttp.__version__}


async def run(url, wavs, out_dir=None, realtime=True, idle_s=0.0, attempts=6, token=None, resolver=None):
    """One turn per WAV; reconnects between turns after a failure. Returns the per-turn records."""
    results, ws = [], None
    async with session_for(resolver) as session:
        try:
            for index, path in enumerate(wavs):
                record = {"wav": str(path), "host": host_info()}
                try:
                    if ws is None or ws.closed:
                        ws, info = await connect(session, url, token, attempts)
                        record.update(info)
                        if idle_s:  # a real client is connected before the user speaks
                            await asyncio.sleep(idle_s)
                    summary, audio = await turn(ws, read_wav(path), realtime)
                    record.update(summary)
                    if out_dir and audio:
                        out = Path(out_dir) / f"{index + 1:02d}-{Path(path).stem}-reply.wav"
                        write_wav(out, audio)
                        record["reply_wav"] = str(out)
                except (ConnectionError, aiohttp.ClientError, asyncio.TimeoutError) as error:
                    record["errors"] = record.get("errors", []) + [{"stage": "connection", "error": str(error) or type(error).__name__}]
                    if ws is not None:
                        await ws.close()
                    ws = None  # reconnect before the next turn; this turn is not replayed
                print(json.dumps(record, ensure_ascii=False), flush=True)
                results.append(record)
        finally:
            if ws is not None:
                await ws.close()
    return results


def ok(record):
    return bool(record.get("status")) and not record.get("errors")


async def watch(url, state_dir, token=None, realtime=True, resolver=None, max_delay=30.0, stop_when_idle=False):
    """Service mode. Runs until cancelled (or, for tests, until the inbox is empty)."""
    state = Path(state_dir)
    dirs = {name: state / name for name in ("inbox", "done", "failed", "replies")}
    for path in dirs.values():
        path.mkdir(parents=True, exist_ok=True)
    log("started", server=url, state_dir=str(state), token=bool(token), **host_info())
    ws = None
    async with session_for(resolver) as session:
        try:
            while True:
                if ws is None or ws.closed:
                    ws, info = await connect(session, url, token, attempts=None, max_delay=max_delay,
                                             on_retry=lambda n, e, d: log("connect_retry", attempt=n, error=e, next_s=d))
                    log("connected", **info)
                pending = sorted(dirs["inbox"].glob("*.wav"))
                if not pending:
                    if stop_when_idle:
                        return
                    try:  # keep reading so heartbeats are answered and a dead link is noticed
                        message = await ws.receive(timeout=IDLE_POLL_S)
                        if message.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                            log("disconnected", reason=message.type.name)
                            ws = None
                    except asyncio.TimeoutError:
                        pass
                    continue
                path = pending[0]
                record = {"wav": path.name}
                try:
                    summary, audio = await turn(ws, read_wav(path), realtime)
                    record.update(summary)
                    if audio:
                        reply = dirs["replies"] / f"{path.stem}-reply.wav"
                        write_wav(reply, audio)
                        record["reply_wav"] = str(reply)
                except ValueError as error:  # unreadable question file
                    record["errors"] = [{"stage": "input", "error": str(error)}]
                except (ConnectionError, aiohttp.ClientError, asyncio.TimeoutError) as error:
                    record["errors"] = [{"stage": "connection", "error": str(error) or type(error).__name__}]
                    await ws.close()
                    ws = None
                target = dirs["done" if ok(record) else "failed"]
                path.rename(target / path.name)
                (target / f"{path.stem}.json").write_text(json.dumps(record, ensure_ascii=False, indent=2))
                log("turn", **{k: record.get(k) for k in ("wav", "status", "transcript", "audio_out_bytes",
                                                          "stop_to_first_audio_ms", "errors")})
        finally:
            if ws is not None:
                await ws.close()


async def check(url, token=None, attempts=3, resolver=None):
    async with session_for(resolver) as session:
        ws, info = await connect(session, url, token, attempts)
        await ws.close()
    return info


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--server", default=os.getenv("ME4_VOICE_SERVER"),
                        help="laptop host[:port] or ws(s):// URL (or ME4_VOICE_SERVER)")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--wav", action="append", type=Path, help="mono PCM16 16 kHz question (repeatable)")
    mode.add_argument("--watch", type=Path, metavar="STATE_DIR", help="service mode: answer STATE_DIR/inbox/*.wav")
    mode.add_argument("--check", action="store_true", help="connect and authenticate once, then exit")
    parser.add_argument("--token-file", type=Path, help="file holding the shared voice token (mode 600)")
    parser.add_argument("--out-dir", type=Path, help="with --wav: save each spoken reply as a 24 kHz WAV here")
    parser.add_argument("--fast", action="store_true", help="send audio as fast as possible instead of real time")
    parser.add_argument("--idle", type=float, default=2.0, help="with --wav: seconds connected before the first turn")
    parser.add_argument("--connect-attempts", type=int, default=6, help="with --wav or --check (service mode retries forever)")
    parser.add_argument("--max-backoff", type=float, default=30.0, help="service mode: longest wait between connection attempts")
    args = parser.parse_args()
    try:
        if not args.server:
            raise ValueError("set --server or ME4_VOICE_SERVER")
        url, token = server_url(args.server), read_token(args.token_file)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    try:
        if args.check:
            log("check_ok", server=url, **asyncio.run(check(url, token, args.connect_attempts)))
            return
        if args.watch:
            asyncio.run(watch(url, args.watch, token, not args.fast, max_delay=args.max_backoff))
            return
        if args.out_dir:
            args.out_dir.mkdir(parents=True, exist_ok=True)
        results = asyncio.run(run(url, args.wav, args.out_dir, not args.fast, args.idle, args.connect_attempts, token))
    except Unauthorized as error:
        log("unauthorized", server=url, error=str(error))
        sys.exit(EXIT_UNAUTHORIZED)
    except ConnectionError as error:
        log("unreachable", server=url, error=str(error))
        sys.exit(2)
    except KeyboardInterrupt:
        return
    sys.exit(0 if all(ok(r) for r in results) else 1)


if __name__ == "__main__":
    main()
