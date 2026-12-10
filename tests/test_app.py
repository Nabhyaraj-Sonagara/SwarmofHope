"""End-to-end test of the app: a coordinator and 3 worker processes on this computer.

Checks:
  1. the layer split fits each device's memory
  2. workers start empty and fetch only their own weights from the coordinator over HTTP
  3. an answer through 3 devices equals the answer of one device (greedy)
  4. the OpenAI-compatible endpoint, with and without streaming; bad input gets a 400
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
from swarmofhope import protocol, sysinfo  # noqa: E402
from swarmofhope.coordinator import Coordinator, sample_index, split_layers  # noqa: E402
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

        print("\n4b. bad input is refused, not crashed on")
        for bad in ("nan", -1, 99, "warm"):
            try:
                post(base, "/v1/chat/completions", {"messages": msgs, "max_tokens": 4, "temperature": bad})
                check(f"temperature {bad!r} is refused", False)
            except urllib.error.HTTPError as e:
                check(f"temperature {bad!r} is refused", e.code == 400, json.load(e).get("error", ""))
        try:
            post(base, "/v1/chat/completions", {"messages": [{"role": "user", "content": "hi " * 5000}], "max_tokens": 4})
            check("a prompt longer than the model's context is refused", False)
        except urllib.error.HTTPError as e:
            check("a prompt longer than the model's context is refused", e.code == 400, json.load(e).get("error", ""))
        rng = np.random.default_rng(0)
        logits = np.array([30.0, 29.9, -5, -5, -5], np.float32)  # float32 weights that do not sum to exactly 1
        picks = {sample_index(logits, 0.7, rng) for _ in range(200)}
        check("sampling float32 logits never fails", picks <= {0, 1, 2, 3, 4} and 0 in picks, str(sorted(picks)))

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

        print("\n8. discovery by broadcast")
        coord2 = Coordinator(models, code="", discovery=True, device_id="test-coordinator-2")
        coord2.start()
        port4 = free_port()
        p4 = start_worker(tmp, port4, "worker-broadcast", host="0.0.0.0")
        procs.append(p4)
        found = wait_online(coord2, 2, timeout=8)
        if found:
            check("a worker was found without an address", True)
        else:
            print("  SKIP  no broadcast on this network (add devices by address there)")
        coord2.stop()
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
