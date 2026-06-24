#!/bin/bash
set -euo pipefail

if ! command -v opencode >/dev/null 2>&1; then
  echo "opencode not found in PATH." >&2
  exit 1
fi

exec opencode run --attach http://127.0.0.1:4096 --agent machine-spirit --format json "Reply briefly in the active persona language: Machine Spirit active."
