"""Run a trained checkpoint.

    python predict.py checkpoints/dates-base.pt --text "the 3rd of May, 1999"
    python predict.py checkpoints/ocr-base.pt  --image line.png
    python predict.py checkpoints/ocr-base.pt  --demo 8      # synthetic samples
"""

import argparse
import random

import numpy as np
import torch

from model import SLM, SLMConfig
from tasks import TASKS, collate_prompts
from tokenizer import decode


def load(path, device="cpu"):
    ck = torch.load(path, map_location=device)
    model = SLM(SLMConfig(**ck["config"])).to(device).eval()
    model.load_state_dict(ck["model"])
    return model, ck


def load_line_image(path, height, width):
    """Any image of a single text line -> uint8 (height, width), padded with paper colour."""
    from PIL import Image
    img = Image.open(path).convert("L")
    new_w = min(width, max(1, round(img.width * height / img.height)))
    img = img.resize((new_w, height), Image.BILINEAR)
    arr = np.asarray(img, dtype=np.uint8)
    canvas = np.full((height, width), int(np.median(arr)), dtype=np.uint8)
    canvas[:, :new_w] = arr
    return canvas


def run(model, task, examples):
    b = collate_prompts(examples)
    out = model.generate(b["idx"], b.get("image"), b["prefix_len"], task.max_answer_len + 1)
    return [decode(row[b["idx"].shape[1]:].tolist()) for row in out]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("checkpoint")
    ap.add_argument("--text")
    ap.add_argument("--image")
    ap.add_argument("--demo", type=int, default=0)
    args = ap.parse_args()

    model, ck = load(args.checkpoint)
    task = TASKS[ck["task"]]()
    if args.demo:
        rng = random.Random(42)
        exs = [task.sample(rng) for _ in range(args.demo)]
        for ex, p in zip(exs, run(model, task, exs)):
            mark = "ok " if p == ex["answer"] else "BAD"
            print(f"{mark} {ex['prompt'] or '<image>'!r:36.36} -> {p!r}  (want {ex['answer']!r})")
    elif args.text is not None:
        print(run(model, task, [{"image": None, "prompt": args.text, "answer": ""}])[0])
    elif args.image:
        img = load_line_image(args.image, task.image_height, task.image_width)
        print(run(model, task, [{"image": img, "prompt": "", "answer": ""}])[0])


if __name__ == "__main__":
    main()
