"""Measure tokens per second with and without guessing ahead, and the pause of a live move.

    python tools/bench_speculative.py                 # Qwen2.5-0.5B shape, random weights, 3 devices
    python tools/bench_speculative.py --small         # a fast run with a tiny model

The devices are worker servers on this computer, on their own TCP ports. --delay-ms adds a wait to
each trip through each device, to act like Wi-Fi (a few ms on a good network, 10 to 30 ms for phones).

The weights are RANDOM. A random model does not write real text, so the share of guesses that a real
draft model or prompt lookup would get right cannot be measured here. So the guesses come from an
"oracle" drafter: it knows the right next tokens (from a first run) and is right with a set chance.
The speed for each chance is measured with the real compute and the real protocol.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("SWARMOFHOPE_HOME", tempfile.mkdtemp(prefix="soh-bench-"))

import numpy as np  # noqa: E402

from swarmofhope.coordinator import Coordinator  # noqa: E402
from swarmofhope.testmodel import make_tiny_model  # noqa: E402
from swarmofhope.worker import StageHost, WorkerServer  # noqa: E402


class SlowHost(StageHost):
    """A worker that waits delay_ms before it answers a forward, like a device on Wi-Fi."""
    delay_ms = 0.0

    def handle(self, h, array):
        out = super().handle(h, array)
        if h.get("op") == "forward" and self.delay_ms:
            time.sleep(self.delay_ms / 1000)
        return out


class OracleDrafter:
    """Guesses the right next tokens (from a reference run) with probability hit, else a wrong token."""

    def __init__(self, ref: list[int], prompt_len: int, hit: float, vocab: int, seed: int = 0):
        self.ref, self.n0, self.hit, self.vocab = ref, prompt_len, hit, vocab
        self.rng = np.random.default_rng(seed)
        self.name = f"oracle {int(hit * 100)}%"

    def propose(self, context, k, temperature=0.0, rng=None):
        at = len(context) - self.n0
        out = []
        for j in range(k):
            if at + j < len(self.ref) and self.rng.random() < self.hit:
                out.append(self.ref[at + j])
            else:
                out.append(int((self.ref[at + j] + 1) % self.vocab) if at + j < len(self.ref) else 1)
        return out, None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--small", action="store_true", help="a tiny model, for a quick check")
    ap.add_argument("--devices", type=int, default=3)
    ap.add_argument("--tokens", type=int, default=64)
    ap.add_argument("--delays", default="0,5,20", help="ms per device per trip")
    ap.add_argument("--hits", default="0,0.5,0.8,1", help="chances that a guess is right")
    ap.add_argument("--k", type=int, default=4)
    ap.add_argument("--json", help="write the results here")
    args = ap.parse_args()

    tmp = tempfile.mkdtemp(prefix="soh-bench-models-")
    servers, coord = [], None
    try:
        models = os.path.join(tmp, "models")
        t0 = time.time()
        if args.small:
            make_tiny_model(os.path.join(models, "m"), layers=12, hidden=128, tokenizer=False)
            shape = "tiny (12 layers, hidden 128)"
        else:  # the shape of Qwen2.5-0.5B: 24 layers, hidden 896, 14 heads, 2 KV heads, vocab 151936
            make_tiny_model(os.path.join(models, "m"), layers=24, hidden=896, heads=14, kv_heads=2,
                            vocab=151936, intermediate=4864, tokenizer=False, bf16=True, seed=1)
            shape = "Qwen2.5-0.5B shape (24 layers, hidden 896, vocab 151936), random weights"
        print(f"model: {shape}, made in {time.time() - t0:.0f} s", flush=True)
        hosts = []
        coord = Coordinator(models, code="b", discovery=False, device_id="bench", lend_local=False)
        coord.auto_balance = False
        coord.weights_base = "http://127.0.0.1:1"
        for i in range(args.devices):
            h = SlowHost(f"device {i + 1}", models, "", device_id=f"d{i}")
            s = WorkerServer(("127.0.0.1", 0), h)
            threading.Thread(target=s.serve_forever, daemon=True).start()
            hosts.append(h)
            servers.append(s)
        coord.start()
        for s in servers:
            coord.add_remote("127.0.0.1", s.server_address[1], "address")
        while sum(d.state == "online" for d in coord.devices.values() if d.kind == "remote") < args.devices:
            time.sleep(0.05)
        coord.select_model("m")
        coord.spec = {"mode": "off", "k": args.k, "draft": ""}
        coord.ensure_ready()
        print("split: " + ", ".join(f"{d.name} {d.start}-{d.end - 1}" for d in coord.chain), flush=True)
        vocab = coord.model.cfg.vocab_size
        prompt = list(range(10, 42))
        coord.generate(prompt, max_new=4, temperature=0)  # warm up
        ref, _ = coord.generate(prompt, max_new=args.tokens, temperature=0)
        results = []
        for delay in [float(x) for x in args.delays.split(",")]:
            for h in hosts:
                h.delay_ms = delay
            rows = [("off", None)] + [(f"guess, {int(float(x) * 100)}% right", float(x)) for x in args.hits.split(",")]
            base = None
            for name, hit in rows:
                if hit is None:
                    coord.spec["mode"] = "off"
                else:
                    coord.spec["mode"] = "lookup"
                    coord._lookup = OracleDrafter(ref, len(prompt), hit, vocab)
                out, st = coord.generate(prompt, max_new=args.tokens, temperature=0)
                tps = st["decode_tokens"] / st["decode_s"]
                base = base or tps
                ok = out == ref
                r = {"delay_ms": delay, "drafter": name, "tokens_per_s": round(tps, 2),
                     "tokens_per_trip": round(st["decode_tokens"] / max(st["trips"], 1), 2),
                     "speedup": round(tps / base, 2), "same_tokens": ok}
                results.append(r)
                print(f"delay {delay:>4.0f} ms  {name:<20} {tps:7.2f} tok/s  {r['tokens_per_trip']:4.2f} tok/trip  "
                      f"x{r['speedup']:.2f}  {'same tokens' if ok else 'DIFFERENT TOKENS'}", flush=True)
        # a live move during an answer: device 2 drops to 25% battery
        for h in hosts:
            h.delay_ms = 0
        coord.spec["mode"] = "off"
        coord.balance = True
        count = [0]

        def on_event(e):
            if e["type"] == "token":
                count[0] += 1
                if count[0] == 20:
                    hosts[1].power_override = {"battery": 25, "charging": False, "load": 0.0, "hot": False}
                    for d in coord.devices.values():
                        if d.kind == "remote":
                            d.info, _ = d.ctrl.call({"op": "info"})
                    coord.rebalance_now(force=True)

        out, st = coord.generate(prompt, max_new=args.tokens, temperature=0, on_event=on_event)
        move = {"moves": coord.stats["moves"], "pause_ms": coord.stats["last_move_ms"],
                "kv_mb": coord.stats["last_move_mb"], "heals": st["heals"], "same_tokens": out == ref,
                "split_after": [f"{d.name} {d.start}-{d.end - 1}" for d in coord.chain]}
        print(f"live move: {json.dumps(move)}", flush=True)
        if args.json:
            with open(args.json, "w") as f:
                json.dump({"model": shape, "devices": args.devices, "tokens": args.tokens, "results": results,
                           "move": move}, f, indent=1)
        return 0 if all(r["same_tokens"] for r in results) and move["same_tokens"] else 1
    finally:
        if coord:
            coord.stop()
        for s in servers:
            s.shutdown()
            s.server_close()
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
