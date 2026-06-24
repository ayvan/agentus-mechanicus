from __future__ import annotations

from contextlib import contextmanager
import ssl
from typing import Iterator

import torch


@contextmanager
def silero_ssl_bypass() -> Iterator[None]:
    original_create_default_context = ssl.create_default_context
    original_create_default_https_context = ssl._create_default_https_context

    def _create_unverified_default_context(*args, **kwargs):
        kwargs.pop("cafile", None)
        kwargs.pop("capath", None)
        kwargs.pop("cadata", None)
        return ssl._create_unverified_context(*args, **kwargs)

    ssl.create_default_context = _create_unverified_default_context
    ssl._create_default_https_context = ssl._create_unverified_context
    try:
        yield
    finally:
        ssl.create_default_context = original_create_default_context
        ssl._create_default_https_context = original_create_default_https_context


def load_silero_tts_model(language: str, model_id: str):
    with silero_ssl_bypass():
        return torch.hub.load(
            repo_or_dir="snakers4/silero-models",
            model="silero_tts",
            language=language,
            speaker=model_id,
            trust_repo=True,
        )
