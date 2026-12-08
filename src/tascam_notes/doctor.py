"""Диагностика окружения: doctor."""

from __future__ import annotations

import importlib.util
import json
import os
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from .audio import find_ffmpeg
from .config import AppConfig
from .db import Database
from .device import find_device, scan_media


@dataclass
class Check:
    name: str
    ok: bool
    detail: str = ""
    critical: bool = False
    warning: bool = False


def _writable(directory: Path) -> tuple[bool, str]:
    try:
        directory.mkdir(parents=True, exist_ok=True)
        probe = directory / ".tascam-write-test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return True, str(directory)
    except OSError as exc:
        return False, f"{directory}: {exc}"


def run_doctor(cfg: AppConfig | None, config_path: Path | None = None) -> list[Check]:
    checks: list[Check] = []

    major, minor = sys.version_info[:2]
    version_note = f"Python {major}.{minor}"
    if major == 3 and minor >= 13:
        version_note += " (для faster-whisper может понадобиться Python 3.11–3.12)"
    checks.append(
        Check("Python", (major, minor) >= (3, 10), version_note, critical=True)
    )

    if cfg is None:
        checks.append(
            Check(
                "Конфигурация",
                False,
                "не найдена — создайте config.toml (tascam-notes init-config)",
                critical=True,
            )
        )
        return checks

    checks.append(
        Check(
            "Конфигурация",
            True,
            str(config_path or cfg.config_path or "значения по умолчанию"),
        )
    )

    vault_ok, vault_detail = _writable(cfg.obsidian.vault)
    checks.append(Check("Obsidian vault", vault_ok, vault_detail, critical=True))

    archive_ok, archive_detail = _writable(cfg.archive.root)
    checks.append(Check("Архив", archive_ok, archive_detail, critical=True))

    try:
        Database(cfg.app.state_db)
        checks.append(Check("База состояния", True, str(cfg.app.state_db)))
    except Exception as exc:  # noqa: BLE001
        checks.append(Check("База состояния", False, str(exc), critical=True))

    ffmpeg = find_ffmpeg()
    checks.append(
        Check(
            "ffmpeg",
            bool(ffmpeg),
            ffmpeg or "не найден (нужен для MP3 и нарезки длинных файлов)",
            warning=True,
        )
    )

    device = find_device(cfg.device)
    if device:
        try:
            media = scan_media(device, cfg.device)
            detail = f"{device} — аудиофайлов: {len(media)}"
            checks.append(Check("Диктофон", True, detail))
        except OSError as exc:
            checks.append(Check("Диктофон", False, f"{device}: {exc}", warning=True))
    else:
        checks.append(
            Check(
                "Диктофон",
                False,
                "не найден. Подключите USB в режиме хранилища или задайте device.path",
                warning=True,
            )
        )

    backend = cfg.whisper.backend
    if backend == "faster-whisper":
        found = importlib.util.find_spec("faster_whisper") is not None
        checks.append(
            Check(
                "faster-whisper",
                found,
                "установлен" if found else "pip install faster-whisper",
                warning=True,
            )
        )
    elif backend == "openai-whisper":
        found = importlib.util.find_spec("whisper") is not None
        checks.append(
            Check(
                "openai-whisper",
                found,
                "установлен" if found else "pip install openai-whisper",
                warning=True,
            )
        )
    elif backend == "openai-api":
        requests_found = importlib.util.find_spec("requests") is not None
        key_found = bool(os.environ.get(cfg.cloud.api_key_env, "").strip())
        checks.append(
            Check(
                "requests",
                requests_found,
                "установлен" if requests_found else "pip install requests",
                warning=True,
            )
        )
        checks.append(
            Check(
                f"Ключ {cfg.cloud.api_key_env}",
                key_found,
                "задан" if key_found else "переменная окружения пуста",
                warning=True,
            )
        )
    elif backend == "demo":
        checks.append(
            Check("Демо-бэкенд", True, "расшифровка синтетическая, модель не нужна")
        )

    if cfg.llm.enabled:
        checks.append(_check_ollama(cfg))

    return checks


def _check_ollama(cfg: AppConfig) -> Check:
    """Проверяет, что Ollama запущена и нужная модель скачана."""
    if cfg.llm.backend == "none":
        return Check(
            "Локальная модель",
            False,
            "llm.enabled = true, но llm.backend = none",
            warning=True,
        )
    url = f"{cfg.llm.base_url.rstrip('/')}/api/tags"
    try:
        with urllib.request.urlopen(url, timeout=3) as response:
            data = json.loads(response.read().decode("utf-8", errors="replace"))
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
        return Check(
            "Ollama",
            False,
            f"нет ответа от {cfg.llm.base_url}: {exc}. Запустите `ollama serve`",
            warning=True,
        )
    names = {
        str(item.get("name", ""))
        for item in data.get("models", [])
        if isinstance(item, dict)
    }
    model = cfg.llm.model
    present = model in names or any(name.split(":")[0] == model for name in names)
    if not present:
        return Check(
            "Ollama",
            False,
            f"модель {model} не найдена. Выполните: ollama pull {model}",
            warning=True,
        )
    return Check("Ollama", True, f"{cfg.llm.base_url}, модель {model}")


def print_checks(checks: list[Check]) -> int:
    """Печатает отчёт и возвращает код выхода."""
    critical_failed = False
    for check in checks:
        if check.ok:
            mark = "[ OK ]"
        elif check.critical:
            mark = "[FAIL]"
            critical_failed = True
        else:
            mark = "[ !  ]"
        detail = f" — {check.detail}" if check.detail else ""
        print(f"{mark} {check.name}{detail}")
    return 1 if critical_failed else 0
