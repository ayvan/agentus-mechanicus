from __future__ import annotations

from concurrent.futures import Future
from dataclasses import dataclass, replace
import logging
import math
from queue import Queue
import threading
from typing import Callable, Iterable

import numpy as np
from faster_whisper import WhisperModel

from .audio_io import RecordedAudio, record_seconds, record_until_silence
from .config import AudioConfig, WhisperConfig


LOGGER = logging.getLogger("machine_spirit.stt")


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


@dataclass(frozen=True)
class ListeningRequest:
    kind: str
    timeout_seconds: float
    vad_enabled: bool | None = None
    vad_start_timeout_seconds: float | None = None
    vad_silence_seconds: float | None = None


@dataclass(frozen=True)
class ListeningResult:
    request: ListeningRequest
    audio: RecordedAudio
    transcription: TranscriptionResult


class ListeningFuture(Future[ListeningResult]):
    def __init__(self) -> None:
        super().__init__()
        self.started_event = threading.Event()


@dataclass
class _ListeningJob:
    request: ListeningRequest
    future: ListeningFuture
    on_result: Callable[[ListeningResult], None] | None = None


class AsyncSpeechListener:
    def __init__(self, audio_config: AudioConfig, transcriber: WhisperTranscriber) -> None:
        self._audio_config = audio_config
        self._transcriber = transcriber
        self._request_queue: Queue[_ListeningJob | None] = Queue()
        self._worker_thread = threading.Thread(target=self._run_worker, daemon=True)
        self._worker_thread.start()

    def listen(self, request: ListeningRequest) -> ListeningResult:
        return self.listen_async(request).result()

    def listen_async(
        self,
        request: ListeningRequest,
        on_result: Callable[[ListeningResult], None] | None = None,
    ) -> ListeningFuture:
        future = ListeningFuture()
        self._request_queue.put(_ListeningJob(request=request, future=future, on_result=on_result))
        return future

    def shutdown(self) -> None:
        self._request_queue.put(None)

    def _run_worker(self) -> None:
        while True:
            job = self._request_queue.get()
            if job is None:
                return
            if job.future.cancelled():
                continue
            try:
                job.future.started_event.set()
                result = self._listen_now(job.request)
            except Exception as exc:
                job.future.set_exception(exc)
                continue

            job.future.set_result(result)
            if job.on_result is None:
                continue
            try:
                job.on_result(result)
            except Exception:
                LOGGER.exception("Async speech listener callback failed for kind=%s", job.request.kind)

    def _listen_now(self, request: ListeningRequest) -> ListeningResult:
        recorded_audio = _capture_audio(self._audio_config, request)
        transcription = self._transcriber.transcribe_audio(recorded_audio)
        return ListeningResult(request=request, audio=recorded_audio, transcription=transcription)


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
            language=self._config.language,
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


def _capture_audio(audio_config: AudioConfig, request: ListeningRequest) -> RecordedAudio:
    timeout_seconds = max(0.1, float(request.timeout_seconds))
    vad_enabled = audio_config.vad_enabled if request.vad_enabled is None else request.vad_enabled
    if vad_enabled:
        capture_config = replace(
            audio_config,
            request_listen_seconds=max(1, int(math.ceil(timeout_seconds))),
            vad_enabled=True,
            vad_start_timeout_seconds=request.vad_start_timeout_seconds or timeout_seconds,
            vad_silence_seconds=request.vad_silence_seconds or audio_config.vad_silence_seconds,
        )
        return record_until_silence(capture_config)

    capture_config = replace(
        audio_config,
        request_listen_seconds=max(1, int(math.ceil(timeout_seconds))),
        vad_enabled=False,
    )
    return record_seconds(capture_config, timeout_seconds)
