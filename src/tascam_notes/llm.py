"""Локальное обогащение заметки через Ollama (без облачных API).

Модуль намеренно не тянет внешних зависимостей: используется стандартный
``urllib``. Любая ошибка (Ollama не запущена, модель не скачана, таймаут,
невалидный JSON) не должна ломать пайплайн — вызывающая сторона получает
``None`` и строит заметку по прежним правилам.
"""

from __future__ import annotations

import json
import logging
import re
import urllib.error
import urllib.request
from dataclasses import dataclass, field

from .config import AppConfig, ConfigError
from .models import Recording, Transcript

log = logging.getLogger(__name__)

DEFAULT_BASE_URL = "http://127.0.0.1:11434"
LLM_BACKENDS = ("ollama", "none")


class LlmError(RuntimeError):
    """Ошибка обращения к локальной модели."""


@dataclass
class Enrichment:
    """То, что локальная модель добавила к заметке."""

    title: str | None = None
    summary: str | None = None
    tags: list[str] = field(default_factory=list)
    model: str = ""

    def is_empty(self) -> bool:
        return not self.title and not self.summary and not self.tags


def build_prompt(
    recording: Recording, transcript: Transcript, *, max_chars: int = 12000
) -> str:
    """Собирает запрос к модели. Текст обрезается, чтобы не раздувать контекст."""
    text = re.sub(r"\s+", " ", transcript.text or "").strip()
    if not text and transcript.segments:
        text = " ".join(seg.text for seg in transcript.segments)
        text = re.sub(r"\s+", " ", text).strip()
    if len(text) > max_chars:
        text = text[:max_chars].rsplit(" ", 1)[0] + "…"

    moment = (
        recording.recorded_at.strftime("%Y-%m-%d %H:%M")
        if recording.recorded_at
        else "?"
    )
    return (
        "Ты помогаешь вести заметки Obsidian по расшифровкам диктофона.\n"
        "Прочитай текст и верни СТРОГО один JSON-объект без пояснений и без markdown:\n"
        '{"title": "краткий заголовок до 70 символов", '
        '"summary": "2–4 предложения о содержании", '
        '"tags": ["3-6 коротких тегов"]}\n\n'
        "Правила:\n"
        "- Пиши по-русски, если текст по-русски.\n"
        "- Теги: одно-два слова, без #, без пробелов (используй дефис).\n"
        "- Не выдумывай факты, которых нет в тексте.\n"
        "- Если текст бессмысленный, верни пустые строки и пустой список.\n\n"
        f"Файл: {recording.file_name}\n"
        f"Дата записи: {moment}\n"
        f"Длительность: {transcript.duration:.0f} с\n"
        "Текст:\n"
        f"{text or '(пусто)'}\n"
    )


def parse_response(payload: str) -> Enrichment:
    """Разбирает ответ модели, терпимо к ```json-обёрткам и лишнему тексту."""
    cleaned = payload.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start < 0 or end <= start:
        raise LlmError("модель вернула не JSON")
    try:
        data = json.loads(cleaned[start : end + 1])
    except json.JSONDecodeError as exc:
        raise LlmError(f"невалидный JSON от модели: {exc}") from exc
    if not isinstance(data, dict):
        raise LlmError("ожидался JSON-объект")

    title = data.get("title")
    summary = data.get("summary")
    raw_tags = data.get("tags")
    tags: list[str] = []
    if isinstance(raw_tags, list):
        for item in raw_tags:
            if isinstance(item, str):
                tags.append(item)
    return Enrichment(
        title=title.strip() if isinstance(title, str) and title.strip() else None,
        summary=summary.strip()
        if isinstance(summary, str) and summary.strip()
        else None,
        tags=tags,
    )


def normalize_tag(value: str) -> str:
    """Приводит тег к виду, который понимает Obsidian."""
    tag = value.strip().lstrip("#").strip().lower()
    tag = re.sub(r"\s+", "-", tag)
    tag = re.sub(r"[^0-9a-zа-яё_\-/]", "", tag)
    return tag.strip("-")


def merge_tags(base: list[str], extra: list[str]) -> list[str]:
    result = list(base)
    for raw in extra:
        tag = normalize_tag(raw)
        if tag and tag not in result:
            result.append(tag)
    return result


class OllamaClient:
    """Минимальный клиент Ollama ``/api/chat``."""

    def __init__(
        self, base_url: str = DEFAULT_BASE_URL, timeout: float = 120.0
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def chat(self, model: str, prompt: str) -> str:
        body = {
            "model": model,
            "stream": False,
            "format": "json",
            "messages": [
                {
                    "role": "system",
                    "content": "Отвечай только валидным JSON-объектом.",
                },
                {"role": "user", "content": prompt},
            ],
            "options": {"temperature": 0.2},
        }
        request = urllib.request.Request(
            f"{self.base_url}/api/chat",
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json; charset=utf-8"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                raw = response.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:300]
            raise LlmError(
                f"Ollama ответила HTTP {exc.code}: {detail or exc.reason}"
            ) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise LlmError(
                f"нет связи с Ollama по {self.base_url}. "
                "Запустите `ollama serve` и проверьте llm.base_url."
            ) from exc
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise LlmError("Ollama вернула не JSON") from exc
        message = data.get("message") or {}
        content = message.get("content")
        if not isinstance(content, str) or not content.strip():
            raise LlmError("Ollama вернула пустой ответ")
        return content


def create_client(cfg: AppConfig) -> OllamaClient:
    settings = cfg.llm
    if settings.backend not in LLM_BACKENDS:
        raise ConfigError(
            f"llm.backend = {settings.backend!r}; допустимо: {', '.join(LLM_BACKENDS)}"
        )
    return OllamaClient(settings.base_url, timeout=settings.timeout)


def enrich(
    cfg: AppConfig,
    recording: Recording,
    transcript: Transcript,
) -> Enrichment | None:
    """Пытается получить заголовок/краткое содержание/теги у локальной модели."""
    settings = cfg.llm
    if not settings.enabled or settings.backend == "none":
        return None
    prompt = build_prompt(
        recording, transcript, max_chars=settings.max_transcript_chars
    )
    try:
        client = create_client(cfg)
        payload = client.chat(settings.model, prompt)
        result = parse_response(payload)
    except (LlmError, ConfigError) as exc:
        log.warning("Локальная модель недоступна, заметка будет обычной: %s", exc)
        return None
    result.model = settings.model
    if result.is_empty():
        return None
    return result
