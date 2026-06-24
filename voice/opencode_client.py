from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import dataclass
from typing import Any

import requests

from .config import VoiceConfig


LOGGER = logging.getLogger("machine_spirit.opencode")

_POLL_INTERVAL_SECONDS = 0.8
_MAX_WAIT_SECONDS = 300.0


@dataclass(frozen=True)
class OpenCodeResponse:
    response_text: str
    session_id: str
    raw_payload: dict[str, Any]


@dataclass(frozen=True)
class OpenCodePermissionRequest:
    request_id: str
    session_id: str
    payload: dict[str, Any]
    prompt_message_id: str | None = None


class OpenCodePermissionRequired(RuntimeError):
    def __init__(self, request: OpenCodePermissionRequest, worker: "_SyncPromptWorker | None" = None) -> None:
        super().__init__(f"OpenCode permission required: {request.request_id}")
        self.request = request
        # The background prompt worker (if any) stays alive blocked on the sync
        # /message call. Once the operator replies, that call returns the final
        # assistant answer. Carrying the worker here lets the bridge collect that
        # answer instead of re-polling (which races and loses the response).
        self.worker = worker


class OpenCodeRequestClosed(RuntimeError):
    def __init__(self, request_kind: str, request_id: str, session_id: str) -> None:
        super().__init__(f"OpenCode {request_kind} request already closed: {request_id}")
        self.request_kind = request_kind
        self.request_id = request_id
        self.session_id = session_id


class _SyncPromptWorker(threading.Thread):
    """Runs a synchronous OpenCode prompt in the background.

    The synchronous /session/.../message call reliably drives the run (unlike
    the async admission endpoint on fresh sessions), but it blocks until the run
    finishes. We run it off-thread so the main flow can poll for permission
    requests concurrently.
    """

    def __init__(self, client: "OpenCodeSessionClient", session_id: str, prompt: str) -> None:
        super().__init__(name="opencode-sync-prompt", daemon=True)
        self._client = client
        self._session_id = session_id
        self._prompt = prompt
        self.result: OpenCodeResponse | None = None
        self.error: BaseException | None = None
        self.done: bool = False

    def run(self) -> None:
        try:
            self.result = self._client.prompt_threadsafe(self._session_id, self._prompt)
        except BaseException as exc:  # noqa: BLE001 - surfaced to the caller
            self.error = exc
            LOGGER.warning("OpenCode sync prompt worker failed: %s", exc)
        finally:
            self.done = True


class OpenCodeSessionClient:
    def __init__(self, config: VoiceConfig) -> None:
        self._config = config
        self._base_url = config.opencode.url.rstrip("/")
        self._directory = str(config.root_dir)
        self._http = requests.Session()
        self._http.headers.update({"Content-Type": "application/json"})
        self._last_payload_shape_by_endpoint: dict[str, str] = {}

    @staticmethod
    def _extract_data_list(body: Any) -> list[Any]:
        if isinstance(body, list):
            return body
        if isinstance(body, dict):
            data = body.get("data")
            if isinstance(data, list):
                return data
            if data is None:
                return []
        raise RuntimeError(f"Unexpected OpenCode list payload shape: {type(body).__name__}")

    @staticmethod
    def _describe_payload_shape(body: Any) -> str:
        if isinstance(body, list):
            return f"list(len={len(body)})"
        if isinstance(body, dict):
            keys = sorted(str(key) for key in body.keys())
            data = body.get("data")
            if isinstance(data, list):
                return f"dict(keys={keys}, data=list(len={len(data)}))"
            return f"dict(keys={keys})"
        return type(body).__name__

    def _log_payload_shape(self, endpoint: str, body: Any) -> None:
        shape = self._describe_payload_shape(body)
        previous = self._last_payload_shape_by_endpoint.get(endpoint)
        if previous == shape:
            return
        self._last_payload_shape_by_endpoint[endpoint] = shape
        LOGGER.info("OpenCode %s payload shape: %s", endpoint, shape)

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

    def _start_prompt_with_retry(self, session_id: str, prompt: str) -> dict[str, Any]:
        try:
            return self._start_prompt(session_id, prompt)
        except requests.HTTPError as exc:
            status = getattr(exc.response, "status_code", None)
            error_body = ""
            if hasattr(exc.response, "text"):
                error_body = exc.response.text[:500]
            LOGGER.warning(
                "OpenCode _start_prompt failed for session %s: %d %s",
                session_id, status, error_body,
            )
            if status == 400:
                LOGGER.warning(
                    "OpenCode _start_prompt returned 400 for session %s; creating fresh session and retrying",
                    session_id,
                )
                new_session_id = self.ensure_session(None)
                return self._start_prompt(new_session_id, prompt)
            raise

    def prompt(self, session_id: str, prompt: str) -> OpenCodeResponse:
        payload = {"parts": [{"type": "text", "text": prompt}]}
        response = self._http.post(
            f"{self._base_url}/session/{session_id}/message",
            params={"directory": self._directory},
            json=payload,
            headers={"Accept": "application/json"},
            timeout=120,
        )
        response.raise_for_status()
        body = response.json()
        LOGGER.info("OpenCode raw message payload: %s", json.dumps(body, ensure_ascii=False))
        return self._parse_message_response(body, fallback_session_id=session_id)

    def prompt_with_permissions(self, session_id: str, prompt: str) -> OpenCodeResponse:
        # The async admission endpoint (/api/session/.../prompt, delivery=steer)
        # does not reliably start a run on a freshly created session, so neither
        # messages nor permissions ever appear and we would block until the hard
        # deadline. Instead we deliver the prompt through the synchronous
        # /session/.../message endpoint (which actually drives the run) on a
        # background thread, while this loop polls /permission so the backend can
        # still catch permission requests and announce them via TTS.
        effective_session_id = session_id
        worker = _SyncPromptWorker(self, effective_session_id, prompt)
        worker.start()

        deadline = time.monotonic() + _MAX_WAIT_SECONDS
        while time.monotonic() < deadline:
            permission = self._poll_permission(effective_session_id, prompt_message_id=None)
            if permission is not None:
                # Hand control to the backend permission flow. The worker thread
                # stays alive (it is a daemon) blocked on the sync HTTP call;
                # once the operator replies, OpenCode completes that request and
                # the worker returns the final answer. We carry the worker on the
                # exception so the bridge can collect that answer.
                raise OpenCodePermissionRequired(permission, worker=worker)

            if worker.done:
                if worker.error is not None:
                    raise worker.error
                if worker.result is not None:
                    return worker.result
                raise RuntimeError("OpenCode sync prompt worker finished without a result")

            time.sleep(_POLL_INTERVAL_SECONDS)
        raise TimeoutError("Timed out waiting for OpenCode response")

    def prompt_threadsafe(self, session_id: str, prompt: str) -> OpenCodeResponse:
        """Send a prompt over its own HTTP session so it can run concurrently
        with the permission-polling loop (requests.Session is not thread-safe).
        """
        http = requests.Session()
        http.headers.update({"Content-Type": "application/json", "Accept": "application/json"})
        try:
            payload = {"parts": [{"type": "text", "text": prompt}]}
            response = http.post(
                f"{self._base_url}/session/{session_id}/message",
                params={"directory": self._directory},
                json=payload,
                timeout=_MAX_WAIT_SECONDS,
            )
            response.raise_for_status()
            body = response.json()
            LOGGER.info("OpenCode raw message payload (threadsafe): %s", json.dumps(body, ensure_ascii=False))
            return self._parse_message_response(body, fallback_session_id=session_id)
        finally:
            http.close()

    @staticmethod
    def await_worker_result(
        worker: "_SyncPromptWorker | None",
        timeout_seconds: float,
    ) -> OpenCodeResponse | None:
        """Wait for a background prompt worker to finish and return its response.

        Returns None if there is no worker, it times out, or it produced an
        error/empty result, so the caller can fall back to polling.
        """
        if worker is None:
            return None
        worker.join(timeout=max(0.0, timeout_seconds))
        if not worker.done:
            LOGGER.info("OpenCode sync prompt worker still running after %.1fs", timeout_seconds)
            return None
        if worker.error is not None:
            LOGGER.warning("OpenCode sync prompt worker errored: %s", worker.error)
            return None
        return worker.result

    @staticmethod
    def _is_closed_request_status(status: int | None) -> bool:
        return status in {400, 404, 409, 410}

    def reply_permission(
        self,
        session_id: str,
        request_id: str,
        allow: bool,
        *,
        tolerate_closed: bool = False,
    ) -> dict[str, Any] | None:
        # Use the same global reply endpoint and payload the dashboard uses
        # (it is the contract that actually works): POST /permission/<id>/reply
        # ?directory=... with {"reply": "once" | "reject"}.
        payload = {"reply": "once" if allow else "reject"}
        response = self._http.post(
            f"{self._base_url}/permission/{request_id}/reply",
            params={"directory": self._directory},
            json=payload,
            timeout=30,
        )
        try:
            response.raise_for_status()
        except requests.HTTPError as exc:
            status = getattr(exc.response, "status_code", None)
            if tolerate_closed and self._is_closed_request_status(status):
                LOGGER.info(
                    "OpenCode permission reply ignored because request is already closed: session=%s request=%s status=%s",
                    session_id,
                    request_id,
                    status,
                )
                return None
            if self._is_closed_request_status(status):
                raise OpenCodeRequestClosed("permission", request_id, session_id) from exc
            raise
        body = response.json()
        LOGGER.info(
            "OpenCode permission reply sent: session=%s request=%s allow=%s payload=%s",
            session_id,
            request_id,
            allow,
            json.dumps(body, ensure_ascii=False),
        )
        return body

    def continue_after_permission(
        self,
        session_id: str,
        prompt_message_id: str | None = None,
        timeout_seconds: float | None = None,
        return_empty_on_timeout: bool = False,
    ) -> OpenCodeResponse:
        deadline = time.monotonic() + (timeout_seconds if timeout_seconds is not None else _MAX_WAIT_SECONDS)
        wait_started_at_ms = int(time.time() * 1000)
        seen_message_ids: set[str] = set()
        if prompt_message_id:
            seen_message_ids.add(prompt_message_id)
        while time.monotonic() < deadline:
            permission = self._poll_permission(session_id, prompt_message_id=prompt_message_id)
            if permission is not None:
                raise OpenCodePermissionRequired(permission)

            messages = self._list_messages(session_id)
            assistant_message = self._extract_newest_assistant_message(
                messages,
                seen_message_ids,
                min_created_at=wait_started_at_ms,
            )
            if assistant_message is not None:
                return self._parse_message_response(assistant_message, fallback_session_id=session_id)

            time.sleep(_POLL_INTERVAL_SECONDS)
        if return_empty_on_timeout:
            body = {"parts": [], "info": {"sessionID": session_id, "finish": "timeout-without-response"}}
            return self._parse_message_response(body, fallback_session_id=session_id)
        raise TimeoutError("Timed out waiting for OpenCode response after permission reply")

    def list_messages(self, session_id: str) -> list[dict[str, Any]]:
        return self._list_messages(session_id)

    def list_questions(self, session_id: str) -> list[dict[str, Any]]:
        response = self._http.get(
            f"{self._base_url}/api/session/{session_id}/question",
            timeout=30,
        )
        response.raise_for_status()
        body = response.json()
        self._log_payload_shape("question", body)
        data = self._extract_data_list(body)
        return [item for item in data if isinstance(item, dict)]

    def _collect_permission_items(self, session_id: str) -> list[dict[str, Any]]:
        """Gather pending permission items from both the session-scoped and the
        global permission endpoints.

        OpenCode publishes permission requests on the GLOBAL endpoint
        (/permission?directory=...), which is what the dashboard polls. The
        session-scoped endpoint (/api/session/<id>/permission) frequently stays
        empty, so polling only it (as the backend did before) meant the bridge
        never saw the request and never announced it via TTS.
        """
        items: list[dict[str, Any]] = []

        try:
            session_response = self._http.get(
                f"{self._base_url}/api/session/{session_id}/permission",
                timeout=30,
            )
            session_response.raise_for_status()
            session_body = session_response.json()
            self._log_payload_shape("permission", session_body)
            items.extend(item for item in self._extract_data_list(session_body) if isinstance(item, dict))
        except requests.RequestException as exc:
            LOGGER.info("OpenCode session permission poll failed: %s", exc)

        try:
            global_response = self._http.get(
                f"{self._base_url}/permission",
                params={"directory": self._directory},
                timeout=30,
            )
            global_response.raise_for_status()
            global_body = global_response.json()
            self._log_payload_shape("permission-global", global_body)
            items.extend(item for item in self._extract_data_list(global_body) if isinstance(item, dict))
        except requests.RequestException as exc:
            LOGGER.info("OpenCode global permission poll failed: %s", exc)

        return items

    def get_pending_permission(
        self,
        session_id: str,
        request_id: str | None = None,
    ) -> OpenCodePermissionRequest | None:
        items = self._collect_permission_items(session_id)

        # Prefer an item matching this session; otherwise fall back to the first
        # valid pending request (mirrors the dashboard's pickPermissionForSession).
        def _is_valid(item: dict[str, Any]) -> bool:
            item_request_id = item.get("id")
            if not isinstance(item_request_id, str) or not item_request_id:
                return False
            if request_id and item_request_id != request_id:
                return False
            return True

        matching = [
            item
            for item in items
            if _is_valid(item) and item.get("sessionID") == session_id
        ]
        candidates = matching or [item for item in items if _is_valid(item)]
        for item in candidates:
            item_request_id = item.get("id")
            payload_session_id = item.get("sessionID")
            if not isinstance(payload_session_id, str) or not payload_session_id:
                payload_session_id = session_id
            return OpenCodePermissionRequest(
                request_id=item_request_id,
                session_id=payload_session_id,
                payload=item,
                prompt_message_id=None,
            )
        return None

    def abort(self, session_id: str, *, tolerate_missing: bool = False) -> dict[str, Any] | None:
        response = self._http.post(
            f"{self._base_url}/session/{session_id}/abort",
            timeout=30,
        )
        try:
            response.raise_for_status()
        except requests.HTTPError as exc:
            status = getattr(exc.response, "status_code", None)
            if tolerate_missing and self._is_closed_request_status(status):
                LOGGER.info("OpenCode abort ignored for closed session run: session=%s status=%s", session_id, status)
                return None
            raise
        if not response.content:
            LOGGER.info("OpenCode abort sent: session=%s payload=<empty>", session_id)
            return {}
        body = response.json()
        LOGGER.info("OpenCode abort sent: session=%s payload=%s", session_id, json.dumps(body, ensure_ascii=False))
        return body

    def _start_prompt(self, session_id: str, prompt: str) -> dict[str, Any]:
        response = self._http.post(
            f"{self._base_url}/api/session/{session_id}/prompt",
            json={"prompt": {"text": prompt}},
            timeout=30,
        )
        response.raise_for_status()
        body = response.json()
        LOGGER.info("OpenCode prompt admission payload: %s", json.dumps(body, ensure_ascii=False))
        data = body.get("data")
        if not isinstance(data, dict):
            raise RuntimeError("OpenCode prompt admission response did not include data payload")
        return data

    def _poll_permission(self, session_id: str, prompt_message_id: str | None = None) -> OpenCodePermissionRequest | None:
        permission = self.get_pending_permission(session_id)
        if permission is None:
            return None
        LOGGER.info("OpenCode permission request: %s", json.dumps(permission.payload, ensure_ascii=False))
        return OpenCodePermissionRequest(
            request_id=permission.request_id,
            session_id=permission.session_id,
            payload=permission.payload,
            prompt_message_id=prompt_message_id,
        )

    def _list_messages(self, session_id: str) -> list[dict[str, Any]]:
        response = self._http.get(
            f"{self._base_url}/session/{session_id}/message",
            params={"directory": self._directory},
            headers={"Accept": "application/json"},
            timeout=30,
        )
        response.raise_for_status()
        body = response.json()
        self._log_payload_shape("message-list", body)
        data = self._extract_data_list(body)
        return [item for item in data if isinstance(item, dict)]

    def _extract_newest_assistant_message(
        self,
        messages: list[dict[str, Any]],
        seen_message_ids: set[str],
        min_created_at: int | None = None,
    ) -> dict[str, Any] | None:
        newest: dict[str, Any] | None = None
        for message in messages:
            info = message.get("info") or {}
            message_id = info.get("id")
            role = info.get("role")
            created_at = (info.get("time") or {}).get("created") if isinstance(info.get("time"), dict) else None
            if not isinstance(message_id, str) or not message_id:
                continue
            if message_id in seen_message_ids:
                continue
            if min_created_at is not None and isinstance(created_at, int) and created_at < min_created_at:
                continue
            seen_message_ids.add(message_id)
            if role == "assistant":
                newest = message
        if newest is not None:
            LOGGER.info("OpenCode assistant message selected: %s", json.dumps(newest, ensure_ascii=False))
        return newest

    def _parse_message_response(self, body: dict[str, Any], fallback_session_id: str) -> OpenCodeResponse:
        info = body.get("info") or {}
        response_session_id = info.get("sessionID") or fallback_session_id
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
