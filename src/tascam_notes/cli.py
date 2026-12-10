"""Командный интерфейс tascam-notes."""

from __future__ import annotations

import sys
from pathlib import Path

if __package__ in (None, ""):
    # Запуск файла напрямую из IDE/отладчика: подключаем src/ и вызываем CLI
    # как модуль пакета. Иначе относительные импорты ниже падают с ImportError.
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from tascam_notes.cli import main as _main

    raise SystemExit(_main())

import argparse
import json
import logging
from collections.abc import Sequence

from . import __version__
from .config import (
    AppConfig,
    ConfigError,
    detect_backend,
    load_config,
    save_config,
    user_config_path,
)
from .db import Database
from .device import find_device, read_metadata, scan_media
from .doctor import print_checks, run_doctor
from .logging_setup import setup_logging
from .models import STATUS_COPIED, STATUS_DUPLICATE, STATUS_NOTED, STATUS_TRANSCRIBED
from .paths import format_duration, human_size
from .pipeline import build_pending_notes, run_all, transcribe_pending
from .sync import DeviceNotFound, prune_device, sync
from .wifi import (
    DEFAULT_HOST,
    DEFAULT_PORT,
    WifiClient,
    WifiError,
    WifiFile,
    discover_devices,
    network_summary,
    resolve_host,
    router_hint,
)
from .wifi_sync import sync_over_wifi

log = logging.getLogger(__name__)


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure:
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                pass


def _progress(message: str) -> None:
    print(message, flush=True)


def _print_table(headers: Sequence[str], rows: Sequence[Sequence[str]]) -> None:
    if not rows:
        return
    widths = [len(str(h)) for h in headers]
    for row in rows:
        for index, cell in enumerate(row):
            widths[index] = max(widths[index], len(str(cell)))
    print("  ".join(str(h).ljust(widths[i]) for i, h in enumerate(headers)))
    print("  ".join("-" * width for width in widths))
    for row in rows:
        print("  ".join(str(cell).ljust(widths[i]) for i, cell in enumerate(row)))


def _build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("-c", "--config", metavar="PATH", help="путь к config.toml")
    common.add_argument("-v", "--verbose", action="store_true", help="подробные логи")
    shared = {"parents": [common]}

    parser = argparse.ArgumentParser(
        prog="tascam-notes",
        description="Tascam DR-22WL -> архив -> расшифровка -> заметка Obsidian",
        parents=[common],
    )
    parser.add_argument(
        "--version", action="version", version=f"tascam-notes {__version__}"
    )
    sub = parser.add_subparsers(dest="command", metavar="КОМАНДА")

    sub.add_parser("doctor", help="проверить окружение и пути", **shared)
    sub.add_parser("device", help="показать найденный диктофон", **shared)
    sub.add_parser("gui", help="открыть графический интерфейс", **shared)

    autostart = sub.add_parser(
        "autostart", help="запускать GUI при входе в Windows", **shared
    )
    autostart.add_argument(
        "action", nargs="?", choices=("on", "off", "status"), default="status"
    )

    autosync = sub.add_parser(
        "autosync", help="периодически обрабатывать новые записи", **shared
    )
    autosync.add_argument(
        "action", nargs="?", choices=("on", "off", "status"), default="status"
    )
    autosync.add_argument(
        "--interval", type=int, metavar="MIN", help="интервал в минутах (1–1440)"
    )
    autosync.add_argument(
        "--sync-only",
        action="store_true",
        help="только копировать в архив, без расшифровки",
    )

    init = sub.add_parser("init-config", help="создать стартовый config.toml", **shared)
    init.add_argument(
        "--path", metavar="PATH", help="куда записать (по умолчанию в %%APPDATA%%)"
    )
    init.add_argument(
        "--force", action="store_true", help="перезаписать существующий файл"
    )

    scan = sub.add_parser("scan", help="показать файлы на диктофоне", **shared)
    scan.add_argument(
        "--device", metavar="PATH", help="корень диктофона (например, D:\\)"
    )

    sync_cmd = sub.add_parser("sync", help="скопировать новые файлы в архив", **shared)
    sync_cmd.add_argument("--device", metavar="PATH", help="корень диктофона")
    sync_cmd.add_argument(
        "--force", action="store_true", help="перечитать и перекопировать"
    )
    sync_cmd.add_argument(
        "--dry-run", action="store_true", help="только показать, что будет сделано"
    )

    transcribe = sub.add_parser(
        "transcribe", help="расшифровать файлы из архива", **shared
    )
    transcribe.add_argument(
        "--force", action="store_true", help="пересчитать даже готовые"
    )
    transcribe.add_argument(
        "--file", metavar="NAME", help="только файлы, содержащие подстроку"
    )

    notes = sub.add_parser(
        "notes", help="собрать заметки из готовых расшифровок", **shared
    )
    notes.add_argument("--force", action="store_true", help="пересоздать заметки")
    notes.add_argument(
        "--file", metavar="NAME", help="только файлы, содержащие подстроку"
    )

    run = sub.add_parser("run", help="полный цикл: sync + transcribe + notes", **shared)
    run.add_argument("--force", action="store_true", help="пересобрать всё заново")
    run.add_argument(
        "--dry-run", action="store_true", help="только синхронизация, без записи"
    )
    run.add_argument("--file", metavar="NAME", help="обработать только выбранные файлы")
    run.add_argument("--device", metavar="PATH", help="корень диктофона")

    status = sub.add_parser("status", help="состояние базы", **shared)
    status.add_argument("--limit", type=int, default=20, help="сколько строк показать")

    prune = sub.add_parser(
        "prune-device", help="удалить с диктофона уже архивированные файлы", **shared
    )
    prune.add_argument(
        "--confirm", action="store_true", help="обязательное подтверждение"
    )
    prune.add_argument("--yes", action="store_true", help="не спрашивать подтверждение")
    prune.add_argument("--device", metavar="PATH", help="корень диктофона")

    wifi_scan = sub.add_parser(
        "wifi-scan", help="(экспериментально) список файлов по Wi-Fi", **shared
    )
    _add_wifi_args(wifi_scan, with_index=False)

    wifi_discover = sub.add_parser(
        "wifi-discover", help="найти диктофон в локальной сети", **shared
    )
    wifi_discover.add_argument(
        "--port",
        type=int,
        default=DEFAULT_PORT,
        help=f"порт (по умолчанию {DEFAULT_PORT})",
    )

    llm_models = sub.add_parser(
        "llm-models", help="показать модели Ollama для выжимки заметок", **shared
    )
    llm_models.add_argument(
        "--url", metavar="URL", help="адрес Ollama (по умолчанию из конфига)"
    )

    wifi_download = sub.add_parser(
        "wifi-download", help="(экспериментально) скачать файл по Wi-Fi", **shared
    )
    _add_wifi_args(wifi_download, with_index=True)

    wifi_sync = sub.add_parser(
        "wifi-sync",
        help="(экспериментально) скачать новое по Wi-Fi в архив",
        **shared,
    )
    _add_wifi_args(wifi_sync, with_index=False)
    wifi_sync.add_argument(
        "--dry-run", action="store_true", help="только показать, что будет скачано"
    )
    wifi_sync.add_argument(
        "--force", action="store_true", help="скачать заново даже известные файлы"
    )
    wifi_sync.add_argument(
        "--process",
        action="store_true",
        help="после скачивания сразу расшифровать и собрать заметки",
    )

    return parser


def _add_wifi_args(parser: argparse.ArgumentParser, *, with_index: bool) -> None:
    if with_index:
        parser.add_argument("index", type=int, help="индекс файла из wifi-scan")
        parser.add_argument("--out", metavar="PATH", help="куда сохранить")
    parser.add_argument(
        "--host",
        default=None,
        help=f"адрес диктофона или auto (по умолчанию {DEFAULT_HOST} / из конфига)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=None,
        help=f"порт (по умолчанию {DEFAULT_PORT} / из конфига)",
    )
    parser.add_argument(
        "--timeout", type=float, default=None, help="таймаут сокета, секунд"
    )


def _cmd_doctor(cfg: AppConfig | None, config_path: Path | None) -> int:
    return print_checks(run_doctor(cfg, config_path))


def _cmd_gui(config_arg: str | None) -> int:
    """Запускает GUI. Не требует готового конфига — создаёт его при первом старте."""
    try:
        from .gui import run_gui
    except ImportError as exc:  # обычно отсутствует Tkinter
        print(f"Графический интерфейс недоступен: {exc}", file=sys.stderr)
        return 2
    return run_gui(config_arg)


def _cmd_autostart(cfg: AppConfig, action: str) -> int:
    from .automation import (
        AutomationError,
        autostart_enabled,
        disable_autostart,
        enable_autostart,
    )

    try:
        if action == "on":
            enable_autostart(cfg.config_path or user_config_path())
            cfg.automation.autostart = True
            save_config(cfg)
        elif action == "off":
            disable_autostart()
            cfg.automation.autostart = False
            save_config(cfg)
    except AutomationError as exc:
        print(f"Автозапуск: {exc}", file=sys.stderr)
        return 2

    if autostart_enabled():
        print("Автозапуск включён (папка «Автозагрузка» Windows).")
    else:
        print("Автозапуск выключен.")
    return 0


def _cmd_autosync(cfg: AppConfig, args: argparse.Namespace) -> int:
    from .automation import (
        TASK_SYNC,
        AutomationError,
        disable_autosync,
        enable_autosync,
        task_status,
    )

    interval = args.interval or cfg.automation.interval_minutes
    try:
        if args.action == "on":
            enable_autosync(
                interval,
                cfg.config_path or user_config_path(),
                full_cycle=not args.sync_only,
            )
            cfg.automation.sync_enabled = True
            cfg.automation.interval_minutes = interval
            cfg.automation.full_cycle = not args.sync_only
            save_config(cfg)
        elif args.action == "off":
            disable_autosync()
            cfg.automation.sync_enabled = False
            save_config(cfg)
    except AutomationError as exc:
        print(f"Автосинхронизация: {exc}", file=sys.stderr)
        return 2

    status = task_status(TASK_SYNC)
    if status:
        print(
            f"Автосинхронизация включена (каждые {interval} мин): {status.describe()}"
        )
    else:
        print("Автосинхронизация выключена.")
    return 0


def _cmd_init_config(path: str | None, force: bool) -> int:
    target = Path(path) if path else user_config_path()
    if target.exists() and not force:
        print(
            f"Файл уже существует: {target}\nИспользуйте --force, чтобы перезаписать."
        )
        return 1
    target.parent.mkdir(parents=True, exist_ok=True)
    home = Path.home()
    backend, model = detect_backend()
    template = f"""# tascam-notes: стартовая конфигурация.
# Полный вариант параметров — config.example.toml в репозитории.

[device]
path = "auto"
folders = ["MUSIC", "REC", "RECORD", "$RECORD"]
extensions = [".wav", ".mp3"]

[archive]
root = {json.dumps(str(home / "TascamArchive"))}
layout = "%Y/%m"

[whisper]
backend = {json.dumps(backend)}   # demo, openai-whisper, faster-whisper, openai-api
model = {json.dumps(model)}
language = "ru"

[wifi]
host = "192.168.1.1"   # или "auto" — искать диктофон в сети
port = 8010
autodiscover = true

[llm]
# Локальная модель Ollama для заголовка, выжимки, тегов и папки-темы.
enabled = false
model = "qwen3:8b"
notes_prompt = ""
sort_by_topic = true

[obsidian]
vault = {json.dumps(str(home / "Obsidian"))}
folder = "Recordings"
default_tags = ["recording", "auto-transcribed"]

[app]
# state_db и log_file по умолчанию лежат в %LOCALAPPDATA%\\tascam-notes
"""
    target.write_text(template, encoding="utf-8")
    print(
        f"Создан {target}\nПроверьте пути к vault и архиву, затем: tascam-notes doctor"
    )
    return 0


def _load_db(cfg: AppConfig) -> Database:
    return Database(cfg.app.state_db)


def _cmd_device(cfg: AppConfig) -> int:
    root = find_device(cfg.device)
    if not root:
        print("Диктофон не найден.")
        return 1
    files = scan_media(root, cfg.device)
    print(f"Диктофон: {root}")
    print(f"Аудиофайлов: {len(files)}")
    return 0


def _cmd_scan(cfg: AppConfig, device_arg: str | None) -> int:
    root = Path(device_arg) if device_arg else find_device(cfg.device)
    if not root or not root.is_dir():
        print("Диктофон не найден. Укажите --device D:\\", file=sys.stderr)
        return 1
    files = scan_media(root, cfg.device)
    db = _load_db(cfg)
    rows = []
    for media in files:
        row = db.get_by_source(media.relative)
        _, recorded_at = read_metadata(media.path)
        status = "новый"
        if row and row.status in (STATUS_COPIED, STATUS_TRANSCRIBED, STATUS_NOTED):
            status = "в архиве"
        elif row and row.status == "duplicate":
            status = "дубликат"
        rows.append(
            [
                media.relative,
                human_size(media.size),
                recorded_at.strftime("%Y-%m-%d %H:%M") if recorded_at else "?",
                status,
            ]
        )
    print(f"Устройство: {root}")
    _print_table(["Файл", "Размер", "Дата", "Статус"], rows)
    if not files:
        print("Аудиофайлы не найдены. Проверьте папки в device.folders.")
    return 0


def _cmd_sync(cfg: AppConfig, args: argparse.Namespace) -> int:
    db = _load_db(cfg)
    root = Path(args.device) if args.device else None
    report = sync(
        cfg,
        db,
        root=root,
        force=args.force,
        dry_run=args.dry_run,
        progress=_progress,
    )
    print(report.summary())
    for source, error in report.errors:
        print(f"ОШИБКА {source}: {error}", file=sys.stderr)
    return 1 if report.errors else 0


def _cmd_transcribe(cfg: AppConfig, args: argparse.Namespace) -> int:
    db = _load_db(cfg)
    report = transcribe_pending(
        cfg, db, force=args.force, only=args.file, progress=_progress
    )
    print(report.summary())
    for source, error in report.errors:
        print(f"ОШИБКА {source}: {error}", file=sys.stderr)
    return 1 if report.errors else 0


def _cmd_notes(cfg: AppConfig, args: argparse.Namespace) -> int:
    db = _load_db(cfg)
    report = build_pending_notes(
        cfg, db, force=args.force, only=args.file, progress=_progress
    )
    print(report.summary())
    for source, error in report.errors:
        print(f"ОШИБКА {source}: {error}", file=sys.stderr)
    return 1 if report.errors else 0


def _cmd_run(cfg: AppConfig, args: argparse.Namespace) -> int:
    db = _load_db(cfg)
    sync_report, transcribe_report, notes_report = run_all(
        cfg,
        db,
        root=Path(args.device) if args.device else None,
        force=args.force,
        dry_run=args.dry_run,
        only=args.file,
        progress=_progress,
    )
    print(f"Синхронизация: {sync_report.summary()}")
    if not args.dry_run:
        print(f"Расшифровка: {transcribe_report.summary()}")
        print(f"Заметки: {notes_report.summary()}")
    errors = sync_report.errors + transcribe_report.errors + notes_report.errors
    for source, error in errors:
        print(f"ОШИБКА {source}: {error}", file=sys.stderr)
    return 1 if errors else 0


def _cmd_status(cfg: AppConfig, limit: int) -> int:
    db = _load_db(cfg)
    counts = db.counts()
    total = sum(counts.values())
    print(f"Всего записей: {total}")
    for status, count in sorted(counts.items()):
        print(f"  {status:<12} {count}")
    rows = []
    for rec in db.list(limit=limit):
        rows.append(
            [
                str(rec.id),
                rec.recorded_at.strftime("%Y-%m-%d %H:%M") if rec.recorded_at else "?",
                rec.file_name,
                format_duration(rec.duration) if rec.duration else "?",
                rec.status,
                (rec.error or "")[:60],
            ]
        )
    print()
    _print_table(["ID", "Дата", "Файл", "Длит.", "Статус", "Ошибка"], rows)
    return 0


def _cmd_prune(cfg: AppConfig, args: argparse.Namespace) -> int:
    if not args.confirm:
        print(
            "Удаление с диктофона отключено по умолчанию.\n"
            "Запустите: tascam-notes prune-device --confirm",
            file=sys.stderr,
        )
        return 2
    db = _load_db(cfg)
    candidates = [
        rec
        for rec in db.list()
        if rec.status
        in (STATUS_COPIED, STATUS_TRANSCRIBED, STATUS_NOTED, STATUS_DUPLICATE)
        and rec.archive_path
        and Path(rec.archive_path).is_file()
    ]
    if not candidates:
        print("Нет файлов, готовых к удалению с устройства.")
        return 0
    print(f"Будет удалено с диктофона: {len(candidates)} файл(ов).")
    print("Оригиналы уже лежат в архиве, SHA-256 будет сверен повторно.")
    if not args.yes:
        answer = input("Продолжить? [y/N] ").strip().lower()
        if answer not in ("y", "yes", "д", "да"):
            print("Отменено.")
            return 0
    deleted = prune_device(
        cfg,
        db,
        confirm=True,
        root=Path(args.device) if args.device else None,
        progress=_progress,
    )
    print(f"Удалено: {len(deleted)}")
    return 0


def _cmd_wifi_scan(args: argparse.Namespace) -> int:
    port = args.port or DEFAULT_PORT
    try:
        host = resolve_host(args.host, port, autodiscover=not args.host)
    except WifiError as exc:
        print(f"Wi-Fi: {exc}", file=sys.stderr)
        return 3
    try:
        with WifiClient(host, port, timeout=args.timeout or 15.0) as client:
            files = client.list_files()
    except WifiError as exc:
        print(f"Wi-Fi: {exc}", file=sys.stderr)
        return 3
    rows = []
    for item in files:
        if item.is_dir:
            continue
        rows.append(
            [
                str(item.index),
                item.name,
                human_size(item.size),
                item.recorded_at.strftime("%Y-%m-%d %H:%M")
                if item.recorded_at
                else "?",
            ]
        )
    print(f"Диктофон по Wi-Fi: {host}:{port}")
    _print_table(["#", "Файл", "Размер", "Дата"], rows)
    if not rows:
        print("Файлы не найдены (возможно, на диктофоне нет записей).")
    return 0


def _cmd_wifi_discover(args: argparse.Namespace) -> int:
    print(f"Сеть: {network_summary()}")
    print("Ищу диктофон в локальной сети…")
    try:
        hosts = discover_devices(port=args.port)
    except WifiError as exc:
        print(f"Поиск: {exc}", file=sys.stderr)
        return 3
    if not hosts:
        print(
            "Диктофон не найден. Подключите ПК к Wi-Fi диктофона "
            "(режим TO DEVICE, SSID вида DR-22WL…) или укажите адрес вручную."
            + router_hint(),
            file=sys.stderr,
        )
        return 3
    print("Найдено:")
    for host in hosts:
        print(f"  {host}:{args.port}")
    return 0


def _cmd_wifi_download(args: argparse.Namespace) -> int:
    port = args.port or DEFAULT_PORT
    try:
        host = resolve_host(args.host, port, autodiscover=not args.host)
    except WifiError as exc:
        print(f"Wi-Fi: {exc}", file=sys.stderr)
        return 3
    try:
        with WifiClient(host, port, timeout=args.timeout or 15.0) as client:
            files = client.list_files()
            selected: WifiFile | None = next(
                (item for item in files if item.index == args.index), None
            )
            if selected is None:
                print(f"Файл с индексом {args.index} не найден.", file=sys.stderr)
                return 2
            if args.out:
                destination = Path(args.out)
                if destination.is_dir():
                    destination = destination / selected.name
            else:
                destination = Path(selected.name)
            print(
                f"Скачивание {selected.name} ({human_size(selected.size)}) "
                f"-> {destination}"
            )
            client.download(selected, destination)
    except WifiError as exc:
        print(f"Wi-Fi: {exc}", file=sys.stderr)
        return 3
    print(f"Готово: {destination}")
    return 0


def _cmd_wifi_sync(cfg: AppConfig, args: argparse.Namespace) -> int:
    db = _load_db(cfg)
    port = args.port or cfg.wifi.port
    autodiscover = cfg.wifi.autodiscover and not args.host
    try:
        host = resolve_host(args.host or cfg.wifi.host, port, autodiscover=autodiscover)
    except WifiError as exc:
        print(f"Wi-Fi: {exc}", file=sys.stderr)
        return 3
    if autodiscover or cfg.wifi.host.strip().lower() in ("auto", ""):
        cfg.wifi.host = host
        try:
            save_config(cfg)
            print(f"Адрес диктофона сохранён в конфиг: {host}")
        except OSError as exc:
            print(f"Не удалось сохранить адрес: {exc}", file=sys.stderr)
    try:
        report = sync_over_wifi(
            cfg,
            db,
            host=host,
            port=port,
            timeout=args.timeout or cfg.wifi.timeout,
            force=args.force,
            dry_run=args.dry_run,
            progress=_progress,
        )
    except WifiError as exc:
        print(f"Wi-Fi: {exc}", file=sys.stderr)
        return 3
    print(report.summary())
    errors = list(report.errors)
    if report.sync is not None:
        errors.extend(report.sync.errors)
    for source, error in errors:
        print(f"ОШИБКА {source}: {error}", file=sys.stderr)
    if args.dry_run:
        if report.pending:
            print(f"Будет скачано: {len(report.pending)}")
        return 1 if errors else 0
    if errors:
        return 1
    if args.process:
        transcribe_report = transcribe_pending(cfg, db, progress=_progress)
        print(f"Расшифровка: {transcribe_report.summary()}")
        notes_report = build_pending_notes(cfg, db, progress=_progress)
        print(f"Заметки: {notes_report.summary()}")
        errors = list(transcribe_report.errors) + list(notes_report.errors)
        for source, error in errors:
            print(f"ОШИБКА {source}: {error}", file=sys.stderr)
        return 1 if errors else 0
    return 0


def _cmd_llm_models(cfg: AppConfig, args: argparse.Namespace) -> int:
    from .llm import LlmError, list_models

    base_url = args.url or cfg.llm.base_url
    try:
        models = list_models(base_url)
    except LlmError as exc:
        print(f"Ollama: {exc}", file=sys.stderr)
        return 2
    if not models:
        print(
            "Ollama не вернула ни одной модели. Скачайте модель, например:\n"
            "  ollama pull qwen3:8b"
        )
        return 0
    print(f"Модели Ollama ({base_url}):")
    for name in models:
        mark = " *" if name == cfg.llm.model else ""
        print(f"  {name}{mark}")
    print("\n* — выбрана в конфиге. Сменить: llm.model в config.toml или в GUI.")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    _configure_stdio()
    parser = _build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    if not args.command:
        parser.print_help()
        return 0

    if args.command == "init-config":
        return _cmd_init_config(args.path, args.force)
    if args.command == "gui":
        return _cmd_gui(args.config)
    if args.command == "wifi-scan":
        return _cmd_wifi_scan(args)
    if args.command == "wifi-discover":
        return _cmd_wifi_discover(args)
    if args.command == "wifi-download":
        return _cmd_wifi_download(args)

    cfg: AppConfig | None = None
    try:
        cfg = load_config(args.config)
    except ConfigError as exc:
        if args.command == "doctor":
            print(f"[FAIL] Конфигурация — {exc}")
            return 1
        print(f"Ошибка конфигурации: {exc}", file=sys.stderr)
        return 2

    setup_logging(cfg, verbose=args.verbose)
    log.debug("Конфиг: %s", cfg.config_path)

    try:
        if args.command == "doctor":
            return _cmd_doctor(cfg, cfg.config_path)
        if args.command == "autostart":
            return _cmd_autostart(cfg, args.action)
        if args.command == "autosync":
            return _cmd_autosync(cfg, args)
        if args.command == "llm-models":
            return _cmd_llm_models(cfg, args)
        if args.command == "device":
            return _cmd_device(cfg)
        if args.command == "scan":
            return _cmd_scan(cfg, args.device)
        if args.command == "sync":
            return _cmd_sync(cfg, args)
        if args.command == "transcribe":
            return _cmd_transcribe(cfg, args)
        if args.command == "notes":
            return _cmd_notes(cfg, args)
        if args.command == "run":
            return _cmd_run(cfg, args)
        if args.command == "status":
            return _cmd_status(cfg, args.limit)
        if args.command == "prune-device":
            return _cmd_prune(cfg, args)
        if args.command == "wifi-sync":
            return _cmd_wifi_sync(cfg, args)
    except DeviceNotFound as exc:
        print(str(exc), file=sys.stderr)
        return 3
    except KeyboardInterrupt:
        print("\nПрервано.", file=sys.stderr)
        return 130
    except (ConfigError, RuntimeError) as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 2

    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
