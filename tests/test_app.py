"""End-to-end test of the app: a coordinator and 3 worker processes on this computer.

Checks:
  1. the layer split fits each device's memory
  2. workers start empty and fetch only their own weights from the coordinator over HTTP
  3. an answer through 3 devices equals the answer of one device (greedy)
  4. the OpenAI-compatible endpoint, with and without streaming
  5. a worker is killed in the middle of an answer: the swarm heals and the answer is unchanged
  6. a stale epoch is refused
  7. other devices need the group code; this device does not
  8. UDP discovery finds a worker by itself (skipped if this network has no broadcast)

Needs numpy and tokenizers only.   Run:  python -m tests.test_app
"""
from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from swarmofhope import protocol, rooms, sysinfo  # noqa: E402
from swarmofhope.coordinator import Coordinator, split_layers  # noqa: E402
from swarmofhope.model import Stage  # noqa: E402
from swarmofhope.server import serve  # noqa: E402
from swarmofhope.testmodel import make_tiny_model  # noqa: E402

failures = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global failures
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"   ({detail})" if detail else ""), flush=True)
    if not ok:
        failures += 1


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start_worker(home: str, port: int, name: str, extra: list[str] = (), host: str = "127.0.0.1") -> subprocess.Popen:
    env = dict(os.environ, SWARMOFHOPE_HOME=os.path.join(home, name), PYTHONPATH=ROOT)
    return subprocess.Popen([sys.executable, "-m", "swarmofhope", "worker", "--host", host, "--port", str(port),
                             "--name", name, *extra], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


def wait_online(coord: Coordinator, n: int, timeout: float = 20) -> bool:
    t_end = time.time() + timeout
    while time.time() < t_end:
        if len([d for d in coord.devices.values() if d.state == "online"]) >= n:
            return True
        time.sleep(0.1)
    return False


def post(base: str, path: str, body: dict, headers: dict | None = None):
    req = urllib.request.Request(base + path, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", **(headers or {})})
    return urllib.request.urlopen(req, timeout=120)


def stream_chat(base: str, body: dict, on_token=None) -> tuple[dict, list[dict]]:
    events, done = [], None
    with post(base, "/api/chat", body) as r:
        for line in r:
            if not line.startswith(b"data: "):
                continue
            e = json.loads(line[6:])
            events.append(e)
            if e["type"] == "token" and on_token:
                on_token(sum(1 for x in events if x["type"] == "token"))
            if e["type"] == "error":
                raise RuntimeError(e["error"])
            if e["type"] == "done":
                done = e
    return done, events


def reference(folder: str, coord: Coordinator, messages: list[dict], n: int) -> str:
    from swarmofhope.coordinator import render_chat

    m = coord.model
    ids = m.tokenizer.encode(render_chat(m.chat_format, messages), add_special_tokens=False).ids
    st = Stage(folder, 0, m.cfg.num_layers)
    pos, feed, out = 0, np.array(ids), []
    for _ in range(n):
        tok = int(np.argmax(st.forward("ref", pos, feed)[-1]))
        if tok in m.stop_ids:
            break
        pos += len(feed)
        out.append(tok)
        feed = np.array([tok])
    return m.tokenizer.decode(out)


def main() -> int:
    print("\n1. layer split")
    per = [10] * 12
    parts = split_layers(per, 5, 5, [60, 35, 45])
    check("3 devices get every layer, in order", parts is not None and parts[0][0] == 0 and parts[-1][1] == 12
          and all(parts[i][1] == parts[i + 1][0] for i in range(2)), str(parts))
    check("no device is over its budget", parts is not None and all(b <= m for (_, _, b), m in zip(parts, [60, 35, 45])))
    check("too little memory gives no split", split_layers(per, 5, 5, [40, 40]) is None)
    even = split_layers(per, 5, 5, [100, 100])
    check("equal devices get about equal shares", even is not None and abs(even[0][2] - even[1][2]) <= 10, str(even))

    tmp = tempfile.mkdtemp(prefix="soh-test-")
    os.environ["SWARMOFHOPE_HOME"] = os.path.join(tmp, "coord-home")
    models = os.path.join(tmp, "models")
    folder = os.path.join(models, "tiny-test")
    make_tiny_model(folder, layers=8, hidden=96, heads=6, kv_heads=2, seed=1)
    coord = Coordinator(models, code="testcode", discovery=False, device_id="test-coordinator")
    srv = serve(coord, "0.0.0.0", 0)
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    coord.start()
    ports = [free_port() for _ in range(3)]
    procs = [start_worker(tmp, p, f"worker-{i + 1}") for i, p in enumerate(ports)]
    try:
        time.sleep(1.0)
        for p in ports:
            coord.add_remote("127.0.0.1", p, "address")
        check("3 workers and this device are online", wait_online(coord, 4))

        print("\n2. weights over HTTP")
        coord.ensure_ready()
        chain = coord.chain
        check("the model is split over 4 devices", len(chain) == 4, ", ".join(f"{d.name} {d.start}-{d.end - 1}" for d in chain))
        remote = [d for d in chain if d.kind == "remote"]
        fetched = [d.info.get("fetched_mb", 0) for d in remote]
        check("workers fetched their weights from the coordinator", all(f > 0 for f in fetched), f"{fetched} MB")
        whole = os.path.getsize(os.path.join(folder, "model.safetensors")) / 2**20
        check("each worker fetched only part of the model", all(f < whole for f in fetched), f"model {whole:.2f} MB")

        print("\n3. an answer through 4 devices")
        msgs = [{"role": "user", "content": "the swarm of hope"}]
        done, events = stream_chat(base, {"messages": msgs, "max_tokens": 24, "temperature": 0})
        ref = reference(folder, coord, msgs, 24)
        check("the answer equals one device", done["text"] == ref)
        hops = [e for e in events if e["type"] == "token"][-1]["hops"]
        check("each token went through 4 devices", len(hops) == 4)

        print("\n4. OpenAI-compatible endpoint")
        with post(base, "/v1/chat/completions", {"model": "x", "messages": msgs, "max_tokens": 24, "temperature": 0}) as r:
            body = json.load(r)
        check("non-streaming answer", body["choices"][0]["message"]["content"] == ref)
        text = ""
        with post(base, "/v1/chat/completions", {"messages": msgs, "max_tokens": 24, "temperature": 0, "stream": True}) as r:
            for line in r:
                if line.startswith(b"data: ") and line.strip() != b"data: [DONE]":
                    text += json.loads(line[6:])["choices"][0]["delta"].get("content", "")
        check("streaming answer", text == ref)

        print("\n5. a device fails during an answer")
        victim = remote[1]
        vproc = procs[ports.index(victim.port)]

        def kill_at(n: int) -> None:
            if n == 6 and vproc.poll() is None:
                vproc.send_signal(signal.SIGKILL)

        long_ref = reference(folder, coord, msgs, 40)
        done, events = stream_chat(base, {"messages": msgs, "max_tokens": 40, "temperature": 0}, on_token=kill_at)
        heals = [e for e in events if e["type"] == "heal"]
        check("the swarm noticed and healed", len(heals) >= 1, heals[0]["device"] if heals else "no heal")
        check("the answer continued on 3 devices", len(done["devices"]) == 3, ", ".join(done["devices"]))
        check("the healed answer equals one device", done["text"] == long_ref)
        check("the failed device shows as offline", victim.state == "offline")

        print("\n6. stale epoch")
        live = [d for d in coord.chain if d.kind == "remote"][0]
        s = socket.create_connection(("127.0.0.1", live.port))
        protocol.send(s, {"op": "forward", "epoch": coord.chain_epoch - 1, "session": "x", "pos": 0}, np.zeros((1, 96), np.float32))
        reply, _ = protocol.recv(s)
        s.close()
        check("a request with an old epoch is refused", not reply["ok"] and "stale epoch" in reply["error"], reply.get("error", ""))

        print("\n7. group code")
        lan = [ip for ip in sysinfo.lan_addresses() if not ip.startswith("127.")]
        if lan:
            lbase = f"http://{lan[0]}:{srv.server_address[1]}"
            try:
                urllib.request.urlopen(lbase + "/api/status", timeout=5)
                check("another device without the code is refused", False)
            except urllib.error.HTTPError as e:
                check("another device without the code is refused", e.code == 401)
            r = urllib.request.urlopen(urllib.request.Request(lbase + "/api/status", headers={"X-Swarm-Code": "testcode"}), timeout=5)
            check("another device with the code is allowed", r.status == 200)
            opener = urllib.request.build_opener(type("NoRedirect", (urllib.request.HTTPRedirectHandler,),
                                                      {"redirect_request": lambda *a, **k: None}))
            try:
                opener.open(lbase + "/?code=testcode", timeout=5)
                check("the group link sets a cookie", False)
            except urllib.error.HTTPError as e:
                check("the group link sets a cookie", e.code == 303 and "soh_code=testcode" in e.headers.get("Set-Cookie", ""))
            try:
                urllib.request.urlopen(lbase + f"/weights/tiny-test/model.safetensors", timeout=5)
                check("weights need the code", False)
            except urllib.error.HTTPError as e:
                check("weights need the code", e.code == 401)
        else:
            print("  SKIP  no network address on this computer")
        st = json.load(urllib.request.urlopen(base + "/api/status", timeout=5))
        check("this device needs no code", "devices" in st)

        print("\n8. a room host finds workers of its room by broadcast")
        alone = Coordinator(models, code="alone-1", discovery=True, device_id="test-alone", lend_network=False)
        alone.start()
        coord2 = Coordinator(models, code="", discovery=True, device_id="test-coordinator-2", lend_network=False)
        coord2.start()
        room2 = coord2.create_room()
        check("a room code has 6 easy-to-read letters and digits",
              len(room2) == 6 and all(ch in rooms.ALPHABET for ch in room2), room2)
        p4 = start_worker(tmp, free_port(), "worker-room", ["--room", room2.lower()], host="0.0.0.0")
        p4b = start_worker(tmp, free_port(), "worker-other-room", ["--room", "ZZZ999"], host="0.0.0.0")
        procs += [p4, p4b]
        t_end = time.time() + 10
        while time.time() < t_end and not any(d.name == "worker-room" and d.state == "online" for d in coord2.devices.values()):
            time.sleep(0.2)
        if any(d.name == "worker-room" and d.state == "online" for d in coord2.devices.values()):
            check("the room host found the worker of its room", True)
            time.sleep(3)
            check("a worker of another room is not listed",
                  not any(d.name == "worker-other-room" for d in coord2.devices.values()))
            check("an app with no room uses no other device", list(alone.devices) == ["test-alone"], list(alone.devices))
        else:
            print("  SKIP  no broadcast on this network (add devices by address there)")
        coord2.stop()
        alone.stop()
        for p in (p4, p4b):
            p.terminate()

        print("\n9. a worker hears the room host's beacon and joins it over HTTP")
        coord3 = Coordinator(models, code="join-test", discovery=True, device_id="test-coordinator-3", lend_network=False)
        coord3._discovery_loop = lambda: None  # this app hears no worker beacons (like a blocked firewall)
        srv3 = serve(coord3, "0.0.0.0", 0)
        coord3.start()
        room3 = coord3.create_room()
        p5 = start_worker(tmp, free_port(), "worker-joins", ["--room", room3], host="0.0.0.0")
        procs.append(p5)
        if wait_online(coord3, 2, timeout=10):
            check("the worker joined by itself", any(d.name == "worker-joins" for d in coord3.devices.values()))
        else:
            print("  SKIP  no broadcast on this network")
        srv3.shutdown()
        coord3.stop()
        p5.terminate()

        print("\n10. rooms: one app runs a model alone, then another app joins its room")
        state_a = os.path.join(tmp, "state-a")
        ca = Coordinator(models, code="apple-1111", device_id="app-a", name="App A", state_dir=state_a)
        cb = Coordinator(models, code="berry-2222", device_id="app-b", name="App B")
        sa, sb = serve(ca, "0.0.0.0", 0), serve(cb, "0.0.0.0", 0)
        base_a, base_b = f"http://127.0.0.1:{sa.server_address[1]}", f"http://127.0.0.1:{sb.server_address[1]}"
        ca.start(); cb.start()
        body = {"messages": [{"role": "user", "content": "room"}], "max_tokens": 6, "temperature": 0}

        def answer_devices(base: str):
            events = [json.loads(l[6:]) for l in post(base, "/api/chat", body).read().splitlines() if l.startswith(b"data: ")]
            done = [e for e in events if e.get("type") == "done"]
            return (done[0].get("devices") if done else None), events[-1:]

        devs, last = answer_devices(base_a)
        check("with no room, the app runs the model on this device only", devs == ["App A"], devs or last)
        r = json.loads(post(base_a, "/api/room/create", {}).read())
        code_a = r["room"]["code"]
        check("this device can create a room", rooms.is_code(code_a) and ca.role == "host", code_a)
        st = json.loads(urllib.request.urlopen(base_a + "/api/status", timeout=5).read())
        check("status shows the room and its join link",
              st["room"]["code"] == code_a and st["join"]["room_link"].endswith(f"/join?code={code_a}"))
        try:
            urllib.request.urlopen(urllib.request.Request(base_a + "/api/room/create", method="POST", data=b"{}",
                                   headers={"Origin": "http://evil.example", "Content-Type": "application/json"}), timeout=5)
            check("another web site cannot create a room", False)
        except urllib.error.HTTPError as e:
            check("another web site cannot create a room", e.code == 403)
        time.sleep(3)
        check("an app outside the room does not join it", "app-b" not in ca.devices, list(ca.devices))
        page = urllib.request.urlopen(f"{base_b}/join?code={code_a.lower()}", timeout=5).read()
        check("the join page asks first", f"Join Room {code_a}?".encode() in page and cb.room is None)
        for name, hdrs in (("another web site", {"Origin": "http://evil.example"}),
                           ("a DNS-rebinding page", {"Host": "rebind.example:8470"})):
            try:
                urllib.request.urlopen(urllib.request.Request(base_b + "/join", method="POST", data=f"code={code_a}".encode(),
                                       headers={**hdrs, "Content-Type": "application/x-www-form-urlencoded"}), timeout=5)
                check(f"{name} cannot join a room", False)
            except urllib.error.HTTPError as e:
                check(f"{name} cannot join a room", e.code == 403 and cb.room is None)
        try:
            post(base_b, "/api/room/join", {"code": "12345"})
            check("a bad room code is refused", False)
        except urllib.error.HTTPError as e:
            check("a bad room code is refused", e.code == 400)
        post(base_b, "/api/room/join", {"code": code_a})
        check("the other app joined the room", cb.role == "member" and cb.room["code"] == code_a)
        t_end = time.time() + 20
        while time.time() < t_end and not (ca.devices.get("app-b") and ca.devices["app-b"].state == "online"):
            time.sleep(0.2)
        if ca.devices.get("app-b") and ca.devices["app-b"].state == "online":
            check("the room host found the member", True)
            devs, last = answer_devices(base_a)
            check("the room host split the model over both devices", devs == ["App A", "App B"], devs or last)
            info = cb.room_info()
            check("the member shows the host and that it is lent", info["host_name"] == "App A" and info["lent_to"] == "App A",
                  info)
            check("the member uses only its own device", [d.id for d in cb.candidates()] == ["app-b"])
            devs, last = answer_devices(base_b)
            check("the member can still use its own device, and it comes first", devs == ["App B"], devs or last)
            devs, last = answer_devices(base_a)
            check("the host goes on without the member while it is in use", devs == ["App A"], devs or last)
            post(base_b, "/api/room/leave", {})
            check("the member can leave the room", cb.room is None and cb.room_info() is None)
            ca.local_host.last_use = 0
            ok = False
            for _ in range(30):
                d = ca.devices.get("app-b")
                if d is None or d.state == "offline" or d.error:
                    ok = True
                    break
                time.sleep(0.5)
            check("after it leaves, the host cannot use the member", ok)
        else:
            print("  SKIP  no broadcast on this network")
        for x in (sa, sb):
            x.shutdown()
        ca.stop(); cb.stop()
        ca2 = Coordinator(models, code="apple-1111", device_id="app-a", name="App A", state_dir=state_a,
                          discovery=False, lend_network=False)
        ca2.start()
        check("the room stays after a restart", ca2.room and ca2.room["code"] == code_a and ca2.role == "host")
        ca2.leave_room()
        check("leaving the room is saved too", not os.path.exists(os.path.join(state_a, "room.json")))
        ca2.stop()

        print("\n11. wrong codes are rate-limited")
        th = rooms.Throttle(limit=10, window=60, block=120)
        for _ in range(9):
            th.fail("192.0.2.9")
        check("nine wrong codes are allowed", not th.blocked("192.0.2.9"))
        th.fail("192.0.2.9")
        check("the tenth wrong code blocks that address", th.blocked("192.0.2.9") and not th.blocked("192.0.2.10"))
        th.fail("127.0.0.1")
        check("this device is never blocked", not th.blocked("127.0.0.1"))
    finally:
        for p in procs:
            if p.poll() is None:
                p.terminate()
        srv.shutdown()
        coord.stop()
    print(f"\n{'ALL PASS' if failures == 0 else f'{failures} FAILED'}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
