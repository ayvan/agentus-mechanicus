from __future__ import annotations

import argparse
import json
import logging
from logging.handlers import RotatingFileHandler
import os
import random
import requests
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from datetime import datetime
from queue import Queue, Empty
from pathlib import Path

from .audio_io import (
    RecordedAudio,
    concatenate_recordings,
    concatenate_recordings_with_silence,
    iter_input_frames,
    list_input_devices,
    list_output_devices,
    record_seconds,
    record_until_silence,
    save_wav,
)
from .config import VoiceConfig, load_config
from .i18n import load_persona_profile
from .opencode_client import OpenCodePermissionRequired, OpenCodeSessionClient
from .state import BridgeContext, BridgeState, is_valid_ritual_reply, matches_any_phrase, normalize_phrase
from .stt import WhisperTranscriber
from .tts import TextToSpeechEngine
from .wakeword import WakeWordDetection, WakeWordDetector
from . import web_server as ws_evt


LOGGER = logging.getLogger("machine_spirit.bridge")

_PERMISSION_DEADLINE_SECONDS = 30.0
_PERMISSION_POLL_SLICE_SECONDS = 3.0

# ── Dashboard event emitter via HTTP POST ──

_DASHBOARD_URL = "http://127.0.0.1:8765/api/event"
_dashboard_http = requests.Session()
_dashboard_http.headers.update({"Content-Type": "application/json"})




# ── Dashboard event emitter via HTTP POST ──

_DASHBOARD_URL = "http://127.0.0.1:8765/api/event"
_dashboard_http = requests.Session()
_dashboard_http.headers.update({"Content-Type": "application/json"})

# ── Text command input — single FIFO channel from WebSocket clients ──

_text_command_queue: "Queue[str] | None" = None
_dashboard_tts_queue: "Queue[str] | None" = None
# Reference to the active loop TTS engine so dashboard directives can be
# spoken immediately without waiting for the loop to return to IDLE.
_active_tts_engine: "TextToSpeechEngine | None" = None


def _queue_text_command(text: str) -> None:
    """Push a text command into the bridge's input queue. Non-blocking — drop if full."""
    LOGGER.info("Text command queued from WS client (queue_size=%d): %s",
                _text_command_queue.qsize() if _text_command_queue else 0, repr(text))
    if _text_command_queue is not None:
        try:
            _text_command_queue.put_nowait(text)
        except Exception:
            LOGGER.info("Text command dropped — queue full")


def _dequeue_text_command() -> str | None:
    """Non-blocking dequeue. Returns the oldest pending text command, or None."""
    if _text_command_queue is None:
        return None
    try:
        while True:
            return _text_command_queue.get_nowait()
    except Empty:
        return None


def _queue_dashboard_tts(text: str) -> None:
    LOGGER.info(
        "Dashboard TTS queued (queue_size=%d): %s",
        _dashboard_tts_queue.qsize() if _dashboard_tts_queue else 0,
        repr(text),
    )
    # Speak immediately in the background so the directive is heard when the
    # modal appears instead of after the loop returns to IDLE.
    engine = _active_tts_engine
    if engine is not None and not engine.is_busy():
        LOGGER.info("Speaking dashboard TTS directive immediately: %s", repr(text))
        _speak_text_background(engine, text)
        return

    if _dashboard_tts_queue is not None:
        try:
            _dashboard_tts_queue.put_nowait(text)
        except Exception:
            LOGGER.info("Dashboard TTS dropped — queue full")


def _dequeue_dashboard_tts() -> str | None:
    if _dashboard_tts_queue is None:
        return None
    try:
        while True:
            return _dashboard_tts_queue.get_nowait()
    except Empty:
        return None


def _has_dashboard_tts() -> bool:
    return _dashboard_tts_queue is not None and not _dashboard_tts_queue.empty()


def _has_text_commands() -> bool:
    """Check if there are pending text commands without removing them."""
    return _text_command_queue is not None and not _text_command_queue.empty()



class _TextCommandInterrupt(Exception):
    """Raised to break out of blocking wakeword wait when text command arrives."""
    def __init__(self, text: str):
        self.text = text


def _emit_dashboard(event_type: str, data: dict | None = None) -> None:
    """Send event to dashboard via HTTP POST (works across processes)."""
    try:
        _dashboard_http.post(_DASHBOARD_URL, json={"type": event_type, "data": data or {}}, timeout=0.5)
    except Exception:
        LOGGER.info("Dashboard POST failed for %s — is HTTP server on 8765 running?", event_type)


def _emit_session_snapshot(context: BridgeContext, reason: str) -> None:
    _emit_dashboard(
        "session_snapshot",
        {
            "reason": reason,
            "conversation_session": context.conversation_session_id,
            "ritual_session": context.ritual_session_id,
            "pending_permission_session": context.pending_permission_session_id,
            "pending_permission_request": context.pending_permission_request_id,
            "pending_permission_deadline_epoch_ms": context.pending_permission_deadline_epoch_ms,
            "state": context.state.value,
        },
    )


def _arm_permission_deadline(context: BridgeContext) -> float:
    """Start the permission countdown and store a wall-clock deadline.

    Returns the monotonic deadline used by the backend reply loop. The
    wall-clock value (epoch ms) is what we hand to the dashboard so that a
    page reload restores the same countdown instead of restarting 30s.
    """
    context.pending_permission_deadline_epoch_ms = int(time.time() * 1000) + int(
        _PERMISSION_DEADLINE_SECONDS * 1000
    )
    return time.monotonic() + _PERMISSION_DEADLINE_SECONDS


def _collect_post_permission_response(
    context: BridgeContext,
    client: OpenCodeSessionClient,
    session_id: str,
    *,
    worker_timeout_seconds: float,
    fallback_timeout_seconds: float | None,
    return_empty_on_timeout: bool,
):
    """Get the assistant answer after a permission was resolved.

    The prompt was delivered by a background worker whose blocking /message call
    returns the final answer once the run completes. We collect that result
    first; only if the worker has no usable result do we fall back to polling
    the session via continue_after_permission(). This avoids the race where the
    worker already had the answer but continue_after_permission() waited for a
    new message that never came and returned empty.
    """
    worker = context.pending_prompt_worker
    worker_result = client.await_worker_result(worker, worker_timeout_seconds)
    if worker_result is not None and worker_result.response_text:
        context.pending_prompt_worker = None
        return worker_result

    # Worker gave nothing usable — fall back to polling. This may raise
    # OpenCodePermissionRequired if another permission gate appears.
    result = client.continue_after_permission(
        session_id=session_id,
        prompt_message_id=context.pending_prompt_message_id,
        timeout_seconds=fallback_timeout_seconds,
        return_empty_on_timeout=return_empty_on_timeout,
    )
    # If polling produced nothing but the worker did (even if we considered it
    # empty earlier), prefer whatever has text.
    if not result.response_text and worker_result is not None and worker_result.response_text:
        context.pending_prompt_worker = None
        return worker_result
    context.pending_prompt_worker = None
    return result


def configure_logging(config: VoiceConfig) -> None:
    log_level = getattr(logging, config.log_level.upper(), logging.INFO)
    log_format = "%(asctime)s %(levelname)s %(name)s: %(message)s"
    root_logger = logging.getLogger()
    root_logger.setLevel(log_level)
    root_logger.handlers.clear()

    console_handler = logging.StreamHandler()
    console_handler.setLevel(log_level)
    console_handler.setFormatter(logging.Formatter(log_format))
    root_logger.addHandler(console_handler)

    runtime_log_path = config.root_dir / "machine_spirit_runtime.log"
    file_handler = RotatingFileHandler(runtime_log_path, maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    file_handler.setLevel(log_level)
    file_handler.setFormatter(logging.Formatter(log_format))
    root_logger.addHandler(file_handler)

    LOGGER.info("Runtime logging configured: file=%s level=%s", runtime_log_path, config.log_level.upper())


def create_context() -> BridgeContext:
    config = load_config()
    configure_logging(config)
    profile = load_persona_profile(config.i18n.profile, config.root_dir)
    LOGGER.info("Loaded persona profile: %s", profile.profile_name)
    return BridgeContext(config=config, profile=profile)


def perform_ritual_check(context: BridgeContext, ritual_reply: str | None = None) -> tuple[bool, str | None]:
    context.set_state(BridgeState.WAKE_DETECTED)

    if not context.should_require_ritual():
        context.set_state(BridgeState.RECORDING_REQUEST)
        return True, None

    context.set_state(BridgeState.RITUAL_REQUIRED)
    prompt = random.choice(context.ritual_phrases.prompts)
    context.last_ritual_prompt = prompt

    if ritual_reply is None:
        context.set_state(BridgeState.RITUAL_LISTENING)
        return False, prompt

    context.set_state(BridgeState.RITUAL_LISTENING)
    ritual_valid = _evaluate_ritual_reply(context, ritual_reply)
    if ritual_valid:
        context.set_state(BridgeState.RITUAL_VALIDATED)
        success = random.choice(context.ritual_phrases.success)
        context.last_ritual_success = success
        context.ritual_attempts = 0
        return True, success

    context.set_state(BridgeState.RITUAL_FAILED)
    failure = random.choice(context.ritual_phrases.failure)
    context.last_ritual_failure = failure
    context.ritual_attempts += 1
    return False, failure


def _evaluate_ritual_reply(context: BridgeContext, ritual_reply: str) -> bool:
    accepted_phrases = context.ritual_phrases.accepted
    aliases = context.ritual_phrases.normalization_aliases
    normalization_rules = ", ".join(f"{src} -> {dst}" for src, dst in aliases.items())
    validation_examples = ", ".join(f"«{example}»" for example in context.ritual_phrases.validation_examples)
    prompt = context.ritual_phrases.llm_validation_prompt_template.format(
        ritual_reply=ritual_reply,
        normalization_rules=normalization_rules,
        validation_examples=validation_examples,
    )
    try:
        client = OpenCodeSessionClient(context.config)
        session_id = client.ensure_session(context.ritual_session_id)
        context.ritual_session_id = session_id
        _emit_session_snapshot(context, "ritual_session_ready")
        result = client.prompt(session_id, prompt)
        response_text = result.response_text.strip()
        json_start = response_text.find("{")
        json_end = response_text.rfind("}") + 1
        if json_start >= 0 and json_end > json_start:
            json_str = response_text[json_start:json_end]
            parsed = json.loads(json_str)
            valid = parsed.get("valid", False)
            reason = parsed.get("reason", "")
            LOGGER.info("LLM ritual evaluation: valid=%s reason=%s", valid, reason)
            return bool(valid)
    except Exception as exc:
        LOGGER.warning("LLM ritual evaluation failed, falling back to string match: %s", exc)
    accepted_normalized = {normalize_phrase(p) for p in accepted_phrases}
    reply_normalized = normalize_phrase(ritual_reply)
    reply_canonical = _apply_ritual_aliases(reply_normalized, aliases)
    accepted_canonical = {_apply_ritual_aliases(p, aliases) for p in accepted_normalized}
    fallback_valid = reply_normalized in accepted_normalized or reply_canonical in accepted_canonical
    LOGGER.info("Fallback string ritual check: valid=%s reply=%s", fallback_valid, reply_normalized)
    return fallback_valid


def run_opencode_request(
    context: BridgeContext,
    prompt: str,
    max_retries: int = 0,
) -> tuple[str, str | None]:
    context.set_state(BridgeState.WAITING_AGENT)
    client = OpenCodeSessionClient(context.config)
    session_id = client.ensure_session(context.conversation_session_id)
    context.conversation_session_id = session_id
    _emit_session_snapshot(context, "conversation_session_ready")
    LOGGER.info("Running OpenCode request via session API: prompt_chars=%s session=%s", len(prompt), session_id)
    _emit_dashboard(
        "opencode_send",
        {
            "prompt": prompt,
            "session": session_id,
            "session_kind": "conversation",
        },
    )

    attempt = 0
    while True:
        try:
            result = client.prompt_with_permissions(session_id, prompt)
        except requests.RequestException as exc:
            raise RuntimeError(f"OpenCode session API request failed: {exc}") from exc
        except OpenCodePermissionRequired as exc:
            context.set_state(BridgeState.AWAITING_PERMISSION)
            context.pending_permission_request_id = exc.request.request_id
            context.pending_permission_payload = exc.request.payload
            context.pending_permission_session_id = exc.request.session_id
            context.pending_prompt_message_id = exc.request.prompt_message_id
            context.pending_prompt_worker = exc.worker
            _emit_permission_request(exc.request.request_id, exc.request.session_id, exc.request.payload)
            _emit_session_snapshot(context, "permission_requested")
            raise

        response_text = _resolve_agent_response_text(context, result.response_text, result.raw_payload)
        for part in result.raw_payload.get("parts") or []:
            _emit_dashboard("opencode_part", {"part": part})
        _emit_dashboard(
            "opencode_done",
            {
                "response": response_text,
                "session": result.session_id,
                "info": result.raw_payload.get("info") or {},
                "attempt": attempt + 1,
            },
        )

        if response_text:
            return response_text, result.session_id

        attempt += 1
        if attempt <= max_retries and _should_retry_empty_agent_response(result):
            retry_delay = 1.0 + attempt * 0.5
            LOGGER.warning(
                "Empty agent response on attempt %d/%d; retrying in %.1fs",
                attempt,
                max_retries,
                retry_delay,
            )
            time.sleep(retry_delay)
            continue

        if attempt <= max_retries:
            LOGGER.info(
                "Empty agent response will not be retried because OpenCode already completed tool activity: session=%s",
                result.session_id,
            )

        return response_text, result.session_id


def _should_retry_empty_agent_response(result) -> bool:
    finish = str((result.raw_payload.get("info") or {}).get("finish") or "").strip().lower()
    if finish == "tool-calls":
        return False

    for part in result.raw_payload.get("parts") or []:
        if not isinstance(part, dict):
            continue
        if part.get("type") != "tool":
            continue
        state = part.get("state") or {}
        if isinstance(state, dict) and state.get("status") in {"error", "completed", "running"}:
            return False

    return True


def _resolve_agent_response_text(context: BridgeContext, response_text: str, raw_payload: dict) -> str:
    if response_text:
        return response_text

    tool_error = _extract_tool_error_message(raw_payload)
    if not tool_error:
        return response_text

    normalized_error = tool_error.lower()
    if "permission" in normalized_error and "reject" in normalized_error:
        return context.profile.spoken.permission_denied_stopped
    if "permission" in normalized_error and (
        "timed out" in normalized_error
        or "timeout" in normalized_error
        or "did not respond" in normalized_error
    ):
        return context.profile.spoken.permission_timeout_stopped

    return response_text


def _extract_tool_error_message(raw_payload: dict) -> str:
    for part in raw_payload.get("parts") or []:
        if not isinstance(part, dict) or part.get("type") != "tool":
            continue
        state = part.get("state") or {}
        if not isinstance(state, dict):
            continue
        error = state.get("error")
        if isinstance(error, str) and error.strip():
            return error.strip()
    return ""


def _clear_pending_permission(context: BridgeContext) -> None:
    context.pending_permission_request_id = None
    context.pending_permission_payload = None
    context.pending_permission_session_id = None
    context.pending_permission_deadline_epoch_ms = None
    context.pending_prompt_message_id = None
    context.pending_prompt_worker = None
    _emit_session_snapshot(context, "permission_cleared")


def _emit_permission_request(
    request_id: str,
    session_id: str,
    request: dict,
    deadline_epoch_ms: int | None = None,
) -> None:
    _emit_dashboard(
        "permission_request",
        {
            "session": session_id,
            "request_id": request_id,
            "request": request,
            "tool": request.get("tool") or request.get("name"),
            "deadline_epoch_ms": deadline_epoch_ms,
        },
    )


def _emit_permission_status(request_id: str, session_id: str, status: str, reply: str | None = None) -> None:
    payload = {"request_id": request_id, "session": session_id, "status": status}
    if reply is not None:
        payload["reply"] = reply
    _emit_dashboard("permission_status", payload)


def resolve_pending_permission(
    context: BridgeContext,
    transcriber: WhisperTranscriber,
    tts_engine: TextToSpeechEngine,
) -> tuple[bool, tuple[str, str] | None]:
    client = OpenCodeSessionClient(context.config)
    deadline = _arm_permission_deadline(context)
    announced = False
    # Re-emit the request now that the wall-clock deadline is armed so the
    # dashboard can render the same countdown the backend enforces and a page
    # reload can restore it from the snapshot.
    if context.pending_permission_request_id and context.pending_permission_session_id:
        _emit_permission_request(
            context.pending_permission_request_id,
            context.pending_permission_session_id,
            context.pending_permission_payload or {},
            deadline_epoch_ms=context.pending_permission_deadline_epoch_ms,
        )
        _emit_session_snapshot(context, "permission_deadline_armed")
    while True:
        request_id = context.pending_permission_request_id
        session_id = context.pending_permission_session_id or context.conversation_session_id
        if not request_id or not session_id:
            raise RuntimeError("Pending permission state is incomplete")

        permission = client.get_pending_permission(session_id, request_id=request_id)
        if permission is None:
            LOGGER.info("Pending permission already resolved by another channel: session=%s request=%s", session_id, request_id)
            try:
                result = _collect_post_permission_response(
                    context,
                    client,
                    session_id,
                    worker_timeout_seconds=_PERMISSION_DEADLINE_SECONDS,
                    fallback_timeout_seconds=_PERMISSION_DEADLINE_SECONDS,
                    return_empty_on_timeout=True,
                )
            except OpenCodePermissionRequired as exc:
                context.set_state(BridgeState.AWAITING_PERMISSION)
                context.pending_permission_request_id = exc.request.request_id
                context.pending_permission_payload = exc.request.payload
                context.pending_permission_session_id = exc.request.session_id
                context.pending_prompt_message_id = exc.request.prompt_message_id or context.pending_prompt_message_id
                if exc.worker is not None:
                    context.pending_prompt_worker = exc.worker
                deadline = _arm_permission_deadline(context)
                _emit_permission_request(
                    exc.request.request_id,
                    exc.request.session_id,
                    exc.request.payload,
                    deadline_epoch_ms=context.pending_permission_deadline_epoch_ms,
                )
                _emit_session_snapshot(context, "permission_requested")
                announced = False
                continue

            _clear_pending_permission(context)
            finish = (result.raw_payload.get("info") or {}).get("finish")
            if finish == "timeout-without-response" and not result.raw_payload.get("parts"):
                _emit_permission_status(request_id, session_id, "resolved_elsewhere")
                return False, None
            context.set_state(BridgeState.WAITING_AGENT)
            response_text = _resolve_agent_response_text(context, result.response_text, result.raw_payload)
            for part in result.raw_payload.get("parts") or []:
                _emit_dashboard("opencode_part", {"part": part})
            _emit_dashboard(
                "opencode_done",
                {
                    "response": response_text,
                    "session": result.session_id,
                    "session_kind": "conversation",
                    "info": result.raw_payload.get("info") or {},
                },
            )
            return True, (response_text, result.session_id)

        context.set_state(BridgeState.LISTENING_CONTROL)
        if not announced:
            _speak_text(tts_engine, context.profile.spoken.permission_needed)
            announced = True
        if context.config.audio.post_tts_cooldown_seconds > 0:
            time.sleep(context.config.audio.post_tts_cooldown_seconds)

        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                LOGGER.info("Permission reply timed out: session=%s request=%s", session_id, request_id)
                _emit_permission_status(request_id, session_id, "timeout")
                reply_result = client.reply_permission(
                    session_id=session_id,
                    request_id=request_id,
                    allow=False,
                    tolerate_closed=True,
                )
                if reply_result is not None:
                    _emit_permission_status(request_id, session_id, "denied", "timeout")
                    try:
                        client.abort(session_id, tolerate_missing=True)
                        _emit_permission_status(request_id, session_id, "aborted", "timeout")
                    except Exception as exc:
                        LOGGER.warning("Abort after permission timeout failed: %s", exc)
                _clear_pending_permission(context)
                _speak_text(tts_engine, context.profile.spoken.operator_no_response_stopped)
                return False, None

            capture_timeout = min(
                float(context.config.ritual.reply_timeout_seconds),
                _PERMISSION_POLL_SLICE_SECONDS,
                remaining,
            )
            control_reply = _capture_short_reply(context, transcriber, capture_timeout)
            if not control_reply.strip():
                permission = client.get_pending_permission(session_id, request_id=request_id)
                if permission is None:
                    break
                continue
            normalized_reply = normalize_phrase(control_reply)
            LOGGER.info("Permission reply transcribed: %s", control_reply)

            if matches_any_phrase(normalized_reply, context.profile.control.permission_allow):
                allow = True
                break
            if (
                matches_any_phrase(normalized_reply, context.profile.control.permission_deny)
                or matches_any_phrase(normalized_reply, context.profile.control.interrupt)
            ):
                allow = False
                break

            _emit_permission_status(request_id, session_id, "unrecognized", control_reply)
            _speak_text(tts_engine, context.profile.safety.confirmation_failed)

        if not control_reply.strip():
            continue

        reply_result = client.reply_permission(
            session_id=session_id,
            request_id=request_id,
            allow=allow,
            tolerate_closed=True,
        )
        if reply_result is None:
            LOGGER.info("Permission reply race lost to another channel: session=%s request=%s", session_id, request_id)
            continue
        _emit_permission_status(request_id, session_id, "allowed" if allow else "denied", control_reply)
        _emit_session_snapshot(context, "permission_replied")
        _speak_text(tts_engine, context.profile.spoken.permission_allowed if allow else context.profile.spoken.permission_denied)

        try:
            result = _collect_post_permission_response(
                context,
                client,
                session_id,
                worker_timeout_seconds=12.0 if not allow else _PERMISSION_DEADLINE_SECONDS,
                fallback_timeout_seconds=12.0 if not allow else None,
                return_empty_on_timeout=not allow,
            )
        except OpenCodePermissionRequired as exc:
            context.set_state(BridgeState.AWAITING_PERMISSION)
            context.pending_permission_request_id = exc.request.request_id
            context.pending_permission_payload = exc.request.payload
            context.pending_permission_session_id = exc.request.session_id
            context.pending_prompt_message_id = exc.request.prompt_message_id or context.pending_prompt_message_id
            if exc.worker is not None:
                context.pending_prompt_worker = exc.worker
            deadline = _arm_permission_deadline(context)
            _emit_permission_request(
                exc.request.request_id,
                exc.request.session_id,
                exc.request.payload,
                deadline_epoch_ms=context.pending_permission_deadline_epoch_ms,
            )
            _emit_session_snapshot(context, "permission_requested")
            announced = False
            continue

        _clear_pending_permission(context)
        context.set_state(BridgeState.WAITING_AGENT)
        response_text = _resolve_agent_response_text(context, result.response_text, result.raw_payload)
        for part in result.raw_payload.get("parts") or []:
            _emit_dashboard("opencode_part", {"part": part})
        _emit_dashboard(
            "opencode_done",
            {
                "response": response_text,
                "session": result.session_id,
                "session_kind": "conversation",
                "info": result.raw_payload.get("info") or {},
            },
        )
        return allow, (response_text, result.session_id)


def run_dry(context: BridgeContext, prompt: str, ritual_reply: str | None) -> int:
    allowed, message = perform_ritual_check(context, ritual_reply=ritual_reply)
    print(f"{context.profile.cli.state_label}={context.state.value}")
    if message:
        print(message)
    if not allowed:
        return 1

    context.pending_request_text = prompt
    context.set_state(BridgeState.TRANSCRIBING_REQUEST)
    print(f"{context.profile.cli.request_label}={prompt}")
    print(f"{context.profile.cli.opencode_url_label}={context.config.opencode.url}")
    print(f"{context.profile.cli.opencode_agent_label}={context.config.opencode.agent}")
    print(f"{context.profile.cli.llm_provider_label}={context.config.llm.provider}")
    print(f"{context.profile.cli.llm_model_label}={context.config.llm.model}")
    print(f"{context.profile.cli.llm_base_url_label}={context.config.llm.base_url}")
    print(f"{context.profile.cli.wake_ritual_enabled_label}={context.config.ritual.enabled}")
    print(f"{context.profile.cli.wake_ritual_idle_minutes_label}={context.config.ritual.idle_minutes}")
    return 0


def run_probe(context: BridgeContext, prompt: str, ritual_reply: str | None) -> int:
    allowed, message = perform_ritual_check(context, ritual_reply=ritual_reply)
    if message:
        print(message)
    if not allowed:
        return 1

    context.mark_successful_interaction(datetime.now())
    context.pending_request_text = prompt
    LOGGER.info("Running probe mode: prompt_chars=%s", len(prompt))
    response_text, session_id = run_opencode_request(context, prompt)
    context.conversation_session_id = session_id
    _emit_session_snapshot(context, "probe_complete")
    context.last_response_text = response_text
    context.set_state(BridgeState.SPEAKING_RESPONSE)
    print(response_text)
    return 0


def run_list_devices(context: BridgeContext) -> int:
    print(f"{context.profile.cli.input_devices_label}:")
    for device in list_input_devices():
        print(f"- {device['index']}: {device['name']}")
    print(f"{context.profile.cli.output_devices_label}:")
    for device in list_output_devices():
        print(f"- {device['index']}: {device['name']}")
    return 0


def run_record_and_transcribe(context: BridgeContext, duration_seconds: float, save_path: str | None) -> int:
    context.set_state(BridgeState.RECORDING_REQUEST)
    recorded_audio = record_seconds(context.config.audio, duration_seconds)
    LOGGER.info("Recorded %.2f seconds of audio", recorded_audio.duration_seconds)

    if save_path:
        save_wav(recorded_audio, save_path)
        LOGGER.info("Saved recording to %s", save_path)

    context.set_state(BridgeState.TRANSCRIBING_REQUEST)
    transcriber = WhisperTranscriber(context.config.whisper)
    result = transcriber.transcribe_audio(recorded_audio)

    print(f"{context.profile.cli.language_label}={result.language}")
    print(f"{context.profile.cli.text_label}={result.text}")
    for segment in result.segments:
        print(
            context.profile.cli.segment_template.format(
                start=segment.start,
                end=segment.end,
                text=segment.text,
            )
        )
    return 0


def run_wakeword_probe(context: BridgeContext, duration_seconds: float, save_path: str | None) -> int:
    context.set_state(BridgeState.RECORDING_REQUEST)
    recorded_audio = record_seconds(context.config.audio, duration_seconds)
    LOGGER.info("Recorded %.2f seconds for wakeword probe", recorded_audio.duration_seconds)

    if save_path:
        save_wav(recorded_audio, save_path)
        LOGGER.info("Saved wakeword probe recording to %s", save_path)

    detector = WakeWordDetector(context.config.wakeword)
    detections = detector.predict_audio(recorded_audio)
    if not detections:
        print(context.profile.cli.no_wakeword_detections)
        return 0

    for detection in detections:
        print(
            context.profile.cli.wakeword_detection_template.format(
                name=detection.name,
                score=detection.score,
                threshold=detection.threshold,
                triggered=detection.triggered,
            )
        )
    return 0


def run_tts_probe(context: BridgeContext, text: str, output_path: str | None) -> int:
    context.set_state(BridgeState.SPEAKING_RESPONSE)
    if output_path:
        output_dir = Path(output_path).parent
        if str(output_dir) not in {"", "."}:
            os.makedirs(output_dir, exist_ok=True)
    engine = TextToSpeechEngine(context.config)
    result = engine.speak(text, output_path=output_path)
    print(f"{context.profile.cli.tts_backend_label}={result.backend}")
    print(f"{context.profile.cli.tts_output_label}={result.output_path}")
    return 0


def run_mic_monitor(context: BridgeContext, duration_seconds: float) -> int:
    frame_count = max(1, int(context.config.audio.sample_rate * 0.1))
    max_frames = max(1, int(duration_seconds / 0.1))
    LOGGER.info(
        "Starting microphone monitor: duration=%.2fs sample_rate=%s frame_count=%s",
        duration_seconds,
        context.config.audio.sample_rate,
        frame_count,
    )
    print(context.profile.spoken.mic_monitor_started)
    frame_stream = iter_input_frames(context.config.audio, frame_count)
    try:
        for frame_index, frame in enumerate(frame_stream, start=1):
            peak = _peak_level(frame)
            rms = _rms_level(frame)
            meter = _build_level_meter(peak)
            print(f"frame={frame_index:04d} peak={peak:.4f} rms={rms:.4f} {meter}")
            if frame_index >= max_frames:
                break
    finally:
        frame_stream.close()
    print(context.profile.spoken.mic_monitor_stopped)
    return 0


def run_loop(context: BridgeContext) -> int:
    global _active_tts_engine
    transcriber = WhisperTranscriber(context.config.whisper)
    detector = WakeWordDetector(context.config.wakeword) if _wake_backend(context) == "openwakeword" else None
    tts_engine = TextToSpeechEngine(context.config)
    _active_tts_engine = tts_engine

    _warmup_tts(context, tts_engine)

    LOGGER.info(
        "Starting Machine Spirit loop: wake_backend=%s wake window=%ss request max=%ss ritual=%s vad=%s",
        _wake_backend(context),
        context.config.audio.wakeword_listen_seconds,
        context.config.audio.request_listen_seconds,
        context.config.ritual.enabled,
        context.config.audio.vad_enabled,
    )
    print(context.profile.spoken.loop_started)
    LOGGER.info("Voice loop entered")
    _emit_dashboard("state_change", {"state": "loop_start"})
    _emit_dashboard("state_change", {"state": context.profile.spoken.dashboard_loop_started})

    try:
        while True:
            try:
                context.set_state(BridgeState.IDLE)
                context.reset_pending_request()
                _emit_dashboard("state_change", {"state": BridgeState.IDLE.value})

                if _has_dashboard_tts():
                    if tts_engine.is_busy():
                        time.sleep(0.05)
                        continue
                    dashboard_tts = _dequeue_dashboard_tts()
                    if dashboard_tts:
                        LOGGER.info("Speaking dashboard TTS directive: %s", repr(dashboard_tts))
                        _speak_text_background(tts_engine, dashboard_tts)
                        continue

                # Check for pending text commands from WebSocket clients
                if _has_text_commands():
                    text_cmd = _dequeue_text_command()
                    LOGGER.info("Text command dequeued via castigatoris input: %s", repr(text_cmd))
                    _emit_dashboard("text_input_echo", {"text": text_cmd})
                    context.set_state(BridgeState.WAKE_DETECTED)
                    if _process_text_command(context, transcriber, tts_engine, text_cmd):
                        continue
                    # After processing, loop back to IDLE (ritual check happens at top of next iteration via perform_ritual_check)
                    continue

                try:
                    top_detection = _wait_for_wake_activation(context, detector, transcriber)
                except _TextCommandInterrupt as exc:
                    text_cmd = exc.text
                    LOGGER.info("Text command intercepted during wakeword wait: %s", repr(text_cmd))
                    _emit_dashboard("text_input_echo", {"text": text_cmd})
                    context.set_state(BridgeState.WAKE_DETECTED)
                    if _process_text_command(context, transcriber, tts_engine, text_cmd):
                        continue

                _emit_dashboard("wake_detected", {"name": top_detection.name, "score": top_detection.score, "backend": _wake_backend(context)})
                LOGGER.info(
                    "Wake activation detected: backend=%s name=%s score=%.4f",
                    _wake_backend(context),
                    top_detection.name,
                    top_detection.score,
                )

                if not _handle_ritual_if_needed(context, transcriber, tts_engine):
                    continue

                context.mark_successful_interaction(datetime.now())
                _speak_text(tts_engine, context.profile.spoken.request_capture)
                cooldown = context.config.audio.post_tts_cooldown_seconds
                if cooldown > 0:
                    LOGGER.info("Post-TTS cooldown: %.2fs before request capture", cooldown)
                    time.sleep(cooldown)
                request_text = _capture_request_text(context, transcriber)
                if not request_text:
                    _speak_text(tts_engine, context.profile.spoken.request_not_recognized)
                    continue

                LOGGER.info("Transcribed request: %s", request_text)
                _emit_dashboard("request_transcribed", {"text": request_text})
                _announce_request_handling(context, tts_engine, request_text)
                LOGGER.info("Sending to agent: %s", request_text)
                try:
                    response_text, session_id = run_opencode_request(
                        context, request_text, max_retries=2
                    )
                except OpenCodePermissionRequired:
                    allowed, permission_response = resolve_pending_permission(context, transcriber, tts_engine)
                    if not allowed:
                        continue
                    response_text, session_id = permission_response or ("", context.conversation_session_id)

                context.conversation_session_id = session_id
                _emit_session_snapshot(context, "conversation_response_ready")
                context.last_response_text = response_text
                context.set_state(BridgeState.SPEAKING_RESPONSE)

                if not response_text:
                    response_text = context.profile.spoken.no_response

                LOGGER.info("Agent response: %s", response_text)
                print(response_text)
                _speak_text_interruptible(context, tts_engine, transcriber, response_text)
                context.mark_successful_interaction(datetime.now())
            except KeyboardInterrupt:
                raise
            except Exception as exc:
                _handle_loop_exception(context, tts_engine, exc)
                _emit_dashboard("error", {"message": str(exc)})
                if detector is not None:
                    detector.reset()
                time.sleep(0.4)
    except KeyboardInterrupt:
        print(context.profile.spoken.loop_stopped)
        return 0


def _handle_ritual_if_needed(
    context: BridgeContext,
    transcriber: WhisperTranscriber,
    tts_engine: TextToSpeechEngine,
    text_reply: str | None = None,
) -> bool:
    allowed, message = perform_ritual_check(context, ritual_reply=None)
    if allowed:
        LOGGER.info("Ritual check bypassed: no ritual required")
        return True
    if message:
        LOGGER.info("Ritual required: prompt=%s", message)
        _emit_dashboard("ritual_prompt", {"prompt": message})
        _speak_text(tts_engine, message)

    if context.config.audio.post_tts_cooldown_seconds > 0:
        LOGGER.info("Post-TTS cooldown before ritual capture: %.2fs", context.config.audio.post_tts_cooldown_seconds)
        time.sleep(context.config.audio.post_tts_cooldown_seconds)

    # Use provided text reply (from castigatoris input) or fall back to audio capture
    if text_reply is not None:
        LOGGER.info("Ritual reply from castigatoris input: %s", text_reply)
    elif context.config.audio.vad_enabled:
        ritual_audio = record_until_silence(
            _build_ritual_audio_config(context.config.audio, float(context.config.ritual.reply_timeout_seconds))
        )
        result = transcriber.transcribe_audio(ritual_audio)
        text_reply = result.text.strip()
        LOGGER.info("Ritual reply transcribed: %s", text_reply)
    else:
        ritual_audio = record_seconds(context.config.audio, float(context.config.ritual.reply_timeout_seconds))
        result = transcriber.transcribe_audio(ritual_audio)
        text_reply = result.text.strip()
        LOGGER.info("Ritual reply transcribed (fixed timeout): %s", text_reply)

    allowed, message = perform_ritual_check(context, ritual_reply=text_reply)
    if message:
        _speak_text(tts_engine, message)
    if allowed:
        context.mark_successful_interaction(datetime.now())
    return allowed


def _process_text_command(
    context: BridgeContext,
    transcriber: WhisperTranscriber,
    tts_engine: TextToSpeechEngine,
    text_cmd: str,
) -> bool:
    """Process a text command from castigatoris input.

    Returns True if the command was handled (loop should continue).
    Performs ritual check if needed — if ritual required, waits for NEW text reply.
    If no ritual needed, processes cmd as normal command.
    """
    LOGGER.info("Processing text command via castigatoris: %s", text_cmd)

    # First: check if ritual is even needed (without providing a reply)
    allowed, prompt_message = perform_ritual_check(context, ritual_reply=None)
    if not allowed and prompt_message:
        # Ritual required — emit prompt and wait for NEW input as answer
        LOGGER.info("Ritual required for text command: %s", repr(text_cmd))
        _emit_dashboard("ritual_prompt", {"prompt": prompt_message})
        _speak_text(tts_engine, prompt_message)

        if context.config.audio.post_tts_cooldown_seconds > 0:
            time.sleep(context.config.audio.post_tts_cooldown_seconds)

        # Wait for ritual reply from castigatoris input (not audio!)
        LOGGER.info("Waiting for text ritual reply...")
        ritual_reply = _wait_for_text_ritual_reply(transcriber, tts_engine, context, timeout_seconds=10.0)
        if not ritual_reply:
            LOGGER.warning("No ritual reply received via castigatoris input — rejecting")
            _emit_dashboard("ritual_result", {"reply": "(timeout)", "valid": False})
            return True

        LOGGER.info("Text ritual reply received: %s", ritual_reply)
        allowed, message = perform_ritual_check(context, ritual_reply=ritual_reply)
        if not allowed:
            LOGGER.info("Ritual failed for text command — rejecting")
            _emit_dashboard("ritual_result", {"reply": ritual_reply, "valid": False})
            _speak_text(tts_engine, message or context.profile.spoken.ritual_failed)
            return True

        # Ritual passed — speak success message and emit result
        LOGGER.info("Ritual passed for text command: %s", message or "")
        _emit_dashboard("ritual_result", {"reply": ritual_reply, "valid": True})
        if message:
            _speak_text(tts_engine, message)

        # Ritual passed — now process the ORIGINAL command
        context.mark_successful_interaction(datetime.now())
    elif allowed and prompt_message:
        # Ritual passed with a success message (e.g., welcome phrase)
        if prompt_message:
            _speak_text(tts_engine, prompt_message)

    # No ritual or ritual passed — process the original text_cmd as command
    _announce_request_handling(context, tts_engine, text_cmd)
    LOGGER.info("Sending to agent: %s", text_cmd)
    try:
        response_text, session_id = run_opencode_request(
            context, text_cmd, max_retries=2
        )
    except OpenCodePermissionRequired:
        allowed_perm, permission_response = resolve_pending_permission(context, transcriber, tts_engine)
        if not allowed_perm:
            return True
        response_text, session_id = permission_response or ("", context.conversation_session_id)

    context.conversation_session_id = session_id
    _emit_session_snapshot(context, "conversation_response_ready")
    context.last_response_text = response_text
    context.set_state(BridgeState.SPEAKING_RESPONSE)

    if not response_text:
        response_text = context.profile.spoken.no_response

    LOGGER.info("Agent response: %s", response_text)
    print(response_text)
    _speak_text_interruptible(context, tts_engine, transcriber, response_text)
    context.mark_successful_interaction(datetime.now())
    LOGGER.info("_process_text_command DONE for: %s", repr(text_cmd))
    return True


def _wait_for_text_ritual_reply(
    transcriber: WhisperTranscriber,
    tts_engine: TextToSpeechEngine,
    context: BridgeContext,
    timeout_seconds: float = 10.0,
) -> str | None:
    """Wait for a ritual reply from castigatoris text input."""
    import time as _time

    start_time = _time.time()
    poll_interval = 0.25

    while True:
        elapsed = _time.time() - start_time
        remaining = max(0, timeout_seconds - elapsed)
        if remaining <= 0:
            LOGGER.info("Text ritual reply timed out")
            return None

        cmd = _dequeue_text_command()
        if cmd is not None:
            LOGGER.info("Received text ritual reply via castigatoris: %s", repr(cmd))
            return cmd

        # Audio fallback as last resort
        try:
            audio_config = _build_ritual_audio_config(context.config.audio, min(remaining, 3.0))
            if context.config.audio.vad_enabled:
                recorded_audio = record_until_silence(audio_config)
            else:
                recorded_audio = record_seconds(context.config.audio, min(remaining, 5.0))

            if recorded_audio.duration_seconds > 0:
                result = transcriber.transcribe_audio(recorded_audio)
                reply_text = result.text.strip()
                if reply_text:
                    LOGGER.info("Received ritual reply via audio fallback: %s", repr(reply_text))
                    return reply_text
        except Exception as exc:
            LOGGER.debug("Audio fallback skipped: %s", exc)

        _time.sleep(poll_interval)


def _capture_request_text(context: BridgeContext, transcriber: WhisperTranscriber) -> str:
    context.set_state(BridgeState.RECORDING_REQUEST)
    LOGGER.info("Capturing request audio: vad_enabled=%s", context.config.audio.vad_enabled)
    if context.config.audio.vad_enabled:
        request_text = _capture_request_text_vad(context, transcriber)
        context.pending_request_text = request_text
        LOGGER.info(
            "Request transcription complete: text_chars=%s text=%s",
            len(context.pending_request_text or ""),
            context.pending_request_text,
        )
        return context.pending_request_text or ""

    recorded_audio = record_seconds(context.config.audio, context.config.audio.request_listen_seconds)
    context.set_state(BridgeState.TRANSCRIBING_REQUEST)
    result = transcriber.transcribe_audio(recorded_audio)
    context.pending_request_text = result.text.strip()
    LOGGER.info(
        "Request transcription complete: text_chars=%s duration=%.2fs text=%s",
        len(context.pending_request_text or ""),
        recorded_audio.duration_seconds,
        context.pending_request_text,
    )
    return context.pending_request_text or ""


def _capture_request_text_vad(context: BridgeContext, transcriber: WhisperTranscriber) -> str:
    audio_config = context.config.audio
    request_deadline = time.monotonic() + float(audio_config.request_listen_seconds)
    followup_timeout_seconds = max(
        audio_config.vad_followup_start_timeout_seconds,
        audio_config.vad_preroll_ms / 1000.0,
        0.6,
    )
    recent_fragments: list[RecordedAudio] = []

    while True:
        remaining = request_deadline - time.monotonic()
        if remaining <= 0:
            LOGGER.info("Request capture window expired: fragments=%s", len(recent_fragments))
            break

        start_timeout_seconds = (
            audio_config.vad_start_timeout_seconds
            if not recent_fragments
            else min(followup_timeout_seconds, remaining)
        )
        fragment_audio_config = _clone_audio_config_with_capture_limits(
            audio_config,
            listen_seconds=remaining,
            start_timeout_seconds=start_timeout_seconds,
        )
        recorded_audio = record_until_silence(fragment_audio_config)
        if recorded_audio.duration_seconds <= 0:
            if not recent_fragments:
                LOGGER.info("Request capture produced no speech fragments")
                return ""
            LOGGER.info("Request follow-up fragment window closed after %s fragments", len(recent_fragments))
            break

        recent_fragments.append(recorded_audio)
        LOGGER.info(
            "Request fragment captured: fragments=%s fragment_duration=%.2fs cumulative_raw_duration=%.2fs",
            len(recent_fragments),
            recorded_audio.duration_seconds,
            sum(fragment.duration_seconds for fragment in recent_fragments),
        )

    if not recent_fragments:
        return ""

    context.set_state(BridgeState.TRANSCRIBING_REQUEST)
    combined_audio = concatenate_recordings_with_silence(recent_fragments, silence_seconds=0.25)
    result = transcriber.transcribe_audio(combined_audio)
    final_text = result.text.strip()
    LOGGER.info(
        "Request transcription finalized: fragments=%s combined_duration=%.2fs text=%s",
        len(recent_fragments),
        combined_audio.duration_seconds,
        final_text,
    )
    return final_text


def _announce_request_handling(
    context: BridgeContext,
    tts_engine: TextToSpeechEngine,
    request_text: str,
) -> None:
    if _is_search_like_request(context, request_text):
        LOGGER.info("Request classified as search-like")
        _speak_text_background(tts_engine, context.profile.spoken.info_ack_search)
        return
    if _is_analysis_like_request(context, request_text):
        LOGGER.info("Request classified as analysis-like")
        _speak_text_background(tts_engine, context.profile.spoken.info_ack_analysis)
        return
    LOGGER.info("Request classified as action-like")
    _speak_text_background(tts_engine, context.profile.spoken.action_plan_prefix)


def _is_search_like_request(context: BridgeContext, request_text: str) -> bool:
    normalized_request = normalize_phrase(request_text)
    return any(marker in normalized_request for marker in context.profile.intent.search_markers)


def _is_analysis_like_request(context: BridgeContext, request_text: str) -> bool:
    normalized_request = normalize_phrase(request_text)
    return any(marker in normalized_request for marker in context.profile.intent.analysis_markers)


def _capture_short_reply(context: BridgeContext, transcriber: WhisperTranscriber, timeout_seconds: float) -> str:
    short_audio_config = _build_ritual_audio_config(context.config.audio, timeout_seconds)
    LOGGER.info("Capturing short reply: timeout=%.2fs vad_enabled=%s", timeout_seconds, context.config.audio.vad_enabled)
    if context.config.audio.vad_enabled:
        recorded_audio = record_until_silence(short_audio_config)
    else:
        recorded_audio = record_seconds(short_audio_config, timeout_seconds)
    result = transcriber.transcribe_audio(recorded_audio)
    LOGGER.info("Short reply transcription complete: text_chars=%s", len(result.text.strip()))
    return result.text.strip()


def _wait_for_wakeword(context: BridgeContext, detector: WakeWordDetector):
    frame_count = detector.frame_sample_count(context.config.audio.sample_rate)
    LOGGER.info(
        "Waiting for wakeword: sample_rate=%s frame_count=%s threshold=%.3f",
        context.config.audio.sample_rate,
        frame_count,
        context.config.wakeword.threshold,
    )
    frame_stream = iter_input_frames(context.config.audio, frame_count)
    frame_index = 0
    try:
        for frame in frame_stream:
            # Check for pending text commands during wakeword monitoring
            if _has_text_commands():
                LOGGER.info("Text command received while waiting for wakeword — switching to castigatoris input")
                cmd = _dequeue_text_command()
                if cmd:
                    raise _TextCommandInterrupt(cmd)
            frame_index += 1
            if frame_index % 50 == 0:
                LOGGER.debug("Wakeword stream heartbeat: frames=%s peak=%.4f rms=%.4f", frame_index, _peak_level(frame), _rms_level(frame))
            detections = detector.predict_frame(frame, context.config.audio.sample_rate)
            triggered = [item for item in detections if item.triggered]
            if not triggered:
                continue
            top_detection = max(triggered, key=lambda item: item.score)
            LOGGER.info(
                "Wakeword triggered: frame=%s name=%s score=%.4f peak=%.4f rms=%.4f",
                frame_index,
                top_detection.name,
                top_detection.score,
                _peak_level(frame),
                _rms_level(frame),
            )
            detector.reset()
            return top_detection
    finally:
        frame_stream.close()


def _wait_for_wake_activation(
    context: BridgeContext,
    detector: WakeWordDetector | None,
    transcriber: WhisperTranscriber,
) -> WakeWordDetection:
    if _wake_backend(context) == "speech":
        return _wait_for_speech_wake_phrase(context, transcriber)
    if detector is None:
        raise RuntimeError("Wakeword detector is not initialized")
    return _wait_for_wakeword(context, detector)


def _wait_for_speech_wake_phrase(context: BridgeContext, transcriber: WhisperTranscriber) -> WakeWordDetection:
    wake_audio_config = _build_ritual_audio_config(
        context.config.audio,
        context.config.wakeword.speech_listen_seconds,
    )
    previous_fragment: RecordedAudio | None = None
    LOGGER.info(
        "Waiting for speech wake phrase: listen_seconds=%.2f phrases=%s",
        context.config.wakeword.speech_listen_seconds,
        list(context.profile.wake.phrases),
    )
    while True:
        # Check for pending text commands during speech wake wait
        if _has_text_commands():
            LOGGER.info("Text command received during speech wake wait — switching to castigatoris input")
            cmd = _dequeue_text_command()
            if cmd:
                raise _TextCommandInterrupt(cmd)

        if context.config.audio.vad_enabled:
            recorded_audio = record_until_silence(wake_audio_config)
        else:
            recorded_audio = record_seconds(wake_audio_config, context.config.wakeword.speech_listen_seconds)

        if recorded_audio.duration_seconds <= 0:
            previous_fragment = None
            LOGGER.info("Speech wake capture returned empty audio; continuing")
            continue

        fragments_to_transcribe = [recorded_audio]
        if previous_fragment is not None and previous_fragment.duration_seconds > 0:
            fragments_to_transcribe.insert(0, previous_fragment)
        combined_audio = concatenate_recordings(fragments_to_transcribe)
        result = transcriber.transcribe_audio(combined_audio)
        wake_text = result.text.strip()
        normalized_wake_text = normalize_phrase(wake_text)
        LOGGER.info(
            "Speech wake transcription: fragments=%s combined_duration=%.2fs text=%s",
            len(fragments_to_transcribe),
            combined_audio.duration_seconds,
            wake_text,
        )
        matched_phrase = _match_wake_phrase(
            normalized_wake_text,
            context.profile.wake.phrases,
            context.config.wakeword.speech_typo_tolerance_percent,
        )
        if not matched_phrase:
            previous_fragment = recorded_audio
            LOGGER.info("Speech wake phrase did not match configured phrases")
            continue

        LOGGER.info("Speech wake phrase matched: %s", matched_phrase)
        return WakeWordDetection(name=matched_phrase, score=1.0, threshold=1.0)


def _build_ritual_audio_config(audio_config, reply_timeout_seconds: float):
    return _clone_audio_config_with_capture_limits(
        audio_config,
        listen_seconds=reply_timeout_seconds,
        start_timeout_seconds=reply_timeout_seconds,
    )


def _clone_audio_config_with_capture_limits(audio_config, listen_seconds: float, start_timeout_seconds: float):
    return audio_config.__class__(
        input_device=audio_config.input_device,
        output_device=audio_config.output_device,
        sample_rate=audio_config.sample_rate,
        channels=audio_config.channels,
        wakeword_listen_seconds=audio_config.wakeword_listen_seconds,
        request_listen_seconds=max(1, int(listen_seconds)),
        vad_enabled=audio_config.vad_enabled,
        vad_mode=audio_config.vad_mode,
        vad_frame_ms=audio_config.vad_frame_ms,
        vad_start_timeout_seconds=max(audio_config.vad_frame_ms / 1000.0, start_timeout_seconds),
        vad_silence_seconds=audio_config.vad_silence_seconds,
        vad_followup_start_timeout_seconds=audio_config.vad_followup_start_timeout_seconds,
        vad_preroll_ms=audio_config.vad_preroll_ms,
        post_tts_cooldown_seconds=audio_config.post_tts_cooldown_seconds,
    )


def _wake_backend(context: BridgeContext) -> str:
    backend = context.config.wakeword.backend.strip().lower()
    if backend in {"speech", "openwakeword"}:
        return backend
    if context.config.wakeword.model_paths or context.config.wakeword.builtin_models:
        return "openwakeword"
    return "speech"


def _match_wake_phrase(
    normalized_text: str,
    phrases: tuple[str, ...],
    typo_tolerance_percent: float,
) -> str | None:
    best_match: tuple[str, int, int, float, str, int] | None = None
    exact_matches: list[tuple[str, int]] = []
    for phrase in phrases:
        normalized_phrase = normalize_phrase(phrase)
        if not normalized_phrase:
            continue
        if normalized_phrase in normalized_text:
            exact_matches.append((phrase, len(normalized_phrase)))
            continue

        allowed_typos = _allowed_wake_phrase_typos(normalized_phrase, typo_tolerance_percent)
        distance, candidate = _best_wake_phrase_substring_distance(
            normalized_text,
            normalized_phrase,
            allowed_typos,
        )
        if distance > allowed_typos:
            continue

        distance_percent = (distance / len(normalized_phrase)) * 100.0

        if best_match is None or distance < best_match[1] or (
            distance == best_match[1] and distance_percent < best_match[3]
        ) or (
            distance == best_match[1] and distance_percent == best_match[3] and len(normalized_phrase) > best_match[2]
        ):
            best_match = (phrase, distance, len(normalized_phrase), distance_percent, candidate, allowed_typos)

    if exact_matches:
        exact_match = max(exact_matches, key=lambda item: item[1])
        return exact_match[0]

    if best_match is None:
        return None

    LOGGER.info(
        "Speech wake phrase fuzzy matched: phrase=%s candidate=%s distance=%s allowed_typos=%s",
        best_match[0],
        best_match[4],
        best_match[1],
        best_match[5],
    )
    return best_match[0]


def _allowed_wake_phrase_typos(normalized_phrase: str, typo_tolerance_percent: float) -> int:
    tolerance = max(0.0, typo_tolerance_percent)
    return int((len(normalized_phrase) * tolerance) / 100.0)


def _best_wake_phrase_substring_distance(
    normalized_text: str,
    normalized_phrase: str,
    allowed_typos: int,
) -> tuple[int, str]:
    if not normalized_text:
        return len(normalized_phrase), ""

    phrase_length = len(normalized_phrase)
    min_candidate_length = max(1, phrase_length - allowed_typos)
    max_candidate_length = phrase_length + allowed_typos

    if len(normalized_text) <= max_candidate_length:
        return _damerau_levenshtein_distance(normalized_text, normalized_phrase), normalized_text

    best_distance: int | None = None
    best_candidate = normalized_text[:phrase_length]

    for candidate_length in range(min_candidate_length, max_candidate_length + 1):
        if candidate_length > len(normalized_text):
            continue
        last_start = len(normalized_text) - candidate_length
        for start in range(last_start + 1):
            candidate = normalized_text[start : start + candidate_length]
            distance = _damerau_levenshtein_distance(candidate, normalized_phrase)
            if best_distance is None or distance < best_distance:
                best_distance = distance
                best_candidate = candidate
                if distance == 0:
                    return 0, best_candidate

    return best_distance or 0, best_candidate


def _damerau_levenshtein_distance(left: str, right: str) -> int:
    left_length = len(left)
    right_length = len(right)
    if left_length == 0:
        return right_length
    if right_length == 0:
        return left_length

    distances = [[0] * (right_length + 1) for _ in range(left_length + 1)]
    for left_index in range(left_length + 1):
        distances[left_index][0] = left_index
    for right_index in range(right_length + 1):
        distances[0][right_index] = right_index

    for left_index in range(1, left_length + 1):
        for right_index in range(1, right_length + 1):
            substitution_cost = 0 if left[left_index - 1] == right[right_index - 1] else 1
            distances[left_index][right_index] = min(
                distances[left_index - 1][right_index] + 1,
                distances[left_index][right_index - 1] + 1,
                distances[left_index - 1][right_index - 1] + substitution_cost,
            )

            if (
                left_index > 1
                and right_index > 1
                and left[left_index - 1] == right[right_index - 2]
                and left[left_index - 2] == right[right_index - 1]
            ):
                distances[left_index][right_index] = min(
                    distances[left_index][right_index],
                    distances[left_index - 2][right_index - 2] + 1,
                )

    return distances[left_length][right_length]


def _handle_loop_exception(context: BridgeContext, tts_engine: TextToSpeechEngine, exc: Exception) -> None:
    LOGGER.exception("Loop iteration failed: %s", exc)
    context.set_state(BridgeState.ERROR)
    error_message = context.profile.errors.capture_failed
    if isinstance(exc, RuntimeError):
        lowered = str(exc).lower()
        if "opencode" in lowered or "json event" in lowered:
            error_message = context.profile.errors.agent_failed
    _speak_text(tts_engine, error_message)
    print(context.profile.errors.loop_recovered)


def _speak_text(tts_engine: TextToSpeechEngine, text: str) -> None:
    if not text.strip():
        return
    LOGGER.info("Speaking text: chars=%s", len(text))
    _emit_dashboard("tts_start", {"text": text})
    try:
        tts_engine.speak_async(text).result()
    except Exception as exc:
        LOGGER.exception("TTS playback failed: %s", exc)
        print(text)
        _emit_dashboard("error", {"message": f"TTS failed: {exc}"})
    else:
        _emit_dashboard("tts_done", {})


def _speak_text_background(tts_engine: TextToSpeechEngine, text: str) -> None:
    if not text.strip():
        return
    LOGGER.info("Queueing background speech: chars=%s", len(text))
    _emit_dashboard("tts_start", {"text": text})
    future = tts_engine.speak_async(text)

    def _finish_callback(done_future) -> None:
        try:
            done_future.result()
        except Exception as exc:
            LOGGER.exception("Background TTS playback failed: %s", exc)
            print(text)
            _emit_dashboard("error", {"message": f"TTS failed: {exc}"})
        else:
            _emit_dashboard("tts_done", {})

    future.add_done_callback(_finish_callback)


def _speak_text_interruptible(
    context: BridgeContext,
    tts_engine: TextToSpeechEngine,
    transcriber: WhisperTranscriber,
    text: str,
) -> None:
    if not text.strip():
        return

    context.tts_interrupt_requested = False
    stop_event = threading.Event()
    tts_error: list[Exception] = []
    _emit_dashboard("tts_start", {"text": text})
    future = tts_engine.speak_async(text)

    def _run_tts() -> None:
        try:
            future.result()
        except Exception as exc:  # pragma: no cover - defensive, _speak_text already handles most failures
            tts_error.append(exc)
        finally:
            stop_event.set()

    tts_thread = threading.Thread(target=_run_tts, daemon=True)
    tts_thread.start()

    # Do not start interrupt listening until this request actually begins playback.
    wait_started_deadline = time.monotonic() + 5.0
    while not stop_event.is_set() and not future.started_event.is_set() and time.monotonic() < wait_started_deadline:
        time.sleep(0.01)

    if not future.started_event.is_set():
        LOGGER.info("TTS interrupt listener skipped waiting phase: playback did not start before deadline")

    while not stop_event.is_set():
        try:
            reply = _capture_short_reply(context, transcriber, 1.5)
        except Exception:
            continue
        if not reply.strip():
            continue
        if matches_any_phrase(reply, context.profile.control.interrupt):
            LOGGER.info("TTS interrupted by control phrase: %s", reply)
            context.tts_interrupt_requested = True
            context.set_state(BridgeState.INTERRUPTING_TTS)
            tts_engine.stop()
            _emit_dashboard("tts_interrupted", {"reason": reply})
            if context.pending_permission_request_id and context.pending_permission_session_id:
                try:
                    OpenCodeSessionClient(context.config).reply_permission(
                        session_id=context.pending_permission_session_id,
                        request_id=context.pending_permission_request_id,
                        allow=False,
                        tolerate_closed=True,
                    )
                    _emit_permission_status(
                        context.pending_permission_request_id,
                        context.pending_permission_session_id,
                        "denied",
                        reply,
                    )
                    _clear_pending_permission(context)
                except Exception as exc:
                    LOGGER.warning("Failed to deny pending permission during TTS interrupt: %s", exc)
            break

    tts_thread.join(timeout=2)
    if context.tts_interrupt_requested:
        _speak_text(tts_engine, context.profile.spoken.tts_interrupted)
        context.set_state(BridgeState.IDLE)
        return
    if tts_error:
        raise tts_error[0]
    _emit_dashboard("tts_done", {})
    context.set_state(BridgeState.SPEAKING_RESPONSE)


def _peak_level(frame) -> float:
    if len(frame) == 0:
        return 0.0
    return float(abs(frame).max())


def _rms_level(frame) -> float:
    if len(frame) == 0:
        return 0.0
    return float((frame.astype("float64") ** 2).mean() ** 0.5)


def _build_level_meter(level: float) -> str:
    normalized = max(0.0, min(level, 1.0))
    filled = min(20, int(round(normalized * 20)))
    return "[" + ("#" * filled) + ("." * (20 - filled)) + "]"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Machine Spirit bridge scaffold")
    parser.add_argument("--dry-run", action="store_true", help="Print config-backed flow without calling audio or TTS")
    parser.add_argument(
        "--probe-opencode",
        action="store_true",
        help="Send a prompt through opencode attach mode using current config",
    )
    parser.add_argument(
        "--prompt",
        default=load_persona_profile(load_config().i18n.profile, load_config().root_dir).cli.dry_run_default_prompt,
        help="Prompt text for dry-run or probe mode",
    )
    parser.add_argument(
        "--ritual-reply",
        default=None,
        help="Optional ritual reply text used to simulate ritual validation",
    )
    parser.add_argument(
        "--list-devices",
        action="store_true",
        help="List audio input and output devices",
    )
    parser.add_argument(
        "--record-and-transcribe",
        action="store_true",
        help="Record a short sample from the microphone and transcribe it with faster-whisper",
    )
    parser.add_argument(
        "--record-seconds",
        type=float,
        default=5.0,
        help="Duration for --record-and-transcribe",
    )
    parser.add_argument(
        "--save-recording",
        default=None,
        help="Optional wav output path for --record-and-transcribe",
    )
    parser.add_argument(
        "--wakeword-probe",
        action="store_true",
        help="Record a short sample and run openWakeWord predictions on it",
    )
    parser.add_argument(
        "--tts-probe",
        action="store_true",
        help="Synthesize and play a short TTS phrase",
    )
    parser.add_argument(
        "--tts-text",
        default=load_persona_profile(load_config().i18n.profile, load_config().root_dir).cli.tts_probe_default_text,
        help="Text for --tts-probe",
    )
    parser.add_argument(
        "--tts-output",
        default=None,
        help="Optional wav output path for --tts-probe",
    )
    parser.add_argument(
        "--speakers",
        action="store_true",
        help="List available TTS speakers for the configured model",
    )
    parser.add_argument(
        "--loop",
        action="store_true",
        help="Run the first end-to-end wakeword -> STT -> OpenCode -> TTS loop",
    )
    parser.add_argument(
        "--mic-monitor",
        action="store_true",
        help="Show live microphone signal levels for diagnostics",
    )
    parser.add_argument(
        "--mic-monitor-seconds",
        type=float,
        default=10.0,
        help="Duration for --mic-monitor",
    )
    parser.add_argument(
        "--say",
        type=str,
        help="Synthesize text and play it through default audio output",
    )
    parser.add_argument(
        "--dashboard-port",
        type=int,
        default=0,
        help="Enable dashboard web server on this port (0 = disabled)",
    )
    return parser


def _warmup_tts(context: BridgeContext, tts_engine: TextToSpeechEngine) -> None:
    backend = context.config.tts.backend.lower().strip()
    if backend != "silero":
        return
    LOGGER.info("Warming up TTS model")
    try:
        tts_engine.synthesize_to_wav(context.profile.cli.tts_warmup_probe_text)
        LOGGER.info("TTS warmup complete")
    except Exception as exc:
        LOGGER.warning("TTS warmup failed: %s", exc)


def run_list_speakers(context: BridgeContext) -> int:
    from voice.tts import TextToSpeechEngine, SAMPLE_RATE
    engine = TextToSpeechEngine(context.config)
    model = engine._get_model()
    speakers = model.speakers
    print(f"Available speakers ({len(speakers)}):")
    for i, name in enumerate(speakers, 1):
        print(f"  {i:3d}. {name}")
    print(f"\nSet TTS_SILERO_VOICE= to use a specific speaker by name.")
    return 0


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    context = create_context()

    if args.list_devices:
        raise SystemExit(run_list_devices(context))

    if args.record_and_transcribe:
        raise SystemExit(run_record_and_transcribe(context, args.record_seconds, args.save_recording))

    if args.wakeword_probe:
        duration = float(context.config.audio.wakeword_listen_seconds)
        raise SystemExit(run_wakeword_probe(context, duration, args.save_recording))

    if args.tts_probe:
        raise SystemExit(run_tts_probe(context, args.tts_text, args.tts_output))

    if args.mic_monitor:
        raise SystemExit(run_mic_monitor(context, args.mic_monitor_seconds))

    if args.loop:
        # Start dashboard web server in a thread (same process)
        dashboard_thread = None
        stop_event = None

        if args.dashboard_port > 0:
            from . import web_server as ws_server
            import threading

            stop_event = threading.Event()
            ws_server.configure_dashboard(context.config)

            # Register text command handler BEFORE starting WS server
            global _text_command_queue, _dashboard_tts_queue
            _text_command_queue = Queue()
            _dashboard_tts_queue = Queue()
            ws_server.set_ws_message_handler(_queue_text_command)
            ws_server.set_dashboard_tts_handler(_queue_dashboard_tts)

            def _start_server():
                ws_server.run_server("127.0.0.1", args.dashboard_port, stop_event)

            dashboard_thread = threading.Thread(target=_start_server, daemon=True)
            dashboard_thread.start()

            # Wait for both dashboard ports before opening the page.
            import asyncio
            import socket
            import websockets
            ws_port = args.dashboard_port + 1

            async def _probe_dashboard_ws() -> None:
                async with websockets.connect(f"ws://127.0.0.1:{ws_port}", open_timeout=0.2):
                    return

            for _ in range(20):
                try:
                    with socket.create_connection(("127.0.0.1", args.dashboard_port), timeout=0.2):
                        pass
                    asyncio.run(_probe_dashboard_ws())
                    LOGGER.info("Dashboard available at http://127.0.0.1:%d", args.dashboard_port)
                    webbrowser.open(f"http://127.0.0.1:{args.dashboard_port}")
                    break
                except Exception:
                    time.sleep(0.2)

        try:
            raise SystemExit(run_loop(context))
        finally:
            if dashboard_thread and stop_event:
                stop_event.set()
                dashboard_thread.join(timeout=2)

    if args.say:
        engine = TextToSpeechEngine(context.config)
        engine.speak(args.say)
        LOGGER.info("--say completed: text_chars=%s", len(args.say))
        return 0

    if args.speakers:
        raise SystemExit(run_list_speakers(context))

    if args.probe_opencode:
        raise SystemExit(run_probe(context, args.prompt, args.ritual_reply))

    raise SystemExit(run_dry(context, args.prompt, args.ritual_reply))


def _apply_ritual_aliases(text: str, aliases: dict[str, str]) -> str:
    normalized = text
    for source, target in aliases.items():
        normalized = normalized.replace(source, target)
    return normalized


if __name__ == "__main__":
    main()
