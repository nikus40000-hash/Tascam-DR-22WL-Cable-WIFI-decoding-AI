from __future__ import annotations

import unittest

from tascam_notes.paths import (
    format_duration,
    format_timestamp,
    human_size,
    render_template,
    sanitize_filename,
    slugify,
    translit,
)


class PathsTest(unittest.TestCase):
    def test_translit_and_slug(self) -> None:
        self.assertEqual(translit("Привет"), "privet")
        self.assertEqual(slugify("Встреча с командой"), "vstrecha-s-komandoy")
        self.assertEqual(slugify("  ...  "), "audio-note")
        self.assertLessEqual(len(slugify("очень длинный текст " * 20)), 60)

    def test_sanitize(self) -> None:
        self.assertEqual(sanitize_filename('a:b/c*d?e"f<g>h|i'), "a b c d e f g h i")
        self.assertEqual(sanitize_filename("con"), "_con")
        self.assertEqual(sanitize_filename("  .  "), "audio-note")
        self.assertEqual(sanitize_filename("имя. "), "имя")

    def test_duration_format(self) -> None:
        self.assertEqual(format_duration(0), "00:00:00")
        self.assertEqual(format_duration(2712), "00:45:12")
        self.assertEqual(format_duration(3661), "01:01:01")
        self.assertEqual(format_timestamp(75), "00:01:15")

    def test_template(self) -> None:
        values = {"date": "2025-01-15", "time": "14-30", "title": "Встреча"}
        self.assertEqual(
            render_template("{{date}} {{time}} - {{title}}", values),
            "2025-01-15 14-30 - Встреча",
        )
        self.assertEqual(render_template("{{missing}}", values), "{{missing}}")

    def test_human_size(self) -> None:
        self.assertEqual(human_size(512), "512 Б")
        self.assertEqual(human_size(2048), "2.0 КБ")
        self.assertEqual(human_size(5 * 1024 * 1024), "5.0 МБ")


if __name__ == "__main__":
    unittest.main()
