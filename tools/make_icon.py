"""Generate host/dashboard/icon.ico and icon.png using Pillow."""
from __future__ import annotations

from pathlib import Path
from PIL import Image, ImageDraw

OUT_DIR = Path(__file__).resolve().parents[1] / "host" / "dashboard"


def make_icon() -> None:
    size = 256
    bg = (8, 9, 12, 255)
    white = (235, 238, 242, 255)
    cyan = (96, 206, 232, 255)

    img = Image.new("RGBA", (size, size), bg)
    draw = ImageDraw.Draw(img)

    shield = [
        (56, 44),
        (200, 44),
        (200, 124),
        (128, 214),
        (56, 124),
    ]
    draw.polygon(shield, outline=white, width=16)

    r = 18
    cx, cy = 128, 118
    draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=cyan)

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    img.save(OUT_DIR / "icon.png", format="PNG")
    img.save(
        OUT_DIR / "icon.ico",
        format="ICO",
        sizes=[(16, 16), (32, 32), (48, 48), (256, 256)],
    )


if __name__ == "__main__":
    make_icon()
