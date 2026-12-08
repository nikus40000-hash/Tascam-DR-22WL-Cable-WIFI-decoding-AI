"""Обнаружение диктофона и сканирование записей (USB Mass Storage)."""

from __future__ import annotations

import logging
import os
import string
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .config import DeviceConfig
from .wavmeta import WavInfo, inspect_wav, parse_filename_datetime

log = logging.getLogger(__name__)

DRIVE_REMOVABLE = 2


@dataclass(frozen=True)
class MediaFile:
    relative: str  # стабильный ключ, например "MUSIC/DR_0001.WAV"
    path: Path
    size: int
    mtime: float


def _drive_candidates() -> list[Path]:
    if os.name == "nt":
        listdrives = getattr(os, "listdrives", None)
        if listdrives:
            return [Path(drive) for drive in listdrives() if Path(drive).exists()]
        return [
            Path(f"{letter}:\\")
            for letter in string.ascii_uppercase
            if Path(f"{letter}:\\").exists()
        ]
    roots: list[Path] = []
    for base in (Path("/media"), Path("/run/media"), Path("/Volumes")):
        if not base.is_dir():
            continue
        for child in base.iterdir():
            if child.is_dir():
                roots.append(child)
                if base.name in ("media", "run"):
                    for grandchild in child.iterdir():
                        if grandchild.is_dir():
                            roots.append(grandchild)
    return roots


def volume_label(root: Path) -> str:
    """Метка тома Windows (на других ОС — пустая строка)."""
    if os.name != "nt":
        return ""
    try:
        import ctypes

        buffer = ctypes.create_unicode_buffer(261)
        drive = str(root)[:3]
        ok = ctypes.windll.kernel32.GetVolumeInformationW(
            ctypes.c_wchar_p(drive), buffer, 261, None, None, None, None, 0
        )
        return buffer.value if ok else ""
    except Exception:  # noqa: BLE001 - диагностика не должна ломать скан
        return ""


def drive_type(root: Path) -> int:
    if os.name != "nt":
        return DRIVE_REMOVABLE
    try:
        import ctypes

        return int(
            ctypes.windll.kernel32.GetDriveTypeW(ctypes.c_wchar_p(str(root)[:3]))
        )
    except Exception:  # noqa: BLE001
        return 0


def _has_folders(root: Path, folders: list[str]) -> bool:
    return any((root / folder).is_dir() for folder in folders)


def find_device(cfg: DeviceConfig) -> Path | None:
    """Ищет корень диктофона.

    Приоритет: явный путь -> метка тома -> папки REC/RECORD -> съёмный
    диск с папкой MUSIC. Последнее правило не даёт случайно взять
    пользовательскую папку Music на системном диске.
    """
    explicit = (cfg.path or "auto").strip()
    if explicit.lower() != "auto":
        path = Path(os.path.expandvars(os.path.expanduser(explicit)))
        if path.is_dir():
            return path
        return None

    hint = cfg.label_hint.strip().lower()
    label_match: Path | None = None
    record_folder_match: Path | None = None
    removable_music_match: Path | None = None

    for root in _drive_candidates():
        label = volume_label(root).lower()
        if hint and hint in label:
            label_match = label_match or root
            continue
        if any((root / folder).is_dir() for folder in ("REC", "RECORD", "$RECORD")):
            record_folder_match = record_folder_match or root
            continue
        if drive_type(root) == DRIVE_REMOVABLE and (root / "MUSIC").is_dir():
            removable_music_match = removable_music_match or root

    return label_match or record_folder_match or removable_music_match


def scan_media(root: Path, cfg: DeviceConfig) -> list[MediaFile]:
    """Возвращает аудиофайлы из папок записей, без служебного мусора."""
    extensions = set(cfg.extensions)
    found: dict[str, MediaFile] = {}
    for folder in cfg.folders:
        base = root / folder
        if not base.is_dir():
            continue
        for path in base.rglob("*"):
            if not path.is_file():
                continue
            name = path.name
            if name.startswith((".", "._")):
                continue
            if path.suffix.lower() not in extensions:
                continue
            try:
                stat = path.stat()
            except OSError as exc:
                log.warning("Не удалось прочитать %s: %s", path, exc)
                continue
            if stat.st_size < cfg.ignore_smaller_than:
                continue
            relative = path.relative_to(root).as_posix()
            found[relative] = MediaFile(relative, path, stat.st_size, stat.st_mtime)
    return sorted(found.values(), key=lambda item: item.relative)


def read_metadata(path: Path) -> tuple[WavInfo | None, datetime | None]:
    """Длительность и дата записи: чанки WAV -> имя файла -> mtime."""
    info = inspect_wav(path) if path.suffix.lower() == ".wav" else None
    recorded_at = info.recorded_at if info else None
    if recorded_at is None:
        recorded_at = parse_filename_datetime(path.name)
    if recorded_at is None:
        try:
            recorded_at = datetime.fromtimestamp(path.stat().st_mtime)
        except OSError:
            recorded_at = None
    return info, recorded_at
