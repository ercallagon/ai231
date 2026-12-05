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
from collections import deque
from contextlib import aclosing, closing, suppress
import hmac
import ipaddress
import os
import json
from pathlib import Path
import re
import sqlite3
import ssl
import sys
import threading
import traceback
import subprocess
from time import perf_counter, sleep, time
from urllib.parse import urlsplit
from uuid import uuid4

import aiohttp
from aiohttp import web

from . import deepgram as dg
from . import (agent, devices as device_actions, github_task, jobs, openrouter, pi_ptt, progressive, site_task,
               task_status)
from .agent import ask_sync
from .corpus_upload import CorpusUpload
from .document_manager import DocumentManager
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
TURN_FIELDS = ANSWER_FIELDS + ("context", "route", "routing_usage", "fallback", "document_matches", "web_available", "task",
                               "tools", "escalated_from", "cost_usd", "search_credits", "model_errors", "routing_provider",
                               "analysis_csv", "analysis_workbook", "analysis_exports", "quote", "partial", "as_of")
def public_answer(result, fields=TURN_FIELDS):
    """Project display citations at the transport boundary, preserving internal evidence identity."""
    answer = {key: result.get(key) for key in fields}
    if answer["sources"]:
        answer["sources"] = [
            source | {"path": Path(source["path"]).name} if source.get("path") else source
            for source in answer["sources"]
        ]
    return answer


# ME3's spoken session controls, matched on the whole finalized hands-free transcript.
SESSION_CONTROLS = {
    "end": ({"end session", "goodbye", "end conversation", "that's all", "stop listening"},
            "Session ended. Say “Hey Swift” to start again."),
    "stop": ({"stop", "stop speaking", "stop talking"}, "Stopped. Ask another question when ready."),
}


def session_control(transcript):
    phrase = re.sub(r"[\s.,!?;:]+", " ", transcript.casefold().replace("’", "'")).strip()
    phrase = re.sub(r"^(?:(?:okay|ok|please|thanks|thank you) )+", "", phrase)
    phrase = re.sub(r" (?:please|thanks|thank you)$", "", phrase)
    # "Goodbye, Swift", "bye for now Swift": the assistant's name and a farewell variant do not change the control.
    farewell = re.sub(r"^(?:hey )?swift | swift$", "", phrase)
    farewell = re.sub(r" (?:please|thanks|thank you|for now)$", "", farewell)
    if re.fullmatch(r"(?:good ?bye|bye(?: bye)?|see you(?: later)?)", farewell):
        return "end"
    if farewell in SESSION_CONTROLS["end"][0]:
        return "end"
    if phrase.startswith("stop ") and phrase[5:] in SESSION_CONTROLS["end"][0]:
        return "end"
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


def diagnose(event, request_id, started, error=None, **fields):
    """One JSON line on stderr (the journal) for a failed request: its ID, elapsed time, the exception class, the
    innermost project frame and a short system message. Questions, answers and document text are never logged.
    Pi 2026-11-27: an /api/turn 502 during a large import left no trace at all."""
    record = {"diag": event, "request_id": request_id, "elapsed_ms": round((perf_counter() - started) * 1000), **fields}
    if error is not None:
        frames = [frame for frame in traceback.extract_tb(error.__traceback__) if "me4_voice" in frame.filename]
        record |= {"error_type": type(error).__name__,
                   "error_where": f"{Path(frames[-1].filename).stem}:{frames[-1].name}:{frames[-1].lineno}"
                   if frames else None,
                   "error_cause": type(error.__cause__ or error.__context__).__name__
                   if (error.__cause__ or error.__context__) else None,
                   "error": " ".join(str(error).split())[:160] if isinstance(error, (OSError, sqlite3.Error))
                   else None}
    print(json.dumps(record, ensure_ascii=False), file=sys.stderr, flush=True)


REQUEST_ID, DIAGNOSED = web.RequestKey("request_id", str), web.RequestKey("diagnosed", bool)


@web.middleware
async def observe(request, handler):
    """Every request gets an ID (echoed as X-Request-ID); 5xx responses and unhandled errors are diagnosed."""
    request_id, started = uuid4().hex[:16], perf_counter()
    request[REQUEST_ID] = request_id
    try:
        response = await handler(request)
    except web.HTTPException as http:
        http.headers["X-Request-ID"] = request_id
        raise
    except asyncio.CancelledError:
        raise
    except Exception as error:
        diagnose("unhandled", request_id, started, error, method=request.method, path=request.path)
        return web.json_response({"error": "Swift hit an internal error.", "request_id": request_id}, status=500,
                                 headers={"X-Request-ID": request_id})
    if response.status >= 500 and not response.prepared and not request.get(DIAGNOSED):
        diagnose("server_error", request_id, started, method=request.method, path=request.path,
                 status=response.status)
    if not response.prepared:
        response.headers["X-Request-ID"] = request_id
    return response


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
                    response.set_cookie(PI_COOKIE, token, httponly=True, secure=True, samesite="Strict", path="/",
                                        max_age=30 * 86400)  # sign in once per browser, not per visit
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


# Source labels and numbered reference markers as people write them: never read out.
CITATION_MARKER = re.compile(r"\s*\[[SIEW]?\d{1,3}(?:\s*[,;–-]\s*[SIEW]?\d{1,3})*\]")
FILE_EXTENSION = r"\.(?:pdf|pptx|docx|xlsx|xlsm|csv|tsv|md|txt|html?|png|jpe?g|tiff?)"
FILE_MENTION = re.compile(rf"(?<![\w/\\.-])\w[\w.-]*{FILE_EXTENSION}(?![\w/-]|\.\w)", re.I)


def spoken_name(path):
    """'01_operations_review.pdf' -> 'operations review' for speech only (Batch 2 G21: TTS read raw file names)."""
    stem = re.sub(rf"(?:{FILE_EXTENSION})+$", "", Path(path).stem, flags=re.I)  # "notes.docx.pdf"
    stem = re.sub(r"^\d{1,3}[_\-. ]+(?=[A-Za-z])", "", CITATION_MARKER.sub("", stem))
    return re.sub(r"\s{2,}", " ", re.sub(r"[_-]+", " ", stem)).strip() or Path(path).name


ROW_LIST = re.compile(r"\brows ((?:\d+(?:–\d+)?|…)(?:, (?:\d+(?:–\d+)?|…))*)")


def spoken_locator(locator):
    """'Commissioning / Restart (lines 9–9)' -> 'Commissioning, Restart, line 9' for speech only."""
    locator = ROW_LIST.sub(lambda m: m.group(0) if m.group(1).count(",") < 2 and "…" not in m.group(1)
                           else "several matching rows", locator)  # a long row list is unlistenable (G21)
    locator = re.sub(r"_{2,}", " ", CITATION_MARKER.sub("", locator)).strip()  # sheet names such as Q3__Actuals
    locator = re.sub(r"lines (\d+)–\1\b", r"line \1", locator)
    locator = re.sub(r"lines (\d+)–(\d+)", r"lines \1 to \2", locator)
    return re.sub(r"\s*\((line[^)]*)\)", r", \1", locator).replace(" / ", ", ")


# Pronunciation guides from web pages (Pi 2026-11-29, batch 1 C02 read out "(/ˈkænbrə/ⓘKAN-brə; ...)"): any
# bracketed group holding IPA (the IPA Extensions block or stress and length marks), audio-link marks, and
# numbered reference markers. Speech only: the cited quote in sources stays verbatim.
IPA = "\u0250-\u02af\u02c8\u02cc\u02d0\u02d1"
PRONUNCIATION = re.compile(rf"\s*\((?=[^()]*[{IPA}])[^()]*\)|\s*/[^/\s]*[{IPA}][^/\s]*/|ⓘ")


def speakable_quote(text):
    """A verbatim quote as it should sound: no pronunciation markup, and a line break becomes a sentence end."""
    text = CITATION_MARKER.sub("", PRONUNCIATION.sub("", text))
    text = FILE_MENTION.sub(lambda match: spoken_name(match[0]), text)
    text = re.sub(r"(?<![.!?:;,])\s*\n+\s*", ". ", text)
    text = re.sub(r"\s*\n+\s*", " ", text)
    return re.sub(r"\s{2,}", " ", text).strip()


def spoken_host(url):
    """'https://en.wikipedia.org/wiki/X' -> 'wikipedia.org': no www or language label, for speech only."""
    host = urlsplit(url).hostname or ""
    labels = host.split(".")
    if len(labels) > 2 and (labels[0] == "www" or re.fullmatch(r"[a-z]{2}(-[a-z]{2})?", labels[0])):
        labels = labels[1:]
    return ".".join(labels)


def spoken(result):
    if result.get("status") != "answered":
        return result.get("answer") or "I could not verify an answer from the indexed evidence."
    citations, seen_documents = [], set()
    distinct, other = [], []
    for source in result["sources"]:
        identity = source.get("path") or spoken_host(source["url"])
        (other if identity in seen_documents else distinct).append(source)
        seen_documents.add(identity)
    for source in distinct if len(distinct) > 1 else distinct + other:
        if "url" in source:
            basis = {"published": "published", "updated": "updated", "event": "event dated"}.get(
                source.get("date_basis"), "dated")
            when = f" ({basis} {web_research.spoken_date(source['date'])})" if source.get("date") else ""
            citations.append(spoken_host(source["url"]) + when)
        elif source.get("evidence_kind") == "pixels" and Path(source["path"]).suffix.lower() in {".png", ".jpg", ".jpeg"}:
            citations.append(f"my reading of the image {spoken_name(source['path'])} itself, not its text")
        elif source.get("evidence_kind") == "ocr":
            citations.append(f"{spoken_name(source['path'])}, text read from the image")
        else:
            citations.append(f"{spoken_name(source['path'])}, {spoken_locator(source['locator'])}")
    # Choose distinct originals before spending speech on nearby citations from the same original.
    citations = list(dict.fromkeys(citations))[:max(2, min(4, len(distinct)))]
    # Only cited answers (verbatim quotes, never streamed): a direct answer's text must match what already streamed.
    # A long written answer is shown whole; its verified lead and any disclosed gap are spoken (cited.spoken).
    answer = speakable_quote(result.get("spoken_answer") or result["answer"]) if result.get("sources") else result["answer"]
    if citations and answer and answer[-1] not in ".!?":
        answer += "."
    suffix = f" That is from {' and '.join(citations)}." if citations and not result.get("task") else ""
    return answer + suffix


MODEL_ID = re.compile(r"[A-Za-z][A-Za-z-]{2,}-[0-9]+")


def keyterm_aliases(keyterms):
    units = ("zero one two three four five six seven eight nine ten eleven twelve thirteen "
             "fourteen fifteen sixteen seventeen eighteen nineteen").split()
    tens = "twenty thirty forty fifty sixty seventy eighty ninety".split()
    aliases = {}
    for term in keyterms:
        if course := re.fullmatch(r"([A-Z]{2,5}) (\d{2,4})", term):
            prefix, code = course.groups()
            digit_words = ("zero one two three four five six seven eight nine").split()
            forms = ["[ -]+".join("(?:" + digit_words[int(d)] + ("|oh" if d == "0" else "") + ")"
                                  for d in code), code]
            letters = "[ .-]*".join(prefix)
            aliases[term] = re.compile(rf"(?<![\w-]){letters}[ -]+(?:{'|'.join(forms)})(?![\w-])", re.I)
            continue
        if not MODEL_ID.fullmatch(term):
            continue
        name, digits = term.rsplit("-", 1)
        number = int(digits)
        forms = [digits]
        if len(digits) == len(str(number)) and number < 100:
            if number < 20:
                forms.append(units[number])
            else:
                decade, unit = divmod(number, 10)
                forms.append(tens[decade - 2] + (f"[ -]+{units[unit]}" if unit else ""))
        aliases[term] = re.compile(rf"(?<![\w-]){re.escape(name)}[ -]+(?:{'|'.join(forms)})(?![\w-])", re.I)
    return aliases


def index_keyterms(db_path, limit=50):
    """Domain vocabulary for Nova-3 keyterm prompting: indexed section headings and capitalised terms."""
    common = {"The", "This", "That", "These", "A", "An", "If", "In", "On", "For", "And", "Of", "To", "Is", "Are",
              "Use", "Keep", "Do", "Not", "With", "At", "By", "From", "Page", "Slide", "Lines", "Line", "Notes"}
    from . import tables
    from .analysis import field_words

    counts, codes, labels = {}, {}, {}
    with closing(sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True)) as db:
        for table in tables.catalog(db):
            for column in table["columns"]:
                if field_words(column["name"]) in {"subcategory", "sub category"}:
                    for value in column["examples"]:
                        if isinstance(value, str) and re.fullmatch(r"[A-Za-z][A-Za-z &-]{2,48}", value):
                            labels[value] = labels.get(value, 0) + 1
        for locator, text in db.execute("SELECT locator, text FROM evidence"):
            for code in re.findall(r"\b[A-Z]{2,5} \d{2,4}\b", text):
                codes[code] = codes.get(code, 0) + 1
            heading = re.sub(r"\s*\(lines?[^)]*\)", "", locator)
            words = [w for part in heading.split(" / ") for w in re.findall(r"[A-Za-z][A-Za-z-]{2,}(?<!-)(?:-[0-9]+)?", part)]
            words += re.findall(r"\b[A-Z][a-z]{2,}(?:-\d+)?\b", text)
            for word in words:
                if word not in common and not re.fullmatch(r"(page|slide|lines?|notes)", word, re.I):
                    counts[word] = counts.get(word, 0) + 1
    ranked_codes = sorted(codes, key=lambda code: (-codes[code], code))
    ordinary = sorted(counts, key=lambda word: (not MODEL_ID.fullmatch(word), -counts[word], word))
    return list(dict.fromkeys([*sorted(labels, key=labels.get, reverse=True)[:limit // 4], *ranked_codes[:limit // 2], *ordinary]))[:limit]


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


class Unattended:
    """Hands-free that no browser owns. Armed at start (ME4_START_MODE=handsfree) or from any dashboard, it keeps the
    Pi listening for "Hey Swift" until a dashboard disarms it or Swift stops; closing a tab changes nothing. It runs
    the same Pipecat host as a dashboard session (voice_pipeline.handsfree) through the same single microphone owner
    (VoiceApp.pi_owner). Its events go to every connected Pi dashboard, which only watches and controls."""

    RETRY_S, QUICK_FAILURES = 5, 3  # a capture that keeps failing within 30 s is given up after 3 tries

    def __init__(self, app):
        self.app, self.task, self.stop = app, None, asyncio.Event()

    closed = False  # the session's "socket" never closes while Swift runs

    async def send_json(self, payload):
        for ws in list(self.app.sockets):
            if not ws.closed:
                with suppress(ConnectionError, RuntimeError):
                    await ws.send_json(payload)

    def owns(self):
        return self.app.pi_owner is self

    def arm(self, devices):
        if self.app.wake is None or self.app.pi_owner is not None:
            return False
        self.stop.clear()
        self.app.pi_owner, self.app.pi_mode = self, "handsfree"
        self.task = asyncio.create_task(self.hold(devices))
        return True

    async def hold(self, devices):
        failures = 0
        try:
            while not self.stop.is_set():
                if self.app.pi_owner not in (None, self):
                    break  # a dashboard took the microphone between retries
                self.app.pi_owner, self.app.pi_mode = self, "handsfree"
                started = time()
                await self.app.pi_handsfree(self, self.stop, devices, uuid4().hex)
                if self.stop.is_set():
                    break
                failures = failures + 1 if time() - started < 30 else 1
                if failures >= self.QUICK_FAILURES:
                    self.app.log({"at": time(), "errors": [{"stage": "handsfree_unattended", "error": "capture_failed"}]})
                    break
                with suppress(TimeoutError):
                    await asyncio.wait_for(self.stop.wait(), self.RETRY_S)
        finally:
            if self.app.pi_owner is self:
                self.app.pi_owner = self.app.pi_mode = None

    async def disarm(self, app=None):
        self.stop.set()
        if self.task is not None:
            await asyncio.gather(self.task, return_exceptions=True)


class VoiceApp:
    def __init__(self, db_path, bge_model=None, log_path=None, keyterms=(), uploads=None, speech=None, wake=None,
                 conversations=None):
        self.conversations = conversations if conversations is not None else Conversations()
        self.db_path, self.bge_model, self.keyterms = db_path, bge_model, keyterms
        self.keyterm_aliases = keyterm_aliases(keyterms)
        self.uploads = uploads
        self.log_path = Path(log_path) if log_path else None
        self.speech = speech if speech is not None else SpeechPair()
        self.sockets = set()
        self.pi_owner = None
        self.pi_mode = None
        self.wake, self.wake_state = wake, "idle"
        self.speaker = None  # the Pi reply sink currently playing, for barge-in
        # "handsfree": Swift arms the Pi microphone itself at start and from any dashboard (Unattended);
        # "disarmed": a dashboard tab arms it and owns it; "text": no Pi audio at all.
        self.start_mode = "disarmed"
        self.unattended = Unattended(self)
        self.handsfree_playback = None
        self.idle_speaker = asyncio.Lock()
        self.acknowledgements, self.acknowledging = {}, None

    @property
    def duplex(self):
        return self.wake is not None and self.wake.duplex

    def prepare_acknowledgements(self):
        """Synthesize the short spoken acknowledgements once, in the background; a failure only leaves them out."""
        from .voice_pipeline import ACKNOWLEDGEMENTS

        async def synthesize():
            for text in dict.fromkeys(ACKNOWLEDGEMENTS.values()):
                if text in self.acknowledgements:
                    continue
                trace, pcm, usage = {"session_id": uuid4().hex, "request_id": uuid4().hex}, bytearray(), None
                try:
                    async with asyncio.timeout(10), aclosing(self.speech.synthesize(text, trace)) as audio:
                        async for item in audio:
                            if isinstance(item, dict):
                                usage = item
                            else:
                                pcm += item
                except (SpeechError, aiohttp.ClientError, TimeoutError, OSError, RuntimeError) as error:
                    self.log({"at": time(), "errors": [error.fields("acknowledgement") if isinstance(
                        error, SpeechError) else {"stage": "acknowledgement", "error": type(error).__name__}]})
                    return
                if usage is not None and pcm:  # complete audio only
                    self.acknowledgements[text] = bytes(pcm)
                    self.log({"at": time(), "acknowledgement_cached": text, "tts_usage": usage})

        if self.acknowledging is None or self.acknowledging.done():
            self.acknowledging = asyncio.create_task(synthesize())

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
        return web.json_response(public_answer(result, ANSWER_FIELDS))

    async def agent_turn(self, question, previous="", conversation="", request_id=None, on_text=None, origin="voice",
                         on_route=None):
        """One shared agent turn. A conversation ID supplies server-held context and records the turn. origin is
        "typed" only for an authenticated dashboard request: it authorizes the steps a task needs (github_task)."""
        history = self.conversations.history(conversation) if conversation else None
        jobs_db = getattr(self, "jobs_db", None)
        request_id = request_id or uuid4().hex  # also the device action's idempotency key
        document_db = self.document_db()
        cancelled = threading.Event()  # a cancelled await leaves the thread running; this stops the agent loop

        def submit(task):
            if cancelled.is_set():
                raise ValueError("This turn already ended. No new task was started.")
            return submit_task(jobs_db, conversation, task, origin, request_id=request_id, document_db=document_db)

        def stream_text(value, closed):
            if not cancelled.is_set():
                on_text(value, closed)

        # Reserve time after the provider budget for reply transport and TTS. Typed and worker limits stay separate.
        qa_seconds = 12.0 if origin == "voice" else None
        try:
            async with asyncio.timeout(qa_seconds):
                result = await asyncio.to_thread(agent.turn, document_db, question, self.bge_model,
                                             deadline_s=(qa_seconds - 1.0 if qa_seconds else None),
                                             previous_question=previous, history=history, tasks=submit if jobs_db else None,
                                             devices=getattr(self, "devices", None), operation_id=request_id,
                                             desk=task_status.Desk(jobs_db, conversation) if jobs_db else None,
                                             cancelled=cancelled, reads=getattr(self, "reads", None),
                                             services=getattr(self, "services", None),
                                             on_text=stream_text if on_text else None,
                                             **({"on_route": on_route} if on_route else {}))
        except TimeoutError:
            cancelled.set()
            result = {"status": "abstained", "route": "clarify", "reason": "voice_deadline", "sources": [],
                      "answer": "I couldn't verify that in time. Could you ask for one part at a time?"}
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
        request_id, started = request.get(REQUEST_ID) or uuid4().hex[:16], perf_counter()
        try:
            result = await self.agent_turn(question, previous, conversation, request_id=request_id,
                                           origin="typed" if getattr(self, "authenticated", False) else "voice")
        except (OSError, sqlite3.Error, ValueError, RuntimeError) as error:
            request[DIAGNOSED] = True
            diagnose("turn_failed", request_id, started, error, path=request.path,
                     model_errors=len(getattr(error, "model_errors", None) or ()))
            return web.json_response({"error": "Swift could not answer. Check the index and providers.",
                                      "request_id": request_id,
                                      **({"model_errors": error.model_errors} if getattr(error, "model_errors", None)
                                         else {})}, status=502)
        return web.json_response(public_answer(result))

    async def conversation_view(self, request):
        """Server-held context for a reconnecting dashboard: questions, answer status and short answers."""
        conversation = request.match_info["conversation_id"]
        if not valid_conversation(conversation):
            return web.json_response({"error": "Invalid conversation."}, status=400)
        history = self.conversations.history(conversation)
        receipts = await asyncio.to_thread(jobs.research_turns, self.jobs_db, conversation,
                                           [turn["request_id"] for turn in history]) if self.jobs_db else {}
        turns = [{k: turn[k] for k in ("user", "swift", "status", "route", "at")} |
                 ({"task": receipts[turn["request_id"]]} if turn["request_id"] in receipts else {}) for turn in history]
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
        if self.unattended.owns():  # a dashboard that connects mid-session shows the running one
            await ws.send_json({"type": "pi_handsfree", "state": self.wake_state, "reason": "unattended",
                                "session_id": None})
        task = None
        stop = asyncio.Event()
        session_id = uuid4().hex
        try:
            async for message in ws:
                try:
                    command = message.json() if message.type == aiohttp.WSMsgType.TEXT else None
                except ValueError:
                    command = None
                if command == {"type": "disarm"} and self.unattended.owns():
                    await self.unattended.disarm()  # stays disarmed until a dashboard arms it or Swift restarts
                    continue
                if command in ({"type": "stop"}, {"type": "disarm"}):
                    mode = "handsfree" if command["type"] == "disarm" else "ptt"
                    if self.pi_owner is ws and self.pi_mode == mode:
                        stop.set()
                    continue
                if self.start_mode == "text" and isinstance(command, dict) and command.get("type") in {"arm", "start"}:
                    await ws.send_json({"type": "error", "stage": "text_only"})
                    continue
                if command == {"type": "arm"} and self.start_mode == "handsfree" and self.wake is not None:
                    if not self.unattended.arm(devices):  # not owned by this tab: closing it keeps listening
                        await ws.send_json({"type": "error", "stage": "pi_busy"})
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
            async with self.idle_speaker:
                pass  # let a short idle alert finish before recording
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
        """Own the same ALSA capture once while the local gate admits successive turns, on the Pipecat pipeline."""
        from . import voice_pipeline

        async with self.idle_speaker:
            pass
        return await voice_pipeline.handsfree(self, ws, stop, devices, session_id)

    async def turn(self, ws, transcriber, *, speaker=None, stop=None, previous="", conversation="", handsfree=False,
                   context=None, transcript=None, speak=None, on_text=None, on_route=None):
        """One spoken turn. A host that already finalized the transcript passes it; a host with its own speech
        output (the Pipecat pipeline) passes speak(text, trace, timings, stop) -> (usage, error), and may pass
        on_text to receive a direct answer while it streams (called from the agent's thread)."""
        if stop is None:
            stop = perf_counter()
        record = {"at": time(), "errors": [], **transcriber.trace}
        timings = {}
        try:
            return await self.turn_steps(ws, transcriber, record, timings, speaker=speaker, stop=stop,
                                         previous=previous, conversation=conversation, handsfree=handsfree,
                                         context=context, transcript=transcript, speak=speak, on_text=on_text,
                                         on_route=on_route)
        except asyncio.CancelledError:
            # Pi 2026-11-29 (batch 1, C03): a barge-in cancelled the turn before it was logged, so its transcript,
            # route and cost were lost. The record keeps whatever the turn had reached.
            if not record.pop("logged", False):
                timings["total_ms"] = dg.ms(stop)
                self.log(record | {"interrupted": True, "timings": timings})
            raise

    async def turn_steps(self, ws, transcriber, record, timings, *, speaker, stop, previous, conversation,
                         handsfree, context, transcript, speak, on_text, on_route):
        trace = transcriber.trace
        transcript = await transcriber.finish() if transcript is None else transcript
        if handsfree:
            from .wake import strip_wake_prefix
            transcript = strip_wake_prefix(transcript)
        original = transcript
        for term, alias in self.keyterm_aliases.items():
            transcript = alias.sub(term, transcript)
        if original != transcript:
            record["raw_transcript"] = original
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
            record["logged"] = True
            await ws.send_json({"type": "done", "timings": timings, "errors": record["errors"],
                                "usage": {"stt": record["stt_usage"], "tts": None}, **trace})
            return ""
        if transcript:
            qa_start = perf_counter()
            try:
                result = await self.agent_turn(transcript, previous, conversation, trace["request_id"],
                                               **({"on_text": on_text} if on_text else {}),
                                               **({"on_route": on_route} if on_route else {}))
            except (OSError, sqlite3.Error, ValueError, RuntimeError) as error:
                diagnose("voice_turn_failed", trace["request_id"], qa_start, error)
                result = {"status": "error", "answer": "Swift could not answer. Check the index and providers.",
                          "sources": [], "reason": type(error).__name__,
                          **({"model_errors": error.model_errors} if getattr(error, "model_errors", None) else {})}
                record["errors"].append({"stage": "qa", "error": result["reason"]})
            timings["qa_ms"] = dg.ms(qa_start)
            timings["result_ready_ms"] = dg.ms(stop)
        else:
            result = {"status": "no_speech", "answer": "I did not catch a question.", "sources": []}
        text = spoken(result)
        answer = public_answer(result)
        record.update(result={k: v for k, v in answer.items() if k not in {"analysis_csv", "analysis_workbook", "analysis_exports"}},
                      spoken_text=text)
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
        record.update(tts_usage=tts_usage, timings=timings)
        self.log(record)
        record["logged"] = True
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
        return web.json_response({"error": f"Enter a question of 1–{agent.MAX_QUESTION} characters."}, status=400)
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


def submit_task(jobs_db, conversation, task, origin="voice", *, request_id=None, document_db=None):
    """Submit a task to the existing durable queue."""
    if task.get("kind") == jobs.KIND:
        request = {"question": task["question"], "domains": task["domains"], "first_party": task["first_party"],
                   "conversation_id": conversation, "turn_request_id": request_id}
        return jobs.get(jobs_db, jobs.submit_task(jobs_db, jobs.KIND, request))
    from . import report

    if task.get("kind") == report.LOCAL_KIND:
        request = {**task, "conversation_id": conversation}
        return jobs.get(jobs_db, jobs.submit_task(jobs_db, report.LOCAL_KIND, request, document_db=document_db))
    if task.get("kind") == github_task.KIND:
        request = {"instruction": task["instruction"], "origin": origin, "turn_request_id": request_id,
                   "context_repositories": jobs.conversation_repositories(jobs_db, conversation) if conversation
                   else []}
        if conversation:
            request["conversation_id"] = conversation
        if task.get("evidence"):
            request |= {"evidence": task["evidence"], "gaps": task.get("gaps", [])}
        job_id = jobs.submit_task(jobs_db, github_task.KIND, request, document_db=document_db)
        return jobs.get(jobs_db, job_id) | {"origin": origin}
    return submit_site_task(jobs_db, conversation, task, origin)


def submit_site_task(jobs_db, conversation, task, origin="voice"):
    """Start a site task for the agent. An edit continues the latest finished site of this conversation."""
    request, base = {"goal": task["goal"], "publish": task["publish"]}, None
    if task.get("evidence"):
        request |= {"evidence": task["evidence"], "gaps": task.get("gaps", [])}
    if conversation:
        request["conversation_id"] = conversation
    if task.get("repository"):  # an existing GitHub repository: read, rebuild, test, then push only the changes
        request["source_repository"] = task["repository"]
    elif task.get("new_repository"):  # a new site under the name the user asked for
        request["repository"] = task["new_repository"]
    elif task["edit"]:
        # Steering: a change asked for while the site is still being built waits for that build and then
        # builds on its result (the worker never claims it before its base task stops).
        base = jobs.latest(jobs_db, site_task.KIND, conversation, jobs.LIVE + ("completed",)) if conversation else None
        if base is not None:
            request |= {"base_task": base[0], "repository": base[1]["repository"],
                        "visibility": base[1]["visibility"]}
            if base[1].get("evidence"):
                request["evidence"] = [*base[1]["evidence"], *request.get("evidence", ())]
                request["gaps"] = [*base[1].get("gaps", ()), *request.get("gaps", ())]
        elif made := (jobs.conversation_repositories(jobs_db, conversation)
                      if conversation and not site_task.LOCAL_ONLY.search(task.get("instruction") or "") else []):
            request["source_repository"] = made[0]  # no stored site to build on: read the repository it produced
        else:
            raise ValueError("I couldn't find a site from this conversation to change.")
    if not request.get("base_task") and re.search(
            r"\bpublic\s+(?:GitHub\s+)?(?:repo(?:sitory)?|website|site)\b",
            task.get("instruction") or "", re.I):
        request["visibility"] = "public"
    # A typed change to this conversation's own site, whose build the user's typed instruction already authorized
    # to publish, keeps that site published in the same repository. Live 2026-11-29: "also show Kelvin on that
    # page" rebuilt only locally, then took two more attempts and an approval. Spoken requests, other repositories,
    # source repositories and "keep it local" still follow the rules below.
    if (origin == "typed" and base is not None and base[1].get("authorized") is True and base[1].get("publish")
            and request.get("repository") == base[1].get("repository")
            and not site_task.LOCAL_ONLY.search(task.get("instruction") or "")):
        request |= {"publish": True, "authorized": True}
    # A typed dashboard instruction that itself asks to publish (or names the repository to change) authorizes the
    # publish steps; Swift's model-set flag alone never does, and spoken requests still wait for approval.
    if origin == "typed" and (task.get("repository") or task["publish"]) and site_task.ASKS_TO_PUBLISH.search(
            task.get("instruction") or ""):
        request["authorized"] = True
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
            # Source snapshots come only from verified agent reads or a verified prior task.
            body.pop("evidence", None)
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
        if stored["kind"] == "local_report":
            if stored["status"] != "completed" or path != "report.md":
                return web.json_response({"error": "No such file."}, status=404)
            return web.Response(text=match["content"], content_type="text/markdown",
                                headers={"Content-Disposition": 'attachment; filename="report.md"'})
        return web.Response(text=match["content"], content_type=PREVIEW_TYPES[Path(path).suffix], headers={
            "Content-Security-Policy": "sandbox allow-scripts; default-src 'self' 'unsafe-inline' data:; "
                                       "connect-src 'none'; form-action 'none'"})

    async def tools(self, request):
        return web.json_response(await asyncio.to_thread(site_task.tools_status))

    async def recent(self, request):
        if not self.jobs_db:
            return self.disabled()
        return web.json_response({"jobs": await asyncio.to_thread(
            jobs.recent, self.jobs_db, archived=request.query.get("archived") == "1")})

    async def archive(self, request):
        if not self.jobs_db:
            return self.disabled()
        job = await asyncio.to_thread(jobs.archive, self.jobs_db, request.match_info["job_id"],
                                      archived=request.match_info["op"] == "archive")
        return web.json_response(job) if job else web.json_response(
            {"error": "Only finished tasks can be archived or restored."}, status=409)

    async def archive_finished(self, request):
        if not self.jobs_db:
            return self.disabled()
        return web.json_response({"archived": await asyncio.to_thread(jobs.archive_finished, self.jobs_db)})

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
            index = progressive.status(db) if progressive.enabled(db) else None
            if index is not None:  # counted from small side tables, not by scanning the FTS5 corpus
                passages, files = index["passages"], index["files"] - len(
                    [f for f in index["failures"] if f["native_error"]])
            else:
                passages, files = db.execute("SELECT count(*), count(DISTINCT path) FROM evidence").fetchone()
    except (sqlite3.Error, ValueError):
        return {"available": False}
    hybrid = bool(index and index["state"] == "ready" and progressive.dense_ready(index))
    return {"available": True, "name": Path(db_path).name, "files": files, "passages": passages,
            "state": index["state"] if index else "ready", "dense_ready": progressive.dense_ready(index) if index else False,
            "text_ready": passages > 0, "hybrid_ready": hybrid}


def notify(state):
    """systemd's sd_notify (Type=notify readiness), without a dependency. A no-op outside systemd."""
    address = os.environ.get("NOTIFY_SOCKET", "")
    if not address:
        return
    import socket

    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM | socket.SOCK_CLOEXEC) as channel:
        channel.connect("\0" + address[1:] if address.startswith("@") else address)
        channel.sendall(state.encode())


def audio_device_present(device):
    """Whether a configured capture or playback device exists now; none is opened. None when it cannot be told."""
    if node := pi_ptt.pipewire_node(device):
        try:
            graph = json.loads(subprocess.run(["pw-dump"], capture_output=True, text=True, timeout=5).stdout or "[]")
        except (OSError, subprocess.TimeoutExpired, ValueError):
            return None
        return any(item.get("type") == "PipeWire:Interface:Node"
                   and (item.get("info") or {}).get("props", {}).get("node.name") == node for item in graph)
    card = re.search(r"CARD=([^,]+)", device)
    return Path("/proc/asound", card[1]).exists() if card else None


def audio_ready(devices, wait_s=10):
    """The microphone and speaker exist. The echo canceller's nodes appear a moment after it starts."""
    deadline = perf_counter() + wait_s
    while True:
        found = {role: audio_device_present(device) for role, device in zip(("microphone", "speaker"), devices)}
        if all(state is not False for state in found.values()) or perf_counter() > deadline:
            return {role: {True: "present", False: "missing", None: "unchecked"}[state] for role, state in found.items()}
        sleep(.5)


def warm_documents(db_path, bge_model):
    """Open the active index and run one retrieval: loads BGE and its ONNX session, the vector matrix and the
    SQLite pages, so the first question pays none of it. No model call is made."""
    if not db_path or not Path(db_path).is_file():
        return {"state": "empty", "detail": "no documents yet; upload a ZIP"}
    started = perf_counter()
    with agent.open_index(db_path) as db:
        _, index, _ = agent.retrieve_evidence(db, "warm up", bge_model, translate=False)
    return {"state": "ready", "retrieval": (index or {}).get("retrieval", "fts5"),
            "ms": round((perf_counter() - started) * 1000)}


async def warm(voice, bge_model, pi_devices, deadline_s=60):
    """Explicit start: start the speech children, load retrieval, connect MCP services, check audio and the
    restored context before the service reports ready. A part that fails is reported, never hidden."""
    started = perf_counter()
    notify("STATUS=Loading models and connecting services")
    report = {}

    async def speech():
        return await voice.speech.health()

    async def documents():
        try:
            return await asyncio.to_thread(warm_documents, voice.document_db(), bge_model)
        except (OSError, ValueError, sqlite3.Error) as error:
            return {"state": "failed", "detail": type(error).__name__}

    async def github():
        await voice.reads.ready.wait()
        return {"tools": len(voice.reads.tools), "error": voice.reads.error}

    async def services():
        await asyncio.gather(*(s.attempted.wait() for s in voice.services.services.values()))
        return {s.name: "connected" if s.tools else s.error or "unavailable" for s in voice.services.services.values()}

    parts = {"speech": speech(), "documents": documents()}
    if getattr(voice, "reads", None) is not None:
        parts["github_reads"] = github()
    if getattr(voice, "services", None):
        parts["mcp_services"] = services()
    if pi_devices:
        parts["audio"] = asyncio.to_thread(audio_ready, pi_devices)
    tasks = {name: asyncio.ensure_future(part) for name, part in parts.items()}
    await asyncio.wait(tasks.values(), timeout=deadline_s)
    for name, task in tasks.items():
        if task.done() and not task.cancelled() and task.exception() is None:
            report[name] = task.result()
        else:
            task.cancel()
            report[name] = {"state": "timed out" if not task.done() else "failed"}
    if pi_devices and getattr(voice, "start_mode", "disarmed") != "text":
        voice.prepare_acknowledgements()  # in the background: never holds the start
    report["context"] = await asyncio.to_thread(voice.conversations.stats)
    report["hands_free"] = await arm_at_start(voice, pi_devices)
    problems = [name for name, part in report.items() if readiness_problem(name, part)]
    voice.readiness = {"state": "ready", "ms": round((perf_counter() - started) * 1000), "problems": problems,
                       **report}
    return voice.readiness


async def arm_at_start(voice, pi_devices, wait_s=10):
    """In handsfree mode the Pi listens once Swift is ready, without a browser: the capture opens here."""
    mode = getattr(voice, "start_mode", "disarmed")
    if mode == "text":
        return {"state": "text only (no Pi audio)"}
    if voice.wake is None:
        return {"state": "not configured"}
    if mode != "handsfree" or not pi_devices:
        return {"state": "disarmed (arm it in the dashboard)"}
    voice.unattended.arm(pi_devices)
    deadline = perf_counter() + wait_s
    while voice.wake_state != "wake" and perf_counter() < deadline and voice.unattended.owns():
        await asyncio.sleep(.1)
    return {"state": "listening for Hey Swift" if voice.wake_state == "wake" else "microphone did not open"}


def readiness_problem(name, part):
    if name == "speech":
        return any(child.get("state") != "ready" for child in part.values()) if "state" not in part else True
    if name == "documents":
        return part.get("state") not in {"ready", "empty"}
    if name == "github_reads":
        return bool(part.get("error")) or "state" in part
    if name == "mcp_services":
        return "state" in part or any(state != "connected" for state in part.values())
    if name == "audio":
        return "state" in part or "missing" in part.values()
    if name == "hands_free":
        return part.get("state") == "microphone did not open"
    return False


def readiness_line(readiness):
    problems = readiness["problems"]
    voice = readiness.get("hands_free", {}).get("state", "")
    return (f"Ready in {readiness['ms'] / 1000:.1f} s" + (f"; voice: {voice}" if voice else "")
            + (f"; check: {', '.join(problems)}" if problems else "; everything configured is connected"))


VOICE = web.AppKey("voice", VoiceApp)


def build_app(db_path, bge_model=None, log_path=None, keyterms=(), jobs_db=None, token=None, pi_devices=None,
              uploads=None, speech=None, wake=None, devices=None, warm_start=False, start_mode="disarmed",
              document_manager=None):
    if jobs_db:
        jobs.initialize(jobs_db)
    conversations = Conversations(jobs_db)  # durable beside the jobs when configured
    if uploads and (not token or not pi_devices):
        raise ValueError("Browser ZIP intake requires authenticated Pi HTTPS mode.")
    if wake is not None and (not token or not pi_devices):
        raise ValueError("Hands-free audio requires authenticated Pi HTTPS mode.")
    voice = VoiceApp(db_path, bge_model, log_path, keyterms, uploads, speech, wake, conversations)
    voice.jobs_db = jobs_db
    voice.conversations = conversations
    voice.readiness = {"state": "starting"}
    voice.start_mode = start_mode
    voice.authenticated = token is not None  # typed turns then come from a signed-in dashboard
    voice.devices = devices = devices or device_actions.Devices()  # simulated, in memory, unless configured
    job_routes = JobRoutes(jobs_db)

    async def device_clock(app):
        pending = deque(maxlen=20)

        async def alert(due):
            pending.extend(row["kind"] for row in due)
            if not pending:
                return
            audio = pi_ptt.SCHEDULE_CUES[pending[0]]
            try:
                if voice.handsfree_playback is not None:
                    if not await voice.handsfree_playback.idle_alert(audio):
                        return
                elif voice.pi_owner is None:
                    async with voice.idle_speaker:
                        await pi_ptt.schedule_cue(pi_devices[1], audio)
                else:
                    return
            except (OSError, TimeoutError) as error:
                voice.log({"at": time(), "errors": [{"stage": "schedule_cue", "error": type(error).__name__}]})
            pending.popleft()

        ticking = asyncio.create_task(devices.run_clock(
            alert if pi_devices and voice.start_mode != "text" else None))
        try:
            yield
        finally:
            ticking.cancel()
            await asyncio.gather(ticking, return_exceptions=True)
            devices.close()

    volume_lock = asyncio.Lock()

    async def speaker_volume(request):
        from . import speaker_volume as volume
        if not pi_devices:
            return web.json_response({"error": "Pi speaker is not configured."}, status=503)
        if request.method == "POST":
            try:
                action, value = volume.setting(await request.json())
            except (ValueError, UnicodeDecodeError) as error:
                return web.json_response({"error": str(error)}, status=400)
        try:
            async with volume_lock:
                if request.method == "GET":
                    result = await asyncio.to_thread(volume.status, pi_devices[1])
                else:
                    result = await asyncio.to_thread(volume.update, pi_devices[1], action, value)
            return web.json_response(result)
        except (OSError, subprocess.SubprocessError, ValueError):
            return web.json_response({"error": "The configured Pi speaker is unavailable."}, status=503)

    async def device_status(request):
        return web.json_response(await asyncio.to_thread(devices.snapshot))

    async def documents_status(request):
        def snapshot():
            if document_manager is not None:
                return document_manager.snapshot()
            if uploads:
                try:
                    return DocumentManager(voice.document_db(), bge_model, read_only=True).snapshot()
                except (OSError, sqlite3.Error, ValueError):
                    pass  # the new ZIP may still be preparing its first index transaction
            return {"available": False, "files": [], "error": "No progressive index is available yet."}

        return web.json_response(await asyncio.to_thread(snapshot))

    async def add_document(request):
        if document_manager is None:
            return web.json_response({"error": "Per-file management requires a progressive index."}, status=409)
        try:
            result = await document_manager.add(request)
            return web.json_response(result, status=202)
        except FileExistsError:
            return web.json_response({"error": "A document with that name already exists."}, status=409)
        except RuntimeError as error:
            return web.json_response({"error": str(error)}, status=409)
        except ValueError as error:
            return web.json_response({"error": str(error)}, status=400)
        except OSError:
            return web.json_response({"error": "The document could not be saved."}, status=500)

    async def remove_document(request):
        if document_manager is None:
            return web.json_response({"error": "Per-file management requires a progressive index."}, status=409)
        try:
            body = await request.json()
        except (ValueError, UnicodeError):
            body = None
        if not isinstance(body, dict) or not isinstance(body.get("name"), str):
            return web.json_response({"error": "Send the indexed document name."}, status=400)
        try:
            result = await asyncio.to_thread(document_manager.remove, body["name"])
            return web.json_response(result)
        except RuntimeError as error:
            return web.json_response({"error": str(error)}, status=409)
        except (ValueError, FileNotFoundError) as error:
            return web.json_response({"error": str(error)}, status=404)
        except OSError:
            return web.json_response({"error": "The document could not be removed safely."}, status=500)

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
            documents["hybrid_ready"] = bool(bge_model and documents.get("hybrid_ready"))
            return {
                "documents": {**documents,
                              "retrieval": "hybrid (FTS5 + BGE vectors)" if documents.get("hybrid_ready")
                              else "text search (FTS5)",
                              "caption_budget_usd": uploads.caption_budget if uploads else 0,
                              "uploads_enabled": uploads is not None, "archive": active["name"] if active else None,
                              "inventory_enabled": document_manager is not None or uploads is not None},
                "speech": {"provider": "Deepgram", "stt": dg.STT_MODEL, "tts": dg.TTS_MODEL,
                           "keyterms": len(keyterms), "voice_clients": len(voice.sockets),
                           "mode": "pi" if pi_devices else "browser"},
                "answers": {"configured": configured(openrouter.api_key), "model": openrouter.MODEL},
                "web": {"configured": configured(web_research.api_key), "provider": "Tavily"},
                "jobs": {"enabled": bool(jobs_db), "worker": worker, "counts": jobs.counts(jobs_db) if jobs_db else {}},
                "context": conversations.stats() | {"durable": bool(jobs_db)},
                "spend": conversations.spend(),
                "actions": site_task.tools_status() | {"enabled": bool(jobs_db)},
                "services": voice.services.status() if getattr(voice, "services", None) is not None else None,
                "devices": {"backend": devices.backend, "media": devices.media.configured,
                            "active_schedules": len(devices.schedules())},
                "access": {"token_required": token is not None},
                "lifecycle": voice.readiness,
            }
        snapshot, services = await asyncio.gather(asyncio.to_thread(collect), voice.speech.health())
        snapshot["speech"].update(mcp=services, configured=all(s["state"] == "ready" for s in services.values()),
                                  handsfree={"available": voice.wake is not None, "state": voice.wake_state,
                                             "start_mode": voice.start_mode, "unattended": voice.unattended.owns(),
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

    app = web.Application(middlewares=[observe, guard(token, bool(pi_devices))])
    app.cleanup_ctx.append(voice.speech.lifecycle)
    from . import mcp_reads  # read-only GitHub MCP tools for the agent route, when GitHub is configured

    voice.reads = mcp_reads.Reads.from_environment()
    if voice.reads is not None:
        app.cleanup_ctx.append(voice.reads.lifecycle)
    from . import mcp_services  # optional MCP services (Home Assistant and others) from a private config file

    voice.services = mcp_services.Services.from_environment()
    if voice.services:
        app.cleanup_ctx.append(voice.services.lifecycle)
    app.cleanup_ctx.append(device_clock)
    app.on_shutdown.append(voice.unattended.disarm)  # releases the Pi microphone before the sockets close
    app.on_shutdown.append(voice.close_sockets)
    app.on_response_prepare.append(security_headers)
    app.add_routes([web.get("/", voice.index), web.get("/ws", socket),
                    web.static("/static", STATIC),
                    web.get("/api/status", status), web.post("/api/ask", voice.document_query),
                    web.get("/api/documents", documents_status), web.post("/api/documents", add_document),
                    web.delete("/api/documents", remove_document),
                    web.post("/api/turn", voice.agent_query),
                    web.post("/api/research", research_query),
                    web.post("/api/jobs", job_routes.submit), web.get("/api/jobs", job_routes.recent),
                    web.post("/api/jobs/archive-finished", job_routes.archive_finished),
                    web.get("/api/jobs/{job_id}", job_routes.one),
                    web.post("/api/jobs/{job_id}/retry", job_routes.retry),
                    web.post("/api/jobs/{job_id}/{op:archive|restore}", job_routes.archive),
                    web.post("/api/jobs/{job_id}/cancel", job_routes.cancel),
                    web.post("/api/jobs/{job_id}/approval", job_routes.approval),
                    web.get("/api/jobs/{job_id}/files/{path:.+}", job_routes.file),
                    web.post("/api/tasks", job_routes.submit_task), web.get("/api/tools", job_routes.tools),
                    web.get("/api/speaker", speaker_volume), web.post("/api/speaker", speaker_volume),
                    web.get("/api/devices", device_status), web.post("/api/devices/action", device_action),
                    web.get("/api/conversations/{conversation_id}", voice.conversation_view),
                    web.delete("/api/conversations/{conversation_id}", voice.conversation_clear)])
    if warm_start:  # on_startup runs after every cleanup context above has started
        async def warm_up(app):
            await warm(voice, bge_model, pi_devices)

        app.on_startup.append(warm_up)
    if uploads:
        app.cleanup_ctx.append(uploads.lifecycle)
        app.add_routes([web.get("/api/documents/upload", uploads.status),
                        web.post("/api/documents/upload", uploads.receive),
                        web.post("/api/documents/upload/retry", uploads.retry)])
    app[VOICE] = voice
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
    parser.add_argument("--tessdata", type=Path, default=os.getenv("ME4_TESSDATA"),
                        help="qualified OCR assets for document intake")
    parser.add_argument("--pi-microphone", help="ALSA input, or pipewire:<node.name>, for Pi-local voice")
    parser.add_argument("--pi-speaker", help="ALSA output, or pipewire:<node.name>, for Pi-local voice")
    parser.add_argument("--pi-echo-cancel", action="store_true", default=os.getenv("ME4_PI_ECHO_CANCEL") == "1",
                        help="the PipeWire microphone is echo-cancelled against the PipeWire speaker; "
                             "keep listening during replies so speech interrupts them")
    parser.add_argument("--wake-assets", type=Path, default=os.getenv("ME4_WAKE_ASSETS"))
    parser.add_argument("--wake-keywords", type=Path, default=os.getenv("ME4_WAKE_KEYWORDS"))
    parser.add_argument("--silero-model", type=Path, default=os.getenv("ME4_SILERO_MODEL"))
    parser.add_argument("--start-mode", choices=("handsfree", "disarmed", "text"), default=os.getenv("ME4_START_MODE"),
                        help="handsfree: listen for the wake phrase once ready, no browser needed (default when the "
                             "hands-free assets are set); disarmed: a dashboard arms it; text: no Pi audio")
    parser.add_argument("--session-idle-seconds", type=float, default=float(os.getenv("ME4_SESSION_IDLE_S", "60")),
                        help="hands-free session inactivity before “Hey Swift” is needed again (5–600)")
    parser.add_argument("--tls-cert", type=Path)
    parser.add_argument("--tls-key", type=Path)
    args = parser.parse_args()
    if not args.db.is_file() and not args.uploads_dir:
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
    start_mode = args.start_mode or ("handsfree" if all(wake_paths) and pi_devices else "disarmed")
    if start_mode == "handsfree" and not (all(wake_paths) and pi_devices):
        parser.error("Start mode handsfree needs Pi audio and the three wake/VAD asset paths.")
    if start_mode == "text":
        wake_paths = (None, None, None)  # no wake models, no microphone
    if any(wake_paths):
        if not pi_devices or not all(wake_paths):
            parser.error("Hands-free mode requires Pi HTTPS audio and all three wake/VAD asset paths.")
        try:
            wake = WakeVad(*wake_paths, session_idle_s=args.session_idle_seconds)
        except (ImportError, OSError, ValueError, RuntimeError) as error:
            parser.error(f"Hands-free setup failed: {error}")
    if args.pi_echo_cancel and start_mode != "text":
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
    indexed_terms = index_keyterms(args.db) if args.db.is_file() and not args.no_index_keyterms else []
    keyterms = list(dict.fromkeys(args.keyterm + indexed_terms))
    print(f"Nova-3 keyterms ({len(keyterms)}): {', '.join(keyterms)}", flush=True)
    devices = device_actions.Devices(args.device_db)
    print(f"Device actions: {devices.backend}" + (f", durable at {args.device_db}" if args.device_db else ", in memory"),
          flush=True)
    document_manager = None
    if args.db.is_file() and not args.uploads_dir:
        try:
            with closing(sqlite3.connect(args.db)) as db:
                if progressive.enabled(db):
                    document_manager = DocumentManager(args.db, args.bge_model, args.tessdata)
        except (sqlite3.Error, ValueError):
            document_manager = None
    app = build_app(args.db, args.bge_model, args.log, keyterms, args.jobs_db, token, pi_devices, uploads,
                    wake=wake, devices=devices, warm_start=True, start_mode=start_mode,
                    document_manager=document_manager)

    def listening(message):  # aiohttp calls this once the sockets listen, after the warm start
        line = readiness_line(app[VOICE].readiness)
        print(f"{message}\n{line}", flush=True)
        notify(f"READY=1\nSTATUS={line}")

    web.run_app(app, host=args.host, port=args.port, ssl_context=tls, print=listening)


if __name__ == "__main__":
    main()
