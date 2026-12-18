"""Check the swarm against Hugging Face Transformers.

Needs torch and transformers (only for this test, not to run a node).
It builds small random models with the real Qwen2 and Llama layouts, so no
download is needed, then checks:
  1. one node with all layers gives the same logits as Transformers
  2. the KV cache: token-by-token decode gives the same logits as one pass
  3. a 3-node swarm over TCP gives the same logits as Transformers
  4. greedy generation over the swarm gives the same tokens as Transformers
  5. bfloat16 weight files load correctly

Run:  python -m tests.test_reference      (from the repo folder)
"""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import tempfile
import time
os.environ["SWARMOFHOPE_ENGINE"] = "numpy"  # these tests check the numpy engine (tests/test_mlx.py checks MLX)

import numpy as np
import torch
from transformers import LlamaConfig, LlamaForCausalLM, Qwen2Config, Qwen2ForCausalLM

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from swarmofhope.client import Swarm  # noqa: E402
from swarmofhope.model import Stage  # noqa: E402

TOL = 1e-5


def make_model(kind: str, folder: str, dtype=torch.float32) -> torch.nn.Module:
    torch.manual_seed(0)
    common = dict(vocab_size=320, hidden_size=64, intermediate_size=176, num_hidden_layers=5,
                  num_attention_heads=8, num_key_value_heads=2, max_position_embeddings=512,
                  rms_norm_eps=1e-6, eos_token_id=7)
    if kind == "qwen2":  # q/k/v bias, tied head, large rope theta, like Qwen2.5-0.5B
        model = Qwen2ForCausalLM(Qwen2Config(**common, rope_theta=1e6, tie_word_embeddings=True))
    else:  # no bias, separate head, like Llama 3
        model = LlamaForCausalLM(LlamaConfig(**common, rope_theta=5e5, tie_word_embeddings=False))
    with torch.no_grad():  # random biases, so that the bias path is tested
        for name, p in model.named_parameters():
            if name.endswith("bias"):
                p.normal_(0, 0.5)
    model.eval()
    model.to(dtype).save_pretrained(folder, safe_serialization=True)
    return model.float()


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def ref_logits(model, ids: list[int]) -> np.ndarray:
    with torch.no_grad():
        return model(torch.tensor([ids])).logits[0].numpy()


def check(name: str, a: np.ndarray, b: np.ndarray) -> None:
    err = float(np.max(np.abs(a - b)))
    status = "PASS" if err < TOL else "FAIL"
    print(f"  {status}  {name:<48} max error {err:.2e}")
    if status == "FAIL":
        raise SystemExit(1)


def run(kind: str) -> None:
    print(f"\n{kind} model")
    with tempfile.TemporaryDirectory() as folder:
        model = make_model(kind, folder)
        ids = [3, 17, 250, 99, 42, 5, 11, 300, 64, 2, 8, 150]

        # 1. one stage, all layers
        full = Stage(folder, 0, 5)
        check("1 node, all layers vs Transformers", full.forward("a", 0, np.array(ids), all_logits=True), ref_logits(model, ids))

        out = Stage(folder, 0, 2).forward("dtype", 0, np.array(ids))
        print(f"  {'PASS' if out.dtype == np.float32 else 'FAIL'}  {'hidden states stay float32 (speed)':<48} {out.dtype}")
        if out.dtype != np.float32:
            raise SystemExit(1)

        # 2. KV cache: prefill 4 tokens, then one token at a time
        rows = [full.forward("b", 0, np.array(ids[:4]), all_logits=True)]
        for p in range(4, len(ids)):
            rows.append(full.forward("b", p, np.array([ids[p]])))
        check("KV cache decode vs one full pass", np.concatenate(rows), ref_logits(model, ids))

        # roll back to position 6 and continue on another branch
        alt = ids[:6] + [77, 78]
        full.forward("b", 6, np.array([77]))
        check("KV cache rollback", full.forward("b", 7, np.array([78])), ref_logits(model, alt)[-1:])

        # 3. a swarm of 3 nodes over TCP: layers 0-1, 2-3, 4
        ranges = ["0:2", "2:4", "4:5"]
        ports = [free_port() for _ in ranges]
        procs = [subprocess.Popen([sys.executable, "-m", "swarmofhope.node", "--model", folder, "--layers", r,
                                   "--host", "127.0.0.1", "--port", str(p)], cwd=ROOT,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT) for r, p in zip(ranges, ports)]
        try:
            addrs = [f"127.0.0.1:{p}" for p in ports]
            for _ in range(100):
                try:
                    swarm = Swarm(list(reversed(addrs)))  # any order works
                    break
                except OSError:
                    time.sleep(0.1)
            else:
                raise SystemExit("nodes did not start")
            kind_out, logits = swarm.forward("c", 0, np.array(ids), all_logits=True)
            check("3-node swarm over TCP vs Transformers", logits, ref_logits(model, ids))

            # 4. greedy generation
            prompt = ids[:5]
            with torch.no_grad():
                hf = model.generate(torch.tensor([prompt]), max_new_tokens=20, do_sample=False,
                                    eos_token_id=None, pad_token_id=0)[0, len(prompt):].tolist()
            swarm.eos_ids = set()  # random weights: compare all 20 tokens
            ours, stats = swarm.generate(prompt, max_new=20)
            ok = ours == hf
            print(f"  {'PASS' if ok else 'FAIL'}  {'greedy generation, 20 tokens, same as Transformers':<48} "
                  f"network {stats['network_ms'] / max(stats['decode_tokens'], 1):.2f} ms/token")
            if not ok:
                print("   ours:", ours, "\n   hf:  ", hf)
                raise SystemExit(1)

            # missing layers are refused
            try:
                Swarm([addrs[0], addrs[2]])
                raise SystemExit("FAIL: a swarm with missing layers was accepted")
            except ValueError as e:
                print(f"  PASS  {'missing layers are refused':<48} ({e})")
        finally:
            for p in procs:
                p.terminate()

    # 5. bfloat16 files
    with tempfile.TemporaryDirectory() as folder:
        model = make_model(kind, folder, dtype=torch.bfloat16)
        ref = model.to(torch.bfloat16).float()  # same rounded weights, computed in float32
        ids = [1, 2, 3, 4, 5]
        check("bfloat16 weight file", Stage(folder, 0, 5).forward("d", 0, np.array(ids), all_logits=True),
              ref_logits(ref, ids))


if __name__ == "__main__":
    for k in ("qwen2", "llama"):
        run(k)
    print("\nall tests passed")
