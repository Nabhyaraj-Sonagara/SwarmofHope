"""Desktop window for the SwarmofHope app (the Mac .app, the Start menu and app menu launchers).

`swarmofhope` (and `swarmofhope app`) starts the coordinator and the web server on this
device, then shows the app in its own window:

1. webview      pywebview's native window (WebKit on macOS, Edge WebView2 on Windows,
                GTK or Qt on Linux). Closing the window stops the app.
2. app-browser  Linux only, when pywebview has no backend: Chrome, Chromium or Edge in
                app mode (a window with no tabs and no address bar).
3. browser      the default browser.
4. none         no display (a server): nothing opens.

In the browser modes the app stops when no page on this device has asked for the status
for a minute. Phones and tablets use the link under "Use on a phone".

    python -m swarmofhope.desktop             open the app
    python -m swarmofhope.desktop --selftest  check the build and exit (used by CI)
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
import webbrowser

DEFAULT_PORT = 8470
APP_BROWSERS = ["google-chrome", "google-chrome-stable", "chromium", "chromium-browser",
                "microsoft-edge", "microsoft-edge-stable"]


def has_display() -> bool:
    """A window can open: always on macOS and Windows, on Linux only with X11 or Wayland."""
    if sys.platform in ("darwin", "win32"):
        return True
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


# ---------------------------------------------------------------- one app per device
def _state_file() -> str:
    from . import sysinfo

    return os.path.join(sysinfo.data_dir(), "app.json")


def write_state(port: int) -> None:
    try:
        with open(_state_file(), "w") as f:
            json.dump({"pid": os.getpid(), "port": port}, f)
    except OSError:
        pass


def clear_state() -> None:
    try:
        with open(_state_file()) as f:
            if json.load(f).get("pid") != os.getpid():
                return
        os.remove(_state_file())
    except (OSError, ValueError):
        pass


def saved_port() -> int:
    try:
        with open(_state_file()) as f:
            return int(json.load(f).get("port") or 0)
    except (OSError, ValueError, TypeError):
        return 0


def probe(port: int, timeout: float = 2.0) -> dict | None:
    """The status of a SwarmofHope app on this device at this port, or None."""
    url = f"http://127.0.0.1:{port}/api/status"
    for _ in range(2):  # one retry: the app may be busy loading a model
        try:
            with urllib.request.urlopen(url, timeout=timeout) as r:
                st = json.load(r)
            if isinstance(st, dict) and isinstance(st.get("devices"), list) and isinstance(st.get("version"), str):
                return st
            return None
        except (OSError, ValueError):
            continue
    return None


def running_app(ports: list[int] | None = None, timeout: float = 2.0) -> str | None:
    """The address of the SwarmofHope app that already runs on this device, or None."""
    if ports is None:
        ports = [saved_port(), DEFAULT_PORT]
    seen = set()
    for p in ports:
        if not p or p in seen:
            continue
        seen.add(p)
        if probe(p, timeout) is not None:
            return f"http://127.0.0.1:{p}/"
    return None


# ---------------------------------------------------------------- windows
def _webview(url: str) -> bool:
    """Show a pywebview window and wait until it closes. False if pywebview cannot run here."""
    try:
        import webview  # pywebview
    except Exception:
        return False
    from . import sysinfo

    try:
        webview.create_window("SwarmofHope", url, width=1280, height=820, min_size=(380, 560))
        kw = {"private_mode": False, "storage_path": os.path.join(sysinfo.data_dir(), "window")}
        if sys.platform == "win32":
            kw["gui"] = "edgechromium"
        try:
            webview.start(**kw)
        except TypeError:  # an older pywebview without these options
            webview.start()
        return True
    except Exception as e:
        print(f"SwarmofHope: the native window did not open ({e}). Trying the browser.", file=sys.stderr, flush=True)
        return False


def _app_browser(url: str) -> bool:
    """Linux: open Chrome, Chromium or Edge as an app window. Do not wait for it."""
    for name in APP_BROWSERS:
        exe = shutil.which(name)
        if not exe:
            continue
        try:
            subprocess.Popen([exe, f"--app={url}", "--new-window"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True)
            return True
        except OSError:
            continue
    return False


def open_window(url: str, mode: str = "auto") -> str:
    """Open the app. Returns the way it opened: webview, app-browser, browser or none.

    webview blocks until the window closes. The other ways return at once.
    mode "browser" opens the default browser; mode "none" opens nothing.
    """
    if mode == "none":
        return "none"
    if mode == "browser":
        webbrowser.open(url)
        return "browser"
    if not has_display():
        return "none"
    if _webview(url):
        return "webview"
    if sys.platform.startswith("linux") and _app_browser(url):
        return "app-browser"
    webbrowser.open(url)
    return "browser"


def wait_for_pages(coord, idle: float = 60.0, first: float = 120.0, tick: float = 1.0) -> None:
    """Return when no page on this device has polled the app for `idle` seconds
    (`first` seconds before the first poll). The page polls every 1.5 s."""
    start = time.time()
    while True:
        last = getattr(coord, "last_local_poll", 0.0) or 0.0
        now = time.time()
        if (last and now - last > idle) or (not last and now - start > first):
            return
        time.sleep(tick)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if "--selftest" in argv:
        from .selftest import main as selftest

        return selftest([])
    if "--version" in argv:
        from . import __version__

        print(__version__)
        return 0
    from .__main__ import app_main

    argv = [a for a in argv if not a.startswith("-psn_")]  # macOS adds a process serial number to apps opened from Finder
    return app_main(argv) or 0


if __name__ == "__main__":
    sys.exit(main())
