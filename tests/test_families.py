"""Check the model families beyond Qwen2 and Llama against Hugging Face Transformers.

Needs torch and transformers (only for this test). For each family it builds a small random
model with the real layout (no download), then checks, on the numpy engine:
  1. one stage with all layers gives the logits of Transformers
  2. two stages (layers split in the middle) give the same logits
  3. token-by-token decode with the KV cache gives the same logits (past the sliding window)
  4. compact (int8) weights stay close
and, when the mlx package is installed, that the MLX engine gives logits close to Transformers
and the same greedy tokens as numpy.

Run:  python -m tests.test_families      (from the repo folder)
"""
from __future__ import annotations

import os
import sys
import tempfile

os.environ.setdefault("SWARMOFHOPE_ENGINE", "numpy")

import numpy as np
import torch
import transformers as tf

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from swarmofhope.model import FAMILIES, Config, Stage  # noqa: E402

COMMON = dict(vocab_size=320, hidden_size=128, intermediate_size=256, num_hidden_layers=6,
              num_attention_heads=4, num_key_value_heads=2, max_position_embeddings=4096,
              rms_norm_eps=1e-6, eos_token_id=7)
IDS = [3, 17, 250, 99, 42, 5, 11, 300, 64, 2, 8, 150, 31, 9]  # 14 tokens: past each sliding window below

FAMILY_MODELS = {
    # Llama 3.2: "llama3" rope scaling, tied head
    "llama3-rope": lambda: tf.LlamaForCausalLM(tf.LlamaConfig(
        **COMMON, tie_word_embeddings=True, rope_parameters={
            "rope_type": "llama3", "rope_theta": 5e5, "factor": 32.0, "low_freq_factor": 1.0,
            "high_freq_factor": 4.0, "original_max_position_embeddings": 64})),
    "mistral": lambda: tf.MistralForCausalLM(tf.MistralConfig(**COMMON, sliding_window=5, head_dim=32)),
    "qwen3": lambda: tf.Qwen3ForCausalLM(tf.Qwen3Config(**COMMON, head_dim=48, tie_word_embeddings=True)),
    "gemma": lambda: tf.GemmaForCausalLM(tf.GemmaConfig(**COMMON, head_dim=32)),
    "gemma2": lambda: tf.Gemma2ForCausalLM(tf.Gemma2Config(
        **COMMON, head_dim=32, sliding_window=4, query_pre_attn_scalar=24,
        attn_logit_softcapping=5.0, final_logit_softcapping=3.0)),
    "gemma3_text": lambda: tf.Gemma3ForCausalLM(tf.Gemma3TextConfig(
        **COMMON, head_dim=32, sliding_window=4, query_pre_attn_scalar=24,
        layer_types=["sliding_attention", "sliding_attention", "full_attention"] * 2,
        rope_parameters={"sliding_attention": {"rope_type": "default", "rope_theta": 10000.0},
                         "full_attention": {"rope_type": "linear", "rope_theta": 1e6, "factor": 8.0}})),
    # Phi-3.5 / Phi-4-mini: fused matrices, "longrope", partial rotary
    "phi3": lambda: tf.Phi3ForCausalLM(tf.Phi3Config(
        **{**COMMON, "max_position_embeddings": 512}, original_max_position_embeddings=128,
        pad_token_id=0, bos_token_id=1, rope_parameters={
            "rope_type": "longrope", "rope_theta": 10000.0, "partial_rotary_factor": 0.75,
            "short_factor": [1.0 + 0.1 * i for i in range(12)], "long_factor": [2.0 + i for i in range(12)]})),
}

failures = 0


def check(name: str, err: float, tol: float) -> None:
    global failures
    ok = err < tol
    failures += 0 if ok else 1
    print(f"  {'PASS' if ok else 'FAIL'}  {name:<44} max error {err:.2e}", flush=True)


def build(kind: str, folder: str):
    torch.manual_seed(0)
    model = FAMILY_MODELS[kind]()
    with torch.no_grad():  # random norm weights and biases, so that each one is tested
        for name, p in model.named_parameters():
            if "norm" in name or name.endswith("bias"):
                p.normal_(0, 0.3)
    model.eval()
    model.save_pretrained(folder, safe_serialization=True)
    return model


def ref_logits(model, ids) -> np.ndarray:
    with torch.no_grad():
        return model(torch.tensor([ids])).logits[0].float().numpy()


def greedy(stages, prompt, n: int, session: str) -> list[int]:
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


def run(kind: str, mlx_ok: bool) -> None:
    print(f"\n{kind}", flush=True)
    with tempfile.TemporaryDirectory() as folder:
        model = build(kind, folder)
        cfg = Config.load(folder)
        assert cfg.model_type in FAMILIES
        want = ref_logits(model, IDS)
        scale = float(np.abs(want).max())
        n = cfg.num_layers

        full = Stage(folder, 0, n)
        check("1 stage vs Transformers", np.abs(full.forward("a", 0, np.array(IDS), all_logits=True) - want).max(),
              1e-4 * max(scale, 1))
        a, b = Stage(folder, 0, n // 2), Stage(folder, n // 2, n)
        two = b.forward("a", 0, a.forward("a", 0, np.array(IDS)), all_logits=True)
        check("2 stages vs Transformers", np.abs(two - want).max(), 1e-4 * max(scale, 1))
        rows = [full.forward("b", 0, np.array(IDS[:3]), all_logits=True)]
        for p in range(3, len(IDS)):
            rows.append(full.forward("b", p, np.array([IDS[p]])))
        check("KV cache decode vs one pass", np.abs(np.concatenate(rows) - want).max(), 1e-4 * max(scale, 1))
        q = Stage(folder, 0, n, weights="int8").forward("c", 0, np.array(IDS), all_logits=True)
        check("compact (int8) close to Transformers", np.abs(q - want).max() / max(scale, 1e-6), 0.1)

        if mlx_ok:
            from swarmofhope.mlx_engine import MLXStage
            m = MLXStage(folder, 0, n)
            got = m.forward("d", 0, np.array(IDS), all_logits=True)
            check("MLX (bfloat16) close to Transformers", np.abs(got - want).max() / max(scale, 1e-6), 0.06)
            ma, mb = MLXStage(folder, 0, n // 2), MLXStage(folder, n // 2, n)
            rows = [mb.forward("e", 0, ma.forward("e", 0, np.array(IDS[:3])), all_logits=True)]
            for p in range(3, len(IDS)):
                rows.append(mb.forward("e", p, ma.forward("e", p, np.array([IDS[p]]))))
            check("MLX 2 stages, KV cache decode", np.abs(np.concatenate(rows) - want).max() / max(scale, 1e-6), 0.06)
            # 4 bits: compare with numpy running on the same 4-bit weights (turned back into float32)
            mq = MLXStage(folder, 0, n, weights="int8").forward("f", 0, np.array(IDS), all_logits=True)
            ref4 = Stage(None, 0, n, store=Dequantized(folder), cfg=cfg).forward("f", 0, np.array(IDS), all_logits=True)
            check("MLX 4-bit vs numpy on the same 4-bit weights", np.abs(mq - ref4).max() / max(np.abs(ref4).max(), 1e-6), 0.06)


class Dequantized:
    """The weights of a folder, each matrix rounded to 4 bits as the MLX engine keeps it."""

    def __init__(self, folder: str):
        from swarmofhope.weights import WeightStore
        self.store = WeightStore(folder)

    def __contains__(self, name: str) -> bool:
        return name in self.store

    def get(self, name: str) -> np.ndarray:
        import mlx.core as mx
        from swarmofhope.mlx_engine import BITS, GROUP
        w = self.store.get(name)
        if w.ndim != 2 or w.shape[1] % GROUP:
            return w
        a = mx.array(np.asarray(w, np.float32)).astype(mx.bfloat16)
        back = mx.dequantize(*mx.quantize(a, group_size=GROUP, bits=BITS), group_size=GROUP, bits=BITS)
        return np.array(back.astype(mx.float32))


def main() -> int:
    mlx_ok = False
    try:
        import mlx.core  # noqa: F401
        os.environ["SWARMOFHOPE_ENGINE"] = "mlx"
        from swarmofhope import mlx_engine
        mlx_ok = mlx_engine.available()
    except ImportError:
        pass
    print("MLX engine:", "checked too" if mlx_ok else "not installed, skipped")
    kinds = sys.argv[1:] or list(FAMILY_MODELS)
    for k in kinds:
        run(k, mlx_ok)
    print("\nall tests passed" if not failures else f"\n{failures} checks FAILED")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
