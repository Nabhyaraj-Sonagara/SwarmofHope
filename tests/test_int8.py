"""Tests for int8 weights.

Checks:
  1. QLinear: x @ w is close to float32, the block-by-block path gives the same numbers, rows of
     the embedding come back close to float32
  2. a stage with int8 weights: about a quarter of the memory, the planned bytes are the real
     bytes, its logits are close to float32, and two int8 stages give the output of one
  3. a tied head shares the int8 embedding (no second copy); a stage does not reuse the layers
     of a stage with the other weight format
  4. the app keeps float32 when the model fits, int8 when only int8 fits (auto), and the setting;
     greedy answers over 2 workers are the tokens of one int8 device
  5. a worker of an older version (no "int8") keeps the whole swarm on float32

Needs only numpy (no tokenizers package). Runs on Linux, macOS and Windows.
Run:  python -m tests.test_int8
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import threading
import time
os.environ["SWARMOFHOPE_ENGINE"] = "numpy"  # these tests check the numpy engine (tests/test_mlx.py checks MLX)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["SWARMOFHOPE_HOME"] = tempfile.mkdtemp(prefix="soh-int8-")

import numpy as np  # noqa: E402

from swarmofhope import worker as worker_mod  # noqa: E402
from swarmofhope.coordinator import MEM_SHARE, Coordinator  # noqa: E402
from swarmofhope.model import Config, QLinear, Stage  # noqa: E402
from swarmofhope.plan import layer_bytes_from_store  # noqa: E402
from swarmofhope.testmodel import make_tiny_model  # noqa: E402
from swarmofhope.weights import WeightStore  # noqa: E402
from swarmofhope.worker import StageHost, WorkerServer  # noqa: E402

failures = 0
PROMPT = [5, 9, 11, 3, 7, 5, 9, 11]


def check(name: str, ok: bool, detail="") -> None:
    global failures
    failures += 0 if ok else 1
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"   ({detail})" if detail != "" else ""), flush=True)


def greedy(stage: Stage, n: int, prompt=PROMPT) -> list[int]:
    pos, feed, out = 0, np.array(prompt), []
    for _ in range(n):
        tok = int(np.argmax(stage.forward("r", pos, feed)[-1]))
        pos += len(feed)
        if tok in stage.cfg.eos_ids:
            break
        out.append(tok)
        feed = np.array([tok])
    return out


def section_1() -> None:
    print("\n1. QLinear")
    rng = np.random.default_rng(0)
    w = (rng.standard_normal((300, 128)) * 0.05).astype(np.float32)  # (out, in), as in the file
    w[7] = 0  # a row of zeros must not divide by zero
    q = QLinear(w)
    x = rng.standard_normal((5, 128)).astype(np.float32)
    want, got = x @ w.T, x @ q
    rel = np.abs(got - want).max() / np.abs(want).max()
    check("x @ w is close to float32", rel < 0.01, f"largest error {rel:.4f} of the largest output")
    check("the product is float32 of the right shape", got.dtype == np.float32 and got.shape == (5, 300))
    check("a row of zeros stays zero", np.all(got[:, 7] == 0))
    old = QLinear.BLOCK
    QLinear.BLOCK = 128 * 64  # 64 rows at a time
    try:
        check("block by block gives the same numbers", np.allclose(x @ q, got, rtol=1e-6, atol=1e-6))
    finally:
        QLinear.BLOCK = old
    rows = q[np.array([0, 3, 3])]
    check("rows come back close to float32", rows.shape == (3, 128)
          and np.abs(rows - w[[0, 3, 3]]).max() <= np.abs(w).max() / 127)
    check("about a quarter of the memory", q.nbytes < 0.27 * w.nbytes, f"{q.nbytes} of {w.nbytes} bytes")


def section_2_3(folder: str) -> None:
    print("\n2. a stage with int8 weights")
    cfg = Config.load(folder)
    n = cfg.num_layers
    f32, i8 = Stage(folder, 0, n), Stage(folder, 0, n, weights="int8")
    ratio = i8.nbytes() / f32.nbytes()
    check("int8 needs about a quarter of the memory", ratio < 0.3, f"{ratio:.2f} of float32")
    store = WeightStore(folder)
    per, embed, head = layer_bytes_from_store(store, cfg, "int8")
    mid = Stage(folder, 1, 3, weights="int8")
    check("planned bytes of 2 layers are the real bytes", per[1] + per[2] == mid.nbytes(),
          f"{per[1] + per[2]} planned, {mid.nbytes()} held")
    pf, ef, hf = layer_bytes_from_store(store, cfg)
    check("float32 plan is as before", pf[1] + pf[2] == Stage(folder, 1, 3).nbytes())
    check("the info says int8", i8.info()["weights"] == "int8" and f32.info()["weights"] == "float32")
    ids = np.array(PROMPT)
    lf, li = f32.forward("s", 0, ids, all_logits=True), i8.forward("s", 0, ids, all_logits=True)
    cos = float(np.sum(lf * li) / np.sqrt(np.sum(lf * lf) * np.sum(li * li)))
    check("int8 logits are close to float32", cos > 0.999, f"cosine {cos:.5f}")
    top = float(np.mean(np.argmax(lf, -1) == np.argmax(li, -1)))
    check("the top token is the same at most positions", top >= 0.75, f"{top:.0%}")
    a, b = Stage(folder, 0, 4, weights="int8"), Stage(folder, 4, n, weights="int8")
    got = b.forward("t", 0, a.forward("t", 0, ids))
    check("two int8 stages give the output of one", np.abs(got - li[-1:]).max() < 1e-4)

    print("\n3. sharing and reuse")
    check("a tied head shares the int8 embedding", i8.head is i8.embed)
    b2 = Stage(folder, 2, n, weights="int8", reuse=b)
    check("an int8 stage reuses int8 layers", b2.layers[2] is b.layers[0] and b2.head is b.head)
    b3 = Stage(folder, 2, n, reuse=b)
    check("a float32 stage does not reuse int8 layers", b3.layers[2] is not b.layers[0]
          and b3.weights == "float32" and isinstance(b3.layers[2].wq, np.ndarray))
    try:
        Stage(folder, 0, 1, weights="int4")
        check("an unknown format is refused", False)
    except ValueError:
        check("an unknown format is refused", True)


class Swarm:
    """A coordinator and n workers on this computer, each with at most max_mem bytes."""

    def __init__(self, models: str, n: int, max_mem: int):
        self.coord = Coordinator(models, code="t", discovery=False, device_id="coord", lend_local=False)
        self.coord.weights_base = "http://127.0.0.1:1"
        self.hosts, self.servers = [], []
        for i in range(n):
            h = StageHost(f"w{i}", models, "", max_mem=max_mem, device_id=f"w{i}")
            h.power_override = {"battery": None, "charging": None, "load": 0.0, "hot": False}
            s = WorkerServer(("127.0.0.1", 0), h)
            threading.Thread(target=s.serve_forever, daemon=True).start()
            self.hosts.append(h)
            self.servers.append(s)
        self.coord.auto_balance = False
        self.coord.start()
        for s in self.servers:
            self.coord.add_remote("127.0.0.1", s.server_address[1], "address")
        t_end = time.time() + 15
        while sum(d.state == "online" for d in self.coord.devices.values() if d.kind == "remote") < n:
            if time.time() > t_end:
                raise RuntimeError("workers did not come online")
            time.sleep(0.05)

    def refresh(self) -> None:
        for d in self.coord.devices.values():
            if d.kind == "remote":
                d.info, _ = d.ctrl.call({"op": "info"})

    def close(self) -> None:
        self.coord.stop()
        for s in self.servers:
            s.shutdown()
            s.server_close()


def section_4_5(models: str, folder: str) -> None:
    cfg = Config.load(folder)
    store = WeightStore(folder)
    total = lambda w: sum(sum(p) if isinstance(p, list) else p for p in layer_bytes_from_store(store, cfg, w))
    f32, i8 = total("float32"), total("int8")
    ref8 = greedy(Stage(folder, 0, cfg.num_layers, weights="int8"), 32)
    ref32 = greedy(Stage(folder, 0, cfg.num_layers), 32)

    print("\n4. the app picks the weight format")
    big = Swarm(models, 2, max_mem=int(f32 / MEM_SHARE) + 2**20)  # float32 fits on 2 devices
    try:
        c = big.coord
        c.select_model("tiny")
        out, _ = c.generate(PROMPT, max_new=32, temperature=0)
        check("auto: float32 when the model fits", c.chain_weights == "float32"
              and all(h.stage.weights == "float32" for h in big.hosts if h.stage), c.chain_weights)
        check("auto float32: same tokens as one float32 device", out == ref32)
        c.set_speed({"weights": "int8"})
        check("changing the setting splits the model again", not c.chain)
        out, _ = c.generate(PROMPT, max_new=32, temperature=0)
        check("int8 when asked", c.chain_weights == "int8" and c.status()["weights"] == {"setting": "int8", "in_use": "int8"})
        check("int8 over 2 workers: same tokens as one int8 device", out == ref8)
    finally:
        big.close()

    budget = int((f32 * 0.4) / MEM_SHARE)  # 2 x 40% of float32: only int8 fits
    small = Swarm(models, 2, max_mem=budget)
    try:
        c = small.coord
        c.select_model("tiny")
        out, st = c.generate(PROMPT, max_new=32, temperature=0)
        check("auto: int8 when only int8 fits", c.chain_weights == "int8",
              f"float32 {f32 / 2**20:.2f} MB, int8 {i8 / 2**20:.2f} MB, 2 x {budget * MEM_SHARE / 2**20:.2f} MB")
        check("auto int8: same tokens as one int8 device", out == ref8 and st["heals"] == 0)
        loaded = [h.stage.info() for h in small.hosts if h.stage]
        check("each worker holds int8 layers", len(loaded) == 2 and all(i["weights"] == "int8" for i in loaded))
        c.set_speed({"weights": "float32"})
        try:
            c.make_plan()
            check("float32 only: not enough memory", False)
        except RuntimeError as e:
            check("float32 only: not enough memory", "Not enough memory" in str(e))
        c.set_speed({"weights": "auto"})

        print("\n5. a worker of an older version")
        old = worker_mod.FEATURES
        worker_mod.FEATURES = [f for f in old if f != "int8"]
        try:
            small.refresh()
            try:
                c.make_plan()
                check("no int8 unless every device can: float32 does not fit", False)
            except RuntimeError as e:
                check("no int8 unless every device can: float32 does not fit", "Not enough memory" in str(e))
        finally:
            worker_mod.FEATURES = old
            small.refresh()
        h = StageHost("fresh", models, "", device_id="fresh")
        h.assign({"op": "assign", "epoch": 10**12, "model": "tiny", "start": 0, "end": 2, "config": cfg_json(folder),
                  "owner": "x", "local_dir": folder})
        t_end = time.time() + 10
        while h.state == "loading" and time.time() < t_end:
            time.sleep(0.02)
        check("an assignment without a format loads float32 (an older app)", h.stage is not None
              and h.stage.weights == "float32")
    finally:
        small.close()


def cfg_json(folder: str) -> dict:
    import json

    with open(os.path.join(folder, "config.json")) as f:
        return json.load(f)


def main() -> int:
    tmp = tempfile.mkdtemp(prefix="soh-int8-models-")
    try:
        models = os.path.join(tmp, "models")
        folder = os.path.join(models, "tiny")
        make_tiny_model(folder, layers=6, hidden=128, heads=8, kv_heads=2, tokenizer=False, seed=0)
        section_1()
        section_2_3(folder)
        section_4_5(models, folder)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"\n{'ALL PASS' if failures == 0 else f'{failures} FAILED'}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
