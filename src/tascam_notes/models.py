"""Доменные модели, которые разделяют все модули."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

# Статусы записи в локальной базе.
STATUS_DISCOVERED = "discovered"  # найден на устройстве
STATUS_COPIED = "copied"  # скопирован в архив
STATUS_DUPLICATE = "duplicate"  # тот же контент уже есть в архиве
STATUS_TRANSCRIBED = "transcribed"  # есть расшифровка
STATUS_NOTED = "noted"  # заметка создана
STATUS_ERROR = "error"  # ошибка обработки
STATUS_PRUNED = "pruned"  # удалён с устройства после архивации


@dataclass(frozen=True)
class Segment:
    """Один фрагмент расшифровки с таймкодами в секундах."""

    start: float
    end: float
    text: str
    speaker: str | None = None

    def shifted(self, offset: float) -> Segment:
        return Segment(self.start + offset, self.end + offset, self.text, self.speaker)


@dataclass
class Transcript:
    """Результат speech-to-text: текст целиком + сегменты с таймкодами."""

    text: str
    language: str
    duration: float
    segments: list[Segment] = field(default_factory=list)
    backend: str = ""
    model: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "language": self.language,
            "duration": self.duration,
            "backend": self.backend,
            "model": self.model,
            "segments": [
                {"start": s.start, "end": s.end, "text": s.text, "speaker": s.speaker}
                for s in self.segments
            ],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Transcript:
        segments = [
            Segment(
                start=float(item.get("start", 0)),
                end=float(item.get("end", 0)),
                text=str(item.get("text", "")),
                speaker=item.get("speaker"),
            )
            for item in data.get("segments", [])
        ]
        return cls(
            text=str(data.get("text", "")),
            language=str(data.get("language", "")),
            duration=float(data.get("duration", 0) or 0),
            segments=segments,
            backend=str(data.get("backend", "")),
            model=str(data.get("model", "")),
        )

    def save_json(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".part")
        tmp.write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        tmp.replace(path)

    @classmethod
    def load_json(cls, path: Path) -> Transcript:
        return cls.from_dict(json.loads(path.read_text(encoding="utf-8")))


@dataclass
class Recording:
    """Строка учёта одного файла диктофона."""

    source_path: str  # стабильный ключ: "MUSIC/DR_0001.WAV"
    file_name: str
    size: int
    id: int | None = None
    sha256: str | None = None
    device_mtime: float | None = None
    recorded_at: datetime | None = None
    duration: float | None = None
    status: str = STATUS_DISCOVERED
    archive_path: str | None = None
    transcript_path: str | None = None
    note_path: str | None = None
    language: str | None = None
    error: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


@dataclass(frozen=True)
class RelatedNote:
    """Ссылка на другую заметку для блока «Связи»."""

    stem: str
    title: str
