# Agentus Mechanicus

> Status: MVP / Proof-of-Concept / Just for Fun.
>
> This repository is intentionally experimental. Feel free to take it, fork it, and keep developing it.

Agentus Mechanicus is a voice-first local assistant built around OpenCode, with a configurable Machine Spirit persona, bundled English and Russian voice profiles, and local runtime flows for macOS, Linux, and Windows.

This project is explicitly inspired by Warhammer 40,000, especially the ritualized feel of cogitators, shrine-tech interfaces, and the machine-mysticism of the Adeptus Mechanicus. The goal is not strict canon simulation, but a usable local assistant wrapped in that gothic techno-religious aesthetic: wake rites, Machine Spirit persona, operator console, and all.

About the name: `Agentus Mechanicus` is intentionally pseudo-Latin rather than academically correct Latin, and that fits this project's tone well.

![Machine Spirit interface](images/img_1.png)

## What This Project Is

This repository runs a local voice loop that can:

- wait for activation through either `openWakeWord` or a spoken wake phrase
- capture microphone input
- transcribe speech with `faster-whisper`
- send the request to a headless local `OpenCode` session
- speak the answer back through TTS
- require a ritual wake reply after long idle periods
- ask for confirmation before destructive requests
- expose a local dashboard with live runtime state, text input, and permission controls

The runtime language is configurable. The repository currently includes English and Russian persona profiles, and the active spoken/UI profile is selected through `VOICE_LANGUAGE` and `VOICE_PROFILE`.

The current bootstrap flow offers `English` and `Russian` directly. The underlying runtime is profile-driven, so additional languages can be added by introducing new persona profiles and matching configuration.

The project is designed to run from this repository as the working directory so local `AGENTS.md` and `.opencode/` behavior are applied automatically.

## Current State

The project is already functional as an MVP.

Working now:

- end-to-end `wake -> STT -> OpenCode -> TTS` loop in `voice/bridge.py`
- wake activation via:
  - `openwakeword`
  - spoken wake phrases matched from STT output
- ritual wake flow after idle timeout
- OpenCode session-based prompting with permission handling
- local web dashboard with:
  - live event stream
  - session and runtime status
  - text command input
  - permission allow/deny/abort controls
  - dashboard-triggered TTS
- bootstrap and one-shot startup scripts for macOS, Linux, and Windows

Still rough or intentionally limited:

- Linux setup still expects common system packages to be installed manually
- wake word quality varies by language; Russian remains limited by available `openWakeWord` models
- the default UI/dashboard is an operator console, not a polished product surface
- TTS quality depends heavily on local setup

## Main Components

- `voice/bridge.py`: main runtime loop, ritual flow, request handling, dashboard integration
- `voice/config.py`: `.env`-backed runtime configuration
- `voice/stt.py`: `faster-whisper` transcription wrapper
- `voice/wakeword.py`: `openWakeWord` scoring wrapper
- `voice/tts.py`: TTS playback via `silero` or, on macOS, the `say` fallback
- `voice/opencode_client.py`: OpenCode session API client with permission support
- `voice/web_server.py`: dashboard HTTP and WebSocket server
- `voice/dashboard.html`: local operator dashboard
- `.opencode/agents/machine-spirit.md`: local custom OpenCode agent definition
- `.opencode/skills/`: local OpenCode skills used by the project

## Runtime Flow

At a high level the loop is:

1. wait for wake activation
2. optionally require a ritual reply if the assistant has been idle long enough
3. capture the user request from microphone or dashboard text input
4. ask for spoken confirmation if the request looks destructive
5. send the request into the current OpenCode session
6. resolve any OpenCode permission requests by voice or dashboard controls
7. speak the final response back to the user

## Quick Start

The primary user-facing entry points are:

```bash
./start_machine_spirit.sh
```

```powershell
.\start_machine_spirit.ps1
```

Recommended default setup: use Google Gemini through Google AI Studio with `gemini-3.1-flash-lite`.

Why this is the recommended starting point:

- simple remote setup without running a local model server
- the starter script can configure it directly with only an API key
- current free access is up to `500` requests per day

How to get the Gemini API key:

1. Open `https://aistudio.google.com/app/apikey`.
2. Sign in with your Google account.
3. Create a new API key in Google AI Studio.
4. Start `./start_machine_spirit.sh` on macOS or Linux, or `.\start_machine_spirit.ps1` on Windows.
5. Choose `Google Gemini` when prompted, or just press Enter to accept the default.
6. Keep the suggested model `gemini-3.1-flash-lite`.
7. Paste the API key when the script asks for `Google Gemini API key`.

What the starter script does:

- creates `.venv` if missing
- installs Python dependencies from `requirements.txt` on first prep, then reuses the ready state
- creates runtime directories
- creates `.env` from `.env.example` if needed
- waits until `python3` and `opencode` are installed and visible in `PATH`
- prepares Whisper, `openWakeWord`, and Silero models once, then skips that step after readiness is recorded in `.env`
- asks which voice language to use for the local profile setup: currently `English` or `Russian`
- asks which LLM provider to use: OpenAI, Google Gemini, Anthropic, Ollama, or LM Studio
- recommends Google Gemini via Google AI Studio as the default first-time setup
- suggests the model `gemini-3.1-flash-lite` by default for Gemini
- writes the selected LLM settings into `.env`
- on macOS, picks a `say` voice if one is not set
- starts `opencode serve` on `127.0.0.1:4096` if it is not already running
- starts the local dashboard on `127.0.0.1:8765`
- launches the voice loop

## Manual Setup

If you want to bootstrap manually on macOS or Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install --upgrade "setuptools<81"
pip install -r requirements.txt
```

Common Linux packages you may need first, especially on Ubuntu or Debian:

```bash
sudo apt install python3 python3-venv python3-pip portaudio19-dev libsndfile1 ffmpeg
```

Or use the helper bootstrap directly on macOS or Linux:

```bash
./scripts/bootstrap_unix.sh
```

If you want to bootstrap manually on Windows PowerShell:

```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install --upgrade "setuptools<81"
python -m pip install -r requirements.txt
```

Then start pieces separately if desired:

```bash
./scripts/check_stack.sh
./scripts/start_opencode.sh
```

```powershell
.\scripts\check_stack.ps1
.\scripts\start_opencode.ps1
```

And in another terminal:

```bash
./scripts/probe_agent.sh
```

```powershell
.\scripts\probe_agent.ps1
```

## Platform Notes

macOS:

Before testing audio, ensure your terminal application has microphone access:

- `System Settings`
- `Privacy & Security`
- `Microphone`
- enable access for `Terminal`, `iTerm`, or whichever app launches the project

Windows ten and Windows eleven:

- open `Settings`
- go to `Privacy & security`
- open `Microphone`
- enable microphone access for `Windows Terminal`, `PowerShell`, or whichever app launches the project
- if PowerShell blocks local scripts, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`

Linux:

- ensure your user session can access the microphone through PipeWire, PulseAudio, or ALSA
- on Ubuntu or Debian, install at least `python3-venv`, `portaudio19-dev`, `libsndfile1`, and usually `ffmpeg`
- if audio devices are not visible, test from the same shell session that launches the project

Linux package notes by distribution:

- Ubuntu or Debian: `sudo apt install python3 python3-venv python3-pip portaudio19-dev libsndfile1 ffmpeg`
- Fedora: `sudo dnf install python3 python3-pip portaudio-devel libsndfile ffmpeg`
- Arch: `sudo pacman -S python python-pip portaudio libsndfile ffmpeg`
- openSUSE: `sudo zypper install python3 python3-pip portaudio-devel libsndfile1 ffmpeg`

The current scripts assume:

- local `python3`
- local `opencode`
- `bash` on macOS or Linux, or `PowerShell` on Windows
- a working microphone device

## OpenCode Assumptions

This repository expects:

- `opencode` is installed on the machine
- OpenCode is run with this repository as the current working directory
- local behavior is loaded from:
  - `AGENTS.md`
  - `.opencode/opencode.json`
  - `.opencode/agents/machine-spirit.md`
  - `.opencode/skills/...`

Recommended manual server start:

```bash
opencode serve --hostname 127.0.0.1 --port 4096
```

Recommended quick probe:

```bash
opencode run --attach http://127.0.0.1:4096 --agent machine-spirit --format json "Reply briefly in the active persona language: channel integrity confirmed."
```

## Dashboard

When launched through `start_machine_spirit.sh` or `start_machine_spirit.ps1`, the project starts a local dashboard on port `8765` and opens it automatically in the browser.

![Dashboard permission flow](images/img_2.png)

The dashboard also surfaces agent permission requests. Access can be allowed or denied from the UI, and the same permission flow can be resolved by voice so the operator can authorize execution without leaving hands-free mode.

The dashboard provides:

- live bridge state updates
- voice and OpenCode event logs
- current session identifiers
- active permission overlays
- text command submission without speaking
- manual permission responses

If you launch the bridge manually, enable the dashboard with:

```bash
source .venv/bin/activate
python -m voice.bridge --loop --dashboard-port 8765
```

```powershell
.\.venv\Scripts\Activate.ps1
python -m voice.bridge --loop --dashboard-port 8765
```

## TTS Backends

The current code supports these TTS backends:

- `silero`
- `say` on macOS

Notes:

- `say` is the simplest macOS fallback
- `silero` gives the intended local voice direction and supports audio FX
- Linux setup should generally stay on `silero`
- Windows setup should generally stay on `silero`
- `voice/tts.py` currently imports `torch`, so make sure it is available in your environment if you use `silero`

Important TTS settings live in `.env`:

```bash
TTS_BACKEND=silero
TTS_SAY_VOICE=
TTS_SILERO_LANGUAGE=en
TTS_SILERO_MODEL_ID=v3_en
TTS_SILERO_VOICE=en_80
TTS_PLAYBACK_SPEED=0.94
TTS_FX_ENABLED=true
```

`VOICE_LANGUAGE` controls the default STT language, the default persona profile, and the default Silero language/model selection used during setup.

## Key Environment Variables

Most runtime behavior is configured through `.env`.

Commonly useful values:

```bash
OPENCODE_URL=http://127.0.0.1:4096
OPENCODE_AGENT=machine-spirit

LLM_PROVIDER=gemini
LLM_MODEL=gemini-3.1-flash-lite
LLM_BASE_URL=
LLM_API_KEY=

PYTHON_VENV_READY=false
PYTHON_PIP_READY=false
VOICE_MODELS_READY=false

WHISPER_MODEL=small
WHISPER_DEVICE=auto
WHISPER_LANGUAGE=en

WAKEWORD_BACKEND=auto
WAKEWORD_THRESHOLD=0.5
WAKEWORD_SPEECH_LISTEN_SECONDS=4.0
WAKEWORD_SPEECH_TYPO_TOLERANCE_PERCENT=20.0

WAKE_RITUAL_ENABLED=true
WAKE_RITUAL_IDLE_MINUTES=10

REQUEST_VAD_ENABLED=true
POST_TTS_COOLDOWN_SECONDS=1.5

TTS_SILERO_LANGUAGE=en
TTS_SILERO_MODEL_ID=v3_en
TTS_SILERO_VOICE=en_80

VOICE_LANGUAGE=en
VOICE_PROFILE=machine-spirit.en
```

Wake backend behavior:

- `WAKEWORD_BACKEND=openwakeword` forces `openWakeWord`
- `WAKEWORD_BACKEND=speech` forces spoken wake phrase matching
- `WAKEWORD_BACKEND=auto` uses `openWakeWord` when models are configured, otherwise falls back to speech wake phrases

## Useful Commands

List audio devices:

```bash
source .venv/bin/activate
python -m voice.bridge --list-devices
```

```powershell
.\.venv\Scripts\Activate.ps1
python -m voice.bridge --list-devices
```

Show live microphone levels:

```bash
source .venv/bin/activate
python -m voice.bridge --mic-monitor --mic-monitor-seconds 10
```

```powershell
.\.venv\Scripts\Activate.ps1
python -m voice.bridge --mic-monitor --mic-monitor-seconds 10
```

Record and transcribe a short sample:

```bash
source .venv/bin/activate
python -m voice.bridge --record-and-transcribe --record-seconds 5 --save-recording outputs/test.wav
```

```powershell
.\.venv\Scripts\Activate.ps1
python -m voice.bridge --record-and-transcribe --record-seconds 5 --save-recording outputs/test.wav
```

Probe wakeword scoring:

```bash
source .venv/bin/activate
python -m voice.bridge --wakeword-probe --save-recording outputs/wake_probe.wav
```

```powershell
.\.venv\Scripts\Activate.ps1
python -m voice.bridge --wakeword-probe --save-recording outputs/wake_probe.wav
```

Probe TTS:

```bash
source .venv/bin/activate
python -m voice.bridge --tts-probe --tts-text "Wake confirmed. Machine Spirit active." --tts-output outputs/tts_probe.wav
```

```powershell
.\.venv\Scripts\Activate.ps1
python -m voice.bridge --tts-probe --tts-text "Wake confirmed. Machine Spirit active." --tts-output outputs/tts_probe.wav
```

Override `silero` language, model, voice, and test phrase from the command line:

- `TTS_SILERO_LANGUAGE` selects the Silero language family, for example `ru` or `en`
- `TTS_SILERO_MODEL_ID` selects the model id loaded by `torch.hub`, for example `v5_5_ru` or `v3_en`
- `TTS_SILERO_VOICE` selects the speaker inside that model, for example `aidar` or `en_80`
- `--tts-text` sets the test phrase spoken by `voice.bridge`

Example: Russian `silero` model and voice:

```bash
source .venv/bin/activate
TTS_BACKEND=silero \
TTS_SILERO_LANGUAGE=ru \
TTS_SILERO_MODEL_ID=v5_5_ru \
TTS_SILERO_VOICE=aidar \
python -m voice.bridge --tts-probe --tts-text "Во имя Омниссии\!"
```

Note: the current runtime explicitly disables SSL certificate verification for Silero model downloads inside the local loader, which helps avoid local certificate-chain issues during first-time downloads.

Example: English `silero` model and voice:

```bash
source .venv/bin/activate
TTS_BACKEND=silero \
TTS_SILERO_LANGUAGE=en \
TTS_SILERO_MODEL_ID=v3_en \
TTS_SILERO_VOICE=en_80 \
python -m voice.bridge --tts-probe --tts-text "Wake confirmed. Machine Spirit active."
```

List available `silero` speakers:

```bash
source .venv/bin/activate
python -m voice.bridge --speakers
```

```powershell
.\.venv\Scripts\Activate.ps1
python -m voice.bridge --speakers
```

Run the OpenCode probe path:

```bash
source .venv/bin/activate
python -m voice.bridge --probe-opencode --prompt "Reply briefly in the active persona language: channel integrity confirmed."
```

```powershell
.\.venv\Scripts\Activate.ps1
python -m voice.bridge --probe-opencode --prompt "Reply briefly in the active persona language: channel integrity confirmed."
```

Run the full voice loop manually:

```bash
source .venv/bin/activate
python -m voice.bridge --loop --dashboard-port 8765
```

```powershell
.\.venv\Scripts\Activate.ps1
python -m voice.bridge --loop --dashboard-port 8765
```

## Helper Scripts

- `start_machine_spirit.sh`: one-shot startup for the full local stack
- `start_machine_spirit.ps1`: Windows PowerShell one-shot startup for the full local stack
- `scripts/bootstrap_unix.sh`: create `.venv` and install dependencies on macOS or Linux
- `scripts/bootstrap_windows.ps1`: create `.venv` and install dependencies on Windows
- `scripts/check_stack.sh`: verify Python modules and local project files on macOS or Linux
- `scripts/check_stack.ps1`: verify Python modules and local project files on Windows
- `scripts/start_opencode.sh`: start `opencode serve` with LM Studio overrides if configured
- `scripts/start_opencode.ps1`: Windows PowerShell variant of the OpenCode launcher
- `scripts/probe_agent.sh`: send a quick probe to the local custom agent
- `scripts/probe_agent.ps1`: Windows PowerShell probe helper

## License

The code in this repository is released under the MIT License. See `LICENSE`.

Important third-party notes:

- `OpenCode` is an upstream MIT-licensed project.
- `Whisper` is an upstream MIT-licensed project.
- `silero` models are distributed under their own upstream terms, and the models commonly loaded from `snakers4/silero-models` are not automatically relicensed by this repository.

If you plan to redistribute this project or use it commercially, verify the exact license of the `silero` model you choose to download and run.

## Project Layout

```text
.
|- .env.example
|- .gitignore
|- AGENTS.md
|- LICENSE
|- README.md
|- images/
|  |- img_1.png
|  |- img_2.png
|- memory/
|  |- .gitignore
|- models/
|  |- .gitkeep
|  |- tts/
|  |  |- .gitkeep
|  |- wakeword/
|  |  |- .gitkeep
|  |- whisper/
|  |  |- .gitkeep
|- requirements.txt
|- scripts/
|  |- bootstrap_unix.sh
|  |- bootstrap_windows.ps1
|  |- check_stack.ps1
|  |- check_stack.sh
|  |- prepare_voice_models.py
|  |- probe_agent.ps1
|  |- probe_agent.sh
|  |- start_opencode.ps1
|  |- start_opencode.sh
|- start_machine_spirit.sh
|- start_machine_spirit.ps1
|- tools/
|  |- local-memory-mcp/
|  |  |- server.py
|- voice/
|  |- audio_io.py
|  |- bridge.py
|  |- config.py
|  |- dashboard.html
|  |- fx.py
|  |- i18n/
|  |  |- __init__.py
|  |  |- profiles/
|  |  |  |- machine-spirit.en.json
|  |  |  |- machine-spirit.ru.json
|  |- opencode_client.py
|  |- silero.py
|  |- state.py
|  |- stt.py
|  |- tts.py
|  |- wakeword.py
|  |- web_server.py
|- .opencode/
|  |- agents/
|  |  |- machine-spirit.md
|  |- skills/
|  |  |- machine-voice/
|  |  |  |- SKILL.md
|  |  |- project-memory/
|  |  |  |- SKILL.md
|  |  |- shell-safety/
|  |  |  |- SKILL.md
|  |- opencode.json
```

## Known Gaps

- no packaging or installer yet
- no test suite yet
- no dedicated production service manager yet
- wakeword quality for Russian remains an experimentation area

## TODO

### Voice Control

- support spoken interruption commands during command execution and TTS playback
- interruption should work both while the assistant is speaking and while a command is still in progress
- add explicit interrupt phrases such as `Дух Машины, остановись`

### Voice Quality

- improve TTS quality and evaluate a stronger replacement for the current setup
- prioritize support for mixed-language text, especially Russian-English text
- handle numeral reading more naturally in spoken output
- keep the machine-like voice direction while improving intelligibility

### Speech Recognition

- research STT alternatives to `faster-whisper` / Whisper with higher recognition accuracy for the project's usage patterns
