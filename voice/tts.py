from __future__ import annotations

from concurrent.futures import Future
import logging
import re
import shutil
import subprocess
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from queue import Queue
from typing import Any

import numpy as np
import sounddevice as sd
import soundfile as sf
import torch

from .config import VoiceConfig
from .fx import apply_machine_spirit_fx
from .silero import load_silero_tts_model

# Suppress transformers warnings about token IDs in XTTS models
logging.getLogger("transformers.modeling_utils").setLevel(logging.ERROR)

SAMPLE_RATE = 48000


@dataclass(frozen=True)
class SynthesisResult:
    output_path: Path
    backend: str


@dataclass
class _SpeechRequest:
    text: str
    output_path: str | None
    future: SpeechFuture


class SpeechFuture(Future[SynthesisResult]):
    def __init__(self) -> None:
        super().__init__()
        self.started_event = threading.Event()


class TextToSpeechEngine:
    def __init__(self, config: VoiceConfig) -> None:
        self._voice_config = config
        self._tts_config = config.tts
        self._tts_model: Any = None
        self._say_process: subprocess.Popen[str] | None = None
        self._pending_requests = 0
        self._pending_lock = threading.Lock()
        self._request_queue: Queue[_SpeechRequest | None] = Queue()
        self._worker_thread = threading.Thread(target=self._run_worker, daemon=True)
        self._worker_thread.start()

    def _get_model(self) -> Any:
        if self._tts_model is None:
            model, _ = load_silero_tts_model(
                language=self._tts_config.silero_language,
                model_id=self._tts_config.silero_model_id,
            )
            self._tts_model = model
        return self._tts_model

    def synthesize_to_wav(self, text: str, output_path: str | None = None) -> SynthesisResult:
        backend = self._tts_config.backend.lower().strip()
        if backend == "say":
            return self._synthesize_with_say(text, output_path=output_path)
        if backend == "silero":
            return self._synthesize_with_silero(text, output_path=output_path)
        raise RuntimeError(f"Unsupported TTS backend: {self._tts_config.backend}")

    def speak(self, text: str, output_path: str | None = None) -> SynthesisResult:
        return self.speak_async(text, output_path=output_path).result()

    def speak_async(self, text: str, output_path: str | None = None) -> SpeechFuture:
        future = SpeechFuture()
        with self._pending_lock:
            self._pending_requests += 1
        self._request_queue.put(_SpeechRequest(text=text, output_path=output_path, future=future))
        return future

    def is_busy(self) -> bool:
        with self._pending_lock:
            return self._pending_requests > 0

    def _run_worker(self) -> None:
        while True:
            request = self._request_queue.get()
            if request is None:
                return
            try:
                if request.future.cancelled():
                    continue
                request.future.started_event.set()
                result = self._speak_now(request.text, output_path=request.output_path)
            except Exception as exc:
                request.future.set_exception(exc)
            else:
                request.future.set_result(result)
            finally:
                with self._pending_lock:
                    self._pending_requests = max(0, self._pending_requests - 1)

    def _speak_now(self, text: str, output_path: str | None = None) -> SynthesisResult:
        if self._tts_config.backend.lower().strip() == "say" and not self._tts_config.fx_enabled and output_path is None:
            return self._speak_with_say(text, output_path=output_path)

        backend = self._tts_config.backend.lower().strip()
        if backend == "silero":
            samples = self._synthesize_to_float_array(text)
            sample_rate = SAMPLE_RATE
            processed = apply_machine_spirit_fx(
                samples,
                sample_rate=sample_rate,
                enabled=self._tts_config.fx_enabled,
                lowpass_window=self._tts_config.fx_lowpass_window,
                highpass_window=self._tts_config.fx_highpass_window,
                bitcrush_bits=self._tts_config.fx_bitcrush_bits,
                mix=self._tts_config.fx_mix,
                gain=self._tts_config.fx_gain,
                presence=self._tts_config.fx_presence,
                ring_mod_hz=self._tts_config.fx_ring_mod_hz,
                ring_mod_mix=self._tts_config.fx_ring_mod_mix,
                echo_delay_ms=self._tts_config.fx_echo_delay_ms,
                echo_decay=self._tts_config.fx_echo_decay,
            )
            if self._tts_config.playback_speed > 0 and self._tts_config.playback_speed != 1.0:
                processed = _apply_playback_speed(processed, self._tts_config.playback_speed)
            if output_path is not None:
                sf.write(output_path, processed, sample_rate)
            sd.play(processed, sample_rate, device=self._voice_config.audio.output_device or None)
            sd.wait()
            return SynthesisResult(
                output_path=Path(output_path) if output_path else Path("silero-live-output"),
                backend="silero",
            )

        result = self.synthesize_to_wav(text, output_path=output_path)
        samples, sample_rate = sf.read(result.output_path, dtype="float32")
        processed = apply_machine_spirit_fx(
            samples,
            sample_rate=sample_rate,
            enabled=self._tts_config.fx_enabled,
            lowpass_window=self._tts_config.fx_lowpass_window,
            highpass_window=self._tts_config.fx_highpass_window,
            bitcrush_bits=self._tts_config.fx_bitcrush_bits,
            mix=self._tts_config.fx_mix,
            gain=self._tts_config.fx_gain,
            presence=self._tts_config.fx_presence,
            ring_mod_hz=self._tts_config.fx_ring_mod_hz,
            ring_mod_mix=self._tts_config.fx_ring_mod_mix,
            echo_delay_ms=self._tts_config.fx_echo_delay_ms,
            echo_decay=self._tts_config.fx_echo_decay,
        )
        if self._tts_config.playback_speed > 0 and self._tts_config.playback_speed != 1.0:
            processed = _apply_playback_speed(processed, self._tts_config.playback_speed)
        if self._tts_config.fx_enabled:
            sf.write(result.output_path, processed, sample_rate)
        sd.play(processed, sample_rate, device=self._voice_config.audio.output_device or None)
        sd.wait()
        return result

    def stop(self) -> None:
        sd.stop()
        if self._say_process is not None and self._say_process.poll() is None:
            self._say_process.terminate()
            try:
                self._say_process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                self._say_process.kill()
        self._say_process = None

    def _synthesize_with_say(self, text: str, output_path: str | None = None) -> SynthesisResult:
        say_bin = shutil.which("say")
        if not say_bin:
            raise RuntimeError("macOS `say` command not found")

        if output_path:
            target_path = Path(output_path)
        else:
            fd, temp_path = tempfile.mkstemp(suffix=".aiff")
            Path(temp_path).unlink(missing_ok=False)
            target_path = Path(temp_path)

        command = [say_bin]
        if self._tts_config.say_voice:
            command.extend(["-v", self._tts_config.say_voice])
        command.extend(["-o", str(target_path), text])
        subprocess.run(command, check=True, capture_output=True, text=True)
        return SynthesisResult(output_path=target_path, backend="say")

    def _synthesize_with_silero(self, text: str, output_path: str | None = None) -> SynthesisResult:
        model = self._get_model()
        chunks = _split_text_into_chunks(text, max_chars=900)
        if len(chunks) == 1:
            audio = model.apply_tts(
                text=text,
                speaker=self._tts_config.silero_voice,
                sample_rate=SAMPLE_RATE,
            )
        else:
            parts = []
            for chunk in chunks:
                chunk_audio = model.apply_tts(
                    text=chunk,
                    speaker=self._tts_config.silero_voice,
                    sample_rate=SAMPLE_RATE,
                )
                if isinstance(chunk_audio, torch.Tensor):
                    chunk_audio = chunk_audio.cpu().numpy()
                parts.append(chunk_audio)
            audio = np.concatenate(parts)
        if isinstance(audio, torch.Tensor):
            audio = audio.cpu().numpy()
        audio = _add_silence_padding(audio, SAMPLE_RATE)
        if output_path:
            target_path = Path(output_path)
        else:
            fd, temp_path = tempfile.mkstemp(suffix=".wav")
            Path(temp_path).unlink(missing_ok=False)
            target_path = Path(temp_path)
        sf.write(str(target_path), audio, SAMPLE_RATE)
        return SynthesisResult(output_path=target_path, backend="silero")

    def _synthesize_to_float_array(self, text: str) -> np.ndarray:
        model = self._get_model()
        chunks = _split_text_into_chunks(text, max_chars=900)
        if len(chunks) == 1:
            audio = model.apply_tts(
                text=text,
                speaker=self._tts_config.silero_voice,
                sample_rate=SAMPLE_RATE,
            )
        else:
            parts = []
            for chunk in chunks:
                chunk_audio = model.apply_tts(
                    text=chunk,
                    speaker=self._tts_config.silero_voice,
                    sample_rate=SAMPLE_RATE,
                )
                if isinstance(chunk_audio, torch.Tensor):
                    chunk_audio = chunk_audio.cpu().numpy()
                parts.append(np.squeeze(chunk_audio))
            audio = np.concatenate(parts)
        if isinstance(audio, torch.Tensor):
            audio = audio.cpu().numpy()
        audio = np.squeeze(audio)
        return _add_silence_padding(audio, SAMPLE_RATE).astype(np.float32)

    def _speak_with_say(self, text: str, output_path: str | None = None) -> SynthesisResult:
        say_bin = shutil.which("say")
        if not say_bin:
            raise RuntimeError("macOS `say` command not found")

        command = [say_bin]
        if self._tts_config.say_voice:
            command.extend(["-v", self._tts_config.say_voice])
        if output_path:
            command.extend(["-o", output_path])
        command.append(text)
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self._say_process = process
        stdout, stderr = process.communicate()
        self._say_process = None
        if process.returncode != 0:
            raise subprocess.CalledProcessError(process.returncode, command, output=stdout, stderr=stderr)
        return SynthesisResult(output_path=Path(output_path) if output_path else Path("say-live-output"), backend="say")


def _apply_playback_speed(samples: np.ndarray, speed: float) -> np.ndarray:
    if samples.size == 0 or speed <= 0:
        return samples
    if abs(speed - 1.0) < 1e-6:
        return samples

    input_length = samples.shape[0]
    output_length = max(1, int(round(input_length / speed)))
    source_index = np.linspace(0, input_length - 1, num=output_length, dtype=np.float32)
    base_index = np.arange(input_length, dtype=np.float32)

    if samples.ndim == 1:
        return np.interp(source_index, base_index, samples).astype(np.float32, copy=False)

    stretched_channels = [
        np.interp(source_index, base_index, samples[:, channel]).astype(np.float32, copy=False)
        for channel in range(samples.shape[1])
    ]
    return np.stack(stretched_channels, axis=1)


def _add_silence_padding(audio: np.ndarray, sample_rate: int) -> np.ndarray:
    silence_duration = 0.8
    silence_samples = int(silence_duration * sample_rate)
    silence = np.zeros(silence_samples, dtype=audio.dtype)
    return np.concatenate([audio, silence]).astype(np.float32, copy=False)


_SENTENCE_ENDERS = re.compile(r'(?<=[.!?…])\s+')


def _split_text_into_chunks(text: str, max_chars: int = 900) -> list[str]:
    parts = _SENTENCE_ENDERS.split(text)
    parts = [p for p in parts if p.strip()]
    if not parts:
        return [text]
    chunks: list[str] = []
    current = ""
    for part in parts:
        candidate = current + " " + part if current else part
        if len(candidate) > max_chars and current:
            chunks.append(current.strip())
            current = part
        else:
            current = candidate
    if current.strip():
        chunks.append(current.strip())
    return chunks if len(chunks) > 1 else [text]
