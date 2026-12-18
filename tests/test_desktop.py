"""Tests for the desktop launcher (swarmofhope/desktop.py and `swarmofhope app`).

Checks:
  1. running_app() finds a running app, and ignores a closed port and a wrong reply
  2. open_window() picks the right way: none, browser, app-browser
  3. wait_for_pages() stops when no page polls, and waits while pages poll
  4. a second `swarmofhope app` opens a window on the running app and starts no coordinator
  5. the server records polls from this device
  6. the app's own name and icon: _identity() before `import webview`, icon passed to start(),
     the retry order for an older pywebview, and every icon file with its sizes
  7. copy and paste in the Mac window: the clipboard bridge the page calls (a real round trip on macOS)

Opens no real window or browser. Runs on Linux, macOS and Windows.   Run:  python -m tests.test_desktop
"""
from __future__ import annotations

import json
import os
import socket
import struct
import sys
import tempfile
import threading
import time
import types
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
os.environ["SWARMOFHOPE_ENGINE"] = "numpy"  # these tests check the numpy engine (tests/test_mlx.py checks MLX)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["SWARMOFHOPE_HOME"] = tempfile.mkdtemp(prefix="soh-desktop-")

from swarmofhope import __main__ as cli, desktop  # noqa: E402
from swarmofhope.coordinator import Coordinator  # noqa: E402
from swarmofhope.server import serve  # noqa: E402

failures = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global failures
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail and not ok else ""), flush=True)
    failures += 0 if ok else 1


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class Fake(BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps({"devices": []}).encode()  # no "version": not SwarmofHope
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def main() -> int:
    models = os.path.join(os.environ["SWARMOFHOPE_HOME"], "models")
    os.makedirs(models, exist_ok=True)
    coord = Coordinator(models, code="testcode", discovery=False, device_id="desktop-test")
    srv = serve(coord, "127.0.0.1", 0)
    coord.start()
    port = srv.server_address[1]

    print("1. running_app()")
    check("finds the running app", desktop.running_app([port], timeout=2) == f"http://127.0.0.1:{port}/")
    check("a closed port is no app", desktop.running_app([free_port()], timeout=0.5) is None)
    fake = HTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=fake.serve_forever, daemon=True).start()
    check("a reply with no version is no app", desktop.running_app([fake.server_address[1]], timeout=1) is None)
    desktop.write_state(port)
    check("the saved port is probed first", desktop.saved_port() == port and desktop.running_app(timeout=2) == f"http://127.0.0.1:{port}/")

    print("2. open_window()")
    opened = []
    real = (desktop.has_display, desktop._webview, desktop._app_browser, desktop.webbrowser.open, desktop.sys)
    desktop.webbrowser.open = lambda u: opened.append(u) or True
    try:
        desktop.has_display = lambda: False
        check("no display opens nothing", desktop.open_window("http://127.0.0.1:1/") == "none" and not opened)
        check("--no-window opens nothing", desktop.open_window("http://127.0.0.1:1/", "none") == "none" and not opened)
        check("--browser opens the browser", desktop.open_window("http://127.0.0.1:1/", "browser") == "browser" and opened == ["http://127.0.0.1:1/"])
        opened.clear()
        desktop.has_display = lambda: True
        desktop._webview = lambda u: True
        check("the native window comes first", desktop.open_window("http://x/") == "webview" and not opened)
        desktop._webview = lambda u: False
        desktop.sys = types.SimpleNamespace(platform="linux", stderr=sys.stderr)
        desktop._app_browser = lambda u: True
        check("Linux with no native window opens an app window", desktop.open_window("http://x/") == "app-browser" and not opened)
        desktop._app_browser = lambda u: False
        check("with no Chrome it opens the browser", desktop.open_window("http://x/") == "browser" and opened == ["http://x/"])
        opened.clear()
        desktop.sys = types.SimpleNamespace(platform="darwin", stderr=sys.stderr)
        desktop._app_browser = lambda u: opened.append("app") or True
        check("macOS does not use the app-browser way", desktop.open_window("http://x/") == "browser" and opened == ["http://x/"])
    finally:
        desktop.has_display, desktop._webview, desktop._app_browser, desktop.webbrowser.open, desktop.sys = real
    if os.name == "posix":
        d = tempfile.mkdtemp(prefix="soh-path-")
        exe = os.path.join(d, "chromium")
        with open(exe, "w") as f:
            f.write("#!/bin/sh\nexit 0\n")
        os.chmod(exe, 0o755)
        old = os.environ.get("PATH", "")
        os.environ["PATH"] = d
        try:
            check("finds Chromium on PATH", desktop._app_browser("http://x/"))
            os.environ["PATH"] = tempfile.mkdtemp(prefix="soh-empty-")
            check("no Chromium on PATH", not desktop._app_browser("http://x/"))
        finally:
            os.environ["PATH"] = old

    print("3. wait_for_pages()")
    idle = types.SimpleNamespace(last_local_poll=0.0)
    t = time.time()
    desktop.wait_for_pages(idle, idle=0.3, first=0.5, tick=0.05)
    check("stops when no page ever polls", 0.4 < time.time() - t < 3)
    busy = types.SimpleNamespace(last_local_poll=time.time())
    stop = threading.Event()

    def keep_polling():
        while not stop.is_set():
            busy.last_local_poll = time.time()
            time.sleep(0.05)

    threading.Thread(target=keep_polling, daemon=True).start()
    done = threading.Event()
    threading.Thread(target=lambda: (desktop.wait_for_pages(busy, idle=0.3, first=0.3, tick=0.05), done.set()), daemon=True).start()
    check("waits while pages poll", not done.wait(1.0))
    stop.set()
    check("stops after the pages stop", done.wait(3.0))

    print("4. a second launch")
    real_open = desktop.open_window
    calls = []
    desktop.open_window = lambda url, mode="auto": calls.append((url, mode)) or "none"
    try:
        rc = cli.app_main(["--no-window"])
        check("opens a window on the running app", rc == 0 and calls == [(f"http://127.0.0.1:{port}/", "none")], str(calls))
        calls.clear()
        rc = cli.app_main(["--no-browser"])
        check("--no-browser still works", rc == 0 and calls == [(f"http://127.0.0.1:{port}/", "none")], str(calls))
        calls.clear()
        rc = cli.app_main(["--browser"])
        check("--browser opens the browser", rc == 0 and calls == [(f"http://127.0.0.1:{port}/", "browser")], str(calls))
        calls.clear()
        rc = cli.app_main(["--no-window", "--new-room"])
        check("room options are refused while the app runs", rc == 1 and not calls)
    finally:
        desktop.open_window = real_open

    print("5. polls from this device")
    coord.last_local_poll = before = 0.0  # the Windows clock can show the same time for two polls in a row
    urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=5).read()
    check("the server records the poll", coord.last_local_poll > before)

    desktop.clear_state()
    check("the state file is removed", desktop.saved_port() == 0)
    coord.stop()
    srv.shutdown()
    fake.shutdown()

    print("6. the app's own name and icon")
    from swarmofhope import APP_NAME
    check("the display name is Swarm of Hope", APP_NAME == "Swarm of Hope")
    order, starts = [], []

    class FakeWebview(types.ModuleType):
        def create_window(self, title, url, **kw):
            order.append(("window", title))
            windows.append(dict(kw))

        def start(self, **kw):
            starts.append(dict(kw))
            if "icon" in kw and fail_icon[0]:
                raise TypeError("unexpected keyword argument 'icon'")
            if kw and fail_all[0]:
                raise TypeError("unexpected keyword argument")

    fail_icon, fail_all, windows = [False], [False], []
    real_identity, real_mod = desktop._identity, sys.modules.get("webview")

    def fake_identity():
        order.append(("identity", ""))
        return []

    desktop._identity = fake_identity
    try:
        sys.modules["webview"] = FakeWebview("webview")  # stands in for pywebview: opens no window
        ok = desktop._webview("http://x/")
        check("the window opens with the app's name", ok and ("window", APP_NAME) in order, order)
        check("_identity() runs before the window", order and order[0][0] == "identity", order)
        api = windows[0].get("js_api") if windows else None
        if sys.platform == "darwin":
            check("macOS: the window gets the clipboard (copy and paste)", isinstance(api, desktop.Clipboard), windows)
        else:
            check("not macOS: the window keeps its own copy and paste", api is None, windows)
        check("start() gets the icon", starts and starts[0].get("icon") == desktop.window_icon(), starts)
        starts.clear(); fail_icon[0] = True
        desktop._webview("http://x/")
        check("an older pywebview: start() again without icon", len(starts) == 2 and "icon" not in starts[1]
              and "storage_path" in starts[1], starts)
        starts.clear(); fail_all[0] = True
        desktop._webview("http://x/")
        check("a very old pywebview: start() with no options", len(starts) == 3 and starts[2] == {}, starts)
    finally:
        desktop._identity = real_identity
        if real_mod is not None:
            sys.modules["webview"] = real_mod
        else:
            sys.modules.pop("webview", None)
    try:
        steps = desktop._identity()
        check("_identity() never raises", isinstance(steps, list), steps)
    except Exception as e:
        check("_identity() never raises", False, repr(e))
    if sys.platform == "win32":
        check("Windows: the window gets its own taskbar group", "app-id" in steps, steps)

    print("7. copy and paste in the Mac window")
    clip = desktop.Clipboard()
    check("the page sees clipboard_read and clipboard_write", callable(getattr(clip, "clipboard_read", None))
          and callable(getattr(clip, "clipboard_write", None)))
    check("js_api() is the clipboard on macOS only", (desktop.js_api() is not None) == (sys.platform == "darwin"))
    if sys.platform == "darwin":
        saved = clip.clipboard_read()
        text = "Swarm of Hope \u2014 copy test \u2728"
        wrote = clip.clipboard_write(text)
        back = clip.clipboard_read()
        clip.clipboard_write(saved)
        check("macOS: a copy comes back on paste", wrote and back == text, repr(back))
    web = os.path.join(ROOT, "swarmofhope", "web")
    with open(os.path.join(web, "app.js")) as f:
        js = f.read()
    check("app.js uses the clipboard API for Cmd+C, Cmd+X, Cmd+V", "clipboard_read" in js and "clipboard_write" in js
          and 'k === "v"' in js and 'k === "c"' in js and 'k === "x"' in js)
    check("app.js has its own Cut/Copy/Paste menu", "contextmenu" in js and "edit-menu" in js)

    def png_size(path):
        with open(path, "rb") as f:
            head = f.read(24)
        return struct.unpack(">II", head[16:24]) if head[:8] == b"\x89PNG\r\n\x1a\n" else None

    icons = desktop.ICONS
    for name, size in (("icon-1024.png", 1024), ("icon-512.png", 512), ("icon-192.png", 192), ("apple-touch-icon.png", 180),
                       ("app-icon-1024.png", 1024), ("app-icon-512.png", 512)):
        check(f"{name} is {size} x {size}", png_size(os.path.join(icons, name)) == (size, size))
    with open(os.path.join(icons, "icon.ico"), "rb") as f:
        data = f.read()
    _, kind, n = struct.unpack("<HHH", data[:6])
    sizes = sorted((data[6 + 16 * i] or 256) for i in range(n))
    check("icon.ico has 16 to 256 px", kind == 1 and sizes == [16, 24, 32, 48, 64, 128, 256], sizes)
    with open(os.path.join(icons, "mark.svg")) as f:
        svg = f.read()
    check("mark.svg is the diamond mark", "<title>Swarm of Hope</title>" in svg and "diamond" in svg
          and svg.count("<circle") == 5 and svg.count("<line") == 4)
    check("the window icon file exists", os.path.isfile(desktop.window_icon()))
    print("ALL PASS" if not failures else f"{failures} FAILED")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
