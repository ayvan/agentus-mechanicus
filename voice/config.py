from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


ROOT_DIR = Path(__file__).resolve().parent.parent
load_dotenv(ROOT_DIR / ".env")


def _get_str(name: str, default: str = "") -> str:
    value = os.getenv(name)
    return value if value is not None else default


def _get_int(name: str, default: int) -> int:
    value = os.getenv(name)
    if value is None or value == "":
        return default
    return int(value)


def _get_float(name: str, default: float) -> float:
    value = os.getenv(name)
    if value is None or value == "":
        return default
    return float(value)


def _get_optional_int(name: str) -> int | None:
    value = os.getenv(name)
    if value is None or value == "":
        return None
    return int(value)


def _get_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None or value == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _get_csv(name: str) -> tuple[str, ...]:
    value = os.getenv(name)
    if value is None or value.strip() == "":
        return ()
    return tuple(item.strip() for item in value.split(",") if item.strip())


@dataclass(frozen=True)
class LLMConfig:
    provider: str
    model: str
    base_url: str


@dataclass(frozen=True)
class OpenCodeConfig:
    url: str
    agent: str


@dataclass(frozen=True)
class WakeWordConfig:
    backend: str
    threshold: float
    model_paths: tuple[str, ...]
    builtin_models: tuple[str, ...]
    inference_frame_ms: int
    speech_listen_seconds: float
    speech_typo_tolerance_percent: float


@dataclass(frozen=True)
class WhisperConfig:
    model: str
    device: str
    compute_type: str
    language: str


@dataclass(frozen=True)
class RitualConfig:
    enabled: bool
    idle_minutes: int
    reply_timeout_seconds: int
    max_attempts: int


@dataclass(frozen=True)
class TTSConfig:
    backend: str
    voice: str
    output_sample_rate: int
    say_voice: str
    silero_language: str
    silero_model_id: str
    silero_voice: str
    playback_speed: float
    fx_enabled: bool
    fx_lowpass_window: int
    fx_highpass_window: int
    fx_bitcrush_bits: int
    fx_mix: float
    fx_gain: float
    fx_presence: float
    fx_ring_mod_hz: float
    fx_ring_mod_mix: float
    fx_echo_delay_ms: float
    fx_echo_decay: float


@dataclass(frozen=True)
class AudioConfig:
    input_device: str
    output_device: str
    sample_rate: int
    channels: int
    wakeword_listen_seconds: int
    request_listen_seconds: int
    vad_enabled: bool
    vad_mode: int
    vad_frame_ms: int
    vad_start_timeout_seconds: float
    vad_silence_seconds: float
    vad_followup_start_timeout_seconds: float
    vad_preroll_ms: int
    post_tts_cooldown_seconds: float


@dataclass(frozen=True)
class I18nConfig:
    language: str
    profile: str


@dataclass(frozen=True)
class VoiceConfig:
    root_dir: Path
    log_level: str
    opencode: OpenCodeConfig
    llm: LLMConfig
    wakeword: WakeWordConfig
    whisper: WhisperConfig
    ritual: RitualConfig
    tts: TTSConfig
    audio: AudioConfig
    i18n: I18nConfig


def load_config() -> VoiceConfig:
    voice_language = _normalize_voice_language(_get_str("VOICE_LANGUAGE", "en"))
    wakeword_model_paths = list(_get_csv("WAKEWORD_MODEL_PATHS"))
    legacy_wakeword_model_path = _get_str("WAKEWORD_MODEL_PATH", "")
    if legacy_wakeword_model_path:
        wakeword_model_paths.append(legacy_wakeword_model_path)

    llm_provider = _get_str("LLM_PROVIDER", "")
    llm_model = _get_str("LLM_MODEL", "")
    llm_base_url = _get_str("LLM_BASE_URL", "")

    if not llm_base_url:
        llm_base_url = "http://127.0.0.1:1234/v1"

    return VoiceConfig(
        root_dir=ROOT_DIR,
        log_level=_get_str("LOG_LEVEL", "INFO"),
        opencode=OpenCodeConfig(
            url=_get_str("OPENCODE_URL", "http://127.0.0.1:4096"),
            agent=_get_str("OPENCODE_AGENT", "machine-spirit"),
        ),
        llm=LLMConfig(
            provider=llm_provider,
            model=llm_model,
            base_url=llm_base_url,
        ),
        wakeword=WakeWordConfig(
            backend=_get_str("WAKEWORD_BACKEND", "auto"),
            threshold=_get_float("WAKEWORD_THRESHOLD", 0.5),
            model_paths=tuple(dict.fromkeys(wakeword_model_paths)),
            builtin_models=_get_csv("WAKEWORD_BUILTIN_MODELS"),
            inference_frame_ms=_get_int("WAKEWORD_INFERENCE_FRAME_MS", 80),
            speech_listen_seconds=_get_float("WAKEWORD_SPEECH_LISTEN_SECONDS", 4.0),
            speech_typo_tolerance_percent=_get_float("WAKEWORD_SPEECH_TYPO_TOLERANCE_PERCENT", 20.0),
        ),
        whisper=WhisperConfig(
            model=_get_str("WHISPER_MODEL", "small"),
            device=_get_str("WHISPER_DEVICE", "auto"),
            compute_type=_get_str("WHISPER_COMPUTE_TYPE", "default"),
            language=_get_str("WHISPER_LANGUAGE", voice_language),
        ),
        ritual=RitualConfig(
            enabled=_get_bool("WAKE_RITUAL_ENABLED", True),
            idle_minutes=_get_int("WAKE_RITUAL_IDLE_MINUTES", 10),
            reply_timeout_seconds=_get_int("RITUAL_REPLY_TIMEOUT_SECONDS", 5),
            max_attempts=_get_int("RITUAL_MAX_ATTEMPTS", 1),
        ),
        tts=TTSConfig(
            backend=_get_str("TTS_BACKEND", "silero"),
            voice=_get_str("TTS_VOICE", ""),
            output_sample_rate=_get_int("TTS_OUTPUT_SAMPLE_RATE", 22050),
            say_voice=_get_str("TTS_SAY_VOICE", ""),
            silero_language=_get_str("TTS_SILERO_LANGUAGE", _default_silero_language(voice_language)),
            silero_model_id=_get_str("TTS_SILERO_MODEL_ID", _default_silero_model_id(voice_language)),
            silero_voice=_get_str("TTS_SILERO_VOICE", _default_silero_voice(voice_language)),
            playback_speed=_get_float("TTS_PLAYBACK_SPEED", 0.94),
            fx_enabled=_get_bool("TTS_FX_ENABLED", False),
            fx_lowpass_window=_get_int("TTS_FX_LOWPASS_WINDOW", 9),
            fx_highpass_window=_get_int("TTS_FX_HIGHPASS_WINDOW", 41),
            fx_bitcrush_bits=_get_int("TTS_FX_BITCRUSH_BITS", 7),
            fx_mix=_get_float("TTS_FX_MIX", 0.22),
            fx_gain=_get_float("TTS_FX_GAIN", 1.1),
            fx_presence=_get_float("TTS_FX_PRESENCE", 1.15),
            fx_ring_mod_hz=_get_float("TTS_FX_RING_MOD_HZ", 36.0),
            fx_ring_mod_mix=_get_float("TTS_FX_RING_MOD_MIX", 0.08),
            fx_echo_delay_ms=_get_float("TTS_FX_ECHO_DELAY_MS", 42.0),
            fx_echo_decay=_get_float("TTS_FX_ECHO_DECAY", 0.18),
        ),
        audio=AudioConfig(
            input_device=_get_str("INPUT_DEVICE", ""),
            output_device=_get_str("OUTPUT_DEVICE", ""),
            sample_rate=_get_int("MIC_SAMPLE_RATE", 16000),
            channels=_get_int("MIC_CHANNELS", 1),
            wakeword_listen_seconds=_get_int("WAKEWORD_LISTEN_SECONDS", 8),
            request_listen_seconds=_get_int("REQUEST_LISTEN_SECONDS", 20),
            vad_enabled=_get_bool("REQUEST_VAD_ENABLED", True),
            vad_mode=_get_int("REQUEST_VAD_MODE", 2),
            vad_frame_ms=_get_int("REQUEST_VAD_FRAME_MS", 30),
            vad_start_timeout_seconds=_get_float("REQUEST_VAD_START_TIMEOUT_SECONDS", 4.0),
            vad_silence_seconds=_get_float("REQUEST_VAD_SILENCE_SECONDS", 2.0),
            vad_followup_start_timeout_seconds=_get_float("REQUEST_VAD_FOLLOWUP_START_TIMEOUT_SECONDS", 0.7),
            vad_preroll_ms=_get_int("REQUEST_VAD_PREROLL_MS", 300),
            post_tts_cooldown_seconds=_get_float("POST_TTS_COOLDOWN_SECONDS", 1.5),
        ),
        i18n=I18nConfig(
            language=voice_language,
            profile=_get_str("VOICE_PROFILE", _default_voice_profile(voice_language)),
        ),
    )


def _normalize_voice_language(value: str) -> str:
    normalized = (value or "").strip().lower()
    return normalized or "en"


def _default_voice_profile(language: str) -> str:
    return f"machine-spirit.{language}"


def _default_silero_language(language: str) -> str:
    if language in {"ru", "en", "de", "es", "fr"}:
        return language
    return "en"


def _default_silero_model_id(language: str) -> str:
    if language == "ru":
        return "v5_5_ru"
    return "v3_en"


def _default_silero_voice(language: str) -> str:
    if language == "ru":
        return "aidar"
    return "en_80"
