from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any

import requests

from .config import VoiceConfig


LOGGER = logging.getLogger("machine_spirit.opencode")


@dataclass(frozen=True)
class OpenCodeResponse:
    response_text: str
    session_id: str
    raw_payload: dict[str, Any]


class OpenCodeSessionClient:
    def __init__(self, config: VoiceConfig) -> None:
        self._config = config
        self._base_url = config.opencode.url.rstrip("/")
        self._directory = str(config.root_dir)
        self._http = requests.Session()
        self._http.headers.update({"Content-Type": "application/json"})

    def ensure_session(self, session_id: str | None) -> str:
        if session_id:
            return session_id

        payload = {"agent": self._config.opencode.agent}
        response = self._http.post(
            f"{self._base_url}/session",
            params={"directory": self._directory},
            json=payload,
            timeout=30,
        )
        response.raise_for_status()
        body = response.json()
        session_id = body.get("id")
        if not isinstance(session_id, str) or not session_id:
            raise RuntimeError("OpenCode session create response did not include session id")
        LOGGER.info("Created OpenCode session: %s", session_id)
        return session_id

    def prompt(self, session_id: str, prompt: str) -> OpenCodeResponse:
        payload = {
            "parts": [
                {
                    "type": "text",
                    "text": prompt,
                }
            ]
        }
        response = self._http.post(
            f"{self._base_url}/session/{session_id}/message",
            params={"directory": self._directory},
            json=payload,
            headers={"Accept": "application/json"},
            timeout=300,
        )
        response.raise_for_status()
        body = response.json()
        LOGGER.info("OpenCode raw message payload: %s", json.dumps(body, ensure_ascii=False))

        info = body.get("info") or {}
        response_session_id = info.get("sessionID") or session_id
        parts = body.get("parts") or []
        response_parts: list[str] = []

        for part in parts:
            LOGGER.info("OpenCode message part: %s", json.dumps(part, ensure_ascii=False))
            if part.get("type") == "text":
                text = part.get("text")
                if isinstance(text, str) and text.strip():
                    response_parts.append(text)

        response_text = "".join(response_parts).strip()
        LOGGER.info("OpenCode message parsed: response_chars=%s session=%s", len(response_text), response_session_id)
        return OpenCodeResponse(response_text=response_text, session_id=response_session_id, raw_payload=body)
