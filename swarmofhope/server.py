"""The app's HTTP server: the web app (desktop, tablet, phone), its API, and weights for workers.

    GET  /                         the web app
    GET  /api/status               devices, model, plan, recent events
    POST /api/chat                 {"messages": [...]} -> server-sent events: queued, token, heal, done, error
                                   (a room member sends it on to its room host)
    POST /api/devices              {"address": "host:port"} add a worker by address
    POST /api/devices/<id>         {"enabled": bool} lend or stop lending a device; {"remove": true}
    POST /api/plan                 split the model again now
    POST /api/settings             {"mode": "spread" | "fewest", "speculative": "auto" | "lookup" | "model" | "off",
                                    "draft": model id, "draft_k": 1-8, "balance": bool,
                                    "weights": "auto" | "float32" | "int8"}
    POST /api/models/select        {"id": ...}
    POST /api/models/download      {"repo": "owner/name"} from Hugging Face
    POST /api/join                 a worker or room member tells the room host where it is
    POST /api/room/create          make a room on this device -> {"code": "K7Q2PM"}   (this device only)
    POST /api/room/join            {"code": "K7Q2PM"} join a room                     (this device only)
    POST /api/room/leave           leave the room, run models alone again             (this device only)
    POST /api/secure/hello         {"kind": "room" | "group", "x"} two devices prove to each other
    POST /api/secure/prove         {"sid", "proof"}  that they know the code (secure.py; no code needed)
    GET  /api/room/info            the room's model, for room members                  (room code)
    GET  /join?code=K7Q2PM         a page that asks, then joins that room             (this device only)
    GET  /weights/<model>/<file>   byte ranges of weight files, for workers
    POST /v1/chat/completions      OpenAI-compatible (stream or not)
    GET  /v1/models

Requests from this device are always allowed. Requests from other devices need the
group code (the link the app shows has it), so only people you give the link to can use it.
Room members may also join, fetch weights, read the room's model and chat with the room code.
Wrong codes are rate-limited. Every question waits in one queue and runs in the order it arrived.
"""
from __future__ import annotations

import hmac
import html
import http.client
import json
import mimetypes
import os
import secrets
import select
import ssl
import sys
import threading
import time
import urllib.parse
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import __version__, hub, rooms, secure, sysinfo
from .coordinator import Coordinator, QueueFull, render_chat

WEB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
DEFAULT_HTTP_PORT = 8470
MAX_PROMPT = 8192  # prompt tokens, for every asker
MAX_NEW = 4096  # new tokens, for every asker
PROXY_TIMEOUT = 20.0  # a member waits this long for a byte from its room host


class Handler(BaseHTTPRequestHandler):
    server_version = "SwarmofHope/" + __version__
    protocol_version = "HTTP/1.1"

    @property
    def coord(self) -> Coordinator:
        return self.server.coord  # type: ignore[attr-defined]

    def log_message(self, fmt, *args):  # keep the terminal quiet
        if os.environ.get("SWARMOFHOPE_DEBUG"):
            super().log_message(fmt, *args)

    # ---- helpers -------------------------------------------------------------
    def _local(self) -> bool:
        """A request from this device, by a page or program that addressed it as this device.

        The Host check stops DNS rebinding: a web site whose name points to 127.0.0.1 must not
        count as this device.
        """
        ip = self.client_address[0]
        if not (ip.startswith("127.") or ip in ("::1", "::ffff:127.0.0.1")):
            return False
        raw = (self.headers.get("Host") or "").strip().lower()
        host = raw[1:raw.find("]")] if raw.startswith("[") else raw.split(":", 1)[0]
        return host in ("", "127.0.0.1", "localhost", "::1") or host.startswith("127.")

    def _given_code(self) -> str:
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        if "code" in q:
            return q["code"][0]
        if self.headers.get("X-Swarm-Code"):
            return self.headers["X-Swarm-Code"]
        auth = self.headers.get("Authorization", "")
        if auth.startswith("Bearer "):
            return auth[7:]
        c = SimpleCookie(self.headers.get("Cookie", ""))
        return c["soh_code"].value if "soh_code" in c else ""

    def _allowed(self, room_too: bool = False) -> str | None:
        """Who asks: "local" (this device), "group" (the group code), "room" (the room code), or None.

        room_too: the room code also counts (joins, weights, room info and chat on a room host).
        """
        if self._local():
            return "local"
        ip, c = self.client_address[0], self.coord
        if c.throttle.blocked(ip):
            self._blocked = True
            return None
        given = self._given_code()
        if room_too and self.path.startswith("/weights/") and self._encrypted() \
                and hmac.compare_digest(given.encode(), c.weights_code.encode()):
            return "weights"
        if hmac.compare_digest(given.encode(), c.code.encode()):
            return "group"
        room = c.room
        if room_too and room and room["role"] == "host" and hmac.compare_digest(given.encode(), room["code"].encode()):
            if self._encrypted():
                return "room"
            self._plain = True  # an older version sent it for all to read
            return None
        if given:
            c.throttle.fail(ip)
        return None

    def _encrypted(self) -> bool:
        return isinstance(self.connection, ssl.SSLSocket)

    def _refuse(self, msg: str = "wrong group code") -> None:
        if getattr(self, "_plain", False):
            return self._update()
        self._drain()
        if getattr(self, "_blocked", False):
            return self._error(429, "Too many wrong codes. Wait two minutes.")
        return self._error(401, msg)

    def _drain(self) -> None:
        """Read the body of a request that is refused. Closing with unread bytes can lose the answer."""
        self.close_connection = True
        n = int(self.headers.get("Content-Length") or 0)
        if 0 < n <= 1 << 16:
            self.rfile.read(n)

    def _update(self) -> None:
        self.coord.old_device(self.client_address[0])
        self._drain()
        return self._error(426, secure.UPDATE)

    def _secure_post(self, path: str) -> None:
        """The two steps of the code check (secure.py). Anyone can ask, so wrong proofs are counted."""
        if not self._encrypted():
            return self._update()
        c, ip = self.coord, self.client_address[0]
        n = int(self.headers.get("Content-Length") or 0)
        if c.throttle.blocked(ip) or not 0 <= n <= 4096:
            self._drain()
            return self._error(429, "Too many wrong codes. Wait two minutes.") if n <= 4096 \
                else self._error(413, "request too large")
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
            if not isinstance(body, dict):
                raise ValueError("bad request")
            if path == "/api/secure/hello":
                kind, room = body.get("kind"), c.room
                if kind == "room" and not (room and room["role"] == "host"):
                    return self._error(404, "This device does not host a room.")
                if kind not in ("room", "group"):
                    raise ValueError("bad request")
                side = secure.ServerSide(kind, room["code"] if kind == "room" else c.code, body.get("x"),
                                         self.server.identity.fingerprint)  # type: ignore[attr-defined]
                return self._json({"sid": self.server.keep(side), "y": side.y,  # type: ignore[attr-defined]
                                   "id": c.local_host.id, "version": __version__})
            side = self.server.take(str(body.get("sid", "")))  # type: ignore[attr-defined]
            proof = side.finish(body.get("proof", "")) if side else None
        except ValueError as e:
            return self._error(400, str(e))
        if proof is None:
            if side:
                c.throttle.fail(ip)
            return self._error(401, secure.WRONG_CODE)
        return self._json({"proof": proof})

    def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, obj, code: int = 200) -> None:
        self._send(code, json.dumps(obj).encode(), "application/json")

    def _error(self, code: int, msg: str) -> None:
        self._json({"error": msg}, code)

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if n > 4 << 20:
            raise ValueError("request too large")
        raw = self.rfile.read(n) if n else b"{}"
        return json.loads(raw or b"{}")

    def _same_origin(self) -> bool:
        """Refuse cross-site POSTs from a web page in a browser (they would carry the cookie)."""
        origin = self.headers.get("Origin")
        if not origin:
            return True
        return urllib.parse.urlsplit(origin).netloc == self.headers.get("Host", "")

    # ---- GET -----------------------------------------------------------------
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        url = urllib.parse.urlsplit(self.path)
        path = url.path
        if path.startswith("/weights/"):
            return self._weights(path)
        if path in ("/join", "/pair"):
            return self._room_page(url.query)
        if path == "/api/room/hello":  # version 0.3 asked here, unencrypted
            return self._update()
        if path == "/api/room/info":
            kind = self._allowed(room_too=True)
            if kind not in ("local", "room"):
                return self._refuse()
            if self.coord.role != "host":
                return self._error(404, "This device does not host a room.")
            return self._json(self.coord.host_room_info())
        if not self._allowed():
            if path in ("/", "/index.html"):
                return self._send(401, _locked_page(), "text/html; charset=utf-8")
            if path.startswith("/static/") or path in ("/manifest.webmanifest", "/sw.js"):
                return self._static(path)
            return self._refuse("This device needs the phone link. Open the link under Use on a phone in the app.")
        if "code" in urllib.parse.parse_qs(url.query) and not self._local():
            # remember the code in a cookie, then drop it from the address bar
            return self._send(303, b"", "text/plain", {
                "Location": path or "/",
                "Set-Cookie": f"soh_code={self.coord.code}; Path=/; Max-Age=31536000; SameSite=Strict; HttpOnly"
                              + ("; Secure" if self._encrypted() else "")})
        if path == "/api/status":
            st = self.coord.status()
            st["join"] = self._join_info()
            st["here"] = self._local()  # the browser runs on this device: it may create, join or leave a room
            if st["here"]:
                self.coord.last_local_poll = time.time()  # the desktop launcher stops when no page polls
            st["suggested"] = hub.SUGGESTED
            st["owners"] = hub.OWNERS
            st["version"] = __version__
            text, room = json.dumps(st), self.coord.room
            if room and not st["here"]:
                # A phone can use the plain link, and others can read that. The room code is what keeps them
                # out of the encrypted links, so it shows only on this device (also not in links and events).
                text = text.replace(room["code"], "\\u2022" * 6)
            return self._send(200, text.encode(), "application/json")
        if path == "/v1/models":
            m = self.coord.model
            data = [{"id": m.id, "object": "model", "owned_by": "swarmofhope"}] if m else []
            return self._json({"object": "list", "data": data})
        return self._static(path)

    def _room_page(self, query: str) -> None:
        """Ask the person on this device to join a room. Only this device can open it."""
        if not self._local():
            return self._error(403, "Open this link on the device that should join the room.")
        try:
            code = rooms.normalize(urllib.parse.parse_qs(query).get("code", [""])[0])
        except ValueError as e:
            return self._error(400, str(e))
        page = ("<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
                "<title>Join Room · Swarm of Hope</title>" + _HEAD +
                "<body class='cds--root locked'><main class=locked__card>"
                f"<img src=/static/icons/mark.svg width=32 height=32 alt=''><h1 class=locked__title>Join Room {code}?</h1>"
                "<p>This device will join the room. It lends its memory to the room, and you can chat with "
                "the room's model. The devices in a room share the work on each answer.</p>"
                f"<form method=post action=/join><input type=hidden name=code value='{code}'>"
                "<button class='cds--btn cds--btn--primary' type=submit>Join Room</button></form></main>" + _THEME + "</body>")
        self._send(200, page.encode(), "text/html; charset=utf-8", {"Cache-Control": "no-store"})

    def _room_post(self, path: str) -> None:
        """Create, join or leave a room. These change this device, so only this device may ask."""
        if not self._local():
            return self._error(403, "Only this device can create, join or leave its room.")
        if not self._same_origin():
            return self._error(403, "cross-site request refused")
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(min(n, 4096)).decode("utf-8", "replace") if n else ""
        is_json = "json" in (self.headers.get("Content-Type") or "") or path.startswith("/api/")
        try:
            body = json.loads(raw or "{}") if is_json else {k: v[0] for k, v in urllib.parse.parse_qs(raw).items()}
        except ValueError:
            body = {}
        c = self.coord
        try:
            if path == "/api/room/create":
                c.create_room()
            elif path == "/api/room/leave":
                c.leave_room()
            else:  # /api/room/join, /join (form), /pair (old links)
                c.join_room(str(body.get("code", "")))
        except ValueError as e:
            return self._error(400, str(e))
        if not path.startswith("/api/"):
            return self._send(303, b"", "text/plain", {"Location": "/"})
        return self._json({"ok": True, "room": c.room_info()})

    def _join_info(self) -> dict:
        port = self.server.server_address[1]
        ips = [ip for ip in sysinfo.lan_addresses() if not ip.startswith("127.")]
        c = self.coord.code
        return {
            "code": c,
            "links": [f"http://{ip}:{port}/?code={c}" for ip in ips],
            # The same page, encrypted. The browser warns once: it does not know this device's certificate.
            "secure_links": [f"https://{ip}:{port}/?code={c}" for ip in ips],
            "worker": f"swarmofhope worker --join {ips[0] if ips else '<this-ip>'}:{port} --code {c}",
            # In a room you host: open this on another device that runs the app, to join the room there.
            "room_link": (f"http://127.0.0.1:{DEFAULT_HTTP_PORT}/join?code={self.coord.room['code']}"
                          if self.coord.role == "host" else ""),
            "room_worker": (f"swarmofhope worker --room {self.coord.room['code']}" if self.coord.role == "host" else ""),
            "lending": bool(self.coord.worker_port),
        }

    def _static(self, path: str) -> None:
        if path in ("", "/"):
            path = "/index.html"
        if path.startswith("/static/"):
            path = path[len("/static"):]
        full = os.path.abspath(os.path.join(WEB, path.lstrip("/")))
        if not full.startswith(WEB + os.sep) or not os.path.isfile(full):
            return self._error(404, "not found")
        with open(full, "rb") as f:
            body = f.read()
        ctype = {".webmanifest": "application/manifest+json", ".js": "text/javascript",
                 ".svg": "image/svg+xml", ".css": "text/css"}.get(os.path.splitext(full)[1]) \
            or mimetypes.guess_type(full)[0] or "application/octet-stream"
        if ctype.startswith("text/") and "charset" not in ctype:
            ctype += "; charset=utf-8"
        extra = {"Cache-Control": "no-cache"}
        if full.endswith(".html"):
            extra["Content-Security-Policy"] = ("default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
                                                "font-src 'self'; connect-src 'self'; frame-ancestors 'none'")
        self._send(200, body, ctype, extra)

    def _weights(self, path: str) -> None:
        if not self._allowed(room_too=True):
            return self._refuse()
        parts = path.split("/")
        if len(parts) != 4:
            return self._error(404, "not found")
        mid, fname = urllib.parse.unquote(parts[2]), urllib.parse.unquote(parts[3])
        m = self.coord.model
        if m is None or mid != m.id or "/" in fname or "\\" in fname or not fname.endswith(".safetensors"):
            return self._error(404, "not found")
        full = os.path.join(m.folder, fname)
        if not os.path.isfile(full):
            return self._error(404, "not found")
        size = os.path.getsize(full)
        start, end = 0, size - 1
        rng = self.headers.get("Range", "")
        if rng.startswith("bytes="):
            a, _, b = rng[6:].partition("-")
            start, end = int(a or 0), min(int(b) if b else size - 1, size - 1)
            if start > end:
                return self._error(416, "bad range")
        n = end - start + 1
        self.send_response(206 if rng else 200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(n))
        if rng:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        with open(full, "rb") as f:
            f.seek(start)
            left = n
            while left:
                chunk = f.read(min(left, 1 << 20))
                if not chunk:
                    break
                self.wfile.write(chunk)
                left -= len(chunk)

    # ---- POST ----------------------------------------------------------------
    def do_POST(self):
        path = urllib.parse.urlsplit(self.path).path
        if path in ("/join", "/pair") or path.startswith("/api/room/"):
            return self._room_post(path)
        if path.startswith("/api/secure/"):
            return self._secure_post(path)
        if path == "/api/join" and not self._encrypted() and not self._local():
            return self._update()
        kind = self._allowed(room_too=path in ("/api/join", "/api/chat"))
        if not kind:
            return self._refuse()
        if not self._same_origin():
            return self._error(403, "cross-site request refused")
        try:
            body = self._body()
        except ValueError as e:
            return self._error(400, str(e))
        c = self.coord
        try:
            if path == "/api/chat":
                return self._chat(body, openai=False, kind=kind)
            if path == "/v1/chat/completions":
                return self._chat(body, openai=True, kind=kind)
            if path == "/api/join":
                port = int(body.get("port", 0))
                if not 0 < port < 65536:
                    return self._error(400, "bad port")
                c.add_remote(self.client_address[0], port, "network", body.get("id"), body.get("name"))
                return self._json({"ok": True})
            if path == "/api/devices":
                addr = str(body.get("address", "")).strip()
                host, _, port = addr.rpartition(":") if ":" in addr else (addr, "", "7100")
                if not host or not port.isdigit():
                    return self._error(400, "Write the address as host:port, for example 192.168.1.23:7100")
                d = c.add_remote(host, int(port), "address")
                return self._json({"ok": True, "id": d.id})
            if path.startswith("/api/devices/"):
                dev_id = urllib.parse.unquote(path.split("/", 3)[3])
                if body.get("remove"):
                    c.remove_device(dev_id)
                elif "enabled" in body:
                    c.set_enabled(dev_id, bool(body["enabled"]))
                return self._json({"ok": True})
            if path == "/api/plan":
                c._invalidate("asked")
                threading.Thread(target=_try_ready, args=(c,), daemon=True).start()
                return self._json({"ok": True})
            if path == "/api/settings":
                if body.get("mode") in ("spread", "fewest"):
                    c.mode = body["mode"]
                    c._invalidate("the split mode changed")
                c.set_speed(body)
                return self._json({"ok": True})
            if path == "/api/models/select":
                if c.role == "member":
                    return self._error(400, "The room host chooses the model.")
                c.select_model(str(body["id"]))
                return self._json({"ok": True})
            if path == "/api/models/download":
                repo = hub.check_repo(str(body.get("repo", "")).strip())
                if c.downloads.get(repo, {}).get("state") == "downloading":
                    return self._json({"ok": True})
                c.downloads[repo] = {"state": "downloading", "done": 0, "total": 0, "error": ""}
                threading.Thread(target=_download, args=(c, repo), daemon=True).start()
                return self._json({"ok": True})
            return self._error(404, "not found")
        except (ValueError, KeyError, RuntimeError) as e:
            return self._error(400, str(e))

    def _chat(self, body: dict, openai: bool, kind: str = "local") -> None:
        c = self.coord
        if not openai and c.role == "member":
            return self._proxy_chat(body)  # the room host runs the room's model
        m = c.model
        if m is None or m.tokenizer is None:
            return self._error(400, "No model with a tokenizer yet. Add a model first.")
        msgs = body.get("messages")
        if not isinstance(msgs, list) or not msgs:
            return self._error(400, "messages is required")
        msgs = [{"role": str(x.get("role", "user")), "content": _text(x.get("content", ""))} for x in msgs]
        prompt = render_chat(m.chat_format, msgs, m.template)
        ids = m.tokenizer.encode(prompt, add_special_tokens=False).ids
        if len(ids) > MAX_PROMPT:
            return self._error(400, "This chat is too long for the model. Start a new chat.")
        max_new = max(1, min(int(body.get("max_tokens") or body.get("max_new") or 512), MAX_NEW))
        stream = bool(body.get("stream", True)) if not openai else bool(body.get("stream", False))
        cancel = threading.Event()
        created, rid = int(time.time()), "chatcmpl-" + os.urandom(8).hex()
        try:  # take a place in the queue before the headers, so a full queue gets a plain 429
            ticket = c.queue.join("here" if kind == "local" else "other")
        except QueueFull as e:
            return self._error(429, str(e))
        try:
            self._chat_turn(body, openai, m, ids, max_new, stream, cancel, ticket, created, rid)
        finally:
            cancel.set()  # stops the watch thread
            c.queue.leave(ticket)

    def _chat_turn(self, body, openai, m, ids, max_new, stream, cancel, ticket, created, rid) -> None:
        c = self.coord
        temperature = float(body.get("temperature", 0.7))
        done = threading.Event()

        if stream:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("X-Accel-Buffering", "no")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True

        lock = threading.Lock()
        toks: list[int] = []
        shown = [""]
        last_write = [time.monotonic()]

        def raw(text: str) -> None:
            with lock:
                try:
                    self.wfile.write(text.encode())
                    self.wfile.flush()
                    last_write[0] = time.monotonic()
                except OSError:
                    cancel.set()  # the reader went away: stop the answer

        def write(obj) -> None:
            if not stream:
                return
            raw(f"data: {obj if isinstance(obj, str) else json.dumps(obj)}\n\n")

        def watch() -> None:
            """While the question waits and runs: see if the asker went away; keep the stream open."""
            while not done.wait(0.5) and not cancel.is_set():
                if _gone(self.connection):
                    cancel.set()
                    return
                if stream and time.monotonic() - last_write[0] >= 2.0:
                    raw(": waiting\n\n")  # an SSE comment: pages and OpenAI clients skip it

        threading.Thread(target=watch, daemon=True).start()

        def piece(tok: int) -> str:
            toks.append(tok)
            text = m.tokenizer.decode(toks)
            if text.endswith("�"):
                return ""  # wait for the rest of a multi-byte character
            new, shown[0] = text[len(shown[0]):], text
            return new

        def on_event(e: dict) -> None:
            if e["type"] == "token":
                delta = piece(e["id"])
                if openai:
                    if delta:
                        write({"id": rid, "object": "chat.completion.chunk", "created": created, "model": m.id,
                               "choices": [{"index": 0, "delta": {"content": delta}, "finish_reason": None}]})
                else:
                    write({"type": "token", "text": delta, "hops": e["hops"], "tokens_per_s": e["tokens_per_s"]})
            elif not openai:
                write(e)

        try:
            out, stats = c.generate(ids, max_new=max_new, temperature=temperature, on_event=on_event, cancel=cancel,
                                    seed=body.get("seed"), ticket=ticket)
        except Exception as e:
            done.set()
            if stream:
                write({"type": "error", "error": str(e)} if not openai else {"error": {"message": str(e)}})
                return
            return self._error(503, str(e))
        done.set()
        text = m.tokenizer.decode(out)
        finish = "length" if len(out) >= max_new else "stop"
        usage = {"prompt_tokens": len(ids), "completion_tokens": len(out), "total_tokens": len(ids) + len(out)}
        if openai:
            if stream:
                tail = text[len(shown[0]):]
                write({"id": rid, "object": "chat.completion.chunk", "created": created, "model": m.id,
                       "choices": [{"index": 0, "delta": {"content": tail} if tail else {}, "finish_reason": finish}]})
                write("[DONE]")
            else:
                self._json({"id": rid, "object": "chat.completion", "created": created, "model": m.id,
                            "choices": [{"index": 0, "message": {"role": "assistant", "content": text},
                                         "finish_reason": finish}], "usage": usage})
        else:
            tps = stats["decode_tokens"] / stats["decode_s"] if stats["decode_s"] else None
            write({"type": "done", "text": text, "finish": finish, "usage": usage, "tokens_per_s": tps,
                   "tokens_per_trip": round(stats["decode_tokens"] / stats["trips"], 2) if stats.get("trips") else None,
                   "prefill_s": round(stats["prefill_s"], 2), "heals": stats["heals"],
                   "devices": [d.name for d in c.chain]})


    def _proxy_chat(self, body: dict) -> None:
        """A room member: send the question to the room host, and copy its answer to the page.

        Only Content-Type, Content-Length and the room code go to the host: never cookies or
        Authorization. The member keeps no text.
        """
        c = self.coord
        to_host = c.host_connection(PROXY_TIMEOUT)
        if not to_host:
            return self._error(503, "Looking for the room host. Try again in a moment.")
        conn, code = to_host
        data = json.dumps(body).encode()
        try:
            try:
                conn.request("POST", "/api/chat", body=data,
                             headers={"Content-Type": "application/json", "Content-Length": str(len(data)), **code})
                resp = conn.getresponse()
            except secure.WrongCode:  # the host started again with a new certificate: check it first
                c._drop_host()
                return self._error(503, "Looking for the room host. Try again in a moment.")
            except (OSError, http.client.HTTPException):
                return self._error(503, "The room host does not answer. Try again later.")
            ctype = resp.getheader("Content-Type", "application/json")
            if resp.status != 200 or not ctype.startswith("text/event-stream"):
                try:
                    payload = resp.read(1 << 20)
                except (OSError, http.client.HTTPException):
                    return self._error(503, "The room host does not answer. Try again later.")
                if resp.status == 401:
                    c._drop_host()  # the room code changed: look for the host again
                return self._send(resp.status, payload, ctype if resp.status != 200 else "application/json")
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("X-Accel-Buffering", "no")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            ended, tail = False, b""
            while True:
                try:
                    chunk = resp.read1(65536)
                except (OSError, http.client.HTTPException):
                    break  # no byte for PROXY_TIMEOUT seconds, or the connection broke
                if not chunk:
                    break
                seen = tail + chunk
                if any(k in seen for k in (b'"type": "done"', b'"type": "error"', b'"type": "stopped"')):
                    ended = True
                tail = seen[-32:]
                try:
                    self.wfile.write(chunk)
                    self.wfile.flush()
                except OSError:
                    return  # the page went away: closing conn tells the host
            if not ended:
                msg = json.dumps({"type": "error", "error": "The room host stopped answering. Try again later."})
                try:
                    self.wfile.write(f"data: {msg}\n\n".encode())
                    self.wfile.flush()
                except OSError:
                    pass
        finally:
            conn.close()


def _gone(sock) -> bool:
    """Did the other end close this connection? (It sends nothing more after its request.)"""
    try:
        readable, _, _ = select.select([sock], [], [], 0)
        if not readable:
            return False
        return secure.gone(sock)
    except (OSError, ValueError):
        return True


def _text(content) -> str:
    if isinstance(content, list):  # OpenAI content parts
        return "".join(p.get("text", "") for p in content if isinstance(p, dict))
    return str(content)


def _try_ready(c: Coordinator) -> None:
    try:
        c.ensure_ready()
    except Exception:
        pass  # the error is in the status


def _download(c: Coordinator, repo: str) -> None:
    st = c.downloads[repo]

    def prog(done: int, total: int) -> None:
        st["done"], st["total"] = done, total

    try:
        mid = hub.download(repo, c.models_dir, prog)
        st["state"] = "done"
        c.log("model", f"Downloaded {repo}.")
        if c.model is None or c.model.id == mid:  # a finished re-download: read the whole files again
            c.select_model(mid)
    except Exception as e:
        st["state"], st["error"] = "error", f"{type(e).__name__}: {e}"


# The server's own small pages use the same IBM Carbon styles as the app, in light or dark like the system.
_HEAD = ("<link rel=icon href=/static/icons/mark.svg type='image/svg+xml'>"
         "<link rel=stylesheet href=/static/carbon.css><link rel=stylesheet href=/static/app.css>")
_THEME = "<script src=/static/theme.js></script>"


def _locked_page() -> bytes:
    return ("<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
            "<title>Swarm of Hope</title>" + _HEAD + "<body class='cds--root locked'><main class=locked__card>"
            "<img src=/static/icons/mark.svg width=32 height=32 alt=''><h1 class=locked__title>Swarm of Hope</h1>"
            "<p>This app is private. On the computer that runs Swarm of Hope, open the side panel, "
            "find Use on a phone, and open that link on this device.</p></main>" + _THEME + "</body>").encode()


class AppServer(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows SO_REUSEADDR lets a second server take a port that is in use, so leave it off there.
    allow_reuse_address = sys.platform != "win32"

    def __init__(self, addr, coord: Coordinator, identity: secure.Identity | None = None):
        super().__init__(addr, Handler)
        self.coord = coord
        self.identity = identity or secure.identity()
        self._sides: dict[str, secure.ServerSide] = {}  # code checks between their two steps
        self._sides_lock = threading.Lock()
        coord.weights_base = f"https://127.0.0.1:{self.server_address[1]}"
        coord.weights_pin = self.identity.fingerprint

    def finish_request(self, request, client_address):
        """One port for both: TLS for other devices, plain HTTP for the page on this device and phone links."""
        try:
            tls = secure.accept(request, self.identity, wait=60)  # a browser can open a connection early
        except OSError:
            return
        if tls is None:
            return super().finish_request(request, client_address)
        with tls:
            try:
                super().finish_request(tls, client_address)
            except (ConnectionError, ssl.SSLError):
                pass  # the other device went away

    def keep(self, side: secure.ServerSide) -> str:
        sid, now = secrets.token_hex(16), time.monotonic()
        with self._sides_lock:
            for k in [k for k, v in self._sides.items() if now - v.made > 30]:
                del self._sides[k]
            while len(self._sides) >= 256:
                del self._sides[next(iter(self._sides))]
            self._sides[sid] = side
        return sid

    def take(self, sid: str) -> secure.ServerSide | None:
        """Each check can be used once."""
        with self._sides_lock:
            return self._sides.pop(sid, None)


def serve(coord: Coordinator, host: str = "0.0.0.0", port: int = DEFAULT_HTTP_PORT) -> AppServer:
    """Start the server in a background thread and return it."""
    srv = None
    for p in [port] + list(range(port + 1, port + 20)):
        try:
            srv = AppServer((host, p), coord)
            break
        except OSError:
            if port == 0:
                raise
            continue
    if srv is None:
        raise OSError(f"no free port near {port}")
    coord.http_port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv
