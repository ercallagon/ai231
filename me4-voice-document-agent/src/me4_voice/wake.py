"""Local 16 kHz PCM wake admission and Silero utterance boundaries."""

from collections import deque
from pathlib import Path

from .deepgram import STT_RATE

FRAME = 320  # ME3 Sherpa frame size, 20 ms
PREROLL = 16  # 320 ms around the wake decision to retain an immediate command
IDLE_S = 15
MAX_SPEECH_S = 20
MODEL_SUFFIX = "-epoch-12-avg-2-chunk-16-left-64.int8.onnx"


class WakeVad:
    """One detector pair for the Pi microphone owner, independent of provider transport.

    With ``duplex`` set, the input is echo-cancelled against the speaker. While Swift answers,
    only a spotted "Hey Swift" may interrupt (ME3's confirmed-evidence barge-in rule); Silero
    stays closed so residual echo can never become a turn.
    """

    def __init__(self, assets, keywords, silero):
        import numpy
        import sherpa_onnx

        files = {part: Path(assets) / (part + MODEL_SUFFIX) for part in ("encoder", "decoder", "joiner")}
        files.update(tokens=Path(assets) / "tokens.txt", keywords_file=Path(keywords))
        if not all(path.is_file() for path in (*files.values(), Path(silero))):
            raise ValueError("Supply the ME3 Sherpa model, tokens, keyword file, and local Silero ONNX model.")
        self.np = numpy
        self.duplex = False
        self.kws = sherpa_onnx.KeywordSpotter(
            **{name: str(path) for name, path in files.items()}, num_threads=1, provider="cpu",
            keywords_threshold=0.25, keywords_score=1.0, max_active_paths=4,
        )
        config = sherpa_onnx.VadModelConfig()
        config.sample_rate, config.num_threads, config.provider = STT_RATE, 1, "cpu"
        config.silero_vad.model = str(silero)
        config.silero_vad.threshold = 0.7
        config.silero_vad.min_speech_duration = 0.16
        config.silero_vad.min_silence_duration = 0.4
        config.silero_vad.max_speech_duration = MAX_SPEECH_S
        config.silero_vad.window_size = 512
        self.vad = sherpa_onnx.VoiceActivityDetector(config, buffer_size_in_seconds=25)
        self.reset()

    def reset(self):
        self.position = 0
        self.buffer = bytearray()
        self.seek_wake()

    def spotter(self):
        self.stream = self.kws.create_stream()
        self.preroll = deque(maxlen=PREROLL)

    def seek_wake(self):
        self.state = "wake"
        self.speech_started = None
        self.spotter()
        self.vad.reset()

    def resume(self):
        self.state = "speech"
        self.speech_started = None
        self.last_activity = self.position
        # Discard the immediate playback tail; with echo control this is a second safeguard.
        self.resume_at = self.position + STT_RATE // 5
        self.vad.reset()

    def spotted(self, samples):
        self.preroll.append(samples)
        self.stream.accept_waveform(STT_RATE, samples)
        while self.kws.is_ready(self.stream):
            self.kws.decode_stream(self.stream)
            phrase = self.kws.get_result(self.stream)
            if phrase:
                self.kws.reset_stream(self.stream)
            if phrase == "HEY_SWIFT":
                return True
        return False

    def feed(self, pcm):
        self.buffer.extend(pcm)
        cursor = 0
        events = []
        while cursor + FRAME * 2 <= len(self.buffer):
            start = cursor
            cursor += FRAME * 2
            self.position += FRAME
            if ((self.state == "answering" and not self.duplex)
                    or (self.state == "speech" and self.position <= self.resume_at)):
                continue
            samples = self.np.frombuffer(self.buffer[start:cursor], dtype="<i2").astype("float32") / 32768
            if self.state in {"wake", "answering"}:
                if self.spotted(samples):
                    kind = "wake" if self.state == "wake" else "barge_in"
                    self.state = "speech"
                    self.speech_started = None
                    self.resume_at = self.last_activity = self.position
                    self.vad.reset()
                    for frame in self.preroll:
                        self.vad.accept_waveform(frame)
                    self.preroll.clear()
                    events.append((kind, self.position, b""))
                continue

            self.vad.accept_waveform(samples)
            if self.vad.is_speech_detected():
                self.last_activity = self.position
                if self.speech_started is None:
                    self.speech_started = self.position
            if not self.vad.empty():
                segment = self.np.asarray(self.vad.front.samples)
                self.vad.pop()
                if len(segment) > MAX_SPEECH_S * STT_RATE:
                    self.seek_wake()
                    events.append(("speech_timeout", self.position, b""))
                else:
                    self.state = "answering"
                    if self.duplex:
                        self.spotter()  # fresh spotter for barge-in during this reply
                    events.append(("utterance", self.position, (segment * 32768).astype("<i2").tobytes()))
            elif self.speech_started is not None and self.position - self.speech_started >= MAX_SPEECH_S * STT_RATE:
                self.seek_wake()
                events.append(("speech_timeout", self.position, b""))
            elif self.position - self.last_activity >= IDLE_S * STT_RATE:
                self.seek_wake()
                events.append(("idle_timeout", self.position, b""))
        del self.buffer[:cursor]
        return events
