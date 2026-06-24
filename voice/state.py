from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import Enum
from typing import Iterable

from .config import VoiceConfig
from .i18n import PersonaProfile, RitualPhrases


class BridgeState(str, Enum):
    IDLE = "idle"
    WAKE_DETECTED = "wake_detected"
    RITUAL_REQUIRED = "ritual_required"
    RITUAL_LISTENING = "ritual_listening"
    RITUAL_VALIDATED = "ritual_validated"
    RITUAL_FAILED = "ritual_failed"
    CONFIRMING_ACTION = "confirming_action"
    RECORDING_REQUEST = "recording_request"
    TRANSCRIBING_REQUEST = "transcribing_request"
    WAITING_AGENT = "waiting_agent"
    AWAITING_PERMISSION = "awaiting_permission"
    LISTENING_CONTROL = "listening_control"
    SPEAKING_RESPONSE = "speaking_response"
    INTERRUPTING_TTS = "interrupting_tts"
    ERROR = "error"


@dataclass
class BridgeContext:
    config: VoiceConfig
    profile: PersonaProfile
    state: BridgeState = BridgeState.IDLE
    conversation_session_id: str | None = None
    ritual_session_id: str | None = None
    last_successful_interaction_at: datetime | None = None
    last_ritual_prompt: str | None = None
    last_ritual_success: str | None = None
    last_ritual_failure: str | None = None
    ritual_attempts: int = 0
    pending_request_text: str | None = None
    pending_confirmation_text: str | None = None
    pending_permission_request_id: str | None = None
    pending_permission_payload: dict | None = None
    pending_permission_session_id: str | None = None
    pending_permission_deadline_epoch_ms: int | None = None
    pending_prompt_message_id: str | None = None
    pending_prompt_worker: object | None = None
    tts_interrupt_requested: bool = False
    last_response_text: str | None = None
    ritual_phrases: RitualPhrases = field(init=False)

    def __post_init__(self) -> None:
        self.ritual_phrases = self.profile.ritual

    def mark_successful_interaction(self, now: datetime | None = None) -> None:
        self.last_successful_interaction_at = now or datetime.now()
        self.ritual_attempts = 0

    def reset_pending_request(self) -> None:
        self.pending_request_text = None
        self.pending_confirmation_text = None
        self.pending_permission_request_id = None
        self.pending_permission_payload = None
        self.pending_permission_session_id = None
        self.pending_permission_deadline_epoch_ms = None
        self.pending_prompt_message_id = None
        self.pending_prompt_worker = None
        self.tts_interrupt_requested = False

    def set_state(self, state: BridgeState) -> None:
        self.state = state

    def should_require_ritual(self, now: datetime | None = None) -> bool:
        if not self.config.ritual.enabled:
            return False
        if self.last_successful_interaction_at is None:
            return True
        current_time = now or datetime.now()
        idle_threshold = timedelta(minutes=self.config.ritual.idle_minutes)
        return current_time - self.last_successful_interaction_at > idle_threshold


def normalize_phrase(text: str) -> str:
    normalized = text.strip().lower().replace("ё", "е")
    while "  " in normalized:
        normalized = normalized.replace("  ", " ")
    return normalized.rstrip(".!?,:;")


def matches_any_phrase(text: str, phrases: Iterable[str]) -> bool:
    normalized_text = normalize_phrase(text)
    normalized_phrases = {normalize_phrase(phrase) for phrase in phrases}
    return normalized_text in normalized_phrases


def is_valid_ritual_reply(reply: str, accepted_phrases: Iterable[str]) -> bool:
    normalized_reply = normalize_phrase(reply)
    return normalized_reply in {normalize_phrase(phrase) for phrase in accepted_phrases}
