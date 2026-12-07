"""Tasks = data generators + metrics. The model and trainer never change.

Every task produces examples of the same shape:

    {"image": uint8 array (H, W) or None, "prompt": str, "answer": str}

and every example becomes the same token layout:

    [BOS] prompt-bytes [SEP] answer-bytes [EOS]
    |------ prefix (sees both ways) -----|-- generated --|

To add a family member, write a new class with `sample(rng)` and `score()`.
"""

import calendar
import datetime as dt
import glob
import os
import random
import string

import numpy as np
import torch

from tokenizer import BOS, EOS, PAD, SEP, encode


# --------------------------------------------------------------------------
# Metrics
# --------------------------------------------------------------------------

def edit_distance(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def exact_match(preds, golds) -> dict:
    return {"exact": sum(p == g for p, g in zip(preds, golds)) / len(golds)}


def cer(preds, golds) -> dict:
    """Character error rate: edits needed / reference length. Lower is better."""
    errs = sum(edit_distance(p, g) for p, g in zip(preds, golds))
    return {"cer": errs / max(1, sum(len(g) for g in golds)), **exact_match(preds, golds)}


# --------------------------------------------------------------------------
# Task 1: date normalization  (text -> text, fully synthetic)
# --------------------------------------------------------------------------

def _ordinal(n: int) -> str:
    suffix = "th" if 11 <= n % 100 <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


_DATE_FORMATS = [
    lambda d: f"{calendar.month_name[d.month]} {d.day}, {d.year}",
    lambda d: f"{calendar.month_name[d.month]} {_ordinal(d.day)}, {d.year}",
    lambda d: f"{d.day} {calendar.month_abbr[d.month]} {d.year}",
    lambda d: f"{calendar.month_abbr[d.month]}. {d.day} {d.year}",
    lambda d: f"{calendar.day_name[d.weekday()]}, {d.day} {calendar.month_name[d.month]} {d.year}",
    lambda d: f"the {_ordinal(d.day)} of {calendar.month_name[d.month]}, {d.year}",
    lambda d: f"{d.month:02d}/{d.day:02d}/{d.year}",  # US slashes: month first
    lambda d: f"{d.month}/{d.day}/{d.year}",
    lambda d: f"{d.day:02d}.{d.month:02d}.{d.year}",  # European dots: day first
    lambda d: f"{d.year}/{d.month:02d}/{d.day:02d}",
    lambda d: f"{d.year}{d.month:02d}{d.day:02d}",
    lambda d: f"{d.day}-{calendar.month_abbr[d.month]}-{d.year}",
]


class DatesTask:
    """'Tuesday, 5 March 2024' -> '2024-03-05'. The 'hello world' of the family."""

    name = "dates"
    image_height = 0
    max_seq_len = 96
    max_answer_len = 12

    def sample(self, rng: random.Random) -> dict:
        d = dt.date(1900, 1, 1) + dt.timedelta(days=rng.randrange(73049))  # 1900..2099
        s = rng.choice(_DATE_FORMATS)(d)
        r = rng.random()
        if r < 0.15:
            s = s.lower()
        elif r < 0.25:
            s = s.upper()
        return {"image": None, "prompt": s, "answer": d.isoformat()}

    def score(self, preds, golds):
        return exact_match(preds, golds)


# --------------------------------------------------------------------------
# Task 2: printed text-line OCR  (image -> text, synthetic renderer)
# --------------------------------------------------------------------------

_WORDS = """TOTAL SUBTOTAL TAX CASH CHANGE CARD VISA DEBIT CREDIT BALANCE DUE AMOUNT
QTY ITEM PRICE DISCOUNT SAVINGS RECEIPT INVOICE ORDER DATE TIME STORE TEL THANK YOU
Milk Bread Eggs Butter Cheese Coffee Tea Sugar Rice Flour Apples Bananas Tomato Onion
Chicken Beef Water Juice Soap Paper Towels Batteries Charger Cable Shampoo Yogurt
Customer Copy Approved Auth Code Terminal Merchant Cashier Register Store Manager
Net Gross Unit Each Weight Return Policy Days With Original Receipt Member Points
Invoice Number Account Reference Payment Terms Due Date Bill To Ship To Description
the of and for with your from this that will have are not all per off new
""".split()


def _random_line(rng: random.Random) -> str:
    """Mix of receipt-ish phrases, numbers and pure noise.

    The random strings matter: with only real words the model learns to
    *guess* plausible words from the first letters instead of *reading*.
    """
    r = rng.random()
    if r < 0.35:
        n = rng.randint(1, 5)
        return " ".join(rng.choice(_WORDS) for _ in range(n))
    if r < 0.55:
        return f"{rng.choice(_WORDS)} {rng.choice(['$', '', 'EUR ', 'Rs '])}{rng.randint(0, 9999)}.{rng.randint(0, 99):02d}"
    if r < 0.65:
        return f"{rng.randint(1, 12):02d}/{rng.randint(1, 28):02d}/{rng.randint(1990, 2030)} {rng.randint(0, 23):02d}:{rng.randint(0, 59):02d}"
    if r < 0.75:
        return f"{rng.randint(1, 20)} x {rng.choice(_WORDS)} @ {rng.randint(0, 99)}.{rng.randint(0, 99):02d}"
    chars = string.ascii_letters + string.digits + string.punctuation + "    "
    return "".join(rng.choice(chars) for _ in range(rng.randint(1, 24))).strip() or "x"


def find_fonts(font_dir: str | None = None) -> list[str]:
    dirs = [font_dir] if font_dir else [
        "/usr/share/fonts", "/usr/local/share/fonts", os.path.expanduser("~/.fonts"),
        "/Library/Fonts", "/System/Library/Fonts", "C:/Windows/Fonts",
    ]
    paths = []
    for d in dirs:
        for ext in ("ttf", "otf", "TTF", "OTF"):
            paths += glob.glob(os.path.join(d, "**", f"*.{ext}"), recursive=True)
    return sorted(set(paths))


def _font_reads_ascii(path: str) -> bool:
    """Reject fonts that draw the same 'missing glyph' box for every letter."""
    from PIL import ImageFont
    try:
        f = ImageFont.truetype(path, 24)
        a, b = f.getmask("a"), f.getmask("b")
        return bytes(a) != bytes(b) and f.getbbox("W")[2] > f.getbbox("i")[2]
    except Exception:
        return False


class OCRTask:
    """32-pixel-high image of one printed text line -> its text."""

    name = "ocr"
    image_height = 32
    image_width = 384  # -> 96 image tokens
    max_answer_len = 40
    max_seq_len = 96 + 2 + 40 + 2

    def __init__(self, font_dir: str | None = None):
        self.fonts = [p for p in find_fonts(font_dir) if _font_reads_ascii(p)]
        if not self.fonts:
            raise RuntimeError("No usable .ttf/.otf fonts found; pass --font-dir")
        self._cache = {}

    def _font(self, path, size):
        from PIL import ImageFont
        key = (path, size)
        if key not in self._cache:
            self._cache[key] = ImageFont.truetype(path, size)
        return self._cache[key]

    def render(self, text: str, rng: random.Random) -> np.ndarray | None:
        from PIL import Image, ImageDraw, ImageFilter
        font = self._font(rng.choice(self.fonts), rng.randint(18, 40))
        l, t, r, b = font.getbbox(text)
        pad = rng.randint(1, 6)
        w, h = r - l + 2 * pad, b - t + 2 * pad
        fg, bg = rng.randint(0, 90), rng.randint(170, 255)
        if rng.random() < 0.1:  # occasional light-on-dark
            fg, bg = 255 - fg, 255 - bg
        img = Image.new("L", (w, h), bg)
        ImageDraw.Draw(img).text((pad - l, pad - t), text, font=font, fill=fg)
        if rng.random() < 0.3:
            img = img.rotate(rng.uniform(-2, 2), expand=True, fillcolor=bg)
        if rng.random() < 0.3:
            img = img.filter(ImageFilter.GaussianBlur(rng.uniform(0.3, 1.2)))
        H = self.image_height
        new_w = max(1, round(img.width * H / img.height * rng.uniform(0.85, 1.15)))
        if new_w > self.image_width:
            return None  # too long for the canvas; caller draws another line
        img = img.resize((new_w, H), Image.BILINEAR)
        arr = np.full((H, self.image_width), bg, dtype=np.float32)
        x0 = rng.randint(0, self.image_width - new_w) if rng.random() < 0.3 else 0
        arr[:, x0:x0 + new_w] = np.asarray(img, dtype=np.float32)
        if rng.random() < 0.5:
            arr += np.random.default_rng(rng.randrange(2**32)).normal(0, rng.uniform(2, 15), arr.shape)
        return arr.clip(0, 255).astype(np.uint8)

    def sample(self, rng: random.Random) -> dict:
        while True:
            text = _random_line(rng)[: self.max_answer_len].strip()
            img = self.render(text, rng) if text else None
            if img is not None:
                return {"image": img, "prompt": "", "answer": text}

    def score(self, preds, golds):
        return cer(preds, golds)


TASKS = {"dates": DatesTask, "ocr": OCRTask}


# --------------------------------------------------------------------------
# Examples -> tensors
# --------------------------------------------------------------------------

def image_to_tensor(img: np.ndarray) -> torch.Tensor:
    """uint8 (H, W), dark ink on light paper -> float (1, H, W), ink ~ +1, paper ~ 0."""
    x = 1.0 - torch.from_numpy(img).float() / 255.0
    return x[None]


def collate(examples: list[dict]) -> dict:
    """Training batch. Right-padded; loss only on answer bytes + EOS."""
    seqs, prefix_lens = [], []
    for ex in examples:
        prompt = [BOS] + encode(ex["prompt"]) + [SEP]
        seqs.append(prompt + encode(ex["answer"]) + [EOS])
        prefix_lens.append(len(prompt))
    T = max(len(s) for s in seqs) - 1
    idx = torch.full((len(seqs), T), PAD, dtype=torch.long)
    tgt = torch.full((len(seqs), T), -100, dtype=torch.long)
    for i, (s, p) in enumerate(zip(seqs, prefix_lens)):
        inp, out = s[:-1], s[1:]
        idx[i, : len(inp)] = torch.tensor(inp)
        tgt[i, : len(out)] = torch.tensor(out)
        tgt[i, : p - 1] = -100  # do not train on predicting the prompt
    batch = {"idx": idx, "targets": tgt, "prefix_len": torch.tensor(prefix_lens)}
    if examples[0]["image"] is not None:
        batch["image"] = torch.stack([image_to_tensor(ex["image"]) for ex in examples])
    return batch


def collate_prompts(examples: list[dict]) -> dict:
    """Inference batch: prompts only, LEFT-padded so all rows end together."""
    prompts = [[BOS] + encode(ex["prompt"]) + [SEP] for ex in examples]
    P = max(len(p) for p in prompts)
    idx = torch.full((len(prompts), P), PAD, dtype=torch.long)
    for i, p in enumerate(prompts):
        idx[i, P - len(p):] = torch.tensor(p)
    batch = {"idx": idx, "prefix_len": torch.full((len(prompts),), P)}
    if examples[0]["image"] is not None:
        batch["image"] = torch.stack([image_to_tensor(ex["image"]) for ex in examples])
    return batch


class StreamDataset(torch.utils.data.IterableDataset):
    """Infinite stream of fresh synthetic examples. Each worker gets its own seed."""

    def __init__(self, task, seed: int):
        self.task, self.seed = task, seed

    def __iter__(self):
        info = torch.utils.data.get_worker_info()
        rng = random.Random(self.seed * 1000 + (info.id if info else 0))
        while True:
            yield self.task.sample(rng)
