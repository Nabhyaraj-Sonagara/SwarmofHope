"""Train one member of the SLM family.

    python train.py --task dates --size tiny --steps 1500          # CPU, minutes
    python train.py --task ocr   --size base --steps 30000 --batch 128 --workers 8   # GPU

Prints train loss, then every --eval-every steps: validation loss, the task
metric, and a few predictions next to the truth. Saves the best checkpoint.
"""

import argparse
import functools
import math
import os
import random
import time
from contextlib import nullcontext
from dataclasses import asdict

import torch

from model import SIZES, SLM, SLMConfig
from tasks import TASKS, StreamDataset, collate, collate_prompts
from tokenizer import decode

print = functools.partial(print, flush=True)  # show progress live when logging to a file


def pick_device(name: str) -> str:
    if name != "auto":
        return name
    if torch.cuda.is_available():
        return "cuda"
    if getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
        return "mps"
    return "cpu"


def make_optimizer(model, lr, weight_decay):
    # Decay matrices only. Norm gains and embeddings-as-1D are left alone.
    decay = [p for n, p in model.named_parameters() if p.dim() >= 2]
    no_decay = [p for n, p in model.named_parameters() if p.dim() < 2]
    groups = [{"params": decay, "weight_decay": weight_decay}, {"params": no_decay, "weight_decay": 0.0}]
    return torch.optim.AdamW(groups, lr=lr, betas=(0.9, 0.95), eps=1e-8)


def lr_at(step, total, peak, warmup):
    """Linear warmup, then cosine decay to 10% of peak."""
    if step < warmup:
        return peak * (step + 1) / warmup
    progress = (step - warmup) / max(1, total - warmup)
    return peak * (0.1 + 0.9 * 0.5 * (1 + math.cos(math.pi * progress)))


def to_device(batch, device):
    return {k: v.to(device, non_blocking=True) for k, v in batch.items()}


@torch.no_grad()
def evaluate(model, task, val, device, autocast, batch_size=64):
    model.eval()
    losses, preds = [], []
    for i in range(0, len(val), batch_size):
        chunk = val[i: i + batch_size]
        b = to_device(collate(chunk), device)
        with autocast:
            _, loss = model(b["idx"], b.get("image"), b["prefix_len"], b["targets"])
        losses.append(loss.item())
        p = to_device(collate_prompts(chunk), device)
        with autocast:
            out = model.generate(p["idx"], p.get("image"), p["prefix_len"], task.max_answer_len + 1)
        preds += [decode(row[p["idx"].shape[1]:].tolist()) for row in out]
    model.train()
    golds = [ex["answer"] for ex in val]
    return sum(losses) / len(losses), task.score(preds, golds), preds


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--task", choices=TASKS, default="dates")
    ap.add_argument("--size", choices=SIZES, default="base")
    ap.add_argument("--steps", type=int, default=5000)
    ap.add_argument("--batch", type=int, default=64)
    ap.add_argument("--lr", type=float, default=1e-3)
    ap.add_argument("--warmup", type=int, default=200)
    ap.add_argument("--weight-decay", type=float, default=0.1)
    ap.add_argument("--dropout", type=float, default=0.0)
    ap.add_argument("--eval-every", type=int, default=500)
    ap.add_argument("--val-size", type=int, default=256)
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--device", default="auto")
    ap.add_argument("--compile", action="store_true", help="torch.compile (CUDA, faster)")
    ap.add_argument("--font-dir", default=None)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out", default="checkpoints")
    args = ap.parse_args()

    torch.manual_seed(args.seed)
    device = pick_device(args.device)
    task = TASKS[args.task](args.font_dir) if args.task == "ocr" else TASKS[args.task]()
    cfg = SLMConfig(**SIZES[args.size], image_height=task.image_height,
                    max_seq_len=task.max_seq_len, dropout=args.dropout)
    model = SLM(cfg).to(device)
    print(f"task={task.name} size={args.size} params={model.num_params() / 1e6:.2f}M device={device}")

    train_model = torch.compile(model) if args.compile else model
    opt = make_optimizer(model, args.lr, args.weight_decay)
    use_bf16 = device == "cuda" and torch.cuda.is_bf16_supported()
    autocast = torch.autocast("cuda", dtype=torch.bfloat16) if use_bf16 else nullcontext()

    # Validation examples come from a seed the training stream never uses.
    val_rng = random.Random(10**9 + 7)
    val = [task.sample(val_rng) for _ in range(args.val_size)]

    loader = torch.utils.data.DataLoader(
        StreamDataset(task, args.seed + 1), batch_size=args.batch, collate_fn=collate,
        num_workers=args.workers, pin_memory=device == "cuda",
        persistent_workers=args.workers > 0,
    )

    os.makedirs(args.out, exist_ok=True)
    ckpt_path = os.path.join(args.out, f"{task.name}-{args.size}.pt")
    best = None
    t0 = time.time()
    model.train()
    for step, batch in enumerate(loader):
        if step >= args.steps:
            break
        for g in opt.param_groups:
            g["lr"] = lr_at(step, args.steps, args.lr, args.warmup)
        b = to_device(batch, device)
        with autocast:
            _, loss = train_model(b["idx"], b.get("image"), b["prefix_len"], b["targets"])
        loss.backward()
        grad_norm = torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
        opt.step()
        opt.zero_grad(set_to_none=True)

        if step % 50 == 0:
            dt = time.time() - t0
            print(f"step {step:6d}  loss {loss.item():.4f}  gnorm {grad_norm:.2f}  "
                  f"lr {opt.param_groups[0]['lr']:.2e}  {dt:.0f}s")

        if (step > 0 and step % args.eval_every == 0) or step == args.steps - 1:
            vloss, metrics, preds = evaluate(model, task, val, device, autocast)
            shown = "  ".join(f"{k}={v:.4f}" for k, v in metrics.items())
            print(f"  eval  val_loss {vloss:.4f}  {shown}")
            for ex, p in list(zip(val, preds))[:4]:
                src = ex["prompt"] or "<image>"
                print(f"    {src!r:40.40} -> {p!r}  (want {ex['answer']!r})")
            key = metrics.get("cer", -metrics.get("exact", 0.0))
            if best is None or key < best:
                best = key
                torch.save({"config": asdict(cfg), "model": model.state_dict(), "task": task.name,
                            "step": step, "metrics": metrics}, ckpt_path)
                print(f"  saved {ckpt_path}")


if __name__ == "__main__":
    main()
