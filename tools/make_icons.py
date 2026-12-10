"""Draw the PNG app icons (home screen, Mac app): the Carbon "flow" mark, white on Carbon blue 60. Needs Pillow."""
from __future__ import annotations

import os

from PIL import Image, ImageDraw

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "swarmofhope", "web", "icons")
BLUE, WHITE = (15, 98, 254, 255), (255, 255, 255, 255)


def draw(size: int = 1024) -> Image.Image:
    s = 4  # draw large, then scale down for smooth edges
    big = 1024 * s
    img = Image.new("RGBA", (big, big), BLUE)
    d = ImageDraw.Draw(img)
    u = big * 0.6 / 32  # the 32-unit icon fills the middle 60%
    ox = oy = big * 0.2

    def p(x: float, y: float) -> tuple[float, float]:
        return ox + x * u, oy + y * u

    w = round(2 * u)  # stroke: 2 units, as in the icon
    # three rings: radius 3 to the middle of the stroke (outer 4, inner 2)
    for cx, cy in ((16, 6), (6, 26), (26, 26)):
        x, y = p(cx, cy)
        d.ellipse((x - 4 * u, y - 4 * u, x + 4 * u, y + 4 * u), fill=WHITE)
        d.ellipse((x - 2 * u, y - 2 * u, x + 2 * u, y + 2 * u), fill=BLUE)
    # stem from the top ring, the bar, and the two legs down to the lower rings
    def rect(x0: float, y0: float, x1: float, y1: float) -> None:
        a, b = p(x0, y0)
        c, e = p(x1, y1)
        d.rectangle((a, b, c, e), fill=WHITE)

    rect(15, 9.86, 17, 17)
    rect(5, 15, 27, 17)
    rect(5, 15, 7, 22.14)
    rect(25, 15, 27, 22.14)
    return img.resize((size, size), Image.LANCZOS)


def main() -> None:
    os.makedirs(OUT, exist_ok=True)
    draw(1024).save(os.path.join(OUT, "icon-1024.png"))
    draw(512).save(os.path.join(OUT, "icon-512.png"))
    draw(192).save(os.path.join(OUT, "icon-192.png"))
    draw(180).convert("RGB").save(os.path.join(OUT, "apple-touch-icon.png"))
    draw(256).save(os.path.join(OUT, "icon.ico"), sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])  # Windows shortcut
    print("wrote icons to", OUT)


if __name__ == "__main__":
    main()
