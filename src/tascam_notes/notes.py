"""Генерация Markdown-заметок Obsidian (YAML frontmatter + тело)."""

from __future__ import annotations

import json
import os
import re
from datetime import datetime
from pathlib import Path

from .config import AppConfig
from .llm import Enrichment, merge_tags
from .models import Recording, RelatedNote, Segment, Transcript
from .paths import (
    format_duration,
    format_timestamp,
    render_template,
    sanitize_filename,
    slugify,
)

DEVICE_NAME = "Tascam DR-22WL"


def _yaml_scalar(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, datetime):
        return json.dumps(value.isoformat(timespec="seconds"), ensure_ascii=False)
    # JSON-строка — валидный YAML-скаляр, безопасно экранирует двоеточия и кавычки.
    return json.dumps(str(value), ensure_ascii=False)


_SAFE_ITEM = re.compile(r"^[A-Za-z0-9_./+-]+$")
_YAML_WORDS = {"true", "false", "null", "yes", "no", "on", "off", "y", "n", "~"}


def _yaml_item(value: object) -> str:
    text = str(value)
    if (
        _SAFE_ITEM.fullmatch(text)
        and text.lower() not in _YAML_WORDS
        and not re.fullmatch(r"[-+]?\d+(?:\.\d+)?", text)
    ):
        return text
    return json.dumps(text, ensure_ascii=False)


def _frontmatter(fields: list[tuple[str, object]]) -> str:
    lines = ["---"]
    for key, value in fields:
        if (
            key == "date"
            and isinstance(value, str)
            and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value)
        ):
            # Дата в ISO-виде остаётся настоящей датой YAML, а не строкой.
            lines.append(f"{key}: {value}")
            continue
        if isinstance(value, (list, tuple)):
            if not value:
                lines.append(f"{key}: []")
                continue
            lines.append(f"{key}:")
            lines.extend(f"  - {_yaml_item(item)}" for item in value)
        else:
            lines.append(f"{key}: {_yaml_scalar(value)}")
    lines.append("---")
    return "\n".join(lines)


def derive_title(recording: Recording, transcript: Transcript) -> str:
    """Заголовок из первой осмысленной фразы, иначе дата/время."""
    candidates: list[str] = [seg.text for seg in transcript.segments]
    if transcript.text:
        candidates.append(transcript.text)
    for raw in candidates:
        text = re.sub(r"\s+", " ", raw).strip().strip(".,;:-–—")
        if len(text) < 12:
            continue
        if len(text) > 72:
            cut = text[:72].rsplit(" ", 1)[0]
            text = cut.rstrip(".,;:-–—") + "…"
        return text[0].upper() + text[1:]
    moment = recording.recorded_at or datetime.now()
    return f"Запись {moment:%Y-%m-%d %H:%M}"


def collect_tags(
    cfg: AppConfig, recording: Recording, transcript: Transcript
) -> list[str]:
    tags = list(cfg.obsidian.default_tags)
    haystack = f"{recording.file_name}\n{transcript.text}".lower()
    for keyword, extra in cfg.obsidian.tag_rules.items():
        if keyword.lower() in haystack:
            tags.extend(extra)
    result: list[str] = []
    for tag in tags:
        tag = tag.strip().lstrip("#")
        if tag and tag not in result:
            result.append(tag)
    return result


def _excerpt(transcript: Transcript, limit: int = 600) -> str:
    if transcript.segments:
        parts: list[str] = []
        total = 0
        for seg in transcript.segments:
            part = re.sub(r"\s+", " ", seg.text).strip()
            if not part:
                continue
            if total + len(part) > limit:
                if not parts:
                    parts.append(part[:limit].rstrip() + "…")
                break
            parts.append(part)
            total += len(part) + 1
        if parts:
            return " ".join(parts)
    text = re.sub(r"\s+", " ", transcript.text).strip()
    if len(text) > limit:
        text = text[:limit].rsplit(" ", 1)[0] + "…"
    return text or "_(пустая расшифровка)_"


def _segment_line(segment: Segment) -> str:
    stamp = format_timestamp(segment.start)
    speaker = f"*{segment.speaker}:* " if segment.speaker else ""
    text = re.sub(r"\s+", " ", segment.text).strip()
    return f"- **{stamp}** {speaker}{text}"


def filename_for(cfg: AppConfig, recording: Recording, title: str) -> str:
    moment = recording.recorded_at or datetime.now()
    short_title = title
    if len(short_title) > 60:
        short_title = short_title[:60].rsplit(" ", 1)[0].rstrip(".,;:-–—") + "…"
    values = {
        "date": moment.strftime("%Y-%m-%d"),
        "time": moment.strftime("%H-%M"),
        "title": short_title,
        "slug": slugify(title),
        "source": Path(recording.file_name).stem,
    }
    rendered = render_template(cfg.obsidian.filename_template, values)
    return sanitize_filename(rendered, max_len=150) + ".md"


def topic_folder(cfg: AppConfig, enrichment: Enrichment | None) -> str | None:
    """Имя подпапки для темы, предложенной моделью (или None)."""
    if not (enrichment and enrichment.topic and cfg.llm.sort_by_topic):
        return None
    folder = sanitize_filename(enrichment.topic, max_len=60).strip(" .")
    return folder or None


def build_note(
    cfg: AppConfig,
    recording: Recording,
    transcript: Transcript,
    related: list[RelatedNote] | None = None,
    archive_path: Path | None = None,
    enrichment: Enrichment | None = None,
) -> tuple[str, str]:
    """Возвращает (имя_файла, markdown)."""
    moment = recording.recorded_at or datetime.now()
    title = derive_title(recording, transcript)
    if enrichment and enrichment.title and cfg.llm.add_title:
        title = re.sub(r"\s+", " ", enrichment.title).strip()
    tags = collect_tags(cfg, recording, transcript)
    if enrichment and cfg.llm.add_tags:
        tags = merge_tags(tags, enrichment.tags)
    archive = archive_path or (
        Path(recording.archive_path) if recording.archive_path else None
    )
    created = datetime.now()

    fields: list[tuple[str, object]] = [
        ("title", title),
        ("date", moment.strftime("%Y-%m-%d")),
        ("time", moment.strftime("%H:%M")),
        ("duration", format_duration(transcript.duration)),
        ("duration_seconds", round(transcript.duration)),
        ("source_file", recording.file_name),
        ("device", DEVICE_NAME),
        ("type", "audio-note"),
        ("tags", tags),
        ("language", transcript.language or "unknown"),
        ("transcribed_with", f"{transcript.backend}/{transcript.model}".strip("/")),
    ]
    if enrichment and enrichment.model:
        fields.append(("enriched_with", enrichment.model))
    if enrichment and enrichment.topic:
        fields.append(("topic", enrichment.topic))
    if enrichment and enrichment.summary and cfg.llm.add_summary:
        summary = re.sub(r"\s+", " ", enrichment.summary).strip()
        fields.append(("summary", summary))
        fields.append(("llm_summary", True))
    if archive:
        fields.append(("audio_archive", str(archive)))
    if recording.sha256:
        fields.append(("sha256", recording.sha256))
    fields.extend(
        [
            ("segments", len(transcript.segments)),
            ("created", created),
            ("aliases", []),
        ]
    )

    body: list[str] = [f"# {title}", ""]
    body.append("> [!info]- Параметры записи")
    body.append(f"> - **Дата:** {moment:%Y-%m-%d %H:%M}")
    body.append(f"> - **Длительность:** {format_duration(transcript.duration)}")
    body.append(f"> - **Файл:** `{recording.file_name}`")
    body.append(f"> - **Расшифровка:** `{transcript.backend}/{transcript.model}`")
    if transcript.language:
        body.append(f"> - **Язык:** {transcript.language}")
    if enrichment and enrichment.topic:
        body.append(f"> - **Тема:** {enrichment.topic}")
    body.append("")

    if archive and cfg.obsidian.embed_audio:
        prefix = cfg.obsidian.audio_link_prefix.strip()
        reference = f"{prefix}{archive.name}" if prefix else archive.as_posix()
        body.extend([f"![[{reference}]]", ""])

    if cfg.obsidian.include_summary:
        body.extend(["## Начало записи", "", _excerpt(transcript), ""])

    if enrichment and enrichment.summary and cfg.llm.add_summary:
        summary = re.sub(r"\s+", " ", enrichment.summary).strip()
        body.extend(["## Краткое содержание", "", summary, ""])

    body.extend(["## Расшифровка", ""])
    if transcript.segments:
        body.extend(_segment_line(seg) for seg in transcript.segments)
    else:
        body.append(transcript.text or "_(пустая расшифровка)_")
    body.append("")

    if cfg.obsidian.timestamps_table and transcript.segments:
        body.extend(["## Таймкоды", "", "| Время | Текст |", "| --- | --- |"])
        for seg in transcript.segments:
            text = re.sub(r"\s+", " ", seg.text).strip().replace("|", "\\|")
            body.append(f"| {format_timestamp(seg.start)} | {text} |")
        body.append("")

    if cfg.whisper.diarization and not any(seg.speaker for seg in transcript.segments):
        body.extend(
            [
                "> [!warning] Диаризация (TODO)",
                (
                    "> Определение говорящих пока не реализовано. Сегменты размечены "
                    "только по времени; поле `speaker` в JSON зарезервировано."
                ),
                "",
            ]
        )

    if related:
        body.extend(["## Связи", ""])
        for note in related:
            if note.title and note.title != title:
                body.append(f"- [[{note.stem}]] — {note.title}")
            else:
                body.append(f"- [[{note.stem}]]")
        body.append("")

    return filename_for(cfg, recording, title), _frontmatter(
        fields
    ) + "\n\n" + "\n".join(body).rstrip() + "\n"


def write_note(path: Path, content: str, force: bool = False) -> str:
    """Атомарно пишет заметку. Возвращает written/unchanged/exists."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        try:
            existing = path.read_text(encoding="utf-8")
        except OSError:
            existing = ""
        if existing == content:
            return "unchanged"
        if not force:
            return "exists"
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(content, encoding="utf-8", newline="\n")
    os.replace(temporary, path)
    return "written"


def related_notes(current: Recording, candidates: list[Recording]) -> list[RelatedNote]:
    result: list[RelatedNote] = []
    for other in candidates:
        if other.id == current.id or not other.note_path:
            continue
        stem = Path(other.note_path).stem
        title = ""
        try:
            head = Path(other.note_path).read_text(encoding="utf-8")[:1000]
            match = re.search(r'^title:\s*"?(.*?)"?\s*$', head, re.MULTILINE)
            if match:
                title = match.group(1).strip().strip('"')
        except OSError:
            pass
        result.append(RelatedNote(stem=stem, title=title or other.file_name))
    return result
