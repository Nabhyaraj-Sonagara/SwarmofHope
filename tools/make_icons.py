"""Draw the Swarm of Hope mark and write every icon file. Needs Pillow.

The mark: a 4-point star (the light, "hope") with six dots around it (the devices of the
swarm), and thin lines that join each dot to the next (the devices work on one model).
White on Carbon Blue 60.

Two tiles:
- square: full square, the mark in the middle 70 %. mark.svg, icon-*.png, apple-touch-icon.png
- app:    rounded square with a 10 % clear margin, as macOS app icons. app-icon-*.png, icon.ico

At 32 px and less the drawing has no lines and larger dots, so that it stays clear.

    python tools/make_icons.py
"""
from __future__ import annotations

import math
import os

from PIL import Image, ImageDraw

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "swarmofhope", "web", "icons")
BLUE, WHITE, CLEAR = (15, 98, 254, 255), (255, 255, 255, 255), (0, 0, 0, 0)
BLUE_HEX = "#0f62fe"

# The mark on a 32-unit grid, centred on (16, 16).
C = 16.0
STAR_OUT, STAR_IN = 5.6, 1.7   # star points and the inner corners between them
RING = 11.0                    # the six dots are on this circle; the first dot is at the top
DOT = 2.2                      # dot radius
LINE = 1.0                     # line width
GAP = 0.9                      # space between a line and a dot
SMALL_RING, SMALL_DOT = 10.6, 2.9  # 32 px and less: no lines, larger dots
EXTENT = RING + DOT            # the mark reaches this far from the centre
SQUARE_FILL = 0.70             # the mark's width in the square tile
APP_MARGIN, APP_RADIUS, APP_FILL = 0.10, 0.225, 0.64  # app tile: margin, corner radius, mark width (of the tile body)
SMALL_MARGIN, SMALL_FILL = 0.04, 0.80  # app tile at 32 px and less: so that each dot is 2 px or more


def star_points(cx: float = C, cy: float = C) -> list[tuple[float, float]]:
    pts = []
    for i in range(8):
        a = math.radians(-90 + i * 45)
        r = STAR_OUT if i % 2 == 0 else STAR_IN
        pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return pts


def dot_centres(ring: float = RING) -> list[tuple[float, float]]:
    return [(C + ring * math.cos(math.radians(-90 + k * 60)), C + ring * math.sin(math.radians(-90 + k * 60)))
            for k in range(6)]


def line_segments() -> list[tuple[tuple[float, float], tuple[float, float]]]:
    """Each dot to the next, cut short by the dot radius and the gap at both ends."""
    dots = dot_centres()
    segs = []
    for k in range(6):
        (x0, y0), (x1, y1) = dots[k], dots[(k + 1) % 6]
        dx, dy = x1 - x0, y1 - y0
        n = math.hypot(dx, dy)
        cut = (DOT + GAP) / n
        segs.append(((x0 + dx * cut, y0 + dy * cut), (x1 - dx * cut, y1 - dy * cut)))
    return segs


def draw_mark(d: ImageDraw.ImageDraw, ox: float, oy: float, u: float, small: bool) -> None:
    """Draw the mark with its grid origin at (ox, oy) and u pixels for each grid unit."""
    def p(x: float, y: float) -> tuple[float, float]:
        return ox + x * u, oy + y * u

    d.polygon([p(x, y) for x, y in star_points()], fill=WHITE)
    ring, dot = (SMALL_RING, SMALL_DOT) if small else (RING, DOT)
    for x, y in dot_centres(ring):
        a, b = p(x - dot, y - dot)
        c, e = p(x + dot, y + dot)
        d.ellipse((a, b, c, e), fill=WHITE)
    if not small:
        w = max(1, round(LINE * u))
        for (x0, y0), (x1, y1) in line_segments():
            d.line([p(x0, y0), p(x1, y1)], fill=WHITE, width=w)


def square(size: int) -> Image.Image:
    s = 4  # draw large, then scale down for smooth edges
    big = size * s
    img = Image.new("RGBA", (big, big), BLUE)
    u = big * SQUARE_FILL / (2 * EXTENT)
    draw_mark(ImageDraw.Draw(img), big / 2 - C * u, big / 2 - C * u, u, small=size <= 32)
    return img.resize((size, size), Image.LANCZOS)


def app(size: int) -> Image.Image:
    s = 4
    big = size * s
    img = Image.new("RGBA", (big, big), CLEAR)
    d = ImageDraw.Draw(img)
    small = size <= 32
    m = big * (SMALL_MARGIN if small else APP_MARGIN)
    body = big - 2 * m
    d.rounded_rectangle((m, m, big - m, big - m), radius=body * APP_RADIUS, fill=BLUE)
    u = body * (SMALL_FILL if small else APP_FILL) / (2 * EXTENT)
    draw_mark(d, big / 2 - C * u, big / 2 - C * u, u, small=small)
    return img.resize((size, size), Image.LANCZOS)


def svg() -> str:
    """The square tile as SVG, from the same numbers."""
    k = 32 * SQUARE_FILL / (2 * EXTENT)
    t = 16 - C * k
    f = lambda v: f"{v:.3f}".rstrip("0").rstrip(".")
    star = " ".join(f"{f(x)},{f(y)}" for x, y in star_points())
    dots = "\n    ".join(f'<circle cx="{f(x)}" cy="{f(y)}" r="{f(DOT)}"/>' for x, y in dot_centres())
    lines = "\n      ".join(f'<line x1="{f(a[0])}" y1="{f(a[1])}" x2="{f(b[0])}" y2="{f(b[1])}"/>'
                            for a, b in line_segments())
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32" width="32" height="32">
  <title>Swarm of Hope</title>
  <!-- Written by tools/make_icons.py: a star (the light) with six devices around it. -->
  <rect width="32" height="32" fill="{BLUE_HEX}"/>
  <g transform="translate({f(t)} {f(t)}) scale({f(k)})" fill="#ffffff">
    <polygon points="{star}"/>
    {dots}
    <g stroke="#ffffff" stroke-width="{f(LINE)}" stroke-linecap="round" fill="none">
      {lines}
    </g>
  </g>
</svg>
"""


def main() -> None:
    os.makedirs(OUT, exist_ok=True)
    for n in (1024, 512, 192):
        square(n).save(os.path.join(OUT, f"icon-{n}.png"))
    square(180).convert("RGB").save(os.path.join(OUT, "apple-touch-icon.png"))
    for n in (1024, 512):
        app(n).save(os.path.join(OUT, f"app-icon-{n}.png"))
    # Windows: each size is drawn on its own, so that 16 to 32 px get the small drawing.
    sizes = [16, 24, 32, 48, 64, 128, 256]
    frames = [app(n) for n in sizes]
    frames[-1].save(os.path.join(OUT, "icon.ico"), sizes=[(n, n) for n in sizes], append_images=frames[:-1])
    with open(os.path.join(OUT, "mark.svg"), "w") as fh:
        fh.write(svg())
    print("wrote icons to", OUT)


if __name__ == "__main__":
    main()
