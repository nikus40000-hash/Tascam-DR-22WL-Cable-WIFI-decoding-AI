from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tascam_notes.db import Database
from tascam_notes.llm import Enrichment
from tascam_notes.models import STATUS_NOTED, STATUS_TRANSCRIBED
from tascam_notes.pipeline import build_pending_notes, run_all, transcribe_pending
from tascam_notes.sync import sync

from .helpers import make_config, write_wav_with_bext


class PipelineTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.cfg = make_config(self.root)
        self.db = Database(self.cfg.app.state_db)
        self.device = self.root / "device"
        (self.device / "MUSIC").mkdir(parents=True)
        write_wav_with_bext(self.device / "MUSIC" / "REC_0001.WAV", seconds=2.0)
        write_wav_with_bext(self.device / "MUSIC" / "REC_0002.WAV", seconds=3.0)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_full_cycle_and_idempotency(self) -> None:
        sync_report, transcribe_report, notes_report = run_all(
            self.cfg, self.db, root=self.device
        )
        self.assertEqual(sync_report.copied_count, 2)
        self.assertEqual(transcribe_report.transcribed, 2)
        self.assertEqual(notes_report.notes_written, 2)
        self.assertEqual(notes_report.errors, [])
        self.assertEqual(self.db.counts(), {STATUS_NOTED: 2})

        archive = self.cfg.archive.root / "2025" / "01"
        self.assertEqual(len(list(archive.glob("*.transcript.json"))), 2)

        notes_dir = self.cfg.obsidian.vault / "Recordings"
        notes = sorted(notes_dir.glob("*.md"))
        self.assertEqual(len(notes), 2)
        text = "\n".join(note.read_text(encoding="utf-8") for note in notes)
        self.assertIn("date: 2025-01-15", text)
        self.assertIn('type: "audio-note"', text)
        self.assertIn("## Расшифровка", text)
        self.assertIn("## Связи", text)
        self.assertIn("[[", text)  # ссылка на заметку за тот же день

        # Повторный запуск ничего не дублирует.
        sync2, transcribe2, notes2 = run_all(self.cfg, self.db, root=self.device)
        self.assertEqual(sync2.copied_count, 0)
        self.assertEqual(sync2.skipped, 2)
        self.assertEqual(transcribe2.transcribed, 0)
        self.assertEqual(notes2.notes_written, 0)
        self.assertEqual(len(list(notes_dir.glob("*.md"))), 2)

    def test_force_rebuilds_without_duplicates(self) -> None:
        run_all(self.cfg, self.db, root=self.device)
        _, transcribe_report, notes_report = run_all(
            self.cfg, self.db, root=self.device, force=True
        )
        self.assertEqual(transcribe_report.transcribed, 2)
        self.assertEqual(notes_report.errors, [])
        self.assertEqual(
            len(list((self.cfg.obsidian.vault / "Recordings").glob("*.md"))), 2
        )

    def test_dry_run_does_not_transcribe(self) -> None:
        sync_report, transcribe_report, notes_report = run_all(
            self.cfg, self.db, root=self.device, dry_run=True
        )
        self.assertEqual(sync_report.copied_count, 2)
        self.assertEqual(transcribe_report.transcribed, 0)
        self.assertEqual(notes_report.notes_written, 0)
        self.assertEqual(self.db.list(), [])
        self.assertFalse((self.cfg.obsidian.vault / "Recordings").exists())

    def test_only_filter(self) -> None:
        sync(self.cfg, self.db, root=self.device)
        report = transcribe_pending(self.cfg, self.db, only="REC_0002")
        self.assertEqual(report.transcribed, 1)
        rows = self.db.list()
        done = [row for row in rows if row.transcript_path]
        self.assertEqual(len(done), 1)
        self.assertIn("REC_0002", done[0].file_name)

    def test_duplicates_do_not_create_extra_notes(self) -> None:
        source = self.device / "MUSIC" / "REC_0001.WAV"
        (self.device / "MUSIC" / "REC_0001_copy.WAV").write_bytes(source.read_bytes())
        sync_report, transcribe_report, notes_report = run_all(
            self.cfg, self.db, root=self.device
        )
        self.assertEqual(sync_report.copied_count, 2)
        self.assertEqual(len(sync_report.duplicates), 1)
        self.assertEqual(transcribe_report.transcribed, 2)
        self.assertEqual(notes_report.notes_written, 2)

        run_all(self.cfg, self.db, root=self.device, force=True)
        notes = list((self.cfg.obsidian.vault / "Recordings").glob("*.md"))
        self.assertEqual(len(notes), 2)

    def test_missing_sidecar_is_reported(self) -> None:
        run_all(self.cfg, self.db, root=self.device)
        record = self.db.list()[0]
        Path(record.transcript_path or "").unlink()
        # Помечаем запись как ожидающую заметку вручную.
        assert record.id is not None
        self.db.update(record.id, status=STATUS_TRANSCRIBED)
        report = build_pending_notes(self.cfg, self.db)
        self.assertEqual(len(report.errors), 1)

    def test_notes_are_sorted_into_topic_folders(self) -> None:
        sync(self.cfg, self.db, root=self.device)
        transcribe_pending(self.cfg, self.db)
        self.cfg.llm.enabled = True
        enrichment = Enrichment(topic="Работа", model="test-model")
        with patch("tascam_notes.pipeline.enrich", return_value=enrichment):
            report = build_pending_notes(self.cfg, self.db)
        self.assertEqual(report.notes_written, 2)
        topic_dir = self.cfg.obsidian.vault / "Recordings" / "Работа"
        self.assertEqual(len(list(topic_dir.glob("*.md"))), 2)
        self.assertEqual(
            len(list((self.cfg.obsidian.vault / "Recordings").glob("*.md"))), 0
        )


if __name__ == "__main__":
    unittest.main()
