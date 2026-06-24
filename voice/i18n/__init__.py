from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class RitualPhrases:
    prompts: tuple[str, ...]
    accepted: tuple[str, ...]
    validation_examples: tuple[str, ...]
    success: tuple[str, ...]
    failure: tuple[str, ...]
    llm_validation_prompt_template: str
    normalization_aliases: dict[str, str]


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
    permission_needed: str
    permission_allowed: str
    permission_denied: str
    permission_denied_stopped: str
    permission_timeout_stopped: str
    operator_no_response_stopped: str
    ritual_failed: str
    tts_interrupted: str
    mic_monitor_started: str
    mic_monitor_stopped: str
    dashboard_loop_started: str


@dataclass(frozen=True)
class CliPhrases:
    dry_run_default_prompt: str
    tts_probe_default_text: str
    state_label: str
    request_label: str
    opencode_url_label: str
    opencode_agent_label: str
    llm_provider_label: str
    llm_model_label: str
    llm_base_url_label: str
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
    tts_warmup_probe_text: str


@dataclass(frozen=True)
class IntentPhrases:
    search_markers: tuple[str, ...]
    analysis_markers: tuple[str, ...]


@dataclass(frozen=True)
class DashboardPhrases:
    permission_modal_subtitle: str
    permission_tool_label: str
    permission_request_label: str
    permission_time_remaining_label: str
    permission_voice_hint: str
    reasoning_modal_subtitle: str
    text_input_placeholder: str
    message_operator_label: str
    permission_summary_tool: str
    permission_summary_action: str
    permission_summary_description: str
    permission_summary_risk: str
    permission_summary_fallback: str
    step_started: str
    step_finished: str
    waiting_conversation_session: str
    none_value: str
    yes_value: str
    no_value: str
    seconds_suffix: str
    permission_timeout_denied: str
    permission_denied_stopped: str
    operator_no_response_stopped: str
    permission_timeout_pending: str
    state_system_prefix: str
    wake_detected_template: str
    opencode_send_template: str
    session_snapshot_template: str
    reasoning_part_subtitle: str


@dataclass(frozen=True)
class SafetyProfile:
    dangerous_keywords: tuple[str, ...]
    confirmation_prompt: str
    confirmation_confirmed: str
    confirmation_cancelled: str
    confirmation_failed: str


@dataclass(frozen=True)
class ControlProfile:
    confirmation: tuple[str, ...]
    cancel: tuple[str, ...]
    permission_allow: tuple[str, ...]
    permission_deny: tuple[str, ...]
    interrupt: tuple[str, ...]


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
    intent: IntentPhrases
    dashboard: DashboardPhrases
    safety: SafetyProfile
    control: ControlProfile
    errors: ErrorPhrases
    wake: WakeProfile
    ritual: RitualPhrases


def load_persona_profile(profile_name: str, root_dir: Path) -> PersonaProfile:
    profile_path = _resolve_profile_path(profile_name, root_dir)
    payload = json.loads(profile_path.read_text(encoding="utf-8"))

    persona = payload.get("persona") or {}
    phrases = payload.get("phrases") or {}
    cli = payload.get("cli") or {}
    intent = payload.get("intent") or {}
    dashboard = payload.get("dashboard") or {}
    safety = payload.get("safety") or {}
    control = payload.get("control") or {}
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
            permission_needed=_require_string(phrases, "permission_needed", profile_path),
            permission_allowed=_require_string(phrases, "permission_allowed", profile_path),
            permission_denied=_require_string(phrases, "permission_denied", profile_path),
            permission_denied_stopped=_require_string(phrases, "permission_denied_stopped", profile_path),
            permission_timeout_stopped=_require_string(phrases, "permission_timeout_stopped", profile_path),
            operator_no_response_stopped=_require_string(phrases, "operator_no_response_stopped", profile_path),
            ritual_failed=_require_string(phrases, "ritual_failed", profile_path),
            tts_interrupted=_require_string(phrases, "tts_interrupted", profile_path),
            mic_monitor_started=_require_string(phrases, "mic_monitor_started", profile_path),
            mic_monitor_stopped=_require_string(phrases, "mic_monitor_stopped", profile_path),
            dashboard_loop_started=_require_string(phrases, "dashboard_loop_started", profile_path),
        ),
        cli=CliPhrases(
            dry_run_default_prompt=_require_string(cli, "dry_run_default_prompt", profile_path),
            tts_probe_default_text=_require_string(cli, "tts_probe_default_text", profile_path),
            state_label=_require_string(cli, "state_label", profile_path),
            request_label=_require_string(cli, "request_label", profile_path),
            opencode_url_label=_require_string(cli, "opencode_url_label", profile_path),
            opencode_agent_label=_require_string(cli, "opencode_agent_label", profile_path),
            llm_provider_label=_require_string(cli, "llm_provider_label", profile_path),
            llm_model_label=_require_string(cli, "llm_model_label", profile_path),
            llm_base_url_label=_require_string(cli, "llm_base_url_label", profile_path),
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
            tts_warmup_probe_text=_require_string(cli, "tts_warmup_probe_text", profile_path),
        ),
        intent=IntentPhrases(
            search_markers=_require_non_empty_strings(intent, "search_markers", profile_path),
            analysis_markers=_require_non_empty_strings(intent, "analysis_markers", profile_path),
        ),
        dashboard=DashboardPhrases(
            permission_modal_subtitle=_require_string(dashboard, "permission_modal_subtitle", profile_path),
            permission_tool_label=_require_string(dashboard, "permission_tool_label", profile_path),
            permission_request_label=_require_string(dashboard, "permission_request_label", profile_path),
            permission_time_remaining_label=_require_string(dashboard, "permission_time_remaining_label", profile_path),
            permission_voice_hint=_require_string(dashboard, "permission_voice_hint", profile_path),
            reasoning_modal_subtitle=_require_string(dashboard, "reasoning_modal_subtitle", profile_path),
            text_input_placeholder=_require_string(dashboard, "text_input_placeholder", profile_path),
            message_operator_label=_require_string(dashboard, "message_operator_label", profile_path),
            permission_summary_tool=_require_string(dashboard, "permission_summary_tool", profile_path),
            permission_summary_action=_require_string(dashboard, "permission_summary_action", profile_path),
            permission_summary_description=_require_string(dashboard, "permission_summary_description", profile_path),
            permission_summary_risk=_require_string(dashboard, "permission_summary_risk", profile_path),
            permission_summary_fallback=_require_string(dashboard, "permission_summary_fallback", profile_path),
            step_started=_require_string(dashboard, "step_started", profile_path),
            step_finished=_require_string(dashboard, "step_finished", profile_path),
            waiting_conversation_session=_require_string(dashboard, "waiting_conversation_session", profile_path),
            none_value=_require_string(dashboard, "none_value", profile_path),
            yes_value=_require_string(dashboard, "yes_value", profile_path),
            no_value=_require_string(dashboard, "no_value", profile_path),
            seconds_suffix=_require_string(dashboard, "seconds_suffix", profile_path),
            permission_timeout_denied=_require_string(dashboard, "permission_timeout_denied", profile_path),
            permission_denied_stopped=_require_string(dashboard, "permission_denied_stopped", profile_path),
            operator_no_response_stopped=_require_string(dashboard, "operator_no_response_stopped", profile_path),
            permission_timeout_pending=_require_string(dashboard, "permission_timeout_pending", profile_path),
            state_system_prefix=_require_string(dashboard, "state_system_prefix", profile_path),
            wake_detected_template=_require_string(dashboard, "wake_detected_template", profile_path),
            opencode_send_template=_require_string(dashboard, "opencode_send_template", profile_path),
            session_snapshot_template=_require_string(dashboard, "session_snapshot_template", profile_path),
            reasoning_part_subtitle=_require_string(dashboard, "reasoning_part_subtitle", profile_path),
        ),
        safety=SafetyProfile(
            dangerous_keywords=_require_non_empty_strings(safety, "dangerous_keywords", profile_path),
            confirmation_prompt=_require_string(safety, "confirmation_prompt", profile_path),
            confirmation_confirmed=_require_string(safety, "confirmation_confirmed", profile_path),
            confirmation_cancelled=_require_string(safety, "confirmation_cancelled", profile_path),
            confirmation_failed=_require_string(safety, "confirmation_failed", profile_path),
        ),
        control=ControlProfile(
            confirmation=_require_non_empty_strings(control, "confirmation", profile_path),
            cancel=_require_non_empty_strings(control, "cancel", profile_path),
            permission_allow=_require_non_empty_strings(control, "permission_allow", profile_path),
            permission_deny=_require_non_empty_strings(control, "permission_deny", profile_path),
            interrupt=_require_non_empty_strings(control, "interrupt", profile_path),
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
            validation_examples=_require_non_empty_strings(ritual, "validation_examples", profile_path),
            success=_require_non_empty_strings(ritual, "success", profile_path),
            failure=_require_non_empty_strings(ritual, "failure", profile_path),
            llm_validation_prompt_template=_require_string(ritual, "llm_validation_prompt_template", profile_path),
            normalization_aliases=_require_string_map(ritual, "normalization_aliases", profile_path),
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


def _require_string_map(payload: dict, key: str, profile_path: Path) -> dict[str, str]:
    value = payload.get(key)
    if not isinstance(value, dict) or not value:
        raise ValueError(f"Missing dict '{key}' in persona profile: {profile_path}")

    items: dict[str, str] = {}
    for map_key, map_value in value.items():
        if not isinstance(map_key, str) or not map_key.strip() or not isinstance(map_value, str) or not map_value.strip():
            raise ValueError(f"Invalid item in '{key}' for persona profile: {profile_path}")
        items[map_key.strip()] = map_value.strip()
    return items
