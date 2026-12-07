"""A small transformer you can read top to bottom.

One architecture serves the whole family:

  text  -> text : the prompt is a bidirectional prefix, the answer is generated
  image -> text : a conv stem turns a text-line image into prefix tokens, the
                  transcription is generated

This is a "prefix LM": tokens inside the prefix see each other in both
directions (like an encoder), tokens after it see only the past (like a
decoder). It gives encoder-decoder quality with one stack of layers and one
code path.

Modern choices used here (the same ones Llama-style models use):
  * pre-norm residual blocks with RMSNorm
  * rotary position embeddings (RoPE), so there is no position table
  * SwiGLU feed-forward
  * tied input/output embeddings
  * no biases in linear layers
"""

import math
from dataclasses import dataclass

import torch
import torch.nn as nn
import torch.nn.functional as F

from tokenizer import EOS, PAD, VOCAB_SIZE


@dataclass
class SLMConfig:
    vocab_size: int = VOCAB_SIZE
    d_model: int = 384
    n_layers: int = 10
    n_heads: int = 6
    ffn_hidden: int = 1024  # SwiGLU hidden width, about 8/3 * d_model
    max_seq_len: int = 256
    dropout: float = 0.0
    rope_base: float = 10000.0
    image_height: int = 0  # 0 = text-only. 32 = reads 32-pixel-high text lines.


# Pick a size by name. "base" is the 15-20M target.
SIZES = {
    "tiny": dict(d_model=128, n_layers=4, n_heads=4, ffn_hidden=352),  # ~0.8M, smoke tests
    "small": dict(d_model=256, n_layers=6, n_heads=4, ffn_hidden=704),  # ~4.8M
    "base": dict(d_model=384, n_layers=10, n_heads=6, ffn_hidden=1024),  # ~17.8M
}


class RMSNorm(nn.Module):
    """LayerNorm without the mean subtraction or bias. Cheaper, works as well."""

    def __init__(self, dim: int, eps: float = 1e-6):
        super().__init__()
        self.eps = eps
        self.weight = nn.Parameter(torch.ones(dim))

    def forward(self, x):
        xf = x.float()
        xf = xf * torch.rsqrt(xf.pow(2).mean(-1, keepdim=True) + self.eps)
        return xf.type_as(x) * self.weight


def rope_tables(seq_len: int, head_dim: int, base: float):
    """cos/sin tables for rotary embeddings, shape (seq_len, head_dim/2)."""
    inv_freq = 1.0 / (base ** (torch.arange(0, head_dim, 2).float() / head_dim))
    angles = torch.outer(torch.arange(seq_len).float(), inv_freq)
    return angles.cos(), angles.sin()


def apply_rope(x, cos, sin):
    """Rotate pairs (x1[i], x2[i]) by a position-dependent angle.

    x: (B, H, T, head_dim). After rotation, q.k depends only on the
    *distance* between two positions, which is what attention wants.
    """
    T = x.shape[2]
    cos, sin = cos[:T], sin[:T]
    x1, x2 = x.chunk(2, dim=-1)
    return torch.cat([x1 * cos - x2 * sin, x1 * sin + x2 * cos], dim=-1)


class Attention(nn.Module):
    def __init__(self, cfg: SLMConfig):
        super().__init__()
        assert cfg.d_model % cfg.n_heads == 0
        self.n_heads = cfg.n_heads
        self.head_dim = cfg.d_model // cfg.n_heads
        self.qkv = nn.Linear(cfg.d_model, 3 * cfg.d_model, bias=False)
        self.proj = nn.Linear(cfg.d_model, cfg.d_model, bias=False)
        self.dropout = cfg.dropout

    def forward(self, x, cos, sin, mask):
        B, T, C = x.shape
        # (B, T, 3, H, hd) -> three tensors of (B, H, T, hd)
        q, k, v = self.qkv(x).view(B, T, 3, self.n_heads, self.head_dim).permute(2, 0, 3, 1, 4)
        q, k = apply_rope(q, cos, sin), apply_rope(k, cos, sin)
        # softmax(q k^T / sqrt(hd) + mask) v, with a fused kernel
        y = F.scaled_dot_product_attention(
            q, k, v, attn_mask=mask, dropout_p=self.dropout if self.training else 0.0
        )
        return self.proj(y.transpose(1, 2).reshape(B, T, C))


class SwiGLU(nn.Module):
    def __init__(self, cfg: SLMConfig):
        super().__init__()
        self.gate_up = nn.Linear(cfg.d_model, 2 * cfg.ffn_hidden, bias=False)
        self.down = nn.Linear(cfg.ffn_hidden, cfg.d_model, bias=False)

    def forward(self, x):
        gate, up = self.gate_up(x).chunk(2, dim=-1)
        return self.down(F.silu(gate) * up)


class Block(nn.Module):
    """x = x + attn(norm(x)); x = x + ffn(norm(x))"""

    def __init__(self, cfg: SLMConfig):
        super().__init__()
        self.norm1 = RMSNorm(cfg.d_model)
        self.attn = Attention(cfg)
        self.norm2 = RMSNorm(cfg.d_model)
        self.ffn = SwiGLU(cfg)
        self.drop = nn.Dropout(cfg.dropout)

    def forward(self, x, cos, sin, mask):
        x = x + self.drop(self.attn(self.norm1(x), cos, sin, mask))
        x = x + self.drop(self.ffn(self.norm2(x)))
        return x


class ConvStem(nn.Module):
    """Turns a (B, 1, H, W) text-line image into (B, W/4, d_model) tokens.

    Three strided convolutions shrink height by 8 and width by 4; each
    remaining column (a 4-pixel-wide vertical strip) becomes one token.
    Convolutions give the model a cheap "pixels near each other belong
    together" prior that a plain linear patch embedding would have to learn.
    """

    def __init__(self, image_height: int, d_model: int):
        super().__init__()
        assert image_height % 8 == 0
        self.net = nn.Sequential(
            nn.Conv2d(1, 32, 3, stride=2, padding=1), nn.GELU(),  # H/2, W/2
            nn.Conv2d(32, 64, 3, stride=2, padding=1), nn.GELU(),  # H/4, W/4
            nn.Conv2d(64, 128, 3, stride=(2, 1), padding=1), nn.GELU(),  # H/8, W/4
        )
        self.proj = nn.Linear(128 * (image_height // 8), d_model)

    def forward(self, img):
        f = self.net(img)  # (B, 128, H/8, W/4)
        B, C, H, W = f.shape
        f = f.permute(0, 3, 1, 2).reshape(B, W, C * H)  # one token per column strip
        return self.proj(f)


class SLM(nn.Module):
    def __init__(self, cfg: SLMConfig):
        super().__init__()
        self.cfg = cfg
        self.tok_emb = nn.Embedding(cfg.vocab_size, cfg.d_model)
        self.stem = ConvStem(cfg.image_height, cfg.d_model) if cfg.image_height else None
        self.drop = nn.Dropout(cfg.dropout)
        self.blocks = nn.ModuleList(Block(cfg) for _ in range(cfg.n_layers))
        self.norm = RMSNorm(cfg.d_model)
        self.lm_head = nn.Linear(cfg.d_model, cfg.vocab_size, bias=False)
        self.lm_head.weight = self.tok_emb.weight  # tied: saves params, helps small models

        cos, sin = rope_tables(cfg.max_seq_len, cfg.d_model // cfg.n_heads, cfg.rope_base)
        self.register_buffer("rope_cos", cos, persistent=False)
        self.register_buffer("rope_sin", sin, persistent=False)

        self.apply(self._init_weights)
        # GPT-2 trick: shrink the layers that write into the residual stream so
        # its variance does not grow with depth.
        for name, p in self.named_parameters():
            if name.endswith("attn.proj.weight") or name.endswith("ffn.down.weight"):
                nn.init.normal_(p, mean=0.0, std=0.02 / math.sqrt(2 * cfg.n_layers))

    @staticmethod
    def _init_weights(m):
        if isinstance(m, (nn.Linear, nn.Embedding)):
            nn.init.normal_(m.weight, mean=0.0, std=0.02)
            if getattr(m, "bias", None) is not None:
                nn.init.zeros_(m.bias)

    def num_params(self) -> int:
        return sum(p.numel() for p in self.parameters())

    def forward(self, idx, image=None, prefix_len=None, targets=None):
        """
        idx:        (B, T) token ids, padded with PAD
        image:      (B, 1, H, W) float, or None
        prefix_len: (B,) number of *text* tokens in the bidirectional prefix
        targets:    (B, T) next-token ids, -100 where no loss is wanted
        returns (logits over text positions, loss or None)
        """
        B = idx.shape[0]
        dev = idx.device
        x = self.tok_emb(idx)
        key_ok = idx != PAD  # padding is never attended to
        n_img = 0
        if image is not None:
            img_tokens = self.stem(image)
            n_img = img_tokens.shape[1]
            x = torch.cat([img_tokens, x], dim=1)
            key_ok = torch.cat([torch.ones(B, n_img, dtype=torch.bool, device=dev), key_ok], dim=1)
        T = x.shape[1]
        assert T <= self.cfg.max_seq_len, f"sequence {T} > max_seq_len {self.cfg.max_seq_len}"

        # Attention mask, True = may attend. mask[b, i, j]: can query i see key j?
        pos = torch.arange(T, device=dev)
        causal = pos[None, :] <= pos[:, None]  # (T, T): j <= i
        plen = n_img + (prefix_len if prefix_len is not None else torch.zeros(B, device=dev, dtype=torch.long))
        in_prefix = pos[None, :] < plen[:, None]  # (B, T): key j is inside the prefix
        mask = (causal[None] | in_prefix[:, None, :]) & key_ok[:, None, :]
        mask = mask | torch.eye(T, dtype=torch.bool, device=dev)  # always see yourself (no empty rows)
        mask = mask[:, None]  # (B, 1, T, T), broadcast over heads

        x = self.drop(x)
        for block in self.blocks:
            x = block(x, self.rope_cos, self.rope_sin, mask)
        x = self.norm(x[:, n_img:])  # only text positions predict tokens
        logits = self.lm_head(x)

        loss = None
        if targets is not None:
            loss = F.cross_entropy(
                logits.float().reshape(-1, logits.size(-1)), targets.reshape(-1), ignore_index=-100
            )
        return logits, loss

    @torch.no_grad()
    def generate(self, idx, image=None, prefix_len=None, max_new_tokens=64):
        """Greedy decoding.

        For simplicity this recomputes the whole sequence each step. Outputs
        here are short, so that is fine; a KV cache is the standard speedup
        (see the tutorial's exercises). Prompts of different lengths must be
        LEFT-padded with PAD so every row ends at the same position.
        """
        B = idx.shape[0]
        done = torch.zeros(B, dtype=torch.bool, device=idx.device)
        for _ in range(max_new_tokens):
            logits, _ = self(idx, image=image, prefix_len=prefix_len)
            nxt = logits[:, -1].argmax(dim=-1)
            nxt = torch.where(done, torch.full_like(nxt, PAD), nxt)
            idx = torch.cat([idx, nxt[:, None]], dim=1)
            done |= nxt == EOS
            if done.all():
                break
        return idx
