"""Tests for the speculative swarm and the battery-aware live re-split.

Checks:
  1. the accept-or-resample rule keeps the big model's distribution (sure guesses and model guesses)
  2. prompt lookup copies what followed, and goes on copying a repeating run
  3. a stage that reuses another stage's layers, and KV cache export and import, give the same output
  4. greedy answers are the same tokens with guesses off, prompt lookup, a draft model, a wrong draft
     model and random guesses (every wrong guess is rolled back on every device)
  5. sampling with guesses runs, and a worker without the "verify" feature gets no guesses
  6. power factors: battery, charger, load and heat; a split by weight; sysinfo.power() on this OS
  7. a device on a low battery gives up layers while an answer runs: the layers and the answer's
     KV cache move, the answer goes on with no heal, and the tokens are the same as on one device
  8. a move with no answer running

Needs only numpy (no tokenizers package). Runs on Linux, macOS and Windows.
Run:  python -m tests.test_speculative_balance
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
os.environ["SWARMOFHOPE_HOME"] = tempfile.mkdtemp(prefix="soh-spec-")

import numpy as np  # noqa: E402

from swarmofhope import balance, sysinfo, worker as worker_mod  # noqa: E402
from swarmofhope.coordinator import Coordinator, split_layers  # noqa: E402
from swarmofhope.model import Stage  # noqa: E402
from swarmofhope.speculative import AdaptiveK, LookupDrafter, softmax_t, verify  # noqa: E402
from swarmofhope.testmodel import make_tiny_model  # noqa: E402
from swarmofhope.worker import StageHost, WorkerServer  # noqa: E402

failures = 0
PROMPT = [5, 9, 11, 3, 7, 5, 9, 11]


def check(name: str, ok: bool, detail: str = "") -> None:
    global failures
    failures += 0 if ok else 1
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"   ({detail})" if detail else ""), flush=True)


def reference(folder: str, n: int, prompt=PROMPT) -> list[int]:
    st = Stage(folder, 0, Stage(folder, 0, 1).cfg.num_layers)
    pos, feed, out = 0, np.array(prompt), []
    for _ in range(n):
        tok = int(np.argmax(st.forward("r", pos, feed)[-1]))
        pos += len(feed)
        if tok in st.cfg.eos_ids:
            break
        out.append(tok)
        feed = np.array([tok])
    return out


class Swarm:
    """A coordinator and n workers on this computer, each on its own TCP port."""

    def __init__(self, models: str, n: int, battery: list | None = None):
        self.coord = Coordinator(models, code="t", discovery=False, device_id="coord", lend_local=False)
        self.coord.weights_base = "http://127.0.0.1:1"
        self.hosts, self.servers = [], []
        for i in range(n):
            h = StageHost(f"w{i}", models, "", device_id=f"w{i}")
            if battery and battery[i] is not None:
                h.power_override = {"battery": battery[i], "charging": False, "load": 0.0, "hot": False}
            else:
                h.power_override = {"battery": None, "charging": None, "load": 0.0, "hot": False}
            s = WorkerServer(("127.0.0.1", 0), h)
            threading.Thread(target=s.serve_forever, daemon=True).start()
            self.hosts.append(h)
            self.servers.append(s)
        self.coord.auto_balance = False  # tests start a move themselves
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

    def layers(self) -> dict:
        return {d.name: (d.start, d.end) for d in self.coord.chain}

    def close(self) -> None:
        self.coord.stop()
        for s in self.servers:
            s.shutdown()
            s.server_close()


class RandomDrafter:
    name = "random"

    def __init__(self, vocab: int, seed: int = 0):
        self.rng, self.vocab = np.random.default_rng(seed), vocab

    def propose(self, context, k, temperature=0.0, rng=None):
        return [int(t) for t in self.rng.integers(0, self.vocab, size=k)], None


def section_1() -> None:
    print("\n1. accept-or-resample keeps the big model's distribution")
    rng = np.random.default_rng(1)
    ids = np.array([3, 8, 1, 6], np.float32)
    logits = np.array([2.0, 1.2, 0.3, -0.5], np.float32)
    rows = np.stack([np.stack([ids, logits]), np.stack([ids, logits])])
    p = softmax_t(logits, 0.8)
    n = 40000
    for name, guess, qs in (
        ("a sure guess (prompt lookup)", 8, None),
        ("a guess that is not in the top_k", 99, None),
        ("a draft model's guess with its own q", 1,
         [(np.array([1, 3, 7], np.int64), np.array([0.6, 0.3, 0.1]))]),
    ):
        counts = {}
        for _ in range(n):
            if qs is not None:  # a draft model draws its guess from its own q
                guess = int(rng.choice(qs[0][0], p=qs[0][1]))
            kept, nxt = verify(rows, [guess], qs, 0.8, rng)
            first = guess if kept == 1 else nxt
            counts[first] = counts.get(first, 0) + 1
        got = np.array([counts.get(int(t), 0) / n for t in ids])
        check(f"{name}: first token follows p", np.abs(got - p).max() < 0.012,
              f"p={np.round(p, 3).tolist()} got={np.round(got, 3).tolist()}")
    a = AdaptiveK(4)
    for _ in range(3):
        a.update(a.want(), 0)
    sent = []
    for _ in range(3):
        sent.append(a.want())
        a.update(a.want(), 0)
    check("k goes down to 1 after misses, then guessing pauses", a.k == 1 and a.want() == 0, sent)
    a.made(AdaptiveK.PAUSE_TOKENS)
    check("guessing starts again after the pause", a.want() == 1)
    for _ in range(3):
        a.update(1, 0)
    check("the next pause is longer", a.pause == 2 * AdaptiveK.PAUSE_TOKENS, a.pause)
    a.made(a.pause)
    a.update(1, 1)
    a.update(2, 2)
    check("good guesses make k bigger again", a.want() == 3)
    kept, nxt = verify(rows, [3], None, 0.0, rng)
    check("greedy: the top token is kept, then one more", (kept, nxt) == (1, 3))
    kept, nxt = verify(rows, [8], None, 0.0, rng)
    check("greedy: a wrong guess is dropped and the top token comes instead", (kept, nxt) == (0, 3))


def section_2() -> None:
    print("\n2. prompt lookup")
    d = LookupDrafter()
    got, q = d.propose([1, 2, 3, 4, 9, 9, 1, 2, 3], 3)
    check("copies what followed the last 3 tokens", got == [4, 9, 9] and q is None, got)
    got, _ = d.propose([7, 5, 5], 4)
    check("goes on copying a repeating run", got == [5, 5, 5, 5], got)
    got, _ = d.propose([1, 2, 3], 4)
    check("no match: no guesses", got == [], got)


def section_3(folder: str) -> None:
    print("\n3. reuse of layers and moving a KV cache")
    full = Stage(folder, 0, 6)
    a, b = Stage(folder, 0, 4), Stage(folder, 4, 6)
    ids = np.array(PROMPT)
    want = full.forward("s", 0, ids)
    got = b.forward("s", 0, a.forward("s", 0, ids))
    check("two stages give the output of one", np.abs(want - got).max() < 1e-4)
    # move layers 2-3 from a to b2 (which reuses b's layers), with the session's cache
    a2 = Stage(None, 0, 2, store=None, cfg=a.cfg, reuse=a)
    b2 = Stage(folder, 2, 6, reuse=b)
    check("reused layers are the same objects", a2.layers[0] is a.layers[0] and b2.layers[2] is b.layers[0]
          and b2.head is b.head)
    kv = a.export_kv("s", 2, 4)
    a2.adopt(a, "s")
    b2.adopt(b, "s")
    try:
        b2.forward("s", len(PROMPT), np.zeros((1, a.cfg.hidden_size), np.float32))
        check("a layer without its moved cache refuses to run", False)
    except RuntimeError:
        check("a layer without its moved cache refuses to run", True)
    b2.import_kv("s", 2, kv)
    tok = np.array([int(np.argmax(want[-1]))])
    want2 = full.forward("s", len(PROMPT), tok)
    got2 = b2.forward("s", len(PROMPT), a2.forward("s", len(PROMPT), tok))
    check("after the move, the next token's output is the same", np.abs(want2 - got2).max() < 1e-4)
    kv_part = b2.export_kv("s", 2, 3, length=4)
    check("export with a length sends only those tokens", kv_part.shape[3] == 4, kv_part.shape)


def section_4_5(models: str, folder: str) -> None:
    print("\n4. greedy answers are the same with and without guesses")
    ref = reference(folder, 48)
    sw = Swarm(models, 2)
    try:
        c = sw.coord
        c.select_model("tiny")
        cases = [("off", {"mode": "off"}), ("prompt lookup", {"mode": "lookup"}),
                 ("a draft model (same weights)", {"mode": "model", "draft": "tiny-same"}),
                 ("a draft model with other weights", {"mode": "model", "draft": "tiny-other"})]
        kept_share = {}
        for name, spec in cases:
            c.spec = dict({"mode": "auto", "k": 4, "draft": ""}, **spec)
            c._drafter_key = None
            before = dict(c.spec_stats)
            out, st = c.generate(PROMPT, max_new=48, temperature=0)
            trips, drafted = c.spec_stats["trips"] - before["trips"], c.spec_stats["drafted"] - before["drafted"]
            kept = c.spec_stats["kept"] - before["kept"]
            kept_share[name] = (kept, drafted)
            check(f"{name}: same tokens as one device", out == ref,
                  f"{st['trips']} trips for {len(out)} tokens, kept {kept} of {drafted} guesses")
        k, d = kept_share["a draft model (same weights)"]
        check("a draft model with the same weights keeps every guess", d > 0 and k == d, f"{k} of {d}")
        # random guesses: nearly every guess is wrong, and must be rolled back on every device
        c.spec = {"mode": "lookup", "k": 4, "draft": ""}
        c._lookup = RandomDrafter(c.model.cfg.vocab_size)
        before = c.spec_stats["drafted"]
        out, st = c.generate(PROMPT, max_new=48, temperature=0)
        drafted = c.spec_stats["drafted"] - before
        check("random guesses: same tokens as one device", out == ref, f"{st['trips']} trips")
        check("random guesses: guessing pauses after a few misses", drafted < 20, f"{drafted} guesses sent")
        c._lookup = LookupDrafter()

        print("\n5. sampling with guesses, and a worker of an older version")
        c.spec = {"mode": "model", "k": 4, "draft": "tiny-same"}
        out, st = c.generate(PROMPT, max_new=30, temperature=0.9, seed=3)
        check("sampling with a draft model gives tokens", len(out) > 0 and st["heals"] == 0, len(out))
        old = worker_mod.FEATURES
        worker_mod.FEATURES = []
        try:
            sw.refresh()
            before = c.spec_stats["drafted"]
            c.spec = {"mode": "lookup", "k": 4, "draft": ""}
            out, st = c.generate(PROMPT, max_new=20, temperature=0)
            check("no guesses go to a chain that cannot check them", c.spec_stats["drafted"] == before
                  and out == ref[:20])
        finally:
            worker_mod.FEATURES = old
            sw.refresh()
    finally:
        sw.close()


def section_6() -> None:
    print("\n6. power factors")
    f = balance.power_factor
    check("a desktop on mains power: full share", f({"battery": None, "charging": None, "load": 0.0}) == 1.0)
    check("a phone on the charger: full share", f({"battery": 15, "charging": True, "load": 0.0}) == 1.0)
    check("less battery, smaller share", f({"battery": 90}) > f({"battery": 50}) > f({"battery": 25})
          > f({"battery": 15}) > f({"battery": 5}))
    check("other work and heat make the share smaller", f({"load": 0.8}) < 1.0 and f({"hot": True}) == 0.5)
    check("a nearly empty battery is under the floor", f({"battery": 5}) < balance.MIN_FACTOR)
    per = [10] * 12
    even = split_layers(per, 5, 5, [100, 100])
    weighted = split_layers(per, 5, 5, [100, 100], [100, 30])
    check("a smaller weight gets fewer layers, inside the memory budget",
          even[0][1] == 6 and weighted[0][1] > 6 and all(b <= 100 for *_, b in weighted), (even, weighted))
    check("layers_moved counts moved layers", balance.layers_moved({"a": (0, 6), "b": (6, 12)},
                                                                   {"a": (0, 9), "b": (9, 12)}) == 3)
    p = sysinfo.power(force=True)
    check("sysinfo.power() works on this computer", set(p) >= {"battery", "charging", "load", "temp_c", "hot"}, p)
    time.sleep(0.3)
    p = sysinfo.power(force=True)
    check("the load is a share from 0 to 1 (or unknown)", p["load"] is None or 0 <= p["load"] <= 1, p["load"])


def section_7_8(models: str, folder: str) -> None:
    print("\n7. a device on a low battery gives up layers while an answer runs")
    ref = reference(folder, 60)
    sw = Swarm(models, 2)
    try:
        c = sw.coord
        c.select_model("tiny")
        c.spec = {"mode": "off", "k": 4, "draft": ""}
        c.ensure_ready()
        before = sw.layers()
        moved_at: list = []
        count = [0]

        def on_event(e: dict) -> None:
            if e["type"] == "token":
                count[0] += 1
                if count[0] == 10:  # the battery of w1 drops while the answer runs
                    sw.hosts[1].power_override = {"battery": 25, "charging": False, "load": 0.0, "hot": False}
                    sw.refresh()
                    moved_at.append(c.rebalance_now(force=True))
                elif count[0] > 10 and not any(isinstance(m, dict) for m in moved_at):
                    time.sleep(0.02)  # give the next layers time to load while the answer runs
            elif e["type"] == "moved":
                moved_at.append(e)

        out, st = c.generate(PROMPT, max_new=60, temperature=0, on_event=on_event)
        after = sw.layers()
        check("the move started", moved_at[:1] == ["moving"], moved_at[:1])
        check("the layers moved during the answer", any(isinstance(m, dict) for m in moved_at), after)
        check("w1 (battery 25%) holds fewer layers now",
              after["w1"][1] - after["w1"][0] < before["w1"][1] - before["w1"][0], f"{before} -> {after}")
        check("no heal: the answer went on", st["heals"] == 0 and c.stats["moves"] == 1)
        check("same tokens as one device", out == ref)
        out2, _ = c.generate(PROMPT, max_new=20, temperature=0)
        check("the next answer uses the new split", out2 == ref[:20] and sw.layers() == after)

        print("\n8. a move with no answer running, with guesses on")
        c.spec = {"mode": "lookup", "k": 4, "draft": ""}
        sw.hosts[1].power_override = {"battery": None, "charging": None, "load": 0.0, "hot": False}
        sw.refresh()
        c._last_move = 0
        r = c.rebalance_now()
        t_end = time.time() + 10
        while c.next_plan is not None and time.time() < t_end:
            time.sleep(0.05)
        check("the split goes back when w1 is on the charger again", r == "moving" and sw.layers() == before,
              f"{r}: {sw.layers()}")
        out3, st3 = c.generate(PROMPT, max_new=40, temperature=0)
        check("an answer after that move is right", out3 == ref[:40] and st3["heals"] == 0)
        sw.hosts[1].power_override = {"battery": 5, "charging": False, "load": 0.0, "hot": False}
        sw.refresh()
        c._last_move = 0
        r = c.rebalance_now()
        t_end = time.time() + 10
        while c.next_plan is not None and time.time() < t_end:
            time.sleep(0.05)
        check("a device at 5% leaves the chain when the others can hold the model",
              r == "moving" and list(sw.layers()) == ["w0"], sw.layers())
        check("the device that left freed its layers", sw.hosts[1].stage is None)
        out4, _ = c.generate(PROMPT, max_new=20, temperature=0)
        check("and the answer is still right", out4 == ref[:20])
    finally:
        sw.close()


def main() -> int:
    tmp = tempfile.mkdtemp(prefix="soh-spec-models-")
    try:
        models = os.path.join(tmp, "models")
        folder = os.path.join(models, "tiny")
        make_tiny_model(folder, layers=6, tokenizer=False, seed=0)
        make_tiny_model(os.path.join(models, "tiny-same"), layers=6, tokenizer=False, seed=0)
        make_tiny_model(os.path.join(models, "tiny-other"), layers=2, tokenizer=False, seed=7)
        section_1()
        section_2()
        section_3(folder)
        section_4_5(models, folder)
        section_6()
        section_7_8(models, folder)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"\n{'ALL PASS' if failures == 0 else f'{failures} FAILED'}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
