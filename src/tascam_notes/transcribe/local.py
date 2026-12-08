"""Локальная расшифровка: faster-whisper или openai-whisper."""

from __future__ import annotations

import logging
from pathlib import Path

from ..audio import ensure_ffmpeg_on_path, probe_duration
from ..config import AppConfig, ConfigError
from ..models import Segment, Transcript
from . import Transcriber, normalize_language

log = logging.getLogger(__name__)

_INSTALL_HINT = (
    "Локальный Whisper не установлен. Установите один из вариантов:\n"
    "  pip install faster-whisper      (рекомендуется, легче и быстрее)\n"
    "  pip install openai-whisper      (требует torch)\n"
    "На Python 3.13+ колёс ctranslate2/torch может не быть — используйте venv "
    "с Python 3.11–3.12 или бэкенд openai-api / demo."
)


class FasterWhisperTranscriber(Transcriber):
    name = "faster-whisper"

    def __init__(self, cfg: AppConfig):
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:
            raise ConfigError(_INSTALL_HINT) from exc

        settings = cfg.whisper
        device = settings.device if settings.device != "auto" else "auto"
        compute_type = settings.compute_type or (
            "float16" if device == "cuda" else "int8"
        )
        log.info(
            "Загружаю faster-whisper model=%s device=%s compute=%s",
            settings.model,
            device,
            compute_type,
        )
        self._model = WhisperModel(
            settings.model,
            device=device,
            compute_type=compute_type,
        )
        self._settings = settings

    def transcribe(self, path: Path, language: str | None = None) -> Transcript:
        settings = self._settings
        language = normalize_language(
            language if language is not None else settings.language
        )
        segments_iter, info = self._model.transcribe(
            str(path),
            language=language,
            beam_size=settings.beam_size,
            vad_filter=settings.vad,
            initial_prompt=settings.initial_prompt or None,
            condition_on_previous_text=True,
        )
        segments: list[Segment] = []
        for item in segments_iter:
            text = (item.text or "").strip()
            if not text:
                continue
            segments.append(Segment(float(item.start), float(item.end), text))
        text = " ".join(seg.text for seg in segments).strip()
        duration = float(getattr(info, "duration", 0) or 0)
        if duration <= 0:
            duration = probe_duration(path) or (segments[-1].end if segments else 0.0)
        return Transcript(
            text=text,
            language=str(getattr(info, "language", "") or language or ""),
            duration=duration,
            segments=segments,
            backend=self.name,
            model=settings.model,
        )


class OpenAIWhisperTranscriber(Transcriber):
    name = "openai-whisper"

    def __init__(self, cfg: AppConfig):
        try:
            import whisper
        except ImportError as exc:
            raise ConfigError(_INSTALL_HINT) from exc

        ensure_ffmpeg_on_path()
        settings = cfg.whisper
        device = settings.device
        if device == "auto":
            try:
                import torch

                device = "cuda" if torch.cuda.is_available() else "cpu"
            except ImportError:
                device = "cpu"
        log.info("Загружаю openai-whisper model=%s device=%s", settings.model, device)
        self._model = whisper.load_model(settings.model, device=device)
        self._device = device
        self._settings = settings

    def transcribe(self, path: Path, language: str | None = None) -> Transcript:
        settings = self._settings
        language = normalize_language(
            language if language is not None else settings.language
        )
        result = self._model.transcribe(
            str(path),
            language=language,
            fp16=self._device == "cuda",
            initial_prompt=settings.initial_prompt or None,
            verbose=False,
        )
        segments = [
            Segment(float(item["start"]), float(item["end"]), str(item["text"]).strip())
            for item in result.get("segments", [])
            if str(item.get("text", "")).strip()
        ]
        duration = probe_duration(path) or (segments[-1].end if segments else 0.0)
        return Transcript(
            text=str(result.get("text", "")).strip(),
            language=str(result.get("language", language or "")),
            duration=duration,
            segments=segments,
            backend=self.name,
            model=settings.model,
        )
