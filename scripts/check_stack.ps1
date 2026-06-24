Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$RootDir = Split-Path -Parent $PSScriptRoot
$ActivateScript = Join-Path $RootDir ".venv\Scripts\Activate.ps1"

Write-Host "Checking Machine Spirit stack..."

if (-not (Get-Command python -ErrorAction SilentlyContinue) -and -not (Get-Command py -ErrorAction SilentlyContinue)) {
    throw "[FAIL] Python three not found"
}

if (-not (Get-Command opencode -ErrorAction SilentlyContinue)) {
    throw "[FAIL] opencode not found"
}

Write-Host "[OK] opencode found"

if (-not (Test-Path $ActivateScript)) {
    throw "[FAIL] .venv not found. Run .\scripts\bootstrap_windows.ps1 or .\start_machine_spirit.ps1 first."
}

. $ActivateScript
Write-Host "[OK] python found: $(python --version 2>&1)"

$code = @'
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
'@
python -c $code

if (-not (Test-Path (Join-Path $RootDir "AGENTS.md"))) {
    throw "[FAIL] AGENTS.md missing"
}
Write-Host "[OK] AGENTS.md found"

if (-not (Test-Path (Join-Path $RootDir ".opencode\opencode.json"))) {
    throw "[FAIL] .opencode/opencode.json missing"
}
Write-Host "[OK] local opencode config found"
Write-Host "[OK] Stack check complete"
