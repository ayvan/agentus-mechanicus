Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

if (-not (Get-Command opencode -ErrorAction SilentlyContinue)) {
    throw "opencode not found in PATH."
}

& opencode run --attach http://127.0.0.1:4096 --agent machine-spirit --format json "Reply briefly in the active persona language: Machine Spirit active."
