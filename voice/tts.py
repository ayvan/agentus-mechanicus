from __future__ import annotations

import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import sounddevice as sd
import soundfile as sf

from .config import VoiceConfig
from .fx import apply_machine_spirit_fx


@dataclass(frozen=True)
class SynthesisResult:
    output_path: Path
    backend: str


class TextToSpeechEngine:
    def __init__(self, config: VoiceConfig) -> None:
        self._voice_config = config
        self._tts_config = config.tts

    def synthesize_to_wav(self, text: str, output_path: str | None = None) -> SynthesisResult:
        backend = self._tts_config.backend.lower().strip()
        if backend == "say":
            return self._synthesize_with_say(text, output_path=output_path)
        if backend != "piper":
            raise RuntimeError(f"Unsupported TTS backend: {self._tts_config.backend}")

        piper_bin = _resolve_piper_bin(self._tts_config.piper_bin)
        if not self._tts_config.piper_model_path:
            raise RuntimeError("TTS_PIPER_MODEL_PATH is required for Piper synthesis")

        if output_path:
            target_path = Path(output_path)
        else:
            fd, temp_path = tempfile.mkstemp(suffix=".wav")
            Path(temp_path).unlink(missing_ok=False)
            target_path = Path(temp_path)

        command = [
            piper_bin,
            "--model",
            self._tts_config.piper_model_path,
            "--output_file",
            str(target_path),
        ]
        if self._tts_config.piper_config_path:
            command.extend(["--config", self._tts_config.piper_config_path])
        if self._tts_config.piper_speaker is not None:
            command.extend(["--speaker", str(self._tts_config.piper_speaker)])

        subprocess.run(command, input=text, text=True, check=True, capture_output=True)
        return SynthesisResult(output_path=target_path, backend="piper")

    def speak(self, text: str, output_path: str | None = None) -> SynthesisResult:
        if self._tts_config.backend.lower().strip() == "say" and not self._tts_config.fx_enabled and output_path is None:
            return self._speak_with_say(text, output_path=output_path)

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
        subprocess.run(command, check=True, capture_output=True, text=True)
        return SynthesisResult(output_path=Path(output_path) if output_path else Path("say-live-output"), backend="say")


def _resolve_piper_bin(configured_bin: str) -> str:
    resolved = shutil.which(configured_bin)
    if not resolved:
        raise RuntimeError("Piper binary not found. Set TTS_PIPER_BIN or install `piper`.")
    return resolved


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
