"""Конфигурация приложения: dataclass-схема + загрузка TOML."""

from __future__ import annotations

import dataclasses
import importlib.util
import json
import os
import tomllib
import types
import typing
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, get_args, get_origin

BACKENDS = ("faster-whisper", "openai-whisper", "openai-api", "demo", "yandex")


class ConfigError(Exception):
    """Ошибка конфигурации с понятным человеку текстом."""


def _expand(value: str) -> Path:
    return Path(os.path.expandvars(os.path.expanduser(value)))


def _default_data_dir() -> Path:
    local = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_DATA_HOME")
    if local:
        return Path(local) / "tascam-notes"
    return Path.home() / ".local" / "share" / "tascam-notes"


@dataclass
class DeviceConfig:
    path: str = "auto"
    folders: list[str] = field(
        default_factory=lambda: ["MUSIC", "REC", "RECORD", "$RECORD"]
    )
    extensions: list[str] = field(default_factory=lambda: [".wav", ".mp3"])
    ignore_smaller_than: int = 1024
    label_hint: str = "DR-22WL"


@dataclass
class WifiConfig:
    """Адрес диктофона по Wi-Fi (режим TO DEVICE)."""

    host: str = "192.168.1.1"
    port: int = 8010
    timeout: float = 15.0
    autodiscover: bool = True


@dataclass
class ArchiveConfig:
    root: Path = field(default_factory=lambda: Path.home() / "TascamArchive")
    layout: str = "%Y/%m"
    verify: bool = True


@dataclass
class WhisperConfig:
    backend: str = "faster-whisper"
    model: str = "small"
    language: str = "ru"
    device: str = "auto"
    compute_type: str = "int8"
    beam_size: int = 5
    vad: bool = True
    initial_prompt: str | None = None
    diarization: bool = False


@dataclass
class CloudConfig:
    provider: str = "openai"
    api_key_env: str = "OPENAI_API_KEY"
    model: str = "whisper-1"
    base_url: str = "https://api.openai.com/v1"
    max_upload_mb: int = 24
    chunk_seconds: int = 600
    timeout: int = 600


@dataclass
class LlmConfig:
    """Локальное обогащение заметок (Ollama). По умолчанию выключено."""

    enabled: bool = False
    backend: str = "ollama"
    base_url: str = "http://127.0.0.1:11434"
    model: str = "qwen3.6:35b-a3b"
    timeout: float = 120.0
    max_transcript_chars: int = 12000
    add_summary: bool = True
    add_tags: bool = True
    add_title: bool = True
    # Пожелания к оформлению заметки (передаются модели как инструкция).
    notes_prompt: str | None = None
    # Раскладывать заметки по папкам-темам, которые предлагает модель.
    sort_by_topic: bool = True


@dataclass
class ObsidianConfig:
    vault: Path = field(default_factory=lambda: Path.home() / "Obsidian")
    folder: str = "Recordings"
    filename_template: str = "{{date}} {{time}} - {{title}}"
    default_tags: list[str] = field(
        default_factory=lambda: ["recording", "auto-transcribed"]
    )
    tag_rules: dict[str, list[str]] = field(default_factory=dict)
    embed_audio: bool = False
    audio_link_prefix: str = ""
    include_summary: bool = True
    timestamps_table: bool = False
    link_same_day: bool = True


@dataclass
class AppSettings:
    state_db: Path = field(default_factory=lambda: _default_data_dir() / "state.db")
    log_level: str = "INFO"
    log_file: Path = field(
        default_factory=lambda: _default_data_dir() / "logs" / "app.log"
    )
    theme: str = "light"
    close_to_tray: bool = True


@dataclass
class AutomationConfig:
    """Автозапуск и периодическая обработка (Планировщик Windows)."""

    autostart: bool = False
    sync_enabled: bool = False
    interval_minutes: int = 15
    full_cycle: bool = True


@dataclass
class AppConfig:
    device: DeviceConfig = field(default_factory=DeviceConfig)
    wifi: WifiConfig = field(default_factory=WifiConfig)
    archive: ArchiveConfig = field(default_factory=ArchiveConfig)
    whisper: WhisperConfig = field(default_factory=WhisperConfig)
    cloud: CloudConfig = field(default_factory=CloudConfig)
    llm: LlmConfig = field(default_factory=LlmConfig)
    obsidian: ObsidianConfig = field(default_factory=ObsidianConfig)
    automation: AutomationConfig = field(default_factory=AutomationConfig)
    app: AppSettings = field(default_factory=AppSettings)
    config_path: Path | None = field(default=None, init=False, compare=False)


def _coerce(value: Any, tp: Any, ctx: str) -> Any:
    if tp is Any:
        return value

    origin = get_origin(tp)
    if origin in (types.UnionType, typing.Union):
        options = [a for a in get_args(tp) if a is not type(None)]
        if value is None:
            return None
        return _coerce(value, options[0], ctx) if options else value

    if origin is list:
        item_type = get_args(tp)[0] if get_args(tp) else Any
        if not isinstance(value, list):
            raise ConfigError(
                f"[{ctx}] ожидался массив, получено {type(value).__name__}"
            )
        return [_coerce(item, item_type, ctx) for item in value]

    if origin is dict:
        key_type, value_type = (get_args(tp) + (Any, Any))[:2]
        if not isinstance(value, dict):
            raise ConfigError(
                f"[{ctx}] ожидалась таблица, получено {type(value).__name__}"
            )
        result = {}
        for key, item in value.items():
            key_coerced = _coerce(key, key_type, ctx) if key_type is not Any else key
            result[str(key_coerced)] = _coerce(item, value_type, ctx)
        return result

    if tp is Path:
        if not isinstance(value, str):
            raise ConfigError(f"[{ctx}] ожидалась строка с путём")
        return _expand(value)
    if tp is bool:
        if not isinstance(value, bool):
            raise ConfigError(f"[{ctx}] ожидалось true/false")
        return value
    if tp is int:
        if isinstance(value, bool) or not isinstance(value, int):
            raise ConfigError(f"[{ctx}] ожидалось целое число")
        return value
    if tp is float:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ConfigError(f"[{ctx}] ожидалось число")
        return float(value)
    if tp is str:
        if not isinstance(value, str):
            raise ConfigError(f"[{ctx}] ожидалась строка")
        return value
    if dataclasses.is_dataclass(tp):
        return _build(tp, value, ctx)
    return value


def _build(cls: type, data: Any, ctx: str) -> Any:
    if not isinstance(data, dict):
        raise ConfigError(f"[{ctx}] ожидалась секция TOML")
    hints = typing.get_type_hints(cls)
    known = {f.name for f in dataclasses.fields(cls) if f.init}
    unknown = set(data) - known
    if unknown:
        names = ", ".join(sorted(unknown))
        raise ConfigError(f"Неизвестные параметры в [{ctx}]: {names}")
    kwargs: dict[str, Any] = {}
    for f in dataclasses.fields(cls):
        if not f.init or f.name not in data:
            continue
        kwargs[f.name] = _coerce(data[f.name], hints[f.name], f"{ctx}.{f.name}")
    return cls(**kwargs)


def _normalize_extensions(items: list[str]) -> list[str]:
    return [ext.lower() if ext.startswith(".") else f".{ext.lower()}" for ext in items]


def config_from_dict(data: dict[str, Any]) -> AppConfig:
    """Собирает конфиг из словаря (используется и в тестах)."""
    cfg: AppConfig = _build(AppConfig, data, "config")
    validate(cfg)
    return cfg


def load_config(path: Path | str | None = None) -> AppConfig:
    """Читает TOML-конфиг и проверяет значения."""
    config_path = Path(path) if path else find_config()
    if not config_path:
        raise ConfigError(
            "Конфигурация не найдена. Запустите графический интерфейс "
            "`tascam-notes gui` (он создаст настройки) или "
            "`tascam-notes init-config`, либо укажите путь через --config."
        )
    if not config_path.exists():
        raise ConfigError(f"Файл конфигурации не найден: {config_path}")
    try:
        raw = tomllib.loads(config_path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"Ошибка синтаксиса TOML в {config_path}: {exc}") from exc
    cfg = config_from_dict(raw)
    cfg.config_path = config_path.resolve()
    return cfg


def _toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, Path):
        value = str(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, list):
        return "[" + ", ".join(_toml_value(item) for item in value) + "]"
    if isinstance(value, dict):
        items = ", ".join(
            f"{_toml_value(str(key))} = {_toml_value(item)}"
            for key, item in value.items()
        )
        return "{ " + items + " }"
    raise TypeError(f"Не умею сохранять значение типа {type(value).__name__}")


def dump_config(cfg: AppConfig) -> str:
    """Сериализует конфиг обратно в TOML (для GUI и автосохранения)."""
    lines = [
        "# tascam-notes: конфигурация.",
        "# Файл можно править вручную; GUI перезаписывает только известные поля.",
        "",
    ]
    for section in (
        "device",
        "wifi",
        "archive",
        "whisper",
        "cloud",
        "llm",
        "obsidian",
        "automation",
        "app",
    ):
        obj = getattr(cfg, section)
        lines.append(f"[{section}]")
        for item in dataclasses.fields(obj):
            if not item.init:
                continue
            value = getattr(obj, item.name)
            if value is None:
                continue
            lines.append(f"{item.name} = {_toml_value(value)}")
        lines.append("")
    return "\n".join(lines)


def save_config(cfg: AppConfig, path: Path | str | None = None) -> Path:
    """Атомарно записывает конфиг и возвращает путь к файлу."""
    target = Path(path) if path else cfg.config_path or user_config_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    validate(cfg)
    temporary = target.with_name(target.name + ".tmp")
    temporary.write_text(dump_config(cfg), encoding="utf-8")
    os.replace(temporary, target)
    cfg.config_path = target.resolve()
    return target


def detect_backend() -> tuple[str, str]:
    """Выбирает локальный бэкенд по установленным пакетам: (бэкенд, модель)."""
    if importlib.util.find_spec("whisper") is not None:
        return "openai-whisper", "tiny"
    if importlib.util.find_spec("faster_whisper") is not None:
        return "faster-whisper", "small"
    return "demo", "small"


def find_config() -> Path | None:
    """Ищет конфиг в стандартных местах."""
    env_path = os.environ.get("TASCAM_NOTES_CONFIG")
    candidates = []
    if env_path:
        candidates.append(Path(env_path))
    candidates.append(Path.cwd() / "config.toml")
    appdata = os.environ.get("APPDATA")
    if appdata:
        candidates.append(Path(appdata) / "tascam-notes" / "config.toml")
    candidates.append(_default_data_dir() / "config.toml")
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def user_config_path() -> Path:
    """Куда класть конфиг по умолчанию (для init-config)."""
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata) / "tascam-notes" / "config.toml"
    return _default_data_dir() / "config.toml"


def validate(cfg: AppConfig) -> None:
    backend = cfg.whisper.backend.strip().lower()
    if backend not in BACKENDS:
        raise ConfigError(
            f"whisper.backend = {cfg.whisper.backend!r}; "
            f"допустимо: {', '.join(BACKENDS)}"
        )
    if cfg.whisper.beam_size < 1:
        raise ConfigError("whisper.beam_size должен быть >= 1")
    if not cfg.archive.layout:
        raise ConfigError("archive.layout не может быть пустым")
    try:
        datetime(2026, 1, 15).strftime(cfg.archive.layout)
    except ValueError as exc:
        raise ConfigError(f"archive.layout: неверный strftime-шаблон ({exc})") from exc
    if not cfg.obsidian.filename_template.strip():
        raise ConfigError("obsidian.filename_template не может быть пустым")
    if cfg.device.ignore_smaller_than < 0:
        raise ConfigError("device.ignore_smaller_than должен быть >= 0")
    if not cfg.device.extensions:
        raise ConfigError("device.extensions не может быть пустым")
    if not cfg.wifi.host.strip():
        raise ConfigError("wifi.host не может быть пустым (укажите адрес или auto)")
    if not 1 <= cfg.wifi.port <= 65535:
        raise ConfigError("wifi.port должен быть от 1 до 65535")
    if cfg.wifi.timeout <= 0:
        raise ConfigError("wifi.timeout должен быть > 0")
    cfg.device.extensions = _normalize_extensions(cfg.device.extensions)
    cfg.whisper.backend = backend
    if cfg.llm.backend not in ("ollama", "none"):
        raise ConfigError(f"llm.backend = {cfg.llm.backend!r}; допустимо: ollama, none")
    if cfg.llm.max_transcript_chars < 1000:
        raise ConfigError("llm.max_transcript_chars должен быть >= 1000")
    if cfg.llm.timeout <= 0:
        raise ConfigError("llm.timeout должен быть > 0")
    if not 1 <= cfg.automation.interval_minutes <= 1440:
        raise ConfigError("automation.interval_minutes должен быть от 1 до 1440")
    if cfg.app.theme not in ("light", "dark"):
        raise ConfigError(f"app.theme = {cfg.app.theme!r}; допустимо: light, dark")
    # "auto" -> None на уровне транскрипции, но конфиг оставляем читаемым.
    if cfg.whisper.language and cfg.whisper.language.strip().lower() in ("auto", ""):
        cfg.whisper.language = "auto"
