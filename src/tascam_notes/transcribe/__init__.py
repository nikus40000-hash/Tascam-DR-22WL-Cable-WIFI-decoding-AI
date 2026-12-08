"""Speech-to-text: общий интерфейс и фабрика бэкендов."""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path

from ..config import AppConfig, ConfigError
from ..models import Transcript


class Transcriber(ABC):
    """Бэкенд расшифровки. Возвращает Transcript с сегментами и таймкодами."""

    name: str = "unknown"

    @abstractmethod
    def transcribe(self, path: Path, language: str | None = None) -> Transcript:
        raise NotImplementedError


def normalize_language(value: str | None) -> str | None:
    if not value or value.strip().lower() in ("auto", ""):
        return None
    return value.strip().lower()


def create_transcriber(cfg: AppConfig) -> Transcriber:
    backend = cfg.whisper.backend
    if backend == "faster-whisper":
        from .local import FasterWhisperTranscriber

        return FasterWhisperTranscriber(cfg)
    if backend == "openai-whisper":
        from .local import OpenAIWhisperTranscriber

        return OpenAIWhisperTranscriber(cfg)
    if backend == "openai-api":
        from .openai_api import OpenAIAPITranscriber

        return OpenAIAPITranscriber(cfg)
    if backend == "demo":
        from .demo import DemoTranscriber

        return DemoTranscriber(cfg)
    if backend == "yandex":
        raise ConfigError(
            "Бэкенд Yandex SpeechKit пока не реализован (TODO). "
            "Для длинных файлов нужен асинхронный API и Object Storage; "
            "сейчас доступны faster-whisper, openai-whisper, openai-api и demo."
        )
    raise ConfigError(f"Неизвестный бэкенд расшифровки: {backend}")
