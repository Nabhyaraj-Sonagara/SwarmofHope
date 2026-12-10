"""Download a model from Hugging Face into the models folder (no extra packages needed).

Only the files the swarm uses are fetched: config, tokenizer and .safetensors weights.
Set HF_TOKEN for gated models.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import urllib.parse
import urllib.request

HF = os.environ.get("HF_ENDPOINT", "https://huggingface.co").rstrip("/")
WANTED = re.compile(r"^(config\.json|generation_config\.json|tokenizer\.json|tokenizer_config\.json|"
                    r"special_tokens_map\.json|model\.safetensors\.index\.json|[^/]*\.safetensors)$")

SUGGESTED = [
    {"repo": "HuggingFaceTB/SmolLM2-360M-Instruct", "note": "Smallest. About 1.5 GB of memory in total."},
    {"repo": "Qwen/Qwen2.5-0.5B-Instruct", "note": "Small and good. About 2.5 GB of memory in total."},
    {"repo": "Qwen/Qwen2.5-1.5B-Instruct", "note": "Better answers. About 6.5 GB of memory in total."},
    {"repo": "Qwen/Qwen2.5-3B-Instruct", "note": "Needs a swarm. About 13 GB of memory in total."},
]


def model_id(repo: str) -> str:
    return repo.replace("/", "--")


def _request(url: str) -> urllib.request.Request:
    headers = {"User-Agent": "swarmofhope"}
    token = os.environ.get("HF_TOKEN") or os.environ.get("HUGGING_FACE_HUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return urllib.request.Request(url, headers=headers)


def check_repo(repo: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9][\w.-]*/[\w.-]+", repo):
        raise ValueError("Write the model as owner/name, for example Qwen/Qwen2.5-0.5B-Instruct")
    return repo


def list_files(repo: str) -> list[tuple[str, int]]:
    url = f"{HF}/api/models/{urllib.parse.quote(repo, safe='/')}/tree/main"
    with urllib.request.urlopen(_request(url), timeout=30) as r:
        items = json.load(r)
    return [(i["path"], int(i.get("size", 0))) for i in items if i.get("type") == "file" and WANTED.match(i["path"])]


def download(repo: str, models_dir: str, progress=None) -> str:
    """Download repo into models_dir/<owner--name>. progress(done_bytes, total_bytes). Returns the model id."""
    check_repo(repo)
    files = list_files(repo)
    names = [f for f, _ in files]
    if "config.json" not in names:
        raise ValueError(f"{repo} has no config.json")
    with urllib.request.urlopen(_request(f"{HF}/{repo}/resolve/main/config.json"), timeout=30) as r:
        cfg = json.load(r)
    if cfg.get("model_type") not in ("llama", "qwen2"):
        raise ValueError(f"{repo} is a {cfg.get('model_type')!r} model. Swarm of Hope runs Llama and Qwen2 models.")
    if not any(n.endswith(".safetensors") for n in names):
        raise ValueError(f"{repo} has no .safetensors weights")
    mid = model_id(repo)
    folder = os.path.join(models_dir, mid)
    os.makedirs(folder, exist_ok=True)
    marker = os.path.join(folder, ".partial")
    open(marker, "w").close()
    total = sum(s for _, s in files) or 1
    done = 0
    for name, size in files:
        dest = os.path.join(folder, name)
        if os.path.exists(dest) and size and os.path.getsize(dest) == size:
            done += size
            continue
        url = f"{HF}/{repo}/resolve/main/{urllib.parse.quote(name)}"
        tmp = dest + ".part"
        with urllib.request.urlopen(_request(url), timeout=60) as r, open(tmp, "wb") as f:
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)
        os.replace(tmp, dest)
    os.remove(marker)
    if progress:
        progress(total, total)
    return mid


def remove(models_dir: str, mid: str) -> None:
    folder = os.path.abspath(os.path.join(models_dir, mid))
    if os.path.dirname(folder) == os.path.abspath(models_dir) and os.path.isdir(folder):
        shutil.rmtree(folder)
