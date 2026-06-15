from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

import numpy as np
from faster_whisper import WhisperModel

from .audio_io import RecordedAudio
from .config import WhisperConfig


@dataclass(frozen=True)
class TranscriptionSegment:
    start: float
    end: float
    text: str


@dataclass(frozen=True)
class TranscriptionResult:
    text: str
    language: str | None
    segments: tuple[TranscriptionSegment, ...]


class WhisperTranscriber:
    def __init__(self, config: WhisperConfig) -> None:
        self._config = config
        self._model = WhisperModel(
            model_size_or_path=config.model,
            device=config.device,
            compute_type=config.compute_type,
        )

    def transcribe_audio(self, recorded_audio: RecordedAudio) -> TranscriptionResult:
        segments, info = self._model.transcribe(
            _normalize_audio(recorded_audio.samples),
            language="ru",
            vad_filter=True,
        )
        parsed_segments = tuple(_collect_segments(segments))
        full_text = " ".join(segment.text for segment in parsed_segments).strip()
        language = getattr(info, "language", None)
        return TranscriptionResult(text=full_text, language=language, segments=parsed_segments)


def _normalize_audio(samples: np.ndarray) -> np.ndarray:
    if samples.dtype != np.float32:
        return samples.astype(np.float32)
    return samples


def _collect_segments(raw_segments: Iterable) -> Iterable[TranscriptionSegment]:
    for segment in raw_segments:
        text = (segment.text or "").strip()
        if not text:
            continue
        yield TranscriptionSegment(start=float(segment.start), end=float(segment.end), text=text)
