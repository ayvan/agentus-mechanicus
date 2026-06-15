# Session Handoff

## Purpose

This file is for starting a new isolated conversation about the `machine-spirit` project.

If a new OpenCode session is started from this directory, this file should help reconstruct the most important context quickly.

## Project Identity

This directory is a separate project root for a voice-first assistant called `machine-spirit`.

Core concept:

- wake word assistant
- local-first architecture
- headless OpenCode as the agent runtime
- local project-specific OpenCode config, agent, and skills
- user-facing communication in Russian
- thematic personality inspired by Adeptus Mechanicus / Machine Spirit flavor

## Critical Behavioral Constraints

1. Implementation docs and code structure stay in English.
2. User-facing assistant communication must be in Russian by default.
3. The personality should be restrained, precise, formal, and synthetic.
4. The assistant must not become a parody or comedic roleplay bot.
5. Dangerous actions require explicit confirmation.
6. After long idle periods, a ritual re-awakening flow may be required.

## Ritual Wake Behavior

The project includes an optional ritual wake mechanic.

Current intended behavior:

- if the assistant was idle more than 10 minutes, it may require a short ritual phrase
- accepted ritual replies are Russian thematic phrases
- if the phrase is accepted, normal interaction proceeds
- if not, the assistant refuses and returns to idle

This should be implemented in the bridge/state logic, not only in prompts.

## Current Files That Matter Most

- `README.md`
- `start_machine_spirit.sh`
- `scripts/bootstrap_macos.sh`
- `scripts/check_stack.sh`
- `scripts/start_opencode.sh`
- `scripts/probe_agent.sh`
- `OPENCODE_VOICE_MACHINE_SPIRIT_PLAN.md`
- `AGENTS.md`
- `.opencode/opencode.json`
- `.opencode/agents/machine-spirit.md`
- `.opencode/skills/shell-safety/SKILL.md`
- `.opencode/skills/machine-voice/SKILL.md`
- `.opencode/skills/project-memory/SKILL.md`
- `voice/config.py`

## What Already Exists

Already created:

- project layout
- OpenCode local config
- local custom agent
- local skills
- AGENTS.md policy
- implementation plan
- working Python voice modules under `voice/`
- one-shot startup script: `./start_machine_spirit.sh`
- support scripts under `scripts/`
- first integrated loop in `python -m voice.bridge --loop`
- persona/i18n profile loader under `voice/i18n/`
- default Russian persona profile: `voice/i18n/profiles/machine-spirit.ru.json`

## Recent Progress

Implemented in the latest sessions:

- end-to-end bridge loop exists and runs wakeword -> ritual gate -> request capture -> OpenCode -> TTS
- wakeword waiting in `voice/bridge.py` now uses streaming microphone frames instead of fixed recorded chunks
- wake activation now supports two backends: `openwakeword` and STT-based `speech` wake phrases
- `WAKEWORD_BACKEND=auto` now falls back to speech wake phrases when no custom openWakeWord models are configured
- request capture now uses VAD-based end-of-utterance detection
- ritual reply capture now also uses VAD-based end-of-utterance detection
- bridge now has a first confirmation gate for dangerous spoken requests
- OpenCode integration no longer relies on `opencode run --attach`; it now talks directly to `opencode serve` session API
- direct session API requests return the final assistant message correctly where attach mode previously lost the post-tool final text
- TTS now supports a stronger Piper-oriented FX chain configured from `.env`
- loop-level exception handling now recovers back to idle after many runtime failures
- ritual phrases are no longer hardcoded in `voice/state.py`
- spoken loop phrases are no longer hardcoded in `voice/bridge.py`
- persona/localization profile is now loaded from config via `VOICE_PROFILE`
- default profile name is `machine-spirit.ru`
- future profiles can be added as sibling JSON files under `voice/i18n/profiles/`
- voice answer style instructions were tightened for plain text, brief TTS-friendly output, and less spoken detail by default
- `wake_ack` was removed; only one spoken prompt remains before request capture: `Ожидаю директиву.`

## What Is Still Missing

Still to implement:

- stronger confirmation/cancel safety flow driven by actual agent/tool intent, not only keyword matching
- fully working high-quality TTS runtime setup with an installed Piper binary and a chosen Russian voice model
- more advanced TTS styling / FX tuning beyond the current first richer local processing pass
- broader localization coverage beyond the current bridge/profile subset if more user-facing modes are added
- deeper runtime resilience and recovery around audio / OpenCode failures
- optional support for loading multiple custom openWakeWord model files from a dedicated local directory automatically

Implemented but still MVP-quality:

- `voice/config.py`
- `voice/state.py`
- `voice/bridge.py`
- `voice/audio_io.py`
- `voice/stt.py`
- `voice/wakeword.py`
- `voice/tts.py`
- `voice/opencode_client.py`
- `voice/i18n/__init__.py`
- `voice/i18n/profiles/machine-spirit.ru.json`

First integrated path now exists:

- `python -m voice.bridge --loop`

## Recommended First Tasks In A New Session

If continuing this project in a new session, do this first:

1. inspect `README.md`
2. inspect `OPENCODE_VOICE_MACHINE_SPIRIT_PLAN.md`
3. inspect `.opencode/opencode.json`
4. inspect `.opencode/agents/machine-spirit.md`
5. inspect `voice/config.py`, `voice/state.py`, and `voice/bridge.py`
6. inspect `voice/audio_io.py` and `voice/stt.py`
7. inspect `voice/wakeword.py` and `voice/tts.py`
8. inspect `voice/opencode_client.py`
9. inspect `voice/i18n/` profiles and `VOICE_PROFILE` config
10. inspect `voice.bridge --loop` behavior

## Important OpenCode Execution Assumption

The project is intentionally **not** isolating global OpenCode configuration.

That means:

- global config may still merge in
- this project relies on local `AGENTS.md` and `.opencode/` to shape behavior
- the project should be run from this directory so local files are applied

## Suggested Manual Validation Commands

Primary user-facing startup command:

```bash
LMSTUDIO_MODEL=qwen2.5-14b-instruct ./start_machine_spirit.sh
```

Support and recovery commands:

```bash
./scripts/bootstrap_macos.sh
./scripts/check_stack.sh
./scripts/start_opencode.sh
```

One-shot startup path:

```bash
LMSTUDIO_MODEL=qwen2.5-14b-instruct ./start_machine_spirit.sh
```

In another terminal:

```bash
./scripts/probe_agent.sh
```

Equivalent direct script flow:

```bash
./scripts/bootstrap_macos.sh
./scripts/check_stack.sh
./scripts/start_opencode.sh
```

Then in another terminal:

```bash
./scripts/probe_agent.sh
```

## TTS Direction

Desired voice style:

- Russian-speaking
- slightly robotic
- cold
- digital
- concise

Current implementation plan:

- start with `Piper`
- add subtle FX later if needed

Current scaffold status:

- bridge can synthesize and play short Russian phrases if Piper is configured
- root starter script can run the first minimal setup with macOS `say`
- TTS works through either `say` or `piper`
- audio FX are not implemented yet beyond placeholder `voice/fx.py`

## Startup Rule

The intended UX is one manually launched file only:

- `./start_machine_spirit.sh`

Everything else may exist internally, but should be treated as support tooling rather than the primary startup path.

## Wake Word Direction

Current implementation plan:

- use `openWakeWord`
- start with a practical phrase before optimizing for style
- tune for reliability before lore flavor

Current scaffold status:

- bridge can run a short wakeword probe on recorded audio
- bridge can run a first end-to-end loop with fixed recording windows
- wakeword detection is not streaming yet; it records chunks and scores them afterwards

## macOS Priority

This project should be treated as macOS-first for now.

That means a new session should prefer:

- macOS-compatible audio libraries and commands
- terminal microphone permission awareness
- avoiding Linux-first assumptions in audio setup

## If Picking Up Implementation

Prefer to implement the system in this order:

1. OpenCode session API flow in Python
2. STT integration
3. wake word detection
4. ritual gate logic
5. TTS playback
6. polish

## Current Functional Gaps

Based on the current codebase, the main unfinished functional areas are:

1. Wakeword loop is not truly continuous.
   This is now partially addressed.
   `voice/bridge.py` uses streaming microphone frames for wakeword detection, but the overall audio loop is still simple and single-threaded.

   Also note:
   if no custom openWakeWord models are configured, the system now defaults to STT-based speech wake phrase matching for Russian phrases such as `дух машины`.

2. Request capture is still fixed-duration.
   This is now partially addressed.
   Request capture and ritual reply capture use VAD, but the implementation is still basic and does not yet include richer buffering or duplex behavior.

3. Safety confirmation flow is configured but not enforced in the bridge.
   This is now partially addressed.
   `voice/bridge.py` can block obviously dangerous spoken requests and require a confirmation/cancel reply, but detection is keyword-based and not yet grounded in real agent intent or tool plans.

4. Ritual flow is single-attempt only in practice.
   `RITUAL_MAX_ATTEMPTS` exists in config, but current loop behavior effectively does one listen/validate pass and returns to idle on failure.

5. Persona/i18n coverage is partial.
   Ritual lines, loop phrases, and several CLI output labels come from the profile, but not every possible user-facing string or help text has been moved into the profile system yet.

6. TTS styling is not finished.
   This is now partially addressed.
   `voice/fx.py` now contains a richer local processing pass, but the final target voice still depends on selecting and configuring a good Russian Piper model.

7. Error handling is basic.
   This is now partially addressed.
   The loop can recover from many iteration failures and announce recovery, but there is still no deeper retry/backoff/state persistence strategy.

8. There is no persistent session/state storage across process restarts.
   `session_id` and `last_successful_interaction_at` live only in memory for the running process.

9. Audio UX is still minimal.
   There are no earcons, no non-blocking playback coordination, and no duplex behavior while speaking/listening.

## OpenCode Runtime Note

Recent sessions found a concrete problem with `opencode run --attach` in this project:

- when the agent used a tool such as `webfetch`, attach mode often emitted the first status text and tool call, then stopped before the final spoken result arrived
- direct HTTP use of `opencode serve` session API returned the complete final assistant message correctly

Because of that, the bridge now uses direct session API calls instead of shelling out to `opencode run --attach`.

## Current TTS Note

Current `.env` now points at `piper` by default, with FX enabled.

Important practical limitation:

- if `piper` is not installed, or `TTS_PIPER_MODEL_PATH` / `TTS_PIPER_CONFIG_PATH` are not set, spoken output will fail at runtime
- fallback to macOS `say` is still possible by changing `TTS_BACKEND=say`

The code side is ready for a better local TTS path, but the runtime still needs a real Piper installation and a selected Russian model.

## Reminder

This project should feel like a useful engineering assistant first, and a Machine Spirit second.

Thematic flavor is important, but reliability, brevity, and safety matter more.
