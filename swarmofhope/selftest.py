"""Check an install: make a tiny model, start the app and one worker on this device, and ask a question.

    swarmofhope selftest

It checks that a 2-device swarm gives the same tokens as one device, over the real HTTP API.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
import urllib.request

import numpy as np


def main(argv: list[str] | None = None) -> int:
    from .coordinator import Coordinator
    from .mlx_engine import make_stage
    from .server import serve
    from .testmodel import make_tiny_model
    from .worker import StageHost, WorkerServer

    tmp = tempfile.mkdtemp(prefix="swarmofhope-selftest-")
    os.environ.setdefault("SWARMOFHOPE_HOME", os.path.join(tmp, "home"))
    srv = wsrv = coord = None
    try:
        models = os.path.join(tmp, "models")
        folder = os.path.join(models, "tiny-test")
        make_tiny_model(folder, layers=6)
        print("1. made a tiny test model", flush=True)

        host = StageHost("selftest-worker", None, "", device_id="selftest-worker")
        wsrv = WorkerServer(("127.0.0.1", 0), host)
        import threading
        threading.Thread(target=wsrv.serve_forever, daemon=True).start()
        coord = Coordinator(models, code="selftest", discovery=False, device_id="selftest-coordinator")
        srv = serve(coord, "127.0.0.1", 0)
        coord.start()
        coord.add_remote("127.0.0.1", wsrv.server_address[1], "address")
        t_end = time.time() + 10
        while len([d for d in coord.devices.values() if d.state == "online"]) < 2:
            if time.time() > t_end:
                print("FAIL: the worker did not come online")
                return 1
            time.sleep(0.1)
        print("2. started the app and one worker", flush=True)

        base = f"http://127.0.0.1:{srv.server_address[1]}"
        req = urllib.request.Request(base + "/api/chat", method="POST", headers={"Content-Type": "application/json"},
                                     data=json.dumps({"messages": [{"role": "user", "content": "hope"}],
                                                      "max_tokens": 8, "temperature": 0}).encode())
        done = None
        with urllib.request.urlopen(req, timeout=120) as r:
            for line in r:
                if line.startswith(b"data: "):
                    e = json.loads(line[6:])
                    if e.get("type") == "error":
                        print("FAIL:", e["error"])
                        return 1
                    if e.get("type") == "done":
                        done = e
        if not done or len(done["devices"]) != 2:
            print("FAIL: the answer did not use 2 devices", done)
            return 1
        print(f"3. the swarm answered over 2 devices ({done['usage']['completion_tokens']} tokens)", flush=True)

        m = coord.model
        prompt = m.tokenizer.encode(
            "<|im_start|>system\nYou are a helpful assistant.<|im_end|>\n<|im_start|>user\nhope<|im_end|>\n"
            "<|im_start|>assistant\n", add_special_tokens=False).ids
        ref = make_stage(folder, 0, m.cfg.num_layers)  # the engine the swarm uses on this device
        ids, pos, feed, out = list(prompt), 0, np.array(prompt), []
        for _ in range(done["usage"]["completion_tokens"]):
            tok = int(np.argmax(ref.forward("r", pos, feed)[-1]))
            pos += len(feed)
            out.append(tok)
            feed = np.array([tok])
        if m.tokenizer.decode(out) != done["text"]:
            print("FAIL: the swarm answer differs from one device")
            return 1
        print("4. the answer equals the answer of one device", flush=True)
        print("PASS")
        return 0
    finally:
        for s in (srv, wsrv):
            if s:
                s.shutdown()
        if coord:
            coord.stop()
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
