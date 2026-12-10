"""Создаёт assets/tascam-notes.ico для окна, трея и установщика.

Запуск: .venv313\\Scripts\\python.exe scripts\\make_icon.py
Нужен Pillow (зависимость сборки, не приложения).
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "assets" / "tascam-notes.ico"


def draw_icon(size: int = 256) -> Image.Image:
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    margin = size * 0.04
    radius = size * 0.22
    draw.rounded_rectangle(
        (margin, margin, size - margin, size - margin),
        radius=radius,
        fill=(37, 99, 235, 255),
    )
    bar_width = size * 0.075
    base = size * 0.72
    for index, height in enumerate((0.26, 0.42, 0.34, 0.18)):
        x = size * (0.24 + index * 0.135)
        draw.rounded_rectangle(
            (x, base - size * height, x + bar_width, base),
            radius=bar_width / 2,
            fill=(255, 255, 255, 255),
        )
    return image


def main() -> None:
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    image = draw_icon(256)
    image.save(
        TARGET,
        format="ICO",
        sizes=[
            (16, 16),
            (24, 24),
            (32, 32),
            (48, 48),
            (64, 64),
            (128, 128),
            (256, 256),
        ],
    )
    print(f"Готово: {TARGET}")


if __name__ == "__main__":
    main()
