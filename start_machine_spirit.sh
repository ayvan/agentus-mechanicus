#!/bin/bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
VENV_DIR="$ROOT_DIR/.venv"
ENV_FILE="$ROOT_DIR/.env"
EXAMPLE_ENV_FILE="$ROOT_DIR/.env.example"
LOG_DIR="$ROOT_DIR/logs"
OPENCODE_LOG="$LOG_DIR/opencode_serve.log"
OPENCODE_PORT="4096"
STARTED_OPENCODE=0
OPENCODE_PID=""

resolve_model_ref() {
  local raw_model="$1"
  if [[ "$raw_model" == lmstudio/* ]]; then
    printf '%s' "$raw_model"
    return
  fi
  printf 'lmstudio/%s' "$raw_model"
}

build_opencode_config_content() {
  if [[ -z "${LMSTUDIO_MODEL:-}" ]]; then
    return
  fi

  local model_ref
  model_ref="$(resolve_model_ref "$LMSTUDIO_MODEL")"
  cat <<EOF
{"model":"${model_ref}","provider":{"lmstudio":{"options":{"baseURL":"${LMSTUDIO_BASE_URL:-http://127.0.0.1:1234/v1}","apiKey":"${LMSTUDIO_API_KEY:-lm-studio}"},"models":{"${LMSTUDIO_MODEL}":{"name":"${LMSTUDIO_MODEL}","limit":{"context":200000,"output":${LMSTUDIO_MAX_TOKENS:-4096}}}}}}}
EOF
}

cleanup() {
  if [[ "$STARTED_OPENCODE" == "1" && -n "$OPENCODE_PID" ]]; then
    if kill -0 "$OPENCODE_PID" >/dev/null 2>&1; then
      kill "$OPENCODE_PID" >/dev/null 2>&1 || true
      for _ in {1..20}; do
        if ! kill -0 "$OPENCODE_PID" >/dev/null 2>&1; then
          break
        fi
        sleep 0.2
      done
      if kill -0 "$OPENCODE_PID" >/dev/null 2>&1; then
        kill -9 "$OPENCODE_PID" >/dev/null 2>&1 || true
      fi
    fi
  fi
}

trap cleanup EXIT INT TERM

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "This starter is macOS-first and only supports Darwin right now." >&2
  exit 1
fi

if ! command -v python3 >/dev/null 2>&1; then
  echo "python3 is required but was not found." >&2
  exit 1
fi

if ! command -v opencode >/dev/null 2>&1; then
  echo "opencode is required but was not found in PATH." >&2
  exit 1
fi

mkdir -p "$ROOT_DIR/outputs" "$ROOT_DIR/recordings" "$ROOT_DIR/audio_tmp" "$ROOT_DIR/logs" "$ROOT_DIR/models/wakeword" "$ROOT_DIR/models/tts"

if [[ ! -f "$ENV_FILE" ]]; then
  cp "$EXAMPLE_ENV_FILE" "$ENV_FILE"
fi

upsert_env() {
  local key="$1"
  local value="$2"
  if grep -q "^${key}=" "$ENV_FILE"; then
    perl -0pi -e "s#^${key}=.*#${key}=${value}#mg" "$ENV_FILE"
  else
    printf '\n%s=%s\n' "$key" "$value" >> "$ENV_FILE"
  fi
}

if [[ -n "${LMSTUDIO_BASE_URL:-}" ]]; then
  upsert_env "LMSTUDIO_BASE_URL" "$LMSTUDIO_BASE_URL"
fi

if [[ -n "${LMSTUDIO_MODEL:-}" ]]; then
  upsert_env "LMSTUDIO_MODEL" "$LMSTUDIO_MODEL"
fi

if [[ -n "${LMSTUDIO_API_KEY:-}" ]]; then
  upsert_env "LMSTUDIO_API_KEY" "$LMSTUDIO_API_KEY"
fi

if [[ ! -d "$VENV_DIR" ]]; then
  python3 -m venv "$VENV_DIR"
fi

source "$VENV_DIR/bin/activate"
python -m pip install --upgrade pip
python -m pip install --upgrade "setuptools<81"
python -m pip install -r "$ROOT_DIR/requirements.txt"

python - <<'PY'
import os
from pathlib import Path

import openwakeword.utils

root = Path.cwd()
for path in [root / "outputs", root / "recordings", root / "audio_tmp", root / "logs", root / "models" / "wakeword", root / "models" / "tts"]:
    path.mkdir(parents=True, exist_ok=True)

openwakeword.utils.download_models()
print("openWakeWord models are ready")
PY

if ! grep -q '^TTS_SAY_VOICE=' "$ENV_FILE" || [[ -z "$(grep '^TTS_SAY_VOICE=' "$ENV_FILE" | cut -d= -f2-)" ]]; then
  if command -v say >/dev/null 2>&1; then
    SAY_VOICE="$(say -v '?' | awk '/Milena|Yuri/ {print $1; exit}')"
    if [[ -n "$SAY_VOICE" ]]; then
      upsert_env "TTS_SAY_VOICE" "$SAY_VOICE"
    fi
  fi
fi

set -a
source "$ENV_FILE"
set +a

if [[ -n "${LMSTUDIO_MODEL:-}" ]]; then
  export OPENCODE_CONFIG_CONTENT="$(build_opencode_config_content)"
fi

if nc -z 127.0.0.1 "$OPENCODE_PORT" >/dev/null 2>&1; then
  echo "OpenCode server already running on port $OPENCODE_PORT, will reuse it."
  echo "Note: project LM Studio overrides apply only to a freshly started OpenCode server."
else
  echo "Starting OpenCode server on port $OPENCODE_PORT..."
  opencode serve --hostname 127.0.0.1 --port "$OPENCODE_PORT" >"$OPENCODE_LOG" 2>&1 &
  OPENCODE_PID="$!"
  STARTED_OPENCODE=1

  for _ in {1..30}; do
    if nc -z 127.0.0.1 "$OPENCODE_PORT" >/dev/null 2>&1; then
      break
    fi
    sleep 1
  done

  if ! nc -z 127.0.0.1 "$OPENCODE_PORT" >/dev/null 2>&1; then
    echo "Failed to start OpenCode server. See $OPENCODE_LOG" >&2
    exit 1
  fi
fi

echo "Machine Spirit startup complete."
echo "Using .env from: $ENV_FILE"
echo "OpenCode URL: ${OPENCODE_URL:-http://127.0.0.1:4096}"
echo "LM Studio base URL: ${LMSTUDIO_BASE_URL:-http://127.0.0.1:1234/v1}"
echo "TTS backend: ${TTS_BACKEND:-say}"
echo "Starting voice loop..."

python -m voice.bridge --loop
