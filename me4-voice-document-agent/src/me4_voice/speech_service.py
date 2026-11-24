"""Project-owned ASR and TTS MCP servers over private stdio."""

import argparse
import asyncio
from base64 import b64decode, b64encode
from binascii import Error as Base64Error
from contextlib import suppress
from dataclasses import dataclass
import re
from time import perf_counter
from typing import Any

import aiohttp
from mcp.server import MCPServer

from . import deepgram as dg

MAX_UTTERANCE_S = 30
MAX_PCM = 48_000  # divisible by two, bounded on both sides of stdio
MAX_OPERATIONS = 4
TOOL_DEADLINES = {"asr_open": 10, "asr_append": 5, "asr_finish": 10, "tts_next": 32}
ID = re.compile(r"[a-f0-9]{32}")


class SpeechFailure(RuntimeError):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


@dataclass
class Operation:
    session_id: str
    turn_id: str
    sequence: int = 0
    pcm_bytes: int = 0
    partial: str | None = None
    pending_pcm: bytes = b""
    transcriber: Any = None
    audio: Any = None
    task: asyncio.Task | None = None

    def identity(self):
        return {"session_id": self.session_id, "request_id": self.turn_id, "operation_id": self.turn_id}


class SpeechService:
    def __init__(self, role, session, key):
        self.role, self.session, self.key = role, session, key
        self.operations = {}

    @staticmethod
    def error(code, started, request_id=None, http_status=None):
        return {"speech_error": {"code": code, "elapsed_ms": dg.ms(started),
                                 "request_id": request_id if request_id and ID.fullmatch(request_id) else None,
                                 "http_status": http_status}}

    async def remove(self, op):
        if self.operations.get(op.turn_id) is not op:
            return False
        del self.operations[op.turn_id]
        if op.task and not op.task.done():
            op.task.cancel()
            await asyncio.gather(op.task, return_exceptions=True)
        if op.transcriber:
            with suppress(aiohttp.ClientError, OSError, RuntimeError, TimeoutError):
                await op.transcriber.close()
        if op.audio:
            await op.audio.aclose()
        return True

    async def execute(self, op, step, work, *, terminal=False):
        started = perf_counter()
        if op.task is not None:
            return self.error("operation_busy", started, op.turn_id)
        op.task = asyncio.create_task(work())
        try:
            async with asyncio.timeout(TOOL_DEADLINES[step]):
                result = await op.task
        except asyncio.CancelledError:
            if self.operations.get(op.turn_id) is not op:
                return self.error("cancelled", started, op.turn_id)
            await self.remove(op)
            raise
        except (TimeoutError, aiohttp.ClientError, OSError, ValueError, RuntimeError) as error:
            await self.remove(op)
            code = (error.code if isinstance(error, SpeechFailure) else
                    "provider_timeout" if isinstance(error, TimeoutError) else
                    "provider_http_error" if isinstance(error, aiohttp.ClientResponseError) else
                    "provider_unavailable" if isinstance(error, OSError) else "provider_error")
            status = error.status if isinstance(error, aiohttp.ClientResponseError) else None
            return self.error(code, started, op.turn_id, status)
        finally:
            op.task = None
        if self.operations.get(op.turn_id) is not op:
            return self.error("cancelled", started, op.turn_id)
        if terminal or result.get("done"):
            await self.remove(op)
        return op.identity() | result | {"elapsed_ms": dg.ms(started)}

    def new(self, session_id, turn_id):
        if not ID.fullmatch(session_id) or not ID.fullmatch(turn_id):
            raise SpeechFailure("invalid_identity")
        if not self.key:
            raise SpeechFailure("missing_credentials")
        if turn_id in self.operations or len(self.operations) >= MAX_OPERATIONS:
            raise SpeechFailure("operation_limit")
        op = self.operations[turn_id] = Operation(session_id, turn_id)
        return op

    async def speech_capabilities(self) -> dict[str, Any]:
        """Report local process health and audio format without calling inference."""
        return {"service": self.role, "configured": bool(self.key), "active": len(self.operations),
                "sample_rate": dg.STT_RATE if self.role == "asr" else dg.TTS_RATE, "format": "pcm16-mono"}

    async def cancel(self, operation_id: str) -> dict[str, Any]:
        """Cancel only this operation and close its provider stream."""
        op = self.operations.get(operation_id)
        return {"cancelled": await self.remove(op) if op else False}

    async def close(self):
        for op in list(self.operations.values()):
            await self.remove(op)

    async def asr_open(self, session_id: str, turn_id: str, keyterms: list[str]) -> dict[str, Any]:
        """Open a streaming ASR operation for 16 kHz PCM."""
        started = perf_counter()
        if len(keyterms) > 100 or any(not term or len(term) > 100 for term in keyterms):
            return self.error("invalid_keyterms", started, turn_id)
        try:
            op = self.new(session_id, turn_id)
        except SpeechFailure as error:
            return self.error(error.code, started, turn_id)

        async def interim(text):
            op.partial = text[:4000]

        async def open_stream():
            op.transcriber = dg.Transcriber(self.session, self.key, interim, keyterms)
            await op.transcriber.start()
            return {"timings": op.transcriber.timings, "provider_request_id": op.transcriber.request_id}

        return await self.execute(op, "asr_open", open_stream)

    async def asr_status(self, operation_id: str) -> dict[str, Any]:
        """Check whether a pre-opened ASR stream is available."""
        op = self.operations.get(operation_id)
        return {"usable": bool(op and op.task is None and op.transcriber and op.transcriber.usable)}

    async def asr_append(self, operation_id: str, sequence: int, pcm_b64: str) -> dict[str, Any]:
        """Append one ordered sample-aligned block and return the latest partial if available."""
        started = perf_counter()
        op = self.operations.get(operation_id)
        if op is None:
            return self.error("unknown_operation", started, operation_id)
        if sequence != op.sequence:
            return self.error("invalid_sequence", started, operation_id)
        try:
            pcm = b64decode(pcm_b64, validate=True) if len(pcm_b64) <= MAX_PCM * 4 // 3 else b""
        except (Base64Error, ValueError):
            pcm = b""
        if not pcm or len(pcm) % 2 or op.pcm_bytes + len(pcm) > MAX_UTTERANCE_S * dg.STT_RATE * 2:
            return self.error("invalid_audio", started, operation_id)

        async def append():
            await op.transcriber.send(pcm)
            op.sequence += 1
            op.pcm_bytes += len(pcm)
            partial, op.partial = op.partial, None
            return {"next_sequence": op.sequence, "partial": partial}

        return await self.execute(op, "asr_append", append)

    async def asr_finish(self, operation_id: str) -> dict[str, Any]:
        """Finalize transcription and release the provider connection."""
        op = self.operations.get(operation_id)
        if op is None:
            return self.error("unknown_operation", perf_counter(), operation_id)

        async def finish():
            if not op.pcm_bytes:
                return {"text": "", "final": True, "timings": {}, "usage": op.transcriber.usage(), "errors": []}
            text = await op.transcriber.finish()
            errors = [{"code": "provider_timeout" if e.get("type") == "finalize_timeout" else "provider_error"}
                      for e in op.transcriber.errors]
            if not text and errors:
                raise SpeechFailure(errors[0]["code"])
            return {"text": text, "final": True, "timings": op.transcriber.timings,
                    "usage": op.transcriber.usage(), "errors": errors}

        return await self.execute(op, "asr_finish", finish, terminal=True)

    async def tts_open(self, session_id: str, turn_id: str, text: str) -> dict[str, Any]:
        """Create a 24 kHz PCM synthesis operation. The first pull starts inference."""
        started = perf_counter()
        if not text.strip() or len(text) > 3000:
            return self.error("invalid_speech_text", started, turn_id)
        try:
            op = self.new(session_id, turn_id)
        except SpeechFailure as error:
            return self.error(error.code, started, turn_id)
        op.audio = dg.synthesize(self.session, self.key, text)
        return op.identity() | {"elapsed_ms": dg.ms(started)}

    async def tts_next(self, operation_id: str) -> dict[str, Any]:
        """Pull one ordered PCM block or the terminal provider usage record."""
        op = self.operations.get(operation_id)
        if op is None:
            return self.error("unknown_operation", perf_counter(), operation_id)

        async def pull():
            while len(op.pending_pcm) < 2:
                item = await anext(op.audio, None)
                if item is None or isinstance(item, dict):
                    if item is None or op.pending_pcm or not op.pcm_bytes:
                        raise SpeechFailure("incomplete_audio")
                    return {"done": True, "usage": item}
                op.pending_pcm += item
            size = min(MAX_PCM, len(op.pending_pcm) // 2 * 2)
            pcm, op.pending_pcm = op.pending_pcm[:size], op.pending_pcm[size:]
            op.pcm_bytes += size
            if op.pcm_bytes > dg.TTS_RATE * 2 * 180:
                raise SpeechFailure("audio_limit")
            sequence, op.sequence = op.sequence, op.sequence + 1
            return {"done": False, "sequence": sequence, "pcm_b64": b64encode(pcm).decode("ascii")}

        return await self.execute(op, "tts_next", pull)


def make_server(service):
    server = MCPServer(f"swift-me4-{service.role}", log_level="WARNING")
    tools = ("asr_open", "asr_status", "asr_append", "asr_finish") if service.role == "asr" else ("tts_open", "tts_next")
    for name in (*tools, "cancel", "speech_capabilities"):
        server.tool(name=name, structured_output=True)(getattr(service, name))
    return server


async def serve(role):
    try:
        key = dg.api_key()
    except (OSError, ValueError):
        key = None
    async with aiohttp.ClientSession() as session:
        service = SpeechService(role, session, key)
        try:
            await make_server(service).run_stdio_async()
        finally:
            await service.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("role", choices=("asr", "tts"))
    asyncio.run(serve(parser.parse_args().role))


if __name__ == "__main__":
    main()
