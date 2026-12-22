"""Encryption between devices: what is on the wire, a device in the middle, wrong codes, old versions.

    python -m tests.test_secure
"""
from __future__ import annotations

import json
import os
import select
import shutil
import socket
import ssl
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

os.environ["SWARMOFHOPE_ENGINE"] = "numpy"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import numpy as np  # noqa: E402

from swarmofhope import protocol, secure, sysinfo  # noqa: E402
from swarmofhope.coordinator import Coordinator, LinkError, RemoteLink  # noqa: E402
from swarmofhope.server import AppServer  # noqa: E402
from swarmofhope.testmodel import make_tiny_model  # noqa: E402
from swarmofhope.worker import StageHost, WorkerServer  # noqa: E402

failures = 0
CODE = "K7Q2PM"
# The devices make their own certificates (checked below, not here), and are on this network: no proxy.
urllib.request.install_opener(urllib.request.build_opener(
    urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=ssl._create_unverified_context())))


def check(name: str, ok: bool, detail: object = "") -> None:
    global failures
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"   ({detail})" if detail != "" and not ok else ""), flush=True)
    if not ok:
        failures += 1


def raises(kind, fn) -> bool:
    try:
        fn()
    except kind:
        return True
    return False


def wait_for(fn, timeout: float = 15.0) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        if fn():
            return True
        time.sleep(0.05)
    return False


class Middle:
    """A device in the middle. It records what passes. With an identity, it opens the TLS on both sides."""

    def __init__(self, port: int, identity: secure.Identity | None = None):
        self.to, self.identity, self.seen = port, identity, bytearray()
        self.srv = socket.create_server(("127.0.0.1", 0))
        self.port = self.srv.getsockname()[1]
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self) -> None:
        while True:
            try:
                a, _ = self.srv.accept()
            except OSError:
                return
            threading.Thread(target=self._link, args=(a,), daemon=True).start()

    def _link(self, a) -> None:
        """Copy both ways in one thread: two threads must not read and write one TLS connection at a time."""
        b = None
        try:
            if self.identity:
                a = secure.accept(a, self.identity)
                b, _ = secure.connect("127.0.0.1", self.to, 10)
            else:
                b = socket.create_connection(("127.0.0.1", self.to))
            while True:
                ready = [s for s in (a, b) if isinstance(s, ssl.SSLSocket) and s.pending()] or select.select([a, b], [], [])[0]
                for s in ready:
                    s.settimeout(0)
                    try:
                        data = s.recv(65536)
                    except (ssl.SSLWantReadError, BlockingIOError):
                        continue  # part of a record, or a TLS message with no data (a session ticket)
                    finally:
                        s.settimeout(10)
                    if not data:
                        return
                    self.seen += data
                    (b if s is a else a).sendall(data)
        except (OSError, ValueError):
            pass
        finally:
            for s in (a, b):
                if s is not None:
                    s.close()

    def close(self) -> None:
        self.srv.close()


def app(models: str, name: str, identity: secure.Identity, host: str = "0.0.0.0") -> tuple[Coordinator, AppServer]:
    c = Coordinator(models, code=f"group-{name}", device_id=name, name=name, discovery=False, lend_network=False)
    srv = AppServer((host, 0), c, identity)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    c.start()
    return c, srv


def chat(port: int, text: str, n: int = 6) -> list[dict]:
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/chat", method="POST",
                                 headers={"Content-Type": "application/json"},
                                 data=json.dumps({"messages": [{"role": "user", "content": text}], "max_tokens": n,
                                                  "temperature": 0}).encode())
    with urllib.request.urlopen(req, timeout=60) as r:
        return [json.loads(line[6:]) for line in r.read().splitlines() if line.startswith(b"data: ")]


def part_1(tmp: str) -> None:
    print("\n1. the certificate")
    a = secure.Identity(os.path.join(tmp, "id"))
    path = os.path.join(tmp, "id", "device.pem")
    check("a device keeps its certificate", secure.Identity(os.path.join(tmp, "id")).fingerprint == a.fingerprint)
    if os.name == "posix":
        check("only this user can read the key", os.stat(path).st_mode & 0o077 == 0, oct(os.stat(path).st_mode))
    old = time.time() - (secure.RENEW_DAYS + 1) * 86400
    os.utime(path, (old, old))
    b = secure.Identity(os.path.join(tmp, "id"))
    check("an old certificate is made again", b.fingerprint != a.fingerprint)
    with open(path, "w") as f:
        f.write("damaged")
    check("a damaged one is made again", secure.Identity(os.path.join(tmp, "id")).fingerprint != b.fingerprint)
    check("20 new certificates all load", len({secure.Identity().fingerprint for _ in range(20)}) == 20)


def part_2() -> None:
    print("\n2. the code check")

    def run(kind_c, code_c, kind_s, code_s, fp_c="cert", fp_s="cert"):
        c = secure.ClientSide(kind_c, code_c)
        s = secure.ServerSide(kind_s, code_s, c.x, fp_s)
        p = s.finish(c.prove(s.y, fp_c))
        return p is not None and c.check(p)

    check("the same code passes", run("room", CODE, "room", CODE))
    check("another code fails", not run("room", CODE, "room", "K7Q2PN"))
    check("a room code is not a group code", not run("room", CODE, "group", CODE))
    check("another certificate fails (a device in the middle)", not run("room", CODE, "room", CODE, fp_s="other"))
    p = secure._P
    for name, v in (("0", 0), ("1", 1), ("p - 1", p - 1), ("p", p), ("p + 1", p + 1)):
        check(f"the public value {name} is refused",
              raises(ValueError, lambda: secure.ServerSide("room", CODE, v.to_bytes(384, "big").hex(), "f")))
    check("text that is not a number is refused", raises(ValueError, lambda: secure.ServerSide("room", CODE, "zz" * 384, "f"))
          and raises(ValueError, lambda: secure.ServerSide("room", CODE, None, "f")))
    c = secure.ClientSide("room", CODE)
    s = secure.ServerSide("room", CODE, c.x, "cert")
    mine = c.prove(s.y, "cert")
    check("a device cannot send a proof back as its own", not c.check(mine))


def part_3(tmp: str, models: str) -> None:
    print("\n3. what others on the Wi-Fi can record")
    ids = [secure.Identity() for _ in range(3)]
    host, hs = app(models, "Host", ids[0])
    member, ms = app(models, "Member", ids[1])
    wh = StageHost("Worker", None, "", device_id="worker")
    ws = WorkerServer(("127.0.0.1", 0), wh, ids[2])
    threading.Thread(target=ws.serve_forever, daemon=True).start()
    room = host.create_room()
    wh.code = room
    to_worker, to_host = Middle(ws.server_address[1]), Middle(hs.server_address[1])
    plain = Middle(ms.server_address[1])
    try:
        host.weights_base = f"https://127.0.0.1:{to_host.port}"  # the weights pass the recorder too
        host.add_remote("127.0.0.1", to_worker.port, "network")
        check("the worker joins", wait_for(lambda: any(d.kind == "remote" and d.state == "online" for d in host.devices.values())),
              [d.error for d in host.devices.values()])
        dev = next(d for d in host.devices.values() if d.kind == "remote")
        check("the host checked the worker", dev.ctrl.checked is True and dev.public()["checked"] is True)
        member.join_room(room)
        check("the member finds the host", member.check_host(f"https://127.0.0.1:{to_host.port}"))
        secret = "zebra crossing at midnight"
        # the question goes: page -> plain recorder -> member -> recorder -> host -> recorder -> worker
        events = chat(plain.port, secret)
        done = [e for e in events if e["type"] == "done"]
        check("the answer comes from both devices", bool(done) and sorted(done[0]["devices"]) == ["Host", "Worker"], events[-1:])
        check("the worker got its layers", wh.fetched_mb > 0 and len(to_host.seen) > wh.fetched_mb * 2**20)
        words = {"the question": secret.encode(), "the room code": room.encode(), "a request to a worker": b'"op"',
                 "a chat request": b'"messages"', "the answer stream": b'"token"', "the weights code": host.weights_code.encode()}
        check("the recorder works: it can read the unencrypted link of this test",
              all(words[k] in bytes(plain.seen) for k in ("the question", "a chat request", "the answer stream")))
        ids_sent = np.asarray(host.model.tokenizer.encode(secret, add_special_tokens=False).ids, np.int64).tobytes()
        words["the token ids"] = ids_sent
        with open(os.path.join(models, "tiny-test", "model.safetensors"), "rb") as f:
            f.seek(-4096, 2)
            words["the weights"] = f.read(64)
        wire = {"host and worker": bytes(to_worker.seen), "member and host": bytes(to_host.seen)}
        for link, seen in wire.items():
            found = [k for k, w in words.items() if w in seen]
            check(f"between {link}, nothing can be read ({len(seen) // 1024} KB recorded)", len(seen) > 2000 and not found, found)

        socket.socket.shutdown(dev.ctrl.sock, socket.SHUT_RDWR)
        host._invalidate("test")
        done = [e for e in chat(plain.port, secret) if e["type"] == "done"]
        check("a broken link to a device that still runs is opened again", bool(done) and "Worker" in done[0]["devices"], done)

        print("\n4. a device in the middle")
        evil = Middle(hs.server_address[1], secure.Identity())
        evil_w = Middle(ws.server_address[1], secure.Identity())
        check("the member refuses it", not member.check_host(f"https://127.0.0.1:{evil.port}"))
        link = RemoteLink("127.0.0.1", evil_w.port, room, 5, "room", True)
        check("the host refuses it", raises(LinkError, lambda: link.call({"op": "info"})))
        check("it saw the code check, but no code", b"/api/secure/hello" in evil.seen and b'"prove"' in evil_w.seen
              and room.encode() not in evil.seen + evil_w.seen)
        member.room["host_url"] = f"https://127.0.0.1:{evil.port}"  # as if it took over the host's address later
        evil.seen.clear()
        err = ""
        try:
            chat(ms.server_address[1], secret)
        except urllib.error.HTTPError as e:
            err = f"{e.code} {json.loads(e.read())['error']}"
        check("a chat never goes to another certificate", err.startswith("503") and secret.encode() not in evil.seen
              and room.encode() not in evil.seen, err)
        check("the member looks for its host again", not member.room.get("host_url"))
        check("and finds the real one", member.check_host(f"https://127.0.0.1:{hs.server_address[1]}"))
        evil.close(); evil_w.close()

        print("\n5. who can use a worker")
        port = ws.server_address[1]
        for name, code, kind in (("a wrong code", "WRONG2", "room"), ("the code as a group code", room, "group")):
            check(f"{name} is refused", raises(secure.WrongCode, lambda: secure.connect_node("127.0.0.1", port, code, kind, 5, True)))
        s, _ = secure.connect("127.0.0.1", port, 5)
        protocol.send(s, {"op": "info", "code": room})
        check("a code with no proof is refused", protocol.recv(s)[0].get("error") == secure.WRONG_CODE)
        s.close()
        s, ok = secure.connect_node("127.0.0.1", port, room, "room", 5, True)
        protocol.send(s, {"op": "ping"})
        check("the right code opens it", ok and protocol.recv(s)[0]["ok"])
        wh.code = "NEW234"
        protocol.send(s, {"op": "ping"})
        check("when the worker's code changes, open links close too", not protocol.recv(s)[0]["ok"])
        s.close()
        wh.code = ""
        check("a worker that says it has no code is refused in a room",
              raises(secure.Unverified, lambda: secure.connect_node("127.0.0.1", port, room, "room", 5, True)))
        link = RemoteLink("127.0.0.1", port, room, 5, "room", False)
        link.call({"op": "ping"})
        check("added by address it is used, and shown as not checked", link.checked is False)
        link.close()
        link.checked = True
        check("a checked worker cannot turn into an unchecked one", raises(LinkError, lambda: link.call({"op": "ping"})))

        print("\n6. older versions")
        s = socket.create_connection(("127.0.0.1", port))
        protocol.send(s, {"op": "info", "code": room})
        check("an older host is told to update", "Update" in protocol.recv(s)[0]["error"])
        s.close()
        old = socket.create_server(("127.0.0.1", 0))

        def answer_plain() -> None:
            while True:
                try:
                    c, _ = old.accept()
                    c.recv(4096)
                    c.sendall(b"HTTP/1.1 400 Bad request\r\nServer: SwarmofHope/0.3.0\r\nContent-Length: 0\r\n\r\n")
                    c.close()
                except OSError:
                    return
        threading.Thread(target=answer_plain, daemon=True).start()
        member._old_host_at = 0
        member.check_host(f"https://127.0.0.1:{old.getsockname()[1]}")
        check("a member sees that a host is too old", member._old_host_at > 0)
        old.close()

        print("\n7. the web server")
        lan = [ip for ip in sysinfo.lan_addresses() if not ip.startswith("127.")]
        hp = hs.server_address[1]

        def ask(base: str, path: str, code: str, body: dict | None = None) -> int:
            req = urllib.request.Request(base + path, headers={"X-Swarm-Code": code, "Content-Type": "application/json"},
                                         data=None if body is None else json.dumps(body).encode())
            try:
                return urllib.request.urlopen(req, timeout=10).status
            except urllib.error.HTTPError as e:
                return e.code
        if lan:
            http, https = f"http://{lan[0]}:{hp}", f"https://{lan[0]}:{hp}"
            check("the room code works encrypted", ask(https, "/api/room/info", room) == 200)
            check("the room code is refused unencrypted", ask(http, "/api/room/info", room) == 426)
            check("a join is refused unencrypted", ask(http, "/api/join", host.code, {"port": 7100}) == 426)
            check("the code check is refused unencrypted", ask(http, "/api/secure/hello", "", {"kind": "room", "x": "2"}) == 426)
            check("the host says which device to update", sum("older version of Covalent" in e["text"] for e in host.events) == 1)
            wpath = "/weights/tiny-test/model.safetensors"
            check("the weights code opens only the weights, encrypted",
                  (ask(https, wpath, host.weights_code), ask(http, wpath, host.weights_code), ask(https, "/api/room/info", host.weights_code))
                  == (200, 401, 401))
            st = urllib.request.urlopen(urllib.request.Request(http + "/api/status", headers={"X-Swarm-Code": host.code}), timeout=10).read()
            own = urllib.request.urlopen(f"http://127.0.0.1:{hp}/api/status", timeout=10).read()
            check("a page on a phone does not get the room code; the page on this device does",
                  room.encode() not in st and json.loads(st)["room"]["role"] == "host" and room.encode() in own)
            check("the phone link works both ways", ask(http, "/", host.code) == 200 and ask(https, "/", host.code) == 200)
            host.throttle = type(host.throttle)()
            check("10 wrong codes block the address",
                  guess(lan[0], hp, 10) == [401] * 10 and guess(lan[0], hp, 1) == [429])
        else:
            print("  SKIP  no network address on this computer")

        for how in ("closes", "says goodbye and closes"):
            host.queue.wait_turn(t := host.queue.join("here"))
            s, _ = secure.connect("127.0.0.1", hp, 10)
            raw = json.dumps({"messages": [{"role": "user", "content": "x"}]}).encode()
            s.sendall(b"POST /api/chat HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\nContent-Length: %d\r\n\r\n" % len(raw) + raw)
            got = b""
            while b"queued" not in got:
                got += s.recv(4096)
            time.sleep(0.8)
            stayed = host.queue.info()["waiting"] == 1
            if how != "closes":
                s.settimeout(0.2)
                try:
                    s.unwrap()
                except OSError:
                    pass
            s.close()
            check(f"an encrypted asker waits in the queue, and leaves it when it {how}",
                  stayed and wait_for(lambda: not host.queue.info()["waiting"], 5), (stayed, host.queue.info()))
            host.queue.leave(t)
    finally:
        for x in (to_worker, to_host, plain):
            x.close()
        for x in (hs, ms, ws):
            x.shutdown()
        host.stop(); member.stop()


def guess(ip: str, port: int, n: int) -> list[int]:
    out = []
    for _ in range(n):
        conn = secure.HTTPS(ip, port, 10)
        me = secure.ClientSide("room", "WRONG2")
        status, hello = conn.ask("POST", "/api/secure/hello", {"kind": "room", "x": me.x})
        if status == 200:
            status, _ = conn.ask("POST", "/api/secure/prove", {"sid": hello["sid"], "proof": me.prove(hello["y"], conn.fingerprint)})
        out.append(status)
        conn.close()
    return out


def main() -> int:
    tmp = tempfile.mkdtemp(prefix="soh-secure-")
    os.environ["SWARMOFHOPE_HOME"] = os.path.join(tmp, "home")
    models = os.path.join(tmp, "models")
    make_tiny_model(os.path.join(models, "tiny-test"), layers=6)
    try:
        part_1(tmp)
        part_2()
        part_3(tmp, models)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("\nALL PASS" if not failures else f"\n{failures} FAILED")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
