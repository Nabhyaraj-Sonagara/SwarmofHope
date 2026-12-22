"""Take screenshots of the web app at desktop, tablet and phone sizes, in light and dark.

Used by CI (the GitHub runner has Chrome). It starts the app with a tiny test model
and two in-process workers, asks one question, then saves PNG files. It also starts a
room member app, and checks what the member sees, also while its question waits.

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
    return coord, f"http://127.0.0.1:{srv.server_address[1]}/"


def start_member_app():
    """A room host with the tiny model, and an app with no model of its own that is a member of its room."""
    tmp = tempfile.mkdtemp(prefix="soh-ui-member-")
    make_tiny_model(os.path.join(tmp, "host-models", "tiny-demo"), layers=8)
    host = Coordinator(os.path.join(tmp, "host-models"), code="screens4", discovery=False, device_id="ui-room-host",
                       name="Study Desktop", lend_network=False)
    hsrv = serve(host, "127.0.0.1", 0)
    host.start()
    host_url = f"https://127.0.0.1:{hsrv.server_address[1]}"
    code = host.create_room()
    os.makedirs(os.path.join(tmp, "models"))
    coord = Coordinator(os.path.join(tmp, "models"), code="screens3", discovery=False, device_id="ui-member",
                        name="Kitchen Laptop", lend_network=False)
    srv = serve(coord, "127.0.0.1", 0)
    coord.start()
    coord.join_room(code)
    if not coord.check_host(host_url):
        raise RuntimeError("the member app did not find its room host")
    return host, f"http://127.0.0.1:{srv.server_address[1]}/"


def start_empty_app():
    """A second app with no model, to check the first step of the start list."""
    tmp = tempfile.mkdtemp(prefix="soh-ui-empty-")
    os.makedirs(os.path.join(tmp, "models"))
    coord = Coordinator(os.path.join(tmp, "models"), code="screens2", discovery=False, device_id="ui-empty")
    srv = serve(coord, "127.0.0.1", 0)
    coord.start()
    return f"http://127.0.0.1:{srv.server_address[1]}/"


# The app must never show a browser alert box: record any call as an error.
NO_ALERT_JS = "window.__alerts = []; window.alert = function (m) { window.__alerts.push(String(m)); };"

# Words that the main screen (header, side nav, chat) must not show. Technical facts stay in dialogs.
BANNED = ["layer", "lend", "plan", "chain", "swarm map", "group code"]

CLARITY_JS = """(args) => {
  const [wide, banned, checkThread] = args, bad = [];
  if (wide) for (const id of ['open-models', 'open-map', 'new-chat']) {
    const l = document.querySelector('#' + id + ' .header__label');
    const t = l && getComputedStyle(l).display !== 'none' ? l.textContent.trim() : '';
    if (t.length < 2) bad.push('header button #' + id + ' shows no text');
  }
  const parts = ['.cds--header', '#side'].concat(checkThread ? ['#thread'] : []);
  const text = parts.map(s => (document.querySelector(s) || {}).innerText || '').join(' ').toLowerCase();
  for (const w of banned) if (new RegExp('\\\\b' + w + 's?\\\\b').test(text)) bad.push('main screen shows the word "' + w + '"');
  if ((window.__alerts || []).length) bad.push('alert box: ' + window.__alerts.join(' | '));
  return bad;
}"""

START_JS = """() => {
  const steps = [...document.querySelectorAll('.start .cds--progress-step')];
  const cur = steps.findIndex(s => s.getAttribute('aria-current') === 'step');
  return {steps: steps.length, current: cur + 1};
}"""


LAYOUT_JS = """() => {
  const vw = innerWidth, vh = innerHeight, bad = [];
  const box = (sel) => { const e = document.querySelector(sel); if (!e) return null;
    const r = e.getBoundingClientRect(); const cs = getComputedStyle(e);
    return {x: r.x, y: r.y, w: r.width, h: r.height, shown: cs.display !== 'none' && cs.visibility !== 'hidden' && r.width > 0}; };
  if (document.documentElement.scrollWidth > vw + 1) bad.push('page scrolls sideways (' + document.documentElement.scrollWidth + ' > ' + vw + ')');
  const c = box('#composer');
  if (!c || !c.shown) bad.push('composer not shown');
  else if (c.x < 0 || c.x + c.w > vw + 1 || c.y + c.h > vh + 1) bad.push('composer outside the screen');
  const f = document.querySelector('#field');
  if (f && parseFloat(getComputedStyle(f).fontSize) < 16 && vw < 720) bad.push('message field under 16px on a phone (iOS zooms)');
  const side = box('#side'), open = box('#open-side');
  if (vw < 720) { if (!open || !open.shown) bad.push('no button to show devices on a phone'); }
  else if (!side || !side.shown) bad.push('device sidebar hidden on a wide screen');
  document.querySelectorAll('button, a').forEach(b => { const r = b.getBoundingClientRect();
    if (r.width > 0 && (r.x < -1 || r.x + r.width > vw + 1) && getComputedStyle(b).visibility !== 'hidden' && !b.closest('[hidden]') && !b.closest('#side')) bad.push('button outside the screen: ' + (b.getAttribute('aria-label') || b.textContent.trim()).slice(0, 30)); });
  const sh = box('.sheet');
  if (sh && sh.shown && (sh.x < -1 || sh.x + sh.w > vw + 1 || sh.y < -1 || sh.y + sh.h > vh + 1)) bad.push('sheet outside the screen');
  return bad;
}"""


def main(out: str) -> int:
    from playwright.sync_api import sync_playwright

    os.makedirs(out, exist_ok=True)
    _, url = start_swarm()
    empty_url = start_empty_app()
    host, member_url = start_member_app()
    errors: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(channel=os.environ.get("PW_CHANNEL", "chrome"))
        for scheme in ("light", "dark"):
            for label, (w, h, mobile) in SIZES.items():
                ctx = browser.new_context(viewport={"width": w, "height": h}, color_scheme=scheme,
                                          is_mobile=mobile, has_touch=mobile, device_scale_factor=2)
                ctx.add_init_script(NO_ALERT_JS)
                page = ctx.new_page()
                page.on("pageerror", lambda e: errors.append(str(e)))
                expect_400 = [False]  # the bad-repo step below gets a 400 on purpose; the browser logs it
                page.on("console", lambda m: errors.append(m.text) if m.type == "error" and not (expect_400[0] and "status of 400" in m.text) else None)
                where = f"{label}-{scheme}"

                # A new install: step 1 (get a model) is the current step.
                page.goto(empty_url)
                page.wait_for_timeout(1500)
                page.screenshot(path=os.path.join(out, f"{where}-0-no-model.png"))
                layout(page, f"{where} no model", errors)
                st = page.evaluate(START_JS)
                result(f"{where} start list with no model", st == {"steps": 3, "current": 1}, str(st), errors)
                clarity(page, f"{where} no model", w >= 720, True, errors)

                page.goto(url)
                page.wait_for_timeout(1500)
                page.screenshot(path=os.path.join(out, f"{where}-1-empty.png"))
                layout(page, f"{where} empty", errors)
                st = page.evaluate(START_JS)
                ready = page.locator(".ready .example").count()
                result(f"{where} ready screen with a model", st["steps"] == 0 and ready == 3, f"{st}, {ready} examples", errors)
                clarity(page, f"{where} empty", w >= 720, True, errors)
                box = page.locator("textarea").first
                box.fill("What is hope?")
                box.press("Enter")
                page.wait_for_timeout(2500)
                page.screenshot(path=os.path.join(out, f"{where}-2-answer.png"))
                layout(page, f"{where} answer", errors)
                clarity(page, f"{where} answer", w >= 720, False, errors)
                page.reload()
                page.wait_for_timeout(1500)
                result(f"{where} a new launch opens a new chat", page.locator(".msg").count() == 0, "old chat shown", errors)
                saved = page.locator("#chats .chat-row__open")
                result(f"{where} the last chat is listed under Chats", saved.count() >= 1 and "What is hope?" in (saved.first.text_content() or ""), str(saved.count()), errors)
                if w < 720:
                    page.click("#open-side")
                    page.wait_for_timeout(400)
                saved.first.click()
                page.wait_for_timeout(500)
                result(f"{where} a saved chat opens again", page.locator(".msg--user").count() >= 1, "no messages", errors)
                page.screenshot(path=os.path.join(out, f"{where}-2b-saved-chat.png"))
                page.click("#new-chat")
                page.wait_for_timeout(300)
                if w >= 720:
                    page.click("#open-side")
                    page.wait_for_timeout(300)
                    gone = not page.locator("#side").is_visible()
                    page.click("#open-side")
                    page.wait_for_timeout(300)
                    result(f"{where} menu button hides and shows the side panel", gone and page.locator("#side").is_visible(), "no change", errors)
                box.fill("What is hope?")
                box.press("Enter")
                page.wait_for_timeout(2500)
                for n, sel in ((3, "#open-map"), (4, "#open-models"), (5, "#add-device"), (6, "#join-room")):
                    if sel in ("#add-device", "#join-room") and w < 720:  # on a phone the side panel slides in
                        page.click("#open-side")
                        page.wait_for_timeout(400)
                        page.screenshot(path=os.path.join(out, f"{label}-{scheme}-{n}a-side.png"))
                    page.click(sel)
                    page.wait_for_timeout(600)
                    page.screenshot(path=os.path.join(out, f"{label}-{scheme}-{n}-{sel[1:]}.png"))
                    layout(page, f"{label}-{scheme} {sel[1:]}", errors)
                    page.keyboard.press("Escape")
                    page.wait_for_timeout(300)

                # An error shows as a Carbon toast, not as an alert box.
                page.click("#open-models")
                page.wait_for_timeout(400)
                page.fill("#hf-repo", "not a repo")
                expect_400[0] = True
                page.click("#hf-repo + .cds--btn")
                page.wait_for_timeout(800)
                expect_400[0] = False
                page.screenshot(path=os.path.join(out, f"{where}-7-error-toast.png"))
                result(f"{where} error toast", page.locator(".cds--toast-notification--error").count() >= 1, "no toast", errors)
                clarity(page, f"{where} error", False, False, errors)
                page.keyboard.press("Escape")

                # A room member: the host's model, and the text while its question waits.
                page.goto(member_url)
                page.wait_for_timeout(1500)
                label = page.locator("#open-models .header__label").text_content() or ""
                result(f"{where} member shows the room's model", label.startswith("Model: tiny"), label, errors)
                st = page.evaluate(START_JS)
                ready = page.locator(".ready .example").count()
                result(f"{where} member ready screen", st["steps"] == 0 and ready == 3, f"{st}, {ready} examples", errors)
                page.screenshot(path=os.path.join(out, f"{where}-8-member.png"))
                layout(page, f"{where} member", errors)
                clarity(page, f"{where} member", w >= 720, True, errors)
                ticket = host.queue.join("here")  # an answer for another device runs on the host
                host.queue.wait_turn(ticket)
                try:
                    box = page.locator("textarea").first
                    box.fill("Are you there?")
                    box.press("Enter")
                    page.wait_for_timeout(1200)
                    page.screenshot(path=os.path.join(out, f"{where}-9-member-waits.png"))
                    wait = page.locator(".cds--inline-loading").first.text_content() or ""
                    result(f"{where} member waiting text", "1 question is before yours" in wait, wait, errors)
                finally:
                    host.queue.leave(ticket)
                page.wait_for_timeout(2500)
                done = page.locator(".msg--ai .msg__body").count()
                result(f"{where} member gets its answer", done >= 1, str(done), errors)
                ctx.close()
        browser.close()
    print("saved screenshots to", out)
    if errors:
        print("page errors:\n  " + "\n  ".join(errors))
        return 1
    return 0


def result(name: str, ok: bool, detail: str, errors: list[str]) -> None:
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + ("" if ok else ": " + detail), flush=True)
    if not ok:
        errors.append(f"{name}: {detail}")


def clarity(page, where: str, wide: bool, check_thread: bool, errors: list[str]) -> None:
    bad = page.evaluate(CLARITY_JS, [wide, BANNED, check_thread])
    result(f"clarity {where}", not bad, "; ".join(bad), errors)


def layout(page, where: str, errors: list[str]) -> None:
    bad = page.evaluate(LAYOUT_JS)
    print(f"  {'PASS' if not bad else 'FAIL'}  layout {where}" + ("" if not bad else ": " + "; ".join(bad)), flush=True)
    errors.extend(f"{where}: {b}" for b in bad)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "screens"))
