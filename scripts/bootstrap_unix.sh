#!/bin/bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
OS_NAME="$(uname -s)"

if [[ "$OS_NAME" != "Darwin" && "$OS_NAME" != "Linux" ]]; then
  echo "Use the PowerShell bootstrap on Windows. This shell bootstrap targets macOS and Linux." >&2
  exit 1
fi

if ! command -v python3 >/dev/null 2>&1; then
  echo "python3 is required but not found in PATH." >&2
  exit 1
fi

if [[ ! -d "$ROOT_DIR/.venv" ]]; then
  python3 -m venv "$ROOT_DIR/.venv"
fi

source "$ROOT_DIR/.venv/bin/activate"
python -m pip install --upgrade pip
python -m pip install --upgrade "setuptools<81"
python -m pip install -r "$ROOT_DIR/requirements.txt"

cat <<'EOF'
Bootstrap complete.

Next steps:
1. Verify microphone access for your terminal app and audio stack.
2. Run: ./scripts/check_stack.sh
3. Run: ./scripts/start_opencode.sh
4. In another terminal, run: ./scripts/probe_agent.sh
EOF
