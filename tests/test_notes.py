from __future__ import annotations

import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from tascam_notes.models import Recording, RelatedNote, Segment, Transcript
from tascam_notes.notes import (
    build_note,
    collect_tags,
    derive_title,
    filename_for,
    related_notes,
    write_note,
)

from .helpers import make_config


def _recording(**overrides) -> Recording:
    defaults: dict = {
        "id": 1,
        "source_path": "MUSIC/REC_0042.WAV",
        "file_name": "REC_0042.WAV",
        "size": 12345,
        "sha256": "a" * 64,
        "recorded_at": datetime(2025, 1, 15, 14, 30),
        "duration": 2712,
    }
    defaults.update(overrides)
    return Recording(**defaults)


def _transcript() -> Transcript:
    return Transcript(
        text="Встреча началась. Обсудили план работ. Назначили ответственных.",
        language="ru",
        duration=2712,
        segments=[
            Segment(0.0, 12.5, "Встреча началась, все подключились."),
            Segment(12.5, 95.0, "Обсудили план работ на квартал."),
            Segment(95.0, 210.0, "Назначили ответственных и сроки."),
        ],
        backend="demo",
        model="demo",
    )


class NotesTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.cfg = make_config(self.root)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_frontmatter_and_body(self) -> None:
        filename, content = build_note(
            self.cfg,
            _recording(),
            _transcript(),
            related=[RelatedNote("2025-01-15 10-00 - План", "План на квартал")],
            archive_path=Path("C:/Archive/2025/01/REC_0042.WAV"),
        )
        self.assertTrue(filename.endswith(".md"))
        self.assertNotIn(":", filename)
        self.assertIn("2025-01-15", filename)
        self.assertIn("date: 2025-01-15", content)
        self.assertIn('time: "14:30"', content)
        self.assertIn('duration: "00:45:12"', content)
        self.assertIn('source_file: "REC_0042.WAV"', content)
        self.assertIn('device: "Tascam DR-22WL"', content)
        self.assertIn('type: "audio-note"', content)
        self.assertIn("  - recording", content)
        self.assertIn("  - meeting", content)  # ключевое слово «Встреча»
        self.assertIn('language: "ru"', content)
        self.assertIn('transcribed_with: "demo/demo"', content)
        self.assertIn("## Начало записи", content)
        self.assertIn("## Расшифровка", content)
        self.assertIn("**00:00:00** Встреча началась", content)
        self.assertIn("**00:01:35**", content)
        self.assertIn("## Связи", content)
        self.assertIn("[[2025-01-15 10-00 - План]]", content)
        self.assertIn("sha256:", content)
        self.assertIn("segments: 3", content)

    def test_diarization_todo_callout(self) -> None:
        self.cfg.whisper.diarization = True
        _, content = build_note(self.cfg, _recording(), _transcript())
        self.assertIn("Диаризация (TODO)", content)

    def test_timestamps_table_and_embed(self) -> None:
        self.cfg.obsidian.timestamps_table = True
        self.cfg.obsidian.embed_audio = True
        self.cfg.obsidian.audio_link_prefix = "Attachments/"
        _, content = build_note(
            self.cfg,
            _recording(),
            _transcript(),
            archive_path=Path("C:/Archive/REC_0042.WAV"),
        )
        self.assertIn("| 00:00:00 | Встреча", content)
        self.assertIn("![[Attachments/REC_0042.WAV]]", content)

    def test_title_fallback_and_truncation(self) -> None:
        empty = Transcript(text="", language="ru", duration=5, segments=[])
        title = derive_title(_recording(), empty)
        self.assertEqual(title, "Запись 2025-01-15 14:30")

        long = Transcript(
            text="",
            language="ru",
            duration=5,
            segments=[Segment(0, 5, "Очень длинная фраза " * 20)],
        )
        title = derive_title(_recording(), long)
        self.assertLessEqual(len(title), 73)
        self.assertTrue(title.endswith("…"))

    def test_tags_dedupe(self) -> None:
        tags = collect_tags(self.cfg, _recording(), _transcript())
        self.assertEqual(tags.count("recording"), 1)
        self.assertIn("meeting", tags)

    def test_filename_template(self) -> None:
        self.cfg.obsidian.filename_template = "{{date}}_{{slug}}"
        name = filename_for(self.cfg, _recording(), "Встреча с командой")
        self.assertEqual(name, "2025-01-15_vstrecha-s-komandoy.md")

    def test_write_note_is_idempotent(self) -> None:
        target = self.root / "vault" / "note.md"
        self.assertEqual(write_note(target, "text"), "written")
        self.assertEqual(write_note(target, "text"), "unchanged")
        self.assertEqual(write_note(target, "other"), "exists")
        self.assertEqual(target.read_text(encoding="utf-8"), "text")
        self.assertEqual(write_note(target, "other", force=True), "written")
        self.assertEqual(target.read_text(encoding="utf-8"), "other")

    def test_related_notes_reads_titles(self) -> None:
        first = self.root / "vault" / "first.md"
        first.parent.mkdir(parents=True, exist_ok=True)
        first.write_text('---\ntitle: "Первая заметка"\n---\n', encoding="utf-8")
        other = _recording(id=2, note_path=str(first))
        related = related_notes(_recording(), [other, _recording()])
        self.assertEqual(len(related), 1)
        self.assertEqual(related[0].stem, "first")
        self.assertEqual(related[0].title, "Первая заметка")


if __name__ == "__main__":
    unittest.main()
