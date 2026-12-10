from __future__ import annotations

import json
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tascam_notes.automation import (
    TASK_SYNC,
    AutomationError,
    TaskStatus,
    _hidden_runner,
    autostart_enabled,
    autostart_file,
    disable_autostart,
    disable_autosync,
    enable_autostart,
    enable_autosync,
    task_status,
)


def _completed(stdout: bytes = b"", code: int = 0) -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(
        args=[], returncode=code, stdout=stdout, stderr=b""
    )


class AutomationTest(unittest.TestCase):
    def test_hidden_runner_is_unicode_vbs(self) -> None:
        with TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "main.py").write_text("", encoding="utf-8")
            with (
                patch("tascam_notes.automation.is_windows", return_value=True),
                patch("tascam_notes.automation.project_root", return_value=root),
                patch("tascam_notes.automation._runner_dir", return_value=root),
                patch(
                    "tascam_notes.automation._pythonw",
                    return_value=Path("C:/Python/pythonw.exe"),
                ),
            ):
                runner = _hidden_runner("run", root / "config.toml", "auto-sync.vbs")
            data = runner.read_bytes()
            self.assertTrue(data.startswith(b"\xff\xfe"))
            text = data.decode("utf-16")
            self.assertIn("shell.Run", text)
            self.assertIn(" run -c ", text)
            self.assertIn("pythonw.exe", text)
            self.assertIn("CurrentDirectory", text)

    def test_enable_autosync_schedules_minutes(self) -> None:
        runner = Path("C:/runner.vbs")
        with (
            patch("tascam_notes.automation.is_windows", return_value=True),
            patch("tascam_notes.automation.delete_task") as delete,
            patch("tascam_notes.automation._create_task") as create,
            patch(
                "tascam_notes.automation._hidden_runner", return_value=runner
            ) as hidden,
        ):
            enable_autosync(20, Path("config.toml"))
        hidden.assert_called_once_with("run", Path("config.toml"), "auto-sync.vbs")
        delete.assert_called_once_with(TASK_SYNC)
        create.assert_called_once_with(
            TASK_SYNC,
            f'"wscript.exe" "{runner}"',
            ["/SC", "MINUTE", "/MO", "20"],
        )

    def test_enable_autosync_sync_only(self) -> None:
        with (
            patch("tascam_notes.automation.is_windows", return_value=True),
            patch("tascam_notes.automation.delete_task"),
            patch("tascam_notes.automation._create_task"),
            patch(
                "tascam_notes.automation._hidden_runner",
                return_value=Path("C:/runner.vbs"),
            ) as hidden,
        ):
            enable_autosync(15, Path("config.toml"), full_cycle=False)
        hidden.assert_called_once_with("sync", Path("config.toml"), "auto-sync.vbs")

    def test_enable_autosync_rejects_bad_interval(self) -> None:
        with self.assertRaisesRegex(AutomationError, "1 до 1440"):
            enable_autosync(0, Path("config.toml"))

    def test_task_status_parses_json(self) -> None:
        payload = json.dumps(
            {
                "State": "Ready",
                "NextRunTime": "2026-12-08 17:00:00",
                "LastRunTime": "1999-11-30 00:00:00",
                "LastTaskResult": 267011,
            }
        ).encode("utf-8")
        with (
            patch("tascam_notes.automation.is_windows", return_value=True),
            patch("tascam_notes.automation.task_exists", return_value=True),
            patch("tascam_notes.automation._run", return_value=_completed(payload)),
        ):
            status = task_status(TASK_SYNC)
        assert status is not None
        self.assertEqual(status.state, "Ready")
        self.assertEqual(status.next_run, "2026-12-08 17:00:00")
        self.assertTrue(status.never_ran)
        self.assertTrue(status.ok)
        self.assertIn("следующий запуск", status.describe())

    def test_task_status_missing(self) -> None:
        with (
            patch("tascam_notes.automation.is_windows", return_value=True),
            patch("tascam_notes.automation.task_exists", return_value=False),
        ):
            self.assertIsNone(task_status(TASK_SYNC))

    def test_status_never_ran_property(self) -> None:
        status = TaskStatus(TASK_SYNC, state="Ready", last_result=267011)
        self.assertTrue(status.never_ran)
        self.assertTrue(status.ok)
        status = TaskStatus(TASK_SYNC, state="Ready", last_result=1)
        self.assertFalse(status.ok)

    def test_autostart_file_created_and_removed(self) -> None:
        with TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "main.py").write_text("", encoding="utf-8")
            appdata = root / "appdata"
            with (
                patch.dict("os.environ", {"APPDATA": str(appdata)}),
                patch("tascam_notes.automation.is_windows", return_value=True),
                patch("tascam_notes.automation.project_root", return_value=root),
                patch(
                    "tascam_notes.automation._pythonw",
                    return_value=Path("C:/Python/pythonw.exe"),
                ),
            ):
                enable_autostart(root / "config.toml")
                target = autostart_file()
                self.assertTrue(target.is_file())
                self.assertTrue(autostart_enabled())
                data = target.read_bytes()
                self.assertTrue(data.startswith(b"\xff\xfe"))
                text = data.decode("utf-16")
                self.assertIn("gui -c", text)
                self.assertIn("pythonw.exe", text)
                self.assertTrue(disable_autostart())
                self.assertFalse(target.is_file())
                self.assertFalse(disable_autostart())

    def test_autostart_requires_windows(self) -> None:
        with (
            patch("tascam_notes.automation.is_windows", return_value=False),
            self.assertRaisesRegex(AutomationError, "только для Windows"),
        ):
            enable_autostart(Path("config.toml"))

    def test_disable_autosync_removes_runner(self) -> None:
        with TemporaryDirectory() as temp:
            root = Path(temp)
            runner = root / "auto-sync.vbs"
            runner.write_text("x", encoding="utf-8")
            with (
                patch("tascam_notes.automation._runner_dir", return_value=root),
                patch(
                    "tascam_notes.automation.delete_task", return_value=True
                ) as delete,
            ):
                self.assertTrue(disable_autosync())
            delete.assert_called_once_with(TASK_SYNC)
            self.assertFalse(runner.exists())


if __name__ == "__main__":
    unittest.main()
