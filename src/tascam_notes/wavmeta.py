"""Разбор WAV-файлов: длительность, формат и дата записи.

Tascam пишет дату/время записи в служебные чанки WAV (bext / iXML / INFO).
Это надёжнее, чем mtime файла: при копировании через FAT/USB отметка
времени может измениться.
"""

from __future__ import annotations

import re
import struct
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path


@dataclass
class WavInfo:
    duration: float
    sample_rate: int = 0
    channels: int = 0
    bits: int = 0
    recorded_at: datetime | None = None


def _parse_date(text: str) -> datetime | None:
    """Разбирает распространённые форматы дат из служебных чанков."""
    text = text.strip().strip("\x00")
    if not text:
        return None
    # Нормализуем разделители: 2025:01:15 -> 2025-01-15.
    normalized = re.sub(r"[./]", "-", text)
    normalized = re.sub(r"(\d{4}):(\d{2}):(\d{2})", r"\1-\2-\3", normalized)
    for fmt in (
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%dT%H:%M",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%d",
        "%y-%m-%d",
    ):
        try:
            return datetime.strptime(normalized, fmt)
        except ValueError:
            continue
    return None


def _combine(date_text: str, time_text: str) -> datetime | None:
    date_part = _parse_date(date_text)
    if not date_part:
        return None
    time_match = re.search(r"(\d{1,2}):(\d{2})(?::(\d{2}))?", time_text)
    if time_match:
        hour, minute, second = (int(g) if g else 0 for g in time_match.groups())
        if hour < 24 and minute < 60 and second < 60:
            return date_part.replace(hour=hour, minute=minute, second=second)
    return date_part


def _read_chunk_payload(handle, size: int) -> bytes | None:
    if size <= 0 or size > 16 * 1024 * 1024:
        handle.seek(size + (size & 1), 1)
        return None
    return handle.read(size)


def _parse_bext(payload: bytes) -> tuple[datetime | None, str]:
    """EBU bext: дата 320..330, время 330..338, затем iXML-строка."""
    recorded = None
    if len(payload) >= 338:
        date_raw = payload[320:330]
        time_raw = payload[330:338]
        recorded = _combine(
            date_raw.decode("ascii", "ignore"),
            time_raw.decode("ascii", "ignore"),
        )
    # iXML идёт после 602-байтового bext и содержит START_DATE/START_TIME.
    xml_part = payload[602:].decode("utf-8", "ignore") if len(payload) > 602 else ""
    if xml_part:
        date_match = re.search(r"<START_DATE>(.*?)</START_DATE>", xml_part)
        time_match = re.search(r"<START_TIME>(.*?)</START_TIME>", xml_part)
        if date_match:
            recorded = _combine(
                date_match.group(1), time_match.group(1) if time_match else ""
            )
    return recorded, xml_part


def _parse_list_info(payload: bytes) -> datetime | None:
    """RIFF LIST/INFO: ICRD (creation date), иногда с временем."""
    if len(payload) < 4 or payload[0:4] != b"INFO":
        return None
    pos = 4
    while pos + 8 <= len(payload):
        cid = payload[pos : pos + 4]
        size = struct.unpack("<I", payload[pos + 4 : pos + 8])[0]
        body = payload[pos + 8 : pos + 8 + size]
        if cid == b"ICRD":
            text = body.rstrip(b"\x00").decode("ascii", "ignore")
            return _parse_date(text)
        pos += 8 + size + (size & 1)
    return None


def inspect_wav(path: Path | str) -> WavInfo | None:
    """Читает WAV без загрузки аудиоданных. None, если это не WAV."""
    path = Path(path)
    try:
        file_size = path.stat().st_size
        with path.open("rb") as handle:
            header = handle.read(12)
            if len(header) < 12 or header[8:12] != b"WAVE":
                return None
            if header[0:4] not in (b"RIFF", b"RF64"):
                return None

            sample_rate = channels = bits = 0
            byte_rate = 0
            data_size = 0
            recorded_at: datetime | None = None
            fmt_seen = data_seen = False

            while True:
                chunk_header = handle.read(8)
                if len(chunk_header) < 8:
                    break
                chunk_id, chunk_size = struct.unpack("<4sI", chunk_header)
                if chunk_id == b"fmt ":
                    payload = handle.read(chunk_size)
                    if len(payload) >= 16:
                        _, channels, sample_rate, byte_rate, _, bits = struct.unpack(
                            "<HHIIHH", payload[:16]
                        )
                    fmt_seen = True
                    if chunk_size & 1:
                        handle.seek(1, 1)
                elif chunk_id == b"data":
                    data_size = chunk_size
                    data_seen = True
                    # Перескакиваем аудиоданные; ищем служебные чанки после них.
                    handle.seek(chunk_size + (chunk_size & 1), 1)
                elif chunk_id == b"bext":
                    payload = _read_chunk_payload(handle, chunk_size)
                    if payload:
                        recorded_at, _ = _parse_bext(payload)
                    if chunk_size & 1:
                        handle.seek(1, 1)
                elif chunk_id == b"LIST":
                    payload = _read_chunk_payload(handle, chunk_size)
                    if payload and recorded_at is None:
                        recorded_at = _parse_list_info(payload)
                    if chunk_size & 1:
                        handle.seek(1, 1)
                else:
                    handle.seek(chunk_size + (chunk_size & 1), 1)

                if fmt_seen and data_seen and recorded_at is not None:
                    break

            if not fmt_seen and not data_seen:
                return None
            # Если data-чанк объявляет размер больше файла (недописанный файл),
            # считаем по фактическому остатку.
            if data_size <= 0 and file_size > 0:
                data_size = max(0, file_size - 44)
            if byte_rate <= 0 and channels and sample_rate and bits:
                byte_rate = channels * sample_rate * bits // 8
            duration = data_size / byte_rate if byte_rate else 0.0
            return WavInfo(
                duration=round(duration, 3),
                sample_rate=sample_rate,
                channels=channels,
                bits=bits,
                recorded_at=recorded_at,
            )
    except (OSError, struct.error, ValueError):
        return None


# Имена Tascam: DR_0001.WAV, TASCAM_0001.WAV, REC_0042.WAV,
# а также варианты с датой: 250115_143012.WAV, 2025-01-15_14-30-12.WAV.
_FILENAME_PATTERNS = (
    re.compile(
        r"(?P<y>\d{4})[-_]?(?P<m>\d{2})[-_]?(?P<d>\d{2})"
        r"[_\- T](?P<H>\d{2})[-_:]?(?P<M>\d{2})[-_:]?(?P<S>\d{2})"
    ),
    re.compile(
        r"(?<!\d)(?P<y>\d{2})(?P<m>\d{2})(?P<d>\d{2})"
        r"[_\-](?P<H>\d{2})(?P<M>\d{2})(?P<S>\d{2})(?!\d)"
    ),
    re.compile(r"(?<!\d)(?P<y>20\d{2})[-_]?(?P<m>\d{2})[-_]?(?P<d>\d{2})(?!\d)"),
)


def parse_filename_datetime(name: str) -> datetime | None:
    """Извлекает дату/время из имени файла, если они там есть."""
    stem = Path(name).stem
    for pattern in _FILENAME_PATTERNS:
        match = pattern.search(stem)
        if not match:
            continue
        parts = match.groupdict()
        year = int(parts["y"])
        if year < 100:
            year += 2000
        try:
            return datetime(
                year,
                int(parts["m"]),
                int(parts["d"]),
                int(parts.get("H") or 0),
                int(parts.get("M") or 0),
                int(parts.get("S") or 0),
            )
        except (TypeError, ValueError):
            continue
    return None
