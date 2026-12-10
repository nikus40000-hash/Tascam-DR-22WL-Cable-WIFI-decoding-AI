from __future__ import annotations

import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from tascam_notes.db import Database
from tascam_notes.models import STATUS_COPIED
from tascam_notes.wifi import WifiFile
from tascam_notes.wifi_sync import sync_over_wifi

from .helpers import make_config, write_wav_with_bext
from .test_wifi import FakeDeviceServer


class WifiSyncTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.cfg = make_config(self.root)
        self.db = Database(self.cfg.app.state_db)
        source = write_wav_with_bext(self.root / "source.wav", seconds=1.0)
        self.data = source.read_bytes()
        self.file = WifiFile(2, "150328_0012.wav", len(self.data))
        self.server = FakeDeviceServer(self.file, self.data)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_address[1]

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.temp.cleanup()

    def _sync(self, **kwargs):
        return sync_over_wifi(
            self.cfg,
            self.db,
            host="127.0.0.1",
            port=self.port,
            timeout=5,
            **kwargs,
        )

    def test_download_and_archive(self) -> None:
        report = self._sync()
        self.assertEqual(report.listed, 1)
        self.assertEqual(report.downloaded, 1)
        self.assertEqual(report.errors, [])
        assert report.sync is not None
        self.assertEqual(report.sync.copied_count, 1)
        row = self.db.get_by_source("MUSIC/150328_0012.wav")
        assert row is not None
        self.assertEqual(row.status, STATUS_COPIED)
        assert row.archive_path is not None
        archive = Path(row.archive_path)
        self.assertTrue(archive.is_file())
        self.assertEqual(archive.read_bytes(), self.data)

    def test_second_sync_skips_known_file(self) -> None:
        self._sync()
        report = self._sync()
        self.assertEqual(report.downloaded, 0)
        self.assertEqual(report.skipped, 1)
        assert report.sync is not None
        self.assertEqual(report.sync.scanned, 0)

    def test_skips_by_archive_name_after_db_loss(self) -> None:
        first = self._sync()
        assert first.sync is not None
        self.assertEqual(first.downloaded, 1)
        state = Path(self.cfg.app.state_db)
        state.unlink()
        self.db = Database(self.cfg.app.state_db)
        report = self._sync()
        self.assertEqual(report.downloaded, 0)
        self.assertEqual(report.skipped, 1)
        assert report.sync is not None
        self.assertEqual(report.sync.scanned, 0)

    def test_dry_run_does_not_download(self) -> None:
        report = self._sync(dry_run=True)
        self.assertEqual(report.pending, ["MUSIC/150328_0012.wav"])
        self.assertEqual(report.downloaded, 0)
        self.assertIsNone(self.db.get_by_source("MUSIC/150328_0012.wav"))
        self.assertFalse((self.root / "archive").exists())


if __name__ == "__main__":
    unittest.main()
