"""Desktop app entry (used by the Mac .app and the .dmg).

It starts the coordinator and the web server on this device, then shows the
app in a native window (pywebview). Without pywebview it opens the default
browser. Phones and tablets on the same network use the group link that the
app shows under Add Device.

    python -m swarmofhope.desktop             open the app
    python -m swarmofhope.desktop --selftest  check the build and exit (used by CI)
"""
from __future__ import annotations

import os
import sys
import time
import webbrowser


def _start():
    from . import sysinfo
    from .__main__ import _saved_code
    from .coordinator import Coordinator
    from .server import DEFAULT_HTTP_PORT, serve

    models = os.environ.get("SWARMOFHOPE_MODELS") or os.path.join(sysinfo.data_dir(), "models")
    coord = Coordinator(models, code=os.environ.get("SWARMOFHOPE_CODE") or _saved_code(),
                        state_dir=sysinfo.data_dir())
    srv = serve(coord, "0.0.0.0", DEFAULT_HTTP_PORT)
    coord.start()
    return coord, f"http://127.0.0.1:{srv.server_address[1]}/"


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if "--selftest" in argv:
        from .selftest import main as selftest

        return selftest([])
    if "--version" in argv:
        from . import __version__

        print(__version__)
        return 0

    coord, url = _start()
    try:
        import webview  # pywebview
    except Exception:
        webview = None
    if webview is not None:
        webview.create_window("SwarmofHope", url, width=1280, height=820, min_size=(380, 560))
        webview.start()
        coord.stop()
        return 0
    webbrowser.open(url)
    print(f"SwarmofHope is running: {url}  (press Ctrl+C to stop)", flush=True)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        coord.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
