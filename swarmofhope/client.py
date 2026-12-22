"""Coordinator: sends each token through the chain of sub-network nodes.

    python -m swarmofhope.client --nodes 192.168.1.20:7001,192.168.1.21:7002 \
        --tokenizer ./Qwen2.5-0.5B-Instruct --chat --prompt "Explain photosynthesis simply."

The coordinator needs only the tokenizer files, not the weights.
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import sys
import time
import uuid

import numpy as np

from . import protocol


class NodeLink:
    def __init__(self, addr: str):
        self.addr = addr
        host, port = protocol.parse_addr(addr)
        self.sock = socket.create_connection((host, port), timeout=120)
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.info = self.call({"op": "info"})[0]

    def call(self, header: dict, array: np.ndarray | None = None) -> tuple[dict, np.ndarray | None]:
        protocol.send(self.sock, header, array)
        reply, out = protocol.recv(self.sock)
        if not reply.get("ok"):
            raise RuntimeError(f"node {self.addr}: {reply.get('error')}")
        return reply, out

    def close(self) -> None:
        self.sock.close()


class Swarm:
    """A chain of nodes that together hold every layer of one model."""

    def __init__(self, addrs: list[str]):
        links = [NodeLink(a) for a in addrs]
        links.sort(key=lambda l: l.info["start"])
        n = links[0].info["num_layers"]
        expect = 0
        for link in links:
            i = link.info
            if i["num_layers"] != n:
                raise ValueError(f"{link.addr} serves a model with {i['num_layers']} layers, not {n}")
            if i["start"] != expect:
                raise ValueError(f"layers {expect}-{i['start'] - 1} are missing (next node {link.addr} starts at {i['start']})")
            expect = i["end"]
        if expect != n:
            raise ValueError(f"layers {expect}-{n - 1} are missing")
        self.links = links
        self.num_layers = n
        self.eos_ids = set(links[-1].info["eos_ids"])
        self.last_hops: list[tuple[str, float, float]] = []  # (addr, compute ms, round-trip ms)

    def describe(self) -> str:
        rows = []
        for l in self.links:
            i = l.info
            role = ("embed + " if i["is_first"] else "") + f"layers {i['start']}-{i['end'] - 1}" + (" + head" if i["is_last"] else "")
            rows.append(f"  {l.addr:<22} {role:<28} {i['weights_mb']:>8} MB")
        return "\n".join(rows)

    def forward(self, session: str, pos: int, ids: np.ndarray, top_k: int = 0, all_logits: bool = False):
        x: np.ndarray = np.asarray(ids, dtype=np.int64)
        self.last_hops = []
        reply = {}
        for link in self.links:
            t0 = time.perf_counter()
            reply, x = link.call({"op": "forward", "session": session, "pos": pos,
                                  "top_k": top_k, "all_logits": all_logits}, x)
            self.last_hops.append((link.addr, reply["compute_ms"], (time.perf_counter() - t0) * 1000))
        return reply["kind"], x

    def reset(self, session: str) -> None:
        for link in self.links:
            link.call({"op": "reset", "session": session})

    def generate(self, ids: list[int], max_new: int = 64, temperature: float = 0.0, top_k: int = 40,
                 seed: int | None = None, on_token=None) -> tuple[list[int], dict]:
        rng = np.random.default_rng(seed)
        session = uuid.uuid4().hex
        out: list[int] = []
        stats = {"prefill_s": 0.0, "decode_s": 0.0, "decode_tokens": 0, "compute_ms": 0.0, "network_ms": 0.0}
        pos = 0
        feed = np.asarray(ids, dtype=np.int64)
        try:
            for step in range(max_new):
                t0 = time.perf_counter()
                _, top = self.forward(session, pos, feed, top_k=max(top_k, 1))
                dt = time.perf_counter() - t0
                if step == 0:
                    stats["prefill_s"] = dt
                else:
                    stats["decode_s"] += dt
                    stats["decode_tokens"] += 1
                    for _, c, rt in self.last_hops:
                        stats["compute_ms"] += c
                        stats["network_ms"] += rt - c
                cand_ids, cand_logits = top[0].astype(np.int64), top[1]
                if temperature <= 0:
                    tok = int(cand_ids[0])
                else:
                    p = np.exp((cand_logits - cand_logits.max()) / temperature)
                    tok = int(rng.choice(cand_ids, p=p / p.sum()))
                pos += len(feed)
                if tok in self.eos_ids:
                    break
                out.append(tok)
                if on_token:
                    on_token(tok)
                feed = np.asarray([tok], dtype=np.int64)
        finally:
            self.reset(session)
        return out, stats


def load_tokenizer(folder: str):
    from tokenizers import Tokenizer  # small package, no torch needed

    return Tokenizer.from_file(os.path.join(folder, "tokenizer.json"))


def chat_prompt(user: str, folder: str) -> str:
    """One user message as a ChatML prompt, with the model's own chat template when it has one."""
    from .coordinator import ChatTemplate, render_chat

    return render_chat("chatml", [{"role": "user", "content": user}], ChatTemplate.load(folder))


def main() -> None:
    ap = argparse.ArgumentParser(description="Generate text with a swarm of sub-network nodes.")
    ap.add_argument("--nodes", required=True, help="comma-separated host:port list, any order")
    ap.add_argument("--tokenizer", help="folder with tokenizer.json")
    ap.add_argument("--prompt", help="text prompt (needs --tokenizer)")
    ap.add_argument("--ids", help="comma-separated token ids, instead of --prompt")
    ap.add_argument("--chat", action="store_true", help="wrap the prompt in the model's ChatML chat format (Qwen and others)")
    ap.add_argument("--max-new", type=int, default=64)
    ap.add_argument("--temperature", type=float, default=0.0)
    ap.add_argument("--seed", type=int)
    args = ap.parse_args()

    swarm = Swarm([a.strip() for a in args.nodes.split(",") if a.strip()])
    print(f"[swarm] {len(swarm.links)} nodes hold {swarm.num_layers} layers:\n{swarm.describe()}", file=sys.stderr)

    tok = load_tokenizer(args.tokenizer) if args.tokenizer else None
    if args.ids:
        ids = [int(v) for v in args.ids.split(",")]
    elif args.prompt and tok:
        text = chat_prompt(args.prompt, args.tokenizer) if args.chat else args.prompt
        ids = tok.encode(text, add_special_tokens=False).ids
    else:
        ap.error("give --ids, or --prompt with --tokenizer")

    printed = ""
    generated: list[int] = []

    def show(t: int) -> None:
        nonlocal printed
        generated.append(t)
        if tok:
            text = tok.decode(generated)
            sys.stdout.write(text[len(printed):])
            printed = text
        else:
            sys.stdout.write(f"{t} ")
        sys.stdout.flush()

    out, s = swarm.generate(ids, args.max_new, args.temperature, seed=args.seed, on_token=show)
    n = max(s["decode_tokens"], 1)
    print(file=sys.stderr)
    print(f"[swarm] prompt {len(ids)} tokens in {s['prefill_s']:.2f} s; "
          f"{s['decode_tokens']} tokens at {s['decode_tokens'] / max(s['decode_s'], 1e-9):.1f} tok/s; "
          f"per token: compute {s['compute_ms'] / n:.1f} ms, network {s['network_ms'] / n:.1f} ms",
          file=sys.stderr)
    print(json.dumps({"tokens": out}), file=sys.stderr)


if __name__ == "__main__":
    main()
