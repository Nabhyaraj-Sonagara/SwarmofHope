# Iris design system (source files)

The web app uses the Iris design system (Claude artifact "Iris", type Design System).

- `tokens.json`: the Iris tokens. `tools/build_web_assets.py` turns it into `swarmofhope/web/tokens.css`.
- `bundle.css`: the Iris component styles (`ir-` classes). The build copies it to
  `swarmofhope/web/iris.css` and replaces the Google Fonts import with the bundled font,
  so the app works with no internet and sends no request to a font server.
- The mark and the app icon layers are in `swarmofhope/web/icons/`.

The Iris React components (`bundle.js`) are not used: the app uses the same `ir-` classes
from plain JavaScript, so it needs no build step and no CDN.

To update: copy the new `tokens.json` and `bundle.css` here, then run
`python tools/build_web_assets.py`.
