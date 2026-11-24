"""Private MCP clients shared by the browser and Pi audio transports."""

import asyncio
from base64 import b64decode, b64encode
from contextlib import suppress
import os
from pathlib import Path
import sys
from time import perf_counter
from uuid import uuid4

from mcp import Client, StdioServerParameters

from . import deepgram as dg
from .speech_service import MAX_PCM, TOOL_DEADLINES


class SpeechError(RuntimeError):
    def __init__(self, role, step, code, request_id, elapsed_ms, http_status=None):
        super().__init__(code)
        self.role, self.step, self.code = role, step, code
        self.request_id, self.elapsed_ms = request_id, elapsed_ms
        self.http_status = http_status

    def fields(self, stage):
        return {"stage": stage, "service": self.role, "step": self.step, "error": self.code,
                "request_id": self.request_id, "elapsed_ms": self.elapsed_ms, "http_status": self.http_status}


class SpeechProcess:
    """One long-lived SDK connection. Its owner task opens and closes the stdio context."""

    def __init__(self, role, params):
        self.role, self.params = role, params
        self.task = self.client = None
        self.lock = asyncio.Lock()
        self.ready, self.stop = asyncio.Event(), asyncio.Event()

    async def _run(self):
        try:
            async with Client(self.params, mode="legacy", cache=None, read_timeout_seconds=8) as client:
                self.client = client
                self.ready.set()
                await self.stop.wait()
        except Exception:
            # The next health check or new operation may start a new child.
            pass
        finally:
            self.client = None
            self.ready.set()

    async def connect(self):
        async with self.lock:
            if self.task and self.stop.is_set():
                await self.task
            if not self.task or self.task.done():
                self.ready.clear()
                self.stop.clear()
                self.task = asyncio.create_task(self._run())
            await self.ready.wait()

    async def call(self, step, args=None, *, start=False):
        started = perf_counter()
        args = args or {}
        request_id = args.get("turn_id") or args.get("operation_id")
        if start:
            await self.connect()
        try:
            if self.client is None or self.stop.is_set():
                raise ConnectionError
            reply = await self.client.call_tool(step, args, read_timeout_seconds=TOOL_DEADLINES.get(step, 3) + 2)
        except Exception as error:
            self.stop.set()
            code = "mcp_timeout" if isinstance(error, TimeoutError) else "mcp_unavailable"
            raise SpeechError(self.role, step, code, request_id, dg.ms(started)) from None
        data = reply.structured_content
        if reply.is_error or not isinstance(data, dict):
            raise SpeechError(self.role, step, "mcp_tool_error", request_id, dg.ms(started))
        if error := data.get("speech_error"):
            raise SpeechError(self.role, step, error["code"], request_id, dg.ms(started), error["http_status"])
        return data

    async def cancel(self, operation_id):
        if self.client is not None and not self.stop.is_set():
            with suppress(SpeechError):
                await self.call("cancel", {"operation_id": operation_id})

    async def health(self):
        started = perf_counter()
        try:
            health = await self.call("speech_capabilities", start=True)
        except SpeechError as error:
            return {"state": "unavailable", "error": error.code}
        return {"state": "ready" if health["configured"] else "unconfigured", "active": health["active"],
                "sample_rate": health["sample_rate"], "check_ms": dg.ms(started)}

    async def close(self):
        if self.task:
            self.stop.set()
            await self.task


class SpeechPair:
    def __init__(self, *, parameters=None):
        if parameters is None:
            # Children inherit the host's import path: a Pi deployment may supply dependencies there.
            paths = [str(Path(__file__).resolve().parents[1]), *os.getenv("PYTHONPATH", "").split(os.pathsep)]
            env = {"PYTHONPATH": os.pathsep.join(dict.fromkeys(path for path in paths if path))}
            with suppress(ValueError, OSError):
                env["ME4_DEEPGRAM_API_KEY"] = dg.api_key()

            def parameters(role):
                return StdioServerParameters(command=sys.executable,
                                             args=["-B", "-m", "me4_voice.speech_service", role], env=env)

        self.asr = SpeechProcess("asr", parameters("asr"))
        self.tts = SpeechProcess("tts", parameters("tts"))

    async def lifecycle(self, app):
        try:
            yield
        finally:
            await asyncio.gather(self.asr.close(), self.tts.close())

    async def health(self):
        asr, tts = await asyncio.gather(self.asr.health(), self.tts.health())
        return {"asr": asr, "tts": tts}

    def transcriber(self, session_id, on_interim, keyterms):
        return Transcriber(self.asr, session_id, on_interim, keyterms)

    async def synthesize(self, text, trace):
        identity = trace["request_id"]
        args = {"session_id": trace["session_id"], "turn_id": identity, "text": text}
        try:
            started = perf_counter()
            await self.tts.call("tts_open", args, start=True)
            open_ms = dg.ms(started)
            sequence = 0
            while True:
                data = await self.tts.call("tts_next", {"operation_id": identity})
                if (data.get("operation_id") != identity or data.get("session_id") != trace["session_id"]
                        or (not data["done"] and data["sequence"] != sequence)):
                    raise SpeechError("tts", "tts_next", "mcp_invalid_sequence", identity, None)
                if data["done"]:
                    yield data["usage"] | {"mcp_tts_open_ms": open_ms}
                    break
                sequence += 1
                yield b64decode(data["pcm_b64"], validate=True)
        finally:
            await self.tts.cancel(identity)


class Transcriber:
    """One correlatable utterance. Capture and endpoint policy stay in the host."""

    def __init__(self, process, session_id, on_interim, keyterms):
        self.process, self.on_interim, self.keyterms = process, on_interim, list(keyterms)
        self.trace = {"session_id": session_id, "request_id": uuid4().hex}
        self.op = {"operation_id": self.trace["request_id"]}
        self.sequence, self.audio_bytes = 0, 0
        self.timings, self.errors, self.provider_usage = {}, [], None

    def check(self, data, step, started):
        if data.get("operation_id") != self.op["operation_id"] or data.get("session_id") != self.trace["session_id"]:
            raise SpeechError("asr", step, "mcp_identity_mismatch", self.trace["request_id"], dg.ms(started))

    async def start(self):
        started = perf_counter()
        args = {"session_id": self.trace["session_id"], "turn_id": self.op["operation_id"],
                "keyterms": self.keyterms}
        data = await self.process.call("asr_open", args, start=True)
        self.check(data, "asr_open", started)
        self.timings.update(data["timings"], mcp_asr_open_ms=dg.ms(started))
        self.provider_usage = {"request_id": data.get("provider_request_id")}

    async def usable(self):
        data = await self.process.call("asr_status", self.op)
        return data["usable"]

    async def send(self, pcm):
        for offset in range(0, len(pcm), MAX_PCM):
            block = pcm[offset:offset + MAX_PCM]
            args = self.op | {"sequence": self.sequence, "pcm_b64": b64encode(block).decode("ascii")}
            started = perf_counter()
            data = await self.process.call("asr_append", args)
            self.check(data, "asr_append", started)
            self.sequence += 1
            if data.get("next_sequence") != self.sequence:
                raise SpeechError("asr", "asr_append", "mcp_invalid_sequence", self.trace["request_id"], dg.ms(started))
            self.audio_bytes += len(block)
            accumulated = self.timings.get("mcp_asr_append_ms", 0) + dg.ms(started)
            self.timings["mcp_asr_append_ms"] = round(accumulated, 1)
            if data.get("partial") and self.on_interim:
                await self.on_interim(data["partial"])

    async def finish(self):
        started = perf_counter()
        data = await self.process.call("asr_finish", self.op)
        self.check(data, "asr_finish", started)
        self.timings.update(data["timings"], mcp_asr_finish_ms=dg.ms(started))
        self.timings.setdefault("stt_finalize_ms", dg.ms(started))
        self.errors, self.provider_usage = data["errors"], data["usage"]
        return data["text"]

    def usage(self):
        return self.provider_usage

    async def close(self):
        await self.process.cancel(self.op["operation_id"])
