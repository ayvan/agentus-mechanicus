from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class RitualPhrases:
    prompts: tuple[str, ...]
    accepted: tuple[str, ...]
    success: tuple[str, ...]
    failure: tuple[str, ...]


@dataclass(frozen=True)
class WakeProfile:
    phrases: tuple[str, ...]


@dataclass(frozen=True)
class SpokenPhrases:
    info_ack_search: str
    info_ack_analysis: str
    action_plan_prefix: str
    request_capture: str
    processing: str
    request_not_recognized: str
    no_response: str
    loop_started: str
    loop_stopped: str


@dataclass(frozen=True)
class CliPhrases:
    dry_run_default_prompt: str
    tts_probe_default_text: str
    state_label: str
    request_label: str
    opencode_url_label: str
    opencode_agent_label: str
    lmstudio_base_url_label: str
    wake_ritual_enabled_label: str
    wake_ritual_idle_minutes_label: str
    input_devices_label: str
    output_devices_label: str
    language_label: str
    text_label: str
    segment_template: str
    no_wakeword_detections: str
    wakeword_detection_template: str
    tts_backend_label: str
    tts_output_label: str


@dataclass(frozen=True)
class SafetyProfile:
    dangerous_keywords: tuple[str, ...]
    confirmation_prompt: str
    confirmation_confirmed: str
    confirmation_cancelled: str
    confirmation_failed: str


@dataclass(frozen=True)
class ErrorPhrases:
    capture_failed: str
    agent_failed: str
    loop_recovered: str
    tts_failed: str


@dataclass(frozen=True)
class PersonaProfile:
    profile_name: str
    language: str
    persona_id: str
    persona_label: str
    spoken: SpokenPhrases
    cli: CliPhrases
    safety: SafetyProfile
    errors: ErrorPhrases
    wake: WakeProfile
    ritual: RitualPhrases


def load_persona_profile(profile_name: str, root_dir: Path) -> PersonaProfile:
    profile_path = _resolve_profile_path(profile_name, root_dir)
    payload = json.loads(profile_path.read_text(encoding="utf-8"))

    persona = payload.get("persona") or {}
    phrases = payload.get("phrases") or {}
    cli = payload.get("cli") or {}
    safety = payload.get("safety") or {}
    errors = payload.get("errors") or {}
    wake = payload.get("wake") or {}
    ritual = payload.get("ritual") or {}

    return PersonaProfile(
        profile_name=payload.get("name") or profile_path.stem,
        language=payload.get("language") or "ru",
        persona_id=persona.get("id") or "machine-spirit",
        persona_label=persona.get("label") or "Machine Spirit",
        spoken=SpokenPhrases(
            info_ack_search=_require_string(phrases, "info_ack_search", profile_path),
            info_ack_analysis=_require_string(phrases, "info_ack_analysis", profile_path),
            action_plan_prefix=_require_string(phrases, "action_plan_prefix", profile_path),
            request_capture=_require_string(phrases, "request_capture", profile_path),
            processing=_require_string(phrases, "processing", profile_path),
            request_not_recognized=_require_string(phrases, "request_not_recognized", profile_path),
            no_response=_require_string(phrases, "no_response", profile_path),
            loop_started=_require_string(phrases, "loop_started", profile_path),
            loop_stopped=_require_string(phrases, "loop_stopped", profile_path),
        ),
        cli=CliPhrases(
            dry_run_default_prompt=_require_string(cli, "dry_run_default_prompt", profile_path),
            tts_probe_default_text=_require_string(cli, "tts_probe_default_text", profile_path),
            state_label=_require_string(cli, "state_label", profile_path),
            request_label=_require_string(cli, "request_label", profile_path),
            opencode_url_label=_require_string(cli, "opencode_url_label", profile_path),
            opencode_agent_label=_require_string(cli, "opencode_agent_label", profile_path),
            lmstudio_base_url_label=_require_string(cli, "lmstudio_base_url_label", profile_path),
            wake_ritual_enabled_label=_require_string(cli, "wake_ritual_enabled_label", profile_path),
            wake_ritual_idle_minutes_label=_require_string(cli, "wake_ritual_idle_minutes_label", profile_path),
            input_devices_label=_require_string(cli, "input_devices_label", profile_path),
            output_devices_label=_require_string(cli, "output_devices_label", profile_path),
            language_label=_require_string(cli, "language_label", profile_path),
            text_label=_require_string(cli, "text_label", profile_path),
            segment_template=_require_string(cli, "segment_template", profile_path),
            no_wakeword_detections=_require_string(cli, "no_wakeword_detections", profile_path),
            wakeword_detection_template=_require_string(cli, "wakeword_detection_template", profile_path),
            tts_backend_label=_require_string(cli, "tts_backend_label", profile_path),
            tts_output_label=_require_string(cli, "tts_output_label", profile_path),
        ),
        safety=SafetyProfile(
            dangerous_keywords=_require_non_empty_strings(safety, "dangerous_keywords", profile_path),
            confirmation_prompt=_require_string(safety, "confirmation_prompt", profile_path),
            confirmation_confirmed=_require_string(safety, "confirmation_confirmed", profile_path),
            confirmation_cancelled=_require_string(safety, "confirmation_cancelled", profile_path),
            confirmation_failed=_require_string(safety, "confirmation_failed", profile_path),
        ),
        errors=ErrorPhrases(
            capture_failed=_require_string(errors, "capture_failed", profile_path),
            agent_failed=_require_string(errors, "agent_failed", profile_path),
            loop_recovered=_require_string(errors, "loop_recovered", profile_path),
            tts_failed=_require_string(errors, "tts_failed", profile_path),
        ),
        wake=WakeProfile(
            phrases=_require_non_empty_strings(wake, "phrases", profile_path),
        ),
        ritual=RitualPhrases(
            prompts=_require_non_empty_strings(ritual, "prompts", profile_path),
            accepted=_require_non_empty_strings(ritual, "accepted", profile_path),
            success=_require_non_empty_strings(ritual, "success", profile_path),
            failure=_require_non_empty_strings(ritual, "failure", profile_path),
        ),
    )


def _resolve_profile_path(profile_name: str, root_dir: Path) -> Path:
    candidate = Path(profile_name)
    if candidate.is_absolute():
        profile_path = candidate
    elif candidate.parts and len(candidate.parts) > 1:
        profile_path = (root_dir / candidate).resolve()
    else:
        profile_path = _profiles_dir() / f"{profile_name}.json"

    if not profile_path.is_file():
        raise FileNotFoundError(f"Persona profile not found: {profile_path}")
    return profile_path


def _profiles_dir() -> Path:
    return Path(__file__).resolve().parent / "profiles"


def _require_string(payload: dict, key: str, profile_path: Path) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Missing string '{key}' in persona profile: {profile_path}")
    return value.strip()


def _require_non_empty_strings(payload: dict, key: str, profile_path: Path) -> tuple[str, ...]:
    value = payload.get(key)
    if not isinstance(value, list) or not value:
        raise ValueError(f"Missing list '{key}' in persona profile: {profile_path}")

    items: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise ValueError(f"Invalid item in '{key}' for persona profile: {profile_path}")
        items.append(item.strip())
    return tuple(items)

