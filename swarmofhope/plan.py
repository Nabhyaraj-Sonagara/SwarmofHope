"""Split a model's layers across devices in proportion to their free memory.

    python -m swarmofhope.plan --model ./Qwen2.5-0.5B-Instruct --mem 2,4,4

prints one --layers range for each device and the memory each needs
(float32 in memory, as the node loads it).
"""
from __future__ import annotations

import argparse

from .model import Config
from .weights import WeightStore


def layer_bytes(model_dir: str) -> tuple[list[int], int, int]:
    """Bytes (as float32) of each layer, of the embedding, and of the final norm + head."""
    return layer_bytes_from_store(WeightStore(model_dir), Config.load(model_dir))


def layer_bytes_from_store(store: WeightStore, cfg: Config) -> tuple[list[int], int, int]:
    f32 = lambda name: store.nbytes(name) * 4 // (2 if store.dtype(name) in ("BF16", "F16") else 4)
    per = [0] * cfg.num_layers
    for name in store.names():
        if name.startswith("model.layers."):
            per[int(name.split(".")[2])] += f32(name)
    embed = f32("model.embed_tokens.weight")
    head = f32("model.norm.weight") + (f32("lm_head.weight") if "lm_head.weight" in store and not cfg.tie_embeddings else embed)
    return per, embed, head


def split(per: list[int], embed: int, head: int, mem: list[float]) -> list[tuple[int, int, int]]:
    """Greedy split: each device takes layers until its share of the total is used."""
    total = sum(per) + embed + head
    shares = [m / sum(mem) * total for m in mem]
    out, start = [], 0
    for d, share in enumerate(mem):
        used = embed if d == 0 else 0
        end = start
        remaining_devices = len(mem) - d - 1
        while end < len(per) - remaining_devices and (end == start or used + per[end] <= shares[d] or d == len(mem) - 1):
            used += per[end]
            end += 1
        if d == len(mem) - 1:
            used += head
        out.append((start, end, used))
        start = end
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", required=True)
    ap.add_argument("--mem", required=True, help="free memory of each device in GB, for example 2,4,4")
    args = ap.parse_args()
    mem = [float(v) for v in args.mem.split(",")]
    per, embed, head = layer_bytes(args.model)
    print(f"model: {len(per)} layers, {(sum(per) + embed + head) / 2**30:.2f} GB as float32")
    for d, (s, e, b) in enumerate(split(per, embed, head, mem)):
        warn = "   TOO BIG for this device" if b / 2**30 > mem[d] else ""
        print(f"device {d + 1} ({mem[d]:g} GB free): --layers {s}:{e}   needs about {b / 2**30:.2f} GB{warn}")


if __name__ == "__main__":
    main()
