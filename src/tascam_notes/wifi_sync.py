"""Синхронизация по Wi-Fi: скачать новые файлы и прогнать через общий sync.

Файлы сначала складываются во временную папку ``<temp>/MUSIC``, а затем
обрабатываются тем же кодом, что и USB-накопитель. Благодаря этому SHA-256,
дедупликация, даты из WAV и архив работают одинаково для обоих транспортов.
С диктофона ничего не удаляется.
"""

from __future__ import annotations

import logging
import re
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from .config import AppConfig
from .db import Database
from .sync import SyncReport, sync
from .wifi import DEFAULT_HOST, DEFAULT_PORT, WifiClient, WifiError, WifiFile

log = logging.getLogger(__name__)

Progress = Callable[[str], None]

_INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def _noop(_: str) -> None:
    return None


def _safe_name(name: str) -> str:
    base = Path(name).name
    base = _INVALID.sub("_", base).strip().rstrip(".")
    return base or "audio"


def archive_names(cfg: AppConfig, db: Database) -> set[str]:
    """Имена файлов (нижний регистр), которые уже есть в архиве или базе.

    Нужны, чтобы после перезапуска не скачивать заново записи, которые уже
    лежат в архиве, даже если база состояния была потеряна или размер файла
    в таблице диктофона отличается от реального.
    """
    names: set[str] = set()
    root = Path(cfg.archive.root)
    if root.is_dir():
        try:
            for path in root.rglob("*"):
                if path.is_file():
                    names.add(path.name.casefold())
        except OSError as exc:
            log.warning("Не удалось прочитать архив %s: %s", root, exc)
    for row in db.list():
        if row.archive_path and Path(row.archive_path).is_file():
            names.add(Path(row.archive_path).name.casefold())
    return names


@dataclass
class WifiSyncReport:
    listed: int = 0
    downloaded: int = 0
    skipped: int = 0
    pending: list[str] = field(default_factory=list)
    errors: list[tuple[str, str]] = field(default_factory=list)
    sync: SyncReport | None = None

    def summary(self) -> str:
        parts = [
            f"Wi-Fi файлов: {self.listed}",
            f"скачано: {self.downloaded}",
            f"уже было: {self.skipped}",
            f"ошибок: {len(self.errors)}",
        ]
        if self.sync is not None:
            parts.append(self.sync.summary())
        return "; ".join(parts)


def _wanted(cfg: AppConfig, item: WifiFile) -> bool:
    if item.is_dir or item.size < cfg.device.ignore_smaller_than:
        return False
    suffix = Path(item.name).suffix.lower()
    return suffix in cfg.device.extensions


def sync_over_wifi(
    cfg: AppConfig,
    db: Database,
    *,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    timeout: float = 15.0,
    force: bool = False,
    dry_run: bool = False,
    progress: Progress = _noop,
) -> WifiSyncReport:
    report = WifiSyncReport()
    with WifiClient(host, port, timeout=timeout) as client:
        files = [item for item in client.list_files() if _wanted(cfg, item)]
        report.listed = len(files)
        progress(f"Wi-Fi: найдено аудиофайлов {len(files)}")
        if not files:
            return report

        existing = archive_names(cfg, db)
        if existing:
            progress(f"В архиве уже есть файлов: {len(existing)}")

        with tempfile.TemporaryDirectory(prefix="tascam-wifi-") as temp:
            staging = Path(temp) / "MUSIC"
            staging.mkdir(parents=True)
            for item in files:
                safe_name = _safe_name(item.name)
                relative = f"MUSIC/{safe_name}"
                if safe_name.casefold() in existing and not force:
                    report.skipped += 1
                    progress(f"Уже в архиве, пропускаю: {safe_name}")
                    continue
                if dry_run:
                    report.pending.append(relative)
                    progress(f"[dry-run] скачал бы {relative}")
                    continue

                destination = staging / safe_name
                if destination.exists():
                    # Одноимённые файлы в таблице — редкость, но не затираем.
                    destination = staging / f"{item.index:04d}_{destination.name}"
                try:
                    progress(f"Скачивание {item.name} ({item.size} Б)")
                    client.download(item, destination)
                    report.downloaded += 1
                    existing.add(safe_name.casefold())
                except (WifiError, OSError) as exc:
                    log.warning("Не удалось скачать %s: %s", item.name, exc)
                    report.errors.append((item.name, str(exc)))
                    destination.unlink(missing_ok=True)

            if dry_run:
                return report
            report.sync = sync(
                cfg,
                db,
                root=Path(temp),
                force=force,
                progress=progress,
            )
    return report
