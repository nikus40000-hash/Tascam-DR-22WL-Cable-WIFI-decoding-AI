"""SQLite-состояние: что уже скопировано, расшифровано и превращено в заметку."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from .models import (
    STATUS_COPIED,
    STATUS_DUPLICATE,
    STATUS_ERROR,
    STATUS_NOTED,
    STATUS_TRANSCRIBED,
    Recording,
)

SCHEMA_VERSION = 1

_SCHEMA = """
CREATE TABLE IF NOT EXISTS recordings (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    source_path     TEXT NOT NULL UNIQUE,
    file_name       TEXT NOT NULL,
    size            INTEGER NOT NULL DEFAULT 0,
    sha256          TEXT,
    device_mtime    REAL,
    recorded_at     TEXT,
    duration        REAL,
    status          TEXT NOT NULL DEFAULT 'discovered',
    archive_path    TEXT,
    transcript_path TEXT,
    note_path       TEXT,
    language        TEXT,
    error           TEXT,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_recordings_sha ON recordings(sha256);
CREATE INDEX IF NOT EXISTS idx_recordings_status ON recordings(status);
"""

# Колонки, которые разрешено менять через update().
_UPDATABLE = {
    "file_name",
    "size",
    "sha256",
    "device_mtime",
    "recorded_at",
    "duration",
    "status",
    "archive_path",
    "transcript_path",
    "note_path",
    "language",
    "error",
}


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _dt_to_str(value: datetime | None) -> str | None:
    return value.isoformat(timespec="seconds") if value else None


def _str_to_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


class Database:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(_SCHEMA)
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version < SCHEMA_VERSION:
                conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    # ------------------------------------------------------------------ write
    def upsert_discovered(self, rec: Recording) -> Recording:
        """Регистрирует файл с устройства, сохраняя уже известные поля."""
        now = _now()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT id FROM recordings WHERE source_path = ?", (rec.source_path,)
            ).fetchone()
            if row:
                conn.execute(
                    """
                    UPDATE recordings SET
                        file_name = ?,
                        size = ?,
                        device_mtime = ?,
                        sha256 = COALESCE(?, sha256),
                        recorded_at = COALESCE(?, recorded_at),
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        rec.file_name,
                        rec.size,
                        rec.device_mtime,
                        rec.sha256,
                        _dt_to_str(rec.recorded_at),
                        now,
                        row["id"],
                    ),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO recordings
                        (source_path, file_name, size, sha256, device_mtime,
                         recorded_at, duration, status, archive_path,
                         created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        rec.source_path,
                        rec.file_name,
                        rec.size,
                        rec.sha256,
                        rec.device_mtime,
                        _dt_to_str(rec.recorded_at),
                        rec.duration,
                        rec.status,
                        rec.archive_path,
                        now,
                        now,
                    ),
                )
        result = self.get_by_source(rec.source_path)
        assert result is not None
        return result

    def update(self, recording_id: int, **fields: Any) -> None:
        unknown = set(fields) - _UPDATABLE
        if unknown:
            raise ValueError(f"Нельзя обновить поля: {', '.join(sorted(unknown))}")
        if not fields:
            return
        assignments = ", ".join(f"{name} = ?" for name in fields)
        values = [
            _dt_to_str(value) if isinstance(value, datetime) else value
            for value in fields.values()
        ]
        with self._connect() as conn:
            conn.execute(
                f"UPDATE recordings SET {assignments}, updated_at = ? WHERE id = ?",
                (*values, _now(), recording_id),
            )

    # ------------------------------------------------------------------- read
    def get_by_source(self, source_path: str) -> Recording | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM recordings WHERE source_path = ?", (source_path,)
            ).fetchone()
        return _row_to_recording(row)

    def get(self, recording_id: int) -> Recording | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM recordings WHERE id = ?", (recording_id,)
            ).fetchone()
        return _row_to_recording(row)

    def get_by_sha(self, sha256: str) -> Recording | None:
        """Ищет уже архивированный файл с тем же содержимым."""
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM recordings
                WHERE sha256 = ? AND archive_path IS NOT NULL
                ORDER BY id LIMIT 1
                """,
                (sha256,),
            ).fetchone()
        return _row_to_recording(row)

    def list(
        self, status: str | None = None, limit: int | None = None
    ) -> list[Recording]:
        query = "SELECT * FROM recordings"
        params: list[Any] = []
        if status:
            query += " WHERE status = ?"
            params.append(status)
        query += " ORDER BY recorded_at DESC, id DESC"
        if limit:
            query += " LIMIT ?"
            params.append(limit)
        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()
        return [rec for rec in (_row_to_recording(row) for row in rows) if rec]

    def pending_transcription(self, force: bool = False) -> list[Recording]:
        if force:
            query = (
                "SELECT * FROM recordings WHERE archive_path IS NOT NULL "
                "AND status != ? ORDER BY id"
            )
            params: tuple = (STATUS_DUPLICATE,)
        else:
            query = (
                "SELECT * FROM recordings WHERE archive_path IS NOT NULL "
                "AND status IN (?, ?) ORDER BY id"
            )
            params = (STATUS_COPIED, STATUS_ERROR)
        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()
        return [rec for rec in (_row_to_recording(row) for row in rows) if rec]

    def pending_notes(self) -> list[Recording]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM recordings WHERE transcript_path IS NOT NULL "
                "AND status = ? ORDER BY id",
                (STATUS_TRANSCRIBED,),
            ).fetchall()
        return [rec for rec in (_row_to_recording(row) for row in rows) if rec]

    def noted_on(self, day: str) -> list[Recording]:
        """Заметки за дату вида YYYY-MM-DD (для блока связей)."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM recordings WHERE status = ? AND note_path IS NOT NULL "
                "AND recorded_at LIKE ? ORDER BY recorded_at",
                (STATUS_NOTED, f"{day}%"),
            ).fetchall()
        return [rec for rec in (_row_to_recording(row) for row in rows) if rec]

    def counts(self) -> dict[str, int]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT status, COUNT(*) AS n FROM recordings GROUP BY status"
            ).fetchall()
        return {row["status"]: row["n"] for row in rows}


def _row_to_recording(row: sqlite3.Row | None) -> Recording | None:
    if row is None:
        return None
    return Recording(
        id=row["id"],
        source_path=row["source_path"],
        file_name=row["file_name"],
        size=row["size"] or 0,
        sha256=row["sha256"],
        device_mtime=row["device_mtime"],
        recorded_at=_str_to_dt(row["recorded_at"]),
        duration=row["duration"],
        status=row["status"],
        archive_path=row["archive_path"],
        transcript_path=row["transcript_path"],
        note_path=row["note_path"],
        language=row["language"],
        error=row["error"],
        created_at=_str_to_dt(row["created_at"]),
        updated_at=_str_to_dt(row["updated_at"]),
    )
