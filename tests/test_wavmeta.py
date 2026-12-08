from __future__ import annotations

import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from tascam_notes.wavmeta import inspect_wav, parse_filename_datetime

from .helpers import write_wav, write_wav_with_bext


class WavMetaTest(unittest.TestCase):
    def test_plain_wav_duration(self) -> None:
        with TemporaryDirectory() as temp:
            path = write_wav(Path(temp) / "test.wav", seconds=1.5)
            info = inspect_wav(path)
            self.assertIsNotNone(info)
            assert info is not None
            self.assertAlmostEqual(info.duration, 1.5, places=2)
            self.assertEqual(info.sample_rate, 8000)
            self.assertEqual(info.channels, 1)

    def test_bext_recording_date(self) -> None:
        moment = datetime(2024, 12, 31, 23, 59, 58)
        with TemporaryDirectory() as temp:
            path = write_wav_with_bext(Path(temp) / "bext.wav", recorded_at=moment)
            info = inspect_wav(path)
            self.assertIsNotNone(info)
            assert info is not None
            self.assertEqual(info.recorded_at, moment)
            self.assertAlmostEqual(info.duration, 2.0, places=2)

    def test_not_a_wav(self) -> None:
        with TemporaryDirectory() as temp:
            path = Path(temp) / "fake.wav"
            path.write_bytes(b"not a riff file")
            self.assertIsNone(inspect_wav(path))

    def test_filename_dates(self) -> None:
        self.assertEqual(
            parse_filename_datetime("250115_143012.WAV"),
            datetime(2025, 1, 15, 14, 30, 12),
        )
        self.assertEqual(
            parse_filename_datetime("2025-01-15_14-30-12.wav"),
            datetime(2025, 1, 15, 14, 30, 12),
        )
        self.assertEqual(
            parse_filename_datetime("meeting_2025-01-15.wav"),
            datetime(2025, 1, 15, 0, 0, 0),
        )
        self.assertIsNone(parse_filename_datetime("DR_0042.WAV"))


if __name__ == "__main__":
    unittest.main()
