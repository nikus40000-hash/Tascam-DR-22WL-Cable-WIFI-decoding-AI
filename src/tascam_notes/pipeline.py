"""Пайплайн: синхронизация -> расшифровка -> заметка Obsidian."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .config import AppConfig
from .db import Database
from .llm import enrich
from .models import STATUS_ERROR, STATUS_NOTED, STATUS_TRANSCRIBED, Transcript
from .notes import build_note, related_notes, topic_folder, write_note
from .sync import SyncReport, sync
from .transcribe import create_transcriber

log = logging.getLogger(__name__)

Progress = Callable[[str], None]


def _noop(_: str) -> None:
    return None


@dataclass
class ProcessReport:
    transcribed: int = 0
    notes_written: int = 0
    notes_unchanged: int = 0
    skipped: int = 0
    errors: list[tuple[str, str]] = field(default_factory=list)

    def summary(self) -> str:
        return (
            f"Расшифровано: {self.transcribed}, заметок: {self.notes_written}, "
            f"без изменений: {self.notes_unchanged}, пропущено: {self.skipped}, "
            f"ошибок: {len(self.errors)}"
        )


def _sidecar_path(archive: Path) -> Path:
    return archive.with_name(f"{archive.stem}.transcript.json")


def _unique_note_path(target: Path) -> Path:
    """Не перезаписываем чужую заметку: добавляем « (2)», « (3)»…"""
    if not target.exists():
        return target
    stem, suffix = target.stem, target.suffix
    for index in range(2, 1000):
        candidate = target.with_name(f"{stem} ({index}){suffix}")
        if not candidate.exists():
            return candidate
    raise RuntimeError(f"Не удалось подобрать имя для заметки {target}")


def _select(recordings, only: str | None):
    if not only:
        return recordings
    needle = only.lower()
    return [
        rec
        for rec in recordings
        if needle in rec.source_path.lower() or needle in rec.file_name.lower()
    ]


def transcribe_pending(
    cfg: AppConfig,
    db: Database,
    *,
    force: bool = False,
    only: str | None = None,
    progress: Progress = _noop,
) -> ProcessReport:
    report = ProcessReport()
    recordings = _select(db.pending_transcription(force=force), only)
    if not recordings:
        progress("Нет файлов, ожидающих расшифровки.")
        return report

    if cfg.whisper.diarization:
        progress(
            "Внимание: диаризация пока не реализована (TODO). "
            "В заметку будет добавлена пометка."
        )

    transcriber = create_transcriber(cfg)
    for rec in recordings:
        if not rec.archive_path:
            continue
        archive = Path(rec.archive_path)
        if not archive.is_file():
            message = f"файл архива не найден: {archive}"
            db.update(rec.id, status=STATUS_ERROR, error=message)  # type: ignore[arg-type]
            report.errors.append((rec.source_path, message))
            continue
        try:
            progress(f"Расшифровка {archive.name} ({rec.source_path})")
            transcript = transcriber.transcribe(archive)
            sidecar = _sidecar_path(archive)
            transcript.save_json(sidecar)
            db.update(
                rec.id,  # type: ignore[arg-type]
                status=STATUS_TRANSCRIBED,
                transcript_path=str(sidecar),
                duration=transcript.duration or rec.duration,
                language=transcript.language,
                error=None,
            )
            report.transcribed += 1
            log.info(
                "Расшифровано %s: %.1f с, сегментов %d",
                rec.source_path,
                transcript.duration,
                len(transcript.segments),
            )
        except Exception as exc:
            log.exception("Ошибка расшифровки %s", rec.source_path)
            db.update(rec.id, status=STATUS_ERROR, error=str(exc))  # type: ignore[arg-type]
            report.errors.append((rec.source_path, str(exc)))
    return report


def build_pending_notes(
    cfg: AppConfig,
    db: Database,
    *,
    force: bool = False,
    only: str | None = None,
    progress: Progress = _noop,
) -> ProcessReport:
    report = ProcessReport()
    if force:
        recordings = [rec for rec in db.list() if rec.transcript_path]
    else:
        recordings = db.pending_notes()
    recordings = _select(recordings, only)
    if not recordings:
        progress("Нет расшифровок, ожидающих создания заметок.")
        return report

    vault = cfg.obsidian.vault
    target_dir = vault / cfg.obsidian.folder
    for rec in recordings:
        if not rec.transcript_path or not rec.archive_path:
            continue
        sidecar = Path(rec.transcript_path)
        if not sidecar.is_file():
            message = f"нет файла расшифровки: {sidecar}"
            db.update(rec.id, status=STATUS_ERROR, error=message)  # type: ignore[arg-type]
            report.errors.append((rec.source_path, message))
            continue
        try:
            transcript = Transcript.load_json(sidecar)
            related = []
            moment = rec.recorded_at or datetime.now()
            if cfg.obsidian.link_same_day:
                related = related_notes(rec, db.noted_on(moment.strftime("%Y-%m-%d")))
            enrichment = None
            if cfg.llm.enabled:
                progress(f"Локальная модель: {rec.file_name}")
                enrichment = enrich(cfg, rec, transcript)
            filename, content = build_note(
                cfg,
                rec,
                transcript,
                related,
                archive_path=Path(rec.archive_path),
                enrichment=enrichment,
            )
            topic = topic_folder(cfg, enrichment)
            note_dir = target_dir / topic if topic else target_dir
            note_path = note_dir / filename
            if rec.note_path:
                note_path = Path(rec.note_path)
            else:
                note_path = _unique_note_path(note_path)
            result = write_note(note_path, content, force=force)
            if result == "exists":
                message = (
                    f"заметка уже существует: {note_path}. "
                    "Используйте --force, чтобы перезаписать."
                )
                report.errors.append((rec.source_path, message))
                progress(message)
                continue
            db.update(
                rec.id,  # type: ignore[arg-type]
                status=STATUS_NOTED,
                note_path=str(note_path),
                error=None,
            )
            if result == "unchanged":
                report.notes_unchanged += 1
            else:
                report.notes_written += 1
            progress(f"Заметка: {note_path}")
        except Exception as exc:
            log.exception("Ошибка создания заметки для %s", rec.source_path)
            db.update(rec.id, status=STATUS_ERROR, error=str(exc))  # type: ignore[arg-type]
            report.errors.append((rec.source_path, str(exc)))
    return report


def run_all(
    cfg: AppConfig,
    db: Database,
    *,
    root: Path | None = None,
    force: bool = False,
    dry_run: bool = False,
    only: str | None = None,
    progress: Progress = _noop,
) -> tuple[SyncReport, ProcessReport, ProcessReport]:
    """Полный цикл. force пересобирает расшифровки и заметки."""
    sync_report = sync(
        cfg,
        db,
        root=root,
        force=force,
        dry_run=dry_run,
        progress=progress,
    )
    if dry_run:
        return sync_report, ProcessReport(), ProcessReport()
    transcribe_report = transcribe_pending(
        cfg, db, force=force, only=only, progress=progress
    )
    notes_report = build_pending_notes(
        cfg, db, force=force, only=only, progress=progress
    )
    return sync_report, transcribe_report, notes_report
