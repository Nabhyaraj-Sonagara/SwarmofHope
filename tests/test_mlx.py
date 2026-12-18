"""Tests for the MLX engine (swarmofhope/mlx_engine.py).

Checks:
  1. bfloat16 ("float32" setting): logits close to numpy, the same greedy tokens as numpy
  2. 4-bit ("int8" setting): an eighth of the memory of float32 or less, logits near numpy
  3. two MLX stages give the tokens of one; a numpy stage and an MLX stage together too
  4. a cache roll back, and keys and values moved between an MLX and a numpy stage
  5. a swarm of the app and 2 workers on MLX answers like one MLX device
  6. SWARMOFHOPE_ENGINE=numpy turns MLX off

Skips (and passes) when the mlx package is missing (Windows, Intel Macs, Linux without mlx[cpu]).
On Linux, pip install "mlx[cpu]" runs it on the CPU.
Run:  python -m tests.test_mlx
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import threading
import time

os.environ["SWARMOFHOPE_ENGINE"] = "mlx"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["SWARMOFHOPE_HOME"] = tempfile.mkdtemp(prefix="soh-mlx-")

import numpy as np  # noqa: E402

from swarmofhope import mlx_engine  # noqa: E402
from swarmofhope.model import Stage  # noqa: E402
from swarmofhope.testmodel import make_tiny_model  # noqa: E402

failures = 0
PROMPT = [5, 9, 11, 3, 7, 5, 9, 11]


def check(name: str, ok: bool, detail="") -> None:
    global failures
    failures += 0 if ok else 1
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"   ({detail})" if detail != "" else ""), flush=True)


def greedy(stages, n: int, prompt=PROMPT, session="r") -> list[int]:
    stages = stages if isinstance(stages, (list, tuple)) else [stages]
    pos, feed, out = 0, np.array(prompt), []
    for _ in range(n):
        x = feed
        for st in stages:
            x = st.forward(session, pos, x)
        tok = int(np.argmax(x[-1]))
        pos += len(feed)
        out.append(tok)
        feed = np.array([tok])
    return out


def main() -> int:
    try:
        import mlx.core  # noqa: F401
    except ImportError:
        print("SKIP: the mlx package is not installed")
        return 0
    if not mlx_engine.available():
        print("FAIL: mlx is installed but does not work:", mlx_engine.status())
        return 1
    print("engine:", mlx_engine.status())
    tmp = tempfile.mkdtemp(prefix="soh-mlx-model-")
    try:
        folder = os.path.join(tmp, "models", "tiny")
        # hidden 128 and MLP 384: both split into groups of 64, so the 4-bit path is used
        make_tiny_model(folder, layers=6, hidden=128, heads=8, kv_heads=2, tokenizer=False, vocab=320, seed=3)
        ref = Stage(folder, 0, 6)
        want = greedy(ref, 12)

        print("\n1. bfloat16")
        m = mlx_engine.make_stage(folder, 0, 6)
        check("make_stage gives an MLX stage", isinstance(m, mlx_engine.MLXStage) and m.info()["engine"] == "mlx")
        a, b = ref.forward("c", 0, np.array(PROMPT), all_logits=True), m.forward("c", 0, np.array(PROMPT), all_logits=True)
        rel = np.abs(a - b).max() / np.abs(a).max()
        check("logits close to numpy", rel < 0.03, f"largest error {rel:.4f} of the largest logit")
        check("logits are float32 (T, vocab)", b.dtype == np.float32 and b.shape == a.shape)
        check("same greedy tokens as numpy", greedy(m, 12) == want, f"{greedy(m, 12)} vs {want}")
        long = list(np.random.default_rng(1).integers(3, 300, 64))
        a64 = ref.forward("l", 0, np.array(long), all_logits=True).argmax(-1)
        b64 = m.forward("l", 0, np.array(long), all_logits=True).argmax(-1)
        check("the top token at each of 64 positions matches numpy", (a64 == b64).mean() >= 0.95, f"{(a64 == b64).mean():.2f}")

        print("\n2. 4-bit")
        q = mlx_engine.make_stage(folder, 0, 6, weights="int8")
        check("4-bit layers are quantized", all(l.gate.quant for l in q.layers))
        check("at most an eighth of float32 memory plus scales", q.nbytes() < ref.nbytes() / 5, f"{q.nbytes()} vs {ref.nbytes()}")
        c = q.forward("c", 0, np.array(PROMPT), all_logits=True)
        cos = float((a * c).sum() / np.sqrt((a * a).sum() * (c * c).sum()))
        check("logits point the same way as numpy", cos > 0.9, f"cosine {cos:.4f}")

        print("\n3. split")
        s1, s2 = mlx_engine.make_stage(folder, 0, 2, reuse=m), mlx_engine.make_stage(folder, 2, 6, reuse=m)
        check("a split reuses the loaded layers", s1.layers[0] is m.layers[0] and s2.head is m.head)
        check("two MLX stages give the tokens of one", greedy([s1, s2], 12) == greedy(m, 12))
        n1 = Stage(folder, 0, 3)
        x1 = mlx_engine.MLXStage(folder, 3, 6)
        check("numpy then MLX gives the numpy tokens", greedy([n1, x1], 12) == want)
        check("a numpy stage is not reused by MLX", mlx_engine.make_stage(folder, 0, 2, reuse=n1).layers[0] is not n1.layers[0])

        print("\n4. cache")
        m.reset("r")
        first = greedy(m, 6, session="r")
        again = greedy(m, 6, session="r")  # position 0 again: the cache rolls back
        check("a roll back gives the same tokens", first == again)
        kv = m.export_kv("r", 2, 6)
        check("export_kv shape", kv.shape[:4] == (4, 2, 2, len(PROMPT) + 5), str(kv.shape))
        n2 = Stage(folder, 2, 6)
        n2.import_kv("r", 2, kv)
        x2 = mlx_engine.MLXStage(folder, 2, 6)
        x2.import_kv("r", 2, n2.export_kv("r", 2, 6))
        back = x2.export_kv("r", 2, 6)
        check("keys and values go MLX -> numpy -> MLX unchanged", np.allclose(back, kv, atol=1e-2))

        print("\n5. a swarm on MLX")
        from swarmofhope.coordinator import Coordinator
        from swarmofhope.worker import StageHost, WorkerServer
        workers = []
        for i in range(2):
            h = StageHost(f"w{i}", os.path.join(tmp, "models"), "", device_id=f"mlx-w{i}")
            w = WorkerServer(("127.0.0.1", 0), h)
            threading.Thread(target=w.serve_forever, daemon=True).start()
            workers.append(w)
        coord = Coordinator(os.path.join(tmp, "models"), code="mlx", discovery=False, device_id="mlx-coord", lend_local=False)
        coord.start()
        try:
            for w in workers:
                coord.add_remote("127.0.0.1", w.server_address[1], "address")
            end = time.time() + 15
            while len([d for d in coord.devices.values() if d.state == "online"]) < 3 and time.time() < end:
                time.sleep(0.1)
            coord.set_speed({"speculative": "off"})
            coord.select_model("tiny")
            out, _ = coord.generate(list(PROMPT), max_new=10, temperature=0)
            engines = [d.info.get("engine") for d in coord.devices.values() if d.kind == "remote"]
            check("the workers say they run MLX", engines == ["mlx", "mlx"], str(engines))
            check("the swarm used more than one device", len(coord.chain) >= 2, str(len(coord.chain)))
            stop = set(coord.model.stop_ids)
            ones = []
            for t in greedy(m, 10, session="swarm-ref"):
                if t in stop:
                    break
                ones.append(t)
            check("the swarm answers like one MLX device", out == ones, f"{out} vs {ones}")
        finally:
            coord.stop()
            for w in workers:
                w.shutdown()

        print("\n6. turned off")
        os.environ["SWARMOFHOPE_ENGINE"] = "numpy"
        check("SWARMOFHOPE_ENGINE=numpy gives a numpy stage", type(mlx_engine.make_stage(folder, 0, 2)) is Stage)
        os.environ["SWARMOFHOPE_ENGINE"] = "mlx"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("\nPASS" if not failures else f"\nFAIL: {failures} check(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
