from __future__ import annotations

from collections import deque
import logging
import time
from dataclasses import dataclass
from typing import Iterable, Iterator

import numpy as np
import sounddevice as sd
import soundfile as sf
import webrtcvad

from .config import AudioConfig


LOGGER = logging.getLogger("machine_spirit.audio")


@dataclass(frozen=True)
class RecordedAudio:
    samples: np.ndarray
    sample_rate: int

    @property
    def duration_seconds(self) -> float:
        if self.sample_rate <= 0:
            return 0.0
        return float(len(self.samples)) / float(self.sample_rate)


def list_input_devices() -> list[dict]:
    devices = sd.query_devices()
    results: list[dict] = []
    for index, device in enumerate(devices):
        if int(device.get("max_input_channels", 0)) > 0:
            results.append({"index": index, "name": device.get("name", "unknown")})
    return results


def list_output_devices() -> list[dict]:
    devices = sd.query_devices()
    results: list[dict] = []
    for index, device in enumerate(devices):
        if int(device.get("max_output_channels", 0)) > 0:
            results.append({"index": index, "name": device.get("name", "unknown")})
    return results


def record_seconds(audio_config: AudioConfig, duration_seconds: float) -> RecordedAudio:
    frame_count = int(audio_config.sample_rate * duration_seconds)
    device = audio_config.input_device or None
    LOGGER.info(
        "Starting fixed recording: duration=%.2fs sample_rate=%s channels=%s device=%s frames=%s",
        duration_seconds,
        audio_config.sample_rate,
        audio_config.channels,
        device or "default",
        frame_count,
    )
    recording = sd.rec(
        frame_count,
        samplerate=audio_config.sample_rate,
        channels=audio_config.channels,
        dtype="float32",
        device=device,
    )
    sd.wait()

    if audio_config.channels == 1:
        samples = np.squeeze(recording, axis=1)
    else:
        samples = np.mean(recording, axis=1)

    LOGGER.info("Fixed recording complete: captured_samples=%s", len(samples))
    return RecordedAudio(samples=samples.astype(np.float32), sample_rate=audio_config.sample_rate)


def record_until_silence(audio_config: AudioConfig) -> RecordedAudio:
    _validate_vad_config(audio_config)

    frame_count = int(audio_config.sample_rate * (audio_config.vad_frame_ms / 1000.0))
    if frame_count <= 0:
        raise RuntimeError("Invalid VAD frame configuration")

    start_timeout_frames = max(1, int(audio_config.vad_start_timeout_seconds * 1000.0 / audio_config.vad_frame_ms))
    silence_limit_frames = max(1, int(audio_config.vad_silence_seconds * 1000.0 / audio_config.vad_frame_ms))
    max_request_frames = max(1, int(audio_config.request_listen_seconds * 1000.0 / audio_config.vad_frame_ms))
    preroll_limit_frames = max(1, int(audio_config.vad_preroll_ms / audio_config.vad_frame_ms))

    device = audio_config.input_device or None
    vad = webrtcvad.Vad(audio_config.vad_mode)
    preroll: deque[np.ndarray] = deque(maxlen=preroll_limit_frames)
    captured_frames: list[np.ndarray] = []
    speech_detected = False
    silent_frames_after_speech = 0

    LOGGER.info(
        "Starting VAD capture: sample_rate=%s channels=%s frame_ms=%s mode=%s start_timeout=%.2fs silence=%.2fs max_request=%.2fs device=%s",
        audio_config.sample_rate,
        audio_config.channels,
        audio_config.vad_frame_ms,
        audio_config.vad_mode,
        audio_config.vad_start_timeout_seconds,
        audio_config.vad_silence_seconds,
        audio_config.request_listen_seconds,
        device or "default",
    )
    capture_start = time.time()

    with sd.InputStream(
        samplerate=audio_config.sample_rate,
        channels=audio_config.channels,
        dtype="float32",
        device=device,
        blocksize=frame_count,
    ) as stream:
        for frame_index in range(max_request_frames):
            chunk, overflowed = stream.read(frame_count)
            if overflowed:
                raise RuntimeError("Microphone input overflow during VAD capture")

            mono_chunk = _to_mono_float32(chunk, audio_config.channels)
            preroll.append(mono_chunk)
            pcm16_chunk = _float_to_pcm16_bytes(mono_chunk)
            is_voiced = vad.is_speech(pcm16_chunk, audio_config.sample_rate)

            if not speech_detected:
                if is_voiced:
                    speech_detected = True
                    elapsed = time.time() - capture_start
                    LOGGER.info("VAD speech start detected at frame=%s elapsed=%.3fs", frame_index, elapsed)
                    captured_frames.extend(preroll)
                    silent_frames_after_speech = 0
                elif frame_index + 1 >= start_timeout_frames:
                    LOGGER.info("VAD capture timed out before speech start")
                    return RecordedAudio(samples=np.zeros(0, dtype=np.float32), sample_rate=audio_config.sample_rate)
                continue

            captured_frames.append(mono_chunk)
            if is_voiced:
                silent_frames_after_speech = 0
            else:
                silent_frames_after_speech += 1
                if silent_frames_after_speech >= silence_limit_frames:
                    LOGGER.info(
                        "VAD speech end detected: frame=%s trailing_silence_frames=%s",
                        frame_index,
                        silent_frames_after_speech,
                    )
                    break

    if not captured_frames:
        LOGGER.info("VAD capture completed with no captured speech frames")
        return RecordedAudio(samples=np.zeros(0, dtype=np.float32), sample_rate=audio_config.sample_rate)

    samples = np.concatenate(captured_frames).astype(np.float32, copy=False)
    LOGGER.info(
        "VAD capture complete: frames=%s samples=%s duration=%.2fs",
        len(captured_frames),
        len(samples),
        float(len(samples)) / float(audio_config.sample_rate),
    )
    return RecordedAudio(samples=samples, sample_rate=audio_config.sample_rate)


def iter_input_frames(audio_config: AudioConfig, frame_count: int) -> Iterator[np.ndarray]:
    if frame_count <= 0:
        raise RuntimeError("Input frame size must be positive")

    device = audio_config.input_device or None
    LOGGER.info(
        "Opening streaming input: sample_rate=%s channels=%s frame_count=%s device=%s",
        audio_config.sample_rate,
        audio_config.channels,
        frame_count,
        device or "default",
    )
    with sd.InputStream(
        samplerate=audio_config.sample_rate,
        channels=audio_config.channels,
        dtype="float32",
        device=device,
        blocksize=frame_count,
    ) as stream:
        while True:
            chunk, overflowed = stream.read(frame_count)
            if overflowed:
                raise RuntimeError("Microphone input overflow during streaming capture")
            yield _to_mono_float32(chunk, audio_config.channels)


def save_wav(recorded_audio: RecordedAudio, output_path: str) -> None:
    sf.write(output_path, recorded_audio.samples, recorded_audio.sample_rate)


def concatenate_recordings(recordings: Iterable[RecordedAudio]) -> RecordedAudio:
    items = list(recordings)
    if not items:
        return RecordedAudio(samples=np.zeros(0, dtype=np.float32), sample_rate=0)

    sample_rate = next((item.sample_rate for item in items if item.sample_rate > 0), items[0].sample_rate)
    chunks: list[np.ndarray] = []
    for item in items:
        if item.sample_rate not in {0, sample_rate}:
            raise RuntimeError("Cannot concatenate recordings with different sample rates")
        if len(item.samples) == 0:
            continue
        chunks.append(item.samples.astype(np.float32, copy=False))

    if not chunks:
        return RecordedAudio(samples=np.zeros(0, dtype=np.float32), sample_rate=sample_rate)

    return RecordedAudio(
        samples=np.concatenate(chunks).astype(np.float32, copy=False),
        sample_rate=sample_rate,
    )


def concatenate_recordings_with_silence(recordings: Iterable[RecordedAudio], silence_seconds: float) -> RecordedAudio:
    items = list(recordings)
    if not items:
        return RecordedAudio(samples=np.zeros(0, dtype=np.float32), sample_rate=0)

    sample_rate = next((item.sample_rate for item in items if item.sample_rate > 0), items[0].sample_rate)
    silence_samples = max(0, int(sample_rate * silence_seconds))
    silence_chunk = np.zeros(silence_samples, dtype=np.float32) if silence_samples > 0 else None
    chunks: list[np.ndarray] = []

    for item in items:
        if item.sample_rate not in {0, sample_rate}:
            raise RuntimeError("Cannot concatenate recordings with different sample rates")
        if len(item.samples) == 0:
            continue
        if chunks and silence_chunk is not None:
            chunks.append(silence_chunk)
        chunks.append(item.samples.astype(np.float32, copy=False))

    if not chunks:
        return RecordedAudio(samples=np.zeros(0, dtype=np.float32), sample_rate=sample_rate)

    return RecordedAudio(
        samples=np.concatenate(chunks).astype(np.float32, copy=False),
        sample_rate=sample_rate,
    )


def _validate_vad_config(audio_config: AudioConfig) -> None:
    if audio_config.sample_rate not in {8000, 16000, 32000, 48000}:
        raise RuntimeError("webrtcvad requires sample rate 8000, 16000, 32000, or 48000 Hz")
    if audio_config.vad_frame_ms not in {10, 20, 30}:
        raise RuntimeError("webrtcvad requires frame size of 10, 20, or 30 ms")
    if not 0 <= audio_config.vad_mode <= 3:
        raise RuntimeError("REQUEST_VAD_MODE must be between 0 and 3")


def _to_mono_float32(recording: np.ndarray, channels: int) -> np.ndarray:
    if channels == 1:
        return np.squeeze(recording, axis=1).astype(np.float32, copy=False)
    return np.mean(recording, axis=1).astype(np.float32, copy=False)


def _float_to_pcm16_bytes(samples: np.ndarray) -> bytes:
    clipped = np.clip(samples, -1.0, 1.0)
    return (clipped * 32767.0).astype(np.int16).tobytes()
