#!/bin/bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
VENV_DIR="$ROOT_DIR/.venv"
ENV_FILE="$ROOT_DIR/.env"
EXAMPLE_ENV_FILE="$ROOT_DIR/.env.example"
LOG_DIR="$ROOT_DIR/logs"
OPENCODE_LOG="$LOG_DIR/opencode_serve.log"
OPENCODE_PORT="4096"
DASHBOARD_PORT_DEFAULT="8765"
STARTED_OPENCODE=0
OPENCODE_PID=""
OS_NAME="$(uname -s)"

print_step() {
  printf '\n==> %s\n' "$1"
}

print_info() {
  printf '[INFO] %s\n' "$1"
}

print_warn() {
  printf '[WARN] %s\n' "$1"
}

print_error() {
  printf '[ERROR] %s\n' "$1" >&2
}

prompt_enter() {
  local message="$1"
  read -r -p "$message" _
}

prompt_yes_no() {
  local message="$1"
  local default_answer="${2:-y}"
  local prompt_suffix="[Y/n]"
  local reply=""

  if [[ "$default_answer" == "n" ]]; then
    prompt_suffix="[y/N]"
  fi

  while true; do
    read -r -p "$message $prompt_suffix " reply
    reply="${reply:-$default_answer}"
    case "$(printf '%s' "$reply" | tr '[:upper:]' '[:lower:]')" in
      y|yes)
        return 0
        ;;
      n|no)
        return 1
        ;;
    esac
  done
}

prompt_nonempty() {
  local message="$1"
  local default_value="${2:-}"
  local reply=""

  while true; do
    if [[ -n "$default_value" ]]; then
      read -r -p "$message [$default_value]: " reply
      reply="${reply:-$default_value}"
    else
      read -r -p "$message: " reply
    fi

    if [[ -n "$reply" ]]; then
      printf '%s' "$reply"
      return 0
    fi
  done
}

select_voice_language() {
  local reply=""
  while true; do
    printf '\n' >&2
    printf 'Choose the voice language:\n' >&2
    printf '  1) English\n' >&2
    printf '  2) Russian\n' >&2
    read -r -p 'Selection [1-2, default 1]: ' reply
    reply="${reply:-1}"
    case "$reply" in
      1) printf 'en'; return 0 ;;
      2) printf 'ru'; return 0 ;;
      en|EN|english|English) printf 'en'; return 0 ;;
      ru|RU|russian|Russian) printf 'ru'; return 0 ;;
    esac
  done
}

configure_voice_language() {
  local language="$1"
  upsert_env "VOICE_LANGUAGE" "$language"

  if [[ -z "$(read_env_value "VOICE_PROFILE")" ]]; then
    upsert_env "VOICE_PROFILE" "machine-spirit.$language"
  fi

  if [[ -z "$(read_env_value "WHISPER_LANGUAGE")" ]]; then
    upsert_env "WHISPER_LANGUAGE" "$language"
  fi

  if [[ -z "$(read_env_value "TTS_SILERO_LANGUAGE")" ]]; then
    if [[ "$language" == "ru" ]]; then
      upsert_env "TTS_SILERO_LANGUAGE" "ru"
    else
      upsert_env "TTS_SILERO_LANGUAGE" "en"
    fi
  fi

  if [[ -z "$(read_env_value "TTS_SILERO_MODEL_ID")" ]]; then
    if [[ "$language" == "ru" ]]; then
      upsert_env "TTS_SILERO_MODEL_ID" "v5_5_ru"
    else
      upsert_env "TTS_SILERO_MODEL_ID" "v3_en"
    fi
  fi

  if [[ -z "$(read_env_value "TTS_SILERO_VOICE")" ]]; then
    if [[ "$language" == "ru" ]]; then
      upsert_env "TTS_SILERO_VOICE" "xenia"
    else
      upsert_env "TTS_SILERO_VOICE" "en_80"
    fi
  fi
}

prompt_secret() {
  local message="$1"
  local reply=""
  while [[ -z "$reply" ]]; do
    read -r -s -p "$message: " reply
    printf '\n'
  done
  printf '%s' "$reply"
}

read_env_value() {
  local key="$1"
  python3 - "$ENV_FILE" "$key" <<'PY'
from pathlib import Path
import shlex
import sys

env_path = Path(sys.argv[1])
key = sys.argv[2]

if not env_path.exists():
    raise SystemExit(0)

needle = f"{key}="
for raw_line in env_path.read_text().splitlines():
    if raw_line.startswith(needle):
        value = raw_line[len(needle):]
        try:
            parts = shlex.split(value, posix=True)
        except ValueError:
            print(value)
            raise SystemExit(0)
        print(parts[0] if parts else "")
        raise SystemExit(0)
PY
}

env_flag_enabled() {
  local key="$1"
  local value=""
  value="$(read_env_value "$key")"
  value_lower="$(printf '%s' "$value" | tr '[:upper:]' '[:lower:]')"
  [[ "$value_lower" == "1" || "$value_lower" == "true" || "$value_lower" == "yes" || "$value_lower" == "on" ]]
}

quote_env_value() {
  python3 - "$1" <<'PY'
import shlex
import sys

print(shlex.quote(sys.argv[1]))
PY
}

upsert_env() {
  local key="$1"
  local value="$2"
  local serialized
  serialized="$(quote_env_value "$value")"

  python3 - "$ENV_FILE" "$key" "$serialized" <<'PY'
from pathlib import Path
import sys

env_path = Path(sys.argv[1])
key = sys.argv[2]
serialized = sys.argv[3]
lines = env_path.read_text().splitlines()
needle = f"{key}="

for index, line in enumerate(lines):
    if line.startswith(needle):
        lines[index] = f"{key}={serialized}"
        break
else:
    if lines and lines[-1] != "":
        lines.append("")
    lines.append(f"{key}={serialized}")

env_path.write_text("\n".join(lines) + "\n")
PY
}

ensure_command() {
  local command_name="$1"
  local install_message="$2"

  while ! command -v "$command_name" >/dev/null 2>&1; do
    print_warn "$command_name was not found in PATH."
    printf '%s\n' "$install_message"
    prompt_enter "Install it, then press Enter to re-check"
  done
}

port_is_open() {
  local port="$1"
  python3 - "$port" <<'PY'
import socket
import sys

port = int(sys.argv[1])
with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
    sock.settimeout(0.3)
    raise SystemExit(0 if sock.connect_ex(("127.0.0.1", port)) == 0 else 1)
PY
}

find_listening_pid() {
  local port="$1"

  if command -v lsof >/dev/null 2>&1; then
    lsof -ti tcp:"$port" -sTCP:LISTEN 2>/dev/null | head -n 1
    return 0
  fi

  if command -v fuser >/dev/null 2>&1; then
    fuser -n tcp "$port" 2>/dev/null | tr ' ' '\n' | head -n 1
    return 0
  fi

  if command -v ss >/dev/null 2>&1; then
    ss -ltnp 2>/dev/null | grep -E ":${port}[[:space:]]" | grep -o 'pid=[0-9]\+' | head -n 1 | cut -d= -f2
    return 0
  fi

  return 0
}

mark_ready() {
  local key="$1"
  upsert_env "$key" "true"
}

build_opencode_config_content() {
  python3 - <<'PY'
import json
import os


def env(name: str, default: str = "") -> str:
    value = os.getenv(name)
    return value if value is not None else default


provider = env("LLM_PROVIDER")
model = env("LLM_MODEL")
api_key = env("LLM_API_KEY")
base_url = env("LLM_BASE_URL")
max_tokens = int(env("LLM_MAX_TOKENS", "4096") or "4096")
context_window = int(env("LLM_CONTEXT_WINDOW", "200000") or "200000")

if provider == "lmstudio":
    if not model:
        raise SystemExit(0)
    base_url = base_url or "http://127.0.0.1:1234/v1"
    api_key = api_key or "lm-studio"
    config = {
        "model": f"lmstudio/{model}",
        "provider": {
            "lmstudio": {
                "npm": "@ai-sdk/openai-compatible",
                "name": "LM Studio (local)",
                "options": {
                    "baseURL": base_url,
                    "apiKey": api_key,
                },
                "models": {
                    model: {
                        "name": model,
                        "limit": {
                            "context": context_window,
                            "output": max_tokens,
                        },
                    }
                },
            }
        },
    }
elif provider == "ollama":
    if not model:
        raise SystemExit(0)
    base_url = base_url or "http://127.0.0.1:11434/v1"
    api_key = api_key or "ollama"
    config = {
        "model": f"ollama/{model}",
        "provider": {
            "ollama": {
                "npm": "@ai-sdk/openai-compatible",
                "name": "Ollama (local)",
                "options": {
                    "baseURL": base_url,
                    "apiKey": api_key,
                },
                "models": {
                    model: {
                        "name": model,
                        "limit": {
                            "context": context_window,
                            "output": max_tokens,
                        },
                    }
                },
            }
        },
    }
elif provider == "openai":
    if not model or not api_key:
        raise SystemExit(0)
    config = {
        "model": f"openai/{model}",
        "provider": {
            "openai": {
                "options": {
                    "apiKey": api_key,
                }
            }
        },
    }
elif provider == "anthropic":
    if not model or not api_key:
        raise SystemExit(0)
    config = {
        "model": f"anthropic/{model}",
        "provider": {
            "anthropic": {
                "options": {
                    "apiKey": api_key,
                }
            }
        },
    }
elif provider == "gemini":
    if not model or not api_key:
        raise SystemExit(0)
    config = {
        "model": f"google/{model}",
        "provider": {
            "google": {
                "options": {
                    "apiKey": api_key,
                }
            }
        },
    }
else:
    raise SystemExit(0)

print(json.dumps(config, ensure_ascii=True, separators=(",", ":")))
PY
}

select_llm_provider() {
  local reply=""
  while true; do
    printf '\n' >&2
    printf 'Choose the LLM provider:\n' >&2
    printf '  1) OpenAI\n' >&2
    printf '  2) Google Gemini (recommended)\n' >&2
    printf '  3) Anthropic\n' >&2
    printf '  4) Ollama\n' >&2
    printf '  5) LM Studio\n' >&2
    printf '  Recommendation: Gemini via Google AI Studio with model gemini-3.1-flash-lite\n' >&2
    printf '  AI Studio key page: https://aistudio.google.com/app/apikey\n' >&2
    printf '  Current free tier: up to 500 requests per day\n' >&2
    read -r -p 'Selection [1-5, default 2]: ' reply
    reply="${reply:-2}"
    case "$reply" in
      1) printf 'openai'; return 0 ;;
      2) printf 'gemini'; return 0 ;;
      3) printf 'anthropic'; return 0 ;;
      4) printf 'ollama'; return 0 ;;
      5) printf 'lmstudio'; return 0 ;;
    esac
  done
}

configure_llm_provider() {
  local provider="$1"
  local model=""
  local base_url=""
  local api_key=""

  case "$provider" in
    openai)
      model="$(prompt_nonempty 'OpenAI model ID' 'gpt-5.2')"
      api_key="$(prompt_secret 'OpenAI API key')"
      ;;
    gemini)
      print_info 'Recommended: create a key in Google AI Studio at https://aistudio.google.com/app/apikey'
      print_info 'Recommended Gemini model: gemini-3.1-flash-lite'
      print_info 'Current free tier: up to 500 requests per day'
      model="$(prompt_nonempty 'Gemini model ID' 'gemini-3.1-flash-lite')"
      api_key="$(prompt_secret 'Google Gemini API key')"
      ;;
    anthropic)
      model="$(prompt_nonempty 'Anthropic model ID' 'claude-sonnet-4-5')"
      api_key="$(prompt_secret 'Anthropic API key')"
      ;;
    ollama)
      model="$(prompt_nonempty 'Ollama model ID' 'qwen3:latest')"
      base_url="$(prompt_nonempty 'Ollama base URL' 'http://127.0.0.1:11434/v1')"
      api_key='ollama'
      ;;
    lmstudio)
      model="$(prompt_nonempty 'LM Studio model ID' 'qwen3.6-35b-a3b-mlx')"
      base_url="$(prompt_nonempty 'LM Studio base URL' 'http://127.0.0.1:1234/v1')"
      api_key='lm-studio'
      ;;
    *)
      print_error "Unsupported provider: $provider"
      exit 1
      ;;
  esac

  upsert_env "LLM_PROVIDER" "$provider"
  upsert_env "LLM_MODEL" "$model"
  upsert_env "LLM_BASE_URL" "$base_url"
  upsert_env "LLM_API_KEY" "$api_key"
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

if [[ "$OS_NAME" != "Darwin" && "$OS_NAME" != "Linux" ]]; then
  print_error "Use start_machine_spirit.ps1 on Windows. This shell starter targets macOS and Linux."
  exit 1
fi

print_step "Checking prerequisites"
if [[ "$OS_NAME" == "Darwin" ]]; then
  ensure_command "python3" $'Install Python three first.\nSuggested options:\n  brew install python\n  or download from https://www.python.org/downloads/'
else
  ensure_command "python3" $'Install Python three first.\nSuggested options:\n  sudo apt install python3 python3-venv python3-pip\n  or install it from your distribution packages.'
fi
ensure_command "opencode" $'Install OpenCode first.\nSuggested options:\n  npm install -g opencode-ai\n  or use your existing local installation.'

mkdir -p "$ROOT_DIR/outputs" "$ROOT_DIR/recordings" "$ROOT_DIR/audio_tmp" "$ROOT_DIR/logs" "$ROOT_DIR/models/wakeword" "$ROOT_DIR/models/tts"

if [[ ! -f "$ENV_FILE" ]]; then
  cp "$EXAMPLE_ENV_FILE" "$ENV_FILE"
fi

VOICE_LANGUAGE_VALUE="$(read_env_value "VOICE_LANGUAGE")"
if [[ -n "$VOICE_LANGUAGE_VALUE" ]]; then
  print_info "Using existing voice language: $VOICE_LANGUAGE_VALUE"
else
  print_step "Configuring voice language"
  VOICE_LANGUAGE_VALUE="$(select_voice_language)"
  configure_voice_language "$VOICE_LANGUAGE_VALUE"
fi

print_step "Preparing Python environment"
if [[ ! -d "$VENV_DIR" ]]; then
  python3 -m venv "$VENV_DIR"
fi
mark_ready "PYTHON_VENV_READY"

source "$VENV_DIR/bin/activate"

if env_flag_enabled "PYTHON_PIP_READY"; then
  print_info "Skipping pip install: PYTHON_PIP_READY=true"
else
  python -m pip install --upgrade pip
  python -m pip install --upgrade "setuptools<81"
  python -m pip install -r "$ROOT_DIR/requirements.txt"
  mark_ready "PYTHON_PIP_READY"
fi

print_step "Preparing voice models"
if env_flag_enabled "VOICE_MODELS_READY"; then
  print_info "Skipping voice model preparation: VOICE_MODELS_READY=true"
else
  python "$ROOT_DIR/scripts/prepare_voice_models.py" --env-file "$ENV_FILE"
  mark_ready "VOICE_MODELS_READY"
fi

if ! grep -q '^TTS_SAY_VOICE=' "$ENV_FILE" || [[ -z "$(grep '^TTS_SAY_VOICE=' "$ENV_FILE" | cut -d= -f2-)" ]]; then
  if [[ "$OS_NAME" == "Darwin" ]] && command -v say >/dev/null 2>&1; then
    SAY_VOICE="$(say -v '?' | awk '/Milena|Yuri/ {print $1; exit}')"
    if [[ -n "$SAY_VOICE" ]]; then
      upsert_env "TTS_SAY_VOICE" "$SAY_VOICE"
    fi
  fi
fi

print_info "Python environment and local voice models are ready."
LLM_PROVIDER="$(read_env_value "LLM_PROVIDER")"
if [[ -n "$LLM_PROVIDER" ]]; then
  print_info "Using existing LLM provider: $LLM_PROVIDER"
else
  print_step "Configuring LLM provider"
  LLM_PROVIDER="$(select_llm_provider)"
  configure_llm_provider "$LLM_PROVIDER"
fi

set -a
source "$ENV_FILE"
set +a

OPENCODE_CONFIG_CONTENT="$(build_opencode_config_content || true)"
if [[ -n "$OPENCODE_CONFIG_CONTENT" ]]; then
  export OPENCODE_CONFIG_CONTENT
fi

DASHBOARD_PORT="${DASHBOARD_PORT:-$DASHBOARD_PORT_DEFAULT}"

if port_is_open "$OPENCODE_PORT"; then
  print_warn "OpenCode server is already running on port $OPENCODE_PORT."
  if prompt_yes_no "Restart it now so the new LLM settings apply?" "y"; then
    EXISTING_PID="$(find_listening_pid "$OPENCODE_PORT" || true)"
    if [[ -z "$EXISTING_PID" ]]; then
      print_warn "Could not resolve the running OpenCode PID. Will reuse the current server."
    else
      kill "$EXISTING_PID"
      for _ in {1..30}; do
        if ! port_is_open "$OPENCODE_PORT"; then
          break
        fi
        sleep 1
      done
      if port_is_open "$OPENCODE_PORT"; then
        print_error "Failed to stop the existing OpenCode server on port $OPENCODE_PORT."
        exit 1
      fi
    fi
  else
    print_warn "Reusing the already running OpenCode server. The new provider settings may not apply until it is restarted."
  fi
fi

if ! port_is_open "$OPENCODE_PORT"; then
  print_step "Starting OpenCode server"
  opencode serve --hostname 127.0.0.1 --port "$OPENCODE_PORT" >"$OPENCODE_LOG" 2>&1 &
  OPENCODE_PID="$!"
  STARTED_OPENCODE=1

  for _ in {1..30}; do
    if port_is_open "$OPENCODE_PORT"; then
      break
    fi
    sleep 1
  done

  if ! port_is_open "$OPENCODE_PORT"; then
    print_error "Failed to start OpenCode server. See $OPENCODE_LOG"
    exit 1
  fi
fi

print_step "Starting Machine Spirit"
print_info "Environment file: $ENV_FILE"
print_info "OpenCode URL: ${OPENCODE_URL:-http://127.0.0.1:4096}"
print_info "LLM provider: ${LLM_PROVIDER:-unknown}"
print_info "LLM model: ${LLM_MODEL:-unset}"
print_info "Voice language: ${VOICE_LANGUAGE:-en}"
if [[ -n "${LLM_BASE_URL:-}" ]]; then
  print_info "LLM base URL: $LLM_BASE_URL"
fi
print_info "TTS backend: ${TTS_BACKEND:-silero}"
print_info "Dashboard port: $DASHBOARD_PORT"

python -m voice.bridge --loop --dashboard-port "$DASHBOARD_PORT"
