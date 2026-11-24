"""Duplex wake-once sessions and speech barge-in on replayed PipeWire WebRTC echo-cancel output.

ME4_TEST_AEC_WAVS holds 16 kHz mono clips per scene: ``<scene>-aec.wav`` (recorded from the
Pi's me4.aec.source while the scene's reference played into me4.aec.sink), ``<scene>-raw.wav``
(the same microphone signal without echo control), and ``scenes.json`` with each near-end
speech onset. The echo path is simulated, not acoustic. The reply contains "Hey Swift".
"""

import json
import os
from pathlib import Path
import unittest
import wave

import numpy as np

from me4_voice.wake import WakeVad

ASSETS = ("ME4_TEST_WAKE_MODELS", "ME4_TEST_WAKE_KEYWORDS", "ME4_TEST_SILERO", "ME4_TEST_AEC_WAVS")
RATE = 16000


def pcm(name):
    with wave.open(str(Path(os.environ["ME4_TEST_AEC_WAVS"]) / f"{name}.wav"), "rb") as clip:
        assert (clip.getnchannels(), clip.getsampwidth(), clip.getframerate()) == (1, 2, RATE)
        return clip.readframes(clip.getnframes())


@unittest.skipUnless(all(os.getenv(name) for name in ASSETS), "replayed echo-cancel assets are optional")
class EchoCancelledGateTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gate = WakeVad(*(os.environ[name] for name in ASSETS[:3]))
        cls.scenes = json.loads((Path(os.environ["ME4_TEST_AEC_WAVS"]) / "scenes.json").read_text())["scenes"]

    def replay(self, audio, state="answering", duplex=True):
        """Events while Swift speaks the scene's reference (state "answering") or listens."""
        gate = self.gate
        gate.duplex = duplex
        gate.reset()
        if state == "answering":
            gate.state = "answering"
        elif state == "speech":
            gate.resume()
        if isinstance(audio, str):
            audio = pcm(audio)
        events = []
        for offset in range(0, len(audio), 1280):
            events += [(kind, sample / RATE, segment)
                       for kind, sample, segment in gate.feed(audio[offset:offset + 1280])]
        return events

    def kinds(self, events):
        return [kind for kind, *_ in events]

    def test_swift_reply_never_admits_a_turn_even_with_hotter_residual_echo(self):
        for scene in ("playback_only", "playback_only_loud"):
            residual = np.frombuffer(pcm(f"{scene}-aec"), "<i2").astype(np.float64)
            # Swift plays only while the gate is "answering": the server resumes listening after the
            # player drains. ME3's 0.7 listening VAD does admit one residual burst here, which is why
            # replies use the stricter barge-in detector.
            for state in ("answering", "wake"):
                with self.subTest(scene=scene, state=state):
                    self.assertEqual(self.replay(f"{scene}-aec", state), [])
            # Margin: the echo-cancelled residual raised by 20 dB still never interrupts.
            for gain_db in (6, 12, 20):
                louder = np.clip(residual * 10 ** (gain_db / 20), -32768, 32767).astype("<i2").tobytes()
                with self.subTest(scene=scene, gain_db=gain_db):
                    self.assertEqual(self.replay(louder), [])
            # Control: the raw microphone hears Swift's reply as user speech.
            self.assertIn("barge_in", self.kinds(self.replay(f"{scene}-raw")))

    def test_natural_speech_interrupts_without_the_wake_phrase(self):
        for scene in ("natural_barge", "natural_double_talk", "natural_double_talk_loud"):
            with self.subTest(scene=scene):
                events = self.replay(f"{scene}-aec")
                self.assertEqual(self.kinds(events), ["barge_in", "utterance"], events)
                latency_ms = (events[0][1] - self.scenes[scene]["near"][0]["onset_s"]) * 1000
                self.assertLess(latency_ms, 400)
                print(f"{scene}: speech onset to barge-in {latency_ms:.0f} ms, "
                      f"question segment {len(events[1][2]) / 2 / RATE:.2f} s")

    def test_interrupting_question_keeps_its_onset(self):
        audio = pcm("natural_barge-aec")
        events = self.replay(audio)
        segment = np.frombuffer(events[-1][2], "<i2").astype(np.float64)
        signal = np.frombuffer(audio, "<i2").astype(np.float64)
        start = int(np.argmax(np.correlate(signal, segment[:4000], "valid"))) / RATE
        near = np.frombuffer(pcm("natural_barge-raw"), "<i2")  # only the user speaks after playback stops
        onset = self.scenes["natural_barge"]["near"][0]["onset_s"]
        self.assertLessEqual(start, onset + 0.05, "the segment must begin at the user's first word")
        self.assertGreater(len(segment) / RATE, 1.3)  # the followup clip's speech spans 1.48 s
        self.assertGreater(len(near), 0)

    def test_repeated_interruptions_in_one_reply(self):
        events = self.replay("repeated_double_talk-aec")
        self.assertEqual(self.kinds(events), ["barge_in", "utterance", "barge_in", "utterance"], events)
        onsets = [near["onset_s"] for near in self.scenes["repeated_double_talk"]["near"]]
        for (_, at, _), onset in zip(events[::2], onsets):
            self.assertTrue(onset <= at <= onset + 2.5, (at, onset))

    def test_wake_phrase_interruption_and_near_end_speech_still_pass(self):
        events = self.replay("barge_in-aec")
        self.assertEqual(self.kinds(events)[0], "barge_in")
        self.assertGreater(len(events[-1][2]) / 2 / RATE, 2.5)  # the command after "Hey Swift"
        events = self.replay("near_only-aec", "wake")
        self.assertEqual(self.kinds(events), ["wake", "utterance"])
        self.assertAlmostEqual(events[0][1], 2.08, delta=0.3)

    def test_half_duplex_stays_closed_while_answering(self):
        self.assertEqual(self.replay("natural_double_talk-aec", duplex=False), [])

    def test_session_stays_open_for_the_configured_inactivity(self):
        silence = bytes(2 * RATE * 70)
        self.assertEqual(self.kinds(self.replay(silence, "speech")), ["idle_timeout"])
        self.assertAlmostEqual(self.replay(silence, "speech")[0][1], 60, delta=0.05)
        # Swift's own reply counts as activity, as in ME3.
        self.assertEqual(self.replay(silence[: 2 * RATE * 50]), [])
        short = WakeVad(*(os.environ[name] for name in ASSETS[:3]), session_idle_s=15)
        short.resume()
        events = short.feed(bytes(2 * RATE * 16))
        self.assertEqual([(kind, sample / RATE) for kind, sample, _ in events], [("idle_timeout", 15.0)])
        with self.assertRaises(ValueError):
            WakeVad(*(os.environ[name] for name in ASSETS[:3]), session_idle_s=2)


if __name__ == "__main__":
    unittest.main()
