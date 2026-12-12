"""Speculative decoding for the swarm: guess several tokens cheaply, check them all in one trip.

Each trip through the chain of devices costs a network round trip per device. A drafter
on the coordinator's device guesses the next k tokens. The swarm then runs the last known
token plus the k guesses in one pass, and the last device returns the top_k after each
position. The coordinator keeps the guesses that the big model agrees with and adds one
token of its own, so one trip gives 1 to k + 1 tokens. A wrong guess costs only some extra
compute in that trip: each device rolls its KV cache back to the last kept token at the
start of the next trip (Stage._cache).

The answer is the same as without guesses: with temperature 0 it is the same tokens; with
sampling, the accept-or-resample rule below keeps the big model's distribution
(Leviathan et al. 2023, Chen et al. 2023).

Two drafters:
  * LookupDrafter: copies what followed the same last few tokens earlier in the prompt or
    the answer ("prompt lookup"). It costs nearly nothing and needs no second model. It
    helps most when the answer repeats text from the question, such as code or names.
  * ModelDrafter: a small model with the same tokenizer (for example Qwen2.5-0.5B for
    Qwen2.5-7B), held whole on the coordinator's device.
"""
from __future__ import annotations

import json
import os

import numpy as np

K_MIN, K_MAX = 1, 8


def softmax_t(logits: np.ndarray, temperature: float) -> np.ndarray:
    z = (logits - logits.max()) / max(temperature, 1e-6)
    p = np.exp(z)
    return p / p.sum()


class LookupDrafter:
    name = "lookup"

    def __init__(self, ngram_max: int = 3, ngram_min: int = 1, window: int = 4096):
        self.ngram_max, self.ngram_min, self.window = ngram_max, ngram_min, window

    def propose(self, context: list[int], k: int, temperature: float = 0.0, rng=None):
        """Up to k tokens that followed the latest earlier copy of the last n tokens. q is None (sure guesses)."""
        ctx = context[-self.window:]
        n_ctx = len(ctx)
        for n in range(min(self.ngram_max, n_ctx - 1), self.ngram_min - 1, -1):
            tail = ctx[n_ctx - n:]
            for i in range(n_ctx - n - 1, -1, -1):  # newest match first
                if ctx[i:i + n] == tail:
                    # copy what followed; past the end, go on copying the copy (a repeating run)
                    out: list[int] = []
                    for j in range(i + n, i + n + k):
                        out.append(ctx[j] if j < n_ctx else out[j - n_ctx])
                    return out, None
        return [], None


class ModelDrafter:
    """A small model of the same family, run whole on this device. It keeps its own KV cache between trips."""

    def __init__(self, stage, model_id: str, top_k: int = 40):
        self.stage, self.name, self.top_k = stage, f"model:{model_id}", top_k
        self.fed: list[int] = []  # tokens that are in the draft model's cache
        self.vocab = stage.cfg.vocab_size

    def reset(self) -> None:
        self.stage.reset("draft")
        self.fed = []

    def _logits(self, tokens: list[int], pos: int) -> np.ndarray:
        return self.stage.forward("draft", pos, np.asarray(tokens, dtype=np.int64))[-1]

    def propose(self, context: list[int], k: int, temperature: float = 0.0, rng=None):
        common = 0
        for a, b in zip(self.fed, context):
            if a != b:
                break
            common += 1
        common = min(common, len(context) - 1)  # feed at least the last token, to get its logits
        logits = self._logits(context[common:], common)
        self.fed = list(context)
        out, qs = [], []
        for j in range(k):
            if temperature <= 0:
                tok = int(np.argmax(logits))
                qs.append(None)
            else:
                kk = min(self.top_k, logits.shape[0])
                ids = np.argpartition(-logits, kk - 1)[:kk]
                q = softmax_t(logits[ids], temperature)
                tok = int(rng.choice(ids, p=q))
                qs.append((ids.astype(np.int64), q))
            out.append(tok)
            if j < k - 1:
                logits = self._logits([tok], len(self.fed))
                self.fed.append(tok)
        return out, (qs if temperature > 0 else None)


def verify(rows: np.ndarray, drafts: list[int], qs, temperature: float, rng) -> tuple[int, int]:
    """Check guesses against the big model. rows[i] = (ids, logits) of the top_k after position i.

    rows[i] is the big model's choice for drafts[i]; rows[len(drafts)] is the choice after the
    last guess. Returns (how many guesses to keep, the next token after them).
    """
    for i, d in enumerate(drafts):
        ids, logits = rows[i][0].astype(np.int64), rows[i][1]
        if temperature <= 0:
            if int(ids[0]) == d:
                continue
            return i, int(ids[0])
        p = softmax_t(logits, temperature)
        where = np.nonzero(ids == d)[0]
        p_d = float(p[where[0]]) if len(where) else 0.0
        if qs is None or qs[i] is None:  # a sure guess (q = 1 for d)
            q_d, q_ids, q_p = 1.0, None, None
        else:
            q_ids, q_p = qs[i]
            w = np.nonzero(q_ids == d)[0]
            q_d = float(q_p[w[0]]) if len(w) else 1e-9
        if rng.random() < min(1.0, p_d / q_d):
            continue
        # rejected: sample from max(0, p - q), renormalised
        r = p.copy()
        if q_ids is None:
            r[ids == d] = 0.0
        else:
            q_on_p = np.zeros_like(p)
            pos = {int(t): j for j, t in enumerate(q_ids)}
            for j, t in enumerate(ids):
                if int(t) in pos:
                    q_on_p[j] = q_p[pos[int(t)]]
            r = np.maximum(p - q_on_p, 0.0)
        if r.sum() <= 0:
            r = p
        return i, int(rng.choice(ids, p=r / r.sum()))
    ids, logits = rows[len(drafts)][0].astype(np.int64), rows[len(drafts)][1]
    if temperature <= 0:
        return len(drafts), int(ids[0])
    return len(drafts), int(rng.choice(ids, p=softmax_t(logits, temperature)))


class AdaptiveK:
    """Guess more tokens when most guesses are kept, fewer when they are not.

    A wrong guess is not free: the chain does the work for every guessed row, and the last device
    makes scores for each one. So when the guesses keep missing at the smallest k, guessing stops
    for a while (PAUSE_TOKENS, then double that each time up to PAUSE_MAX) and then tries again.
    """

    PAUSE_TOKENS = 16
    PAUSE_MAX = 128
    MISS_ROUNDS = 3

    def __init__(self, k: int = 4):
        self.k = max(K_MIN, min(K_MAX, k))
        self.misses = 0          # rounds in a row with less than half kept, at the smallest k
        self.pause = 0           # tokens left to make without guessing
        self.next_pause = self.PAUSE_TOKENS

    def want(self) -> int:
        """How many tokens to guess for the next round (0 while guessing is paused)."""
        return 0 if self.pause > 0 else self.k

    def made(self, tokens: int) -> None:
        """Count tokens made without a guess while paused."""
        self.pause = max(0, self.pause - tokens)

    def update(self, drafted: int, kept: int) -> None:
        if drafted == 0:
            return
        if kept == drafted and self.k < K_MAX:
            self.k += 1
        elif kept < drafted / 2 and self.k > K_MIN:
            self.k -= 1
        if kept < drafted / 2 and self.k == K_MIN:
            self.misses += 1
            if self.misses >= self.MISS_ROUNDS:
                self.pause, self.misses = self.next_pause, 0
                self.next_pause = min(self.PAUSE_MAX, self.next_pause * 2)
        elif kept * 2 >= drafted:
            self.misses = 0
            if kept == drafted:
                self.next_pause = self.PAUSE_TOKENS


def tokenizer_vocab(folder: str):
    """The token -> id table of a model folder's tokenizer.json (no tokenizers package needed), or None."""
    path = os.path.join(folder, "tokenizer.json")
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        t = json.load(f)
    vocab = dict(t.get("model", {}).get("vocab") or {})
    for a in t.get("added_tokens", []):
        vocab[a["content"]] = a["id"]
    return vocab


def same_tokens(folder_a: str, folder_b: str, cfg_a, cfg_b) -> bool:
    """Can a model in folder_b draft for the model in folder_a? They need the same token ids."""
    if cfg_a.model_type != cfg_b.model_type:
        return False
    va, vb = tokenizer_vocab(folder_a), tokenizer_vocab(folder_b)
    if va is None and vb is None:
        return cfg_a.vocab_size == cfg_b.vocab_size
    return va is not None and va == vb
