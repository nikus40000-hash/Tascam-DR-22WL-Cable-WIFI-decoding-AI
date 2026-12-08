from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from tascam_notes.db import Database
from tascam_notes.models import STATUS_COPIED, STATUS_DUPLICATE, STATUS_PRUNED
from tascam_notes.sync import prune_device, sync

from .helpers import make_config, write_wav, write_wav_with_bext


class SyncTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.cfg = make_config(self.root)
        self.db = Database(self.cfg.app.state_db)
        self.device = self.root / "device"
        (self.device / "MUSIC").mkdir(parents=True)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_copy_verify_and_skip_second_time(self) -> None:
        source = write_wav_with_bext(self.device / "MUSIC" / "REC_0001.WAV")
        report = sync(self.cfg, self.db, root=self.device)
        self.assertEqual(report.scanned, 1)
        self.assertEqual(report.copied_count, 1)
        self.assertEqual(report.errors, [])

        archived = self.cfg.archive.root / "2025" / "01" / "REC_0001.WAV"
        self.assertTrue(archived.is_file())
        self.assertTrue(source.is_file(), "файл на диктофоне не должен удаляться")
        self.assertEqual(archived.read_bytes(), source.read_bytes())

        row = self.db.get_by_source("MUSIC/REC_0001.WAV")
        assert row is not None
        self.assertEqual(row.status, STATUS_COPIED)
        self.assertEqual(row.sha256, row.sha256.lower())
        self.assertEqual(len(row.sha256 or ""), 64)
        self.assertAlmostEqual(row.duration or 0, 2.0, places=2)

        second = sync(self.cfg, self.db, root=self.device)
        self.assertEqual(second.copied_count, 0)
        self.assertEqual(second.skipped, 1)

    def test_duplicate_content_is_not_copied_twice(self) -> None:
        first = write_wav(self.device / "MUSIC" / "REC_0001.WAV")
        second = write_wav(self.device / "MUSIC" / "REC_0001_copy.WAV")
        self.assertEqual(first.read_bytes(), second.read_bytes())
        report = sync(self.cfg, self.db, root=self.device)
        self.assertEqual(report.copied_count, 1)
        self.assertEqual(len(report.duplicates), 1)
        duplicate = self.db.get_by_source("MUSIC/REC_0001_copy.WAV")
        assert duplicate is not None
        self.assertEqual(duplicate.status, STATUS_DUPLICATE)
        self.assertTrue(Path(duplicate.archive_path or "").is_file())

    def test_same_name_different_content_gets_suffix(self) -> None:
        write_wav(self.device / "MUSIC" / "A" / "DR_0001.WAV", seconds=1.0)
        write_wav(self.device / "MUSIC" / "B" / "DR_0001.WAV", seconds=2.0)
        report = sync(self.cfg, self.db, root=self.device)
        self.assertEqual(report.copied_count, 2)
        archived = [path for path in self.cfg.archive.root.rglob("*.WAV")]
        names = [path.name for path in archived]
        self.assertIn("DR_0001.WAV", names)
        self.assertIn("DR_0001 (2).WAV", names)

    def test_prune_requires_confirmation_and_keeps_archive(self) -> None:
        write_wav_with_bext(self.device / "MUSIC" / "REC_0001.WAV")
        sync(self.cfg, self.db, root=self.device)
        with self.assertRaises(RuntimeError):
            prune_device(self.cfg, self.db, confirm=False, root=self.device)

        deleted = prune_device(self.cfg, self.db, confirm=True, root=self.device)
        self.assertEqual(deleted, ["MUSIC/REC_0001.WAV"])
        self.assertFalse((self.device / "MUSIC" / "REC_0001.WAV").exists())
        self.assertTrue(
            (self.cfg.archive.root / "2025" / "01" / "REC_0001.WAV").is_file()
        )
        row = self.db.get_by_source("MUSIC/REC_0001.WAV")
        assert row is not None
        self.assertEqual(row.status, STATUS_PRUNED)

    def test_dry_run_copies_nothing(self) -> None:
        write_wav(self.device / "MUSIC" / "REC_0001.WAV")
        report = sync(self.cfg, self.db, root=self.device, dry_run=True)
        self.assertEqual(report.copied_count, 1)
        self.assertEqual(self.db.list(), [])
        self.assertFalse((self.cfg.archive.root / "2025").exists())


if __name__ == "__main__":
    unittest.main()
