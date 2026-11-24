"""Deepgram Nova-3 streaming STT and Aura-2 TTS for the ME4 voice slice."""

import asyncio
import json
import os
from pathlib import Path
from time import perf_counter
from urllib.parse import urlencode

import aiohttp


STT_URL = "wss://api.deepgram.com/v1/listen"
# Pi opens normally took 0.5-2.2 s, but about one in twelve stalled for 10-31 s and lost the turn.
STT_CONNECT_S = 4.0
TTS_URL = "https://api.deepgram.com/v1/speak"
STT_MODEL = "nova-3"
TTS_MODEL = "aura-2-thalia-en"
STT_RATE = 16_000
TTS_RATE = 24_000
KEY_NAMES = ("ME4_DEEPGRAM_API_KEY", "DEEPGRAM_API_KEY")


def api_key():
    for name in KEY_NAMES:
        if key := os.getenv(name, "").strip():
            return key
    project = Path(__file__).resolve().parents[2]
    path = project / "configs" / "deepgram.local.env"
    if path.is_file():
        if not path.resolve().is_relative_to(project) or path.stat().st_mode & 0o077:
            raise ValueError("ME4 credential file must be private and inside ME4.")
        for line in path.read_text().splitlines():
            name, _, value = line.strip().removeprefix("export ").partition("=")
            if name.strip() in KEY_NAMES and (key := value.strip().strip("\"'")):
                return key
    raise ValueError("Configure ME4_DEEPGRAM_API_KEY or configs/deepgram.local.env.")


def ms(start):
    return round((perf_counter() - start) * 1_000, 1)


class Transcriber:
    """One push-to-talk utterance: stream 16 kHz mono PCM16, then finalize."""

    def __init__(self, session, key, on_interim=None, keyterms=()):
        self.session, self.key, self.on_interim = session, key, on_interim
        self.keyterms = list(keyterms)
        self.finals, self.errors = [], []
        self.metadata = None
        self.request_id = None
        self.audio_bytes = 0
        self._finalized = asyncio.Event()
        self._closed = asyncio.Event()
        self._stop_sent_at = None
        self.timings = {}

    async def start(self):
        params = [("model", STT_MODEL), ("encoding", "linear16"), ("sample_rate", STT_RATE),
                  ("channels", 1), ("interim_results", "true"), ("smart_format", "true"),
                  ("punctuate", "true"), ("endpointing", 300)]
        params += [("keyterm", term) for term in self.keyterms]
        started = perf_counter()
        for attempt in (1, 2):  # one bounded retry inside the 10 s open deadline
            try:
                async with asyncio.timeout(STT_CONNECT_S):
                    self.ws = await self.session.ws_connect(
                        f"{STT_URL}?{urlencode(params)}", headers={"Authorization": f"Token {self.key}"},
                        timeout=aiohttp.ClientWSTimeout(ws_close=5), max_msg_size=2**22)
                break
            except TimeoutError:
                if attempt == 2:
                    raise
        self.timings.update(stt_connect_ms=ms(started), stt_connect_attempts=attempt)
        self.request_id = self.ws._response.headers.get("dg-request-id")
        self._reader = asyncio.create_task(self._read())
        self._keepalive = asyncio.create_task(self._keep_alive())

    async def _keep_alive(self):
        """Hold a pre-opened stream while no audio flows (Deepgram closes idle streams)."""
        try:
            while not self._closed.is_set():
                await asyncio.sleep(4)
                if self.audio_bytes == 0 and not self.ws.closed:
                    await self.ws.send_str(json.dumps({"type": "KeepAlive"}))
        except (ConnectionError, RuntimeError):
            pass

    @property
    def usable(self):
        return not self.ws.closed and not self._closed.is_set()

    async def send(self, pcm):
        if pcm:
            self.audio_bytes += len(pcm)
            await self.ws.send_bytes(pcm)

    async def _read(self):
        try:
            async for message in self.ws:
                if message.type != aiohttp.WSMsgType.TEXT:
                    continue
                data = json.loads(message.data)
                kind = data.get("type")
                if kind == "Results":
                    text = data["channel"]["alternatives"][0].get("transcript", "")
                    if data.get("is_final"):
                        if text:
                            self.finals.append(text)
                        if data.get("from_finalize") and self._stop_sent_at is not None:
                            self.timings.setdefault("stt_finalize_ms", ms(self._stop_sent_at))
                            self._finalized.set()
                    elif text and self.on_interim:
                        await self.on_interim(" ".join(self.finals + [text]))
                elif kind == "Metadata":
                    self.metadata = {k: data.get(k) for k in ("request_id", "duration", "channels", "model_info")}
                elif kind == "Error" or "err_code" in data:
                    self.errors.append({k: data.get(k) for k in ("err_code", "err_msg", "description", "type")})
        finally:
            self._finalized.set()
            self._closed.set()

    async def finish(self, timeout=5.0):
        """Flush buffered audio and return the final transcript."""
        self._keepalive.cancel()
        self._stop_sent_at = perf_counter()
        await self.ws.send_str(json.dumps({"type": "Finalize"}))
        try:
            await asyncio.wait_for(self._finalized.wait(), timeout)
        except asyncio.TimeoutError:
            self.errors.append({"type": "finalize_timeout", "timeout_s": timeout})
        self.timings.setdefault("stt_finalize_ms", ms(self._stop_sent_at))
        await self.ws.send_str(json.dumps({"type": "CloseStream"}))
        try:
            await asyncio.wait_for(self._closed.wait(), 3.0)
        except asyncio.TimeoutError:
            await self.ws.close()
        return " ".join(self.finals).strip()

    async def close(self):
        if hasattr(self, "_keepalive"):
            self._keepalive.cancel()
            await self.ws.close()
            await asyncio.gather(self._keepalive, self._reader, return_exceptions=True)

    def usage(self):
        return {"provider": "deepgram", "model": STT_MODEL, "request_id": self.request_id,
                "audio_seconds_sent": round(self.audio_bytes / 2 / STT_RATE, 3),
                "billed_duration_s": (self.metadata or {}).get("duration")}


async def synthesize(session, key, text, model=TTS_MODEL, sample_rate=TTS_RATE, container="none"):
    """Yield raw PCM16 chunks from Aura-2 as they arrive; final item is a usage dict."""
    params = urlencode({"model": model, "encoding": "linear16", "sample_rate": sample_rate,
                        "container": container})
    started = perf_counter()
    async with session.post(f"{TTS_URL}?{params}", json={"text": text},
                            headers={"Authorization": f"Token {key}"},
                            timeout=aiohttp.ClientTimeout(total=30)) as response:
        if response.status != 200:
            raise aiohttp.ClientResponseError(response.request_info, response.history, status=response.status)
        usage = {"provider": "deepgram", "model": model, "characters": len(text),
                 "request_id": response.headers.get("dg-request-id"),
                 "char_count_header": response.headers.get("dg-char-count")}
        first, total = None, 0
        async for chunk in response.content.iter_any():
            if first is None:
                first = ms(started)
            total += len(chunk)
            yield chunk
    usage.update(first_byte_ms=first, complete_ms=ms(started), audio_bytes=total,
                 audio_seconds=round(total / 2 / sample_rate, 3) if container == "none" else None)
    yield usage
