from __future__ import annotations

import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from tascam_notes.audio import ensure_ffmpeg_on_path
from tascam_notes.config import ConfigError
from tascam_notes.transcribe import create_transcriber, normalize_language

from .helpers import make_config, write_wav


class FfmpegShimTest(unittest.TestCase):
    def test_creates_predictable_name(self) -> None:
        with TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "ffmpeg-win-x86_64-v9.exe"
            source.write_bytes(b"MZ fake ffmpeg")
            shim_dir = root / "bin"
            expected = shim_dir / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
            with (
                mock.patch("tascam_notes.audio.find_ffmpeg", return_value=str(source)),
                mock.patch("tascam_notes.audio._shim_dir", return_value=shim_dir),
                mock.patch.dict(os.environ, {"PATH": ""}),
            ):
                result = ensure_ffmpeg_on_path()
                self.assertTrue(os.environ["PATH"].startswith(str(shim_dir)))
            self.assertEqual(result, str(expected))
            self.assertEqual(expected.read_bytes(), b"MZ fake ffmpeg")

    def test_missing_ffmpeg(self) -> None:
        with mock.patch("tascam_notes.audio.find_ffmpeg", return_value=None):
            self.assertIsNone(ensure_ffmpeg_on_path())


class TranscriberTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.cfg = make_config(self.root)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_normalize_language(self) -> None:
        self.assertIsNone(normalize_language("auto"))
        self.assertIsNone(normalize_language(""))
        self.assertIsNone(normalize_language(None))
        self.assertEqual(normalize_language(" RU "), "ru")

    def test_demo_transcriber_has_segments(self) -> None:
        audio = write_wav(self.root / "sample.wav", seconds=60.0)
        transcript = create_transcriber(self.cfg).transcribe(audio)
        self.assertEqual(transcript.backend, "demo")
        self.assertAlmostEqual(transcript.duration, 60.0, places=1)
        self.assertGreaterEqual(len(transcript.segments), 2)
        self.assertTrue(transcript.text)
        self.assertEqual(transcript.segments[0].start, 0.0)
        self.assertLess(transcript.segments[0].end, transcript.segments[-1].end + 0.001)

    def test_yandex_is_explicit_todo(self) -> None:
        self.cfg.whisper.backend = "yandex"
        with self.assertRaisesRegex(ConfigError, "TODO"):
            create_transcriber(self.cfg)

    def test_unknown_backend(self) -> None:
        self.cfg.whisper.backend = "magic"
        with self.assertRaisesRegex(ConfigError, "Неизвестный бэкенд"):
            create_transcriber(self.cfg)


if __name__ == "__main__":
    unittest.main()
