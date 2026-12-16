"""Draw the Swarm of Hope mark and write every icon file. Needs Pillow.

The mark: the crystal structure of diamond. One cubic unit cell, seen at an angle: 18 carbon
atoms (the devices of the swarm), each inner atom joined to four neighbours by a bond (the
devices hold one model together), inside a thin cube. Diamond is the hardest natural
material because every atom is locked into this network; the swarm is strong the same way.
Atoms and bonds further back are drawn darker, so the cell reads as 3D. White on Carbon
Blue 60.

Two tiles:
- square: full square, the mark in the middle 72 %. mark.svg, icon-*.png, apple-touch-icon.png
- app:    rounded square with a 10 % clear margin, as macOS app icons. app-icon-*.png, icon.ico

At 32 px and less the drawing is one eighth of the cell: one atom with its four bonds (the
tetrahedron that diamond is built from), with no cube, so that it stays clear. mark.svg is
this small drawing too, because the app shows it at 16 to 32 px (favicon, header, chat).

    python tools/make_icons.py
"""
from __future__ import annotations

import itertools
import math
import os

from PIL import Image, ImageDraw

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "swarmofhope", "web", "icons")
BLUE, WHITE, CLEAR = (15, 98, 254), (255, 255, 255), (0, 0, 0, 0)
BLUE_HEX = "#0f62fe"

# The cell, in quarters of the cube side: corners, face centres and four inner atoms.
CELL = 4
TURN, TILT = 20.0, 20.0        # view: degrees about the vertical axis, then about the horizontal one
SMALL_TURN, SMALL_TILT = -30.0, 25.0  # view of the small drawing: its four bonds point four clear ways
ATOM, BOND, EDGE = 0.36, 0.17, 0.06  # atom radius, bond width, cube edge width (cell units)
SHADE_BACK = 0.45              # the furthest atom is this far from blue to white; the nearest is white
EDGE_SHADE = 0.38              # cube edges
SMALL_ATOM, SMALL_BOND = 0.36, 0.20  # 32 px and less: the tetrahedron, in its own cell of side 2
SQUARE_FILL = 0.72             # the mark's width in the square tile
APP_MARGIN, APP_RADIUS, APP_FILL = 0.10, 0.225, 0.70  # app tile: margin, corner radius, mark width (of the tile body)
SMALL_MARGIN, SMALL_FILL = 0.04, 0.84  # app tile at 32 px and less
SMALL_AT = 32                  # this many px and less: the small drawing


def is_site(p: tuple[int, int, int]) -> bool:
    """Diamond cubic: the face-centred cubic sites, and the same shifted by a quarter diagonal."""
    if all(c % 2 == 0 for c in p):
        return sum(p) % 4 == 0
    if all(c % 2 == 1 for c in p):
        return sum(p) % 4 == 3
    return False


def structure(small: bool):
    """Atoms, bonds and cube edges, in cell units with the cube centre at 0."""
    side = 2 if small else CELL
    atoms = [p for p in itertools.product(range(side + 1), repeat=3) if is_site(p)]
    bonds = [(a, b) for a, b in itertools.combinations(atoms, 2) if sum((i - j) ** 2 for i, j in zip(a, b)) == 3]
    corners = list(itertools.product((0, side), repeat=3))
    edges = [] if small else [(a, b) for a, b in itertools.combinations(corners, 2)
                              if sum(i != j for i, j in zip(a, b)) == 1]
    h = side / 2
    move = lambda p: tuple(c - h for c in p)
    return [move(a) for a in atoms], [(move(a), move(b)) for a, b in bonds], [(move(a), move(b)) for a, b in edges]


def view(p: tuple[float, float, float], small: bool) -> tuple[float, float, float]:
    """Turn, then tilt, then look along z: x right, y down, z towards the viewer."""
    x, y, z = p
    a, b = math.radians(SMALL_TURN if small else TURN), math.radians(SMALL_TILT if small else TILT)
    x, z = math.cos(a) * x + math.sin(a) * z, -math.sin(a) * x + math.cos(a) * z
    y, z = math.cos(b) * y - math.sin(b) * z, math.sin(b) * y + math.cos(b) * z
    return x, -y, z


def shapes(small: bool):
    """The drawing, back to front: ("edge"|"bond", (x0, y0), (x1, y1), shade) and ("atom", (x, y), r, shade).

    Coordinates are in cell units around (0, 0); shade 0 is blue and 1 is white.
    """
    atoms, bonds, edges = structure(small)
    zs = [view(a, small)[2] for a in atoms]
    lo, hi = min(zs), max(zs)
    shade = lambda z: SHADE_BACK + (1 - SHADE_BACK) * (z - lo) / (hi - lo)
    r = SMALL_ATOM if small else ATOM
    items = []
    for a, b in edges:
        pa, pb = view(a, small), view(b, small)
        items.append((-1e9, ("edge", pa[:2], pb[:2], EDGE_SHADE)))  # always behind
    for a, b in bonds:
        pa, pb = view(a, small), view(b, small)
        z = (pa[2] + pb[2]) / 2
        items.append((z, ("bond", pa[:2], pb[:2], shade(z))))
    for a in atoms:
        x, y, z = view(a, small)
        items.append((z + 0.01, ("atom", (x, y), r, shade(z))))
    items.sort(key=lambda t: t[0])
    return [s for _, s in items]


def extent(small: bool) -> float:
    """How far the drawing reaches from its centre, the larger of across and down."""
    xs, ys = [], []
    for s in shapes(small):
        if s[0] == "atom":
            (x, y), r = s[1], s[2]
            xs += [x - r, x + r]
            ys += [y - r, y + r]
        else:
            for x, y in s[1:3]:
                xs.append(x)
                ys.append(y)
    return max(max(map(abs, xs)), max(map(abs, ys)))


def colour(t: float) -> tuple[int, int, int, int]:
    return tuple(round(BLUE[i] + (WHITE[i] - BLUE[i]) * t) for i in range(3)) + (255,)


def hex_colour(t: float) -> str:
    return "#%02x%02x%02x" % colour(t)[:3]


def draw_mark(d: ImageDraw.ImageDraw, cx: float, cy: float, width: float, small: bool) -> None:
    """Draw the mark centred on (cx, cy), `width` pixels across."""
    u = width / (2 * extent(small))
    p = lambda x, y: (cx + x * u, cy + y * u)
    bond = SMALL_BOND if small else BOND
    for s in shapes(small):
        if s[0] == "atom":
            (x, y), r, t = s[1], s[2], s[3]
            d.ellipse((*p(x - r, y - r), *p(x + r, y + r)), fill=colour(t))
        else:
            w = max(1, round((EDGE if s[0] == "edge" else bond) * u))
            d.line([p(*s[1]), p(*s[2])], fill=colour(s[3]), width=w)
            if s[0] == "bond":  # round ends, so that bonds meet cleanly under the atoms
                for x, y in (s[1], s[2]):
                    a, b = p(x, y)
                    d.ellipse((a - w / 2, b - w / 2, a + w / 2, b + w / 2), fill=colour(s[3]))


def square(size: int) -> Image.Image:
    s = 4  # draw large, then scale down for smooth edges
    big = size * s
    img = Image.new("RGBA", (big, big), BLUE + (255,))
    draw_mark(ImageDraw.Draw(img), big / 2, big / 2, big * SQUARE_FILL, small=size <= SMALL_AT)
    return img.resize((size, size), Image.LANCZOS)


def app(size: int) -> Image.Image:
    s = 4
    big = size * s
    img = Image.new("RGBA", (big, big), CLEAR)
    d = ImageDraw.Draw(img)
    small = size <= SMALL_AT
    m = big * (SMALL_MARGIN if small else APP_MARGIN)
    body = big - 2 * m
    d.rounded_rectangle((m, m, big - m, big - m), radius=body * APP_RADIUS, fill=BLUE + (255,))
    draw_mark(d, big / 2, big / 2, body * (SMALL_FILL if small else APP_FILL), small=small)
    return img.resize((size, size), Image.LANCZOS)


def svg(small: bool = True) -> str:
    """The square tile as SVG, from the same numbers. The app shows it at 16 to 32 px, so it is the small drawing."""
    k = 32 * SQUARE_FILL / (2 * extent(small))
    f = lambda v: f"{(v if abs(v) >= 5e-4 else 0.0):.3f}".rstrip("0").rstrip(".")
    out = []
    for s in shapes(small):
        if s[0] == "atom":
            (x, y), r, t = s[1], s[2], s[3]
            out.append(f'<circle cx="{f(x)}" cy="{f(y)}" r="{f(r)}" fill="{hex_colour(t)}"/>')
        else:
            w = EDGE if s[0] == "edge" else (SMALL_BOND if small else BOND)
            (x0, y0), (x1, y1) = s[1], s[2]
            out.append(f'<line x1="{f(x0)}" y1="{f(y0)}" x2="{f(x1)}" y2="{f(y1)}" '
                       f'stroke="{hex_colour(s[3])}" stroke-width="{f(w)}"/>')
    body = "\n    ".join(out)
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32" width="32" height="32">
  <title>Swarm of Hope</title>
  <!-- Written by tools/make_icons.py: a carbon atom bonded to four others, the building block of diamond. -->
  <rect width="32" height="32" fill="{BLUE_HEX}"/>
  <g transform="translate(16 16) scale({f(k)})" stroke-linecap="round">
    {body}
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
