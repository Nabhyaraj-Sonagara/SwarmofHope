"""Sanity checks for the model. Run: python test_model.py

Each test guards a bug that would silently ruin training.
"""

import math
import random

import torch

from model import SIZES, SLM, SLMConfig
from tasks import DatesTask, collate, collate_prompts
from tokenizer import VOCAB_SIZE


def tiny(image_height=0):
    torch.manual_seed(0)
    return SLM(SLMConfig(**SIZES["tiny"], max_seq_len=160, image_height=image_height)).eval()


def test_param_budget():
    n = SLM(SLMConfig(**SIZES["base"])).num_params()
    assert 15e6 <= n <= 20e6, n


def test_init_loss_is_uniform():
    """At init the model should be ~uniform over the vocab: loss ~ ln(V)."""
    m = tiny()
    b = collate([DatesTask().sample(random.Random(i)) for i in range(32)])
    _, loss = m(b["idx"], prefix_len=b["prefix_len"], targets=b["targets"])
    assert abs(loss.item() - math.log(VOCAB_SIZE)) < 0.3, loss.item()


def test_no_peeking_at_the_answer():
    """Prefix positions must not depend on answer tokens."""
    m = tiny()
    ex = DatesTask().sample(random.Random(0))
    b1, b2 = collate([ex]), collate([dict(ex, answer="9999-99-99")])
    l1, _ = m(b1["idx"], prefix_len=b1["prefix_len"])
    l2, _ = m(b2["idx"], prefix_len=b2["prefix_len"])
    p = b1["prefix_len"][0].item()
    assert torch.allclose(l1[:, :p], l2[:, :p], atol=1e-5)
    # ...and output positions must not depend on *later* answer tokens.
    a1 = collate([dict(ex, answer="2000-01-01")])
    a2 = collate([dict(ex, answer="2000-01-09")])
    l1, _ = m(a1["idx"], prefix_len=a1["prefix_len"])
    l2, _ = m(a2["idx"], prefix_len=a2["prefix_len"])
    last_diff = a1["idx"].shape[1] - 1
    assert torch.allclose(l1[:, :last_diff], l2[:, :last_diff], atol=1e-5)


def test_left_padding_does_not_change_predictions():
    m = tiny()
    ex = DatesTask().sample(random.Random(0))
    longer = dict(ex, prompt=ex["prompt"] + " plus a much longer neighbour")
    a = collate_prompts([ex])
    b = collate_prompts([ex, longer])
    la, _ = m(a["idx"], prefix_len=a["prefix_len"])
    lb, _ = m(b["idx"][:1], prefix_len=b["prefix_len"][:1])
    assert torch.allclose(la[0, -1], lb[0, -1], atol=1e-4)


def test_image_path_runs():
    m = tiny(image_height=32)
    ex = {"image": (torch.rand(32, 384) * 255).byte().numpy(), "prompt": "", "answer": "hi"}
    b = collate([ex, ex])
    logits, loss = m(b["idx"], b["image"], b["prefix_len"], b["targets"])
    assert logits.shape[:2] == b["idx"].shape and torch.isfinite(loss)


def test_can_overfit_one_batch():
    """If the model cannot memorise 8 examples, something is broken."""
    torch.manual_seed(0)
    m = SLM(SLMConfig(**SIZES["tiny"], max_seq_len=96))
    b = collate([DatesTask().sample(random.Random(i)) for i in range(8)])
    opt = torch.optim.AdamW(m.parameters(), lr=3e-3)
    for _ in range(150):
        _, loss = m(b["idx"], prefix_len=b["prefix_len"], targets=b["targets"])
        loss.backward()
        opt.step()
        opt.zero_grad()
    assert loss.item() < 0.05, loss.item()


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print(f"ok  {name}")
