"""Автозапуск и периодическая синхронизация через Планировщик Windows.

Задачи создаются для текущего пользователя и работают, когда он вошёл в
систему. Никаких прав администратора не требуется.
"""

from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

TASK_SYNC = "Tascam Notes Sync"
# Код «задача ещё ни разу не запускалась» (0x00041303).
NEVER_RUN = 267011


class AutomationError(Exception):
    """Не удалось создать или удалить задачу Планировщика."""


@dataclass(frozen=True)
class TaskStatus:
    name: str
    state: str = ""
    next_run: str = ""
    last_run: str = ""
    last_result: int | None = None

    @property
    def never_ran(self) -> bool:
        return self.last_result in (None, NEVER_RUN) or self.last_run.startswith(
            "1999-"
        )

    @property
    def ok(self) -> bool:
        return self.last_result in (None, 0, NEVER_RUN)

    def describe(self) -> str:
        parts = [self.state or "задача есть"]
        if self.next_run:
            parts.append(f"следующий запуск: {self.next_run}")
        if self.never_ran:
            parts.append("ещё не запускалась")
        else:
            parts.append(f"последний результат: {self.last_result}")
            if self.last_run:
                parts.append(f"был: {self.last_run}")
        return ", ".join(parts)


def is_windows() -> bool:
    return os.name == "nt"


def _require_windows() -> None:
    if not is_windows():
        raise AutomationError(
            "Автозапуск и таймер реализованы только для Windows (Планировщик заданий)."
        )


def project_root() -> Path:
    """Корень проекта (на два уровня выше пакета)."""
    return Path(__file__).resolve().parents[2]


def _pythonw() -> Path:
    """pythonw.exe, чтобы задачи не открывали чёрное окно консоли."""
    executable = Path(sys.executable)
    windowless = executable.with_name("pythonw.exe")
    return windowless if windowless.exists() else executable


def _runner_dir() -> Path:
    local = os.environ.get("LOCALAPPDATA")
    if not local:
        raise AutomationError("Не найдена папка %LOCALAPPDATA% пользователя.")
    return Path(local) / "tascam-notes"


def _hidden_runner(action: str, config_path: Path, filename: str) -> Path:
    """Пишет VBS-запуск без окна консоли.

    Планировщик ограничивает командную строку ~261 символом, а путь проекта
    может быть длинным (и с кириллицей), поэтому задача запускает короткий
    VBS-файл, а не pythonw.exe напрямую.
    """
    _require_windows()
    target = _runner_dir() / filename
    python = _pythonw()
    main = project_root() / "main.py"
    root = project_root()
    if main.is_file():
        command = f'"{python}" "{main}" {action} -c "{config_path}"'
    else:
        command = f'"{python}" -m tascam_notes {action} -c "{config_path}"'
    escaped = command.replace('"', '""')
    script = (
        'Set shell = CreateObject("WScript.Shell")\r\n'
        f'shell.CurrentDirectory = "{root}"\r\n'
        f'shell.Run "{escaped}", 0, False\r\n'
    )
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(script, encoding="utf-16")
    except OSError as exc:
        raise AutomationError(f"Не удалось создать {target}: {exc}") from exc
    return target


def _oem_encoding() -> str:
    try:
        return f"cp{int(ctypes.windll.kernel32.GetOEMCP())}"
    except Exception:  # noqa: BLE001 - просто откатываемся на cp866
        return "cp866"


def _decode(data: bytes) -> str:
    return data.decode(_oem_encoding(), errors="replace").strip()


def _run(args: list[str]) -> subprocess.CompletedProcess[bytes]:
    try:
        return subprocess.run(
            args,
            capture_output=True,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError as exc:
        raise AutomationError(f"Не удалось запустить {args[0]}: {exc}") from exc


def task_exists(name: str) -> bool:
    if not is_windows():
        return False
    result = _run(["schtasks", "/Query", "/TN", name])
    return result.returncode == 0


def _create_task(name: str, command: str, schedule: list[str]) -> None:
    _require_windows()
    args = [
        "schtasks",
        "/Create",
        "/TN",
        name,
        "/TR",
        command,
        "/F",
        "/RL",
        "LIMITED",
        *schedule,
    ]
    result = _run(args)
    if result.returncode != 0:
        detail = _decode(result.stderr) or _decode(result.stdout)
        raise AutomationError(
            f"Планировщик не создал задачу «{name}»: {detail or 'неизвестная ошибка'}"
        )


def delete_task(name: str) -> bool:
    """Удаляет задачу. Возвращает True, если она существовала."""
    if not is_windows() or not task_exists(name):
        return False
    result = _run(["schtasks", "/Delete", "/TN", name, "/F"])
    if result.returncode != 0:
        detail = _decode(result.stderr) or _decode(result.stdout)
        raise AutomationError(f"Не удалось удалить задачу «{name}»: {detail}")
    return True


def _startup_dir() -> Path:
    appdata = os.environ.get("APPDATA")
    if not appdata:
        raise AutomationError("Не найдена папка %APPDATA% пользователя.")
    return (
        Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
    )


def autostart_file() -> Path:
    return _startup_dir() / "Tascam Notes.vbs"


def autostart_enabled() -> bool:
    try:
        return is_windows() and autostart_file().is_file()
    except AutomationError:
        return False


def enable_autostart(config_path: Path) -> None:
    """Кладёт скрытый запуск GUI в автозагрузку пользователя.

    Планировщик Windows для ONLOGON требует прав администратора, поэтому
    используем папку Startup и VBS-скрипт без окна консоли.
    """
    _require_windows()
    target = autostart_file()
    python = _pythonw()
    main = project_root() / "main.py"
    if main.is_file():
        command = f'"{python}" "{main}" gui -c "{config_path}"'
    else:
        command = f'"{python}" -m tascam_notes gui -c "{config_path}"'
    escaped = command.replace('"', '""')
    script = (
        'Set shell = CreateObject("WScript.Shell")\r\n'
        f'shell.Run "{escaped}", 0, False\r\n'
    )
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        # WSH читает Unicode только при наличии BOM — пишем UTF-16 LE.
        target.write_text(script, encoding="utf-16")
    except OSError as exc:
        raise AutomationError(f"Не удалось включить автозапуск: {exc}") from exc


def disable_autostart() -> bool:
    try:
        target = autostart_file()
    except AutomationError:
        return False
    if not target.is_file():
        return False
    try:
        target.unlink()
    except OSError as exc:
        raise AutomationError(f"Не удалось отключить автозапуск: {exc}") from exc
    return True


def enable_autosync(
    interval_minutes: int,
    config_path: Path,
    *,
    full_cycle: bool = True,
) -> None:
    """Каждые N минут забирать новые записи и обрабатывать их."""
    if not 1 <= interval_minutes <= 1440:
        raise AutomationError("Интервал должен быть от 1 до 1440 минут.")
    delete_task(TASK_SYNC)
    action = "run" if full_cycle else "sync"
    runner = _hidden_runner(action, config_path, "auto-sync.vbs")
    _create_task(
        TASK_SYNC,
        f'"wscript.exe" "{runner}"',
        ["/SC", "MINUTE", "/MO", str(interval_minutes)],
    )


def disable_autosync() -> bool:
    removed = delete_task(TASK_SYNC)
    try:
        (_runner_dir() / "auto-sync.vbs").unlink(missing_ok=True)
    except OSError:
        pass
    return removed


def task_status(name: str) -> TaskStatus | None:
    """Статус задачи или None, если её нет (или мы не в Windows)."""
    if not is_windows() or not task_exists(name):
        return None
    script = (
        "[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new(); "
        f"$t = Get-ScheduledTask -TaskName '{name}' -ErrorAction Stop; "
        "$i = $t | Get-ScheduledTaskInfo; "
        "$next = if ($i.NextRunTime) "
        "{ $i.NextRunTime.ToString('yyyy-MM-dd HH:mm:ss') } else { '' }; "
        "$last = if ($i.LastRunTime) "
        "{ $i.LastRunTime.ToString('yyyy-MM-dd HH:mm:ss') } else { '' }; "
        "[pscustomobject]@{ State = $t.State.ToString(); "
        "NextRunTime = $next; LastRunTime = $last; "
        "LastTaskResult = $i.LastTaskResult } | ConvertTo-Json -Compress"
    )
    result = _run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script])
    if result.returncode != 0:
        return TaskStatus(name)
    try:
        data = json.loads(result.stdout.decode("utf-8", errors="replace"))
    except json.JSONDecodeError:
        return TaskStatus(name)
    last_result = data.get("LastTaskResult")
    return TaskStatus(
        name=name,
        state=str(data.get("State") or ""),
        next_run=str(data.get("NextRunTime") or ""),
        last_run=str(data.get("LastRunTime") or ""),
        last_result=int(last_result) if last_result is not None else None,
    )
