#!/bin/bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
ENV_FILE="$ROOT_DIR/.env"

if [[ -f "$ENV_FILE" ]]; then
  set -a
  source "$ENV_FILE"
  set +a
fi

resolve_model_ref() {
  local raw_model="$1"
  if [[ "$raw_model" == lmstudio/* ]]; then
    printf '%s' "$raw_model"
    return
  fi
  printf 'lmstudio/%s' "$raw_model"
}

if [[ -n "${LMSTUDIO_MODEL:-}" ]]; then
  MODEL_REF="$(resolve_model_ref "$LMSTUDIO_MODEL")"
  export OPENCODE_CONFIG_CONTENT="{\"model\":\"${MODEL_REF}\",\"provider\":{\"lmstudio\":{\"options\":{\"baseURL\":\"${LMSTUDIO_BASE_URL:-http://127.0.0.1:1234/v1}\",\"apiKey\":\"${LMSTUDIO_API_KEY:-lm-studio}\"},\"models\":{\"${LMSTUDIO_MODEL}\":{\"name\":\"${LMSTUDIO_MODEL}\",\"limit\":{\"context\":200000,\"output\":${LMSTUDIO_MAX_TOKENS:-4096}}}}}}}"
fi

if ! command -v opencode >/dev/null 2>&1; then
  echo "opencode not found in PATH." >&2
  exit 1
fi

exec opencode serve --hostname 127.0.0.1 --port 4096
