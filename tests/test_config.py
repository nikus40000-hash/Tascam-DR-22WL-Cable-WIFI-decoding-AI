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
        self.assertEqual(data["wifi"]["host"], "192.168.1.1")
        self.assertEqual(data["wifi"]["port"], 8010)
        self.assertTrue(data["wifi"]["autodiscover"])
        self.assertTrue(data["llm"]["sort_by_topic"])
        self.assertTrue(data["llm"]["add_tags"])
        self.assertEqual(data["app"]["theme"], "light")
        self.assertTrue(data["app"]["close_to_tray"])

    def test_wifi_section(self) -> None:
        cfg = config_from_dict({"wifi": {"host": "auto", "port": 8011}})
        self.assertEqual(cfg.wifi.host, "auto")
        self.assertEqual(cfg.wifi.port, 8011)
        self.assertTrue(cfg.wifi.autodiscover)

    def test_wifi_validation(self) -> None:
        with self.assertRaisesRegex(ConfigError, "wifi.port"):
            config_from_dict({"wifi": {"port": 70000}})
        with self.assertRaisesRegex(ConfigError, "wifi.host"):
            config_from_dict({"wifi": {"host": "  "}})
        with self.assertRaisesRegex(ConfigError, "wifi.timeout"):
            config_from_dict({"wifi": {"timeout": 0}})

    def test_theme_validation(self) -> None:
        cfg = config_from_dict({"app": {"theme": "dark"}})
        self.assertEqual(cfg.app.theme, "dark")
        with self.assertRaisesRegex(ConfigError, "app.theme"):
            config_from_dict({"app": {"theme": "neon"}})

    def test_llm_prompt_fields(self) -> None:
        cfg = config_from_dict(
            {
                "llm": {
                    "notes_prompt": "деловой стиль",
                    "sort_by_topic": False,
                }
            }
        )
        self.assertEqual(cfg.llm.notes_prompt, "деловой стиль")
        self.assertFalse(cfg.llm.sort_by_topic)


if __name__ == "__main__":
    unittest.main()
