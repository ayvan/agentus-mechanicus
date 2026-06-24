#!/bin/bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
ENV_FILE="$ROOT_DIR/.env"

if [[ -f "$ENV_FILE" ]]; then
  set -a
  source "$ENV_FILE"
  set +a
fi

export OPENCODE_CONFIG_CONTENT="$((python3 - <<'PY'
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

config = None

if provider == "lmstudio" and model:
    config = {
        "model": f"lmstudio/{model}",
        "provider": {
            "lmstudio": {
                "npm": "@ai-sdk/openai-compatible",
                "name": "LM Studio (local)",
                "options": {
                    "baseURL": base_url or "http://127.0.0.1:1234/v1",
                    "apiKey": api_key or "lm-studio",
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
elif provider == "ollama" and model:
    config = {
        "model": f"ollama/{model}",
        "provider": {
            "ollama": {
                "npm": "@ai-sdk/openai-compatible",
                "name": "Ollama (local)",
                "options": {
                    "baseURL": base_url or "http://127.0.0.1:11434/v1",
                    "apiKey": api_key or "ollama",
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
elif provider == "openai" and model and api_key:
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
elif provider == "anthropic" and model and api_key:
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
elif provider == "gemini" and model and api_key:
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

print(json.dumps(config, ensure_ascii=True, separators=(",", ":")) if config else "")
PY
))"

if ! command -v opencode >/dev/null 2>&1; then
  echo "opencode not found in PATH." >&2
  exit 1
fi

exec opencode serve --hostname 127.0.0.1 --port 4096
