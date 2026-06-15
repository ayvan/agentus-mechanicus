from __future__ import annotations

import numpy as np


def apply_machine_spirit_fx(
    samples: np.ndarray,
    *,
    sample_rate: int,
    enabled: bool,
    lowpass_window: int,
    highpass_window: int,
    bitcrush_bits: int,
    mix: float,
    gain: float,
    presence: float,
    ring_mod_hz: float,
    ring_mod_mix: float,
    echo_delay_ms: float,
    echo_decay: float,
) -> np.ndarray:
    if not enabled:
        return samples

    mono_or_stereo = np.asarray(samples, dtype=np.float32)
    if mono_or_stereo.ndim == 1:
        return _process_channel(
            mono_or_stereo,
            lowpass_window=lowpass_window,
            highpass_window=highpass_window,
            bitcrush_bits=bitcrush_bits,
            mix=mix,
            gain=gain,
            presence=presence,
            sample_rate=sample_rate,
            ring_mod_hz=ring_mod_hz,
            ring_mod_mix=ring_mod_mix,
            echo_delay_ms=echo_delay_ms,
            echo_decay=echo_decay,
        )

    processed_channels = [
        _process_channel(
            mono_or_stereo[:, index],
            lowpass_window=lowpass_window,
            highpass_window=highpass_window,
            bitcrush_bits=bitcrush_bits,
            mix=mix,
            gain=gain,
            presence=presence,
            sample_rate=sample_rate,
            ring_mod_hz=ring_mod_hz,
            ring_mod_mix=ring_mod_mix,
            echo_delay_ms=echo_delay_ms,
            echo_decay=echo_decay,
        )
        for index in range(mono_or_stereo.shape[1])
    ]
    return np.stack(processed_channels, axis=1)


def _process_channel(
    samples: np.ndarray,
    *,
    lowpass_window: int,
    highpass_window: int,
    bitcrush_bits: int,
    mix: float,
    gain: float,
    presence: float,
    sample_rate: int,
    ring_mod_hz: float,
    ring_mod_mix: float,
    echo_delay_ms: float,
    echo_decay: float,
) -> np.ndarray:
    lowpass = _moving_average(samples, max(1, lowpass_window))
    body = _moving_average(samples, max(1, highpass_window))
    highpass = samples - body
    shaped = (0.68 * lowpass) + (presence * highpass)

    if ring_mod_hz > 0 and ring_mod_mix > 0 and sample_rate > 0:
        shaped = _apply_ring_mod(shaped, sample_rate=sample_rate, frequency_hz=ring_mod_hz, mix=ring_mod_mix)

    crushed = _bitcrush(shaped, max(2, bitcrush_bits))
    wet_mix = float(np.clip(mix, 0.0, 1.0))
    processed = ((1.0 - wet_mix) * shaped) + (wet_mix * crushed)
    if echo_delay_ms > 0 and echo_decay > 0 and sample_rate > 0:
        processed = _apply_echo(processed, sample_rate=sample_rate, delay_ms=echo_delay_ms, decay=echo_decay)
    processed *= gain

    peak = float(np.max(np.abs(processed))) if processed.size else 0.0
    if peak > 0.98:
        processed = processed * (0.98 / peak)
    return np.clip(processed, -1.0, 1.0).astype(np.float32, copy=False)


def _moving_average(samples: np.ndarray, window: int) -> np.ndarray:
    if window <= 1 or samples.size == 0:
        return samples.astype(np.float32, copy=False)
    kernel = np.ones(window, dtype=np.float32) / float(window)
    return np.convolve(samples, kernel, mode="same").astype(np.float32, copy=False)


def _bitcrush(samples: np.ndarray, bits: int) -> np.ndarray:
    levels = float((2**bits) - 1)
    normalized = (samples + 1.0) * 0.5
    quantized = np.round(np.clip(normalized, 0.0, 1.0) * levels) / levels
    return ((quantized * 2.0) - 1.0).astype(np.float32, copy=False)


def _apply_ring_mod(samples: np.ndarray, *, sample_rate: int, frequency_hz: float, mix: float) -> np.ndarray:
    time = np.arange(samples.size, dtype=np.float32) / float(sample_rate)
    carrier = np.sin(2.0 * np.pi * float(frequency_hz) * time).astype(np.float32, copy=False)
    modulated = samples * carrier
    wet_mix = float(np.clip(mix, 0.0, 1.0))
    return (((1.0 - wet_mix) * samples) + (wet_mix * modulated)).astype(np.float32, copy=False)


def _apply_echo(samples: np.ndarray, *, sample_rate: int, delay_ms: float, decay: float) -> np.ndarray:
    delay_samples = max(1, int(sample_rate * (delay_ms / 1000.0)))
    echoed = np.copy(samples)
    echoed[delay_samples:] += samples[:-delay_samples] * float(np.clip(decay, 0.0, 0.95))
    return echoed.astype(np.float32, copy=False)
