#!/bin/bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "This project is currently macOS-first. Current OS is not macOS." >&2
  exit 1
fi

echo "Checking macOS-first Machine Spirit stack..."

if ! command -v python3 >/dev/null 2>&1; then
  echo "[FAIL] python3 not found"
  exit 1
else
  echo "[OK] python3 found: $(python3 --version 2>&1)"
fi

if ! command -v opencode >/dev/null 2>&1; then
  echo "[FAIL] opencode not found"
  exit 1
else
  echo "[OK] opencode found"
fi

if [[ ! -d "$ROOT_DIR/.venv" ]]; then
  echo "[FAIL] .venv not found. Run ./scripts/bootstrap_macos.sh first."
  exit 1
fi

source "$ROOT_DIR/.venv/bin/activate"

python - <<'PY'
import importlib
mods = [
    "numpy",
    "sounddevice",
    "soundfile",
    "openwakeword",
    "faster_whisper",
    "webrtcvad",
    "dotenv",
]
missing = []
for mod in mods:
    try:
        importlib.import_module(mod)
    except Exception:
        missing.append(mod)

if missing:
    raise SystemExit(f"Missing Python modules: {', '.join(missing)}")

print("[OK] Python modules import successfully")
PY

if [[ ! -f "$ROOT_DIR/AGENTS.md" ]]; then
  echo "[FAIL] AGENTS.md missing"
  exit 1
else
  echo "[OK] AGENTS.md found"
fi

if [[ ! -f "$ROOT_DIR/.opencode/opencode.json" ]]; then
  echo "[FAIL] .opencode/opencode.json missing"
  exit 1
else
  echo "[OK] local opencode config found"
fi

echo "[OK] Stack check complete"
