from __future__ import annotations

import argparse
import json
import logging
from logging.handlers import RotatingFileHandler
import os
import time
from datetime import datetime
from pathlib import Path

from .audio_io import iter_input_frames, list_input_devices, list_output_devices, record_seconds, record_until_silence, save_wav
from .config import VoiceConfig, load_config
from .i18n import load_persona_profile
from .opencode_client import OpenCodeSessionClient
from .state import BridgeContext, BridgeState, is_valid_ritual_reply, normalize_phrase
from .stt import WhisperTranscriber
from .tts import TextToSpeechEngine
from .wakeword import WakeWordDetection, WakeWordDetector


LOGGER = logging.getLogger("machine_spirit.bridge")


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


def choose_variant(options: tuple[str, ...], previous: str | None = None) -> str:
    for option in options:
        if option != previous:
            return option
    return options[0]


def perform_ritual_check(context: BridgeContext, ritual_reply: str | None = None) -> tuple[bool, str | None]:
    context.set_state(BridgeState.WAKE_DETECTED)

    if not context.should_require_ritual():
        context.set_state(BridgeState.RECORDING_REQUEST)
        return True, None

    context.set_state(BridgeState.RITUAL_REQUIRED)
    prompt = choose_variant(context.ritual_phrases.prompts, context.last_ritual_prompt)
    context.last_ritual_prompt = prompt

    if ritual_reply is None:
        context.set_state(BridgeState.RITUAL_LISTENING)
        return False, prompt

    context.set_state(BridgeState.RITUAL_LISTENING)
    if is_valid_ritual_reply(ritual_reply, context.ritual_phrases.accepted):
        context.set_state(BridgeState.RITUAL_VALIDATED)
        success = choose_variant(context.ritual_phrases.success, context.last_ritual_success)
        context.last_ritual_success = success
        context.ritual_attempts = 0
        return True, success

    context.set_state(BridgeState.RITUAL_FAILED)
    failure = choose_variant(context.ritual_phrases.failure, context.last_ritual_failure)
    context.last_ritual_failure = failure
    context.ritual_attempts += 1
    return False, failure


def run_opencode_request(context: BridgeContext, prompt: str) -> tuple[str, str | None]:
    context.set_state(BridgeState.WAITING_AGENT)
    client = OpenCodeSessionClient(context.config)
    session_id = client.ensure_session(context.session_id)
    LOGGER.info("Running OpenCode request via session API: prompt_chars=%s session=%s", len(prompt), session_id)
    try:
        result = client.prompt(session_id, prompt)
    except requests.RequestException as exc:
        raise RuntimeError(f"OpenCode session API request failed: {exc}") from exc
    return result.response_text, result.session_id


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
    print(f"{context.profile.cli.lmstudio_base_url_label}={context.config.lmstudio.base_url}")
    print(f"{context.profile.cli.wake_ritual_enabled_label}={context.config.ritual.enabled}")
    print(f"{context.profile.cli.wake_ritual_idle_minutes_label}={context.config.ritual.idle_minutes}")
    return 0


def run_probe(context: BridgeContext, prompt: str, ritual_reply: str | None) -> int:
    allowed, message = perform_ritual_check(context, ritual_reply=ritual_reply)
    if message:
        print(message)
    if not allowed:
        return 1

    context.pending_request_text = prompt
    LOGGER.info("Running probe mode: prompt_chars=%s", len(prompt))
    response_text, session_id = run_opencode_request(context, prompt)
    context.session_id = session_id
    context.last_response_text = response_text
    context.set_state(BridgeState.SPEAKING_RESPONSE)
    context.mark_successful_interaction(datetime.now())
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
    print("Микрофонный монитор активен. Говорите в микрофон.")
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
    print("Микрофонный монитор завершен.")
    return 0


def run_loop(context: BridgeContext) -> int:
    transcriber = WhisperTranscriber(context.config.whisper)
    detector = WakeWordDetector(context.config.wakeword) if _wake_backend(context) == "openwakeword" else None
    tts_engine = TextToSpeechEngine(context.config)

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

    try:
        while True:
            try:
                context.set_state(BridgeState.IDLE)
                context.reset_pending_request()
                top_detection = _wait_for_wake_activation(context, detector, transcriber)
                LOGGER.info(
                    "Wake activation detected: backend=%s name=%s score=%.4f",
                    _wake_backend(context),
                    top_detection.name,
                    top_detection.score,
                )

                if not _handle_ritual_if_needed(context, transcriber, tts_engine):
                    continue

                _speak_text(tts_engine, context.profile.spoken.request_capture)
                request_text = _capture_request_text(context, transcriber)
                if not request_text:
                    _speak_text(tts_engine, context.profile.spoken.request_not_recognized)
                    continue

                LOGGER.info("Transcribed request: %s", request_text)
                _announce_request_handling(context, tts_engine, request_text)
                if not _confirm_dangerous_request_if_needed(context, transcriber, tts_engine, request_text):
                    continue

                _speak_text(tts_engine, context.profile.spoken.processing)
                response_text, session_id = run_opencode_request(context, request_text)
                context.session_id = session_id
                context.last_response_text = response_text
                context.set_state(BridgeState.SPEAKING_RESPONSE)

                if not response_text:
                    response_text = context.profile.spoken.no_response

                print(response_text)
                _speak_text(tts_engine, response_text)
                context.mark_successful_interaction(datetime.now())
            except KeyboardInterrupt:
                raise
            except Exception as exc:
                _handle_loop_exception(context, tts_engine, exc)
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
) -> bool:
    allowed, message = perform_ritual_check(context, ritual_reply=None)
    if allowed:
        LOGGER.info("Ritual check bypassed: no ritual required")
        return True
    if message:
        LOGGER.info("Ritual required: prompt=%s", message)
        _speak_text(tts_engine, message)

    if context.config.audio.vad_enabled:
        ritual_audio = record_until_silence(
            _build_ritual_audio_config(context.config.audio, float(context.config.ritual.reply_timeout_seconds))
        )
    else:
        ritual_audio = record_seconds(context.config.audio, float(context.config.ritual.reply_timeout_seconds))
    ritual_result = transcriber.transcribe_audio(ritual_audio)
    ritual_reply = ritual_result.text.strip()
    LOGGER.info("Ritual reply: %s", ritual_reply)

    allowed, message = perform_ritual_check(context, ritual_reply=ritual_reply)
    if message:
        _speak_text(tts_engine, message)
    return allowed


def _capture_request_text(context: BridgeContext, transcriber: WhisperTranscriber) -> str:
    context.set_state(BridgeState.RECORDING_REQUEST)
    LOGGER.info("Capturing request audio: vad_enabled=%s", context.config.audio.vad_enabled)
    if context.config.audio.vad_enabled:
        recorded_audio = record_until_silence(context.config.audio)
    else:
        recorded_audio = record_seconds(context.config.audio, context.config.audio.request_listen_seconds)
    context.set_state(BridgeState.TRANSCRIBING_REQUEST)
    result = transcriber.transcribe_audio(recorded_audio)
    context.pending_request_text = result.text.strip()
    LOGGER.info(
        "Request transcription complete: text_chars=%s duration=%.2fs",
        len(context.pending_request_text or ""),
        recorded_audio.duration_seconds,
    )
    return context.pending_request_text or ""


def _confirm_dangerous_request_if_needed(
    context: BridgeContext,
    transcriber: WhisperTranscriber,
    tts_engine: TextToSpeechEngine,
    request_text: str,
) -> bool:
    if not _requires_confirmation(context, request_text):
        LOGGER.info("Request classified as non-destructive; confirmation not required")
        return True

    context.set_state(BridgeState.CONFIRMING_ACTION)
    context.pending_confirmation_text = request_text
    LOGGER.info("Dangerous request detected; requesting spoken confirmation")
    _speak_text(tts_engine, context.profile.safety.confirmation_prompt)
    confirmation_reply = _capture_short_reply(context, transcriber, float(context.config.ritual.reply_timeout_seconds))
    normalized_reply = normalize_phrase(confirmation_reply)
    confirmation_phrase = normalize_phrase(context.config.control_phrases.confirmation)
    cancel_phrase = normalize_phrase(context.config.control_phrases.cancel)

    if normalized_reply == confirmation_phrase:
        LOGGER.info("Dangerous request confirmed by user")
        _speak_text(tts_engine, context.profile.safety.confirmation_confirmed)
        return True
    if normalized_reply == cancel_phrase:
        LOGGER.info("Dangerous request cancelled by user")
        _speak_text(tts_engine, context.profile.safety.confirmation_cancelled)
        return False

    LOGGER.info("Dangerous request rejected: confirmation phrase not recognized")
    _speak_text(tts_engine, context.profile.safety.confirmation_failed)
    return False


def _announce_request_handling(
    context: BridgeContext,
    tts_engine: TextToSpeechEngine,
    request_text: str,
) -> None:
    if _is_search_like_request(request_text):
        LOGGER.info("Request classified as search-like")
        _speak_text(tts_engine, context.profile.spoken.info_ack_search)
        return
    if _is_analysis_like_request(request_text):
        LOGGER.info("Request classified as analysis-like")
        _speak_text(tts_engine, context.profile.spoken.info_ack_analysis)
        return
    LOGGER.info("Request classified as action-like")
    _speak_text(tts_engine, context.profile.spoken.action_plan_prefix)


def _requires_confirmation(context: BridgeContext, request_text: str) -> bool:
    normalized_request = normalize_phrase(request_text)
    return any(keyword in normalized_request for keyword in context.profile.safety.dangerous_keywords)


def _is_search_like_request(request_text: str) -> bool:
    normalized_request = normalize_phrase(request_text)
    return any(
        marker in normalized_request
        for marker in (
            "найди",
            "поиск",
            "поищи",
            "покажи где",
            "отыщи",
            "search",
            "find",
        )
    )


def _is_analysis_like_request(request_text: str) -> bool:
    normalized_request = normalize_phrase(request_text)
    return any(
        marker in normalized_request
        for marker in (
            "проанализируй",
            "объясни",
            "что делает",
            "почему",
            "разбери",
            "inspect",
            "analyze",
            "explain",
        )
    )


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
    LOGGER.info(
        "Waiting for speech wake phrase: listen_seconds=%.2f phrases=%s",
        context.config.wakeword.speech_listen_seconds,
        list(context.profile.wake.phrases),
    )
    while True:
        if context.config.audio.vad_enabled:
            recorded_audio = record_until_silence(wake_audio_config)
        else:
            recorded_audio = record_seconds(wake_audio_config, context.config.wakeword.speech_listen_seconds)

        if recorded_audio.duration_seconds <= 0:
            LOGGER.info("Speech wake capture returned empty audio; continuing")
            continue

        result = transcriber.transcribe_audio(recorded_audio)
        wake_text = result.text.strip()
        normalized_wake_text = normalize_phrase(wake_text)
        LOGGER.info("Speech wake transcription: %s", wake_text)
        matched_phrase = _match_wake_phrase(normalized_wake_text, context.profile.wake.phrases)
        if not matched_phrase:
            LOGGER.info("Speech wake phrase did not match configured phrases")
            continue

        LOGGER.info("Speech wake phrase matched: %s", matched_phrase)
        return WakeWordDetection(name=matched_phrase, score=1.0, threshold=1.0)


def _build_ritual_audio_config(audio_config, reply_timeout_seconds: float):
    return audio_config.__class__(
        input_device=audio_config.input_device,
        output_device=audio_config.output_device,
        sample_rate=audio_config.sample_rate,
        channels=audio_config.channels,
        wakeword_listen_seconds=audio_config.wakeword_listen_seconds,
        request_listen_seconds=max(1, int(reply_timeout_seconds)),
        vad_enabled=audio_config.vad_enabled,
        vad_mode=audio_config.vad_mode,
        vad_frame_ms=audio_config.vad_frame_ms,
        vad_start_timeout_seconds=reply_timeout_seconds,
        vad_silence_seconds=audio_config.vad_silence_seconds,
        vad_preroll_ms=audio_config.vad_preroll_ms,
    )


def _wake_backend(context: BridgeContext) -> str:
    backend = context.config.wakeword.backend.strip().lower()
    if backend in {"speech", "openwakeword"}:
        return backend
    if context.config.wakeword.model_paths or context.config.wakeword.builtin_models:
        return "openwakeword"
    return "speech"


def _match_wake_phrase(normalized_text: str, phrases: tuple[str, ...]) -> str | None:
    for phrase in phrases:
        normalized_phrase = normalize_phrase(phrase)
        if normalized_phrase in normalized_text:
            return phrase
    return None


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
    try:
        tts_engine.speak(text)
    except Exception as exc:
        LOGGER.exception("TTS playback failed: %s", exc)
        print(text)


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
        help="List macOS audio input and output devices",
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
    return parser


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
        raise SystemExit(run_loop(context))

    if args.probe_opencode:
        raise SystemExit(run_probe(context, args.prompt, args.ritual_reply))

    raise SystemExit(run_dry(context, args.prompt, args.ritual_reply))


if __name__ == "__main__":
    main()
