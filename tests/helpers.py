"""Общие помощники для тестов: временные WAV и конфиг."""

from __future__ import annotations

import struct
import wave
from datetime import datetime
from pathlib import Path

from tascam_notes.config import (
    AppConfig,
    AppSettings,
    ArchiveConfig,
    DeviceConfig,
    ObsidianConfig,
    WhisperConfig,
    validate,
)


def make_config(tmp_path: Path, **whisper_overrides) -> AppConfig:
    whisper = WhisperConfig(backend="demo", language="ru", **whisper_overrides)
    cfg = AppConfig(
        device=DeviceConfig(),
        archive=ArchiveConfig(root=tmp_path / "archive"),
        whisper=whisper,
        obsidian=ObsidianConfig(
            vault=tmp_path / "vault",
            folder="Recordings",
            tag_rules={"встреч": ["meeting"], "лекц": ["lecture"]},
        ),
        app=AppSettings(
            state_db=tmp_path / "state.db",
            log_file=tmp_path / "app.log",
        ),
    )
    validate(cfg)
    return cfg


def write_wav(path: Path, seconds: float = 1.0, sample_rate: int = 8000) -> Path:
    """Простой PCM WAV без служебных чанков."""
    path.parent.mkdir(parents=True, exist_ok=True)
    frames = int(seconds * sample_rate)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        handle.writeframes(b"\x00\x00" * frames)
    return path


def write_wav_with_bext(
    path: Path,
    seconds: float = 2.0,
    sample_rate: int = 8000,
    recorded_at: datetime = datetime(2025, 1, 15, 14, 30, 12),
) -> Path:
    """WAV с чанком bext, как у диктофона: дата/время внутри файла."""
    path.parent.mkdir(parents=True, exist_ok=True)
    data = b"\x00\x00" * int(seconds * sample_rate)
    fmt = struct.pack("<HHIIHH", 1, 1, sample_rate, sample_rate * 2, 2, 16)

    bext = bytearray(602)
    description = b"TASCAM DR-22WL test"
    bext[0 : len(description)] = description
    date = recorded_at.strftime("%Y-%m-%d").encode("ascii")
    time = recorded_at.strftime("%H:%M:%S").encode("ascii")
    bext[320 : 320 + len(date)] = date
    bext[330 : 330 + len(time)] = time

    chunks = (
        b"fmt "
        + struct.pack("<I", len(fmt))
        + fmt
        + b"bext"
        + struct.pack("<I", len(bext))
        + bytes(bext)
        + b"data"
        + struct.pack("<I", len(data))
        + data
    )
    riff = b"RIFF" + struct.pack("<I", len(chunks) + 4) + b"WAVE" + chunks
    path.write_bytes(riff)
    return path
