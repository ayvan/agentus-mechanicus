from __future__ import annotations

import argparse
import sys
from pathlib import Path

from dotenv import load_dotenv


ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Prepare local voice dependencies.")
    parser.add_argument(
        "--env-file",
        default=str(ROOT_DIR / ".env"),
        help="Path to the .env file to load before preparing models.",
    )
    return parser.parse_args()


def _ensure_runtime_directories(root_dir: Path) -> None:
    for path in [
        root_dir / "outputs",
        root_dir / "recordings",
        root_dir / "audio_tmp",
        root_dir / "logs",
        root_dir / "models" / "wakeword",
        root_dir / "models" / "tts",
    ]:
        path.mkdir(parents=True, exist_ok=True)


def _prepare_openwakeword() -> None:
    import openwakeword.utils

    openwakeword.utils.download_models()
    print("openWakeWord models are ready")


def _prepare_whisper() -> None:
    from faster_whisper import WhisperModel

    from voice.config import load_config

    config = load_config()
    WhisperModel(
        model_size_or_path=config.whisper.model,
        device=config.whisper.device,
        compute_type=config.whisper.compute_type,
    )
    print(f"Whisper model is ready: {config.whisper.model}")


def _prepare_silero() -> None:
    import numpy as np
    import torch

    from voice.config import load_config
    from voice.silero import load_silero_tts_model

    config = load_config()
    model, _ = load_silero_tts_model(
        language=config.tts.silero_language,
        model_id=config.tts.silero_model_id,
    )
    audio = model.apply_tts(
        text="Warmup check." if config.tts.silero_language == "en" else "Проверка готовности.",
        speaker=config.tts.silero_voice,
        sample_rate=48000,
    )
    if isinstance(audio, torch.Tensor):
        audio = audio.cpu().numpy()
    if not isinstance(audio, np.ndarray) or audio.size == 0:
        raise RuntimeError("Silero TTS warmup did not return audio data")
    print(
        "Silero model is ready: "
        f"language={config.tts.silero_language}, model_id={config.tts.silero_model_id}, voice={config.tts.silero_voice}"
    )


def main() -> int:
    args = _parse_args()
    env_file = Path(args.env_file).resolve()

    load_dotenv(env_file)
    _ensure_runtime_directories(ROOT_DIR)
    _prepare_openwakeword()
    _prepare_whisper()
    _prepare_silero()
    print("Voice stack preparation complete")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
