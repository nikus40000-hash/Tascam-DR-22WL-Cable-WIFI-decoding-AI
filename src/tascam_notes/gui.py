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
from .wifi import (
    DEFAULT_HOST,
    DEFAULT_PORT,
    WifiError,
    discover_devices,
    list_wifi_files,
    network_summary,
    router_hint,
)
from .wifi_sync import sync_over_wifi

BACKENDS = ("faster-whisper", "openai-whisper", "demo", "openai-api")
MODELS = ("tiny", "base", "small", "medium", "large-v3")
LANGUAGES = ("ru", "en", "auto")
ACTION_FULL = "Полный цикл: архив + расшифровка + заметки"
ACTION_SYNC = "Только синхронизация с архивом"

# Современные палитры (clam-тема Tkinter): светлая и тёмная.
LIGHT: dict[str, str] = {
    "app_bg": "#eef1f6",
    "card_bg": "#ffffff",
    "text": "#0f172a",
    "muted": "#64748b",
    "accent": "#2563eb",
    "accent_active": "#1d4ed8",
    "accent_disabled": "#93c5fd",
    "border": "#d8dee9",
    "log_bg": "#0f172a",
    "log_fg": "#d7dde5",
    "field_bg": "#ffffff",
    "field_fg": "#0f172a",
    "button_hover": "#f1f5f9",
    "disabled_bg": "#e2e8f0",
    "disabled_fg": "#94a3b8",
    "tab_bg": "#e2e8f0",
    "heading_bg": "#f1f5f9",
    "select_bg": "#dbeafe",
    "header_fg": "#ffffff",
    "header_sub": "#dbeafe",
    "badge_bg": "#1e40af",
}

DARK: dict[str, str] = {
    "app_bg": "#0b1220",
    "card_bg": "#162033",
    "text": "#e6edf7",
    "muted": "#94a3b8",
    "accent": "#3b82f6",
    "accent_active": "#2563eb",
    "accent_disabled": "#1e3a5f",
    "border": "#2b3a52",
    "log_bg": "#050a14",
    "log_fg": "#c9d6e8",
    "field_bg": "#0f1a2b",
    "field_fg": "#e6edf7",
    "button_hover": "#1e2d45",
    "disabled_bg": "#1a2436",
    "disabled_fg": "#64748b",
    "tab_bg": "#162033",
    "heading_bg": "#1c2942",
    "select_bg": "#1e3a62",
    "header_fg": "#ffffff",
    "header_sub": "#c7d2fe",
    "badge_bg": "#1e3a8a",
}

PALETTES = {"light": LIGHT, "dark": DARK}


def _module_available(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def asset_path(name: str) -> Path:
    """Путь к ресурсу и в исходниках, и внутри собранного PyInstaller exe."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2]))
    return base / "assets" / name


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


def _enable_high_dpi() -> None:
    """Чёткий интерфейс на экранах с масштабом 125–200 %."""
    if os.name != "nt":
        return
    try:
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:  # noqa: BLE001, S110 - на старых Windows просто пропускаем
        pass


class TascamNotesApp(tk.Tk):
    def __init__(self, config_path: Path | None = None) -> None:
        super().__init__()
        self.title(f"Tascam Notes {__version__}")
        self.geometry("1120x840")
        self.minsize(960, 700)

        self.queue: queue.Queue[tuple[str, object]] = queue.Queue()
        self.busy = False
        self.last_task_failed = False
        self.action_buttons: list[ttk.Button] = []
        self.startup_messages: list[str] = []
        self.tray_icon = None
        self._tray_notified = False
        self._closing = False

        self.config_path = config_path or find_config() or user_config_path()
        self.cfg = self._load_or_create()
        self.theme = self.cfg.app.theme if self.cfg.app.theme in PALETTES else "light"
        self.colors = PALETTES[self.theme]
        self.configure(bg=self.colors["app_bg"])

        self._build_ui()
        self._fill_form()
        self._refresh_status_table()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(120, self._poll)
        self._apply_titlebar()
        self._apply_icon()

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
        self.cfg.llm.model = self.llm_model_var.get().strip() or self.cfg.llm.model
        self.cfg.llm.base_url = (
            self.llm_url_var.get().strip() or "http://127.0.0.1:11434"
        )
        self.cfg.llm.notes_prompt = self.notes_prompt_var.get().strip() or None
        self.cfg.llm.sort_by_topic = bool(self.sort_topic_var.get())
        try:
            self.cfg.wifi.port = int(self.wifi_port_var.get())
        except ValueError:
            messagebox.showwarning("Wi-Fi", "Порт должен быть числом.")
            return False
        self.cfg.wifi.host = self.wifi_host_var.get().strip() or DEFAULT_HOST
        self.cfg.wifi.autodiscover = bool(self.wifi_auto_var.get())
        self.cfg.app.close_to_tray = bool(self.close_to_tray_var.get())
        self.cfg.app.theme = self.theme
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
    def _configure_style(self) -> None:
        c = self.colors
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure(
            ".", background=c["app_bg"], foreground=c["text"], font=("Segoe UI", 10)
        )
        style.configure("TFrame", background=c["app_bg"])
        style.configure(
            "TLabelframe",
            background=c["app_bg"],
            bordercolor=c["border"],
            relief="solid",
            borderwidth=1,
            padding=10,
        )
        style.configure(
            "TLabelframe.Label",
            background=c["app_bg"],
            foreground=c["accent"],
            font=("Segoe UI", 10, "bold"),
        )
        style.configure("TLabel", background=c["app_bg"], foreground=c["text"])
        style.configure("Muted.TLabel", background=c["app_bg"], foreground=c["muted"])
        style.configure(
            "TButton",
            padding=(12, 6),
            background=c["card_bg"],
            foreground=c["text"],
            bordercolor=c["border"],
            relief="flat",
            focusthickness=0,
        )
        style.map(
            "TButton",
            background=[
                ("active", c["button_hover"]),
                ("disabled", c["disabled_bg"]),
            ],
            foreground=[("disabled", c["disabled_fg"])],
        )
        style.configure(
            "Accent.TButton",
            background=c["accent"],
            foreground="white",
            bordercolor=c["accent"],
            padding=(16, 8),
            font=("Segoe UI", 10, "bold"),
        )
        style.map(
            "Accent.TButton",
            background=[
                ("active", c["accent_active"]),
                ("disabled", c["accent_disabled"]),
            ],
            foreground=[("disabled", "#eff6ff")],
        )
        style.configure(
            "TNotebook",
            background=c["app_bg"],
            borderwidth=0,
            tabmargins=(0, 6, 0, 0),
        )
        style.configure(
            "TNotebook.Tab",
            background=c["tab_bg"],
            foreground=c["muted"],
            padding=(18, 8),
            font=("Segoe UI", 10),
        )
        style.map(
            "TNotebook.Tab",
            background=[("selected", c["card_bg"])],
            foreground=[("selected", c["accent"]), ("active", c["text"])],
        )
        style.configure(
            "TEntry",
            fieldbackground=c["field_bg"],
            foreground=c["field_fg"],
            insertcolor=c["field_fg"],
            bordercolor=c["border"],
            padding=4,
            relief="flat",
        )
        style.map(
            "TEntry",
            fieldbackground=[("disabled", c["disabled_bg"])],
            foreground=[("disabled", c["disabled_fg"])],
        )
        style.configure(
            "TCombobox",
            fieldbackground=c["field_bg"],
            foreground=c["field_fg"],
            background=c["card_bg"],
            arrowcolor=c["text"],
            bordercolor=c["border"],
            padding=4,
        )
        style.map(
            "TCombobox",
            fieldbackground=[
                ("readonly", c["field_bg"]),
                ("disabled", c["disabled_bg"]),
            ],
            foreground=[("readonly", c["field_fg"])],
            selectbackground=[("readonly", c["field_bg"])],
            selectforeground=[("readonly", c["field_fg"])],
        )
        style.configure(
            "TSpinbox",
            fieldbackground=c["field_bg"],
            foreground=c["field_fg"],
            background=c["card_bg"],
            arrowcolor=c["text"],
            padding=4,
        )
        style.configure("TCheckbutton", background=c["app_bg"], foreground=c["text"])
        style.map(
            "TCheckbutton",
            background=[("active", c["app_bg"])],
            foreground=[("disabled", c["disabled_fg"])],
        )
        style.configure(
            "Treeview",
            background=c["card_bg"],
            fieldbackground=c["card_bg"],
            foreground=c["text"],
            rowheight=26,
            borderwidth=0,
        )
        style.configure(
            "Treeview.Heading",
            background=c["heading_bg"],
            foreground=c["text"],
            relief="flat",
            font=("Segoe UI", 10, "bold"),
        )
        style.map(
            "Treeview",
            background=[("selected", c["select_bg"])],
            foreground=[("selected", c["text"])],
        )
        style.map(
            "Treeview.Heading",
            background=[("active", c["button_hover"])],
        )
        style.configure(
            "TScrollbar",
            background=c["app_bg"],
            troughcolor=c["app_bg"],
            bordercolor=c["app_bg"],
            arrowcolor=c["muted"],
        )
        # Выпадающий список Combobox Tk рисует отдельным виджетом.
        self.option_add("*TCombobox*Listbox.background", c["field_bg"])
        self.option_add("*TCombobox*Listbox.foreground", c["field_fg"])
        self.option_add("*TCombobox*Listbox.selectBackground", c["accent"])
        self.option_add("*TCombobox*Listbox.selectForeground", "white")

    def _build_header(self) -> None:
        c = self.colors
        header = tk.Frame(self, bg=c["accent"])
        header.pack(fill="x")
        self.header = header
        inner = tk.Frame(header, bg=c["accent"])
        inner.pack(fill="x", padx=22, pady=14)
        self.header_inner = inner
        self.header_title = tk.Label(
            inner,
            text="Tascam Notes",
            bg=c["accent"],
            fg=c["header_fg"],
            font=("Segoe UI", 20, "bold"),
        )
        self.header_title.pack(side="left")
        self.header_sub = tk.Label(
            inner,
            text="диктофон → архив → расшифровка → Obsidian",
            bg=c["accent"],
            fg=c["header_sub"],
            font=("Segoe UI", 10),
        )
        self.header_sub.pack(side="left", padx=(14, 0), pady=(6, 0))
        self.header_badge = tk.Label(
            inner,
            text=f"v{__version__} · локально",
            bg=c["badge_bg"],
            fg=c["header_sub"],
            font=("Segoe UI", 9),
            padx=10,
            pady=4,
        )
        self.header_badge.pack(side="right")
        self.theme_button = tk.Button(
            inner,
            text="Светлая тема" if self.theme == "dark" else "Тёмная тема",
            command=self._toggle_theme,
            bg=c["badge_bg"],
            fg=c["header_sub"],
            activebackground=c["accent_active"],
            activeforeground="white",
            relief="flat",
            bd=0,
            padx=12,
            pady=4,
            cursor="hand2",
            font=("Segoe UI", 9),
        )
        self.theme_button.pack(side="right", padx=(0, 8))
        self.about_button = tk.Button(
            inner,
            text="О программе",
            command=self._show_about,
            bg=c["badge_bg"],
            fg=c["header_sub"],
            activebackground=c["accent_active"],
            activeforeground="white",
            relief="flat",
            bd=0,
            padx=12,
            pady=4,
            cursor="hand2",
            font=("Segoe UI", 9),
        )
        self.about_button.pack(side="right", padx=(0, 8))

    def _build_ui(self) -> None:
        self._configure_style()
        self._build_header()

        notebook = ttk.Notebook(self)
        notebook.pack(fill="both", expand=True, padx=14, pady=(8, 4))
        self.notebook = notebook
        self._build_main_tab(notebook)
        self._build_wifi_tab(notebook)
        self._build_automation_tab(notebook)
        self._build_status_tab(notebook)
        notebook.bind("<<NotebookTabChanged>>", self._on_tab_changed)

        log_frame = ttk.LabelFrame(self, text="Журнал", padding=6)
        log_frame.pack(fill="both", expand=False, padx=14, pady=(2, 6))
        self.log = tk.Text(
            log_frame,
            height=7,
            wrap="word",
            state="disabled",
            background=self.colors["log_bg"],
            foreground=self.colors["log_fg"],
            insertbackground=self.colors["log_fg"],
            relief="flat",
            padx=10,
            pady=8,
            font=("Consolas", 9),
        )
        scroll = ttk.Scrollbar(log_frame, command=self.log.yview)
        self.log.configure(yscrollcommand=scroll.set)
        self.log.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

        self.status_var = tk.StringVar(value="Готово")
        bar = tk.Frame(
            self,
            bg=self.colors["card_bg"],
            highlightbackground=self.colors["border"],
            highlightthickness=1,
        )
        bar.pack(fill="x", side="bottom")
        self.status_bar = bar
        self.status_label = tk.Label(
            bar,
            textvariable=self.status_var,
            bg=self.colors["card_bg"],
            fg=self.colors["muted"],
            anchor="w",
            padx=14,
            pady=6,
            font=("Segoe UI", 9),
        )
        self.status_label.pack(fill="x")

    def _build_main_tab(self, notebook: ttk.Notebook) -> None:
        tab = ttk.Frame(notebook, padding=12)
        notebook.add(tab, text="Запуск")

        paths = ttk.LabelFrame(tab, text="Подключения", padding=10)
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
        ttk.Label(config_row, text="Конфиг:", style="Muted.TLabel").pack(side="left")
        self.config_label = ttk.Label(
            config_row, text=str(self.config_path), style="Muted.TLabel"
        )
        self.config_label.pack(side="left", padx=(6, 10))
        ttk.Button(
            config_row, text="Открыть папку", command=self._open_config_folder
        ).pack(side="left")

        whisper = ttk.LabelFrame(tab, text="Расшифровка", padding=10)
        whisper.pack(fill="x", pady=(10, 0))
        ttk.Label(whisper, text="Бэкенд:").grid(row=0, column=0, sticky="w")
        self.backend_var = tk.StringVar()
        ttk.Combobox(
            whisper,
            textvariable=self.backend_var,
            values=BACKENDS,
            state="readonly",
            width=18,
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
            row=1, column=0, sticky="w", pady=(8, 0)
        )
        self.prompt_var = tk.StringVar()
        ttk.Entry(whisper, textvariable=self.prompt_var).grid(
            row=1, column=1, columnspan=5, sticky="ew", padx=4, pady=(8, 0)
        )
        ttk.Label(
            whisper,
            text="Имена, термины, тема встречи — повышают точность. "
            "tiny — быстро, small/medium — точнее.",
            style="Muted.TLabel",
        ).grid(row=2, column=0, columnspan=6, sticky="w", pady=(4, 0))
        whisper.columnconfigure(5, weight=1)

        llm = ttk.LabelFrame(
            tab, text="Выжимка, темы и оформление (Ollama)", padding=10
        )
        llm.pack(fill="x", pady=(10, 0))
        llm.columnconfigure(4, weight=1)
        self.llm_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            llm,
            text="Включить локальную модель: заголовок, выжимка, теги, папка-тема",
            variable=self.llm_var,
        ).grid(row=0, column=0, columnspan=6, sticky="w")

        ttk.Label(llm, text="Модель:").grid(row=1, column=0, sticky="w", pady=(8, 0))
        self.llm_model_var = tk.StringVar()
        self.llm_model_combo = ttk.Combobox(
            llm,
            textvariable=self.llm_model_var,
            values=(),
            width=26,
        )
        self.llm_model_combo.grid(row=1, column=1, sticky="w", padx=4, pady=(8, 0))
        ttk.Button(
            llm, text="Обновить список", command=self._refresh_llm_models_clicked
        ).grid(row=1, column=2, sticky="w", padx=(4, 0), pady=(8, 0))
        ttk.Label(llm, text="Ollama:").grid(
            row=1, column=3, sticky="w", padx=(16, 0), pady=(8, 0)
        )
        self.llm_url_var = tk.StringVar()
        ttk.Entry(llm, textvariable=self.llm_url_var, width=28).grid(
            row=1, column=4, sticky="ew", padx=4, pady=(8, 0)
        )

        ttk.Label(llm, text="Пожелания:").grid(row=2, column=0, sticky="w", pady=(8, 0))
        self.notes_prompt_var = tk.StringVar()
        ttk.Entry(llm, textvariable=self.notes_prompt_var).grid(
            row=2, column=1, columnspan=4, sticky="ew", padx=4, pady=(8, 0)
        )
        ttk.Label(
            llm,
            text="Например: «деловой стиль, список задач в конце, имена выделять жирным».",
            style="Muted.TLabel",
        ).grid(row=3, column=0, columnspan=5, sticky="w", pady=(4, 0))

        self.sort_topic_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            llm,
            text="Раскладывать записи по темам в подпапки внутри Recordings",
            variable=self.sort_topic_var,
        ).grid(row=4, column=0, columnspan=5, sticky="w", pady=(8, 0))

        options = ttk.Frame(tab)
        options.pack(fill="x", pady=(10, 0))
        self.force_var = tk.BooleanVar(value=False)
        self.dry_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            options, text="Пересобрать заново", variable=self.force_var
        ).pack(side="left")
        ttk.Checkbutton(
            options, text="Только показать (dry-run)", variable=self.dry_var
        ).pack(side="left", padx=(14, 0))

        actions = ttk.Frame(tab)
        actions.pack(fill="x", pady=(10, 0))
        self._add_action(actions, "Сохранить настройки", self._save_clicked)
        self._add_action(actions, "Проверить окружение", self._doctor_clicked)
        self._add_action(actions, "Сканировать диктофон", self._scan_clicked)
        self._add_action(
            actions, "Запустить всё", self._run_clicked, style="Accent.TButton"
        )

    def _build_wifi_tab(self, notebook: ttk.Notebook) -> None:
        tab = ttk.Frame(notebook, padding=12)
        notebook.add(tab, text="Wi-Fi")

        info = (
            "Включите на диктофоне Wi-Fi в режиме TO DEVICE и подключите компьютер "
            "к его сети. Пароль показан на экране. Передача только на чтение."
        )
        ttk.Label(tab, text=info, wraplength=980, style="Muted.TLabel").pack(
            anchor="w", pady=(0, 10)
        )

        connection = ttk.LabelFrame(tab, text="Подключение к диктофону", padding=10)
        connection.pack(fill="x")
        row = ttk.Frame(connection)
        row.pack(fill="x")
        ttk.Label(row, text="Адрес:").pack(side="left")
        self.wifi_host_var = tk.StringVar(value=DEFAULT_HOST)
        ttk.Entry(row, textvariable=self.wifi_host_var, width=18).pack(
            side="left", padx=4
        )
        ttk.Label(row, text="Порт:").pack(side="left", padx=(12, 0))
        self.wifi_port_var = tk.StringVar(value=str(DEFAULT_PORT))
        ttk.Entry(row, textvariable=self.wifi_port_var, width=7).pack(
            side="left", padx=4
        )
        self.wifi_auto_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            row,
            text="Искать автоматически (если адрес auto)",
            variable=self.wifi_auto_var,
        ).pack(side="left", padx=(14, 0))

        buttons = ttk.Frame(connection)
        buttons.pack(fill="x", pady=(8, 0))
        self._add_action(buttons, "Найти диктофон", self._wifi_discover_clicked)
        self._add_action(buttons, "Сохранить адрес", self._save_wifi_clicked)

        self.wifi_status_var = tk.StringVar(
            value="Адрес сохраняется в конфиге; найдённый — подставляется сюда."
        )
        ttk.Label(
            connection, textvariable=self.wifi_status_var, style="Muted.TLabel"
        ).pack(anchor="w", pady=(8, 0))

        actions = ttk.LabelFrame(tab, text="Загрузка", padding=10)
        actions.pack(fill="x", pady=(10, 0))
        self.wifi_process_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            actions,
            text="После скачивания сразу расшифровать и собрать заметки",
            variable=self.wifi_process_var,
        ).pack(anchor="w")
        buttons = ttk.Frame(actions)
        buttons.pack(fill="x", pady=(8, 0))
        self._add_action(buttons, "Список файлов", self._wifi_scan_clicked)
        self._add_action(buttons, "Скачать новое", self._wifi_sync_clicked)

        note = (
            "«Список файлов» ничего не меняет. «Скачать новое» забирает только "
            "неизвестные записи и складывает их в общий архив. "
            "Автопоиск проверяет сохранённый адрес, шлюз, 192.168.1.1 и подсеть /24."
        )
        ttk.Label(tab, text=note, wraplength=980, style="Muted.TLabel").pack(
            anchor="w", pady=(10, 0)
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
        ttk.Label(tab, text=info, wraplength=900, style="Muted.TLabel").pack(
            anchor="w", pady=(0, 10)
        )

        self.autostart_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            tab,
            text="Запускать Tascam Notes при входе в Windows",
            variable=self.autostart_var,
        ).pack(anchor="w", pady=2)

        self.close_to_tray_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            tab,
            text="При закрытии окна сворачивать в трей (программа продолжает работать)",
            variable=self.close_to_tray_var,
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
            tab, textvariable=self.auto_status_var, wraplength=900, style="Muted.TLabel"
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
        self.llm_model_var.set(self.cfg.llm.model)
        self.llm_url_var.set(self.cfg.llm.base_url)
        self.notes_prompt_var.set(self.cfg.llm.notes_prompt or "")
        self.sort_topic_var.set(self.cfg.llm.sort_by_topic)
        self.wifi_host_var.set(self.cfg.wifi.host or DEFAULT_HOST)
        self.wifi_port_var.set(str(self.cfg.wifi.port))
        self.wifi_auto_var.set(self.cfg.wifi.autodiscover)
        self.autostart_var.set(self.cfg.automation.autostart)
        self.autosync_var.set(self.cfg.automation.sync_enabled)
        self.interval_var.set(str(self.cfg.automation.interval_minutes))
        self.action_var.set(
            ACTION_FULL if self.cfg.automation.full_cycle else ACTION_SYNC
        )
        self.close_to_tray_var.set(self.cfg.app.close_to_tray)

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

    def _on_llm_models(self, models: list[str]) -> None:
        current = self.llm_model_var.get().strip() or self.cfg.llm.model
        self.llm_model_combo.configure(values=models)
        if current not in models and models:
            self.llm_model_var.set(models[0])

    def _refresh_llm_models_clicked(self) -> None:
        url = self.llm_url_var.get().strip() or "http://127.0.0.1:11434"

        def worker(emit) -> None:
            from .llm import LlmError, list_models

            emit(f"Запрашиваю модели Ollama: {url}")
            try:
                models = list_models(url, timeout=8.0)
            except LlmError as exc:
                raise RuntimeError(str(exc)) from exc
            if not models:
                emit("Ollama не вернула моделей. Скачайте модель: ollama pull qwen3:8b")
                return
            self.queue.put(("llm_models", models))
            emit("Доступные модели: " + ", ".join(models))

        self._start("Список моделей Ollama", worker)

    def _wifi_discover_clicked(self) -> None:
        try:
            port = int(self.wifi_port_var.get())
        except ValueError:
            messagebox.showwarning("Wi-Fi", "Порт должен быть числом")
            return
        preferred = self.wifi_host_var.get().strip()
        if preferred.lower() == "auto":
            preferred = ""

        def worker(emit) -> None:
            emit(f"Сеть: {network_summary()}")
            emit("Ищу диктофон в локальной сети…")
            hosts = discover_devices(preferred or None, port=port)
            if not hosts:
                raise WifiError(
                    "Диктофон не найден. Подключите компьютер к Wi-Fi диктофона "
                    "(режим TO DEVICE, SSID вида DR-22WL…) или укажите адрес "
                    "вручную." + router_hint()
                )
            self.queue.put(("wifi_host", hosts[0]))
            emit(f"Найден диктофон: {hosts[0]}:{port}")

        self._start("Поиск диктофона", worker)

    def _save_wifi_settings(self, silent: bool = False) -> bool:
        try:
            port = int(self.wifi_port_var.get())
        except ValueError:
            messagebox.showwarning("Wi-Fi", "Порт должен быть числом")
            return False
        if not 1 <= port <= 65535:
            messagebox.showwarning("Wi-Fi", "Порт должен быть от 1 до 65535")
            return False
        self.cfg.wifi.host = self.wifi_host_var.get().strip() or DEFAULT_HOST
        self.cfg.wifi.port = port
        self.cfg.wifi.autodiscover = bool(self.wifi_auto_var.get())
        try:
            save_config(self.cfg, self.config_path)
        except (OSError, ConfigError) as exc:
            if not silent:
                messagebox.showerror("Сохранение", f"Не удалось сохранить:\n{exc}")
            return False
        if not silent:
            self._append(
                f"Wi-Fi адрес сохранён: {self.cfg.wifi.host}:{self.cfg.wifi.port}"
            )
            self.status_var.set("Wi-Fi адрес сохранён")
        return True

    def _persist_wifi_host(self, host: str) -> None:
        """Запоминает найденный адрес, чтобы не искать его снова."""
        self.cfg.wifi.host = host
        try:
            save_config(self.cfg, self.config_path)
        except (OSError, ConfigError) as exc:
            self._append(f"Не удалось сохранить адрес {host}: {exc}")

    def _save_wifi_clicked(self) -> None:
        if self._save_wifi_settings():
            self.wifi_status_var.set(
                f"Сохранено: {self.cfg.wifi.host}:{self.cfg.wifi.port}"
            )

    def _wifi_target(
        self, host_value: str, port: int, auto: bool, emit
    ) -> tuple[str, int]:
        host = (host_value or "").strip()
        if host.lower() == "auto" or auto:
            emit(f"Сеть: {network_summary()}")
            emit("Ищу диктофон в локальной сети…")
            preferred = host if host and host.lower() != "auto" else None
            found = discover_devices(preferred, port=port)
            if not found:
                raise WifiError(
                    "Диктофон не найден. Подключите компьютер к Wi-Fi диктофона "
                    "(режим TO DEVICE, SSID вида DR-22WL…) или укажите адрес "
                    "вручную." + router_hint()
                )
            host = found[0]
            self.queue.put(("wifi_host", host))
            emit(f"Найден диктофон: {host}:{port}")
        elif not host:
            host = DEFAULT_HOST
        return host, port

    def _wifi_scan_clicked(self) -> None:
        host_value = self.wifi_host_var.get()
        auto = bool(self.wifi_auto_var.get())
        try:
            port = int(self.wifi_port_var.get())
        except ValueError:
            messagebox.showwarning("Wi-Fi", "Порт должен быть числом")
            return

        def worker(emit) -> None:
            host, port_value = self._wifi_target(host_value, port, auto, emit)
            emit(f"Подключение к {host}:{port_value}…")
            files = list_wifi_files(host, port_value)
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
        host_value = self.wifi_host_var.get()
        auto = bool(self.wifi_auto_var.get())
        try:
            port = int(self.wifi_port_var.get())
        except ValueError:
            messagebox.showwarning("Wi-Fi", "Порт должен быть числом")
            return
        process = self.wifi_process_var.get()

        def worker(emit) -> None:
            host, port_value = self._wifi_target(host_value, port, auto, emit)
            db = Database(cfg.app.state_db)
            report = sync_over_wifi(cfg, db, host=host, port=port_value, progress=emit)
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
                    self._append(str(payload))
                elif kind == "llm_models":
                    if isinstance(payload, list):
                        self._on_llm_models([str(item) for item in payload])
                elif kind == "wifi_host":
                    host = str(payload)
                    self.wifi_host_var.set(host)
                    self.wifi_status_var.set(f"Найден: {host}")
                    self._persist_wifi_host(host)
                elif kind == "error":
                    message = str(payload)
                    self.last_task_failed = True
                    self._append(message)
                    self.status_var.set(message)
                elif kind == "done":
                    title = str(payload)
                    self.busy = False
                    self._set_busy(False)
                    if not self.last_task_failed:
                        self.status_var.set(f"Готово: {title}")
                    self._refresh_status_table(update_status=False)
                elif kind == "tray_show":
                    self._show_from_tray()
                elif kind == "tray_quit":
                    self._quit_from_tray()
        except queue.Empty:
            pass
        if not self._closing:
            self.after(120, self._poll)

    def _set_busy(self, busy: bool) -> None:
        for button in self.action_buttons:
            button.state(["disabled"] if busy else ["!disabled"])

    def _append(self, text: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", text.rstrip() + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def _toggle_theme(self) -> None:
        self.theme = "dark" if self.theme == "light" else "light"
        self.colors = PALETTES[self.theme]
        self.cfg.app.theme = self.theme
        try:
            save_config(self.cfg, self.config_path)
        except (OSError, ConfigError) as exc:
            self._append(f"Не удалось сохранить тему: {exc}")
        self._apply_theme()
        self._append("Тема: тёмная" if self.theme == "dark" else "Тема: светлая")

    def _bundle_roots(self) -> list[Path]:
        """Где искать licenses/ и THIRD_PARTY_NOTICES.md в сборке и из исходников."""
        roots: list[Path] = []
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            roots.append(Path(meipass))
        if getattr(sys, "frozen", False):
            exe_dir = Path(sys.executable).resolve().parent
            roots.extend([exe_dir, exe_dir / "_internal"])
        roots.append(Path(__file__).resolve().parents[2])
        return roots

    def _licenses_dir(self) -> Path | None:
        for root in self._bundle_roots():
            candidate = root / "licenses"
            if candidate.is_dir() and any(candidate.iterdir()):
                return candidate
        return None

    def _notices_file(self) -> Path | None:
        for root in self._bundle_roots():
            candidate = root / "THIRD_PARTY_NOTICES.md"
            if candidate.is_file():
                return candidate
        return None

    def _show_about(self) -> None:
        c = self.colors
        win = tk.Toplevel(self)
        win.title("О программе")
        win.configure(bg=c["app_bg"])
        win.transient(self)
        win.resizable(True, True)
        win.minsize(560, 420)

        frame = tk.Frame(win, bg=c["app_bg"], padx=18, pady=14)
        frame.pack(fill="both", expand=True)
        tk.Label(
            frame,
            text=f"Tascam Notes {__version__}",
            bg=c["app_bg"],
            fg=c["text"],
            font=("Segoe UI", 16, "bold"),
        ).pack(anchor="w")
        tk.Label(
            frame,
            text=(
                "Неофициальный инструмент для диктофонов TASCAM DR-22WL/DR-44WL.\n"
                "Не связан с TEAC Corporation / TASCAM, не одобрен и не спонсируется ими.\n"
                "«TASCAM», «DR-22WL», «DR-44WL» — товарные знаки TEAC Corporation."
            ),
            bg=c["app_bg"],
            fg=c["muted"],
            justify="left",
            wraplength=540,
            font=("Segoe UI", 9),
        ).pack(anchor="w", pady=(4, 10))

        text = tk.Text(
            frame,
            width=72,
            height=16,
            wrap="word",
            bg=c["log_bg"],
            fg=c["log_fg"],
            insertbackground=c["log_fg"],
            relief="flat",
            bd=0,
            padx=10,
            pady=8,
            font=("Consolas", 9),
        )
        text.pack(fill="both", expand=True)
        about = (
            "Код приложения распространяется по лицензии MIT.\n\n"
            "Сторонние компоненты:\n"
            "  • Python 3.13 — PSF-2.0\n"
            "  • Tcl/Tk 8.6 — Tcl/Tk License\n"
            "  • PyInstaller bootloader — GPL-2.0 + bootloader exception\n"
            "  • FFmpeg 9.0.2 — GPLv3, без изменений, отдельный процесс\n"
            "  • pystray — LGPLv3\n"
            "  • Pillow — HPND\n"
            "  • faster-whisper, CTranslate2 — MIT\n"
            "  • NumPy, PyTorch, PyAV — BSD-3-Clause\n"
            "  • Hugging Face Hub, Tokenizers — Apache-2.0\n\n"
            "Полные тексты лицензий — в папке licenses.\n"
            "Уведомления и условия — в THIRD_PARTY_NOTICES.md.\n\n"
            "Исходники FFmpeg:\n"
            "  https://ffmpeg.org/download.html#releases\n"
            "  https://www.gyan.dev/ffmpeg/builds/"
        )
        text.insert("1.0", about)
        text.configure(state="disabled")

        buttons = tk.Frame(frame, bg=c["app_bg"])
        buttons.pack(fill="x", pady=(10, 0))
        licenses = self._licenses_dir()
        notices = self._notices_file()
        if licenses is not None:
            tk.Button(
                buttons,
                text="Открыть папку лицензий",
                command=lambda: os.startfile(str(licenses)),
                relief="flat",
                bd=0,
                bg=c["accent"],
                fg="white",
                activebackground=c["accent_active"],
                activeforeground="white",
                padx=12,
                pady=5,
                cursor="hand2",
                font=("Segoe UI", 9),
            ).pack(side="left")
        if notices is not None:
            tk.Button(
                buttons,
                text="Уведомления",
                command=lambda: os.startfile(str(notices)),
                relief="flat",
                bd=0,
                bg=c["badge_bg"],
                fg=c["header_sub"],
                activebackground=c["accent_active"],
                activeforeground="white",
                padx=12,
                pady=5,
                cursor="hand2",
                font=("Segoe UI", 9),
            ).pack(side="left", padx=(8, 0))
        tk.Button(
            buttons,
            text="Закрыть",
            command=win.destroy,
            relief="flat",
            bd=0,
            bg=c["badge_bg"],
            fg=c["header_sub"],
            activebackground=c["accent_active"],
            activeforeground="white",
            padx=12,
            pady=5,
            cursor="hand2",
            font=("Segoe UI", 9),
        ).pack(side="right")
        win.update_idletasks()
        x = self.winfo_rootx() + max(0, (self.winfo_width() - win.winfo_width()) // 2)
        y = self.winfo_rooty() + max(0, (self.winfo_height() - win.winfo_height()) // 2)
        win.geometry(f"+{x}+{y}")
        win.bind("<Escape>", lambda _event: win.destroy())

    def _apply_theme(self) -> None:
        """Перекрашивает интерфейс без пересоздания окна и потери данных."""
        c = self.colors
        self.configure(bg=c["app_bg"])
        self._configure_style()
        self.header.configure(bg=c["accent"])
        self.header_inner.configure(bg=c["accent"])
        self.header_title.configure(bg=c["accent"], fg=c["header_fg"])
        self.header_sub.configure(bg=c["accent"], fg=c["header_sub"])
        self.header_badge.configure(bg=c["badge_bg"], fg=c["header_sub"])
        self.theme_button.configure(
            text="Светлая тема" if self.theme == "dark" else "Тёмная тема",
            bg=c["badge_bg"],
            fg=c["header_sub"],
            activebackground=c["accent_active"],
            activeforeground="white",
        )
        self.about_button.configure(
            bg=c["badge_bg"],
            fg=c["header_sub"],
            activebackground=c["accent_active"],
            activeforeground="white",
        )
        self.log.configure(
            background=c["log_bg"],
            foreground=c["log_fg"],
            insertbackground=c["log_fg"],
        )
        self.status_bar.configure(bg=c["card_bg"], highlightbackground=c["border"])
        self.status_label.configure(bg=c["card_bg"], fg=c["muted"])
        self._apply_titlebar()

    def _apply_titlebar(self) -> None:
        """Тёмный заголовок окна Windows в тёмной теме (если поддерживается)."""
        if os.name != "nt":
            return
        try:
            import ctypes

            dark = 1 if self.theme == "dark" else 0
            hwnd = ctypes.windll.user32.GetParent(self.winfo_id())
            if not hwnd:
                hwnd = self.winfo_id()
            value = ctypes.c_int(dark)
            for attribute in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE
                ctypes.windll.dwmapi.DwmSetWindowAttribute(
                    hwnd, attribute, ctypes.byref(value), ctypes.sizeof(value)
                )
        except Exception:  # noqa: BLE001, S110 - оформление не критично
            pass

    def _apply_icon(self) -> None:
        icon = asset_path("tascam-notes.ico")
        if not icon.is_file():
            return
        try:
            self.iconbitmap(default=str(icon))
        except tk.TclError:
            pass
        if os.name == "nt":
            try:
                import ctypes

                ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                    "TascamNotes.App"
                )
            except Exception:  # noqa: BLE001, S110 - не критично
                pass

    # ---------------------------------------------------------------------- tray
    def _tray_available(self) -> bool:
        try:
            import pystray  # noqa: F401
            from PIL import Image, ImageDraw  # noqa: F401
        except Exception:  # noqa: BLE001 - трей опционален
            return False
        return True

    def _tray_image(self):
        from PIL import Image, ImageDraw

        image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        draw.rounded_rectangle((2, 2, 61, 61), radius=14, fill=(37, 99, 235, 255))
        for x, height in ((16, 20), (26, 32), (36, 26), (46, 14)):
            draw.rectangle((x, 46 - height, x + 5, 46), fill=(255, 255, 255, 255))
        return image

    def _ensure_tray(self) -> bool:
        if self.tray_icon is not None:
            return True
        if not self._tray_available():
            return False
        import pystray

        icon = pystray.Icon(
            "tascam-notes",
            icon=self._tray_image(),
            title=f"Tascam Notes {__version__}",
            menu=pystray.Menu(
                pystray.MenuItem(
                    "Открыть",
                    lambda *_: self.queue.put(("tray_show", None)),
                    default=True,
                ),
                pystray.MenuItem(
                    "Выход",
                    lambda *_: self.queue.put(("tray_quit", None)),
                ),
            ),
        )
        try:
            icon.run_detached()
        except Exception as exc:  # noqa: BLE001 - без трея приложение работает
            self._append(f"Трей недоступен: {exc}")
            return False
        self.tray_icon = icon
        return True

    def _hide_to_tray(self) -> None:
        if not self._ensure_tray():
            self._shutdown()
            return
        self.withdraw()
        if not self._tray_notified:
            try:
                self.tray_icon.notify(
                    "Приложение свёрнуто в трей и продолжает работу.",  # type: ignore[union-attr]
                    "Tascam Notes",
                )
            except Exception:  # noqa: BLE001, S110 - уведомления могут быть выключены
                pass
            self._tray_notified = True
        self._append("Свёрнуто в трей. Значок в области уведомлений — открыть.")

    def _show_from_tray(self) -> None:
        self.deiconify()
        self.lift()
        self.focus_force()

    def _quit_from_tray(self) -> None:
        if self.busy:
            self._show_from_tray()
            if not messagebox.askyesno(
                "Работа выполняется",
                "Обработка ещё идёт. Завершить приложение и прервать?",
            ):
                return
        self._shutdown()

    def _shutdown(self) -> None:
        self._closing = True
        if self.tray_icon is not None:
            try:
                self.tray_icon.stop()
            except Exception:  # noqa: BLE001, S110 - уже остановлен
                pass
            self.tray_icon = None
        self.destroy()

    def _on_close(self) -> None:
        if self.cfg.app.close_to_tray and self._tray_available():
            self._hide_to_tray()
            return
        if self.busy and not messagebox.askyesno(
            "Работа выполняется",
            "Обработка ещё идёт. Закрыть окно и прервать?",
        ):
            return
        self._shutdown()


def run_gui(config_path: str | Path | None = None) -> int:
    """Открывает окно. Возвращает код выхода для CLI."""
    try:
        app = TascamNotesApp(Path(config_path) if config_path else None)
    except tk.TclError as exc:
        print(f"Не удалось открыть окно: {exc}", file=sys.stderr)
        return 2
    app.mainloop()
    return 0
