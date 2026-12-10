# Iris design system (source files)

The web app's look is a blend: IBM Carbon gives the structure, and Iris gives the identity.

- **From Carbon:** the 48px header, the side panel, the 8px spacing scale, square controls, the Gray 10 and White light theme, IBM Plex type, and the component shapes (buttons, text inputs, tags, inline notifications, modals, structured lists).
- **From Iris:** the mark, the violet interactive colour, the prism spectrum (used only as decoration: the rule under the header, progress bars and the stage bar), and Cormorant Garamond for the wordmark and large titles.

There is a light theme only.

Files:

- `tokens.json`: the Iris tokens. The blend reads only the light colour values from it.
- `../blend/tokens.json`: the SwarmofHope tokens. A value written `iris:<name>` comes from Iris.
- `tools/build_web_assets.py` builds both into `swarmofhope/web/tokens.css`.
- `swarmofhope/web/ui.css`: the components, written by hand from those tokens.
- `bundle.css`: the original Iris component styles (`ir-` classes). The app no longer uses it. It is kept here for reference.
- Fonts in `swarmofhope/web/fonts/`: IBM Plex Sans and Mono (`IBM-Plex-OFL.txt`) and Cormorant Garamond (`OFL.txt`), all under the SIL Open Font License. They are bundled so that the app makes no font requests and works offline.

To change a colour, edit `design/blend/tokens.json` (or the Iris `tokens.json`), then run `python tools/build_web_assets.py`.
