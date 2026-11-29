"""Focused checks of the Pipecat hands-free host's own pieces (the full behaviour runs in test_speech_mcp, which
drives the same host). Offline doubles only."""

import asyncio
import importlib.util
import json
import time
from time import perf_counter
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from tests.test_agent_turn import streamed
from tests import test_speech_mcp as speech_mcp

PIPECAT = importlib.util.find_spec("pipecat") is not None


class Sink:
    def __init__(self, *_):
        self.played, self.stale, self.stopped = bytearray(), bytearray(), False

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        self.stopped = True

    async def write(self, pcm):
        (self.stale if self.stopped else self.played).extend(pcm)

    async def finish(self):
        pass

    async def stop(self):
        self.stopped = True


@unittest.skipUnless(PIPECAT, "Pipecat is not installed in this environment")
class PlaybackTests(unittest.IsolatedAsyncioTestCase):
    async def test_cancelled_pipe_errors_are_ignored_and_live_failures_surface(self):
        from me4_voice.pi_ptt import Speaker

        for stopped in (True, False):
            speaker = Speaker("fixture")
            entered, release = asyncio.Event(), asyncio.Event()

            async def drain():
                entered.set()
                await release.wait()
                raise BrokenPipeError()

            speaker.player = SimpleNamespace(stdin=SimpleNamespace(write=lambda _: None, drain=drain))
            writing = asyncio.create_task(speaker.write(b"pcm"))
            await entered.wait()
            speaker.stopped = stopped
            release.set()
            if stopped:
                await writing
                await speaker.finish()
                self.assertEqual(speaker.count, 0)
            else:
                with self.assertRaises(BrokenPipeError):
                    await writing

    async def test_schedule_alerts_play_idle_or_open_session_but_defer_during_speech(self):
        from me4_voice import voice_pipeline as vp

        session = SimpleNamespace(devices=("mic", "speaker"), stop=asyncio.Event(), quiet=False,
                                  detector=SimpleNamespace(state="speech", turn=None),
                                  app=SimpleNamespace(duplex=True))
        playback = vp.Playback(session)
        for state in ("wake", "speech"):
            session.detector.state = state
            session.detector.turn = None
            alert = Sink()
            with patch.object(vp.pi_ptt, "Speaker", return_value=alert):
                self.assertTrue(await playback.idle_alert(vp.pi_ptt.SCHEDULE_CUES["timer"]))
            self.assertEqual(bytes(alert.played), vp.pi_ptt.SCHEDULE_CUES["timer"])
            self.assertTrue(alert.stopped)
            self.assertIsNone(playback.speaker)
            self.assertFalse(session.quiet)

        # Keep a due cue queued while a user utterance or an answer is in progress.
        for state, turn in (("speech", b"utterance"), ("answering", None)):
            session.detector.state, session.detector.turn = state, turn
            self.assertFalse(await playback.idle_alert(vp.pi_ptt.SCHEDULE_CUES["alarm"]))

        session.detector.state, session.detector.turn = "speech", None
        playback.speaker = Sink()  # an answer's player is open, even before its first audio frame
        self.assertFalse(await playback.idle_alert(vp.pi_ptt.SCHEDULE_CUES["alarm"]))
        playback.speaker = None
        playback.ack_speaker = Sink()
        self.assertFalse(await playback.idle_alert(vp.pi_ptt.SCHEDULE_CUES["alarm"]))
        playback.ack_speaker = None
        session.stop.set()
        self.assertFalse(await playback.idle_alert(vp.pi_ptt.SCHEDULE_CUES["alarm"]))

    async def test_a_barge_in_fences_the_speaker_before_the_interruption_arrives(self):
        from pipecat.frames.frames import TTSAudioRawFrame

        from me4_voice import voice_pipeline as vp

        playback = vp.Playback(SimpleNamespace(devices=("mic", "speaker")))
        with patch.object(vp.pi_ptt, "Speaker", Sink), \
                patch.object(vp.FrameProcessor, "process_frame", lambda *args: _none()), \
                patch.object(vp.Playback, "push_frame", lambda *args: _none()):
            await playback.process_frame(vp.OpenSpeaker(), vp.DOWN)
            sink = playback.speaker
            await playback.process_frame(TTSAudioRawFrame(b"\x01" * 960, 24000, 1), vp.DOWN)
            self.assertTrue(await playback.silence())
            # Audio already in flight when the user barged in, before the interruption reaches playback.
            await playback.process_frame(TTSAudioRawFrame(b"\x02" * 960, 24000, 1), vp.DOWN)
            self.assertEqual((bytes(sink.played), bytes(sink.stale), sink.stopped), (b"\x01" * 960, b"", True))
            await playback.process_frame(vp.OpenSpeaker(), vp.DOWN)  # the next reply plays again
            await playback.process_frame(TTSAudioRawFrame(b"\x03" * 960, 24000, 1), vp.DOWN)
            self.assertEqual(bytes(playback.speaker.played), b"\x03" * 960)
        self.assertFalse(await vp.Playback(SimpleNamespace(devices=())).silence(), "nothing to silence")

    async def test_wake_only_transcript_is_ignored_but_prefixed_question_is_preserved(self):
        from me4_voice import voice_pipeline as vp, wake

        for text, expected_frame in (("Hey Swift!", vp.TurnDone),
                                     ("Hey Swift, what is the answer?", vp.TranscriptionFrame)):
            events, frames = [], []

            async def event(state, **fields):
                events.append((state, fields))

            session = SimpleNamespace(active_trace=None, session_id="test-session", event=event,
                                      app=SimpleNamespace())
            processor = vp.McpStt(session)
            transcriber = SimpleNamespace(trace={"request_id": "test"}, finish=AsyncMock(return_value=text),
                                          close=AsyncMock())
            feeder = asyncio.get_running_loop().create_future()
            feeder.set_result(transcriber)
            with patch.object(processor, "push_frame", AsyncMock(side_effect=lambda frame, *args:
                                                                  frames.append(frame))):
                await processor.finalize(feeder, sample=1, stopped=perf_counter())
            self.assertEqual(len(frames), 1)
            self.assertIsInstance(frames[0], expected_frame)
            self.assertEqual(transcriber.close.await_count, 1 if expected_frame is vp.TurnDone else 0)
            if expected_frame is vp.TurnDone:
                self.assertEqual(events, [("speech", {"reason": "wake_phrase_ignored", "sample": 1,
                                                       "trace": {"request_id": "test"}})])
            else:
                self.assertEqual(wake.strip_wake_prefix(frames[0].text), "what is the answer?")


async def _none():
    return None


def router(answers, seen):
    """A router double: a direct answer (or a task) for each scripted question; it records what it was sent."""
    from tests.test_agent_turn import completion

    def model(_, content, name, __):
        body = json.loads(content)
        seen.append(body)
        answer = answers[body["question"]]
        if isinstance(answer, dict):
            return completion({"route": "task", "answer": "", "document_query": "", "web_clause": 0,
                               "task_publish": False, "task_edit": False} | answer), 0
        # The live schema's field order: the route, then the answer, then the rest.
        return completion({"route": "direct", "answer": answer, "document_query": "", "web_clause": 0}), 0
    return model


class Stamped(list):
    """The stub TTS provider's request texts, each with the time it arrived."""

    def __init__(self):
        super().__init__()
        self.at = []

    def append(self, text):
        super().append(text)
        self.at.append(perf_counter())


TIDES = "Why do tides happen?"
TIDES_ANSWER = ("Tides come from the moon's gravity pulling on the oceans. Where you are, high tide is at 6:40 tomorrow. "
                "The water bulges toward the moon and on the far side of the earth.")
FOLLOW = "And what about the sun?"
SUN = "The sun adds a smaller pull of its own. When the sun and moon line up, tides are larger."
SITE = "Build me a website for a tide clock"


@unittest.skipUnless(PIPECAT, "Pipecat is not installed in this environment")
class StreamingConversationTests(speech_mcp.SpeechMCPTests):
    """Timed router streams through the Pipecat host: real speech MCP children, the real agent turn and gate, the
    scripted wake gate. Mock evidence: the model and the speech provider are loopback doubles."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.spoken = Stamped()

    async def session(self, answers, delay, **options):
        from me4_voice import agent

        s = await self.scripted_session(**options)
        s.routed, s.completed = [], []
        stream = streamed(router(answers, s.routed), step=12, delay=delay)

        def timed(*args, **kwargs):
            result = stream(*args, **kwargs)
            s.completed.append(perf_counter())
            return result

        self.enterContext(patch.object(agent.openrouter, "stream_completion", side_effect=timed))
        self.enterContext(patch.object(agent.openrouter, "request_completion", side_effect=router(answers, s.routed)))
        await s.feed(b"W")
        await s.receive("pi_handsfree", reason="wake_detected")
        await s.idle_mcp()  # the stream opened at the wake is ready before the user speaks
        return s

    async def test_a_direct_answer_plays_sentence_by_sentence_before_the_model_finishes(self):
        self.transcripts, self.send_interims = [TIDES], True
        s = await self.session({TIDES: TIDES_ANSWER}, delay=0.06)
        await s.feed(b"S")
        await s.feed(b"A")
        for _ in range(3):  # trailing silence keeps streaming; the provider's live hypothesis arrives as a frame
            await asyncio.sleep(.05)
            await s.feed(b"Z")
        interim = await s.receive("interim")
        self.assertTrue(interim["text"].startswith("heard "), interim)
        await s.feed(b"E")
        endpoint = await s.receive("pi_handsfree", reason="vad_endpoint")
        await s.receive("pi_answering")
        await s.receive("transcript", text=TIDES)
        answer = await s.receive("answer")
        done = await s.receive("done", request_id=endpoint["request_id"])
        self.assertEqual(done["errors"], [])
        first, held = ("Tides come from the moon's gravity pulling on the oceans.",
                       "Where you are, high tide is at 6:40 tomorrow. The water bulges toward the moon and on the far "
                       "side of the earth.")
        self.assertEqual(answer["result"]["answer"], TIDES_ANSWER, "the checked reply is unchanged")
        self.assertEqual(list(self.spoken), [first + " ", held + " "], "every word is said once, in order")
        completed = s.completed[0]
        self.assertLess(self.spoken.at[0], completed - 0.3, "the first sentence is synthesized while the model streams")
        self.assertGreaterEqual(self.spoken.at[1], completed, "a figure the user didn't say holds the rest for the check")
        self.assertEqual(bytes(s.sinks[0].played), speech_mcp.OUTPUT * 2)
        timings = done["timings"]
        self.assertEqual(timings["streamed_sentences"], 1)
        self.assertLess(timings["first_audio_sent_ms"], timings["qa_ms"], "speech began before the answer was done")
        await s.receive("pi_handsfree", reason="turn_finished")
        await s.idle_mcp()
        print(f"Streamed direct answer: first audio {timings['first_audio_sent_ms']} ms after the endpoint; "
              f"model complete at {timings['qa_ms']} ms (qa)")

    async def test_a_one_sentence_answer_plays_before_the_rest_of_the_router_reply(self):
        self.transcripts = [FOLLOW]
        s = await self.session({FOLLOW: "The sun pulls on the oceans too."}, delay=0.06)
        await s.feed(b"U")
        _, result, _ = await s.finished_turn(FOLLOW)
        self.assertEqual(list(self.spoken), ["The sun pulls on the oceans too. "])
        self.assertLess(self.spoken.at[0], s.completed[0] - 0.1, "released when the answer string closed")
        await s.idle_mcp()

    async def test_a_held_sentence_after_a_long_model_pause_still_plays_in_the_same_reply(self):
        from me4_voice import agent

        self.transcripts = [TIDES]
        s = await self.session({TIDES: TIDES_ANSWER}, delay=0.0)
        fast = streamed(router({TIDES: TIDES_ANSWER}, s.routed), step=12)

        def stalled(prompt, content, name, schema, on_content, max_tokens=1024, **_):
            def arrived(text):  # the model pauses for 3.5 s once the first sentence is out
                on_content(text)
                if "oceans. W" in text and not s.completed:
                    s.completed.append(perf_counter())
                    time.sleep(3.5)
            return fast(prompt, content, name, schema, arrived, max_tokens)

        self.enterContext(patch.object(agent.openrouter, "stream_completion", side_effect=stalled))
        await s.feed(b"U")
        endpoint = await s.receive("pi_handsfree", reason="vad_endpoint")
        await s.receive("pi_answering")
        await s.receive("transcript", text=TIDES)
        await s.receive("answer")
        done = await s.receive("done", request_id=endpoint["request_id"])
        self.assertEqual(done["errors"], [])
        await s.receive("pi_handsfree", reason="turn_finished")
        self.assertEqual(len(self.spoken), 2)
        self.assertEqual((len(s.sinks), bytes(s.sinks[0].played)), (1, speech_mcp.OUTPUT * 2),
                         "one speaker for the reply, and the held part played on it")
        await s.idle_mcp()

    async def test_context_carries_across_streamed_turns_and_a_barge_in_mid_stream(self):
        self.transcripts = [TIDES, FOLLOW, FOLLOW]
        s = await self.session({TIDES: TIDES_ANSWER, FOLLOW: SUN}, delay=0.0)
        await s.feed(b"U")
        _, first, _ = await s.finished_turn(TIDES)  # a streamed turn, heard in full

        s.update(completed=[])
        from me4_voice import agent

        slow = streamed(router({FOLLOW: SUN}, s.routed), step=12, delay=0.15)
        self.enterContext(patch.object(agent.openrouter, "stream_completion", side_effect=slow))
        await s.feed(b"U")
        second = await s.receive("pi_handsfree", reason="vad_endpoint")
        await s.receive("pi_answering")
        await s.receive("transcript", text=FOLLOW)
        for _ in range(300):  # the first sentence plays while the model is still streaming
            if len(s.sinks) > 1 and s.sinks[1].played:
                break
            await asyncio.sleep(.01)
        self.assertEqual(bytes(s.sinks[1].played), speech_mcp.OUTPUT)
        await s.feed(b"B")
        await s.receive("pi_handsfree", reason="barge_in", interrupted_request_id=second["request_id"])
        heard = len(self.spoken)
        await asyncio.sleep(2)  # the model's stream runs out in its thread; nothing more is synthesized
        self.assertEqual(len(self.spoken), heard)
        self.assertEqual(list(self.spoken)[-1], "The sun adds a smaller pull of its own. ")
        self.assertEqual(bytes(s.sinks[1].stale), b"")

        await s.feed(b"U")  # the same follow-up again: the router sees both earlier turns
        await s.finished_turn(FOLLOW)
        turns = s.routed[-1]["recent_turns"]
        self.assertEqual([(t["user"], t["status"]) for t in turns], [(TIDES, "answered"), (FOLLOW, "interrupted")])
        self.assertEqual(turns[0]["swift"][:40], TIDES_ANSWER[:40], "a reply heard in full is context")
        self.assertEqual(turns[1]["swift"], "", "the interrupted reply is dropped")
        await s.idle_mcp()

    async def test_a_task_started_by_voice_keeps_going_through_a_barge_in(self):
        from me4_voice import jobs

        jobs_db = self.root / "jobs.sqlite"
        sent, release = asyncio.Event(), asyncio.Event()
        self.tts_hold = (sent, release)
        self.transcripts = [SITE]
        s = await self.session({SITE: {"task_goal": "a website for a tide clock"}}, delay=0.0, jobs_db=jobs_db)
        await s.feed(b"U")
        first = await s.receive("pi_handsfree", reason="vad_endpoint")
        await s.receive("pi_answering")
        await s.receive("transcript", text=SITE)
        answer = await s.receive("answer")
        self.assertEqual(answer["result"]["route"], "task")
        await asyncio.wait_for(sent.wait(), 8)
        await s.feed(b"B")  # the user talks over Swift's confirmation
        await s.receive("pi_handsfree", reason="barge_in", interrupted_request_id=first["request_id"])
        release.set()
        await s.idle_mcp()
        (job,) = jobs.recent(jobs_db)
        self.assertEqual(job["status"], "queued", "interrupting the reply never cancels the work")
        self.assertEqual(job["request"]["goal"], "a website for a tide clock")


for _name in [name for name in vars(speech_mcp.SpeechMCPTests) if name.startswith("test_")]:
    setattr(StreamingConversationTests, _name, None)  # the inherited suite runs once, in test_speech_mcp


if __name__ == "__main__":
    unittest.main()
