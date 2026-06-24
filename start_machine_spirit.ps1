Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$RootDir = $PSScriptRoot
$VenvDir = Join-Path $RootDir ".venv"
$EnvFile = Join-Path $RootDir ".env"
$ExampleEnvFile = Join-Path $RootDir ".env.example"
$LogDir = Join-Path $RootDir "logs"
$OpencodeLog = Join-Path $LogDir "opencode_serve.log"
$OpencodePort = 4096
$DashboardPortDefault = 8765
$StartedOpencode = $false
$OpencodeProcess = $null

function Write-Step([string]$Message) {
    Write-Host ""
    Write-Host "==> $Message"
}

function Write-Info([string]$Message) {
    Write-Host "[INFO] $Message"
}

function Write-Warn([string]$Message) {
    Write-Host "[WARN] $Message"
}

function Read-Enter([string]$Message) {
    Read-Host $Message | Out-Null
}

function Confirm-YesNo([string]$Message, [bool]$DefaultYes = $true) {
    $suffix = if ($DefaultYes) { "[Y/n]" } else { "[y/N]" }
    while ($true) {
        $reply = (Read-Host "$Message $suffix").Trim()
        if ([string]::IsNullOrWhiteSpace($reply)) {
            return $DefaultYes
        }
        switch ($reply.ToLowerInvariant()) {
            "y" { return $true }
            "yes" { return $true }
            "n" { return $false }
            "no" { return $false }
        }
    }
}

function Read-NonEmpty([string]$Message, [string]$DefaultValue = "") {
    while ($true) {
        $prompt = if ($DefaultValue) { "$Message [$DefaultValue]" } else { $Message }
        $reply = (Read-Host $prompt).Trim()
        if (-not $reply -and $DefaultValue) {
            return $DefaultValue
        }
        if ($reply) {
            return $reply
        }
    }
}

function Read-SecretValue([string]$Message) {
    while ($true) {
        $secure = Read-Host $Message -AsSecureString
        $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
        try {
            $plain = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr)
        }
        finally {
            [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
        }
        if ($plain) {
            return $plain
        }
    }
}

function Get-PythonCommandSpec {
    if (Get-Command py -ErrorAction SilentlyContinue) {
        return [pscustomobject]@{ Exe = "py"; BaseArgs = @("-3") }
    }
    if (Get-Command python -ErrorAction SilentlyContinue) {
        return [pscustomobject]@{ Exe = "python"; BaseArgs = @() }
    }
    throw "Python three is required but was not found in PATH."
}

function Invoke-PythonCapture($Python, [string]$Code, [string[]]$Arguments = @()) {
    $output = & $Python.Exe @($Python.BaseArgs + @("-c", $Code) + $Arguments)
    return [string]::Join([Environment]::NewLine, @($output)).Trim()
}

function Get-EnvValue([string]$Key) {
    $code = @'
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
'@
    return Invoke-PythonCapture $script:Python $code @($EnvFile, $Key)
}

function Get-EnvFlag([string]$Key) {
    $value = (Get-EnvValue $Key).ToLowerInvariant()
    return $value -in @("1", "true", "yes", "on")
}

function Set-EnvValue([string]$Key, [string]$Value) {
    $code = @'
from pathlib import Path
import shlex
import sys

env_path = Path(sys.argv[1])
key = sys.argv[2]
value = sys.argv[3]
serialized = shlex.quote(value)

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
'@
    Invoke-PythonCapture $script:Python $code @($EnvFile, $Key, $Value) | Out-Null
}

function Ensure-Command([string]$Name, [string]$InstallMessage) {
    while (-not (Get-Command $Name -ErrorAction SilentlyContinue)) {
        Write-Warn "$Name was not found in PATH."
        Write-Host $InstallMessage
        Read-Enter "Install it, then press Enter to re-check"
    }
}

function Select-VoiceLanguage {
    while ($true) {
        Write-Host ""
        Write-Host "Choose the voice language:"
        Write-Host "  1) English"
        Write-Host "  2) Russian"
        $reply = (Read-Host "Selection [1-2, default 1]").Trim()
        if (-not $reply) { $reply = "1" }
        switch ($reply.ToLowerInvariant()) {
            "1" { return "en" }
            "en" { return "en" }
            "english" { return "en" }
            "2" { return "ru" }
            "ru" { return "ru" }
            "russian" { return "ru" }
        }
    }
}

function Configure-VoiceLanguage([string]$Language) {
    Set-EnvValue "VOICE_LANGUAGE" $Language

    if (-not (Get-EnvValue "VOICE_PROFILE")) {
        Set-EnvValue "VOICE_PROFILE" "machine-spirit.$Language"
    }

    if (-not (Get-EnvValue "WHISPER_LANGUAGE")) {
        Set-EnvValue "WHISPER_LANGUAGE" $Language
    }

    if (-not (Get-EnvValue "TTS_SILERO_LANGUAGE")) {
        Set-EnvValue "TTS_SILERO_LANGUAGE" $(if ($Language -eq "ru") { "ru" } else { "en" })
    }

    if (-not (Get-EnvValue "TTS_SILERO_MODEL_ID")) {
        Set-EnvValue "TTS_SILERO_MODEL_ID" $(if ($Language -eq "ru") { "v5_5_ru" } else { "v3_en" })
    }

    if (-not (Get-EnvValue "TTS_SILERO_VOICE")) {
        Set-EnvValue "TTS_SILERO_VOICE" $(if ($Language -eq "ru") { "xenia" } else { "en_80" })
    }
}

function Select-LlmProvider {
    while ($true) {
        Write-Host ""
        Write-Host "Choose the LLM provider:"
        Write-Host "  1) OpenAI"
        Write-Host "  2) Google Gemini (recommended)"
        Write-Host "  3) Anthropic"
        Write-Host "  4) Ollama"
        Write-Host "  5) LM Studio"
        Write-Host "  Recommendation: Gemini via Google AI Studio with model gemini-3.1-flash-lite"
        Write-Host "  AI Studio key page: https://aistudio.google.com/app/apikey"
        Write-Host "  Current free tier: up to 500 requests per day"
        $reply = (Read-Host "Selection [1-5, default 2]").Trim()
        if (-not $reply) { $reply = "2" }
        switch ($reply.ToLowerInvariant()) {
            "1" { return "openai" }
            "2" { return "gemini" }
            "3" { return "anthropic" }
            "4" { return "ollama" }
            "5" { return "lmstudio" }
        }
    }
}

function Configure-LlmProvider([string]$Provider) {
    switch ($Provider) {
        "openai" {
            $model = Read-NonEmpty "OpenAI model ID" "gpt-5.2"
            $apiKey = Read-SecretValue "OpenAI API key"
            $baseUrl = ""
        }
        "gemini" {
            Write-Info "Recommended: create a key in Google AI Studio at https://aistudio.google.com/app/apikey"
            Write-Info "Recommended Gemini model: gemini-3.1-flash-lite"
            Write-Info "Current free tier: up to 500 requests per day"
            $model = Read-NonEmpty "Gemini model ID" "gemini-3.1-flash-lite"
            $apiKey = Read-SecretValue "Google Gemini API key"
            $baseUrl = ""
        }
        "anthropic" {
            $model = Read-NonEmpty "Anthropic model ID" "claude-sonnet-4-5"
            $apiKey = Read-SecretValue "Anthropic API key"
            $baseUrl = ""
        }
        "ollama" {
            $model = Read-NonEmpty "Ollama model ID" "qwen3:latest"
            $baseUrl = Read-NonEmpty "Ollama base URL" "http://127.0.0.1:11434/v1"
            $apiKey = "ollama"
        }
        "lmstudio" {
            $model = Read-NonEmpty "LM Studio model ID" "qwen3.6-35b-a3b-mlx"
            $baseUrl = Read-NonEmpty "LM Studio base URL" "http://127.0.0.1:1234/v1"
            $apiKey = "lm-studio"
        }
        default {
            throw "Unsupported provider: $Provider"
        }
    }

    Set-EnvValue "LLM_PROVIDER" $Provider
    Set-EnvValue "LLM_MODEL" $model
    Set-EnvValue "LLM_BASE_URL" $baseUrl
    Set-EnvValue "LLM_API_KEY" $apiKey
}

function Import-DotEnvToProcess {
    $code = @'
from pathlib import Path
import json
import shlex
import sys

env_path = Path(sys.argv[1])
result = {}

for raw_line in env_path.read_text().splitlines():
    if not raw_line or raw_line.lstrip().startswith("#") or "=" not in raw_line:
        continue
    key, value = raw_line.split("=", 1)
    key = key.strip()
    value = value.strip()
    try:
        parts = shlex.split(value, posix=True)
    except ValueError:
        parts = [value]
    result[key] = parts[0] if parts else ""

print(json.dumps(result, ensure_ascii=True))
'@
    $json = Invoke-PythonCapture $script:Python $code @($EnvFile)
    if (-not $json) {
        return
    }
    $values = $json | ConvertFrom-Json -AsHashtable
    foreach ($entry in $values.GetEnumerator()) {
        [Environment]::SetEnvironmentVariable($entry.Key, [string]$entry.Value, "Process")
    }
}

function Get-OpencodeConfigContent {
    $code = @'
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
'@
    return Invoke-PythonCapture $script:Python $code
}

function Test-TcpPort([int]$Port) {
    try {
        $client = [System.Net.Sockets.TcpClient]::new()
        $iar = $client.BeginConnect("127.0.0.1", $Port, $null, $null)
        if (-not $iar.AsyncWaitHandle.WaitOne(300)) {
            $client.Close()
            return $false
        }
        $client.EndConnect($iar)
        $client.Close()
        return $true
    }
    catch {
        return $false
    }
}

function Get-ProcessIdListeningOnPort([int]$Port) {
    try {
        $connection = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction Stop | Select-Object -First 1
        if ($connection) {
            return [int]$connection.OwningProcess
        }
    }
    catch {
    }
    return $null
}

function Cleanup {
    if ($script:StartedOpencode -and $script:OpencodeProcess -and -not $script:OpencodeProcess.HasExited) {
        try {
            Stop-Process -Id $script:OpencodeProcess.Id -ErrorAction SilentlyContinue
        }
        catch {
        }
    }
}

$script:Python = Get-PythonCommandSpec

try {
    Write-Step "Checking prerequisites"
    Ensure-Command "opencode" "Install OpenCode first. Suggested options: npm install -g opencode-ai"
    if (-not (Get-Command python -ErrorAction SilentlyContinue) -and -not (Get-Command py -ErrorAction SilentlyContinue)) {
        Write-Warn "python was not found in PATH."
        Read-Enter "Install Python three, then press Enter to re-check"
        $script:Python = Get-PythonCommandSpec
    }

    New-Item -ItemType Directory -Force -Path (Join-Path $RootDir "outputs") | Out-Null
    New-Item -ItemType Directory -Force -Path (Join-Path $RootDir "recordings") | Out-Null
    New-Item -ItemType Directory -Force -Path (Join-Path $RootDir "audio_tmp") | Out-Null
    New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
    New-Item -ItemType Directory -Force -Path (Join-Path $RootDir "models\wakeword") | Out-Null
    New-Item -ItemType Directory -Force -Path (Join-Path $RootDir "models\tts") | Out-Null

    if (-not (Test-Path $EnvFile)) {
        Copy-Item $ExampleEnvFile $EnvFile
    }

    $voiceLanguageValue = Get-EnvValue "VOICE_LANGUAGE"
    if ($voiceLanguageValue) {
        Write-Info "Using existing voice language: $voiceLanguageValue"
    }
    else {
        Write-Step "Configuring voice language"
        $voiceLanguageValue = Select-VoiceLanguage
        Configure-VoiceLanguage $voiceLanguageValue
    }

    Write-Step "Preparing Python environment"
    if (-not (Test-Path $VenvDir)) {
        & $script:Python.Exe @($script:Python.BaseArgs + @("-m", "venv", $VenvDir))
    }
    Set-EnvValue "PYTHON_VENV_READY" "true"

    . (Join-Path $VenvDir "Scripts\Activate.ps1")

    if (Get-EnvFlag "PYTHON_PIP_READY") {
        Write-Info "Skipping pip install: PYTHON_PIP_READY=true"
    }
    else {
        python -m pip install --upgrade pip
        python -m pip install --upgrade "setuptools<81"
        python -m pip install -r (Join-Path $RootDir "requirements.txt")
        Set-EnvValue "PYTHON_PIP_READY" "true"
    }

    Write-Step "Preparing voice models"
    if (Get-EnvFlag "VOICE_MODELS_READY") {
        Write-Info "Skipping voice model preparation: VOICE_MODELS_READY=true"
    }
    else {
        python (Join-Path $RootDir "scripts\prepare_voice_models.py") --env-file $EnvFile
        Set-EnvValue "VOICE_MODELS_READY" "true"
    }

    Write-Info "Python environment and local voice models are ready."
    $llmProvider = Get-EnvValue "LLM_PROVIDER"
    if ($llmProvider) {
        Write-Info "Using existing LLM provider: $llmProvider"
    }
    else {
        Write-Step "Configuring LLM provider"
        $llmProvider = Select-LlmProvider
        Configure-LlmProvider $llmProvider
    }

    Import-DotEnvToProcess
    $opencodeConfig = Get-OpencodeConfigContent
    if ($opencodeConfig) {
        $env:OPENCODE_CONFIG_CONTENT = $opencodeConfig
    }

    $dashboardPort = if ($env:DASHBOARD_PORT) { [int]$env:DASHBOARD_PORT } else { $DashboardPortDefault }

    if (Test-TcpPort $OpencodePort) {
        Write-Warn "OpenCode server is already running on port $OpencodePort."
        if (Confirm-YesNo "Restart it now so the new LLM settings apply?" $true) {
            $existingPid = Get-ProcessIdListeningOnPort $OpencodePort
            if ($null -eq $existingPid) {
                Write-Warn "Could not resolve the running OpenCode PID. Will reuse the current server."
            }
            else {
                Stop-Process -Id $existingPid -ErrorAction SilentlyContinue
                for ($i = 0; $i -lt 30; $i++) {
                    if (-not (Test-TcpPort $OpencodePort)) {
                        break
                    }
                    Start-Sleep -Seconds 1
                }
                if (Test-TcpPort $OpencodePort) {
                    throw "Failed to stop the existing OpenCode server on port $OpencodePort."
                }
            }
        }
        else {
            Write-Warn "Reusing the already running OpenCode server. The new provider settings may not apply until it is restarted."
        }
    }

    if (-not (Test-TcpPort $OpencodePort)) {
        Write-Step "Starting OpenCode server"
        $opencodeErrLog = Join-Path $LogDir "opencode_serve.err.log"
        $script:OpencodeProcess = Start-Process -FilePath "opencode" -ArgumentList @("serve", "--hostname", "127.0.0.1", "--port", "$OpencodePort") -RedirectStandardOutput $OpencodeLog -RedirectStandardError $opencodeErrLog -PassThru -WindowStyle Hidden
        $script:StartedOpencode = $true

        for ($i = 0; $i -lt 30; $i++) {
            if (Test-TcpPort $OpencodePort) {
                break
            }
            Start-Sleep -Seconds 1
        }

        if (-not (Test-TcpPort $OpencodePort)) {
            throw "Failed to start OpenCode server. See $OpencodeLog"
        }
    }

    Write-Step "Starting Machine Spirit"
    Write-Info "Environment file: $EnvFile"
    $opencodeUrl = if ($env:OPENCODE_URL) { $env:OPENCODE_URL } else { "http://127.0.0.1:4096" }
    $llmProviderLabel = if ($env:LLM_PROVIDER) { $env:LLM_PROVIDER } else { "unknown" }
    $llmModelLabel = if ($env:LLM_MODEL) { $env:LLM_MODEL } else { "unset" }
    $voiceLanguageLabel = if ($env:VOICE_LANGUAGE) { $env:VOICE_LANGUAGE } else { "en" }
    $ttsBackendLabel = if ($env:TTS_BACKEND) { $env:TTS_BACKEND } else { "silero" }
    Write-Info "OpenCode URL: $opencodeUrl"
    Write-Info "LLM provider: $llmProviderLabel"
    Write-Info "LLM model: $llmModelLabel"
    Write-Info "Voice language: $voiceLanguageLabel"
    if ($env:LLM_BASE_URL) {
        Write-Info "LLM base URL: $($env:LLM_BASE_URL)"
    }
    Write-Info "TTS backend: $ttsBackendLabel"
    Write-Info "Dashboard port: $dashboardPort"

    python -m voice.bridge --loop --dashboard-port $dashboardPort
}
finally {
    Cleanup
}
