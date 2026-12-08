"""Форматирование, транслитерация и безопасные имена файлов."""

from __future__ import annotations

import re

_TRANSLIT = {
    "а": "a",
    "б": "b",
    "в": "v",
    "г": "g",
    "д": "d",
    "е": "e",
    "ё": "e",
    "ж": "zh",
    "з": "z",
    "и": "i",
    "й": "y",
    "к": "k",
    "л": "l",
    "м": "m",
    "н": "n",
    "о": "o",
    "п": "p",
    "р": "r",
    "с": "s",
    "т": "t",
    "у": "u",
    "ф": "f",
    "х": "h",
    "ц": "ts",
    "ч": "ch",
    "ш": "sh",
    "щ": "sch",
    "ъ": "",
    "ы": "y",
    "ь": "",
    "э": "e",
    "ю": "yu",
    "я": "ya",
    "і": "i",
    "ї": "yi",
    "є": "ye",
    "ґ": "g",
}

# Имена, зарезервированные Windows.
_RESERVED = {
    "con",
    "prn",
    "aux",
    "nul",
    *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
}

_ILLEGAL = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_SPACES = re.compile(r"\s+")


def translit(text: str) -> str:
    """Транслитерирует кириллицу в латиницу (для имени файла)."""
    lowered = text.lower()
    return "".join(_TRANSLIT.get(ch, ch) for ch in lowered)


def slugify(text: str, max_len: int = 60) -> str:
    """Делает URL/файловый slug: латиница, цифры, дефисы."""
    text = translit(text)
    text = re.sub(r"[^a-z0-9]+", "-", text)
    text = text.strip("-")
    if len(text) > max_len:
        text = text[:max_len].rstrip("-")
    return text or "audio-note"


def sanitize_filename(name: str, max_len: int = 120) -> str:
    """Убирает символы, недопустимые в именах файлов Windows."""
    name = _ILLEGAL.sub(" ", name)
    name = _SPACES.sub(" ", name).strip(" .")
    if len(name) > max_len:
        name = name[:max_len].rstrip(" .")
    if not name:
        name = "audio-note"
    if name.lower() in _RESERVED or name.lower().split(".")[0] in _RESERVED:
        name = f"_{name}"
    return name


def format_duration(seconds: float | None) -> str:
    """Секунды -> HH:MM:SS (как в примере заметки: 00:45:12)."""
    total = round(float(seconds or 0))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def format_timestamp(seconds: float | None) -> str:
    """Секунды -> HH:MM:SS для таймкодов."""
    total = round(float(seconds or 0))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def render_template(template: str, values: dict[str, str]) -> str:
    """Подставляет {{name}} без сторонних зависимостей."""

    def repl(match: re.Match[str]) -> str:
        key = match.group(1).strip()
        return values.get(key, match.group(0))

    return re.sub(r"\{\{\s*([a-zA-Z0-9_]+)\s*\}\}", repl, template)


def human_size(size: int | None) -> str:
    value = float(size or 0)
    for unit in ("Б", "КБ", "МБ", "ГБ"):
        if value < 1024 or unit == "ГБ":
            if unit == "Б":
                return f"{int(value)} {unit}"
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} ГБ"
