"""Make swarmofhope/web/tokens.css from design/blend/tokens.json (light theme only).

The blend takes IBM Carbon's structure and Iris's identity. A value written "iris:<name>"
is read from the light theme in design/iris/tokens.json, so the Iris colours stay in one place.

    python tools/build_web_assets.py
"""
from __future__ import annotations

import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BLEND = os.path.join(ROOT, "design", "blend", "tokens.json")
IRIS = os.path.join(ROOT, "design", "iris", "tokens.json")
WEB = os.path.join(ROOT, "swarmofhope", "web")


def iris_colors() -> dict[str, str]:
    with open(IRIS) as f:
        t = json.load(f)
    out = {}
    for tok in t["color"]["tokens"]:
        v = tok["value"]
        out[tok["name"]] = v.get("light") if isinstance(v, dict) else v
    return out


def build() -> str:
    with open(BLEND) as f:
        t = json.load(f)
    iris = iris_colors()

    def resolve(v):
        if isinstance(v, str) and v.startswith("iris:"):
            name = v[5:]
            if name not in iris:
                raise SystemExit(f"design/blend/tokens.json: no Iris colour called {name!r}")
            return iris[name]
        return v

    lines = ["/* Made by tools/build_web_assets.py from design/blend/tokens.json. Do not edit. */",
             ":root {", "  color-scheme: light;"]
    for group in ("color", "spacing", "size", "motion", "font"):
        for name, value in t[group].items():
            lines.append(f"  --{name}: {resolve(value)};")
    for name, (size, line, weight, track) in t["type"].items():
        lines.append(f"  --{name}-size: {size}; --{name}-line: {line}; --{name}-weight: {weight}; --{name}-track: {track};")
    lines.append("}")
    return "\n".join(lines) + "\n"


def main() -> None:
    with open(os.path.join(WEB, "tokens.css"), "w") as f:
        f.write(build())
    print("wrote swarmofhope/web/tokens.css")


if __name__ == "__main__":
    main()
