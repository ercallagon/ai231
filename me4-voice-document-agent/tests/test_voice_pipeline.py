"""Focused checks of the Pipecat hands-free host's own pieces (the full behaviour runs in test_speech_mcp with
ME4_VOICE_HOST=pipecat). Offline doubles only."""

import importlib.util
import unittest
from types import SimpleNamespace
from unittest.mock import patch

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


async def _none():
    return None


if __name__ == "__main__":
    unittest.main()
