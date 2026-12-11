"""Установщик Tascam Notes (один exe).

Копирует собранное приложение в %LOCALAPPDATA%\\Programs\\Tascam Notes,
создаёт ярлыки и запись «Установка и удаление программ».
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tkinter as tk
import winreg
from pathlib import Path
from tkinter import messagebox, ttk

APP_NAME = "Tascam Notes"
APP_EXE = "TascamNotes.exe"
APP_VERSION = "0.1.1"
REG_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\TascamNotes"
CREATE_NO_WINDOW = 0x08000000


def install_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "Programs" / "Tascam Notes"


def payload_dir() -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / "payload"


def desktop_dir() -> Path:
    try:
        result = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "[Environment]::GetFolderPath('Desktop')",
            ],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
            creationflags=CREATE_NO_WINDOW,
        )
        value = result.stdout.strip()
        if value:
            return Path(value)
    except (OSError, subprocess.SubprocessError):
        pass
    return Path.home() / "Desktop"


def start_menu_dir() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(base) / "Microsoft" / "Windows" / "Start Menu" / "Programs"


def make_shortcut(link: Path, target: Path, icon: Path) -> None:
    script = (
        "$ws = New-Object -ComObject WScript.Shell\n"
        f'$sc = $ws.CreateShortcut("{link}")\n'
        f'$sc.TargetPath = "{target}"\n'
        f'$sc.WorkingDirectory = "{target.parent}"\n'
        f'$sc.IconLocation = "{icon}"\n'
        "$sc.Save()\n"
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-Command", script],
        check=False,
        creationflags=CREATE_NO_WINDOW,
    )


UNINSTALL_PS1 = r"""$ErrorActionPreference = 'SilentlyContinue'
$target = Join-Path $env:LOCALAPPDATA 'Programs\Tascam Notes'
$start = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\Tascam Notes.lnk'
$desktop = Join-Path ([Environment]::GetFolderPath('Desktop')) 'Tascam Notes.lnk'
Remove-Item $start -Force
Remove-Item $desktop -Force
Remove-Item 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\TascamNotes' -Recurse -Force
Get-Process TascamNotes -ErrorAction SilentlyContinue | Stop-Process -Force
Start-Process cmd.exe -ArgumentList '/c', 'timeout /t 2 >nul & rmdir /s /q "' + $target + '"' -WindowStyle Hidden
"""


def register_uninstall(target: Path) -> None:
    uninstaller = target / "uninstall.ps1"
    uninstaller.write_text(UNINSTALL_PS1, encoding="utf-8-sig")
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, REG_KEY) as key:
        winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, APP_NAME)
        winreg.SetValueEx(key, "DisplayVersion", 0, winreg.REG_SZ, APP_VERSION)
        winreg.SetValueEx(key, "Publisher", 0, winreg.REG_SZ, "Tascam Notes")
        winreg.SetValueEx(key, "DisplayIcon", 0, winreg.REG_SZ, str(target / APP_EXE))
        winreg.SetValueEx(key, "InstallLocation", 0, winreg.REG_SZ, str(target))
        winreg.SetValueEx(key, "NoModify", 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(key, "NoRepair", 0, winreg.REG_DWORD, 1)
        command = (
            'powershell.exe -NoProfile -ExecutionPolicy Bypass -File "'
            + str(uninstaller)
            + '"'
        )
        winreg.SetValueEx(key, "UninstallString", 0, winreg.REG_SZ, command)


class Installer(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title(f"Установка {APP_NAME}")
        self.resizable(False, False)
        self.configure(bg="#eef1f6")
        self.target = install_dir()
        self.desktop_var = tk.BooleanVar(value=True)
        self.launch_var = tk.BooleanVar(value=True)
        self._build()
        self._center()

    def _build(self) -> None:
        frame = tk.Frame(self, bg="#eef1f6", padx=24, pady=20)
        frame.pack(fill="both", expand=True)
        tk.Label(
            frame,
            text=APP_NAME,
            bg="#eef1f6",
            fg="#0f172a",
            font=("Segoe UI", 20, "bold"),
        ).pack(anchor="w")
        tk.Label(
            frame,
            text="Диктофон → архив → расшифровка → Obsidian",
            bg="#eef1f6",
            fg="#64748b",
            font=("Segoe UI", 10),
        ).pack(anchor="w", pady=(2, 6))
        tk.Label(
            frame,
            text=(
                "Неофициальный проект. Не связан с TEAC Corporation / TASCAM.\n"
                "TASCAM и DR-22WL/DR-44WL — товарные знаки TEAC Corporation."
            ),
            bg="#eef1f6",
            fg="#64748b",
            justify="left",
            font=("Segoe UI", 8),
        ).pack(anchor="w", pady=(0, 14))
        tk.Label(
            frame,
            text=f"Программа будет установлена в:\n{self.target}",
            bg="#eef1f6",
            fg="#0f172a",
            justify="left",
            font=("Segoe UI", 9),
        ).pack(anchor="w")
        ttk.Checkbutton(
            frame,
            text="Создать ярлык на рабочем столе",
            variable=self.desktop_var,
        ).pack(anchor="w", pady=(12, 2))
        ttk.Checkbutton(
            frame, text="Запустить после установки", variable=self.launch_var
        ).pack(anchor="w", pady=2)
        self.status = tk.StringVar(value="")
        tk.Label(
            frame,
            textvariable=self.status,
            bg="#eef1f6",
            fg="#2563eb",
            font=("Segoe UI", 9),
        ).pack(anchor="w", pady=(12, 6))
        buttons = tk.Frame(frame, bg="#eef1f6")
        buttons.pack(fill="x", pady=(8, 0))
        self.install_button = ttk.Button(
            buttons, text="Установить", command=self._install
        )
        self.install_button.pack(side="right")
        ttk.Button(buttons, text="Отмена", command=self.destroy).pack(
            side="right", padx=(0, 8)
        )
        ttk.Button(buttons, text="Лицензии", command=self._open_licenses).pack(
            side="left"
        )

    def _open_licenses(self) -> None:
        base = payload_dir()
        for candidate in (base / "licenses", base / "THIRD_PARTY_NOTICES.md"):
            if candidate.exists():
                try:
                    os.startfile(str(candidate))
                except OSError as exc:
                    messagebox.showerror("Лицензии", f"Не удалось открыть:\n{exc}")
                return
        messagebox.showinfo(
            "Лицензии",
            "Файлы лицензий не найдены в установщике.\n"
            "Соберите установщик заново вместе с папкой licenses.",
        )

    def _center(self) -> None:
        self.update_idletasks()
        width = self.winfo_width()
        height = self.winfo_height()
        x = (self.winfo_screenwidth() - width) // 2
        y = (self.winfo_screenheight() - height) // 2
        self.geometry(f"+{x}+{y}")

    def _install(self) -> None:
        source = payload_dir()
        if not (source / APP_EXE).is_file():
            messagebox.showerror(
                "Установка",
                "В установщике нет файлов приложения. Соберите его заново.",
            )
            return
        self.install_button.state(["disabled"])
        self.status.set("Копирование файлов…")
        self.update_idletasks()
        try:
            self.target.mkdir(parents=True, exist_ok=True)
            shutil.copytree(source, self.target, dirs_exist_ok=True)
            self.status.set("Создание ярлыков…")
            self.update_idletasks()
            icon = self.target / "TascamNotes.exe"
            make_shortcut(
                start_menu_dir() / f"{APP_NAME}.lnk", self.target / APP_EXE, icon
            )
            if self.desktop_var.get():
                make_shortcut(
                    desktop_dir() / f"{APP_NAME}.lnk", self.target / APP_EXE, icon
                )
            register_uninstall(self.target)
        except OSError as exc:
            self.install_button.state(["!disabled"])
            self.status.set("")
            messagebox.showerror("Установка", f"Не удалось установить:\n{exc}")
            return
        self.status.set("Готово")
        messagebox.showinfo(
            "Установка",
            f"{APP_NAME} установлен.\n\nЯрлык: меню «Пуск»"
            + (" и рабочий стол." if self.desktop_var.get() else "."),
        )
        if self.launch_var.get():
            try:
                subprocess.Popen(
                    [str(self.target / APP_EXE)],
                    cwd=str(self.target),
                    creationflags=CREATE_NO_WINDOW,
                )
            except OSError:
                pass
        self.destroy()


def main() -> int:
    installer = Installer()
    installer.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
