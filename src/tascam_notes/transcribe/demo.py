"""Демо-бэкенд: проверка всей цепочки без модели и без сети."""

from __future__ import annotations

import hashlib
from pathlib import Path

from ..audio import probe_duration
from ..config import AppConfig
from ..models import Segment, Transcript
from . import Transcriber, normalize_language

# Нейтральные фразы, чтобы заметка выглядела как настоящая расшифровка.
_FRASES = (
    "Это демонстрационная расшифровка, созданная без запуска модели Whisper.",
    "Проверяем, что синхронизация, таймкоды и заметка Obsidian работают вместе.",
    "В реальном режиме здесь будет распознанная речь из аудиофайла.",
    "Обратите внимание на метаданные в начале заметки и ссылки в конце.",
    "Для настоящей расшифровки переключите backend на faster-whisper.",
    "Демо-режим можно использовать в тестах и для отладки конфигурации.",
)


class DemoTranscriber(Transcriber):
    name = "demo"

    def __init__(self, cfg: AppConfig):
        self._cfg = cfg

    def transcribe(self, path: Path, language: str | None = None) -> Transcript:
        duration = probe_duration(path) or 0.0
        if duration <= 0:
            # Детерминированная оценка, чтобы демо было предсказуемым.
            seed = int(hashlib.sha256(path.name.encode()).hexdigest()[:8], 16)
            duration = 60 + seed % 240
        step = max(10.0, duration / max(1, len(_FRASES)))
        segments: list[Segment] = []
        cursor = 0.0
        index = 0
        while cursor < duration - 0.5:
            end = min(duration, cursor + step)
            text = _FRASES[index % len(_FRASES)]
            segments.append(Segment(round(cursor, 2), round(end, 2), text))
            cursor = end
            index += 1
        text = " ".join(seg.text for seg in segments)
        language = (
            normalize_language(
                language if language is not None else self._cfg.whisper.language
            )
            or "ru"
        )
        return Transcript(
            text=text,
            language=language,
            duration=duration,
            segments=segments,
            backend=self.name,
            model="demo",
        )
