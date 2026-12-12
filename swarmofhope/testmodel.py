"""Make a tiny random model (Qwen2 layout) with a small tokenizer, for tests and the self-test.

It needs only numpy (and the tokenizers package for tokenizer.json), so the
app can check itself on a new computer without a download.
"""
from __future__ import annotations

import json
import os
import struct

import numpy as np

_ST_DTYPE = {np.dtype(np.float32): "F32", np.dtype(np.float16): "F16"}


def save_safetensors(path: str, tensors: dict[str, np.ndarray], bf16: bool = False) -> None:
    """Write a .safetensors file. With bf16, float32 tensors are stored as bfloat16."""
    header, blobs, offset = {}, [], 0
    for name, arr in tensors.items():
        arr = np.ascontiguousarray(arr)
        if bf16 and arr.dtype == np.float32:
            u32 = arr.view(np.uint32)
            raw = ((u32 + 0x7FFF + ((u32 >> 16) & 1)) >> 16).astype(np.uint16).tobytes()  # round to nearest even
            dtype = "BF16"
        else:
            raw, dtype = arr.tobytes(), _ST_DTYPE[arr.dtype]
        header[name] = {"dtype": dtype, "shape": list(arr.shape), "data_offsets": [offset, offset + len(raw)]}
        blobs.append(raw)
        offset += len(raw)
    h = json.dumps(header).encode()
    h += b" " * ((8 - len(h) % 8) % 8)
    with open(path, "wb") as f:
        f.write(struct.pack("<Q", len(h)) + h)
        for b in blobs:
            f.write(b)


WORDS = ("the swarm of hope shares one model across many small devices so that "
         "every phone laptop and desktop can help answer a question together").split()


def make_tokenizer(folder: str) -> int:
    """A tiny byte-level BPE tokenizer with the Qwen chat tokens. Returns its vocabulary size."""
    from tokenizers import Tokenizer, decoders, models, pre_tokenizers, trainers

    tok = Tokenizer(models.BPE())
    tok.pre_tokenizer = pre_tokenizers.ByteLevel(add_prefix_space=False)
    tok.decoder = decoders.ByteLevel()
    specials = ["<|endoftext|>", "<|im_start|>", "<|im_end|>"]
    trainer = trainers.BpeTrainer(vocab_size=300, special_tokens=specials,
                                  initial_alphabet=pre_tokenizers.ByteLevel.alphabet(), show_progress=False)
    corpus = [" ".join(WORDS[i:] + WORDS[:i]) for i in range(len(WORDS))]
    tok.train_from_iterator(corpus, trainer)
    tok.save(os.path.join(folder, "tokenizer.json"))
    with open(os.path.join(folder, "tokenizer_config.json"), "w") as f:
        json.dump({"eos_token": "<|im_end|>", "chat_format": "qwen"}, f)
    return tok.get_vocab_size()


def make_tiny_model(folder: str, layers: int = 6, hidden: int = 64, heads: int = 8, kv_heads: int = 2,
                    seed: int = 0, bf16: bool = False, tokenizer: bool = True, vocab: int = 0,
                    intermediate: int = 0) -> dict:
    """Write config.json, model.safetensors and tokenizer.json to folder. Returns the config.

    tokenizer=False writes no tokenizer (the tokenizers package is then not needed); vocab sets
    the vocabulary size then. intermediate sets the MLP width (default 3 x hidden).
    """
    os.makedirs(folder, exist_ok=True)
    vocab = make_tokenizer(folder) if tokenizer else (vocab or 320)
    vocab = (vocab + 63) // 64 * 64
    inter = intermediate or hidden * 3
    hd = hidden // heads
    rng = np.random.default_rng(seed)
    r = lambda *shape, s=0.08: (rng.standard_normal(shape) * s).astype(np.float32)
    t: dict[str, np.ndarray] = {"model.embed_tokens.weight": r(vocab, hidden, s=0.5)}
    for i in range(layers):
        p = f"model.layers.{i}."
        t[p + "input_layernorm.weight"] = (1 + r(hidden, s=0.05)).astype(np.float32)
        t[p + "post_attention_layernorm.weight"] = (1 + r(hidden, s=0.05)).astype(np.float32)
        t[p + "self_attn.q_proj.weight"] = r(heads * hd, hidden)
        t[p + "self_attn.q_proj.bias"] = r(heads * hd, s=0.3)
        t[p + "self_attn.k_proj.weight"] = r(kv_heads * hd, hidden)
        t[p + "self_attn.k_proj.bias"] = r(kv_heads * hd, s=0.3)
        t[p + "self_attn.v_proj.weight"] = r(kv_heads * hd, hidden)
        t[p + "self_attn.v_proj.bias"] = r(kv_heads * hd, s=0.3)
        t[p + "self_attn.o_proj.weight"] = r(hidden, heads * hd)
        t[p + "mlp.gate_proj.weight"] = r(inter, hidden)
        t[p + "mlp.up_proj.weight"] = r(inter, hidden)
        t[p + "mlp.down_proj.weight"] = r(hidden, inter)
    t["model.norm.weight"] = np.ones(hidden, np.float32)
    save_safetensors(os.path.join(folder, "model.safetensors"), t, bf16=bf16)
    cfg = {
        "architectures": ["Qwen2ForCausalLM"], "model_type": "qwen2", "vocab_size": vocab,
        "hidden_size": hidden, "intermediate_size": inter, "num_hidden_layers": layers,
        "num_attention_heads": heads, "num_key_value_heads": kv_heads, "rms_norm_eps": 1e-6,
        "rope_theta": 1000000.0, "tie_word_embeddings": True, "eos_token_id": 2,
        "max_position_embeddings": 4096, "_name_or_path": "swarmofhope/tiny-test",
    }
    with open(os.path.join(folder, "config.json"), "w") as f:
        json.dump(cfg, f, indent=1)
    return cfg
