from __future__ import annotations

import json
import threading
import unittest
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Self

from tascam_notes.config import ConfigError, config_from_dict
from tascam_notes.llm import (
    Enrichment,
    LlmError,
    OllamaClient,
    build_prompt,
    enrich,
    list_models,
    merge_tags,
    normalize_tag,
    parse_response,
)
from tascam_notes.models import Recording, Segment, Transcript
from tascam_notes.notes import build_note, topic_folder


def make_recording() -> Recording:
    return Recording(
        source_path="MUSIC/150328_0012.wav",
        file_name="150328_0012.wav",
        size=1024,
        recorded_at=datetime(2015, 3, 28, 17, 38, 48),
    )


def make_transcript() -> Transcript:
    return Transcript(
        text="Обсуждали бюджет проекта и сроки сдачи.",
        language="ru",
        duration=125.0,
        segments=[
            Segment(0.0, 4.0, "Обсуждали бюджет проекта."),
            Segment(4.0, 9.0, "И сроки сдачи."),
        ],
        backend="faster-whisper",
        model="small",
    )


class FakeOllamaHandler(BaseHTTPRequestHandler):
    response_content = ""

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length))
        assert self.path == "/api/chat"
        assert body["model"] == "test-model"
        assert body["stream"] is False
        payload = json.dumps(
            {"message": {"role": "assistant", "content": self.response_content}}
        ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args: object) -> None:
        return None


class FakeOllama:
    def __init__(self, content: str) -> None:
        handler = type("Handler", (FakeOllamaHandler,), {"response_content": content})
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def __enter__(self) -> Self:
        self.thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


class PromptTest(unittest.TestCase):
    def test_prompt_contains_metadata_and_text(self) -> None:
        prompt = build_prompt(make_recording(), make_transcript())
        self.assertIn("150328_0012.wav", prompt)
        self.assertIn("2015-03-28 17:38", prompt)
        self.assertIn("Обсуждали бюджет", prompt)
        self.assertIn("JSON", prompt)

    def test_prompt_truncates(self) -> None:
        transcript = make_transcript()
        transcript.text = "слово " * 5000
        prompt = build_prompt(make_recording(), transcript, max_chars=200)
        self.assertIn("…", prompt)
        self.assertLess(len(prompt), 1200)

    def test_prompt_with_instructions_and_topic(self) -> None:
        prompt = build_prompt(
            make_recording(),
            make_transcript(),
            instructions="деловой стиль, список задач в конце",
        )
        self.assertIn("деловой стиль, список задач в конце", prompt)
        self.assertIn('"topic"', prompt)
        self.assertIn("папки", prompt)

    def test_prompt_without_topic(self) -> None:
        prompt = build_prompt(make_recording(), make_transcript(), want_topic=False)
        self.assertNotIn('"topic"', prompt)


class ParseTest(unittest.TestCase):
    def test_plain_json(self) -> None:
        result = parse_response(
            '{"title": "Бюджет", "summary": "Коротко.", "tags": ["работа", "#план"]}'
        )
        self.assertEqual(result.title, "Бюджет")
        self.assertEqual(result.summary, "Коротко.")
        self.assertEqual(result.tags, ["работа", "#план"])

    def test_code_fence_and_chatter(self) -> None:
        result = parse_response(
            'Вот результат:\n```json\n{"title": "T", "tags": []}\n```\nГотово.'
        )
        self.assertEqual(result.title, "T")
        self.assertIsNone(result.summary)

    def test_topic_parsed(self) -> None:
        result = parse_response('{"title": "T", "tags": [], "topic": "  Работа  "}')
        self.assertEqual(result.topic, "Работа")
        self.assertFalse(result.is_empty())

    def test_broken_json(self) -> None:
        with self.assertRaises(LlmError):
            parse_response("не json")

    def test_normalize_tag(self) -> None:
        self.assertEqual(normalize_tag("#Работа С Людьми!"), "работа-с-людьми")
        self.assertEqual(normalize_tag("  meeting  "), "meeting")
        self.assertEqual(normalize_tag("###"), "")

    def test_merge_tags(self) -> None:
        self.assertEqual(
            merge_tags(["recording", "встреча"], ["Встреча", "#План", "plan"]),
            ["recording", "встреча", "план", "plan"],
        )


class ClientTest(unittest.TestCase):
    def test_chat_roundtrip(self) -> None:
        with FakeOllama('{"title": "Тест", "summary": "", "tags": []}') as fake:
            client = OllamaClient(fake.url, timeout=5)
            content = client.chat("test-model", "привет")
        self.assertIn("Тест", content)

    def test_unreachable_is_graceful(self) -> None:
        cfg = config_from_dict(
            {
                "llm": {
                    "enabled": True,
                    "base_url": "http://127.0.0.1:9",
                    "model": "test-model",
                    "timeout": 1.0,
                }
            }
        )
        self.assertIsNone(enrich(cfg, make_recording(), make_transcript()))

    def test_disabled_makes_no_request(self) -> None:
        cfg = config_from_dict({"llm": {"enabled": False}})
        self.assertIsNone(enrich(cfg, make_recording(), make_transcript()))

    def test_bad_backend(self) -> None:
        with self.assertRaises(ConfigError):
            config_from_dict({"llm": {"backend": "openai"}})


class EnrichTest(unittest.TestCase):
    def test_enrich_roundtrip(self) -> None:
        content = json.dumps(
            {
                "title": "Планы и бюджет",
                "summary": "Обсудили бюджет и сроки.",
                "tags": ["работа", "бюджет"],
            },
            ensure_ascii=False,
        )
        with FakeOllama(content) as fake:
            cfg = config_from_dict(
                {
                    "llm": {
                        "enabled": True,
                        "base_url": fake.url,
                        "model": "test-model",
                        "timeout": 5.0,
                    }
                }
            )
            result = enrich(cfg, make_recording(), make_transcript())
        assert result is not None
        self.assertEqual(result.title, "Планы и бюджет")
        self.assertEqual(result.tags, ["работа", "бюджет"])
        self.assertEqual(result.model, "test-model")


class NoteIntegrationTest(unittest.TestCase):
    def test_note_uses_enrichment(self) -> None:
        cfg = config_from_dict({"llm": {"enabled": True}})
        enrichment = Enrichment(
            title="Планы и бюджет",
            summary="Обсудили бюджет и сроки.",
            tags=["Работа", "бюджет"],
            model="qwen",
        )
        recording = make_recording()
        transcript = make_transcript()
        filename, content = build_note(
            cfg, recording, transcript, enrichment=enrichment
        )
        self.assertIn("Планы и бюджет", filename)
        self.assertIn('summary: "Обсудили бюджет и сроки."', content)
        self.assertIn("## Краткое содержание", content)
        self.assertIn('  - "работа"', content)
        self.assertIn('enriched_with: "qwen"', content)

    def test_note_without_enrichment_unchanged(self) -> None:
        cfg = config_from_dict({})
        _, content = build_note(cfg, make_recording(), make_transcript())
        self.assertNotIn("Краткое содержание", content)
        self.assertNotIn("enriched_with", content)

    def test_topic_folder(self) -> None:
        cfg = config_from_dict({"llm": {"enabled": True, "sort_by_topic": True}})
        enrichment = Enrichment(topic="Работа/Проект: Альфа")
        self.assertEqual(topic_folder(cfg, enrichment), "Работа Проект Альфа")
        self.assertIsNone(topic_folder(cfg, None))
        self.assertIsNone(topic_folder(cfg, Enrichment(title="без темы")))

    def test_topic_folder_ignored_when_disabled(self) -> None:
        cfg = config_from_dict({"llm": {"enabled": True, "sort_by_topic": False}})
        self.assertIsNone(topic_folder(cfg, Enrichment(topic="Работа")))

    def test_note_shows_topic(self) -> None:
        cfg = config_from_dict({"llm": {"enabled": True}})
        _, content = build_note(
            cfg,
            make_recording(),
            make_transcript(),
            enrichment=Enrichment(topic="Работа", model="qwen"),
        )
        self.assertIn("**Тема:** Работа", content)
        self.assertIn('topic: "Работа"', content)


class ModelsTest(unittest.TestCase):
    def test_list_models_sorted_and_deduplicated(self) -> None:
        class Handler(BaseHTTPRequestHandler):
            last_path = ""

            def do_GET(self) -> None:
                type(self).last_path = self.path
                payload = json.dumps(
                    {
                        "models": [
                            {"name": "qwen3:8b"},
                            {"model": "llama3:8b"},
                            {"name": "qwen3:8b"},
                            {"name": "  "},
                        ]
                    }
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args: object) -> None:
                return None

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_address[1]}"
            models = list_models(url, timeout=5.0)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
        self.assertEqual(Handler.last_path, "/api/tags")
        self.assertEqual(models, ["llama3:8b", "qwen3:8b"])

    def test_list_models_unreachable(self) -> None:
        with self.assertRaises(LlmError):
            list_models("http://127.0.0.1:9", timeout=1.0)


if __name__ == "__main__":
    unittest.main()
