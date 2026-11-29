"""Local 16 kHz PCM wake admission and Silero utterance boundaries."""

from collections import deque
from pathlib import Path
import re

from .deepgram import STT_RATE

FRAME = 320  # ME3 Sherpa frame size, 20 ms
PREROLL = 16  # 320 ms around the wake decision to retain an immediate command
# A turn streams from audio heard before its detection: ME3's 640 ms onset ring before Silero's
# confirmed start. A barge-in is confirmed later (0.26-0.56 s after onset on the Pi room recording),
# so it keeps 1 s. On that recording, Deepgram dropped a first word that began at the first sample.
ONSET_S = 0.64
BARGE_ONSET_S = 1.0
SESSION_IDLE_S = 60  # ME3 voice-session inactivity default; replies count as activity
MAX_SPEECH_S = 20
# While Swift speaks, a confirmed onset needs Silero >= 0.85 for 0.16 s on the echo-cancelled input.
# In the Pi WebRTC replay, ME3's 0.7 admitted a residual-echo burst and 0.8 admitted echo raised by
# 2 dB; 0.85 and 0.9 admitted none with the residual raised by up to 40 dB. On the real Pi room
# recording, 0.9 missed a short double-talk "okay bye" in 3 of 4 alignments and 0.85 in 1 of 4,
# with no echo-only starts at either: 0.85 keeps the echo margin and catches more short words.
BARGE_THRESHOLD = 0.85
MODEL_SUFFIX = "-epoch-12-avg-2-chunk-16-left-64.int8.onnx"
_WAKE_PREFIX = re.compile(r"^\s*hey[\s,]+swift\b[\s,.!?;:-]*", re.IGNORECASE)


def strip_wake_prefix(text):
    """Remove the optional wake phrase when it prefixes a real spoken request."""
    return _WAKE_PREFIX.sub("", text).strip()


def is_wake_only_transcript(text):
    """Whether ASR returned only the activation phrase, with no user request after it."""
    return bool(text.strip()) and not strip_wake_prefix(text)


class WakeVad:
    """One detector pair for the Pi microphone owner, independent of provider transport.

    A user turn streams as ``speech_start`` (the onset audio heard just before detection), one
    ``audio`` event per later frame, and ``utterance`` at the endpoint, whose payload is the same
    audio in one piece.

    "Hey Swift" opens a session; later questions need no wake phrase until the session idles out
    or is ended. With ``duplex`` set, the input is echo-cancelled against Swift's own reply, so
    Silero keeps listening while Swift answers. A confirmed speech onset (BARGE_THRESHOLD for
    0.16 s) interrupts, and the listening VAD's segment, which already holds that onset, becomes
    the next question. Echo-only segments heard during a reply are discarded.
    """

    def __init__(self, assets, keywords, silero, session_idle_s=SESSION_IDLE_S):
        if not 5 <= session_idle_s <= 600:
            raise ValueError("The session idle timeout must be 5–600 seconds.")
        self.session_idle_s = session_idle_s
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
        def detector(threshold):
            config = sherpa_onnx.VadModelConfig()
            config.sample_rate, config.num_threads, config.provider = STT_RATE, 1, "cpu"
            config.silero_vad.model = str(silero)
            config.silero_vad.threshold = threshold
            config.silero_vad.min_speech_duration = 0.16
            config.silero_vad.min_silence_duration = 0.4
            config.silero_vad.max_speech_duration = MAX_SPEECH_S
            config.silero_vad.window_size = 512
            return sherpa_onnx.VoiceActivityDetector(config, buffer_size_in_seconds=25)

        self.vad = detector(0.7)  # ME3/Pipecat VAD start: confidence 0.7, 0.16 s; stop after 0.4 s
        self.barge = detector(BARGE_THRESHOLD)
        self.reset()

    def reset(self):
        self.position = 0
        self.buffer = bytearray()
        self.seek_wake()

    def spotter(self):
        self.stream = self.kws.create_stream()
        self.preroll = deque(maxlen=PREROLL)

    def restart_vad(self):
        self.vad.reset()
        self.history = deque(maxlen=round(BARGE_ONSET_S * STT_RATE / FRAME))
        self.turn = None  # the streamed audio of the user turn in progress

    def listen(self, samples):
        self.vad.accept_waveform(samples)
        frame = (samples * 32768).astype("<i2").tobytes()
        self.history.append(frame)
        return frame

    def start_turn(self, onset_s):
        self.speech_started = self.position
        self.turn = bytearray(b"".join(list(self.history)[-round(onset_s * STT_RATE / FRAME):]))
        return ("speech_start", self.position, bytes(self.turn))

    def seek_wake(self):
        self.state = "wake"
        self.speech_started = None
        self.turn = None
        self.resume_at = self.last_activity = self.position
        self.spotter()
        self.restart_vad()
        self.barge.reset()

    def resume(self):
        self.state = "speech"
        self.last_activity = self.position
        if self.duplex:  # Silero heard the whole reply through echo control: keep any onset in progress
            self.resume_at = self.position
            return
        self.speech_started = None
        # Discard the immediate playback tail of a half-duplex reply.
        self.resume_at = self.position + STT_RATE // 5
        self.restart_vad()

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
            if self.state == "wake":
                if self.spotted(samples):
                    self.state = "speech"
                    self.speech_started = None
                    self.resume_at = self.last_activity = self.position
                    self.restart_vad()
                    for frame in self.preroll:
                        self.listen(frame)
                    self.preroll.clear()
                    events.append(("wake", self.position, b""))
                continue

            frame = self.listen(samples)
            if self.turn is not None:
                self.turn += frame
                events.append(("audio", self.position, frame))
            if self.state == "answering":  # duplex only: half-duplex replies never reach Silero
                self.last_activity = self.position  # Swift's reply keeps the session open
                self.barge.accept_waveform(samples)
                while not self.barge.empty():
                    self.barge.pop()
                if not self.barge.is_speech_detected():
                    while not self.vad.empty():
                        self.vad.pop()  # echo-only segments never become turns
                    continue
                self.state = "speech"
                events.append(("barge_in", self.position, b""))
                events.append(self.start_turn(BARGE_ONSET_S))
            if self.vad.is_speech_detected():
                self.last_activity = self.position
                if self.speech_started is None:
                    events.append(self.start_turn(ONSET_S))
            if not self.vad.empty():
                length, question = len(self.vad.front.samples), bytes(self.turn or b"")
                self.vad.pop()
                if length > MAX_SPEECH_S * STT_RATE:
                    self.seek_wake()
                    events.append(("speech_timeout", self.position, b""))
                else:
                    self.state = "answering"
                    self.speech_started = self.turn = None
                    self.barge.reset()
                    events.append(("utterance", self.position, question))
            elif self.speech_started is not None and self.position - self.speech_started >= MAX_SPEECH_S * STT_RATE:
                self.seek_wake()
                events.append(("speech_timeout", self.position, b""))
            elif self.position - self.last_activity >= self.session_idle_s * STT_RATE:
                self.seek_wake()
                events.append(("idle_timeout", self.position, b""))
        del self.buffer[:cursor]
        return events
