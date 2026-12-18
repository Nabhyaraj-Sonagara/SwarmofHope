"""The MLX engine: the layers of a stage run on the GPU of an Apple silicon Mac.

MLX (https://github.com/ml-explore/mlx) is Apple's array library for the GPU of M-series
chips. A stage on MLX does the same work as model.Stage, with the same methods, so the
rest of the app does not change: hidden states still go between devices as float32 numpy
arrays, and a Mac on MLX and a phone on numpy can share one model.

How an MLX stage keeps the weights:
    "float32" (the app's full size): bfloat16, the format most models are published in.
               Half the memory of numpy float32, same tokens in practice.
    "int8"    (the app's compact):   4-bit, groups of 64 (as llama.cpp and Ollama use).
               An eighth of the memory of float32, and the fastest.

Which engine a device uses (see make_stage):
    SWARMOFHOPE_ENGINE=auto   (default) MLX on an Apple silicon Mac where it works, else numpy
    SWARMOFHOPE_ENGINE=numpy  always numpy
    SWARMOFHOPE_ENGINE=mlx    always MLX (also on Linux, on the CPU; for tests)

All MLX work runs on one thread of its own: MLX keeps its GPU streams per thread, and the
app loads and computes on different threads.
"""
from __future__ import annotations

import concurrent.futures
import os
import platform
import sys
import threading
import time

import numpy as np

from .model import WEIGHTS, Config, Stage, norm_weight, split_fused
from .weights import WeightStore

GROUP = 64  # 4-bit: one scale and one offset per 64 weights
BITS = 4

_pool: concurrent.futures.ThreadPoolExecutor | None = None
_pool_lock = threading.Lock()
_status: dict = {}


def _run(fn, *args, **kw):
    """Run fn on the MLX thread and return its result."""
    global _pool
    with _pool_lock:
        if _pool is None:
            _pool = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="mlx")
    return _pool.submit(fn, *args, **kw).result()


def engine_setting() -> str:
    v = os.environ.get("SWARMOFHOPE_ENGINE", "auto").strip().lower()
    return v if v in ("auto", "numpy", "mlx") else "auto"


def available() -> bool:
    """True if this device should run its layers on MLX."""
    setting = engine_setting()
    if setting == "numpy":
        return False
    if "ok" in _status:
        return _status["ok"]
    apple = sys.platform == "darwin" and platform.machine() == "arm64"
    if setting == "auto" and not apple:
        _status.update(ok=False, why="not an Apple silicon Mac")
        return False
    try:
        def probe():
            import mlx.core as mx
            if not mx.metal.is_available():
                if setting == "auto":
                    raise RuntimeError("no Metal GPU")
                mx.set_default_device(mx.cpu)  # forced on: the CPU build (Linux, or a Mac without Metal)
            a = mx.ones((4, GROUP))
            q, s, b = mx.quantize(mx.ones((8, GROUP)), group_size=GROUP, bits=BITS)
            mx.eval(mx.quantized_matmul(a, q, s, b, transpose=True, group_size=GROUP, bits=BITS))
            return str(mx.default_device())
        _status.update(ok=True, device=_run(probe), why="")
    except Exception as e:  # no mlx package, no GPU, an old macOS: use numpy
        _status.update(ok=False, why=f"{type(e).__name__}: {e}")
    return _status["ok"]


def status() -> dict:
    """For the device info: which engine runs the layers here."""
    ok = available()
    return {"engine": "mlx" if ok else "numpy", "device": _status.get("device", "cpu") if ok else "cpu",
            "why_not_mlx": "" if ok else _status.get("why", "turned off")}


def make_stage(model_dir, start, end, **kw):
    """A Stage on the best engine of this device. Same arguments as model.Stage."""
    reuse = kw.get("reuse")
    if available():
        if reuse is not None and not isinstance(reuse, MLXStage):
            kw["reuse"] = None
        return MLXStage(model_dir, start, end, **kw)
    if reuse is not None and isinstance(reuse, MLXStage):
        kw["reuse"] = None
    return Stage(model_dir, start, end, **kw)


# ------------------------------------------------------------------------------------------ MLX
class _Linear:
    """A linear weight (out, in) as bfloat16 or 4-bit. Call: x @ w.T (+ bias)."""

    def __init__(self, w: np.ndarray, weights: str, bias: np.ndarray | None = None):
        import mlx.core as mx
        a = mx.array(np.asarray(w, np.float32)).astype(mx.bfloat16)
        self.bias = None if bias is None else mx.array(np.asarray(bias, np.float32)).astype(mx.bfloat16)
        self.quant = weights == "int8" and a.shape[-1] % GROUP == 0
        if self.quant:
            self.q, self.scales, self.biases = mx.quantize(a, group_size=GROUP, bits=BITS)
            self.w = None
        else:
            self.w = a
        self.shape = tuple(a.shape)

    def arrays(self):
        return [x for x in (self.w, getattr(self, "q", None), getattr(self, "scales", None),
                            getattr(self, "biases", None), self.bias) if x is not None]

    @property
    def nbytes(self) -> int:
        return sum(x.nbytes for x in self.arrays())

    def __call__(self, x):
        import mlx.core as mx
        if self.quant:
            y = mx.quantized_matmul(x, self.q, self.scales, self.biases, transpose=True, group_size=GROUP, bits=BITS)
        else:
            y = x @ self.w.T
        return y if self.bias is None else y + self.bias

    def rows(self, ids):
        """Rows of an embedding, for token ids."""
        import mlx.core as mx
        if self.quant:
            return mx.dequantize(self.q[ids], self.scales[ids], self.biases[ids], group_size=GROUP, bits=BITS)
        return self.w[ids]


def _vec(store, name, cfg: Config | None = None):
    import mlx.core as mx
    w = norm_weight(store, name, cfg) if cfg is not None else np.asarray(store.get(name), np.float32)
    return mx.array(w).astype(mx.bfloat16)


def _act(x, kind: str):
    import mlx.core as mx
    if kind == "gelu_tanh":
        return 0.5 * x * (1 + mx.tanh(0.7978845608028654 * (x + 0.044715 * x * x * x)))
    return x * mx.sigmoid(x)


class _Layer:
    def __init__(self, store, cfg: Config, i: int, weights: str):
        p = f"model.layers.{i}."
        fused = split_fused(store, p, cfg)  # Phi-3
        opt = lambda n: store.get(p + n) if (p + n) in store else None
        lin = lambda n: _Linear(fused[n + ".weight"] if (n + ".weight") in fused else store.get(p + n + ".weight"),
                                weights, opt(n + ".bias"))
        norm = lambda n: _vec(store, p + n, cfg) if (p + n) in store else None
        self.in_norm = norm("input_layernorm.weight")
        self.post_norm = norm("post_attention_layernorm.weight")
        self.pre_ff_norm = norm("pre_feedforward_layernorm.weight")  # Gemma 2 and 3
        self.post_ff_norm = norm("post_feedforward_layernorm.weight")
        self.q_norm, self.k_norm = norm("self_attn.q_norm.weight"), norm("self_attn.k_norm.weight")  # Qwen3, Gemma 3
        self.q, self.k, self.v, self.o = (lin("self_attn." + n) for n in ("q_proj", "k_proj", "v_proj", "o_proj"))
        self.gate, self.up, self.down = (lin("mlp." + n) for n in ("gate_proj", "up_proj", "down_proj"))
        self.cfg = cfg
        self.window = cfg.window(i)
        rope = cfg.rope(i)
        self.rope_dims, self.rope_mscale = rope.dims, rope.mscale
        self.rope_freqs = mx_array_f32(1.0 / rope.inv_freq)

    def arrays(self):
        out = [a for a in (self.in_norm, self.post_norm, self.pre_ff_norm, self.post_ff_norm, self.q_norm, self.k_norm)
               if a is not None]
        for lin in (self.q, self.k, self.v, self.o, self.gate, self.up, self.down):
            out += lin.arrays()
        return out

    def nbytes(self) -> int:
        return sum(a.nbytes for a in self.arrays())

    def _rope(self, x, pos: int):
        import mlx.core as mx
        if self.rope_mscale != 1.0:
            x = x * self.rope_mscale
        return mx.fast.rope(x, self.rope_dims, traditional=False, base=None, scale=1.0, offset=pos, freqs=self.rope_freqs)

    def forward(self, x, pos: int, cache: "_KV"):
        import mlx.core as mx
        cfg = self.cfg
        T = x.shape[0]
        H, KV, D = cfg.num_heads, cfg.num_kv_heads, cfg.head_dim
        h = mx.fast.rms_norm(x, self.in_norm, cfg.rms_eps)
        q = self.q(h).reshape(1, T, H, D).transpose(0, 2, 1, 3)
        k = self.k(h).reshape(1, T, KV, D).transpose(0, 2, 1, 3)
        v = self.v(h).reshape(1, T, KV, D).transpose(0, 2, 1, 3)
        if self.q_norm is not None:
            q = mx.fast.rms_norm(q, self.q_norm, cfg.rms_eps)
            k = mx.fast.rms_norm(k, self.k_norm, cfg.rms_eps)
        q, k = self._rope(q, pos), self._rope(k, pos)
        K, V = cache.append(k, v)
        S = K.shape[2]
        scale = cfg.attn_scale or D ** -0.5
        mask = None
        if self.window and S > self.window or cfg.attn_softcap:
            qpos = mx.arange(pos, pos + T)[:, None]
            kpos = mx.arange(S)[None, :]
            keep = kpos <= qpos
            if self.window:
                keep = keep & (kpos > qpos - self.window)
            mask = keep
        elif T > 1:
            mask = "causal"
        if cfg.attn_softcap:  # Gemma 2: not in the fused kernel, so by hand (in float32)
            G = H // KV
            qg = (q.astype(mx.float32) * scale).reshape(1, KV, G, T, D)
            s = qg @ K.astype(mx.float32)[:, :, None].swapaxes(-1, -2)  # (1, KV, G, T, S)
            s = mx.tanh(s / cfg.attn_softcap) * cfg.attn_softcap
            s = mx.where(mask, s, -mx.inf)
            o = (mx.softmax(s, axis=-1) @ V.astype(mx.float32)[:, :, None]).reshape(1, H, T, D).astype(x.dtype)
        else:
            o = mx.fast.scaled_dot_product_attention(q, K, V, scale=scale, mask=mask)
        out = self.o(o.transpose(0, 2, 1, 3).reshape(T, H * D))
        if self.pre_ff_norm is not None:  # Gemma 2 and 3: norms around attention output and MLP
            x = x + mx.fast.rms_norm(out, self.post_norm, cfg.rms_eps)
            h = mx.fast.rms_norm(x, self.pre_ff_norm, cfg.rms_eps)
            y = self.down(_act(self.gate(h), cfg.act) * self.up(h))
            return x + mx.fast.rms_norm(y, self.post_ff_norm, cfg.rms_eps)
        x = x + out
        h = mx.fast.rms_norm(x, self.post_norm, cfg.rms_eps)
        return x + self.down(_act(self.gate(h), cfg.act) * self.up(h))


def mx_array_f32(a):
    import mlx.core as mx
    return mx.array(np.asarray(a, np.float32))


class _KV:
    """Keys and values of one layer for one session, on the GPU: (1, kv_heads, tokens, head_dim)."""
    STEP = 256

    def __init__(self, kv_heads: int, head_dim: int):
        self.k = self.v = None
        self.length = 0
        self.shape = (kv_heads, head_dim)

    def append(self, k, v):
        import mlx.core as mx
        n = k.shape[2]
        need = self.length + n
        if self.k is None or need > self.k.shape[2]:
            cap = max(need, (self.k.shape[2] * 2) if self.k is not None else 0, self.STEP)
            cap = (cap + self.STEP - 1) // self.STEP * self.STEP
            kv_heads, d = self.shape
            nk, nv = mx.zeros((1, kv_heads, cap, d), k.dtype), mx.zeros((1, kv_heads, cap, d), v.dtype)
            if self.k is not None and self.length:
                nk[:, :, : self.length] = self.k[:, :, : self.length]
                nv[:, :, : self.length] = self.v[:, :, : self.length]
            self.k, self.v = nk, nv
        self.k[:, :, self.length:need] = k
        self.v[:, :, self.length:need] = v
        self.length = need
        return self.k[:, :, :need], self.v[:, :, :need]


class MLXStage(Stage):
    """Layers [start, end) on MLX. The methods and their numpy arguments are those of model.Stage."""

    engine = "mlx"

    def __init__(self, model_dir, start, end, max_sessions: int = 8, store=None, cfg=None, progress=None,
                 reuse: "MLXStage | None" = None, weights: str = "float32"):
        if weights not in WEIGHTS:
            raise ValueError(f"weights must be one of {WEIGHTS}, not {weights!r}")
        self.weights = weights
        self.cfg = cfg or Config.load(model_dir)
        if not (0 <= start < end <= self.cfg.num_layers):
            raise ValueError(f"layer range {start}:{end} is outside 0:{self.cfg.num_layers}")
        self.start, self.end = start, end
        self.is_first, self.is_last = start == 0, end == self.cfg.num_layers
        self.model_dir = model_dir
        if reuse is not None and (not isinstance(reuse, MLXStage) or reuse.cfg.num_layers != self.cfg.num_layers
                                  or reuse.cfg.hidden_size != self.cfg.hidden_size or reuse.weights != weights):
            reuse = None
        if store is None and model_dir is not None:
            store = WeightStore(model_dir)
        t0 = time.time()
        _run(self._load, store, progress or (lambda done, total: None), reuse)
        self.load_seconds = time.time() - t0
        self.sessions = {}
        self.max_sessions = max_sessions

    def _load(self, store, tick, reuse) -> None:
        import mlx.core as mx
        cfg, weights = self.cfg, self.weights
        total = (self.end - self.start) + 2
        tick(0, total)
        self.embed = None
        if self.is_first:
            self.embed = reuse.embed if reuse is not None and reuse.is_first else \
                _Linear(store.get("model.embed_tokens.weight"), weights)
            mx.eval(self.embed.arrays())
        tick(1, total)
        self.layers = []
        for i in range(self.start, self.end):
            if reuse is not None and reuse.start <= i < reuse.end:
                layer = reuse.layers[i - reuse.start]
            else:
                layer = _Layer(store, cfg, i, weights)
                mx.eval(layer.arrays())
            self.layers.append(layer)
            tick(1 + len(self.layers), total)
        self.final_norm = self.head = None
        if self.is_last:
            if reuse is not None and reuse.is_last:
                self.final_norm, self.head = reuse.final_norm, reuse.head
            else:
                self.final_norm = _vec(store, "model.norm.weight", cfg)
                if "lm_head.weight" in store and not cfg.tie_embeddings:
                    self.head = _Linear(store.get("lm_head.weight"), weights)
                elif self.embed is not None:
                    self.head = self.embed  # tied: the same matrix serves both
                else:
                    self.head = _Linear(store.get("model.embed_tokens.weight"), weights)
                mx.eval([self.final_norm] + self.head.arrays())
        tick(total, total)

    # ---- info ---------------------------------------------------------------
    def nbytes(self) -> int:
        n = sum(layer.nbytes() for layer in self.layers)
        seen = set()
        for a in (self.embed, self.head):
            if a is not None and id(a) not in seen:
                seen.add(id(a))
                n += a.nbytes
        if self.final_norm is not None:
            n += self.final_norm.nbytes
        return n

    def info(self) -> dict:
        d = super().info()
        d["engine"] = "mlx"
        return d

    # ---- sessions -------------------------------------------------------------
    def _cache(self, session: str, pos: int) -> list:
        caches = self.sessions.get(session)
        if caches is None:
            if len(self.sessions) >= self.max_sessions:
                self.sessions.pop(next(iter(self.sessions)))
            caches = [_KV(self.cfg.num_kv_heads, self.cfg.head_dim) for _ in self.layers]
            self.sessions[session] = caches
        if any(c is None for c in caches):
            raise RuntimeError(f"session {session}: the keys and values of a moved layer did not arrive")
        length = caches[0].length
        if pos > length:
            raise ValueError(f"session {session}: position {pos} is after the cache end {length}")
        if pos < length:
            for c in caches:
                c.length = pos
        return caches

    def export_kv(self, session: str, start: int, end: int, length: int | None = None) -> np.ndarray:
        if not (self.start <= start < end <= self.end):
            raise ValueError(f"layers {start}:{end} are not on this device ({self.start}:{self.end})")
        caches = self.sessions.get(session)
        if not caches or any(c is None for c in caches):
            raise KeyError(f"no cache for session {session}")
        n = caches[0].length if length is None else min(int(length), caches[0].length)

        def run():
            import mlx.core as mx
            out = np.zeros((end - start, 2, self.cfg.num_kv_heads, n, self.cfg.head_dim), np.float32)
            for j, i in enumerate(range(start, end)):
                c = caches[i - self.start]
                if n:
                    out[j, 0] = np.array(c.k[0, :, :n].astype(mx.float32))
                    out[j, 1] = np.array(c.v[0, :, :n].astype(mx.float32))
            return out
        return _run(run)

    def import_kv(self, session: str, start: int, kv: np.ndarray) -> None:
        end = start + kv.shape[0]
        if not (self.start <= start < end <= self.end):
            raise ValueError(f"layers {start}:{end} are not on this device ({self.start}:{self.end})")
        caches = self.sessions.setdefault(session, [None] * len(self.layers))
        n = kv.shape[3]

        def run():
            import mlx.core as mx
            for j, i in enumerate(range(start, end)):
                c = _KV(self.cfg.num_kv_heads, self.cfg.head_dim)
                c.append(mx.array(kv[j, 0][None]).astype(mx.bfloat16), mx.array(kv[j, 1][None]).astype(mx.bfloat16))
                mx.eval(c.k, c.v)
                caches[i - self.start] = c
        _run(run)
        known = [c.length for c in caches if c is not None]
        if len(set(known)) > 1:
            raise ValueError(f"session {session}: the moved keys and values have {n} tokens, the others {known}")

    # ---- compute ----------------------------------------------------------------
    def forward(self, session: str, pos: int, x: np.ndarray, all_logits: bool = False) -> np.ndarray:
        caches = self._cache(session, pos)
        return _run(self._forward, caches, pos, x, all_logits)

    def _forward(self, caches, pos, x, all_logits):
        import mlx.core as mx
        if self.is_first:
            h = self.embed.rows(mx.array(np.asarray(x, dtype=np.int64).astype(np.int32)))
            if self.cfg.embed_scale != 1.0:
                h = h * self.cfg.embed_scale
        else:
            h = mx.array(np.asarray(x, np.float32)).astype(mx.bfloat16)
        for layer, cache in zip(self.layers, caches):
            h = layer.forward(h, pos, cache)
        if self.is_last:
            if not all_logits:
                h = h[-1:]
            h = self.head(mx.fast.rms_norm(h, self.final_norm, self.cfg.rms_eps))
        out = h.astype(mx.float32)
        if self.is_last and self.cfg.final_softcap:
            out = mx.tanh(out / self.cfg.final_softcap) * self.cfg.final_softcap
        mx.eval(out, *[a for c in caches for a in (c.k, c.v)])
        return np.array(out)
