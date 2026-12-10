"""Make swarmofhope/web/tokens.css and iris.css from the Iris source files in design/iris/."""
from __future__ import annotations

import json
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "design", "iris")
WEB = os.path.join(ROOT, "swarmofhope", "web")
THEMES = ["light", "dark", "light-hc", "dark-hc"]

FONTS = """@font-face { font-family: "Cormorant Garamond"; font-style: normal; font-weight: 500; font-display: swap;
  src: url("fonts/cormorant-garamond-500-latin.woff2") format("woff2"); }
@font-face { font-family: "Cormorant Garamond"; font-style: normal; font-weight: 600; font-display: swap;
  src: url("fonts/cormorant-garamond-600-latin.woff2") format("woff2"); }
"""


def main() -> None:
    with open(os.path.join(SRC, "tokens.json")) as f:
        t = json.load(f)
    per = {th: [] for th in THEMES}
    common = []

    def put(name, value):
        if isinstance(value, dict):
            for th in THEMES:
                per[th].append(f"  --{name}: {value.get(th, value.get('light'))};")
        else:
            common.append(f"  --{name}: {value};")

    for tok in t["color"]["tokens"]:
        put(tok["name"], tok["value"])
    for group in ("spacing", "radius", "shadow", "blur", "saturation", "opacity"):
        for tok in t[group]["tokens"]:
            put(tok["name"], tok["value"])
    for fam, stack in t["type"]["families"].items():
        common.append(f"  --font-{fam}: {stack};")
    for g in t["type"]["groups"]:
        for st in g["styles"]:
            common.append(f"  --type-{st['name']}-size: {st['fontSize']}; --type-{st['name']}-line: {st['lineHeight']};"
                          f" --type-{st['name']}-weight: {st['fontWeight']};")
    out = ["/* Made by tools/build_web_assets.py from design/iris/tokens.json. Do not edit. */", ":root {"]
    out += common + ["}"]
    out += [":root, [data-theme=\"light\"] {", "  color-scheme: light;"] + per["light"] + ["}"]
    for th in THEMES[1:]:
        out += [f"[data-theme=\"{th}\"] {{", f"  color-scheme: {'dark' if th.startswith('dark') else 'light'};"] + per[th] + ["}"]
    with open(os.path.join(WEB, "tokens.css"), "w") as f:
        f.write("\n".join(out) + "\n")

    with open(os.path.join(SRC, "bundle.css")) as f:
        css = f.read()
    css = re.sub(r'@import url\("https://fonts\.googleapis\.com[^)]*\);\n', FONTS, css)
    with open(os.path.join(WEB, "iris.css"), "w") as f:
        f.write("/* Iris components, from design/iris/bundle.css (font import replaced by the bundled font). */\n" + css)
    print("wrote web/tokens.css and web/iris.css")


if __name__ == "__main__":
    main()
