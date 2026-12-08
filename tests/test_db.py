from __future__ import annotations

import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from tascam_notes.db import Database
from tascam_notes.models import (
    STATUS_COPIED,
    STATUS_NOTED,
    STATUS_TRANSCRIBED,
    Recording,
)


class DatabaseTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.db = Database(Path(self.temp.name) / "state.db")

    def tearDown(self) -> None:
        self.temp.cleanup()

    def _rec(self, name: str = "MUSIC/DR_0001.WAV", **fields) -> Recording:
        defaults: dict = {
            "source_path": name,
            "file_name": Path(name).name,
            "size": 100,
            "recorded_at": datetime(2025, 1, 15, 14, 30),
        }
        defaults.update(fields)
        return Recording(**defaults)

    def test_upsert_preserves_known_fields(self) -> None:
        rec = self.db.upsert_discovered(self._rec(sha256="abc"))
        self.assertIsNotNone(rec.id)
        updated = self.db.upsert_discovered(self._rec(size=200))
        self.assertEqual(updated.size, 200)
        self.assertEqual(updated.sha256, "abc")
        self.assertEqual(updated.recorded_at, datetime(2025, 1, 15, 14, 30))

    def test_update_and_pending_queries(self) -> None:
        rec = self.db.upsert_discovered(self._rec())
        assert rec.id is not None
        self.db.update(rec.id, archive_path="/archive/a.wav", status=STATUS_COPIED)
        pending = self.db.pending_transcription()
        self.assertEqual([item.source_path for item in pending], ["MUSIC/DR_0001.WAV"])

        self.db.update(rec.id, status=STATUS_TRANSCRIBED, transcript_path="/a.json")
        self.assertEqual(len(self.db.pending_notes()), 1)

        self.db.update(rec.id, status=STATUS_NOTED, note_path="/vault/a.md")
        self.assertEqual(self.db.pending_notes(), [])
        self.assertEqual(self.db.counts(), {STATUS_NOTED: 1})
        self.assertEqual(len(self.db.noted_on("2025-01-15")), 1)

    def test_get_by_sha_requires_archive(self) -> None:
        rec = self.db.upsert_discovered(self._rec(sha256="deadbeef"))
        self.assertIsNone(self.db.get_by_sha("deadbeef"))
        assert rec.id is not None
        self.db.update(rec.id, archive_path="/archive/a.wav")
        found = self.db.get_by_sha("deadbeef")
        self.assertIsNotNone(found)
        assert found is not None
        self.assertEqual(found.id, rec.id)

    def test_rejects_unknown_update_field(self) -> None:
        rec = self.db.upsert_discovered(self._rec())
        assert rec.id is not None
        with self.assertRaises(ValueError):
            self.db.update(rec.id, hacker="yes")


if __name__ == "__main__":
    unittest.main()
