"""Draw the PNG app icons (home screen, Mac app) from the Iris app icon layers. Needs Pillow."""
from __future__ import annotations

import os

from PIL import Image, ImageDraw

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "swarmofhope", "web", "icons")


def draw(size: int = 1024, background: bool = True) -> Image.Image:
    s = 4  # draw large, then scale down for smooth edges
    big = 1024 * s
    img = Image.new("RGBA", (big, big), (244, 242, 251, 255) if background else (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    cx, cy, w = 512 * s, 700 * s, 84 * s
    for r, color in ((338, "#f07a93"), (238, "#f2a93b"), (138, "#3fbfc4")):
        R = r * s + w // 2
        d.arc((cx - R, cy - R, cx + R, cy + R), 180, 360, fill=color, width=w)
    dot = 52 * s
    d.ellipse((cx - dot, cy - dot, cx + dot, cy + dot), fill="#5a3fd6")
    return img.resize((size, size), Image.LANCZOS)


def main() -> None:
    os.makedirs(OUT, exist_ok=True)
    draw(1024).save(os.path.join(OUT, "icon-1024.png"))
    draw(512).save(os.path.join(OUT, "icon-512.png"))
    draw(192).save(os.path.join(OUT, "icon-192.png"))
    draw(180).convert("RGB").save(os.path.join(OUT, "apple-touch-icon.png"))
    print("wrote icons to", OUT)


if __name__ == "__main__":
    main()
