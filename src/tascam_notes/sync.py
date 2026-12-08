"""Синхронизация: сканирование диктофона и надёжное копирование в архив."""

from __future__ import annotations

import hashlib
import logging
import os
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .audio import probe_duration
from .config import AppConfig
from .db import Database
from .device import find_device, read_metadata, scan_media
from .models import (
    STATUS_COPIED,
    STATUS_DUPLICATE,
    STATUS_ERROR,
    STATUS_NOTED,
    STATUS_PRUNED,
    STATUS_TRANSCRIBED,
    Recording,
)

log = logging.getLogger(__name__)

Progress = Callable[[str], None]


def _noop(_: str) -> None:
    return None


class DeviceNotFound(RuntimeError):
    pass


@dataclass
class SyncReport:
    scanned: int = 0
    copied: list[str] = field(default_factory=list)
    duplicates: list[str] = field(default_factory=list)
    skipped: int = 0
    errors: list[tuple[str, str]] = field(default_factory=list)

    @property
    def copied_count(self) -> int:
        return len(self.copied)

    def summary(self) -> str:
        return (
            f"Найдено: {self.scanned}, скопировано: {len(self.copied)}, "
            f"дубликатов: {len(self.duplicates)}, пропущено: {self.skipped}, "
            f"ошибок: {len(self.errors)}"
        )


def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def _copy_verified(source: Path, destination: Path, expected_sha: str | None) -> str:
    """Копирует через .part + os.replace и проверяет SHA-256."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(destination.name + ".part")
    digest = hashlib.sha256()
    try:
        with source.open("rb") as src, temporary.open("wb") as dst:
            while chunk := src.read(1024 * 1024):
                dst.write(chunk)
                digest.update(chunk)
            dst.flush()
            os.fsync(dst.fileno())
        actual = digest.hexdigest()
        if expected_sha and actual != expected_sha:
            raise OSError(
                f"контрольная сумма не совпала при копировании {source.name}: "
                f"{actual[:12]} != {expected_sha[:12]}"
            )
        os.replace(temporary, destination)
        stat = source.stat()
        os.utime(destination, (stat.st_atime, stat.st_mtime))
        return actual
    finally:
        if temporary.exists():
            temporary.unlink(missing_ok=True)


def _allocate_destination(directory: Path, file_name: str, sha256: str | None) -> Path:
    """Свободное имя без перезаписи чужих файлов."""
    candidate = directory / file_name
    if not candidate.exists():
        return candidate
    if sha256 and candidate.is_file() and sha256_file(candidate) == sha256:
        return candidate
    stem, suffix = os.path.splitext(file_name)
    for index in range(2, 1000):
        candidate = directory / f"{stem} ({index}){suffix}"
        if not candidate.exists():
            return candidate
        if sha256 and candidate.is_file() and sha256_file(candidate) == sha256:
            return candidate
    raise OSError(f"Не удалось подобрать свободное имя для {file_name}")


def sync(
    cfg: AppConfig,
    db: Database,
    *,
    root: Path | None = None,
    force: bool = False,
    dry_run: bool = False,
    progress: Progress = _noop,
) -> SyncReport:
    """Копирует новые файлы с диктофона. Никогда ничего не удаляет."""
    device_root = root or find_device(cfg.device)
    if not device_root:
        raise DeviceNotFound(
            "Диктофон не найден. Подключите его по USB в режиме хранилища "
            "и укажите путь в device.path (например, D:\\)."
        )

    files = scan_media(device_root, cfg.device)
    report = SyncReport(scanned=len(files))
    archive_root = cfg.archive.root
    if not dry_run:
        archive_root.mkdir(parents=True, exist_ok=True)

    for media in files:
        try:
            row = db.get_by_source(media.relative)
            if (
                not force
                and row
                and row.archive_path
                and Path(row.archive_path).is_file()
                and row.size == media.size
            ):
                report.skipped += 1
                continue

            sha = row.sha256 if row and row.sha256 and row.size == media.size else None
            if not sha:
                progress(f"Хэширование {media.relative}")
                sha = sha256_file(media.path)

            info, recorded_at = read_metadata(media.path)
            duration = (
                info.duration if info and info.duration else probe_duration(media.path)
            )

            duplicate = db.get_by_sha(sha)
            if (
                duplicate
                and duplicate.archive_path
                and Path(duplicate.archive_path).is_file()
                and duplicate.source_path != media.relative
            ):
                db.upsert_discovered(
                    Recording(
                        source_path=media.relative,
                        file_name=media.path.name,
                        size=media.size,
                        sha256=sha,
                        device_mtime=media.mtime,
                        recorded_at=recorded_at,
                        duration=duration,
                        status=STATUS_DUPLICATE,
                        archive_path=duplicate.archive_path,
                    )
                )
                duplicate_row = db.get_by_source(media.relative)
                if duplicate_row and duplicate_row.id is not None:
                    db.update(
                        duplicate_row.id,
                        status=STATUS_DUPLICATE,
                        archive_path=duplicate.archive_path,
                        error=None,
                    )
                report.duplicates.append(media.relative)
                progress(f"Дубликат: {media.relative} -> {duplicate.archive_path}")
                continue

            if dry_run:
                report.copied.append(media.relative)
                progress(f"[dry-run] скопировал бы {media.relative}")
                continue

            date_dir = archive_root / (
                recorded_at.strftime(cfg.archive.layout) if recorded_at else "unknown"
            )
            destination = _allocate_destination(date_dir, media.path.name, sha)
            if destination.exists():
                actual_sha = sha256_file(destination)
                if actual_sha != sha:
                    raise OSError(f"конфликт имён: {destination}")
                progress(f"Уже в архиве: {destination.name}")
            else:
                progress(f"Копирование {media.relative} -> {destination}")
                actual_sha = _copy_verified(
                    media.path, destination, sha if cfg.archive.verify else None
                )
                sha = actual_sha

            db.upsert_discovered(
                Recording(
                    source_path=media.relative,
                    file_name=media.path.name,
                    size=media.size,
                    sha256=sha,
                    device_mtime=media.mtime,
                    recorded_at=recorded_at,
                    duration=duration,
                )
            )
            current = db.get_by_source(media.relative)
            assert current is not None and current.id is not None
            db.update(
                current.id,
                status=STATUS_COPIED,
                archive_path=str(destination),
                sha256=sha,
                duration=duration,
                recorded_at=recorded_at,
                error=None,
            )
            report.copied.append(media.relative)
            log.info("Скопировано %s -> %s", media.relative, destination)
        except Exception as exc:
            report.errors.append((media.relative, str(exc)))
            log.exception("Ошибка синхронизации %s", media.relative)
            if not dry_run:
                try:
                    failed = db.upsert_discovered(
                        Recording(
                            source_path=media.relative,
                            file_name=media.path.name,
                            size=media.size,
                            status=STATUS_ERROR,
                            error=str(exc),
                        )
                    )
                    if failed.id is not None:
                        db.update(failed.id, status=STATUS_ERROR, error=str(exc))
                except Exception:
                    log.exception("Не удалось записать ошибку в БД")
    return report


def prune_device(
    cfg: AppConfig,
    db: Database,
    *,
    confirm: bool,
    root: Path | None = None,
    progress: Progress = _noop,
) -> list[str]:
    """Удаляет с диктофона уже архивированные файлы.

    Требует явного подтверждения и заново сверяет SHA-256 архива.
    """
    if not confirm:
        raise RuntimeError(
            "Удаление с устройства требует явного подтверждения (--confirm)."
        )
    device_root = root or find_device(cfg.device)
    if not device_root:
        raise DeviceNotFound("Диктофон не найден.")

    deleted: list[str] = []
    for row in db.list():
        if row.status not in (
            STATUS_COPIED,
            STATUS_TRANSCRIBED,
            STATUS_NOTED,
            STATUS_DUPLICATE,
        ):
            continue
        if not row.archive_path or not row.sha256:
            continue
        source = device_root / row.source_path
        archive = Path(row.archive_path)
        if not source.is_file() or not archive.is_file():
            continue
        if source.stat().st_size != archive.stat().st_size:
            log.warning("Размеры не совпадают, пропускаю %s", row.source_path)
            continue
        if sha256_file(archive) != row.sha256:
            log.warning("Архив повреждён, не удаляю %s", row.source_path)
            continue
        if sha256_file(source) != row.sha256:
            log.warning("Файл на устройстве изменился, не удаляю %s", row.source_path)
            continue
        source.unlink()
        db.update(row.id, status=STATUS_PRUNED, error=None)  # type: ignore[arg-type]
        deleted.append(row.source_path)
        progress(f"Удалён с устройства: {row.source_path}")

    # Подчищаем пустые папки, созданные диктофоном.
    for folder in cfg.device.folders:
        base = device_root / folder
        if base.is_dir():
            for sub in sorted(base.rglob("*"), reverse=True):
                if sub.is_dir():
                    try:
                        sub.rmdir()
                    except OSError:
                        pass
    return deleted


def archive_path_for(
    cfg: AppConfig, recorded_at: datetime | None, file_name: str
) -> Path:
    """Путь в архиве для будущего файла (используется в тестах/утилитах)."""
    date_dir = cfg.archive.root / (
        recorded_at.strftime(cfg.archive.layout) if recorded_at else "unknown"
    )
    return date_dir / file_name


def ensure_archive_writable(cfg: AppConfig) -> None:
    root = cfg.archive.root
    if root.exists() and not root.is_dir():
        raise RuntimeError(f"Архивный путь занят файлом: {root}")
    try:
        root.mkdir(parents=True, exist_ok=True)
        probe = root / ".write-test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError as exc:
        raise RuntimeError(f"Нет доступа на запись в архив {root}: {exc}") from exc
