"""Laptop browser voice slice: push-to-talk -> Nova-3 -> ME4 ask -> Aura-2.

Run:  PYTHONPATH=src python -m me4_voice.voice_server --db data/documents.sqlite
Then open http://localhost:8765 on the laptop.

WebSocket /ws protocol (one utterance at a time):
  client -> {"type":"start"}, binary PCM16 mono 16 kHz frames, {"type":"stop"}
  server -> {"type":"ready"}, {"type":"interim","text"}, {"type":"transcript",...},
            {"type":"answer",...}, binary PCM16 mono 24 kHz chunks, {"type":"done","timings",...}
"""

import argparse
import asyncio
from contextlib import closing
import hmac
import ipaddress
import os
import json
from pathlib import Path
import re
import sqlite3
from time import perf_counter, time
from urllib.parse import urlsplit

import aiohttp
from aiohttp import web

from . import deepgram as dg
from . import jobs
from .__main__ import ask
from .research import research


STATIC = Path(__file__).resolve().parent / "static"
MAX_UTTERANCE_S = 30
TOKEN_NAME = "ME4_VOICE_TOKEN"
COOKIE = "me4_voice_token"
MIN_TOKEN_CHARS = 32


def voice_token():
    """Shared client token from the environment or private configs/voice.local.env, or None."""
    if token := os.getenv(TOKEN_NAME, "").strip():
        return check_token(token)
    project = Path(__file__).resolve().parents[2]
    path = project / "configs" / "voice.local.env"
    if not path.is_file():
        return None
    if not path.resolve().is_relative_to(project) or path.stat().st_mode & 0o077:
        raise ValueError("ME4 credential file must be private and inside ME4.")
    for line in path.read_text().splitlines():
        name, _, value = line.strip().removeprefix("export ").partition("=")
        if name.strip() == TOKEN_NAME and (token := value.strip().strip("\"'")):
            return check_token(token)
    return None


def check_token(token):
    if len(token) < MIN_TOKEN_CHARS:
        raise ValueError(f"{TOKEN_NAME} must be at least {MIN_TOKEN_CHARS} characters.")
    return token


def is_loopback(host):
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def same_origin(request):
    origin = request.headers.get("Origin")
    if origin is None:  # non-browser clients such as the Pi client send none
        return True
    try:
        return urlsplit(origin).netloc.lower() == request.host.lower()
    except ValueError:
        return False


def guard(token):
    """Refuse cross-site WebSocket use and, with a token, every unauthenticated request (loopback included)."""
    @web.middleware
    async def middleware(request, handler):
        if request.path == "/ws" and not same_origin(request):
            return web.json_response({"error": "Cross-origin WebSocket refused."}, status=403)
        if token is None:
            return await handler(request)
        offered = request.headers.get("Authorization", "").removeprefix("Bearer ").strip() or request.cookies.get(COOKIE, "")
        if hmac.compare_digest(offered.encode(), token.encode()):
            return await handler(request)
        login = request.query.get("token", "")
        if request.path == "/" and request.method == "GET" and login and hmac.compare_digest(login.encode(), token.encode()):
            response = web.Response(status=303, headers={"Location": "/"})  # drop the token from the address bar
            response.set_cookie(COOKIE, token, httponly=True, samesite="Strict", max_age=30 * 86400, path="/")
            return response
        return web.json_response({"error": "Unauthorized. Browsers: open /?token=<voice token> once."}, status=401)
    return middleware


def spoken_locator(locator):
    """'Commissioning / Restart (lines 9–9)' -> 'Commissioning, Restart, line 9' for speech only."""
    locator = re.sub(r"lines (\d+)–\1\b", r"line \1", locator)
    locator = re.sub(r"lines (\d+)–(\d+)", r"lines \1 to \2", locator)
    return re.sub(r"\s*\((line[^)]*)\)", r", \1", locator).replace(" / ", ", ")


def spoken(result):
    if result.get("status") != "answered":
        return result.get("answer") or "I could not verify an answer from the indexed evidence."
    source = result["sources"][0]
    return f"{result['answer']} That is from {Path(source['path']).name}, {spoken_locator(source['locator'])}."


def index_keyterms(db_path, limit=50):
    """Domain vocabulary for Nova-3 keyterm prompting: indexed section headings and capitalised terms."""
    common = {"The", "This", "That", "These", "A", "An", "If", "In", "On", "For", "And", "Of", "To", "Is", "Are",
              "Use", "Keep", "Do", "Not", "With", "At", "By", "From", "Page", "Slide", "Lines", "Line", "Notes"}
    counts = {}
    with closing(sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True)) as db:
        for locator, text in db.execute("SELECT locator, text FROM evidence"):
            heading = re.sub(r"\s*\(lines?[^)]*\)", "", locator)
            words = [w for part in heading.split(" / ") for w in re.findall(r"[A-Za-z][A-Za-z-]{2,}", part)]
            words += re.findall(r"\b[A-Z][a-z]{2,}(?:-\d+)?\b", text)
            for word in words:
                if word not in common and not re.fullmatch(r"(page|slide|lines?|notes)", word, re.I):
                    counts[word] = counts.get(word, 0) + 1
    return [w for w, _ in sorted(counts.items(), key=lambda item: (-item[1], item[0]))][:limit]


def ask_sync(db_path, question, bge_model):
    with closing(sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True)) as db:
        return ask(db, question, bge_model)


class VoiceApp:
    def __init__(self, db_path, bge_model=None, log_path=None, keyterms=()):
        self.db_path, self.bge_model, self.keyterms = db_path, bge_model, keyterms
        self.log_path = Path(log_path) if log_path else None
        self.key = dg.api_key()
        self.sockets = set()

    async def close_sockets(self, app):
        # A permanently connected Pi would otherwise hold graceful shutdown open until its timeout.
        for ws in list(self.sockets):
            await ws.close(code=aiohttp.WSCloseCode.GOING_AWAY, message=b"server shutdown")

    def log(self, record):
        if self.log_path:
            with self.log_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")

    async def index(self, request):
        return web.FileResponse(STATIC / "voice.html")

    async def socket(self, request):
        ws = web.WebSocketResponse(max_msg_size=2**22, heartbeat=20)
        await ws.prepare(request)
        self.sockets.add(ws)
        async def interim(text):
            if not ws.closed:
                await ws.send_json({"type": "interim", "text": text})

        async def opened():
            # Pre-open the next STT stream so speech streams live from the first frame.
            t = dg.Transcriber(session, self.key, interim, self.keyterms)
            await t.start()
            return t

        async with aiohttp.ClientSession() as session:
            pending, transcriber = asyncio.create_task(opened()), None
            try:
                async for message in ws:
                    if message.type == aiohttp.WSMsgType.BINARY and transcriber:
                        if transcriber.audio_bytes < MAX_UTTERANCE_S * dg.STT_RATE * 2:
                            await transcriber.send(message.data)
                    elif message.type == aiohttp.WSMsgType.TEXT:
                        kind = json.loads(message.data).get("type")
                        if kind == "start" and transcriber is None:
                            try:
                                transcriber = await pending
                                if not transcriber.usable:  # expired while idle: reopen
                                    transcriber = await opened()
                                await ws.send_json({"type": "ready", "prewarmed": True, **transcriber.timings})
                            except (aiohttp.ClientError, asyncio.TimeoutError) as error:
                                await ws.send_json({"type": "error", "stage": "stt_connect", "error": type(error).__name__})
                                transcriber = None
                            pending = asyncio.create_task(opened()) if transcriber is None else None
                        elif kind == "stop" and transcriber:
                            await self.turn(ws, session, transcriber)
                            transcriber, pending = None, asyncio.create_task(opened())
            finally:
                self.sockets.discard(ws)
                if pending:
                    pending.cancel()
                    try:
                        t = await pending
                        await t.ws.close()
                    except (asyncio.CancelledError, aiohttp.ClientError, asyncio.TimeoutError):
                        pass
        return ws

    async def turn(self, ws, session, transcriber):
        stop = perf_counter()
        record = {"at": time(), "errors": []}
        timings = {}
        transcript = await transcriber.finish()
        timings.update(transcriber.timings)
        record.update(transcript=transcript, stt_usage=transcriber.usage())
        record["errors"] += [{"stage": "stt", **e} for e in transcriber.errors]
        await ws.send_json({"type": "transcript", "text": transcript, "stt_finalize_ms": timings["stt_finalize_ms"]})
        if transcript:
            qa_start = perf_counter()
            try:
                result = await asyncio.to_thread(ask_sync, self.db_path, transcript, self.bge_model)
            except (OSError, sqlite3.Error, ValueError, RuntimeError) as error:
                result = {"status": "error", "answer": "The document service is unavailable.", "sources": [],
                          "reason": f"{type(error).__name__}: {error}"}
                record["errors"].append({"stage": "qa", "error": result["reason"]})
            timings["qa_ms"] = dg.ms(qa_start)
        else:
            result = {"status": "no_speech", "answer": "I did not catch a question.", "sources": []}
        text = spoken(result)
        answer = {k: result.get(k) for k in ("status", "answer", "reason", "sources", "timings", "model", "usage")}
        await ws.send_json({"type": "answer", "result": answer, "spoken_text": text, "qa_ms": timings.get("qa_ms")})
        tts_start = perf_counter()
        tts_usage = None
        try:
            async for item in dg.synthesize(session, self.key, text):
                if isinstance(item, dict):
                    tts_usage = item
                else:
                    if "first_audio_sent_ms" not in timings:
                        timings["tts_first_byte_ms"] = dg.ms(tts_start)
                        timings["first_audio_sent_ms"] = dg.ms(stop)
                    await ws.send_bytes(item)
        except (aiohttp.ClientError, asyncio.TimeoutError, RuntimeError) as error:
            record["errors"].append({"stage": "tts", "error": f"{type(error).__name__}: {error}"[:300]})
        timings["total_ms"] = dg.ms(stop)
        record.update(result=answer, spoken_text=text, tts_usage=tts_usage, timings=timings)
        self.log(record)
        await ws.send_json({"type": "done", "timings": timings, "errors": record["errors"],
                            "usage": {"stt": record["stt_usage"], "tts": tts_usage}})


async def research_request(request):
    """Validated (question, domains), or an error response. Shared by the direct and job endpoints."""
    if request.content_type != "application/json":
        return web.json_response({"error": "Send a JSON research question."}, status=415)
    try:
        body = await request.json()
    except (ValueError, UnicodeError):
        return web.json_response({"error": "Invalid JSON request."}, status=400)
    question = body.get("question") if isinstance(body, dict) else None
    domain = body.get("domain", "") if isinstance(body, dict) else ""
    if not isinstance(question, str) or not 1 <= len(question.strip()) <= 400:
        return web.json_response({"error": "Enter a question of 1–400 characters."}, status=400)
    if not isinstance(domain, str) or len(domain) > 253 or (
        domain and not re.fullmatch(r"(?:[a-zA-Z0-9](?:[a-zA-Z0-9-]*[a-zA-Z0-9])?\.)+[a-zA-Z]{2,}", domain)
    ):
        return web.json_response({"error": "Enter a domain such as python.org."}, status=400)
    return question, (domain,) if domain else ()


async def research_query(request):
    parsed = await research_request(request)
    if isinstance(parsed, web.Response):
        return parsed
    try:
        result = await asyncio.to_thread(research, *parsed)
    except (OSError, RuntimeError, ValueError):
        return web.json_response({"error": "Web research is unavailable. Check the provider configuration or try again."},
                                 status=502)
    return web.json_response(result)


class JobRoutes:
    """Submit and view durable web research jobs. The separate worker process runs them."""

    def __init__(self, jobs_db):
        self.jobs_db = jobs_db
        if jobs_db:
            jobs.initialize(jobs_db)

    def disabled(self):
        return web.json_response({"error": "Background jobs are not enabled. Start the server with --jobs-db."},
                                 status=503)

    async def submit(self, request):
        if not self.jobs_db:
            return self.disabled()
        parsed = await research_request(request)
        if isinstance(parsed, web.Response):
            return parsed
        job_id = await asyncio.to_thread(jobs.submit, self.jobs_db, *parsed)
        return web.json_response(await asyncio.to_thread(jobs.get, self.jobs_db, job_id), status=202)

    async def recent(self, request):
        if not self.jobs_db:
            return self.disabled()
        return web.json_response({"jobs": await asyncio.to_thread(jobs.recent, self.jobs_db)})

    async def one(self, request):
        if not self.jobs_db:
            return self.disabled()
        job = await asyncio.to_thread(jobs.get, self.jobs_db, request.match_info["job_id"], True)
        return web.json_response(job) if job else web.json_response({"error": "No such job."}, status=404)

    async def retry(self, request):
        if not self.jobs_db:
            return self.disabled()
        job = await asyncio.to_thread(jobs.retry, self.jobs_db, request.match_info["job_id"])
        return web.json_response(job) if job else web.json_response(
            {"error": "Only interrupted or failed jobs can be retried."}, status=409)


def build_app(db_path, bge_model=None, log_path=None, keyterms=(), jobs_db=None, token=None):
    voice = VoiceApp(db_path, bge_model, log_path, keyterms)
    job_routes = JobRoutes(jobs_db)
    app = web.Application(middlewares=[guard(token)])
    app.on_shutdown.append(voice.close_sockets)
    app.add_routes([web.get("/", voice.index), web.get("/ws", voice.socket),
                    web.post("/api/research", research_query),
                    web.post("/api/jobs", job_routes.submit), web.get("/api/jobs", job_routes.recent),
                    web.get("/api/jobs/{job_id}", job_routes.one),
                    web.post("/api/jobs/{job_id}/retry", job_routes.retry)])
    return app


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--bge-model", type=Path)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--log", type=Path, help="append one JSON line per turn")
    parser.add_argument("--keyterm", action="append", default=[], help="extra Nova-3 keyterm prompt (repeatable)")
    parser.add_argument("--no-index-keyterms", action="store_true", help="do not prompt Nova-3 with indexed vocabulary")
    parser.add_argument("--jobs-db", type=Path, help="enable background web research jobs (run `me4_voice.jobs worker` on it)")
    args = parser.parse_args()
    if not args.db.is_file():
        parser.error("No document index. Run ingest first.")
    try:
        token = voice_token()
    except ValueError as error:
        parser.error(str(error))
    if token is None and not is_loopback(args.host):
        parser.error(f"Binding {args.host} exposes the server beyond this machine. Configure {TOKEN_NAME} first.")
    print(f"Client token: {'required on every request' if token else 'off (loopback only)'}", flush=True)
    keyterms = list(dict.fromkeys(args.keyterm + ([] if args.no_index_keyterms else index_keyterms(args.db))))
    print(f"Nova-3 keyterms ({len(keyterms)}): {', '.join(keyterms)}", flush=True)
    web.run_app(build_app(args.db, args.bge_model, args.log, keyterms, args.jobs_db, token), host=args.host, port=args.port)


if __name__ == "__main__":
    main()
