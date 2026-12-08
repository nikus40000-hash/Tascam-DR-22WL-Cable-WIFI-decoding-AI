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

        with tempfile.TemporaryDirectory(prefix="tascam-wifi-") as temp:
            staging = Path(temp) / "MUSIC"
            staging.mkdir(parents=True)
            for item in files:
                relative = f"MUSIC/{_safe_name(item.name)}"
                row = db.get_by_source(relative)
                already = (
                    row is not None
                    and row.archive_path is not None
                    and Path(row.archive_path).is_file()
                    and row.size == item.size
                )
                if already and not force:
                    report.skipped += 1
                    continue
                if dry_run:
                    report.pending.append(relative)
                    progress(f"[dry-run] скачал бы {relative}")
                    continue

                destination = staging / Path(relative).name
                if destination.exists():
                    # Одноимённые файлы в таблице — редкость, но не затираем.
                    destination = staging / f"{item.index:04d}_{destination.name}"
                try:
                    progress(f"Скачивание {item.name} ({item.size} Б)")
                    client.download(item, destination)
                    report.downloaded += 1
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
