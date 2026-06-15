# Machine Spirit

Voice-first local assistant project built around:

- `openWakeWord`
- `faster-whisper`
- headless `OpenCode`
- local `.opencode` agents and skills
- Russian-speaking "Machine Spirit" persona

## Project Goal

This directory is intended to be treated as the root of a separate project.

The initial objective is to get to a practical end-to-end MVP:

1. wake word detection
2. speech-to-text
3. request forwarding to headless OpenCode
4. Russian response generation
5. TTS playback
6. optional ritual wake flow after long idle periods

## Current State

Already present:

- project plan: `OPENCODE_VOICE_MACHINE_SPIRIT_PLAN.md`
- local behavior policy: `AGENTS.md`
- local OpenCode config: `.opencode/opencode.json`
- local custom agent: `.opencode/agents/machine-spirit.md`
- local skills:
  - `.opencode/skills/shell-safety/SKILL.md`
  - `.opencode/skills/machine-voice/SKILL.md`
  - `.opencode/skills/project-memory/SKILL.md`
- initial Python voice module layout in `voice/`

Not implemented yet:

- polished always-listening wake word loop
- final integrated TTS pipeline with styling/fx

Partially implemented:

- config-backed `voice/config.py`
- scaffolded ritual state machine in `voice/state.py`
- scaffolded OpenCode attach flow in `voice/bridge.py`
- macOS-first audio recording helper in `voice/audio_io.py`
- faster-whisper scaffold in `voice/stt.py`
- openWakeWord probe scaffold in `voice/wakeword.py`
- Piper-oriented TTS scaffold in `voice/tts.py`
- first end-to-end `--loop` mode in `voice/bridge.py`

## Recommended Environment

Use a dedicated virtual environment inside this directory.

Example:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

## macOS First

This project is currently designed for macOS first.

Practical implications:

- microphone permission handling is described with macOS in mind
- helper scripts are written for macOS and `bash`
- the immediate target environment is Apple Silicon or Intel macOS with local Python

Before testing audio, make sure your terminal app has microphone access:

- System Settings
- Privacy & Security
- Microphone
- enable access for Terminal, iTerm, or the app you use to run the project

## Fast macOS Bootstrap

Use the provided shell scripts directly:

```bash
./scripts/bootstrap_macos.sh
./scripts/check_stack.sh
./scripts/start_opencode.sh
```

In another terminal:

```bash
./scripts/probe_agent.sh
```

## One-Shot Startup

For the simplest first launch, use the root starter script.

This is the intended primary entrypoint for the project.
You should only need to run one file manually:

```bash
./start_machine_spirit.sh
```

All other shell scripts are support scripts for diagnostics or manual recovery.
They are not the main user-facing startup flow.

It will:

- create `.venv` if needed
- install Python dependencies
- create runtime directories
- create `.env` from `.env.example` if needed
- inject LM Studio settings from environment variables if you pass them in
- download `openWakeWord` models if needed
- start `opencode serve` if it is not already running
- launch the first voice loop

Minimal launch example:

```bash
cd machine-spirit
LMSTUDIO_MODEL=qwen2.5-14b-instruct ./start_machine_spirit.sh
```

If you need a custom LM Studio URL:

```bash
cd machine-spirit
LMSTUDIO_BASE_URL=http://127.0.0.1:1234/v1 LMSTUDIO_MODEL=qwen2.5-14b-instruct ./start_machine_spirit.sh
```

If `.env` does not exist yet, the starter will create it automatically.
For the very first minimal setup, macOS `say` works as a fallback.
For the intended machine-voice result, prefer `piper` with FX enabled in `.env`.

## Important Runtime Assumptions

This project assumes:

1. `opencode` is already installed on the machine
2. your global OpenCode config exists and may still be merged
3. this project adds local behavior via `AGENTS.md` and `.opencode/`
4. `opencode serve` will be run separately or from a helper script later

## OpenCode Usage For This Project

From this directory, OpenCode should be run with this folder as cwd so that local files apply:

- `AGENTS.md`
- `.opencode/opencode.json`
- `.opencode/agents/machine-spirit.md`
- `.opencode/skills/...`

Recommended manual server start:

```bash
opencode serve --hostname 127.0.0.1 --port 4096
```

Recommended quick check:

```bash
opencode run --attach http://127.0.0.1:4096 --agent machine-spirit --format json "Ответь по-русски: канал связи активен."
```

Equivalent helper script flow:

```bash
./scripts/bootstrap_macos.sh
./scripts/check_stack.sh
./scripts/start_opencode.sh
```

In another terminal:

```bash
./scripts/probe_agent.sh
```

## Next Implementation Steps

Recommended order:

1. verify OpenCode local agent and local skills are loaded from this directory
2. refine the loop from fixed-length recording windows to a better interactive flow
3. add proper always-listening wakeword streaming
4. refine TTS styling and fx
5. add run scripts

## Files To Read First

For a new session, read these first:

1. `README.md`
2. `SESSION_HANDOFF.md`
3. `OPENCODE_VOICE_MACHINE_SPIRIT_PLAN.md`
4. `AGENTS.md`
5. `.opencode/opencode.json`
6. `.opencode/agents/machine-spirit.md`

## Notes On Voice Style

The project uses English for implementation docs, but the assistant must speak Russian to the user by default.

The assistant should feel like a restrained "Machine Spirit":

- formal
- concise
- synthetic
- not comedic
- ritualized only in moderation

## Notes On TTS Direction

The desired voice is not warm and natural.

Target qualities:

- digital
- cold
- slightly mechanical
- intelligible
- suitable for coding/task output

The current plan recommends starting with `Piper`, then adding mild post-processing later.

## Helper Scripts

Available scripts:

- `scripts/bootstrap_macos.sh`: create `.venv`, install dependencies, print next steps
- `scripts/check_stack.sh`: verify macOS environment, Python modules, and local files
- `scripts/start_opencode.sh`: start headless OpenCode on `127.0.0.1:4096`
- `scripts/probe_agent.sh`: send a quick Russian probe message to the local custom agent
- `start_machine_spirit.sh`: one-shot bootstrap and loop startup for macOS

There is intentionally no `Makefile` now.
The script-first flow is easier to mirror later with `.bat` or PowerShell launchers on Windows.

Primary user-facing startup:

- `start_machine_spirit.sh`

Secondary support scripts:

- everything under `scripts/`

That split is intentional so later Windows support can keep the same concept:

- one primary launch file for the user
- optional support scripts for diagnostics and recovery

## Bridge Scaffold

Current bridge scaffold supports:

- loading `.env` through `voice/config.py`
- ritual gate simulation
- dry-run mode
- OpenCode attach probe mode
- listing macOS audio devices
- recording a short sample and transcribing it with `faster-whisper`
- recording a short sample and scoring it with `openWakeWord`
- synthesizing and playing a short TTS phrase through Piper
- running a first full loop mode with fixed recording windows

Example dry run:

```bash
source .venv/bin/activate
python -m voice.bridge --dry-run --prompt "Проверь канал связи." --ritual-reply "Слава Омниссии"
```

Example OpenCode probe:

```bash
source .venv/bin/activate
python -m voice.bridge --probe-opencode --prompt "Ответь по-русски: канал связи активен."
```

List audio devices on macOS:

```bash
source .venv/bin/activate
python -m voice.bridge --list-devices
```

Record and transcribe a short sample:

```bash
source .venv/bin/activate
python -m voice.bridge --record-and-transcribe --record-seconds 5 --save-recording outputs/test.wav
```

Run wakeword scoring on a short sample:

```bash
source .venv/bin/activate
python -m voice.bridge --wakeword-probe --save-recording outputs/wake_probe.wav
```

Run TTS probe:

```bash
source .venv/bin/activate
python -m voice.bridge --tts-probe --tts-text "Пробуждение подтверждено. Дух Машины активен." --tts-output outputs/tts_probe.wav
```

Run the first end-to-end loop:

```bash
source .venv/bin/activate
python -m voice.bridge --loop
```

Note:

- make sure your terminal app has microphone permission on macOS
- the first `faster-whisper` run may be slow depending on model download/init
- `--tts-probe` produces the best result with a working Piper binary and `TTS_PIPER_MODEL_PATH` in `.env`
- `openWakeWord` prebuilt models are English-oriented, so first wakeword tests should focus on pipeline reliability
- `--loop` is currently MVP-quality and uses fixed recording windows for wake detection, ritual reply, and user request capture
- `start_machine_spirit.sh` defaults to macOS `say` TTS so the first launch can work with minimal setup

## Recommended TTS Setup

For a better machine-voice result than macOS `say`, use `piper`.

Recommended `.env` direction:

```bash
TTS_BACKEND=piper
TTS_PIPER_BIN=piper
TTS_PIPER_MODEL_PATH=/absolute/path/to/model.onnx
TTS_PIPER_CONFIG_PATH=/absolute/path/to/model.onnx.json
TTS_FX_ENABLED=true
```

Optional tuning:

- `TTS_PIPER_SPEAKER` for multi-speaker models
- `TTS_PLAYBACK_SPEED` to slightly slow the voice for more authority
- `TTS_FX_*` values to tune presence, ring modulation, and echo

Quick probe:

```bash
source .venv/bin/activate
python -m voice.bridge --tts-probe --tts-text "Контур активен. Ожидаю директиву."
```
