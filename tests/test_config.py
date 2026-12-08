from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from tascam_notes.config import (
    ConfigError,
    config_from_dict,
    dump_config,
    load_config,
    save_config,
)


class ConfigTest(unittest.TestCase):
    def test_nested_build_and_paths(self) -> None:
        cfg = config_from_dict(
            {
                "archive": {"root": "~/TestArchive", "layout": "%Y"},
                "device": {"extensions": ["WAV", "mp3"], "folders": ["MUSIC"]},
                "whisper": {"backend": "demo", "language": "AUTO"},
            }
        )
        self.assertEqual(cfg.archive.layout, "%Y")
        self.assertTrue(str(cfg.archive.root).endswith("TestArchive"))
        self.assertEqual(cfg.device.extensions, [".wav", ".mp3"])
        self.assertEqual(cfg.whisper.language, "auto")

    def test_unknown_key(self) -> None:
        with self.assertRaisesRegex(ConfigError, "Неизвестные параметры"):
            config_from_dict({"device": {"bogus": 1}})

    def test_bad_backend(self) -> None:
        with self.assertRaisesRegex(ConfigError, "whisper.backend"):
            config_from_dict({"whisper": {"backend": "gpt-5"}})

    def test_bad_type(self) -> None:
        with self.assertRaises(ConfigError):
            config_from_dict({"whisper": {"beam_size": "пять"}})

    def test_bad_automation_interval(self) -> None:
        with self.assertRaisesRegex(ConfigError, "interval_minutes"):
            config_from_dict({"automation": {"interval_minutes": 0}})

    def test_load_toml(self) -> None:
        with TemporaryDirectory() as temp:
            path = Path(temp) / "config.toml"
            path.write_text(
                '[whisper]\nbackend = "demo"\nlanguage = "ru"\n\n'
                '[obsidian]\ntag_rules = { "встреч" = ["meeting"] }\n',
                encoding="utf-8",
            )
            cfg = load_config(path)
            self.assertEqual(cfg.whisper.backend, "demo")
            self.assertEqual(cfg.obsidian.tag_rules["встреч"], ["meeting"])
            self.assertEqual(cfg.config_path, path.resolve())

    def test_broken_toml(self) -> None:
        with TemporaryDirectory() as temp:
            path = Path(temp) / "config.toml"
            path.write_text("[whisper\nbackend = 1", encoding="utf-8")
            with self.assertRaisesRegex(ConfigError, "TOML"):
                load_config(path)

    def test_example_config_is_valid(self) -> None:
        example = Path(__file__).resolve().parents[1] / "config.example.toml"
        cfg = load_config(example)
        self.assertEqual(cfg.whisper.backend, "faster-whisper")
        self.assertIn("встреч", cfg.obsidian.tag_rules)
        self.assertFalse(cfg.obsidian.embed_audio)

    def test_save_config_round_trip(self) -> None:
        with TemporaryDirectory() as temp:
            source = config_from_dict(
                {
                    "archive": {"root": str(Path(temp) / "archive")},
                    "obsidian": {
                        "vault": str(Path(temp) / "vault"),
                        "tag_rules": {"встреч": ["meeting", "team"]},
                    },
                    "whisper": {"backend": "demo", "language": "ru"},
                }
            )
            target = Path(temp) / "nested" / "config.toml"
            saved = save_config(source, target)
            self.assertEqual(saved, target)
            self.assertTrue(target.is_file())

            loaded = load_config(target)
            self.assertEqual(loaded.archive.root, source.archive.root)
            self.assertEqual(loaded.obsidian.vault, source.obsidian.vault)
            self.assertEqual(loaded.obsidian.tag_rules["встреч"], ["meeting", "team"])
            self.assertEqual(loaded.whisper.backend, "demo")

    def test_dump_config_is_valid_toml(self) -> None:
        import tomllib

        cfg = config_from_dict({"whisper": {"backend": "demo"}})
        data = tomllib.loads(dump_config(cfg))
        self.assertEqual(data["whisper"]["backend"], "demo")
        self.assertIn("archive", data)
        self.assertEqual(data["automation"]["interval_minutes"], 15)
        self.assertFalse(data["automation"]["autostart"])


if __name__ == "__main__":
    unittest.main()
