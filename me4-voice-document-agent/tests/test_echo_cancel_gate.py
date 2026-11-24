"""Duplex Hey Swift/Silero admission on replayed PipeWire WebRTC echo-cancel output.

ME4_TEST_AEC_WAVS holds 16 kHz mono clips per scene: ``<scene>-aec.wav`` (recorded from the
Pi's me4.aec.source while the scene's reference played into me4.aec.sink) and ``<scene>-raw.wav``
(the same microphone signal without echo control). The echo path is simulated, not acoustic.
"""

import os
from pathlib import Path
import unittest
import wave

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

    def replay(self, name, state, duplex=True):
        gate = self.gate
        gate.duplex = duplex
        gate.reset()
        if state == "answering":  # Swift is speaking the scene's reference through the echo-cancel sink
            gate.state = "answering"
            gate.spotter()
        elif state == "speech":
            gate.resume()
        audio = pcm(name)
        events = []
        for offset in range(0, len(audio), 1280):
            events += [(kind, sample / RATE, len(segment) / 2 / RATE)
                       for kind, sample, segment in gate.feed(audio[offset:offset + 1280])]
        return events

    def test_playback_only_admits_nothing_in_any_state(self):
        for state in ("answering", "wake", "speech"):
            with self.subTest(state=state):
                events = self.replay("playback_only-aec", state)
                # Echo is never activity: a listening gate simply times out after IDLE_S.
                self.assertEqual([kind for kind, *_ in events], ["idle_timeout"] if state == "speech" else [])
        # Control: the raw microphone hears Swift's own "Hey Swift" and would interrupt itself.
        self.assertIn("barge_in", [kind for kind, *_ in self.replay("playback_only-raw", "answering")])

    def test_near_end_hey_swift_interrupts_during_double_talk_and_keeps_the_command(self):
        for scene in ("double_talk", "barge_in"):
            with self.subTest(scene=scene):
                events = self.replay(f"{scene}-aec", "answering")
                self.assertEqual([kind for kind, *_ in events], ["barge_in", "utterance"], events)
                self.assertAlmostEqual(events[0][1], 5.28, delta=0.3)  # same decision time as the raw mic
                self.assertGreater(events[1][2], 1.5)
                print(f"{scene}: barge-in at {events[0][1]:.2f} s, command {events[1][2]:.2f} s")
        # With playback stopped after barge-in, the command keeps nearly its raw-microphone length.
        stopped = self.replay("barge_in-aec", "answering")[1][2]
        raw = self.replay("barge_in-raw", "answering")[1][2]
        self.assertGreater(stopped / raw, 0.85)

    def test_half_duplex_stays_closed_while_answering(self):
        self.assertEqual(self.replay("double_talk-aec", "answering", duplex=False), [])

    def test_near_only_speech_is_unchanged(self):
        events = self.replay("near_only-aec", "wake")
        self.assertEqual([kind for kind, *_ in events], ["wake", "utterance"])
        self.assertAlmostEqual(events[0][1], 2.08, delta=0.3)


if __name__ == "__main__":
    unittest.main()
