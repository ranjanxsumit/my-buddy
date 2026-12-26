"""Voice input. Speech is turned into text on this PC; no audio is uploaded."""

from __future__ import annotations

import threading
from collections import deque

import numpy as np
import sounddevice as sd

RATE = 16000
MAX_SECONDS = 120


class VoiceError(Exception):
    pass


class PauseDetector:
    """Decides from the loudness when the user has finished speaking."""

    MIN_SPEECH = 0.25

    def __init__(self, silence: float, give_up: float = 6.0) -> None:
        self._silence, self._give_up = silence, give_up
        self._recent: deque[tuple[float, float]] = deque()
        self._start = self._last = self._last_loud = None
        self._spoken = 0.0
        self.peak = 0.0

    @property
    def heard_speech(self) -> bool:
        return self._spoken >= self.MIN_SPEECH

    def feed(self, level: float, now: float) -> str:
        """Return "" to go on, "done" after a pause, or "nothing" if nobody spoke."""
        if self._start is None:
            self._start = self._last = now
        step, self._last = now - self._last, now
        self.peak = max(self.peak, level)
        # The quietest moment lately is the background noise of the room.
        self._recent.append((now, level))
        while now - self._recent[0][0] > 3:
            self._recent.popleft()
        noise = min(value for _, value in self._recent)
        if level > min(0.5, max(0.1, noise * 3)):
            self._spoken += step
            self._last_loud = now
        if self.heard_speech:
            if now - self._last_loud >= self._silence or now - self._start >= MAX_SECONDS:
                return "done"
        elif now - self._start >= self._give_up:
            return "nothing"
        return ""


class Voice:
    def __init__(self, model_name: str) -> None:
        self._model_name = model_name
        self._model = None
        self._model_lock = threading.Lock()
        self._stream: sd.InputStream | None = None
        self._chunks: list[np.ndarray] = []
        self.level = 0.0  # How loud the user is right now, from 0 to 1.

    def _load(self):
        with self._model_lock:
            if self._model is None:
                from faster_whisper import WhisperModel

                options = {"device": "cpu", "compute_type": "int8"}
                try:
                    self._model = WhisperModel(
                        self._model_name, local_files_only=True, **options
                    )
                except Exception:  # Not downloaded yet; the library raises several types.
                    try:
                        self._model = WhisperModel(self._model_name, **options)
                    except Exception as error:
                        raise VoiceError(
                            "I couldn't download the speech model. Check your internet "
                            "connection, or type instead."
                        ) from error
            return self._model

    def preload(self) -> None:
        try:
            self._load()
        except VoiceError:
            pass  # Reported when the recording is transcribed.

    def start(self) -> None:
        self._chunks = []

        def collect(data, frames, time_info, status) -> None:
            loudness = min(1.0, float(np.sqrt(np.mean(data ** 2))) * 14)
            # Rise at once, fall gently, so the display follows speech smoothly.
            self.level = max(loudness, self.level * 0.8)
            if len(self._chunks) * frames < MAX_SECONDS * RATE:
                self._chunks.append(data[:, 0].copy())

        try:
            self._stream = sd.InputStream(
                samplerate=RATE, channels=1, dtype="float32", callback=collect
            )
            self._stream.start()
        except sd.PortAudioError as error:
            self._stream = None
            raise VoiceError(
                "I can't use the microphone. Check that one is connected and allowed in "
                "Windows Settings > Privacy & security > Microphone."
            ) from error
        threading.Thread(target=self.preload, daemon=True).start()

    def stop(self) -> np.ndarray:
        stream, self._stream = self._stream, None
        self.level = 0.0
        if stream is not None:
            stream.stop()
            stream.close()
        chunks, self._chunks = self._chunks, []
        return np.concatenate(chunks) if chunks else np.zeros(0, dtype="float32")

    def transcribe(self, audio: np.ndarray) -> str:
        if len(audio) < RATE // 3:
            return ""
        segments, _ = self._load().transcribe(audio, beam_size=5, vad_filter=True)
        return " ".join(segment.text.strip() for segment in segments).strip()
