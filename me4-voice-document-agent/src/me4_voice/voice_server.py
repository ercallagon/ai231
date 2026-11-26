"""Swift dashboard and push-to-talk: ASR MCP -> shared agent turn -> TTS MCP.

Run:  PYTHONPATH=src python -m me4_voice.voice_server --db data/documents.sqlite
Then open http://localhost:8765 on the laptop.

WebSocket /ws protocol (one utterance at a time):
  client -> {"type":"start"}, binary PCM16 mono 16 kHz frames, {"type":"stop"}
  server -> {"type":"ready"}, {"type":"interim","text"}, {"type":"transcript",...},
            {"type":"answer",...}, binary PCM16 mono 24 kHz chunks, {"type":"done","timings",...}
"""

import argparse
import asyncio
from contextlib import aclosing, closing, suppress
import hmac
import ipaddress
import os
import json
from pathlib import Path
import re
import sqlite3
import ssl
import threading
from time import perf_counter, time
from urllib.parse import urlsplit
from uuid import uuid4

import aiohttp
from aiohttp import web

from . import deepgram as dg
from . import agent, devices as device_actions, jobs, openrouter, pi_ptt, progressive, site_task, task_status
from .agent import ask_sync
from .corpus_upload import CorpusUpload
from . import research as web_research
from .research import research
from .conversation import Conversations, valid as valid_conversation
from .speech import SpeechError, SpeechPair
from .speech_service import MAX_UTTERANCE_S
from .wake import WakeVad


STATIC = Path(__file__).resolve().parent / "static"
PAGE = STATIC / "dashboard.html"
# Same-origin only: no inline script/style, no third-party loads, no framing.
SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
                               "connect-src 'self'; media-src 'self'; object-src 'none'; base-uri 'none'; "
                               "form-action 'self'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "microphone=(self), camera=(), geolocation=()",
}
ANSWER_FIELDS = ("status", "answer", "reason", "sources", "timings", "model", "usage")
TURN_FIELDS = ANSWER_FIELDS + ("route", "routing_usage", "fallback", "document_matches", "web_available", "task",
                               "tools", "escalated_from", "cost_usd", "search_credits", "model_errors")
# ME3's spoken session controls, matched on the whole finalized hands-free transcript.
SESSION_CONTROLS = {
    "end": ({"end session", "goodbye", "end conversation", "that's all", "stop listening"},
            "Session ended. Say “Hey Swift” to start again."),
    "stop": ({"stop", "stop speaking", "stop talking"}, "Stopped. Ask another question when ready."),
}


def session_control(transcript):
    phrase = re.sub(r"\s+", " ", transcript.casefold().replace("’", "'")).strip(" .,!?;:")
    return next((name for name, (phrases, _) in SESSION_CONTROLS.items() if phrase in phrases), None)
TOKEN_NAME = "ME4_VOICE_TOKEN"
COOKIE = "me4_voice_token"
PI_COOKIE = "__Host-me4_voice"
MIN_TOKEN_CHARS = 32
LOGIN_PAGE = """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Swift ME4 sign-in</title><main><h1>Swift ME4</h1>
<form action="/login" method="post">
<label>Dashboard access token <input name="token" type="password" required maxlength="256"></label>
<button>Sign in</button></form></main></html>"""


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


def guard(token, pi_voice=False):
    """Refuse cross-site WebSocket use and, with a token, every unauthenticated request (loopback included)."""
    @web.middleware
    async def middleware(request, handler):
        if pi_voice:
            if not request.secure or token is None:
                return web.json_response({"error": "Pi dashboard requires authenticated HTTPS."}, status=403)
            if request.path == "/ws" or request.method == "POST":
                origin = request.headers.get("Origin", "")
                if origin.lower() != f"https://{request.host.lower()}":
                    return web.json_response({"error": "Cross-origin Pi request refused."}, status=403)
            if request.path == "/login" and request.method == "POST":
                if request.content_length is None or request.content_length > 4096:
                    raise web.HTTPBadRequest()
                login = (await request.post()).get("token", "")
                if isinstance(login, str) and hmac.compare_digest(login.encode(), token.encode()):
                    response = web.Response(status=303, headers={"Location": "/"})
                    response.set_cookie(PI_COOKIE, token, httponly=True, secure=True, samesite="Strict", path="/")
                    return response
                return web.Response(text=LOGIN_PAGE, content_type="text/html", status=401)
            offered = request.cookies.get(PI_COOKIE, "")
            if hmac.compare_digest(offered.encode(), token.encode()):
                return await handler(request)
            if request.path == "/" and request.method == "GET":
                return web.Response(text=LOGIN_PAGE, content_type="text/html", status=401)
            return web.json_response({"error": "Sign in to the Pi dashboard first."}, status=401)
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
    citations = []
    for source in result["sources"][:2]:
        if "url" in source:
            basis = {"published": "published", "updated": "updated", "event": "event dated"}.get(
                source.get("date_basis"), "dated")
            when = f" ({basis} {web_research.spoken_date(source['date'])})" if source.get("date") else ""
            citations.append(urlsplit(source["url"]).hostname + when)
        elif source.get("evidence_kind") == "pixels" and Path(source["path"]).suffix.lower() in {".png", ".jpg", ".jpeg"}:
            citations.append(f"my reading of the image {Path(source['path']).name} itself, not its text")
        elif source.get("evidence_kind") == "ocr":
            citations.append(f"{Path(source['path']).name}, text read from the image")
        else:
            citations.append(f"{Path(source['path']).name}, {spoken_locator(source['locator'])}")
    suffix = f" That is from {' and '.join(citations)}." if citations else ""
    return result["answer"] + suffix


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


def previous_question(body):
    value = body.get("previous_question", "")
    return value.strip() if isinstance(value, str) and len(value) <= agent.MAX_QUESTION else None


def conversation_id(body):
    """A dashboard conversation ID, "" when absent, or None when invalid."""
    value = body.get("conversation_id", "")
    return value if value == "" or valid_conversation(value) else None


def start_context(command):
    """(previous question, conversation ID) for a voice start command, or None if invalid."""
    if (isinstance(command, dict) and command.get("type") == "start"
            and command.keys() <= {"type", "previous_question", "conversation_id"}):
        previous, conversation = previous_question(command), conversation_id(command)
        if previous is not None and conversation is not None:
            return previous, conversation
    return None


class VoiceApp:
    def __init__(self, db_path, bge_model=None, log_path=None, keyterms=(), uploads=None, speech=None, wake=None,
                 conversations=None):
        self.conversations = conversations if conversations is not None else Conversations()
        self.db_path, self.bge_model, self.keyterms = db_path, bge_model, keyterms
        self.uploads = uploads
        self.log_path = Path(log_path) if log_path else None
        self.speech = speech if speech is not None else SpeechPair()
        self.sockets = set()
        self.pi_owner = None
        self.pi_mode = None
        self.wake, self.wake_state = wake, "idle"
        self.speaker = None  # the Pi reply sink currently playing, for barge-in

    @property
    def duplex(self):
        return self.wake is not None and self.wake.duplex

    def document_db(self):
        return self.uploads.active_db if self.uploads else self.db_path

    async def close_sockets(self, app):
        # A permanently connected Pi would otherwise hold graceful shutdown open until its timeout.
        for ws in list(self.sockets):
            await ws.close(code=aiohttp.WSCloseCode.GOING_AWAY, message=b"server shutdown")

    def log(self, record):
        if self.log_path:
            with self.log_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")

    async def index(self, request):
        return web.FileResponse(PAGE)

    async def document_query(self, request):
        """Typed Document QA: the same ask() path as a voice turn, without speech."""
        parsed = await question_request(request)
        if isinstance(parsed, web.Response):
            return parsed
        try:
            result = await asyncio.to_thread(ask_sync, self.document_db(), parsed[1], self.bge_model)
        except (OSError, sqlite3.Error, ValueError, RuntimeError):
            return web.json_response({"error": "Document answers are unavailable. Check the index and provider."},
                                     status=502)
        return web.json_response({k: result.get(k) for k in ANSWER_FIELDS})

    async def agent_turn(self, question, previous="", conversation="", request_id=None, on_text=None):
        """One shared agent turn. A conversation ID supplies server-held context and records the turn."""
        history = self.conversations.history(conversation) if conversation else None
        jobs_db = getattr(self, "jobs_db", None)
        tasks = (lambda task: submit_site_task(jobs_db, conversation, task)) if jobs_db else None
        request_id = request_id or uuid4().hex  # also the device action's idempotency key
        cancelled = threading.Event()  # a cancelled await leaves the thread running; this stops the agent loop
        try:
            result = await asyncio.to_thread(agent.turn, self.document_db(), question, self.bge_model,
                                             previous_question=previous, history=history, tasks=tasks,
                                             devices=getattr(self, "devices", None), operation_id=request_id,
                                             desk=task_status.Desk(jobs_db, conversation) if jobs_db else None,
                                             cancelled=cancelled, reads=getattr(self, "reads", None),
                                             on_text=on_text)
        except asyncio.CancelledError:
            cancelled.set()
            raise
        if conversation:
            self.conversations.record(conversation, request_id, question, result)
        return result

    async def agent_query(self, request):
        parsed = await question_request(request)
        if isinstance(parsed, web.Response):
            return parsed
        body, question = parsed
        previous, conversation = previous_question(body), conversation_id(body)
        if previous is None or conversation is None:
            return web.json_response({"error": "Invalid conversation context."}, status=400)
        try:
            result = await self.agent_turn(question, previous, conversation)
        except (OSError, sqlite3.Error, ValueError, RuntimeError) as error:
            return web.json_response({"error": "Swift could not answer. Check the index and providers.",
                                      **({"model_errors": error.model_errors} if getattr(error, "model_errors", None)
                                         else {})}, status=502)
        return web.json_response({key: result.get(key) for key in TURN_FIELDS})

    async def conversation_view(self, request):
        """Server-held context for a reconnecting dashboard: questions, answer status and short answers."""
        conversation = request.match_info["conversation_id"]
        if not valid_conversation(conversation):
            return web.json_response({"error": "Invalid conversation."}, status=400)
        turns = [{k: turn[k] for k in ("user", "swift", "status", "route", "at")}
                 for turn in self.conversations.history(conversation)]
        return web.json_response({"conversation_id": conversation, "turns": turns,
                                  "context_turns": agent.CONTEXT_TURNS})

    async def conversation_clear(self, request):
        conversation = request.match_info["conversation_id"]
        if not valid_conversation(conversation):
            return web.json_response({"error": "Invalid conversation."}, status=400)
        self.conversations.clear(conversation)
        return web.json_response({"conversation_id": conversation, "turns": []})

    def transcriber(self, ws, session_id):
        async def interim(text):
            if not ws.closed:
                await ws.send_json({"type": "interim", "text": text, **stream.trace})

        stream = self.speech.transcriber(session_id, interim, self.keyterms)
        return stream

    async def speech_error(self, ws, error, trace):
        stage = {"asr_open": "stt_connect", "asr_status": "stt_connect",
                 "asr_append": "stt_send", "asr_finish": "stt_finalize"}.get(error.step, "tts")
        fields = error.fields(stage)
        self.log({"at": time(), **trace, "errors": [fields]})
        if not ws.closed:
            await ws.send_json({"type": "error", **trace, **fields})

    async def socket(self, request):
        ws = web.WebSocketResponse(max_msg_size=2**22, heartbeat=20)
        await ws.prepare(request)
        self.sockets.add(ws)
        session_id = uuid4().hex

        async def opened():
            # Pre-open the next STT stream so speech streams live from the first frame.
            stream = self.transcriber(ws, session_id)
            try:
                await stream.start()
                return stream
            except (SpeechError, asyncio.CancelledError):
                await stream.close()
                raise

        pending, transcriber = asyncio.create_task(opened()), None
        previous, conversation = "", ""
        try:
            async for message in ws:
                try:
                    if message.type == aiohttp.WSMsgType.BINARY and transcriber:
                        remaining = MAX_UTTERANCE_S * dg.STT_RATE * 2 - transcriber.audio_bytes
                        await transcriber.send(message.data[:remaining])
                    elif message.type == aiohttp.WSMsgType.TEXT:
                        command = message.json()
                        context = start_context(command)
                        if context is not None and transcriber is None:
                            previous, conversation = context
                            prewarmed = pending is not None
                            transcriber = await pending if prewarmed else await opened()
                            pending = None
                            if prewarmed and not await transcriber.usable():
                                await transcriber.close()
                                transcriber = await opened()
                                prewarmed = False
                            await ws.send_json({"type": "ready", "prewarmed": prewarmed,
                                                **transcriber.trace, **transcriber.timings})
                        elif command == {"type": "stop"} and transcriber:
                            await self.turn(ws, transcriber, previous=previous, conversation=conversation)
                            await transcriber.close()
                            transcriber, pending = None, asyncio.create_task(opened())
                except SpeechError as error:
                    await self.speech_error(ws, error, {"session_id": session_id})
                    if transcriber:
                        await transcriber.close()
                    # Wait for a new user Start on failure. Never retry a dispatched turn.
                    transcriber, pending = None, None
                except ValueError:
                    await ws.close(code=1008, message=b"Invalid voice control")
                    break
        finally:
            self.sockets.discard(ws)
            if transcriber:
                await transcriber.close()
            if pending:
                pending.cancel()
                with suppress(asyncio.CancelledError, SpeechError):
                    t = await pending
                    await t.close()
        return ws

    async def pi_socket(self, request, devices):
        """Use browser text controls and keep all audio on the Pi."""
        ws = web.WebSocketResponse(max_msg_size=4096, heartbeat=10)
        await ws.prepare(request)
        self.sockets.add(ws)
        task = None
        stop = asyncio.Event()
        session_id = uuid4().hex
        try:
            async for message in ws:
                try:
                    command = message.json() if message.type == aiohttp.WSMsgType.TEXT else None
                except ValueError:
                    command = None
                if command in ({"type": "stop"}, {"type": "disarm"}):
                    mode = "handsfree" if command["type"] == "disarm" else "ptt"
                    if self.pi_owner is ws and self.pi_mode == mode:
                        stop.set()
                    continue
                if command == {"type": "arm"}:
                    if self.wake is None:
                        await ws.send_json({"type": "error", "stage": "wake_unconfigured"})
                    elif self.pi_owner is not None:
                        await ws.send_json({"type": "error", "stage": "pi_busy"})
                    else:
                        stop.clear()
                        self.pi_owner, self.pi_mode = ws, "handsfree"
                        task = asyncio.create_task(self.pi_handsfree(ws, stop, devices, session_id))
                    continue
                context = start_context(command)
                if context is None:
                    await ws.close(code=1008, message=b"Invalid Pi voice control")
                    break
                if self.pi_owner is not None:
                    await ws.send_json({"type": "error", "stage": "pi_busy"})
                    continue
                stop.clear()
                self.pi_owner, self.pi_mode = ws, "ptt"
                task = asyncio.create_task(self.pi_turn(ws, stop, devices, session_id, previous=context[0],
                                                        conversation=context[1]))
        finally:
            self.sockets.discard(ws)
            if task is not None and not task.done():
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
            if self.pi_owner is ws:
                self.pi_owner = self.pi_mode = None
        return ws

    async def pi_turn(self, ws, stop, devices, session_id, *, previous="", conversation=""):
        transcriber = self.transcriber(ws, session_id)
        try:
            await transcriber.start()

            async def listening():
                await ws.send_json({"type": "pi_listening", **transcriber.trace})

            stopped, _ = await pi_ptt.capture(transcriber.send, stop.wait, devices[0], listening)
            await self.pi_answer(ws, transcriber, devices[1], stopped, previous=previous, conversation=conversation)
        except SpeechError as error:
            await self.speech_error(ws, error, transcriber.trace)
        except (aiohttp.ClientError, OSError, TimeoutError, RuntimeError) as error:
            self.log({"at": time(), **transcriber.trace, "errors": [{"stage": "pi_audio", "error": type(error).__name__}]})
            if not ws.closed:
                await ws.send_json({"type": "error", "stage": "pi_audio", **transcriber.trace})
        finally:
            try:
                await transcriber.close()
            finally:
                self.pi_owner = self.pi_mode = None
                if not ws.closed:
                    await ws.send_json({"type": "pi_idle"})

    async def pi_answer(self, ws, transcriber, speaker_device, stopped, **options):
        await ws.send_json({"type": "pi_answering", **transcriber.trace})
        async with pi_ptt.Speaker(speaker_device) as speaker:
            self.speaker = speaker
            try:
                return await self.turn(ws, transcriber, speaker=speaker, stop=stopped, **options)
            finally:
                if self.speaker is speaker:
                    self.speaker = None

    async def pi_handsfree(self, ws, stop, devices, session_id):
        """Own the same ALSA capture once while the local gate admits successive turns."""
        if os.environ.get("ME4_VOICE_HOST") == "pipecat":  # qualification switch; removed at the voice cutover
            from . import voice_pipeline

            return await voice_pipeline.handsfree(self, ws, stop, devices, session_id)
        detector = self.wake
        detector.reset()
        active_turn = active_trace = interrupted = None
        # Within a session the next turn's stream is opened ahead (the browser path does the same), so
        # follow-ups and barge-ins never wait for a provider open. None is held while waiting for the wake.
        warm = listening = None  # the pre-opened next stream; the turn streaming now (queue, feeder)

        def drop_warm():
            nonlocal warm
            if warm is not None:
                discard(warm)
            warm = None

        def prewarm(for_session):
            """Open the next turn's ASR stream off the critical path."""
            nonlocal warm
            drop_warm()

            async def opened():
                stream = self.transcriber(ws, for_session)
                try:
                    await stream.start()
                except BaseException:
                    await asyncio.shield(stream.close())
                    raise
                return stream

            warm = asyncio.create_task(opened())

        def discard(task):
            """Cancel a feeder or open and close whatever stream it holds, without waiting."""
            async def closed():
                task.cancel()
                result, = await asyncio.gather(task, return_exceptions=True)
                if hasattr(result, "close"):
                    await result.close()
            pending.add(closing := asyncio.ensure_future(closed()))
            closing.add_done_callback(pending.discard)

        pending = set()

        async def take(opening, for_session):
            """This turn's stream: the pre-opened one when it is still usable, otherwise a new one."""
            stream = None
            if opening is not None:
                try:
                    stream = await opening
                    if stream.trace["session_id"] != for_session or not await stream.usable():
                        await stream.close()
                        stream = None
                except SpeechError:
                    stream = None
            if stream is None:
                stream = self.transcriber(ws, for_session)
                try:
                    await stream.start()
                except BaseException:
                    await asyncio.shield(stream.close())
                    raise
            return stream

        def begin(onset):
            """Stream a user turn live from its onset; the capture path never waits on MCP (ME3)."""
            nonlocal listening, warm
            if listening is not None:
                discard(listening[1])
            queue = asyncio.Queue()
            queue.put_nowait(onset)
            opening, warm = warm, None  # claimed now: a later prewarm must not discard it

            async def feed():
                stream = await take(opening, session_id)
                try:
                    while True:
                        chunks, end = [await queue.get()], False
                        while not queue.empty():
                            chunks.append(queue.get_nowait())
                        if None in chunks:
                            chunks, end = chunks[:chunks.index(None)], True
                        if audio := b"".join(chunks):
                            await stream.send(audio)
                        if end:
                            return stream
                except BaseException:
                    await asyncio.shield(stream.close())
                    raise

            listening = (queue, asyncio.create_task(feed()))

        async def event(state, *, reason=None, sample=None, trace=None):
            self.wake_state = state
            payload = {"type": "pi_handsfree", "state": state, "reason": reason, "sample": sample,
                       "session_id": session_id, **(trace or {})}
            self.log({"at": time(), **payload})
            if not ws.closed:
                await ws.send_json(payload)

        async def answer(feeder, sample, stopped, superseded):
            nonlocal active_trace
            if superseded is not None:  # never overlap an interrupted reply's cleanup with the next turn
                await asyncio.gather(superseded, return_exceptions=True)
            context = {}
            try:
                transcriber = await feeder  # the streamed turn, all of its audio sent
            except asyncio.CancelledError:
                discard(feeder)
                raise
            except SpeechError as error:
                await self.speech_error(ws, error, {"session_id": session_id})
                detector.resume()
                await event("speech", reason="turn_finished")
                return
            active_trace = transcriber.trace
            await event("answering", reason="vad_endpoint", sample=sample, trace=transcriber.trace)
            try:
                async with asyncio.timeout(120):
                    await self.pi_answer(ws, transcriber, devices[1], stopped, conversation=session_id,
                                         handsfree=True, context=context)
            except asyncio.CancelledError:
                # ME3 keeps the user's finalized question as context; the interrupted reply is dropped.
                self.conversations.interrupted(session_id, transcriber.trace["request_id"], context.get("question"))
                raise
            except SpeechError as error:
                await self.speech_error(ws, error, transcriber.trace)
            except (OSError, RuntimeError, TimeoutError) as error:
                failure = {"stage": "handsfree_turn", "error": type(error).__name__, **transcriber.trace}
                self.log({"at": time(), "errors": [failure]})
                if not ws.closed:
                    await ws.send_json({"type": "error", **failure})
            finally:
                # A barge-in or disarm may cancel this turn during cleanup; the ASR operation still closes.
                closing = asyncio.ensure_future(transcriber.close())
                try:
                    await asyncio.shield(closing)
                except asyncio.CancelledError:
                    await closing
                    raise
            if stop.is_set():
                return
            if context.get("control") == "end":
                detector.seek_wake()
                drop_warm()
                await event("wake", reason="session_ended")
            else:
                detector.resume()
                await event("speech", reason="turn_finished")

        async def barge_in(sample):
            """ME3 Session.interrupt order: fence and cancel before any await, then silence the speaker."""
            nonlocal interrupted
            started = perf_counter()
            old, trace = active_turn, active_trace or {}
            if old is not None and not old.done():
                old.cancel()  # the old reply can no longer speak, resume the gate, or become follow-up context
                interrupted = old
            speaker_stop_ms = None
            if self.speaker is not None:
                await self.speaker.stop()
                speaker_stop_ms = dg.ms(started)
            await event("speech", reason="barge_in", sample=sample,
                        trace={"interrupted_request_id": trace.get("request_id"), "speaker_stop_ms": speaker_stop_ms})

        async def on_pcm(pcm):
            nonlocal active_turn, active_trace, session_id, listening
            for kind, sample, segment in detector.feed(pcm):
                if kind == "audio":
                    if listening is not None:
                        listening[0].put_nowait(segment)
                elif kind == "speech_start":
                    if not stop.is_set():
                        begin(segment)
                        await event("speech", reason="speech_started", sample=sample)
                elif kind == "wake":
                    session_id = uuid4().hex
                    prewarm(session_id)  # an immediate command streams into the queue while this opens
                    await event("speech", reason="wake_detected", sample=sample)
                elif kind == "barge_in":
                    await barge_in(sample)
                elif kind in {"idle_timeout", "speech_timeout"}:
                    if listening is not None:
                        discard(listening[1])
                        listening = None
                    drop_warm()
                    await event("wake", reason=kind, sample=sample)
                elif not stop.is_set() and listening is not None:
                    queue, feeder = listening
                    queue.put_nowait(None)
                    listening, active_trace = None, None
                    prewarm(session_id)  # ready before a follow-up or a barge-in
                    active_turn = asyncio.create_task(answer(feeder, sample, perf_counter(), interrupted))

        try:
            await pi_ptt.capture(on_pcm, stop.wait, devices[0],
                                 lambda: event("wake", reason="armed"), continuous=True)
        except (OSError, RuntimeError, TimeoutError) as error:
            failure = {"stage": "handsfree_capture", "error": type(error).__name__, "session_id": session_id}
            self.log({"at": time(), "errors": [failure]})
            if not ws.closed:
                await ws.send_json({"type": "error", **failure})
        finally:
            for task in (active_turn, interrupted):
                if task:
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
            for task in (warm, listening and listening[1]):
                if task:
                    discard(task)
            await asyncio.gather(*pending, return_exceptions=True)
            detector.reset()
            self.pi_owner = self.pi_mode = None
            await event("idle", reason="capture_released")

    async def turn(self, ws, transcriber, *, speaker=None, stop=None, previous="", conversation="", handsfree=False,
                   context=None, transcript=None, speak=None, on_text=None):
        """One spoken turn. A host that already finalized the transcript passes it; a host with its own speech
        output (the Pipecat pipeline) passes speak(text, trace, timings, stop) -> (usage, error), and may pass
        on_text to receive a direct answer while it streams (called from the agent's thread)."""
        if stop is None:
            stop = perf_counter()
        trace = transcriber.trace
        record = {"at": time(), "errors": [], **trace}
        timings = {}
        transcript = await transcriber.finish() if transcript is None else transcript
        if handsfree:
            transcript = re.sub(r"^\s*hey[\s,]+swift\b[\s,.!?;:-]*", "", transcript, flags=re.I).strip()
        timings.update(transcriber.timings)
        record.update(transcript=transcript, stt_usage=transcriber.usage())
        record["errors"] += [{"stage": "stt", **e} for e in transcriber.errors]
        await ws.send_json({"type": "transcript", "text": transcript, "stt_finalize_ms": timings["stt_finalize_ms"],
                            **trace})
        control = session_control(transcript) if handsfree else None
        if context is not None:
            context.update(question="" if control else transcript, control=control)
        if control:  # begin_input already stopped the prior reply; no model call and nothing to speak
            answer = {key: None for key in TURN_FIELDS} | {"status": "control", "route": "control", "sources": [],
                                                            "answer": SESSION_CONTROLS[control][1]}
            await ws.send_json({"type": "answer", "result": answer, "spoken_text": "", "qa_ms": None, **trace})
            timings["total_ms"] = dg.ms(stop)
            record.update(result=answer, control=control, timings=timings)
            self.log(record)
            await ws.send_json({"type": "done", "timings": timings, "errors": record["errors"],
                                "usage": {"stt": record["stt_usage"], "tts": None}, **trace})
            return ""
        if transcript:
            qa_start = perf_counter()
            try:
                result = await self.agent_turn(transcript, previous, conversation, trace["request_id"],
                                               **({"on_text": on_text} if on_text else {}))
            except (OSError, sqlite3.Error, ValueError, RuntimeError) as error:
                result = {"status": "error", "answer": "Swift could not answer. Check the index and providers.",
                          "sources": [], "reason": type(error).__name__,
                          **({"model_errors": error.model_errors} if getattr(error, "model_errors", None) else {})}
                record["errors"].append({"stage": "qa", "error": result["reason"]})
            timings["qa_ms"] = dg.ms(qa_start)
        else:
            result = {"status": "no_speech", "answer": "I did not catch a question.", "sources": []}
        text = spoken(result)
        answer = {k: result.get(k) for k in TURN_FIELDS}
        await ws.send_json({"type": "answer", "result": answer, "spoken_text": text,
                            "qa_ms": timings.get("qa_ms"), **trace})
        tts_start = perf_counter()
        tts_usage = None
        if speak is not None and (transcript or not handsfree):
            tts_usage, error = await speak(text, trace, timings, stop)
            if error:
                record["errors"].append(error)
        elif transcript or not handsfree:
            try:
                async with aclosing(self.speech.synthesize(text, trace)) as audio:
                    async for item in audio:
                        if isinstance(item, dict):
                            tts_usage = item
                            continue
                        if "first_audio_sent_ms" not in timings:
                            timings["tts_first_byte_ms"] = dg.ms(tts_start)
                            timings["first_audio_sent_ms"] = dg.ms(stop)
                        if speaker is None:
                            await ws.send_bytes(item)
                        else:
                            await speaker.write(item)
                if speaker is not None:
                    await speaker.finish()
                    timings["playback_drain_ms"] = dg.ms(stop)
            except SpeechError as error:
                record["errors"].append(error.fields("tts"))
            except (aiohttp.ClientError, asyncio.TimeoutError, OSError, RuntimeError) as error:
                record["errors"].append({"stage": "playback", "error": type(error).__name__})
        if tts_usage:
            timings["tts_provider_first_byte_ms"] = tts_usage.get("first_byte_ms")
            timings["mcp_tts_open_ms"] = tts_usage.get("mcp_tts_open_ms")
        timings["total_ms"] = dg.ms(stop)
        record.update(result=answer, spoken_text=text, tts_usage=tts_usage, timings=timings)
        self.log(record)
        await ws.send_json({"type": "done", "timings": timings, "errors": record["errors"],
                            "usage": {"stt": record["stt_usage"], "tts": tts_usage}, **trace})
        return transcript if result.get("status") == "answered" else ""


async def question_request(request):
    """Validated (body, question), or an error response. Shared by every typed-question endpoint."""
    if request.content_type != "application/json":
        return web.json_response({"error": "Send a JSON question."}, status=415)
    try:
        body = await request.json()
    except (ValueError, UnicodeError):
        return web.json_response({"error": "Invalid JSON request."}, status=400)
    question = body.get("question") if isinstance(body, dict) else None
    if not isinstance(question, str) or not 1 <= len(question.strip()) <= agent.MAX_QUESTION:
        return web.json_response({"error": "Enter a question of 1–400 characters."}, status=400)
    return body, question


async def research_request(request):
    """Validated (question, domains), or an error response. Shared by the direct and job endpoints."""
    parsed = await question_request(request)
    if isinstance(parsed, web.Response):
        return parsed
    body, question = parsed
    domain = body.get("domain", "")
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


def submit_site_task(jobs_db, conversation, task):
    """Start a site task for the agent. An edit continues the latest finished site of this conversation."""
    request = {"goal": task["goal"], "publish": task["publish"]}
    if conversation:
        request["conversation_id"] = conversation
    if task.get("repository"):  # an existing GitHub repository: read, rebuild, test, then push only the changes
        request["source_repository"] = task["repository"]
    elif task["edit"]:
        # Steering: a change asked for while the site is still being built waits for that build and then
        # builds on its result (the worker never claims it before its base task stops).
        base = jobs.latest(jobs_db, site_task.KIND, conversation, jobs.LIVE + ("completed",)) if conversation else None
        if base is None:
            raise ValueError("I couldn't find a site from this conversation to change.")
        request |= {"base_task": base[0], "repository": base[1]["repository"], "visibility": base[1]["visibility"]}
    job = jobs.get(jobs_db, jobs.submit_task(jobs_db, site_task.KIND, request))
    if request.get("base_task") and jobs.get(jobs_db, request["base_task"])["status"] in jobs.LIVE:
        job["waits_for_base"] = True
    return job


PREVIEW_TYPES = {".html": "text/html", ".css": "text/css", ".js": "text/javascript", ".json": "application/json",
                 ".svg": "image/svg+xml", ".txt": "text/plain", ".md": "text/plain"}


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
        if not agent.web_available():  # never queue work that cannot run
            return web.json_response({"error": jobs.WEB_NOT_CONFIGURED.replace("nothing was searched",
                                      "the research task was not started")}, status=503)
        job_id = await asyncio.to_thread(jobs.submit, self.jobs_db, *parsed)
        return web.json_response(await asyncio.to_thread(jobs.get, self.jobs_db, job_id), status=202)

    async def submit_task(self, request):
        if not self.jobs_db:
            return self.disabled()
        try:
            body = await request.json()
            kind = body.pop("kind")
            if kind == "web_research" and not agent.web_available():
                return web.json_response({"error": jobs.WEB_NOT_CONFIGURED.replace(
                    "nothing was searched", "the research task was not started")}, status=503)
            job_id = await asyncio.to_thread(jobs.submit_task, self.jobs_db, kind, body)
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            message = str(error) if isinstance(error, ValueError) else "Send a JSON task with a kind."
            return web.json_response({"error": message}, status=400)
        return web.json_response(await asyncio.to_thread(jobs.get, self.jobs_db, job_id), status=202)

    async def approval(self, request):
        if not self.jobs_db:
            return self.disabled()
        try:
            body = await request.json()
            approval_id, approve = body["approval_id"], body["approve"]
            if not isinstance(approval_id, str) or type(approve) is not bool:
                raise TypeError
        except (ValueError, KeyError, TypeError):
            return web.json_response({"error": "Send approval_id and approve (true or false)."}, status=400)
        job = await asyncio.to_thread(jobs.decide, self.jobs_db, request.match_info["job_id"], approval_id, approve)
        return web.json_response(job) if job else web.json_response(
            {"error": "This approval is no longer pending."}, status=409)

    async def file(self, request):
        """Preview a task's stored file. Sandboxed: it runs with an opaque origin and cannot call this API."""
        if not self.jobs_db:
            return self.disabled()
        stored = await asyncio.to_thread(jobs.stored_files, self.jobs_db, request.match_info["job_id"])
        path = request.match_info["path"]
        match = next((f for f in (stored or {}).get("files") or () if f["path"] == path), None)
        if match is None:
            return web.json_response({"error": "No such file."}, status=404)
        return web.Response(text=match["content"], content_type=PREVIEW_TYPES[Path(path).suffix], headers={
            "Content-Security-Policy": "sandbox allow-scripts; default-src 'self' 'unsafe-inline' data:; "
                                       "connect-src 'none'; form-action 'none'"})

    async def tools(self, request):
        return web.json_response(await asyncio.to_thread(site_task.tools_status))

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

    async def cancel(self, request):
        if not self.jobs_db:
            return self.disabled()
        job = await asyncio.to_thread(jobs.cancel, self.jobs_db, request.match_info["job_id"])
        return web.json_response(job) if job else web.json_response(
            {"error": "This task has already finished or does not exist."}, status=409)


def configured(key_loader):
    try:
        key_loader()
        return True
    except (OSError, ValueError):
        return False


def index_summary(db_path):
    try:
        with closing(sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            passages, files = db.execute("SELECT count(*), count(DISTINCT path) FROM evidence").fetchone()
            state = progressive.status(db)["state"] if progressive.enabled(db) else "ready"
    except (sqlite3.Error, ValueError):
        return {"available": False}
    return {"available": True, "name": Path(db_path).name, "files": files, "passages": passages, "state": state}


def build_app(db_path, bge_model=None, log_path=None, keyterms=(), jobs_db=None, token=None, pi_devices=None,
              uploads=None, speech=None, wake=None, devices=None):
    if jobs_db:
        jobs.initialize(jobs_db)
    conversations = Conversations(jobs_db)  # durable beside the jobs when configured
    if uploads and (not token or not pi_devices):
        raise ValueError("Browser ZIP intake requires authenticated Pi HTTPS mode.")
    if wake is not None and (not token or not pi_devices):
        raise ValueError("Hands-free audio requires authenticated Pi HTTPS mode.")
    voice = VoiceApp(db_path, bge_model, log_path, keyterms, uploads, speech, wake, conversations)
    voice.jobs_db = jobs_db
    voice.devices = devices = devices or device_actions.Devices()  # simulated, in memory, unless configured
    job_routes = JobRoutes(jobs_db)

    async def device_clock(app):
        ticking = asyncio.create_task(devices.run_clock())
        yield
        ticking.cancel()
        await asyncio.gather(ticking, return_exceptions=True)
        devices.close()

    async def device_status(request):
        return web.json_response(await asyncio.to_thread(devices.snapshot))

    async def device_action(request):
        """Dashboard controls: the same owner and receipts as voice; actions that leave the device are refused."""
        try:
            body = await request.json()
        except (ValueError, UnicodeDecodeError):
            body = None
        if (not isinstance(body, dict) or body.get("action") not in device_actions.ACTIONS
                or not isinstance(body.get("value") or "", str) or len(body.get("value") or "") > 200
                or not re.fullmatch(r"[A-Za-z0-9_-]{8,64}", str(body.get("operation_id", "")))):
            return web.json_response({"error": "Send an action, an optional value and an operation_id."}, status=400)
        if body["action"] in device_actions.CONSEQUENTIAL:
            return web.json_response({"error": agent.PHONE_UNAVAILABLE}, status=409)
        receipt = await asyncio.to_thread(devices.run, body["operation_id"], body["action"], body.get("value"))
        return web.json_response(receipt, status=200 if receipt["status"] == "done" else 422)

    async def status(request):
        """Service indicators for the dashboard: configuration and liveness only, never key values."""
        def collect():
            worker = jobs.worker_status(jobs_db) if jobs_db else None
            documents = index_summary(voice.document_db())
            active = uploads.active if uploads else None
            return {
                "documents": {**documents,
                              "retrieval": "bge" if bge_model and documents.get("state") == "ready" else "fts5",
                              "uploads_enabled": uploads is not None, "archive": active["name"] if active else None},
                "speech": {"provider": "Deepgram", "stt": dg.STT_MODEL, "tts": dg.TTS_MODEL,
                           "keyterms": len(keyterms), "voice_clients": len(voice.sockets),
                           "mode": "pi" if pi_devices else "browser"},
                "answers": {"configured": configured(openrouter.api_key), "model": openrouter.MODEL},
                "web": {"configured": configured(web_research.api_key), "provider": "Tavily"},
                "jobs": {"enabled": bool(jobs_db), "worker": worker, "counts": jobs.counts(jobs_db) if jobs_db else {}},
                "context": conversations.stats() | {"durable": bool(jobs_db)},
                "spend": conversations.spend(),
                "actions": site_task.tools_status() | {"enabled": bool(jobs_db)},
                "devices": {"backend": devices.backend, "media": devices.media.configured,
                            "active_schedules": len(devices.schedules())},
                "access": {"token_required": token is not None},
            }
        snapshot, services = await asyncio.gather(asyncio.to_thread(collect), voice.speech.health())
        snapshot["speech"].update(mcp=services, configured=all(s["state"] == "ready" for s in services.values()),
                                  handsfree={"available": voice.wake is not None, "state": voice.wake_state,
                                             "duplex": voice.duplex,
                                             "session_idle_s": getattr(voice.wake, "session_idle_s", None),
                                             "echo_control": "pipewire-webrtc" if voice.duplex else None},
                                  microphone_owner=voice.pi_mode)
        return web.json_response(snapshot)

    async def security_headers(request, response):
        for name, value in SECURITY_HEADERS.items():
            response.headers.setdefault(name, value)
        if pi_devices:
            response.headers["Permissions-Policy"] = "microphone=(), camera=(), geolocation=()"
            # Chromium sends a null Origin on form POSTs from a no-referrer page.
            response.headers["Referrer-Policy"] = "same-origin"
        if pi_devices or request.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")

    async def socket(request):
        return await voice.pi_socket(request, pi_devices) if pi_devices else await voice.socket(request)

    app = web.Application(middlewares=[guard(token, bool(pi_devices))])
    app.cleanup_ctx.append(voice.speech.lifecycle)
    if os.environ.get("ME4_HARNESS") == "graph":  # read-only GitHub MCP tools for the LangChain agent
        from . import mcp_reads

        voice.reads = mcp_reads.Reads.from_environment()
        if voice.reads is not None:
            app.cleanup_ctx.append(voice.reads.lifecycle)
    app.cleanup_ctx.append(device_clock)
    app.on_shutdown.append(voice.close_sockets)
    app.on_response_prepare.append(security_headers)
    app.add_routes([web.get("/", voice.index), web.get("/ws", socket),
                    web.static("/static", STATIC),
                    web.get("/api/status", status), web.post("/api/ask", voice.document_query),
                    web.post("/api/turn", voice.agent_query),
                    web.post("/api/research", research_query),
                    web.post("/api/jobs", job_routes.submit), web.get("/api/jobs", job_routes.recent),
                    web.get("/api/jobs/{job_id}", job_routes.one),
                    web.post("/api/jobs/{job_id}/retry", job_routes.retry),
                    web.post("/api/jobs/{job_id}/cancel", job_routes.cancel),
                    web.post("/api/jobs/{job_id}/approval", job_routes.approval),
                    web.get("/api/jobs/{job_id}/files/{path:.+}", job_routes.file),
                    web.post("/api/tasks", job_routes.submit_task), web.get("/api/tools", job_routes.tools),
                    web.get("/api/devices", device_status), web.post("/api/devices/action", device_action),
                    web.get("/api/conversations/{conversation_id}", voice.conversation_view),
                    web.delete("/api/conversations/{conversation_id}", voice.conversation_clear)])
    if uploads:
        app.cleanup_ctx.append(uploads.lifecycle)
        app.add_routes([web.get("/api/documents/upload", uploads.status),
                        web.post("/api/documents/upload", uploads.receive),
                        web.post("/api/documents/upload/retry", uploads.retry)])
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
    parser.add_argument("--device-db", type=Path, default=os.getenv("ME4_DEVICE_DB"),
                        help="durable light, timer, alarm, reminder and action receipts (simulated output unless "
                             "ME4_DEVICE_BACKEND=pi)")
    parser.add_argument("--uploads-dir", type=Path, help="private Pi directory for browser ZIP intake")
    parser.add_argument("--tessdata", type=Path, help="qualified OCR assets for browser ZIP intake")
    parser.add_argument("--pi-microphone", help="ALSA input, or pipewire:<node.name>, for Pi-local voice")
    parser.add_argument("--pi-speaker", help="ALSA output, or pipewire:<node.name>, for Pi-local voice")
    parser.add_argument("--pi-echo-cancel", action="store_true", default=os.getenv("ME4_PI_ECHO_CANCEL") == "1",
                        help="the PipeWire microphone is echo-cancelled against the PipeWire speaker; "
                             "keep listening during replies so speech interrupts them")
    parser.add_argument("--wake-assets", type=Path, default=os.getenv("ME4_WAKE_ASSETS"))
    parser.add_argument("--wake-keywords", type=Path, default=os.getenv("ME4_WAKE_KEYWORDS"))
    parser.add_argument("--silero-model", type=Path, default=os.getenv("ME4_SILERO_MODEL"))
    parser.add_argument("--session-idle-seconds", type=float, default=float(os.getenv("ME4_SESSION_IDLE_S", "60")),
                        help="hands-free session inactivity before “Hey Swift” is needed again (5–600)")
    parser.add_argument("--tls-cert", type=Path)
    parser.add_argument("--tls-key", type=Path)
    args = parser.parse_args()
    if not args.db.is_file():
        parser.error("No document index. Run ingest first.")
    try:
        token = voice_token()
    except ValueError as error:
        parser.error(str(error))
    if token is None and not is_loopback(args.host):
        parser.error(f"Binding {args.host} exposes the server beyond this machine. Configure {TOKEN_NAME} first.")
    pi_devices = (args.pi_microphone, args.pi_speaker) if args.pi_microphone or args.pi_speaker else None
    if pi_devices and (not all(pi_devices) or not token or not args.tls_cert or not args.tls_key):
        parser.error("Pi audio requires both ALSA devices, a private access token, and TLS.")
    wake = None
    wake_paths = (args.wake_assets, args.wake_keywords, args.silero_model)
    if any(wake_paths):
        if not pi_devices or not all(wake_paths):
            parser.error("Hands-free mode requires Pi HTTPS audio and all three wake/VAD asset paths.")
        try:
            wake = WakeVad(*wake_paths, session_idle_s=args.session_idle_seconds)
        except (ImportError, OSError, ValueError, RuntimeError) as error:
            parser.error(f"Hands-free setup failed: {error}")
    if args.pi_echo_cancel:
        if wake is None or not all(pi_ptt.pipewire_node(device) for device in pi_devices or ()):
            parser.error("--pi-echo-cancel requires hands-free assets and pipewire: echo-cancel microphone and speaker.")
        wake.duplex = True
    uploads = None
    if args.uploads_dir:
        if not pi_devices or not args.tessdata or not args.bge_model:
            parser.error("--uploads-dir requires Pi HTTPS mode, --tessdata and --bge-model.")
        try:
            uploads = CorpusUpload(args.uploads_dir, args.db, args.tessdata, args.bge_model)
        except OSError as error:
            parser.error(str(error))
    if bool(args.tls_cert) != bool(args.tls_key):
        parser.error("--tls-cert and --tls-key are required together.")
    tls = None
    if args.tls_key:
        try:
            if args.tls_key.stat().st_mode & 0o077:
                raise ValueError("The TLS key must be owner-only.")
            tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            tls.minimum_version = ssl.TLSVersion.TLSv1_2
            tls.load_cert_chain(args.tls_cert, args.tls_key)
        except (OSError, ValueError) as error:
            parser.error(str(error))
    print(f"Client token: {'required on every request' if token else 'off (loopback only)'}", flush=True)
    keyterms = list(dict.fromkeys(args.keyterm + ([] if args.no_index_keyterms else index_keyterms(args.db))))
    print(f"Nova-3 keyterms ({len(keyterms)}): {', '.join(keyterms)}", flush=True)
    devices = device_actions.Devices(args.device_db)
    print(f"Device actions: {devices.backend}" + (f", durable at {args.device_db}" if args.device_db else ", in memory"),
          flush=True)
    web.run_app(build_app(args.db, args.bge_model, args.log, keyterms, args.jobs_db, token, pi_devices, uploads,
                          wake=wake, devices=devices),
                host=args.host, port=args.port, ssl_context=tls)


if __name__ == "__main__":
    main()
