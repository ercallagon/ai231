"""Hands-free Pi conversation on Pipecat: the only hands-free host.

Pipecat owns the conversation's streams: audio, interim and final transcription frames, the reply as an LLM
response (start, text, end) that the TTS service speaks unit by unit in one turn context, interruption (which drops
queued reply audio and cancels in-flight synthesis and playback), and the processor tasks and queues. Swift supplies
what Pipecat does not have: the local wake and voice gate (wake.WakeVad, unchanged), its own speech MCP servers as
Pipecat STT and TTS services, its turn policy (VoiceApp.turn: session controls, the routed agent turn, the dashboard
events and the log) and one pw-play speaker per reply.

    Mic → WakeGate → McpStt → SwiftTurn → McpTts → Playback

A direct, uncited answer streams from the router: each sentence plays as soon as it is complete and passes
agent.speakable; the first that doesn't (a figure the user didn't say, an action claim) holds the rest until the
whole reply is checked. Cited and agent answers are verified first and then spoken as one unit, as before.

An interruption starts at the gate (a barge-in) and runs downstream: STT keeps the stream the user is speaking into,
the agent turn is cancelled (its question stays context, the unheard reply is dropped), synthesis stops and the
speaker is silenced. Capture never waits on MCP: audio is queued to the turn's stream, which was opened ahead.
"""

import asyncio
from contextlib import aclosing
from dataclasses import dataclass
import sys
from time import perf_counter, time
from uuid import uuid4

import aiohttp
from loguru import logger
from pipecat.frames.frames import (InputAudioRawFrame, InterimTranscriptionFrame, InterruptionFrame,
                                   LLMFullResponseEndFrame, LLMFullResponseStartFrame, LLMTextFrame, StartFrame,
                                   DataFrame, SystemFrame, TranscriptionFrame, TTSAudioRawFrame, VADUserStartedSpeakingFrame,
                                   VADUserStoppedSpeakingFrame)
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.services.settings import STTSettings, TTSSettings
from pipecat.services.stt_service import STTService
from pipecat.services.tts_service import TextAggregationMode, TTSService
from pipecat.transports.base_input import BaseInputTransport
from pipecat.transports.base_transport import TransportParams
from pipecat.utils.string import match_endofsentence
from pipecat.workers.runner import WorkerRunner

from . import agent, deepgram as dg, pi_ptt, wake as wake_policy
from .speech import SpeechError

logger.remove()
logger.add(sys.stderr, level="WARNING")  # Pipecat's DEBUG and INFO logs carry transcripts and spoken text

UP, DOWN = FrameDirection.UPSTREAM, FrameDirection.DOWNSTREAM


@dataclass
class Wake(SystemFrame):
    """A session began: open the next turn's stream ahead."""


@dataclass
class Reset(SystemFrame):
    """The session is over (idle, speech timeout, goodbye): hold no provider stream."""


@dataclass
class TurnDone(SystemFrame):
    """Upstream: the reply finished or failed; the gate listens again (or waits for the wake)."""
    control: str | None = None


@dataclass
class OpenSpeaker(SystemFrame):
    pass


@dataclass
class CloseSpeaker(SystemFrame):
    pass


@dataclass
class Played(SystemFrame):
    """Upstream: the reply's audio drained (or there was none)."""
    first_audio: float | None = None
    drained: float | None = None
    acknowledged: float | None = None
    held: float = 0.0


ACKNOWLEDGEMENTS = {"web": "Let me check that.", "combined": "Let me check that.",
                    "documents": "Let me look through the documents.",
                    "agent": "Let me work on that.", "task": "Let me work on that."}
ACK_AFTER_S, ACK_GRACE_S = .65, .15  # after the endpoint (ME3's delay), and after slow work starts
WAKE_CUE = pi_ptt.cue_pcm((440, 550), duration=.07)


@dataclass
class WakeCue(DataFrame):
    """Local wake acknowledgement, carried through the interruptible playback queue."""
    audio: bytes = WAKE_CUE


@dataclass
class Acknowledgement(DataFrame):
    """Downstream: a cached spoken phrase while slow work runs. A DataFrame, so an interruption drops it."""
    audio: bytes = b""


class Session:
    """What the processors share for one armed capture."""

    def __init__(self, app, ws, stop, devices, session_id):
        self.app, self.ws, self.stop, self.devices, self.session_id = app, ws, stop, devices, session_id
        self.detector, self.active_trace = app.wake, None
        self.quiet = False

    async def event(self, state, *, reason=None, sample=None, trace=None):
        self.app.wake_state = state
        payload = {"type": "pi_handsfree", "state": state, "reason": reason, "sample": sample,
                   "session_id": self.session_id, **(trace or {})}
        self.app.log({"at": time(), **payload})
        if not self.ws.closed:
            await self.ws.send_json(payload)


class Mic(BaseInputTransport):
    async def start(self, frame):
        await super().start(frame)
        await self.set_transport_ready(frame)


class WakeGate(FrameProcessor):
    """wake.WakeVad as a Pipecat processor: turn starts and ends, wakes, barge-ins and session timeouts."""

    def __init__(self, session, playback):
        super().__init__()
        self.s, self.playback, self.listening, self.started = session, playback, False, asyncio.Event()

    async def process_frame(self, frame, direction):
        await super().process_frame(frame, direction)
        if isinstance(frame, InputAudioRawFrame) and direction == DOWN:
            if self.s.quiet:
                return
            for kind, sample, segment in self.s.detector.feed(frame.audio):
                await self.gate(kind, sample, segment)
        elif isinstance(frame, TurnDone):
            await self.turn_done(frame.control)
        else:
            if isinstance(frame, StartFrame):
                self.started.set()
            await self.push_frame(frame, direction)

    async def gate(self, kind, sample, segment):
        s = self.s
        if kind == "audio":
            if self.listening:
                await self.push_frame(InputAudioRawFrame(segment, 16000, 1))
        elif kind == "speech_start":
            if not s.stop.is_set():
                self.listening = True
                await self.push_frame(VADUserStartedSpeakingFrame(timestamp=time()))
                await self.push_frame(InputAudioRawFrame(segment, 16000, 1))
                await s.event("speech", reason="speech_started", sample=sample)
        elif kind == "wake":
            s.session_id = uuid4().hex
            await self.push_frame(Wake())  # an immediate command streams into the queue while this opens
            await self.push_frame(WakeCue())
            await s.event("speech", reason="wake_detected", sample=sample)
        elif kind == "barge_in":
            await self.barge_in(sample)
        elif kind in {"idle_timeout", "speech_timeout"}:
            self.listening = False
            await self.push_frame(Reset())
            await s.event("wake", reason=kind, sample=sample)
        elif not s.stop.is_set() and self.listening:  # the VAD endpoint
            self.listening = False
            stopped = VADUserStoppedSpeakingFrame(timestamp=time())
            stopped.metadata["sample"] = sample
            await self.push_frame(stopped)

    async def barge_in(self, sample):
        """Silence and fence the speaker first (Pipecat's interruption reaches it only after the TTS service has
        cancelled its synthesis, about 9 ms on x86), then interrupt the pipeline: queued audio is dropped and the
        reply and its synthesis are cancelled."""
        started, trace = perf_counter(), self.s.active_trace or {}
        had_speaker = await self.playback.silence()
        speaker_stop_ms = dg.ms(started) if had_speaker else None
        await self.broadcast_interruption()
        await self.s.event("speech", reason="barge_in", sample=sample, trace={
            "interrupted_request_id": trace.get("request_id"), "speaker_stop_ms": speaker_stop_ms})

    async def turn_done(self, control):
        if self.s.stop.is_set():
            return
        if control == "end":
            self.s.detector.seek_wake()
            await self.push_frame(Reset())
            await self.s.event("wake", reason="session_ended")
        else:
            self.s.detector.resume()
            await self.s.event("speech", reason="turn_finished")


class McpStt(STTService):
    """Swift's ASR MCP server as a Pipecat streaming STT service. Each turn streams into a stream opened ahead (at
    the wake and after each endpoint); an interruption never closes the stream the user is speaking into."""

    def __init__(self, session):
        super().__init__(audio_passthrough=False, sample_rate=16000, ttfs_p99_latency=1.0,
                         settings=STTSettings(model=None, language=None))
        self.s, self.warm, self.listening, self.finals, self.pending = session, None, None, set(), set()

    async def run_stt(self, audio):
        if self.listening is not None:
            self.listening[0].put_nowait(audio)
        yield None

    async def process_frame(self, frame, direction):
        if isinstance(frame, Wake):
            return self.prewarm()
        if isinstance(frame, Reset):
            if self.listening is not None:
                self.discard(self.listening[1])
                self.listening = None
            return self.drop_warm()
        if isinstance(frame, VADUserStartedSpeakingFrame):
            self.begin()
        elif isinstance(frame, VADUserStoppedSpeakingFrame) and self.listening is not None:
            self.endpoint(frame.metadata.get("sample"))
        elif isinstance(frame, InterruptionFrame):
            for task in self.finals:  # the interrupted turn's finalize: it can no longer become a reply
                task.cancel()
        await super().process_frame(frame, direction)

    def opened(self):
        async def start():
            async def interim(text):  # the provider's live hypothesis, as a Pipecat frame
                await self.push_frame(InterimTranscriptionFrame(text, self.s.session_id, str(time()), result=stream))

            stream = self.s.app.speech.transcriber(self.s.session_id, interim, self.s.app.keyterms)
            try:
                await stream.start()
            except BaseException:
                await asyncio.shield(stream.close())
                raise
            return stream
        return start()

    def prewarm(self):
        self.drop_warm()
        self.warm = asyncio.create_task(self.opened())

    def drop_warm(self):
        if self.warm is not None:
            self.discard(self.warm)
        self.warm = None

    def discard(self, task):
        """Cancel a feeder or open and close whatever stream it holds, without waiting."""
        async def closed():
            task.cancel()
            result, = await asyncio.gather(task, return_exceptions=True)
            if hasattr(result, "close"):
                await result.close()
        self.pending.add(closing := asyncio.ensure_future(closed()))
        closing.add_done_callback(self.pending.discard)

    async def take(self, opening, session_id):
        """This turn's stream: the pre-opened one when it is still usable, otherwise a new one."""
        stream = None
        if opening is not None:
            try:
                stream = await opening
                if stream.trace["session_id"] != session_id or not await stream.usable():
                    await stream.close()
                    stream = None
            except SpeechError:
                stream = None
        return stream or await self.opened()

    def begin(self):
        if self.listening is not None:
            self.discard(self.listening[1])
        queue, (opening, self.warm) = asyncio.Queue(), (self.warm, None)  # claimed: a prewarm must not discard it

        async def feed(session_id):
            stream = await self.take(opening, session_id)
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

        self.listening = (queue, asyncio.create_task(feed(self.s.session_id)))

    def endpoint(self, sample):
        (queue, feeder), self.listening, self.s.active_trace = self.listening, None, None
        queue.put_nowait(None)
        stopped = perf_counter()
        self.prewarm()  # ready before a follow-up or a barge-in
        self.finals.add(task := asyncio.create_task(self.finalize(feeder, sample, stopped)))
        task.add_done_callback(self.finals.discard)

    async def finalize(self, feeder, sample, stopped):
        s = self.s
        try:
            transcriber = await feeder  # the streamed turn, all of its audio sent
        except asyncio.CancelledError:
            self.discard(feeder)
            raise
        except SpeechError as error:
            await s.app.speech_error(s.ws, error, {"session_id": s.session_id})
            return await self.push_frame(TurnDone(), UP)
        s.active_trace = transcriber.trace
        try:
            text = await transcriber.finish()
        except BaseException as error:
            await asyncio.shield(transcriber.close())
            if not isinstance(error, SpeechError):
                raise
            await s.app.speech_error(s.ws, error, transcriber.trace)
            return await self.push_frame(TurnDone(), UP)
        if wake_policy.is_wake_only_transcript(text):
            # A repeated wake phrase inside the already-open session is not a new question.
            await transcriber.close()
            s.active_trace = None
            await s.event("speech", reason="wake_phrase_ignored", sample=sample, trace=transcriber.trace)
            return await self.push_frame(TurnDone(), UP)
        await s.event("answering", reason="vad_endpoint", sample=sample, trace=transcriber.trace)
        transcriber.endpoint_at = stopped
        await self.push_frame(TranscriptionFrame(text, s.session_id, str(time()), result=transcriber, finalized=True))

    async def cleanup(self):
        for task in (self.warm, self.listening and self.listening[1], *self.finals):
            if task:
                self.discard(task)
        await asyncio.gather(*self.pending, return_exceptions=True)
        await super().cleanup()


class SpeakGate:
    """A streamed direct answer, released sentence by sentence (Pipecat's sentence matcher, with one following
    character as lookahead, or the answer's end) while each sentence passes agent.speakable. The first that doesn't
    closes the gate."""

    def __init__(self, question):
        self.question, self.pending, self.released, self.open = question, "", [], True

    def feed(self, text, closed=False):
        self.pending += text
        out = []
        while self.open and self.pending.strip():
            end = match_endofsentence(self.pending)
            if not (end and self.pending[end:].strip()):  # no sentence yet with text after it
                if not closed:
                    break
                end = len(self.pending)  # the answer has ended: what is left is its last sentence
            sentence = self.pending[:end].strip()
            if not agent.speakable(sentence, self.question):
                self.open = False
                break
            self.released.append(sentence)
            self.pending = self.pending[end:]
            out.append(sentence)
        return out

    def rest(self, final):
        """What remains to say of the checked reply, and whether it still began with what was spoken."""
        said, words = " ".join(" ".join(self.released).split()), " ".join(final.split())
        if not said:
            return final, True
        if words.startswith(said):
            return words[len(said):].strip(), True
        return final, False  # the checked reply changed (an action claim, an invalid reply): say it in full


class Reply:
    """One answer's output: its streamed text (from the agent thread), gate and playback."""

    def __init__(self, question):
        self.gate, self.texts, self.started = SpeakGate(question), asyncio.Queue(), False
        self.loop, self.played, self.consumer = asyncio.get_running_loop(), asyncio.Future(), None
        self.slow, self.slow_route, self.ready = asyncio.Event(), None, False

    def on_route(self, route):
        """agent.turn's on_route (slow work is starting), called from the agent's worker thread; the first wins."""
        def announced():
            self.slow_route = self.slow_route or route
            self.slow.set()
        try:
            self.loop.call_soon_threadsafe(announced)
        except RuntimeError:
            pass

    def on_text(self, text, closed=False):
        """agent.turn's on_text, called from the agent's worker thread."""
        try:
            self.loop.call_soon_threadsafe(self.texts.put_nowait, (text, closed))
        except RuntimeError:  # the loop is gone: nothing can play
            pass


class SwiftTurn(FrameProcessor):
    """The harness processor: a final transcript becomes one Swift turn whose reply is a Pipecat LLM response; an
    interruption cancels it."""

    def __init__(self, session, tts):
        super().__init__()
        self.s, self.tts, self.active, self.interrupted, self.reply = session, tts, None, None, None

    async def process_frame(self, frame, direction):
        await super().process_frame(frame, direction)
        if isinstance(frame, InterimTranscriptionFrame):
            if not self.s.ws.closed:
                await self.s.ws.send_json({"type": "interim", "text": frame.text, **frame.result.trace})
            return
        if isinstance(frame, TranscriptionFrame) and frame.result is not None:
            self.active = asyncio.create_task(self.answer(frame.text, frame.result, self.interrupted))
            return
        if isinstance(frame, InterruptionFrame) and self.active is not None and not self.active.done():
            self.active.cancel()  # the old reply can no longer speak, resume the gate, or become context
            self.interrupted = self.active
        elif isinstance(frame, Played):
            if self.reply is not None and not self.reply.played.done():
                self.reply.played.set_result(frame)
            return
        await self.push_frame(frame, direction)

    async def answer(self, text, transcriber, superseded):
        s, app, context = self.s, self.s.app, {}
        if superseded is not None:  # never overlap an interrupted reply's cleanup with the next turn
            await asyncio.gather(superseded, return_exceptions=True)
        self.reply = reply = Reply(text)
        self.tts.reply = {"trace": transcriber.trace, "usage": None, "error": None}
        reply.consumer = asyncio.create_task(self.stream(reply))
        cue = asyncio.create_task(self.acknowledge(reply, transcriber.endpoint_at))
        try:
            await self.push_frame(OpenSpeaker())
            await s.ws.send_json({"type": "pi_answering", **transcriber.trace})
            async with asyncio.timeout(120):
                await app.turn(s.ws, transcriber, stop=transcriber.endpoint_at, conversation=s.session_id,
                               handsfree=True, context=context, transcript=text, speak=self.speak,
                               on_text=reply.on_text, on_route=reply.on_route)
        except asyncio.CancelledError:
            # ME3 keeps the user's finalized question as context; the interrupted reply is dropped.
            app.conversations.interrupted(s.session_id, transcriber.trace["request_id"], context.get("question"))
            raise
        except SpeechError as error:
            await app.speech_error(s.ws, error, transcriber.trace)
        except (OSError, RuntimeError, TimeoutError) as error:
            failure = {"stage": "handsfree_turn", "error": type(error).__name__, **transcriber.trace}
            app.log({"at": time(), "errors": [failure]})
            if not s.ws.closed:
                await s.ws.send_json({"type": "error", **failure})
        finally:
            cue.cancel()
            reply.consumer.cancel()
            closing = asyncio.ensure_future(transcriber.close())  # the ASR operation closes even when cancelled
            try:
                await asyncio.shield(closing)
            except asyncio.CancelledError:
                await closing
                raise
        await self.push_frame(CloseSpeaker())
        await self.push_frame(TurnDone(context.get("control")), UP)

    async def acknowledge(self, reply, endpoint):
        """Say a short cached phrase when slow work is still running (ME3's research_operation_with_ack: the work
        starts first, and the phrase is dropped if it finished). The audio is synthesized at start, so it costs no
        round trip (live TTS made the 2026-11-26 version p50 2.95 s) and never uses the answer's TTS queue."""
        try:
            async with asyncio.timeout(max(ACK_GRACE_S, endpoint + 1.5 - perf_counter())):
                await reply.slow.wait()
        except TimeoutError:
            pass
        await asyncio.sleep(max(ACK_GRACE_S, endpoint + ACK_AFTER_S - perf_counter()))
        if reply.started or reply.ready:
            return
        if audio := self.s.app.acknowledgements.get(ACKNOWLEDGEMENTS.get(reply.slow_route, ACKNOWLEDGEMENTS["agent"])):
            await self.push_frame(Acknowledgement(audio=audio))
        else:
            self.s.app.prepare_acknowledgements()  # not cached yet (offline at start): ready for a later turn

    async def stream(self, reply):
        while (item := await reply.texts.get()) is not None:
            for sentence in reply.gate.feed(*item):
                await self.say(reply, sentence)

    async def say(self, reply, text):
        if not reply.started:
            reply.started = True
            await self.push_frame(LLMFullResponseStartFrame())
        await self.push_frame(LLMTextFrame(text + " "))

    async def speak(self, text, trace, timings, stop):
        """VoiceApp.turn's speech output for the checked reply: says what the stream hasn't, ends the response and
        waits for playback; returns (usage, error)."""
        reply = self.reply
        reply.ready = True
        reply.texts.put_nowait(None)
        await reply.consumer  # every streamed sentence already released is queued ahead of the rest
        rest, continued = reply.gate.rest(text)
        timings["streamed_sentences"] = len(reply.gate.released)
        if not continued:
            timings["stream_superseded"] = True
        if rest:
            await self.say(reply, rest)
        if reply.started:
            await self.push_frame(LLMFullResponseEndFrame())
            played = await reply.played
            if played.acknowledged is not None:
                timings["acknowledgement_ms"] = round((played.acknowledged - stop) * 1000, 1)
                timings["answer_held_ms"] = round(played.held * 1000, 1)  # waited for the phrase to end
            if played.first_audio is not None:
                timings["first_audio_sent_ms"] = round((played.first_audio - stop) * 1000, 1)
                timings["playback_drain_ms"] = round((played.drained - stop) * 1000, 1)
        return self.tts.reply["usage"], self.tts.reply["error"]

    async def cleanup(self):
        for task in (self.active, self.interrupted):
            if task:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        await super().cleanup()


class McpTts(TTSService):
    """Swift's TTS MCP server as a Pipecat TTS service. Each text frame is one synthesis (the turn processor
    decides the units: a streamed sentence, or a checked reply whole); a reply's units share one turn context."""

    def __init__(self, session):
        super().__init__(sample_rate=24000, push_text_frames=False, push_start_frame=True, push_stop_frames=True,
                         text_aggregation_mode=TextAggregationMode.TOKEN,
                         settings=TTSSettings(model=None, voice=None, language=None))
        self.s, self.reply = session, None

    async def run_tts(self, text, context_id):
        reply = self.reply
        try:
            async with aclosing(self.s.app.speech.synthesize(text, reply["trace"])) as audio:
                async for item in audio:
                    if isinstance(item, dict):
                        first = reply["usage"]
                        reply["usage"] = item if first is None else first | {
                            "characters": first.get("characters", 0) + item.get("characters", 0),
                            "units": first.get("units", 1) + 1}
                        continue
                    yield TTSAudioRawFrame(item, 24000, 1, context_id=context_id)
        except SpeechError as error:
            reply["error"] = reply["error"] or error.fields("tts")
        except (aiohttp.ClientError, TimeoutError, OSError, RuntimeError) as error:
            reply["error"] = reply["error"] or {"stage": "playback", "error": type(error).__name__}


class Playback(FrameProcessor):
    """One pw-play speaker per reply (opened while Swift thinks, so the first audio never waits for it)."""

    def __init__(self, session):
        super().__init__()
        self.s, self.speaker, self.first, self.fenced = session, None, None, False
        self.ack_speaker, self.ack, self.acknowledged, self.held = None, None, None, 0.0

    async def process_frame(self, frame, direction):
        await super().process_frame(frame, direction)  # an interruption has already dropped queued audio
        if isinstance(frame, OpenSpeaker):
            await self.close()
            self.speaker, self.fenced = await pi_ptt.Speaker(self.s.devices[1]).__aenter__(), False
        elif isinstance(frame, WakeCue):
            if self.speaker is None:
                await self.local_cue(frame.audio, quiet=not self.s.app.duplex)
        elif isinstance(frame, Acknowledgement):
            if self.speaker is not None and not self.fenced and self.first is None and self.ack is None:
                self.ack_speaker = pi_ptt.Speaker(self.s.devices[1])
                self.ack = asyncio.create_task(self.play_acknowledgement(self.ack_speaker, frame.audio))
        elif isinstance(frame, TTSAudioRawFrame):
            if self.first is None:
                await self.after_acknowledgement()
            if self.speaker is not None and not self.fenced:
                self.first = self.first or perf_counter()
                await self.speaker.write(frame.audio)
        elif isinstance(frame, LLMFullResponseEndFrame):
            await self.after_acknowledgement()
            # The reply's end, which the TTS service queues behind all of its audio. (Its stop frame is not the
            # end: it also follows 3 s without audio, as while a held sentence waits for the model.)
            if self.speaker is not None and self.first is not None:
                await self.speaker.finish()
            await self.push_frame(Played(self.first, perf_counter(), self.acknowledged, self.held), UP)
            self.first, self.acknowledged, self.held = None, None, 0.0
        elif isinstance(frame, CloseSpeaker):
            await self.close()
        elif isinstance(frame, InterruptionFrame):
            await self.close()
        else:
            await self.push_frame(frame, direction)

    async def play_acknowledgement(self, speaker, audio):
        """Its own player, drained and closed: the answer's player never sits open and empty while work runs."""
        try:
            async with asyncio.timeout(4):
                async with speaker:
                    self.acknowledged = perf_counter()
                    await speaker.write(audio)
                    await speaker.finish()
        except (OSError, TimeoutError) as error:
            if not self.fenced:
                self.s.app.log({"at": time(), "errors": [{"stage": "acknowledgement", "error": type(error).__name__}]})

    async def after_acknowledgement(self):
        """Speech never overlaps: the answer starts when the phrase ends (it is ready and queued meanwhile)."""
        if self.ack is not None and not self.ack.done():
            waiting = perf_counter()
            await asyncio.gather(self.ack, return_exceptions=True)
            self.held += perf_counter() - waiting

    async def local_cue(self, audio, *, quiet):
        self.s.quiet = quiet
        self.fenced = False
        try:
            async with asyncio.timeout(3):
                self.speaker = await pi_ptt.Speaker(self.s.devices[1]).__aenter__()
                await self.speaker.write(audio)
                await self.speaker.finish()
        except (OSError, TimeoutError) as error:
            if not self.fenced:
                self.s.app.log({"at": time(), "errors": [{"stage": "local_cue", "error": type(error).__name__}]})
        finally:
            try:
                await self.close()
                if quiet:
                    await asyncio.sleep(.12)
            finally:
                self.s.quiet = False

    async def idle_alert(self, audio):
        # A hands-free session stays in "speech" while it waits for follow-up turns.  That
        # is still idle for alerts; only defer during an actual utterance/answer or output.
        detector = self.s.detector
        if (self.s.stop.is_set() or detector.state == "answering"
                or (detector.state == "speech" and detector.turn is not None)
                or self.speaker is not None or self.ack_speaker is not None):
            return False
        await self.local_cue(audio, quiet=True)
        return True

    async def silence(self):
        """A barge-in: stop the speaker now and write nothing more until the next reply opens one."""
        self.fenced = True
        if self.ack_speaker is not None:
            await self.ack_speaker.stop()
        if self.speaker is None:
            return False
        await self.speaker.stop()
        return True

    async def close(self):
        speaker, self.speaker, self.first = self.speaker, None, None
        ack, ack_speaker, self.ack, self.ack_speaker = self.ack, self.ack_speaker, None, None
        self.acknowledged, self.held = None, 0.0
        if ack_speaker is not None:
            await ack_speaker.stop()
            ack.cancel()
            await asyncio.gather(ack, return_exceptions=True)
        if speaker is not None:
            await speaker.__aexit__(None, None, None)

    async def cleanup(self):
        await self.close()
        await super().cleanup()


async def handsfree(app, ws, stop, devices, session_id):
    """Own the capture once while the local gate admits successive turns (VoiceApp.pi_handsfree delegates here)."""
    s = Session(app, ws, stop, devices, session_id)
    s.detector.reset()
    playback, tts = Playback(s), McpTts(s)
    mic, gate = Mic(TransportParams(audio_in_enabled=True, audio_in_sample_rate=16000)), WakeGate(s, playback)
    worker = PipelineWorker(Pipeline([mic, gate, McpStt(s), SwiftTurn(s, tts), tts, playback]),
                            params=PipelineParams(audio_in_sample_rate=16000, audio_out_sample_rate=24000),
                            idle_timeout_secs=None, enable_rtvi=False, enable_tracing=False,
                            enable_turn_tracking=False)
    runner = WorkerRunner(handle_sigint=False)
    await runner.add_workers(worker)
    running = asyncio.create_task(runner.run())
    try:
        await asyncio.wait_for(gate.started.wait(), 10)

        app.handsfree_playback = playback

        async def on_pcm(pcm):
            if not s.quiet:
                await mic.push_audio_frame(InputAudioRawFrame(pcm, 16000, 1))

        await pi_ptt.capture(on_pcm, stop.wait, devices[0], lambda: s.event("wake", reason="armed"), continuous=True)
    except (OSError, RuntimeError, TimeoutError) as error:
        failure = {"stage": "handsfree_capture", "error": type(error).__name__, "session_id": s.session_id}
        app.log({"at": time(), "errors": [failure]})
        if not ws.closed:
            await ws.send_json({"type": "error", **failure})
    finally:
        app.handsfree_playback = None
        await worker.cancel()
        await asyncio.gather(running, return_exceptions=True)
        s.detector.reset()
        app.pi_owner = app.pi_mode = None
        await s.event("idle", reason="capture_released")
