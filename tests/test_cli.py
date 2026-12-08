from __future__ import annotations

import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory

from tascam_notes.cli import main


class CliTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.config = self.root / "config.toml"
        self.config.write_text(
            "\n".join(
                [
                    "[device]",
                    'path = "auto"',
                    "",
                    "[archive]",
                    f"root = {json.dumps(str(self.root / 'archive'))}",
                    "",
                    "[whisper]",
                    'backend = "demo"',
                    'language = "ru"',
                    "",
                    "[obsidian]",
                    f"vault = {json.dumps(str(self.root / 'vault'))}",
                    'folder = "Recordings"',
                    "",
                    "[app]",
                    f"state_db = {json.dumps(str(self.root / 'state.db'))}",
                    f"log_file = {json.dumps(str(self.root / 'app.log'))}",
                ]
            ),
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        import logging

        for handler in list(logging.getLogger().handlers):
            logging.getLogger().removeHandler(handler)
            handler.close()
        self.temp.cleanup()

    def _run(self, *args: str) -> tuple[int, str]:
        out = io.StringIO()
        err = io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(list(args))
        return code, out.getvalue() + err.getvalue()

    def test_status_empty(self) -> None:
        code, output = self._run("status", "-c", str(self.config))
        self.assertEqual(code, 0)
        self.assertIn("Всего записей: 0", output)

    def test_doctor(self) -> None:
        code, output = self._run("doctor", "-c", str(self.config))
        self.assertEqual(code, 0, output)
        self.assertIn("[ OK ] Конфигурация", output)
        self.assertIn("Демо-бэкенд", output)

    def test_init_config(self) -> None:
        target = self.root / "nested" / "config.toml"
        code, output = self._run("init-config", "--path", str(target))
        self.assertEqual(code, 0, output)
        self.assertTrue(target.is_file())
        self.assertIn("[obsidian]", target.read_text(encoding="utf-8"))
        from tascam_notes.config import BACKENDS, load_config

        cfg = load_config(target)  # сгенерированный TOML должен быть валидным
        self.assertIn(cfg.whisper.backend, BACKENDS)
        self.assertTrue(cfg.whisper.model)
        self.assertIn("tascam-notes", str(cfg.app.state_db))
        code2, output2 = self._run("init-config", "--path", str(target))
        self.assertEqual(code2, 1)
        self.assertIn("уже существует", output2)

    def test_missing_config(self) -> None:
        code, output = self._run("status", "-c", str(self.root / "nope.toml"))
        self.assertEqual(code, 2)
        self.assertIn("конфигурации", output.lower())

    def test_cli_file_is_directly_runnable(self) -> None:
        """Отладчик часто запускает cli.py напрямую — не должно быть ImportError."""
        import subprocess
        import sys

        cli = Path(__file__).resolve().parents[1] / "src" / "tascam_notes" / "cli.py"
        result = subprocess.run(
            [sys.executable, str(cli), "--version"],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("tascam-notes", result.stdout)

    def test_gui_does_not_require_config(self) -> None:
        try:
            import tkinter  # noqa: F401
        except ImportError:
            self.skipTest("tkinter недоступен")
        from unittest.mock import patch

        from tascam_notes import gui as gui_module

        missing = self.root / "missing.toml"
        with patch.object(gui_module, "run_gui", return_value=0) as run:
            code, output = self._run("gui", "-c", str(missing))
        self.assertEqual(code, 0, output)
        run.assert_called_once_with(str(missing))

    def test_prune_requires_flag(self) -> None:
        code, output = self._run("prune-device", "-c", str(self.config))
        self.assertEqual(code, 2)
        self.assertIn("--confirm", output)

    def test_wifi_sync_process_builds_note(self) -> None:
        import threading

        from tascam_notes.wifi import WifiFile

        from .helpers import write_wav_with_bext
        from .test_wifi import FakeDeviceServer

        source = write_wav_with_bext(self.root / "source.wav", seconds=1.0)
        data = source.read_bytes()
        file = WifiFile(2, "150328_0012.wav", len(data))
        server = FakeDeviceServer(file, data)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            code, output = self._run(
                "wifi-sync",
                "-c",
                str(self.config),
                "--host",
                "127.0.0.1",
                "--port",
                str(server.server_address[1]),
                "--process",
            )
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

        self.assertEqual(code, 0, output)
        notes = list((self.root / "vault" / "Recordings").glob("*.md"))
        self.assertEqual(len(notes), 1, output)
        self.assertIn("transcribed_with", notes[0].read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
