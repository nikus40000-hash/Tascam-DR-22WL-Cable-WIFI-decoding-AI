"""Облачная расшифровка через OpenAI API (/v1/audio/transcriptions)."""

from __future__ import annotations

import logging
import os
import tempfile
import time
from pathlib import Path

from ..audio import mime_type, probe_duration, split_audio
from ..config import AppConfig, ConfigError
from ..models import Segment, Transcript
from . import Transcriber, normalize_language

log = logging.getLogger(__name__)

_RETRY_STATUSES = {408, 409, 429, 500, 502, 503, 504}
_MAX_ATTEMPTS = 4


class OpenAIAPITranscriber(Transcriber):
    name = "openai-api"

    def __init__(self, cfg: AppConfig):
        try:
            import requests  # noqa: F401
        except ImportError as exc:
            raise ConfigError(
                "Для облачной расшифровки установите requests: pip install requests"
            ) from exc

        self._settings = cfg.cloud
        self._whisper = cfg.whisper
        self._api_key = os.environ.get(cfg.cloud.api_key_env, "").strip()
        if not self._api_key:
            raise ConfigError(
                f"Не задан API-ключ: переменная окружения {cfg.cloud.api_key_env} пуста. "
                "Задайте её или переключитесь на локальный backend."
            )
        self._endpoint = cfg.cloud.base_url.rstrip("/") + "/audio/transcriptions"
        self._limit_bytes = max(1, cfg.cloud.max_upload_mb) * 1024 * 1024

    def transcribe(self, path: Path, language: str | None = None) -> Transcript:
        language = normalize_language(
            language if language is not None else self._whisper.language
        )
        duration = probe_duration(path) or 0.0

        if path.stat().st_size <= self._limit_bytes:
            payload = self._request(path, language)
            return self._to_transcript(payload, duration, language)

        log.info(
            "%s больше %d МБ — режу на части по %d с",
            path.name,
            self._settings.max_upload_mb,
            self._settings.chunk_seconds,
        )
        with tempfile.TemporaryDirectory(prefix="tascam-notes-") as temp:
            chunks = split_audio(
                path, Path(temp), chunk_seconds=self._settings.chunk_seconds
            )
            all_segments: list[Segment] = []
            texts: list[str] = []
            detected = language or ""
            for chunk_path, offset in chunks:
                payload = self._request(chunk_path, language)
                detected = detected or str(payload.get("language", ""))
                texts.append(str(payload.get("text", "")).strip())
                for item in payload.get("segments", []):
                    text = str(item.get("text", "")).strip()
                    if text:
                        all_segments.append(
                            Segment(
                                float(item.get("start", 0)) + offset,
                                float(item.get("end", 0)) + offset,
                                text,
                            )
                        )
        if not all_segments and texts:
            all_segments = [Segment(0.0, duration, " ".join(texts))]
        return Transcript(
            text=" ".join(texts).strip(),
            language=detected,
            duration=duration,
            segments=all_segments,
            backend=self.name,
            model=self._settings.model,
        )

    def _to_transcript(
        self, payload: dict, duration: float, language: str | None
    ) -> Transcript:
        segments = [
            Segment(
                float(item.get("start", 0)),
                float(item.get("end", 0)),
                str(item.get("text", "")).strip(),
            )
            for item in payload.get("segments", [])
            if str(item.get("text", "")).strip()
        ]
        text = str(payload.get("text", "")).strip()
        if not segments and text:
            segments = [Segment(0.0, duration, text)]
        return Transcript(
            text=text,
            language=str(payload.get("language", "") or language or ""),
            duration=float(payload.get("duration", duration) or duration),
            segments=segments,
            backend=self.name,
            model=self._settings.model,
        )

    def _request(self, path: Path, language: str | None) -> dict:
        import requests

        data = {
            "model": self._settings.model,
            "response_format": "verbose_json",
        }
        if language:
            data["language"] = language
        if self._whisper.initial_prompt:
            data["prompt"] = self._whisper.initial_prompt

        last_error: Exception | None = None
        for attempt in range(1, _MAX_ATTEMPTS + 1):
            try:
                with path.open("rb") as handle:
                    response = requests.post(
                        self._endpoint,
                        headers={"Authorization": f"Bearer {self._api_key}"},
                        data=data,
                        files={"file": (path.name, handle, mime_type(path))},
                        timeout=self._settings.timeout,
                    )
                if response.status_code in _RETRY_STATUSES:
                    retry_after = response.headers.get("Retry-After")
                    delay = (
                        float(retry_after)
                        if retry_after and retry_after.isdigit()
                        else 2**attempt
                    )
                    log.warning(
                        "API вернул %s, повтор через %.0f с (попытка %d/%d)",
                        response.status_code,
                        delay,
                        attempt,
                        _MAX_ATTEMPTS,
                    )
                    time.sleep(delay)
                    continue
                if response.status_code >= 400:
                    raise RuntimeError(
                        f"OpenAI API {response.status_code}: {response.text[:500]}"
                    )
                return response.json()
            except (requests.RequestException, ValueError) as exc:
                last_error = exc
                if attempt == _MAX_ATTEMPTS:
                    break
                time.sleep(2**attempt)
        raise RuntimeError(f"Не удалось получить расшифровку: {last_error}")
