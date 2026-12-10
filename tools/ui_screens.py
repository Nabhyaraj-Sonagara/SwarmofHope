"""Take screenshots of the web app at desktop, tablet and phone sizes, in light and dark.

Used by CI (the GitHub runner has Chrome). It starts the app with a tiny test model
and two in-process workers, asks one question, then saves PNG files.

    pip install playwright
    python tools/ui_screens.py out/      # uses the installed Chrome (channel="chrome")
"""
from __future__ import annotations

import os
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from swarmofhope.coordinator import Coordinator  # noqa: E402
from swarmofhope.server import serve  # noqa: E402
from swarmofhope.testmodel import make_tiny_model  # noqa: E402
from swarmofhope.worker import StageHost, WorkerServer  # noqa: E402

SIZES = {
    "desktop": (1440, 900, False),
    "tablet": (834, 1194, True),
    "phone": (390, 844, True),
}


def start_swarm():
    tmp = tempfile.mkdtemp(prefix="soh-ui-")
    os.environ.setdefault("SWARMOFHOPE_HOME", os.path.join(tmp, "home"))
    models = os.path.join(tmp, "models")
    make_tiny_model(os.path.join(models, "tiny-demo"), layers=8)
    coord = Coordinator(models, code="screens", discovery=False, device_id="ui-coordinator")
    srv = serve(coord, "127.0.0.1", 0)
    coord.start()
    for i, name in enumerate(["Studio Mac", "Living Room iPad"]):
        host = StageHost(name, None, "", device_id=f"ui-worker-{i}")
        w = WorkerServer(("127.0.0.1", 0), host)
        threading.Thread(target=w.serve_forever, daemon=True).start()
        coord.add_remote("127.0.0.1", w.server_address[1], "address")
    end = time.time() + 15
    while len([d for d in coord.devices.values() if d.state == "online"]) < 3 and time.time() < end:
        time.sleep(0.1)
    return f"http://127.0.0.1:{srv.server_address[1]}/"


def main(out: str) -> int:
    from playwright.sync_api import sync_playwright

    os.makedirs(out, exist_ok=True)
    url = start_swarm()
    errors: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(channel=os.environ.get("PW_CHANNEL", "chrome"))
        for scheme in ("light", "dark"):
            for label, (w, h, mobile) in SIZES.items():
                ctx = browser.new_context(viewport={"width": w, "height": h}, color_scheme=scheme,
                                          is_mobile=mobile, has_touch=mobile, device_scale_factor=2)
                page = ctx.new_page()
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
                page.goto(url)
                page.wait_for_timeout(1500)
                page.screenshot(path=os.path.join(out, f"{label}-{scheme}-1-empty.png"))
                box = page.locator("textarea").first
                box.fill("What is hope?")
                box.press("Enter")
                page.wait_for_timeout(2500)
                page.screenshot(path=os.path.join(out, f"{label}-{scheme}-2-answer.png"))
                for n, sel in ((3, "#open-map"), (4, "#open-models"), (5, "#add-device")):
                    if sel == "#add-device" and page.locator("#open-side").is_visible():
                        page.click("#open-side")
                        page.wait_for_timeout(400)
                        page.screenshot(path=os.path.join(out, f"{label}-{scheme}-5a-devices.png"))
                    page.click(sel)
                    page.wait_for_timeout(600)
                    page.screenshot(path=os.path.join(out, f"{label}-{scheme}-{n}-{sel[1:]}.png"))
                    page.keyboard.press("Escape")
                    page.wait_for_timeout(300)
                ctx.close()
        browser.close()
    print("saved screenshots to", out)
    if errors:
        print("page errors:\n  " + "\n  ".join(errors))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "screens"))
