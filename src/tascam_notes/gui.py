"""Графический интерфейс tascam-notes на Tkinter (только стандартная библиотека)."""

from __future__ import annotations

import importlib.util
import os
import queue
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from . import __version__
from .automation import (
    TASK_SYNC,
    AutomationError,
    autostart_enabled,
    disable_autostart,
    disable_autosync,
    enable_autostart,
    enable_autosync,
    is_windows,
    task_status,
)
from .config import (
    AppConfig,
    ConfigError,
    detect_backend,
    find_config,
    load_config,
    save_config,
    user_config_path,
)
from .db import Database
from .device import find_device, read_metadata, scan_media
from .doctor import Check, run_doctor
from .paths import format_duration, human_size
from .pipeline import build_pending_notes, run_all, transcribe_pending
from .wifi import DEFAULT_HOST, DEFAULT_PORT, WifiError, list_wifi_files
from .wifi_sync import sync_over_wifi

BACKENDS = ("faster-whisper", "openai-whisper", "demo", "openai-api")
MODELS = ("tiny", "base", "small", "medium", "large-v3")
LANGUAGES = ("ru", "en", "auto")
ACTION_FULL = "Полный цикл: архив + расшифровка + заметки"
ACTION_SYNC = "Только синхронизация с архивом"


def _module_available(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def _check_text(check: Check) -> str:
    if check.ok:
        mark = "[ OK ]"
    elif check.critical:
        mark = "[FAIL]"
    else:
        mark = "[ !  ]"
    detail = f" — {check.detail}" if check.detail else ""
    return f"{mark} {check.name}{detail}"


def _format_size(size: int) -> str:
    return human_size(size)


class TascamNotesApp(tk.Tk):
    def __init__(self, config_path: Path | None = None) -> None:
        super().__init__()
        self.title(f"Tascam Notes {__version__}")
        self.geometry("1000x760")
        self.minsize(840, 620)

        self.queue: queue.Queue[tuple[str, str]] = queue.Queue()
        self.busy = False
        self.last_task_failed = False
        self.action_buttons: list[ttk.Button] = []
        self.startup_messages: list[str] = []

        self.config_path = config_path or find_config() or user_config_path()
        self.cfg = self._load_or_create()

        self._build_ui()
        self._fill_form()
        self._refresh_status_table()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(120, self._poll)

        for message in self.startup_messages:
            self._append(message)
        hint = self._backend_hint()
        if hint:
            self._append(hint)
        self._append("Готово к работе. Подключите диктофон и нажмите «Запустить всё».")

    def _backend_hint(self) -> str | None:
        backend = self.cfg.whisper.backend
        if backend == "openai-whisper" and not _module_available("whisper"):
            return (
                "Внимание: openai-whisper не установлен в этом Python. "
                "Установите: pip install openai-whisper, или выберите demo."
            )
        if backend == "faster-whisper" and not _module_available("faster_whisper"):
            return (
                "Внимание: faster-whisper не установлен в этом Python. "
                "Установите: pip install faster-whisper, или выберите demo."
            )
        if backend == "openai-api" and not _module_available("requests"):
            return "Внимание: для openai-api нужен пакет requests."
        return None

    # ------------------------------------------------------------------ config
    def _load_or_create(self) -> AppConfig:
        if self.config_path.is_file():
            try:
                cfg = load_config(self.config_path)
                self.startup_messages.append(f"Конфигурация: {self.config_path}")
                return cfg
            except ConfigError as exc:
                backup: Path | None = None
                try:
                    backup = self.config_path.with_name(
                        self.config_path.name + ".broken"
                    )
                    self.config_path.replace(backup)
                except OSError:
                    backup = None
                message = f"Не удалось прочитать конфиг ({exc}). Создан новый."
                if backup:
                    message += f" Старый сохранён: {backup}"
                self.startup_messages.append(message)
                cfg = AppConfig()
        else:
            cfg = AppConfig()
            backend, model = detect_backend()
            cfg.whisper.backend = backend
            cfg.whisper.model = model
            self.startup_messages.append(
                f"Создан новый конфиг: {self.config_path} (бэкенд {backend})."
            )
        cfg.config_path = self.config_path
        try:
            save_config(cfg, self.config_path)
        except (OSError, ConfigError) as exc:
            self.startup_messages.append(f"Не удалось сохранить конфиг: {exc}")
        return cfg

    def _apply_form(self) -> bool:
        archive = self.archive_var.get().strip()
        vault = self.vault_var.get().strip()
        if not archive or not vault:
            messagebox.showwarning(
                "Не хватает путей",
                "Укажите папку архива и папку Obsidian vault.",
            )
            return False
        backend = self.backend_var.get().strip()
        if backend not in BACKENDS:
            messagebox.showwarning("Бэкенд", f"Неизвестный бэкенд: {backend}")
            return False
        self.cfg.device.path = self.device_var.get().strip() or "auto"
        self.cfg.archive.root = Path(archive)
        self.cfg.obsidian.vault = Path(vault)
        self.cfg.whisper.backend = backend
        self.cfg.whisper.model = self.model_var.get().strip() or "small"
        self.cfg.whisper.language = self.language_var.get().strip() or "ru"
        prompt = self.prompt_var.get().strip()
        self.cfg.whisper.initial_prompt = prompt or None
        self.cfg.llm.enabled = bool(self.llm_var.get())
        try:
            save_config(self.cfg, self.config_path)
        except (OSError, ConfigError) as exc:
            messagebox.showerror("Сохранение", f"Не удалось сохранить конфиг:\n{exc}")
            return False
        self.config_label.config(text=str(self.config_path))
        return True

    def _save_clicked(self) -> None:
        if self._apply_form():
            self._append(f"Настройки сохранены: {self.config_path}")
            self.status_var.set("Настройки сохранены")

    # ---------------------------------------------------------------------- ui
    def _build_ui(self) -> None:
        style = ttk.Style(self)
        try:
            style.theme_use("vista")
        except tk.TclError:
            pass
        style.configure("Accent.TButton", font=("Segoe UI", 10, "bold"))

        header = ttk.Frame(self, padding=(12, 10, 12, 4))
        header.pack(fill="x")
        ttk.Label(header, text="Tascam Notes", font=("Segoe UI", 16, "bold")).pack(
            side="left"
        )
        ttk.Label(
            header,
            text="диктофон → архив → расшифровка → Obsidian",
            foreground="#555",
        ).pack(side="left", padx=(10, 0))

        notebook = ttk.Notebook(self)
        notebook.pack(fill="both", expand=True, padx=12, pady=4)
        self.notebook = notebook
        self._build_main_tab(notebook)
        self._build_wifi_tab(notebook)
        self._build_automation_tab(notebook)
        self._build_status_tab(notebook)
        notebook.bind("<<NotebookTabChanged>>", self._on_tab_changed)

        log_frame = ttk.LabelFrame(self, text="Журнал", padding=6)
        log_frame.pack(fill="both", expand=False, padx=12, pady=(4, 6))
        self.log = tk.Text(
            log_frame,
            height=12,
            wrap="word",
            state="disabled",
            background="#111418",
            foreground="#d7dde5",
            insertbackground="#d7dde5",
            font=("Consolas", 9),
        )
        scroll = ttk.Scrollbar(log_frame, command=self.log.yview)
        self.log.configure(yscrollcommand=scroll.set)
        self.log.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

        self.status_var = tk.StringVar(value="Готово")
        ttk.Label(
            self, textvariable=self.status_var, relief="sunken", anchor="w", padding=6
        ).pack(fill="x", side="bottom")

    def _build_main_tab(self, notebook: ttk.Notebook) -> None:
        tab = ttk.Frame(notebook, padding=10)
        notebook.add(tab, text="Запуск")

        paths = ttk.LabelFrame(tab, text="Пути", padding=8)
        paths.pack(fill="x")
        paths.columnconfigure(1, weight=1)

        ttk.Label(paths, text="Диктофон:").grid(row=0, column=0, sticky="w", pady=2)
        self.device_var = tk.StringVar()
        ttk.Entry(paths, textvariable=self.device_var).grid(
            row=0, column=1, sticky="ew", padx=4
        )
        ttk.Button(paths, text="Обзор…", command=self._browse_device).grid(
            row=0, column=2
        )
        ttk.Button(paths, text="Найти", command=self._detect_device).grid(
            row=0, column=3, padx=(4, 0)
        )

        ttk.Label(paths, text="Архив:").grid(row=1, column=0, sticky="w", pady=2)
        self.archive_var = tk.StringVar()
        ttk.Entry(paths, textvariable=self.archive_var).grid(
            row=1, column=1, sticky="ew", padx=4
        )
        ttk.Button(
            paths, text="Обзор…", command=lambda: self._browse_dir(self.archive_var)
        ).grid(row=1, column=2)

        ttk.Label(paths, text="Vault Obsidian:").grid(
            row=2, column=0, sticky="w", pady=2
        )
        self.vault_var = tk.StringVar()
        ttk.Entry(paths, textvariable=self.vault_var).grid(
            row=2, column=1, sticky="ew", padx=4
        )
        ttk.Button(
            paths, text="Обзор…", command=lambda: self._browse_dir(self.vault_var)
        ).grid(row=2, column=2)

        config_row = ttk.Frame(paths)
        config_row.grid(row=3, column=0, columnspan=4, sticky="ew", pady=(6, 0))
        ttk.Label(config_row, text="Конфиг:").pack(side="left")
        self.config_label = ttk.Label(
            config_row, text=str(self.config_path), foreground="#555"
        )
        self.config_label.pack(side="left", padx=(6, 10))
        ttk.Button(
            config_row, text="Открыть папку", command=self._open_config_folder
        ).pack(side="left")

        whisper = ttk.LabelFrame(tab, text="Расшифровка", padding=8)
        whisper.pack(fill="x", pady=(10, 0))
        ttk.Label(whisper, text="Бэкенд:").grid(row=0, column=0, sticky="w")
        self.backend_var = tk.StringVar()
        ttk.Combobox(
            whisper,
            textvariable=self.backend_var,
            values=BACKENDS,
            state="readonly",
            width=20,
        ).grid(row=0, column=1, sticky="w", padx=4)
        ttk.Label(whisper, text="Модель:").grid(
            row=0, column=2, sticky="w", padx=(16, 0)
        )
        self.model_var = tk.StringVar()
        ttk.Combobox(
            whisper, textvariable=self.model_var, values=MODELS, width=12
        ).grid(row=0, column=3, sticky="w", padx=4)
        ttk.Label(whisper, text="Язык:").grid(row=0, column=4, sticky="w", padx=(16, 0))
        self.language_var = tk.StringVar()
        ttk.Combobox(
            whisper, textvariable=self.language_var, values=LANGUAGES, width=8
        ).grid(row=0, column=5, sticky="w", padx=4)

        ttk.Label(whisper, text="Подсказка:").grid(
            row=1, column=0, sticky="w", pady=(6, 0)
        )
        self.prompt_var = tk.StringVar()
        ttk.Entry(whisper, textvariable=self.prompt_var).grid(
            row=1, column=1, columnspan=5, sticky="ew", padx=4, pady=(6, 0)
        )
        ttk.Label(
            whisper,
            text="Имена, термины, тема встречи — помогают точности. "
            "Модель tiny быстрая, small/medium точнее (медленнее).",
            foreground="#555",
        ).grid(row=2, column=0, columnspan=6, sticky="w", pady=(2, 0))

        self.llm_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            whisper,
            text="Обогащать заметки локальной моделью (Ollama)",
            variable=self.llm_var,
        ).grid(row=3, column=0, columnspan=6, sticky="w", pady=(6, 0))
        whisper.columnconfigure(5, weight=1)

        options = ttk.Frame(tab)
        options.pack(fill="x", pady=(8, 0))
        self.force_var = tk.BooleanVar(value=False)
        self.dry_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            options, text="Пересобрать заново", variable=self.force_var
        ).pack(side="left")
        ttk.Checkbutton(
            options, text="Только показать (dry-run)", variable=self.dry_var
        ).pack(side="left", padx=(12, 0))

        actions = ttk.Frame(tab)
        actions.pack(fill="x", pady=(10, 0))
        self._add_action(actions, "Сохранить настройки", self._save_clicked)
        self._add_action(actions, "Проверить окружение", self._doctor_clicked)
        self._add_action(actions, "Сканировать диктофон", self._scan_clicked)
        self._add_action(
            actions, "Запустить всё", self._run_clicked, style="Accent.TButton"
        )

    def _build_wifi_tab(self, notebook: ttk.Notebook) -> None:
        tab = ttk.Frame(notebook, padding=10)
        notebook.add(tab, text="Wi-Fi (эксперим.)")

        info = (
            "Включите на диктофоне Wi-Fi в режиме TO DEVICE и подключите компьютер "
            "к его сети. Пароль показан на экране. Передача только на чтение."
        )
        ttk.Label(tab, text=info, wraplength=900, foreground="#555").pack(
            anchor="w", pady=(0, 8)
        )

        row = ttk.Frame(tab)
        row.pack(fill="x")
        ttk.Label(row, text="Адрес:").pack(side="left")
        self.wifi_host_var = tk.StringVar(value=DEFAULT_HOST)
        ttk.Entry(row, textvariable=self.wifi_host_var, width=18).pack(
            side="left", padx=4
        )
        ttk.Label(row, text="Порт:").pack(side="left", padx=(12, 0))
        self.wifi_port_var = tk.StringVar(value=str(DEFAULT_PORT))
        ttk.Entry(row, textvariable=self.wifi_port_var, width=8).pack(
            side="left", padx=4
        )
        self.wifi_process_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            row,
            text="После скачивания сразу расшифровать",
            variable=self.wifi_process_var,
        ).pack(side="left", padx=(16, 0))

        actions = ttk.Frame(tab)
        actions.pack(fill="x", pady=(10, 0))
        self._add_action(actions, "Список файлов", self._wifi_scan_clicked)
        self._add_action(actions, "Скачать новое", self._wifi_sync_clicked)
        note = (
            "«Список файлов» ничего не меняет. «Скачать новое» забирает только "
            "неизвестные записи и складывает их в общий архив."
        )
        ttk.Label(tab, text=note, wraplength=900, foreground="#555").pack(
            anchor="w", pady=(8, 0)
        )

    def _build_automation_tab(self, notebook: ttk.Notebook) -> None:
        tab = ttk.Frame(notebook, padding=10)
        notebook.add(tab, text="Автозапуск и таймер")

        info = (
            "Задачи создаются в Планировщике Windows для текущего пользователя. "
            "Компьютер должен быть включён, диктофон — подключён по USB. "
            "Wi-Fi в фоне не используется: для него нужно вручную подключиться "
            "к сети диктофона."
        )
        ttk.Label(tab, text=info, wraplength=900, foreground="#555").pack(
            anchor="w", pady=(0, 10)
        )

        self.autostart_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            tab,
            text="Запускать Tascam Notes при входе в Windows",
            variable=self.autostart_var,
        ).pack(anchor="w", pady=2)

        self.autosync_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            tab,
            text="Автоматически обрабатывать новые записи",
            variable=self.autosync_var,
        ).pack(anchor="w", pady=(8, 2))

        row = ttk.Frame(tab)
        row.pack(fill="x", pady=(4, 0))
        ttk.Label(row, text="Каждые").pack(side="left")
        self.interval_var = tk.StringVar(value="15")
        spin = ttk.Spinbox(
            row, from_=1, to=1440, increment=5, width=6, textvariable=self.interval_var
        )
        spin.pack(side="left", padx=6)
        ttk.Label(row, text="минут").pack(side="left")

        ttk.Label(row, text="Действие:").pack(side="left", padx=(20, 0))
        self.action_var = tk.StringVar(value=ACTION_FULL)
        ttk.Combobox(
            row,
            textvariable=self.action_var,
            values=(ACTION_FULL, ACTION_SYNC),
            state="readonly",
            width=46,
        ).pack(side="left", padx=6)

        actions = ttk.Frame(tab)
        actions.pack(fill="x", pady=(12, 0))
        self._add_action(actions, "Применить", self._apply_automation_clicked)
        self._add_action(actions, "Обновить статус", self._refresh_auto_status)

        self.auto_status_var = tk.StringVar(value="Статус не проверен.")
        ttk.Label(
            tab, textvariable=self.auto_status_var, wraplength=900, foreground="#333"
        ).pack(anchor="w", pady=(12, 0))

    def _build_status_tab(self, notebook: ttk.Notebook) -> None:
        tab = ttk.Frame(notebook, padding=10)
        notebook.add(tab, text="Статус")

        actions = ttk.Frame(tab)
        actions.pack(fill="x", pady=(0, 8))
        self._add_action(actions, "Обновить", self._refresh_status_clicked)
        self._add_action(actions, "Открыть архив", self._open_archive)
        self._add_action(actions, "Открыть vault", self._open_vault)
        self._add_action(actions, "Открыть журнал", self._open_log)

        columns = ("id", "date", "file", "duration", "status", "error")
        self.status_table = ttk.Treeview(
            tab, columns=columns, show="headings", height=16
        )
        headings = {
            "id": "ID",
            "date": "Дата",
            "file": "Файл",
            "duration": "Длительность",
            "status": "Статус",
            "error": "Ошибка",
        }
        widths = {
            "id": 50,
            "date": 140,
            "file": 280,
            "duration": 100,
            "status": 110,
            "error": 260,
        }
        for key, text in headings.items():
            self.status_table.heading(key, text=text)
            self.status_table.column(key, width=widths[key], anchor="w")
        scroll = ttk.Scrollbar(tab, command=self.status_table.yview)
        self.status_table.configure(yscrollcommand=scroll.set)
        self.status_table.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

    def _add_action(
        self,
        parent: ttk.Frame,
        text: str,
        command,
        *,
        style: str | None = None,
    ) -> ttk.Button:
        button = ttk.Button(parent, text=text, command=command, style=style)
        button.pack(side="left", padx=(0, 6))
        self.action_buttons.append(button)
        return button

    def _fill_form(self) -> None:
        self.device_var.set(self.cfg.device.path)
        self.archive_var.set(str(self.cfg.archive.root))
        self.vault_var.set(str(self.cfg.obsidian.vault))
        self.backend_var.set(self.cfg.whisper.backend)
        self.model_var.set(self.cfg.whisper.model)
        self.language_var.set(self.cfg.whisper.language)
        self.prompt_var.set(self.cfg.whisper.initial_prompt or "")
        self.llm_var.set(self.cfg.llm.enabled)
        self.autostart_var.set(self.cfg.automation.autostart)
        self.autosync_var.set(self.cfg.automation.sync_enabled)
        self.interval_var.set(str(self.cfg.automation.interval_minutes))
        self.action_var.set("full" if self.cfg.automation.full_cycle else "sync")

    # ------------------------------------------------------------------ actions
    def _browse_device(self) -> None:
        path = filedialog.askdirectory(title="Корень диктофона")
        if path:
            self.device_var.set(path)

    def _browse_dir(self, variable: tk.StringVar) -> None:
        path = filedialog.askdirectory(initialdir=variable.get() or str(Path.home()))
        if path:
            variable.set(path)

    def _detect_device(self) -> None:
        device = find_device(self.cfg.device)
        if device:
            self.device_var.set(str(device))
            self._append(f"Найден диктофон: {device}")
            self.status_var.set(f"Диктофон: {device}")
        else:
            self._append("Диктофон не найден. Подключите USB или укажите путь вручную.")
            self.status_var.set("Диктофон не найден")

    def _open_config_folder(self) -> None:
        self._open_path(self.config_path.parent)

    def _open_archive(self) -> None:
        self._open_path(self.cfg.archive.root)

    def _open_vault(self) -> None:
        self._open_path(self.cfg.obsidian.vault)

    def _open_log(self) -> None:
        path = self.cfg.app.log_file
        if path.is_file():
            self._open_path(path)
        else:
            messagebox.showinfo("Журнал", f"Файл журнала ещё не создан:\n{path}")

    def _open_path(self, path: Path) -> None:
        try:
            if path.is_dir():
                path.mkdir(parents=True, exist_ok=True)
            if os.name == "nt":
                os.startfile(str(path))  # type: ignore[attr-defined]
            else:
                self._append(f"Откройте вручную: {path}")
        except OSError as exc:
            messagebox.showerror("Открытие", f"Не удалось открыть {path}:\n{exc}")

    def _doctor_clicked(self) -> None:
        if not self._apply_form():
            return
        cfg, path = self.cfg, self.config_path

        def worker(emit) -> None:
            for check in run_doctor(cfg, path):
                emit(_check_text(check))

        self._start("Проверка окружения", worker)

    def _scan_clicked(self) -> None:
        if not self._apply_form():
            return
        cfg = self.cfg

        def worker(emit) -> None:
            root = find_device(cfg.device)
            if not root:
                raise RuntimeError(
                    "Диктофон не найден. Подключите USB в режиме хранилища."
                )
            files = scan_media(root, cfg.device)
            emit(f"Устройство: {root}")
            emit(f"Аудиофайлов: {len(files)}")
            for item in files:
                _, recorded_at = read_metadata(item.path)
                date = recorded_at.strftime("%Y-%m-%d %H:%M") if recorded_at else "?"
                emit(f"  {item.relative}  {_format_size(item.size)}  {date}")
            if not files:
                emit("Файлы не найдены. Проверьте папки в настройках устройства.")

        self._start("Сканирование диктофона", worker)

    def _run_clicked(self) -> None:
        if not self._apply_form():
            return
        cfg = self.cfg
        force = self.force_var.get()
        dry_run = self.dry_var.get()

        def worker(emit) -> None:
            db = Database(cfg.app.state_db)
            sync_report, transcribe_report, notes_report = run_all(
                cfg,
                db,
                force=force,
                dry_run=dry_run,
                progress=emit,
            )
            emit(f"Синхронизация: {sync_report.summary()}")
            if not dry_run:
                emit(f"Расшифровка: {transcribe_report.summary()}")
                emit(f"Заметки: {notes_report.summary()}")
            errors = (
                list(sync_report.errors)
                + list(transcribe_report.errors)
                + list(notes_report.errors)
            )
            for source, error in errors:
                emit(f"ОШИБКА {source}: {error}")
            if errors:
                raise RuntimeError(f"завершено с ошибками: {len(errors)}")

        self._start("Обработка записей", worker)

    def _wifi_scan_clicked(self) -> None:
        host = self.wifi_host_var.get().strip() or DEFAULT_HOST
        try:
            port = int(self.wifi_port_var.get())
        except ValueError:
            messagebox.showwarning("Wi-Fi", "Порт должен быть числом")
            return

        def worker(emit) -> None:
            emit(f"Подключение к {host}:{port}…")
            files = list_wifi_files(host, port)
            emit(f"Файлов и папок: {len(files)}")
            for item in files:
                if item.is_dir:
                    emit(f"  [папка] {item.name}")
                    continue
                date = (
                    item.recorded_at.strftime("%Y-%m-%d %H:%M")
                    if item.recorded_at
                    else "?"
                )
                emit(
                    f"  {item.index:>3}  {item.name}  {_format_size(item.size)}  {date}"
                )

        self._start("Список файлов по Wi-Fi", worker)

    def _wifi_sync_clicked(self) -> None:
        if not self._apply_form():
            return
        cfg = self.cfg
        host = self.wifi_host_var.get().strip() or DEFAULT_HOST
        try:
            port = int(self.wifi_port_var.get())
        except ValueError:
            messagebox.showwarning("Wi-Fi", "Порт должен быть числом")
            return
        process = self.wifi_process_var.get()

        def worker(emit) -> None:
            db = Database(cfg.app.state_db)
            report = sync_over_wifi(cfg, db, host=host, port=port, progress=emit)
            emit(report.summary())
            errors = list(report.errors)
            if report.sync is not None:
                errors.extend(report.sync.errors)
            for source, error in errors:
                emit(f"ОШИБКА {source}: {error}")
            if errors:
                raise RuntimeError(f"завершено с ошибками: {len(errors)}")
            if process:
                transcribe_report = transcribe_pending(cfg, db, progress=emit)
                emit(f"Расшифровка: {transcribe_report.summary()}")
                notes_report = build_pending_notes(cfg, db, progress=emit)
                emit(f"Заметки: {notes_report.summary()}")
                for source, error in list(transcribe_report.errors) + list(
                    notes_report.errors
                ):
                    emit(f"ОШИБКА {source}: {error}")

        self._start("Загрузка по Wi-Fi", worker)

    def _apply_automation_clicked(self) -> None:
        if not is_windows():
            messagebox.showinfo(
                "Автоматизация",
                "Автозапуск и таймер доступны только в Windows.",
            )
            return
        if not self._apply_form():
            return
        try:
            interval = int(self.interval_var.get())
        except ValueError:
            messagebox.showwarning("Интервал", "Интервал должен быть числом минут.")
            return
        if not 1 <= interval <= 1440:
            messagebox.showwarning("Интервал", "Допустимо от 1 до 1440 минут.")
            return
        full_cycle = self.action_var.get() == ACTION_FULL
        config_path = self.cfg.config_path or self.config_path
        try:
            if self.autostart_var.get():
                enable_autostart(config_path)
            else:
                disable_autostart()
            if self.autosync_var.get():
                enable_autosync(interval, config_path, full_cycle=full_cycle)
            else:
                disable_autosync()
        except AutomationError as exc:
            messagebox.showerror("Планировщик Windows", str(exc))
            return
        self.cfg.automation.autostart = bool(self.autostart_var.get())
        self.cfg.automation.sync_enabled = bool(self.autosync_var.get())
        self.cfg.automation.interval_minutes = interval
        self.cfg.automation.full_cycle = full_cycle
        try:
            save_config(self.cfg, self.config_path)
        except (OSError, ConfigError) as exc:
            messagebox.showerror("Сохранение", f"Не удалось сохранить конфиг:\n{exc}")
            return
        self._append(
            "Автоматизация обновлена: "
            f"автозапуск {'вкл' if self.autostart_var.get() else 'выкл'}, "
            f"таймер {'каждые ' + str(interval) + ' мин' if self.autosync_var.get() else 'выкл'}."
        )
        self._refresh_auto_status()

    def _refresh_auto_status(self) -> None:
        if not is_windows():
            self.auto_status_var.set("Доступно только в Windows.")
            return
        try:
            gui_on = autostart_enabled()
            sync = task_status(TASK_SYNC)
        except AutomationError as exc:
            self.auto_status_var.set(str(exc))
            return
        gui_text = "включён (папка «Автозагрузка» Windows)" if gui_on else "выключен"
        sync_text = f"включена — {sync.describe()}" if sync else "выключена"
        self.auto_status_var.set(
            f"Автозапуск GUI: {gui_text}\nАвтосинхронизация: {sync_text}"
        )

    def _on_tab_changed(self, _event: object) -> None:
        try:
            current = self.notebook.tab(self.notebook.select(), "text")
        except tk.TclError:
            return
        if current == "Автозапуск и таймер":
            self.after(50, self._refresh_auto_status)

    def _refresh_status_clicked(self) -> None:
        self._refresh_status_table()
        self.status_var.set("Статус обновлён")

    def _refresh_status_table(self, *, update_status: bool = True) -> None:
        for row in self.status_table.get_children():
            self.status_table.delete(row)
        try:
            db = Database(self.cfg.app.state_db)
            records = db.list(limit=200)
        except Exception as exc:  # noqa: BLE001 - показываем проблему в таблице
            if update_status:
                self.status_var.set(f"База недоступна: {exc}")
            return
        for rec in records:
            date = (
                rec.recorded_at.strftime("%Y-%m-%d %H:%M") if rec.recorded_at else "?"
            )
            duration = format_duration(rec.duration) if rec.duration else "?"
            self.status_table.insert(
                "",
                "end",
                values=(
                    rec.id,
                    date,
                    rec.file_name,
                    duration,
                    rec.status,
                    rec.error or "",
                ),
            )
        if update_status:
            self.status_var.set(f"Записей в базе: {len(records)}")

    # ------------------------------------------------------------------- worker
    def _start(self, title: str, worker) -> None:
        if self.busy:
            return
        self.busy = True
        self.last_task_failed = False
        self._set_busy(True)
        self.status_var.set(f"{title}…")
        self._append(f"\n=== {title} ===")
        thread = threading.Thread(
            target=self._run_worker, args=(title, worker), daemon=True
        )
        thread.start()

    def _run_worker(self, title: str, worker) -> None:
        try:
            worker(self._emit)
        except WifiError as exc:
            self.queue.put(("error", f"{title}: Wi-Fi — {exc}"))
        except Exception as exc:  # noqa: BLE001 - показываем пользователю
            self.queue.put(("error", f"{title}: {type(exc).__name__}: {exc}"))
        finally:
            self.queue.put(("done", title))

    def _emit(self, message: str) -> None:
        self.queue.put(("log", str(message)))

    def _poll(self) -> None:
        try:
            while True:
                kind, payload = self.queue.get_nowait()
                if kind == "log":
                    self._append(payload)
                elif kind == "error":
                    self.last_task_failed = True
                    self._append(payload)
                    self.status_var.set(payload)
                elif kind == "done":
                    self.busy = False
                    self._set_busy(False)
                    if not self.last_task_failed:
                        self.status_var.set(f"Готово: {payload}")
                    self._refresh_status_table(update_status=False)
        except queue.Empty:
            pass
        self.after(120, self._poll)

    def _set_busy(self, busy: bool) -> None:
        for button in self.action_buttons:
            button.state(["disabled"] if busy else ["!disabled"])

    def _append(self, text: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", text.rstrip() + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def _on_close(self) -> None:
        if self.busy and not messagebox.askyesno(
            "Работа выполняется",
            "Обработка ещё идёт. Закрыть окно и прервать?",
        ):
            return
        self.destroy()


def run_gui(config_path: str | Path | None = None) -> int:
    """Открывает окно. Возвращает код выхода для CLI."""
    try:
        app = TascamNotesApp(Path(config_path) if config_path else None)
    except tk.TclError as exc:
        print(f"Не удалось открыть окно: {exc}", file=sys.stderr)
        return 2
    app.mainloop()
    return 0
