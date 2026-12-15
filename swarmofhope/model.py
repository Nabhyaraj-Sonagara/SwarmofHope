"""A sub-network: one slice of the layers of a decoder-only LLM.

Supports the Llama and Qwen2 family (RMSNorm, rotary positions, grouped
query attention, SwiGLU MLP). Qwen2.5 models add a bias to q, k and v.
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
        # older configs keep rope_theta at the top level; Transformers 5 writes "rope_parameters"
        rope = c.get("rope_parameters") or c.get("rope_scaling") or {}
        rope_type = rope.get("rope_type", rope.get("type"))
        if rope_type not in (None, "default"):
            raise NotImplementedError(f"rope type {rope_type!r} is not supported yet")
        rope_theta = rope.get("rope_theta", c.get("rope_theta", 10000.0))
        return cls(
            hidden_size=c["hidden_size"],
            num_layers=c["num_hidden_layers"],
            num_heads=heads,
            num_kv_heads=c.get("num_key_value_heads", heads),
            head_dim=c.get("head_dim") or c["hidden_size"] // heads,
            intermediate_size=c["intermediate_size"],
            vocab_size=c["vocab_size"],
            rms_eps=c.get("rms_norm_eps", 1e-6),
            rope_theta=rope_theta,
            tie_embeddings=c.get("tie_word_embeddings", False),
            eos_ids=eos_ids,
            model_type=c.get("model_type", "llama"),
        )


def rms_norm(x: np.ndarray, w: np.ndarray, eps: float) -> np.ndarray:
    var = np.mean(x * x, axis=-1, keepdims=True)
    return (x / np.sqrt(var + eps)) * w


def silu(x: np.ndarray) -> np.ndarray:
    return x / (1.0 + np.exp(-x))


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
        t = lambda n: _matrix(store.get(p + n), weights)  # used as (in, out)
        opt = lambda n: store.get(p + n) if (p + n) in store else None
        self.in_norm = store.get(p + "input_layernorm.weight")
        self.post_norm = store.get(p + "post_attention_layernorm.weight")
        self.wq, self.wk, self.wv = t("self_attn.q_proj.weight"), t("self_attn.k_proj.weight"), t("self_attn.v_proj.weight")
        self.bq, self.bk, self.bv = opt("self_attn.q_proj.bias"), opt("self_attn.k_proj.bias"), opt("self_attn.v_proj.bias")
        self.wo = t("self_attn.o_proj.weight")
        self.bo = opt("self_attn.o_proj.bias")
        self.w_gate, self.w_up, self.w_down = t("mlp.gate_proj.weight"), t("mlp.up_proj.weight"), t("mlp.down_proj.weight")
        self.cfg = cfg

    def nbytes(self) -> int:
        return sum(v.nbytes for v in vars(self).values() if isinstance(v, (np.ndarray, QLinear)))

    def forward(self, x: np.ndarray, cos: np.ndarray, sin: np.ndarray, cache: KVCache) -> np.ndarray:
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
        q = apply_rope(q, cos, sin)
        k = apply_rope(k, cos, sin)

        past = cache.length
        K, V = cache.append(k, v)  # (KV, S, D)
        S = K.shape[1]
        group = H // KV
        qg = q.reshape(KV, group, T, D)
        scores = np.einsum("kgtd,ksd->kgts", qg, K) * np.float32(1.0 / D**0.5)  # keep float32
        if T > 1:
            # causal mask: query t (at position past + t) sees keys 0 .. past + t
            mask = np.arange(S)[None, :] > (past + np.arange(T))[:, None]
            scores = np.where(mask, -np.inf, scores)
        attn = softmax(scores, axis=-1)
        out = np.einsum("kgts,ksd->kgtd", attn, V).reshape(H, T, D)
        out = out.transpose(1, 0, 2).reshape(T, H * D) @ self.wo
        if self.bo is not None:
            out += self.bo
        x = x + out

        h = rms_norm(x, self.post_norm, cfg.rms_eps)
        x = x + (silu(h @ self.w_gate) * (h @ self.w_up)) @ self.w_down
        return x


def rope_tables(cfg: Config, positions: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    D = cfg.head_dim
    inv_freq = 1.0 / (cfg.rope_theta ** (np.arange(0, D, 2, dtype=np.float64) / D))
    freqs = np.outer(positions.astype(np.float64), inv_freq)
    emb = np.concatenate([freqs, freqs], axis=-1)
    return np.cos(emb).astype(np.float32), np.sin(emb).astype(np.float32)


def apply_rope(x: np.ndarray, cos: np.ndarray, sin: np.ndarray) -> np.ndarray:
    half = x.shape[-1] // 2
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
                self.final_norm = store.get("model.norm.weight")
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
        x = np.asarray(x, dtype=np.float32)
        T = x.shape[0]
        cos, sin = rope_tables(self.cfg, np.arange(pos, pos + T))
        for layer, cache in zip(self.layers, caches):
            x = layer.forward(x, cos, sin, cache)
        if self.is_last:
            if not all_logits:
                x = x[-1:]
            x = rms_norm(x, self.final_norm, self.cfg.rms_eps) @ self.head
        return x
