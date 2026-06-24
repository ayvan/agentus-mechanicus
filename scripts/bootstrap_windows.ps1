Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$RootDir = Split-Path -Parent $PSScriptRoot
$VenvDir = Join-Path $RootDir ".venv"

function Get-PythonCommandSpec {
    if (Get-Command py -ErrorAction SilentlyContinue) {
        return [pscustomobject]@{ Exe = "py"; BaseArgs = @("-3") }
    }
    if (Get-Command python -ErrorAction SilentlyContinue) {
        return [pscustomobject]@{ Exe = "python"; BaseArgs = @() }
    }
    throw "Python three is required but was not found in PATH."
}

$Python = Get-PythonCommandSpec

if (-not (Test-Path $VenvDir)) {
    & $Python.Exe @($Python.BaseArgs + @("-m", "venv", $VenvDir))
}

. (Join-Path $VenvDir "Scripts\Activate.ps1")
python -m pip install --upgrade pip
python -m pip install --upgrade "setuptools<81"
python -m pip install -r (Join-Path $RootDir "requirements.txt")

Write-Host "Bootstrap complete."
Write-Host ""
Write-Host "Next steps:"
Write-Host "one. Allow microphone access for Windows Terminal, PowerShell, or your launcher app in Windows Privacy settings."
Write-Host "two. Run: .\scripts\check_stack.ps1"
Write-Host "three. Run: .\scripts\start_opencode.ps1"
Write-Host "four. In another PowerShell window, run: .\scripts\probe_agent.ps1"
