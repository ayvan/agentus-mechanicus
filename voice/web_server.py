from __future__ import annotations

import asyncio
import json
import logging
import threading
from http.server import HTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from socketserver import ThreadingMixIn
from typing import Any
from urllib.parse import urlparse

import websockets
from websockets.exceptions import ConnectionClosed

from .config import VoiceConfig
from .i18n import load_persona_profile

LOGGER = logging.getLogger("machine_spirit.web")

DASHBOARD_PATH = Path(__file__).resolve().parent.parent / "voice" / "dashboard.html"
_dashboard_config: dict[str, Any] = {
    "opencode_url": "",
    "root_dir": "",
    "ws_port": 0,
}
_last_session_snapshot: dict[str, Any] = {}

# Connected WebSocket clients
_connected_ws: set = set()
_ws_lock = threading.Lock()

# Event queue — asyncio.Queue for non-blocking reads in event loop
_event_queue: asyncio.Queue = asyncio.Queue(maxsize=2000)

# Event loop reference for thread-safe queue access
_server_loop: asyncio.AbstractEventLoop | None = None
_server_loop_set = threading.Event()


def _queue_event(event_type: str, data: dict[str, Any] | None = None) -> None:
    """Push event to queue (thread-safe)."""
    payload = json.dumps({"type": event_type, "data": data or {}, "ts": 0}, ensure_ascii=False)
    try:
        loop = _server_loop
        if loop and not loop.is_closed():
            asyncio.run_coroutine_threadsafe(_put(payload), loop)
        else:
            LOGGER.warning("Queue rejected %s: loop is None or closed", event_type)
    except Exception as e:
        LOGGER.exception("Queue exception for %s: %s", event_type, e)


async def _put(payload: str) -> None:
    await _event_queue.put(payload)


# ── Event type constants ──

EVT_LOOP_START = "loop_start"
EVT_STATE_CHANGE = "state_change"
EVT_WAKE_DETECTED = "wake_detected"
EVT_RITUAL_PROMPT = "ritual_prompt"
EVT_RITUAL_REPLY = "ritual_reply"
EVT_RITUAL_RESULT = "ritual_result"
EVT_REQUEST_CAPTURE = "request_capture"
EVT_REQUEST_TRANSCRIBED = "request_transcribed"
EVT_REQUEST_CLASSIFIED = "request_classified"
EVT_DANGER_CONFIRM = "danger_confirm"
EVT_CONFIRM_REPLY = "confirm_reply"
EVT_CONFIRM_RESULT = "confirm_result"
EVT_OPENCODE_SEND = "opencode_send"
EVT_OPENCODE_PART = "opencode_part"
EVT_OPENCODE_DONE = "opencode_done"
EVT_PERMISSION_REQUEST = "permission_request"
EVT_PERMISSION_STATUS = "permission_status"
EVT_TTS_INTERRUPTED = "tts_interrupted"
EVT_TTS_START = "tts_start"
EVT_TTS_DONE = "tts_done"
EVT_ERROR = "error"
EVT_INFO_ACK = "info_ack"

# Text command types
EVT_TEXT_COMMAND = "text_command"
EVT_TEXT_INPUT_ECHO = "text_input_echo"
EVT_DASHBOARD_TTS = "dashboard_tts"

# Callback for incoming WS messages from clients (set by bridge.py)
_ws_message_handler: Any = None
_dashboard_tts_handler: Any = None


def set_ws_message_handler(handler: Any) -> None:
    """Set handler function called when a client sends a message via WebSocket."""
    global _ws_message_handler
    _ws_message_handler = handler
    LOGGER.info("WS text command handler registered")


def set_dashboard_tts_handler(handler: Any) -> None:
    global _dashboard_tts_handler
    _dashboard_tts_handler = handler
    LOGGER.info("Dashboard TTS handler registered")


def configure_dashboard(config: VoiceConfig) -> None:
    profile = load_persona_profile(config.i18n.profile, config.root_dir)
    _dashboard_config["opencode_url"] = config.opencode.url.rstrip("/")
    _dashboard_config["root_dir"] = str(config.root_dir)
    _dashboard_config["language"] = profile.language
    _dashboard_config["dashboard"] = {
        "permission_modal_subtitle": profile.dashboard.permission_modal_subtitle,
        "permission_tool_label": profile.dashboard.permission_tool_label,
        "permission_request_label": profile.dashboard.permission_request_label,
        "permission_time_remaining_label": profile.dashboard.permission_time_remaining_label,
        "permission_voice_hint": profile.dashboard.permission_voice_hint,
        "reasoning_modal_subtitle": profile.dashboard.reasoning_modal_subtitle,
        "text_input_placeholder": profile.dashboard.text_input_placeholder,
        "message_operator_label": profile.dashboard.message_operator_label,
        "permission_summary_tool": profile.dashboard.permission_summary_tool,
        "permission_summary_action": profile.dashboard.permission_summary_action,
        "permission_summary_description": profile.dashboard.permission_summary_description,
        "permission_summary_risk": profile.dashboard.permission_summary_risk,
        "permission_summary_fallback": profile.dashboard.permission_summary_fallback,
        "step_started": profile.dashboard.step_started,
        "step_finished": profile.dashboard.step_finished,
        "waiting_conversation_session": profile.dashboard.waiting_conversation_session,
        "none_value": profile.dashboard.none_value,
        "yes_value": profile.dashboard.yes_value,
        "no_value": profile.dashboard.no_value,
        "seconds_suffix": profile.dashboard.seconds_suffix,
        "permission_timeout_denied": profile.dashboard.permission_timeout_denied,
        "permission_denied_stopped": profile.dashboard.permission_denied_stopped,
        "operator_no_response_stopped": profile.dashboard.operator_no_response_stopped,
        "permission_timeout_pending": profile.dashboard.permission_timeout_pending,
        "state_system_prefix": profile.dashboard.state_system_prefix,
        "wake_detected_template": profile.dashboard.wake_detected_template,
        "opencode_send_template": profile.dashboard.opencode_send_template,
        "session_snapshot_template": profile.dashboard.session_snapshot_template,
        "reasoning_part_subtitle": profile.dashboard.reasoning_part_subtitle,
    }


def _emit(event_type: str, data: dict[str, Any] | None = None) -> None:
    global _last_session_snapshot
    if event_type == "session_snapshot" and isinstance(data, dict):
        _last_session_snapshot = dict(data)
    _queue_event(event_type, data)


def emit_state(state: str) -> None:
    _emit(EVT_STATE_CHANGE, {"state": state})


def emit_wake(name: str, score: float, backend: str) -> None:
    _emit(EVT_WAKE_DETECTED, {"name": name, "score": score, "backend": backend})


def emit_ritual_prompt(prompt: str) -> None:
    _emit(EVT_RITUAL_PROMPT, {"prompt": prompt})


def emit_ritual_reply(reply: str, valid: bool) -> None:
    _emit(EVT_RITUAL_RESULT, {"reply": reply, "valid": valid})


def emit_request_capture(text: str) -> None:
    _emit(EVT_REQUEST_TRANSCRIBED, {"text": text})


def emit_request_classified(kind: str, text: str) -> None:
    _emit(EVT_REQUEST_CLASSIFIED, {"kind": kind, "text": text})


def emit_opencode_send(prompt: str) -> None:
    _emit(EVT_OPENCODE_SEND, {"prompt": prompt})


def emit_opencode_parts(parts: list[dict[str, Any]]) -> None:
    for part in parts:
        _emit(EVT_OPENCODE_PART, {"part": part})


def emit_opencode_done(response_text: str, session_id: str) -> None:
    _emit(EVT_OPENCODE_DONE, {"response": response_text, "session": session_id})


def emit_permission_request(session_id: str, request_id: str, request: dict[str, Any]) -> None:
    _emit(EVT_PERMISSION_REQUEST, {"session": session_id, "request_id": request_id, "request": request})


def emit_permission_status(session_id: str, request_id: str, status: str, reply: str | None = None) -> None:
    payload: dict[str, Any] = {"session": session_id, "request_id": request_id, "status": status}
    if reply is not None:
        payload["reply"] = reply
    _emit(EVT_PERMISSION_STATUS, payload)


def emit_tts_interrupted(reason: str) -> None:
    _emit(EVT_TTS_INTERRUPTED, {"reason": reason})


def emit_tts_start(text: str) -> None:
    _emit(EVT_TTS_START, {"text": text})


def emit_tts_done() -> None:
    _emit(EVT_TTS_DONE, {})


def emit_error(message: str) -> None:
    _emit(EVT_ERROR, {"message": message})


def emit_info_ack(kind: str, message: str) -> None:
    _emit(EVT_INFO_ACK, {"kind": kind, "message": message})


# ── HTTP Handler ──

class _HTTPHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        LOGGER.debug("HTTP %s", format % args)

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path in ("/", "/index.html"):
            self._serve_dashboard()
        elif parsed.path == "/api/dashboard-config":
            self._serve_dashboard_config()
        elif parsed.path == "/api/session-snapshot":
            self._serve_session_snapshot()
        else:
            self.send_error(404)

    def do_POST(self):
        parsed = urlparse(self.path)
        if parsed.path == "/api/event":
            self._handle_api_event()
        elif parsed.path == "/api/text-command":
            self._handle_text_command()
        elif parsed.path == "/api/dashboard-tts":
            self._handle_dashboard_tts()
        else:
            self.send_error(404)

    def _serve_dashboard(self):
        try:
            content = DASHBOARD_PATH.read_text(encoding="utf-8")
        except Exception:
            self.send_error(500, "Dashboard file not found")
            return

        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(content.encode("utf-8"))))
        self.end_headers()
        self.wfile.write(content.encode("utf-8"))

    def _serve_dashboard_config(self):
        content = json.dumps(_dashboard_config, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def _serve_session_snapshot(self):
        content = json.dumps(_last_session_snapshot, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def _handle_api_event(self):
        global _last_session_snapshot
        content_length = int(self.headers.get("Content-Length", 0))
        try:
            body = self.rfile.read(content_length)
            data = json.loads(body)
        except Exception:
            self.send_response(400)
            self.send_header("Content-Length", "12")
            self.end_headers()
            self.wfile.write(b"Invalid JSON")
            return

        event_type = data.get("type", "")
        event_data = data.get("data", {})

        if event_type == "session_snapshot" and isinstance(event_data, dict):
            _last_session_snapshot = dict(event_data)

        _queue_event(event_type, event_data)

        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"ok")

    def _handle_text_command(self):
        content_length = int(self.headers.get("Content-Length", 0))
        try:
            body = self.rfile.read(content_length)
            data = json.loads(body)
        except Exception:
            self.send_response(400)
            self.send_header("Content-Length", "12")
            self.end_headers()
            self.wfile.write(b"Invalid JSON")
            return

        text = str(data.get("text", "")).strip()
        if not text:
            self.send_response(400)
            self.send_header("Content-Length", "14")
            self.end_headers()
            self.wfile.write(b"Missing text")
            return

        if _ws_message_handler is not None:
            try:
                _ws_message_handler(text)
            except Exception:
                LOGGER.exception("Message handler exception for http text_command")
                self.send_response(500)
                self.send_header("Content-Length", "13")
                self.end_headers()
                self.wfile.write(b"Handler error")
                return

        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"ok")

    def _handle_dashboard_tts(self):
        content_length = int(self.headers.get("Content-Length", 0))
        try:
            body = self.rfile.read(content_length)
            data = json.loads(body)
        except Exception:
            self.send_response(400)
            self.send_header("Content-Length", "12")
            self.end_headers()
            self.wfile.write(b"Invalid JSON")
            return

        text = str(data.get("text", "")).strip()
        if not text:
            self.send_response(400)
            self.send_header("Content-Length", "14")
            self.end_headers()
            self.wfile.write(b"Missing text")
            return

        if _dashboard_tts_handler is not None:
            try:
                _dashboard_tts_handler(text)
            except Exception:
                LOGGER.exception("Dashboard TTS handler exception")
                self.send_response(500)
                self.send_header("Content-Length", "13")
                self.end_headers()
                self.wfile.write(b"Handler error")
                return

        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"ok")


class _ThreadingHTTPServer(ThreadingMixIn, HTTPServer):
    daemon_threads = True


# ── WebSocket broadcast loop ──

async def _broadcast_loop(stop_event: threading.Event) -> None:
    """Read events from queue and broadcast to all connected WebSocket clients."""
    LOGGER.info("Broadcast loop started")
    while not stop_event.is_set():
        try:
            payload = await asyncio.wait_for(_event_queue.get(), timeout=0.5)
        except asyncio.TimeoutError:
            await asyncio.sleep(0.01)
            continue
        except asyncio.CancelledError:
            return
        except Exception:
            LOGGER.exception("Broadcast loop exception")
            continue

        with _ws_lock:
            clients = list(_connected_ws)

        for ws in list(clients):
            try:
                await ws.send(payload)
            except ConnectionClosed:
                LOGGER.info("Broadcast: ConnectionClosed for ws, removing")
                _connected_ws.discard(ws)
            except Exception as e:
                LOGGER.exception("Broadcast: exception sending to ws: %s", e)
                _connected_ws.discard(ws)


async def _ws_handler(websocket) -> None:
    """Handle a single WebSocket connection."""
    _connected_ws.add(websocket)
    LOGGER.info("Dashboard WS client connected")

    try:
        await websocket.send(json.dumps({"type": "_heartbeat", "data": {"status": "connected"}, "ts": 0}))
        if _last_session_snapshot:
            await websocket.send(json.dumps({"type": "session_snapshot", "data": _last_session_snapshot, "ts": 0}, ensure_ascii=False))
        LOGGER.info("Heartbeat sent to dashboard client")
        # Run a separate receive task to keep the connection alive
        # without blocking send operations from the broadcast loop
        receive_task = asyncio.create_task(_ws_receive_loop(websocket))
        try:
            await websocket.wait_closed()
        finally:
            receive_task.cancel()
            try:
                await receive_task
            except asyncio.CancelledError:
                pass
    except ConnectionClosed:
        LOGGER.info("ConnectionClosed for dashboard client")
    except Exception:
        LOGGER.exception("WS handler error")
    finally:
        _connected_ws.discard(websocket)
        LOGGER.info("Dashboard WS client removed")


async def _ws_receive_loop(websocket) -> None:
    """Parse and dispatch incoming messages from WebSocket clients."""
    global _ws_msg_counter
    try:
        async for raw in websocket:
            data = raw if isinstance(raw, str) else raw.decode("utf-8")
            try:
                msg = json.loads(data)
            except (json.JSONDecodeError, ValueError):
                continue

            msg_type = msg.get("type", "")
            payload = msg.get("data", {})

            if msg_type == EVT_TEXT_COMMAND and _ws_message_handler is not None:
                text = payload.get("text", "").strip()
                LOGGER.info("Text command received from WS client: %s", repr(text))
                if text:
                    try:
                        _ws_message_handler(text)
                    except Exception:
                        LOGGER.exception("Message handler exception for text_command")
    except ConnectionClosed:
        pass


# ── Server runner ──

def run_server(host: str, port: int, stop_event: threading.Event) -> None:
    """Run HTTP + WebSocket server in the current thread."""
    global _server_loop

    # Start HTTP server on main port
    http_server = _ThreadingHTTPServer((host, port), _HTTPHandler)
    http_thread = threading.Thread(target=http_server.serve_forever, daemon=True)
    http_thread.start()
    LOGGER.info("HTTP server started on %s:%d", host, port)

    # Start WebSocket server on port+1
    ws_port = port + 1
    _dashboard_config["ws_port"] = ws_port

    async def _run():
        global _server_loop
        _server_loop = asyncio.get_running_loop()
        _server_loop_set.set()
        async with websockets.serve(_ws_handler, host, ws_port):
            LOGGER.info("WebSocket server started on %s:%d", host, ws_port)
            broadcast_task = asyncio.create_task(_broadcast_loop(stop_event))
            while not stop_event.is_set():
                await asyncio.sleep(0.1)
            broadcast_task.cancel()
            try:
                await broadcast_task
            except asyncio.CancelledError:
                pass

    asyncio.run(_run())
    http_server.shutdown()
    LOGGER.info("Dashboard servers stopped")
