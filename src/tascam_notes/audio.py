"""Работа с аудио: ffmpeg, длительность, нарезка для облака."""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from .wavmeta import inspect_wav

log = logging.getLogger(__name__)

_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")


def find_ffmpeg() -> str | None:
    """ffmpeg из PATH или из пакета imageio-ffmpeg (удобно на Windows)."""
    executable = shutil.which("ffmpeg")
    if executable:
        return executable
    try:
        import imageio_ffmpeg  # type: ignore

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # noqa: BLE001
        return None


def _shim_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
    return Path(base) / "tascam-notes" / "bin"


def ensure_ffmpeg_on_path() -> str | None:
    """Гарантирует команду `ffmpeg` в PATH.

    openai-whisper вызывает именно `ffmpeg`, а imageio-ffmpeg кладёт бинарник
    с именем вроде `ffmpeg-win-x86_64-v9.0.2.exe`. Делаем жёсткую ссылку
    (или копию) с правильным именем и добавляем её папку в PATH.
    """
    executable = find_ffmpeg()
    if not executable:
        return None
    source = Path(executable)
    name = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    if source.name.lower() == name.lower():
        target = source
    else:
        target = _shim_dir() / name
        try:
            if not target.exists() or target.stat().st_size != source.stat().st_size:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.unlink(missing_ok=True)
                try:
                    os.link(source, target)
                except OSError:
                    shutil.copy2(source, target)
        except OSError as exc:
            log.warning("Не удалось подготовить ffmpeg для PATH: %s", exc)
            return str(source)
    directory = str(target.parent)
    parts = os.environ.get("PATH", "").split(os.pathsep)
    if directory not in parts:
        os.environ["PATH"] = directory + os.pathsep + os.environ.get("PATH", "")
    return str(target)


def _run(command: list[str], timeout: int = 120) -> subprocess.CompletedProcess[str]:
    kwargs: dict = {
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": timeout,
    }
    if hasattr(subprocess, "CREATE_NO_WINDOW"):
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    return subprocess.run(command, check=False, **kwargs)


def probe_duration(path: Path | str) -> float | None:
    """Длительность в секундах. WAV читается без ffmpeg."""
    path = Path(path)
    if path.suffix.lower() == ".wav":
        info = inspect_wav(path)
        if info and info.duration > 0:
            return info.duration
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        return None
    try:
        result = _run([ffmpeg, "-hide_banner", "-i", str(path)], timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    match = _DURATION_RE.search(result.stderr or "")
    if not match:
        return None
    hours, minutes, seconds = match.groups()
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def requires_ffmpeg() -> str:
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError(
            "ffmpeg не найден. Установите ffmpeg и добавьте в PATH "
            "(https://ffmpeg.org/download.html) или `pip install imageio-ffmpeg`."
        )
    return ffmpeg


def split_audio(
    path: Path,
    out_dir: Path,
    chunk_seconds: int = 600,
    bitrate: str = "64k",
) -> list[tuple[Path, float]]:
    """Режет файл на mp3-части. Возвращает [(путь, смещение_в_секундах)].

    Нужно для облачных API с лимитом размера файла.
    """
    ffmpeg = requires_ffmpeg()
    out_dir.mkdir(parents=True, exist_ok=True)
    pattern = out_dir / "chunk_%03d.mp3"
    base_cmd = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(path),
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
    ]
    tail = [
        "-f",
        "segment",
        "-segment_time",
        str(int(chunk_seconds)),
        "-reset_timestamps",
        "1",
        str(pattern),
    ]
    result = _run(
        [*base_cmd, "-c:a", "libmp3lame", "-b:a", bitrate, *tail], timeout=3600
    )
    if result.returncode != 0:
        log.debug("libmp3lame недоступен, пробуем энкодер по умолчанию")
        result = _run([*base_cmd, "-b:a", bitrate, *tail], timeout=3600)
    if result.returncode != 0:
        raise RuntimeError(
            f"ffmpeg не смог нарезать {path.name}: {result.stderr.strip()}"
        )

    chunks: list[tuple[Path, float, float]] = []
    offset = 0.0
    for chunk in sorted(out_dir.glob("chunk_*.mp3")):
        duration = probe_duration(chunk) or 0.0
        chunks.append((chunk, offset, duration))
        offset += duration
    if not chunks:
        raise RuntimeError(f"ffmpeg не создал частей для {path.name}")
    # ffmpeg часто добавляет в конце почти пустой сегмент — выбрасываем его.
    if len(chunks) > 1:
        chunks = [item for item in chunks if item[2] >= 0.2] or chunks
    return [(chunk, start) for chunk, start, _ in chunks]


def mime_type(path: Path) -> str:
    return {
        ".wav": "audio/wav",
        ".mp3": "audio/mpeg",
        ".m4a": "audio/mp4",
        ".flac": "audio/flac",
        ".ogg": "audio/ogg",
        ".webm": "audio/webm",
    }.get(path.suffix.lower(), "application/octet-stream")
