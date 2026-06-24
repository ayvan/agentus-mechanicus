Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$RootDir = Split-Path -Parent $PSScriptRoot
$EnvFile = Join-Path $RootDir ".env"

function Get-PythonCommandSpec {
    if (Get-Command py -ErrorAction SilentlyContinue) {
        return [pscustomobject]@{ Exe = "py"; BaseArgs = @("-3") }
    }
    if (Get-Command python -ErrorAction SilentlyContinue) {
        return [pscustomobject]@{ Exe = "python"; BaseArgs = @() }
    }
    throw "Python three is required but was not found in PATH."
}

function Import-DotEnv([string]$Path, $Python) {
    if (-not (Test-Path $Path)) {
        return
    }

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

    $json = & $Python.Exe @($Python.BaseArgs + @("-c", $code, $Path))
    $values = $json | ConvertFrom-Json -AsHashtable
    foreach ($entry in $values.GetEnumerator()) {
        [Environment]::SetEnvironmentVariable($entry.Key, [string]$entry.Value, "Process")
    }
}

function Get-OpencodeConfigContent($Python) {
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
'@

    return (& $Python.Exe @($Python.BaseArgs + @("-c", $code))).Trim()
}

if (-not (Get-Command opencode -ErrorAction SilentlyContinue)) {
    throw "opencode not found in PATH."
}

$Python = Get-PythonCommandSpec
Import-DotEnv -Path $EnvFile -Python $Python
$config = Get-OpencodeConfigContent -Python $Python
if ($config) {
    $env:OPENCODE_CONFIG_CONTENT = $config
}

& opencode serve --hostname 127.0.0.1 --port 4096
