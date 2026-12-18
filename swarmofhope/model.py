"""A sub-network: one slice of the layers of a decoder-only LLM.

Supports decoder-only models of these families (see FAMILIES): Llama (also Llama 3 rope scaling,
SmolLM), Mistral, Qwen2 (a bias on q, k and v), Qwen3 (a norm on q and k), Gemma, Gemma 2 and
Gemma 3 (text) (norms around the MLP, GELU, soft caps, sliding-window layers) and Phi-3 (fused
qkv and gate/up matrices, partial and "longrope" rotary positions). All of them are RMSNorm,
rotary positions, grouped query attention and a gated MLP; the differences are in Config.
Only numpy is needed, so a node can run on a laptop or on a phone.

A Stage holds layers [start, end). The first stage also holds the token
embedding. The last stage also holds the final norm and the output head.
Each stage keeps its own KV cache for each session.

A stage keeps its weights as float32, or as int8 (see QLinear), which needs about a
quarter of the memory and computes more slowly.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass

import numpy as np

from .weights import WeightStore


# model_type in config.json -> the family name shown to people
FAMILIES = {
    "llama": "Llama", "mistral": "Mistral", "qwen2": "Qwen2", "qwen3": "Qwen3", "gemma": "Gemma",
    "gemma2": "Gemma 2", "gemma3_text": "Gemma 3", "phi3": "Phi-3",
}


@dataclass
class Rope:
    """Rotary positions of one kind of layer: the frequencies of the first `dims` numbers of a head."""
    inv_freq: np.ndarray  # (dims // 2,) float64
    dims: int
    mscale: float = 1.0   # cos and sin are multiplied by this ("longrope")


def _rope(c: dict, p: dict, head_dim: int) -> Rope:
    """One Rope from a rope parameter dict p (rope_type, rope_theta, factor, ...) of config c."""
    kind = p.get("rope_type", p.get("type")) or "default"
    theta = float(p.get("rope_theta", c.get("rope_theta", 10000.0)))
    partial = float(p.get("partial_rotary_factor", c.get("partial_rotary_factor", 1.0)) or 1.0)
    dims = int(head_dim * partial)
    inv = 1.0 / (theta ** (np.arange(0, dims, 2, dtype=np.float64) / dims))
    mscale = 1.0
    if kind == "linear":
        inv = inv / float(p["factor"])
    elif kind == "llama3":
        factor, low, high = float(p["factor"]), float(p["low_freq_factor"]), float(p["high_freq_factor"])
        old = float(p["original_max_position_embeddings"])
        wavelen = 2 * np.pi / inv
        scaled = np.where(wavelen > old / low, inv / factor, inv)
        smooth = (old / wavelen - low) / (high - low)
        smoothed = (1 - smooth) * scaled / factor + smooth * scaled
        medium = (wavelen >= old / high) & (wavelen <= old / low)
        inv = np.where(medium, smoothed, scaled)
    elif kind in ("longrope", "su"):
        # Phi-3.5 / Phi-4-mini. The "short" factors serve contexts up to original_max_position_embeddings;
        # this engine keeps to them (the "long" ones apply only past that length).
        old = float(p.get("original_max_position_embeddings") or c.get("original_max_position_embeddings")
                    or c.get("max_position_embeddings"))
        if c.get("original_max_position_embeddings"):
            factor = c.get("max_position_embeddings", old) / old
        else:
            factor = float(p.get("factor") or 1.0)
        inv = inv / np.asarray(p["short_factor"], np.float64)
        mscale = p.get("attention_factor") or (1.0 if factor <= 1 else float(np.sqrt(1 + np.log(factor) / np.log(old))))
    elif kind != "default":
        raise NotImplementedError(f"rope type {kind!r} is not supported yet")
    return Rope(inv, dims, float(mscale))


@dataclass
class Config:
    hidden_size: int
    num_layers: int
    num_heads: int
    num_kv_heads: int
    head_dim: int
    intermediate_size: int
    vocab_size: int
    rms_eps: float
    rope_theta: float
    tie_embeddings: bool
    eos_ids: tuple[int, ...]
    model_type: str
    # How the families differ (the defaults are Llama's)
    act: str = "silu"                 # the MLP gate: "silu" or "gelu_tanh" (Gemma)
    norm_offset: float = 0.0          # Gemma norms multiply by (1 + weight)
    embed_scale: float = 1.0          # Gemma multiplies the embedding by sqrt(hidden_size)
    attn_scale: float = 0.0           # scores are q.k * attn_scale (0: 1 / sqrt(head_dim))
    attn_softcap: float = 0.0         # Gemma 2: scores = cap * tanh(scores / cap)
    final_softcap: float = 0.0        # Gemma 2: the same on the logits
    sliding_window: int = 0           # a "sliding" layer looks at the last sliding_window tokens only
    layer_types: tuple = ()           # "full" or "sliding" for each layer (empty: all "full")
    ropes: dict = None                # "full"/"sliding" -> Rope

    def layer_type(self, i: int) -> str:
        return self.layer_types[i] if self.layer_types else "full"

    def window(self, i: int) -> int:
        """How many of the latest tokens layer i looks at (0: all)."""
        return self.sliding_window if self.layer_type(i) == "sliding" else 0

    def rope(self, i: int) -> Rope:
        return self.ropes[self.layer_type(i)]

    @classmethod
    def load(cls, model_dir: str) -> "Config":
        with open(os.path.join(model_dir, "config.json")) as f:
            c = json.load(f)
        gen = None
        gen_path = os.path.join(model_dir, "generation_config.json")
        if os.path.exists(gen_path):
            with open(gen_path) as f:
                gen = json.load(f)
        return cls.from_dict(c, gen)

    @classmethod
    def from_dict(cls, c: dict, gen: dict | None = None) -> "Config":
        """Build from the parsed config.json (and generation_config.json, if any)."""
        heads = c["num_attention_heads"]
        eos = c.get("eos_token_id")
        if gen:
            eos = gen.get("eos_token_id", eos)
        if eos is None:
            eos_ids: tuple[int, ...] = ()
        elif isinstance(eos, list):
            eos_ids = tuple(eos)
        else:
            eos_ids = (eos,)
        mt = c.get("model_type", "llama")
        if mt not in FAMILIES:
            raise NotImplementedError(f"model type {mt!r} is not supported (only {', '.join(FAMILIES)})")
        head_dim = c.get("head_dim") or c["hidden_size"] // heads
        n = c["num_hidden_layers"]
        gemma = mt.startswith("gemma")

        # Sliding-window layers: Mistral (all layers, when sliding_window is set), Gemma 2 (every other
        # layer), Gemma 3 (5 of each 6). Newer configs list them in "layer_types".
        window = int(c.get("sliding_window") or 0)
        if mt in ("qwen2", "qwen3") and not c.get("use_sliding_window"):
            window = 0
        types = c.get("layer_types")
        if types:
            types = tuple("sliding" if t == "sliding_attention" else "full" for t in types)
        elif mt == "gemma2":
            types = tuple("sliding" if i % 2 == 0 else "full" for i in range(n))
        elif mt == "gemma3_text":
            pattern = int(c.get("sliding_window_pattern") or 6)
            types = tuple("full" if (i + 1) % pattern == 0 else "sliding" for i in range(n))
        elif window:
            types = ("sliding",) * n
        else:
            types = ()
        if not window:
            types = ()

        # Rotary positions. Older configs keep rope_theta at the top level and the scaling in
        # "rope_scaling"; Transformers 5 writes "rope_parameters", for Gemma 3 one for each layer type.
        rp = c.get("rope_parameters") or c.get("rope_scaling") or {}
        if "full_attention" in rp or "sliding_attention" in rp:
            full_p = rp.get("full_attention") or {}
            local_p = rp.get("sliding_attention") or full_p
        else:
            full_p = rp
            local_p = {"rope_type": "default", "rope_theta": c["rope_local_base_freq"]} if c.get("rope_local_base_freq") else rp
        full_rope = _rope(c, full_p, head_dim)
        ropes = {"full": full_rope, "sliding": full_rope if local_p is full_p else _rope(c, local_p, head_dim)}

        scalar = c.get("query_pre_attn_scalar")
        act = c.get("hidden_activation") or c.get("hidden_act") or "silu"
        if act.startswith("gelu"):
            act = "gelu_tanh"
        elif act not in ("silu", "swish"):
            raise NotImplementedError(f"activation {act!r} is not supported yet")
        return cls(
            hidden_size=c["hidden_size"],
            num_layers=n,
            num_heads=heads,
            num_kv_heads=c.get("num_key_value_heads", heads),
            head_dim=head_dim,
            intermediate_size=c["intermediate_size"],
            vocab_size=c["vocab_size"],
            rms_eps=c.get("rms_norm_eps", 1e-6),
            rope_theta=float(full_p.get("rope_theta", c.get("rope_theta", 10000.0))),
            tie_embeddings=c.get("tie_word_embeddings", gemma),
            eos_ids=eos_ids,
            model_type=mt,
            act="gelu_tanh" if act == "gelu_tanh" else "silu",
            norm_offset=1.0 if gemma else 0.0,
            embed_scale=float(np.float32(c["hidden_size"] ** 0.5)) if gemma else 1.0,
            attn_scale=float(scalar) ** -0.5 if scalar else 0.0,
            attn_softcap=float(c.get("attn_logit_softcapping") or 0.0),
            final_softcap=float(c.get("final_logit_softcapping") or 0.0),
            sliding_window=window,
            layer_types=types,
            ropes=ropes,
        )


def rms_norm(x: np.ndarray, w: np.ndarray, eps: float) -> np.ndarray:
    var = np.mean(x * x, axis=-1, keepdims=True)
    return (x / np.sqrt(var + eps)) * w


def silu(x: np.ndarray) -> np.ndarray:
    return x / (1.0 + np.exp(-x))


def gelu_tanh(x: np.ndarray) -> np.ndarray:
    return np.float32(0.5) * x * (1 + np.tanh(np.float32(0.7978845608028654) * (x + np.float32(0.044715) * x * x * x)))


ACTS = {"silu": silu, "gelu_tanh": gelu_tanh}


def softcap(x: np.ndarray, cap: float) -> np.ndarray:
    return np.tanh(x / np.float32(cap)) * np.float32(cap) if cap else x


def split_fused(store, p: str, cfg: "Config") -> dict:
    """Phi-3 keeps q, k and v in one matrix (qkv_proj), and gate and up in one (gate_up_proj).

    Returns the separate matrices, named as in the other families, for the layer with prefix p.
    """
    out = {}
    if (p + "self_attn.qkv_proj.weight") in store:
        w = store.get(p + "self_attn.qkv_proj.weight")
        q, kv = cfg.num_heads * cfg.head_dim, cfg.num_kv_heads * cfg.head_dim
        out["self_attn.q_proj.weight"], out["self_attn.k_proj.weight"], out["self_attn.v_proj.weight"] = \
            w[:q], w[q:q + kv], w[q + kv:q + 2 * kv]
    if (p + "mlp.gate_up_proj.weight") in store:
        w = store.get(p + "mlp.gate_up_proj.weight")
        out["mlp.gate_proj.weight"], out["mlp.up_proj.weight"] = w[: w.shape[0] // 2], w[w.shape[0] // 2:]
    return out


def norm_weight(store, name: str, cfg: "Config") -> np.ndarray:
    """A norm weight as it multiplies: Gemma keeps (weight - 1) in the file."""
    w = np.asarray(store.get(name), np.float32)
    return w + np.float32(cfg.norm_offset) if cfg.norm_offset else w


def softmax(x: np.ndarray, axis: int = -1) -> np.ndarray:
    x = x - np.max(x, axis=axis, keepdims=True)
    e = np.exp(x)
    return e / np.sum(e, axis=axis, keepdims=True)


WEIGHTS = ("float32", "int8")  # how a stage keeps its weight matrices in memory


class QLinear:
    """A weight matrix kept as int8, with one float32 scale for each output row.

    It needs about a quarter of the memory of float32. `x @ w` works as with the float32
    (in, out) matrix: the int8 rows are turned back into float32 only for the product, a
    block at a time. `w[ids]` gives float32 rows, for the token embedding.
    """

    __array_ufunc__ = None  # so that `ndarray @ QLinear` calls __rmatmul__
    BLOCK = 1 << 24  # most elements turned back into float32 at once (64 MB)

    def __init__(self, w: np.ndarray):
        """w: (out, in), as a Hugging Face file keeps a linear weight (or (vocab, hidden) for an embedding)."""
        w = np.asarray(w, np.float32)
        scale = np.abs(w).max(axis=1) / np.float32(127)
        scale[scale == 0] = 1
        self.q = np.clip(np.rint(w / scale[:, None]), -127, 127).astype(np.int8)
        self.scale = scale.astype(np.float32)

    @property
    def nbytes(self) -> int:
        return self.q.nbytes + self.scale.nbytes

    def __rmatmul__(self, x: np.ndarray) -> np.ndarray:
        rows_out, cols = self.q.shape
        step = max(1, self.BLOCK // cols)
        if step >= rows_out:
            y = x @ self.q.astype(np.float32).T
        else:  # a big matrix (the output head): turn back a block of rows at a time
            y = np.empty(x.shape[:-1] + (rows_out,), np.float32)
            for r in range(0, rows_out, step):
                y[..., r : r + step] = x @ self.q[r : r + step].astype(np.float32).T
        y *= self.scale
        return y

    def __getitem__(self, ids) -> np.ndarray:
        return self.q[ids].astype(np.float32) * self.scale[ids][..., None]


def _matrix(w: np.ndarray, weights: str):
    """A linear weight (out, in) as this stage keeps it: float32 (in, out), or QLinear."""
    return QLinear(w) if weights == "int8" else np.ascontiguousarray(w.T)


class KVCache:
    """Keys and values for one layer, grown in place."""

    def __init__(self, kv_heads: int, head_dim: int, capacity: int = 256):
        self.k = np.empty((kv_heads, capacity, head_dim), np.float32)
        self.v = np.empty((kv_heads, capacity, head_dim), np.float32)
        self.length = 0

    def append(self, k: np.ndarray, v: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        n = k.shape[1]
        need = self.length + n
        if need > self.k.shape[1]:
            cap = max(need, 2 * self.k.shape[1])
            for attr in ("k", "v"):
                old = getattr(self, attr)
                new = np.empty((old.shape[0], cap, old.shape[2]), np.float32)
                new[:, : self.length] = old[:, : self.length]
                setattr(self, attr, new)
        self.k[:, self.length : need] = k
        self.v[:, self.length : need] = v
        self.length = need
        return self.k[:, :need], self.v[:, :need]


class Layer:
    def __init__(self, store: WeightStore, cfg: Config, i: int, weights: str = "float32"):
        p = f"model.layers.{i}."
        fused = split_fused(store, p, cfg)
        get = lambda n: fused[n] if n in fused else store.get(p + n)
        t = lambda n: _matrix(get(n), weights)  # used as (in, out)
        opt = lambda n: store.get(p + n) if (p + n) in store else None
        norm = lambda n: norm_weight(store, p + n, cfg) if (p + n) in store else None
        self.in_norm = norm("input_layernorm.weight")
        self.post_norm = norm("post_attention_layernorm.weight")
        # Gemma 2 and 3: post_norm is on the attention output, and these two go around the MLP
        self.pre_ff_norm = norm("pre_feedforward_layernorm.weight")
        self.post_ff_norm = norm("post_feedforward_layernorm.weight")
        self.q_norm, self.k_norm = norm("self_attn.q_norm.weight"), norm("self_attn.k_norm.weight")  # Qwen3, Gemma 3
        self.wq, self.wk, self.wv = t("self_attn.q_proj.weight"), t("self_attn.k_proj.weight"), t("self_attn.v_proj.weight")
        self.bq, self.bk, self.bv = opt("self_attn.q_proj.bias"), opt("self_attn.k_proj.bias"), opt("self_attn.v_proj.bias")
        self.wo = t("self_attn.o_proj.weight")
        self.bo = opt("self_attn.o_proj.bias")
        self.w_gate, self.w_up, self.w_down = t("mlp.gate_proj.weight"), t("mlp.up_proj.weight"), t("mlp.down_proj.weight")
        self.cfg = cfg
        self.window = cfg.window(i)
        self.rope = cfg.rope(i)

    def nbytes(self) -> int:
        return sum(v.nbytes for v in vars(self).values() if isinstance(v, (np.ndarray, QLinear)))

    def forward(self, x: np.ndarray, tables: "RopeTables", cache: KVCache) -> np.ndarray:
        """tables: cos and sin for the positions of x."""
        cfg = self.cfg
        T = x.shape[0]
        H, KV, D = cfg.num_heads, cfg.num_kv_heads, cfg.head_dim

        h = rms_norm(x, self.in_norm, cfg.rms_eps)
        q = h @ self.wq
        k = h @ self.wk
        v = h @ self.wv
        if self.bq is not None:
            q += self.bq
            k += self.bk
            v += self.bv
        q = q.reshape(T, H, D).transpose(1, 0, 2)  # (H, T, D)
        k = k.reshape(T, KV, D).transpose(1, 0, 2)
        v = v.reshape(T, KV, D).transpose(1, 0, 2)
        if self.q_norm is not None:
            q = rms_norm(q, self.q_norm, cfg.rms_eps)
            k = rms_norm(k, self.k_norm, cfg.rms_eps)
        cos, sin = tables.get(self.rope)
        q = apply_rope(q, cos, sin)
        k = apply_rope(k, cos, sin)

        past = cache.length
        K, V = cache.append(k, v)  # (KV, S, D)
        S = K.shape[1]
        group = H // KV
        qg = q.reshape(KV, group, T, D)
        scale = cfg.attn_scale or 1.0 / D**0.5
        scores = np.einsum("kgtd,ksd->kgts", qg, K) * np.float32(scale)  # keep float32
        scores = softcap(scores, cfg.attn_softcap)
        qpos = past + np.arange(T)
        mask = None
        if T > 1:
            # causal mask: query t (at position past + t) sees keys 0 .. past + t
            mask = np.arange(S)[None, :] > qpos[:, None]
        if self.window and S > self.window:
            # a sliding layer sees only the last `window` positions (itself included)
            old = np.arange(S)[None, :] <= (qpos[:, None] - self.window)
            mask = old if mask is None else (mask | old)
        if mask is not None:
            scores = np.where(mask, -np.inf, scores)
        attn = softmax(scores, axis=-1)
        out = np.einsum("kgts,ksd->kgtd", attn, V).reshape(H, T, D)
        out = out.transpose(1, 0, 2).reshape(T, H * D) @ self.wo
        if self.bo is not None:
            out += self.bo

        act = ACTS[cfg.act]
        if self.pre_ff_norm is not None:  # Gemma 2 and 3
            x = x + rms_norm(out, self.post_norm, cfg.rms_eps)
            h = rms_norm(x, self.pre_ff_norm, cfg.rms_eps)
            y = (act(h @ self.w_gate) * (h @ self.w_up)) @ self.w_down
            return x + rms_norm(y, self.post_ff_norm, cfg.rms_eps)
        x = x + out
        h = rms_norm(x, self.post_norm, cfg.rms_eps)
        x = x + (act(h @ self.w_gate) * (h @ self.w_up)) @ self.w_down
        return x


class RopeTables:
    """cos and sin at some positions, computed once for each Rope (each kind of layer) that asks."""

    def __init__(self, positions: np.ndarray):
        self.positions = positions.astype(np.float64)
        self._done: dict = {}

    def get(self, r: Rope) -> tuple[np.ndarray, np.ndarray]:
        key = (r.inv_freq.tobytes(), r.mscale)
        if key not in self._done:
            freqs = np.outer(self.positions, r.inv_freq)
            emb = np.concatenate([freqs, freqs], axis=-1)
            self._done[key] = ((np.cos(emb) * r.mscale).astype(np.float32), (np.sin(emb) * r.mscale).astype(np.float32))
        return self._done[key]


def rope_tables(cfg: Config, positions: np.ndarray) -> RopeTables:
    return RopeTables(positions)


def apply_rope(x: np.ndarray, cos: np.ndarray, sin: np.ndarray) -> np.ndarray:
    """Rotate the first cos.shape[-1] numbers of each head (all of them, but for partial rotary)."""
    dims = cos.shape[-1]
    if dims < x.shape[-1]:
        return np.concatenate([apply_rope(x[..., :dims], cos, sin), x[..., dims:]], axis=-1)
    half = dims // 2
    rotated = np.concatenate([-x[..., half:], x[..., :half]], axis=-1)
    return x * cos + rotated * sin


class Stage:
    """Layers [start, end) of one model, plus embedding and/or head if it owns them."""

    def __init__(self, model_dir: str | None, start: int, end: int, max_sessions: int = 8,
                 store=None, cfg: "Config | None" = None, progress=None, reuse: "Stage | None" = None,
                 weights: str = "float32"):
        """Load from a local model folder, or from any store with get()/__contains__ (see weights.py).

        progress(done, total) is called after each tensor group loads, for a progress bar.
        reuse: a Stage of the same model that is already in memory. Its layers (and embedding
        and head) that this stage also needs are shared, not loaded again. A live re-split uses
        this, so that a device that keeps most of its layers needs little more memory.
        weights: "float32" (exact) or "int8" (about a quarter of the memory, see QLinear).
        """
        if weights not in WEIGHTS:
            raise ValueError(f"weights must be one of {WEIGHTS}, not {weights!r}")
        self.weights = weights
        self.cfg = cfg or Config.load(model_dir)
        if not (0 <= start < end <= self.cfg.num_layers):
            raise ValueError(f"layer range {start}:{end} is outside 0:{self.cfg.num_layers}")
        self.start, self.end = start, end
        self.is_first = start == 0
        self.is_last = end == self.cfg.num_layers
        self.model_dir = model_dir
        if reuse is not None and (reuse.cfg.num_layers != self.cfg.num_layers
                                  or reuse.cfg.hidden_size != self.cfg.hidden_size
                                  or getattr(reuse, "weights", "float32") != weights):
            reuse = None
        if store is None and model_dir is not None:
            store = WeightStore(model_dir)
        t0 = time.time()
        total = (end - start) + 2
        tick = progress or (lambda done, total: None)
        tick(0, total)
        self.embed = None
        if self.is_first:
            if reuse is not None and reuse.is_first:
                self.embed = reuse.embed
            else:
                w = store.get("model.embed_tokens.weight")
                self.embed = QLinear(w) if weights == "int8" else w
        tick(1, total)
        self.layers = []
        for i in range(start, end):
            if reuse is not None and reuse.start <= i < reuse.end:
                self.layers.append(reuse.layers[i - reuse.start])
            else:
                self.layers.append(Layer(store, self.cfg, i, weights))
            tick(1 + len(self.layers), total)
        self.final_norm = self.head = None
        if self.is_last:
            if reuse is not None and reuse.is_last:
                self.final_norm, self.head = reuse.final_norm, reuse.head
            else:
                self.final_norm = norm_weight(store, "model.norm.weight", self.cfg)
                if "lm_head.weight" in store and not self.cfg.tie_embeddings:
                    self.head = _matrix(store.get("lm_head.weight"), weights)
                elif isinstance(self.embed, QLinear):
                    self.head = self.embed  # the same int8 matrix serves both
                else:
                    w = self.embed if self.embed is not None else store.get("model.embed_tokens.weight")
                    self.head = _matrix(w, weights)  # used as (hidden, vocab)
        tick(total, total)
        self.load_seconds = time.time() - t0
        self.sessions: dict[str, list] = {}  # session -> one KVCache per layer (None: not imported yet)
        self.max_sessions = max_sessions

    # ---- info -------------------------------------------------------------
    def nbytes(self) -> int:
        n = sum(layer.nbytes() for layer in self.layers)
        seen = set()
        for a in (self.embed, self.final_norm, self.head):
            if a is not None and id(a) not in seen:
                seen.add(id(a))
                n += a.nbytes
        return n

    def info(self) -> dict:
        return {
            "start": self.start,
            "end": self.end,
            "num_layers": self.cfg.num_layers,
            "hidden_size": self.cfg.hidden_size,
            "vocab_size": self.cfg.vocab_size,
            "is_first": self.is_first,
            "is_last": self.is_last,
            "eos_ids": list(self.cfg.eos_ids),
            "model_type": self.cfg.model_type,
            "weights_mb": round(self.nbytes() / 2**20, 1),
            "weights": self.weights,
            "load_seconds": round(self.load_seconds, 2),
        }

    # ---- sessions ---------------------------------------------------------
    def _cache(self, session: str, pos: int) -> list[KVCache]:
        caches = self.sessions.get(session)
        if caches is None:
            if len(self.sessions) >= self.max_sessions:
                self.sessions.pop(next(iter(self.sessions)))  # drop the oldest session
            caches = [KVCache(self.cfg.num_kv_heads, self.cfg.head_dim) for _ in self.layers]
            self.sessions[session] = caches
        if any(c is None for c in caches):
            raise RuntimeError(f"session {session}: the keys and values of a moved layer did not arrive")
        length = caches[0].length
        if pos > length:
            raise ValueError(f"session {session}: position {pos} is after the cache end {length}")
        if pos < length:  # roll back, for example to regenerate from an earlier point
            for c in caches:
                c.length = pos
        return caches

    def reset(self, session: str) -> None:
        self.sessions.pop(session, None)

    def length(self, session: str) -> int:
        caches = self.sessions.get(session)
        return caches[0].length if caches and caches[0] is not None else 0

    # ---- moving layers between devices --------------------------------------
    def adopt(self, old: "Stage", session: str | None) -> None:
        """Take the KV cache of one session from the stage that this stage replaces.

        Layers that both stages hold keep their cache. Layers that are new here get None,
        until import_kv() puts the keys and values that the old owner sent.
        """
        self.sessions = {}
        if not session or session not in old.sessions:
            return
        caches = old.sessions[session]
        self.sessions[session] = [caches[i - old.start] if old.start <= i < old.end else None
                                  for i in range(self.start, self.end)]

    def export_kv(self, session: str, start: int, end: int, length: int | None = None) -> np.ndarray:
        """Keys and values of layers [start, end) for one session: (layers, 2, kv_heads, tokens, head_dim).

        length: send only the first length tokens (the rest are guesses that the swarm did not keep).
        """
        if not (self.start <= start < end <= self.end):
            raise ValueError(f"layers {start}:{end} are not on this device ({self.start}:{self.end})")
        caches = self.sessions.get(session)
        if not caches or any(c is None for c in caches):
            raise KeyError(f"no cache for session {session}")
        n = caches[0].length if length is None else min(int(length), caches[0].length)
        out = np.empty((end - start, 2, self.cfg.num_kv_heads, n, self.cfg.head_dim), np.float32)
        for j, i in enumerate(range(start, end)):
            c = caches[i - self.start]
            out[j, 0], out[j, 1] = c.k[:, :n], c.v[:, :n]
        return out

    def import_kv(self, session: str, start: int, kv: np.ndarray) -> None:
        """Put keys and values that another device sent (see export_kv) into the cache of new layers."""
        end = start + kv.shape[0]
        if not (self.start <= start < end <= self.end):
            raise ValueError(f"layers {start}:{end} are not on this device ({self.start}:{self.end})")
        caches = self.sessions.setdefault(session, [None] * len(self.layers))
        n = kv.shape[3]
        for j, i in enumerate(range(start, end)):
            c = KVCache(self.cfg.num_kv_heads, self.cfg.head_dim, capacity=max(256, 2 * n))
            c.append(kv[j, 0], kv[j, 1])
            caches[i - self.start] = c
        known = [c.length for c in caches if c is not None]
        if len(set(known)) > 1:
            raise ValueError(f"session {session}: the moved keys and values have {n} tokens, the others {known}")

    # ---- compute ----------------------------------------------------------
    def forward(self, session: str, pos: int, x: np.ndarray, all_logits: bool = False) -> np.ndarray:
        """x is token ids (T,) on the first stage, otherwise hidden states (T, hidden).

        Returns hidden states (T, hidden). The last stage returns logits:
        (1, vocab) for the last position only, or (T, vocab) with all_logits.
        """
        caches = self._cache(session, pos)
        if self.is_first:
            x = self.embed[np.asarray(x, dtype=np.int64)]
            if self.cfg.embed_scale != 1.0:
                x = x * np.float32(self.cfg.embed_scale)
        x = np.asarray(x, dtype=np.float32)
        T = x.shape[0]
        tables = rope_tables(self.cfg, np.arange(pos, pos + T))
        for layer, cache in zip(self.layers, caches):
            x = layer.forward(x, tables, cache)
        if self.is_last:
            if not all_logits:
                x = x[-1:]
            x = softcap(rms_norm(x, self.final_norm, self.cfg.rms_eps) @ self.head, self.cfg.final_softcap)
        return x
