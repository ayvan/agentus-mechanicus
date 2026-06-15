from __future__ import annotations

from dataclasses import dataclass
import logging
from typing import Any

import numpy as np
from openwakeword.model import Model

from .audio_io import RecordedAudio
from .config import WakeWordConfig


LOGGER = logging.getLogger("machine_spirit.wakeword")


@dataclass(frozen=True)
class WakeWordDetection:
    name: str
    score: float
    threshold: float

    @property
    def triggered(self) -> bool:
        return self.score >= self.threshold


class WakeWordDetector:
    def __init__(self, config: WakeWordConfig) -> None:
        model_kwargs: dict[str, Any] = {}
        configured_models = [*config.builtin_models, *config.model_paths]
        if configured_models:
            model_kwargs["wakeword_models"] = configured_models
        self._config = config
        self._model = Model(**model_kwargs)
        LOGGER.info(
            "Wakeword detector initialized: threshold=%.3f inference_frame_ms=%s models=%s",
            config.threshold,
            config.inference_frame_ms,
            configured_models or ["builtin-defaults"],
        )

    def predict_audio(self, recorded_audio: RecordedAudio) -> list[WakeWordDetection]:
        frame_size = self.frame_sample_count(recorded_audio.sample_rate)

        pcm = _float_audio_to_pcm16(recorded_audio.samples)
        detections: dict[str, WakeWordDetection] = {}

        for offset in range(0, len(pcm), frame_size):
            frame = pcm[offset : offset + frame_size]
            if len(frame) < frame_size:
                break
            for detection in self.predict_frame(_pcm16_to_float_audio(frame), recorded_audio.sample_rate):
                current = detections.get(detection.name)
                if current is None or detection.score > current.score:
                    detections[detection.name] = detection

        return sorted(detections.values(), key=lambda item: item.score, reverse=True)

    def frame_sample_count(self, sample_rate: int) -> int:
        frame_size = int(sample_rate * (self._config.inference_frame_ms / 1000.0))
        if frame_size <= 0:
            return 1280
        return frame_size

    def predict_frame(self, samples: np.ndarray, sample_rate: int) -> list[WakeWordDetection]:
        frame_size = self.frame_sample_count(sample_rate)
        if len(samples) != frame_size:
            raise ValueError(f"Wakeword frame size mismatch: expected {frame_size}, got {len(samples)}")

        prediction = self._model.predict(_float_audio_to_pcm16(samples))
        detections = [
            WakeWordDetection(name=name, score=float(score), threshold=self._config.threshold)
            for name, score in prediction.items()
        ]
        if detections:
            top = max(detections, key=lambda item: item.score)
            LOGGER.debug(
                "Wakeword frame scored: top_name=%s top_score=%.4f triggered=%s",
                top.name,
                top.score,
                top.triggered,
            )
        return detections

    def reset(self) -> None:
        for reset_name in ("reset", "reset_states"):
            reset_fn = getattr(self._model, reset_name, None)
            if callable(reset_fn):
                reset_fn()
                LOGGER.debug("Wakeword detector state reset via %s", reset_name)
                return


def _float_audio_to_pcm16(samples: np.ndarray) -> np.ndarray:
    clipped = np.clip(samples, -1.0, 1.0)
    return (clipped * 32767.0).astype(np.int16)


def _pcm16_to_float_audio(samples: np.ndarray) -> np.ndarray:
    return samples.astype(np.float32) / 32767.0
