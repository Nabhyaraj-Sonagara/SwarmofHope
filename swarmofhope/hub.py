"""Download a model from Hugging Face into the models folder (no extra packages needed).

Only the files the swarm uses are fetched: config, tokenizer and .safetensors weights.
Set HF_TOKEN for gated models.
"""
from __future__ import annotations

import http.client
import json
import os
import re
import shutil
import time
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
        if os.path.exists(dest) and size and os.path.getsize(dest) == size and not _cut_short(dest):
            done += size
            continue
        url = f"{HF}/{repo}/resolve/main/{urllib.parse.quote(name)}"
        tmp = dest + ".part"
        base = done
        try:
            _fetch(url, tmp, size, lambda got: progress and progress(base + got, total))
        except BaseException:
            if os.path.exists(tmp):
                os.remove(tmp)
            raise
        if name.endswith(".safetensors") and _cut_short(tmp):
            os.remove(tmp)
            raise IOError(f"{name} came down shorter than its own header says. Try the download again.")
        os.replace(tmp, dest)
        done = base + os.path.getsize(dest)
    os.remove(marker)
    if progress:
        progress(total, total)
    return mid


def _cut_short(path: str) -> bool:
    from .weights import missing_bytes
    try:
        return missing_bytes(path) > 0
    except Exception:
        return True


def _fetch(url: str, tmp: str, size: int, progress, tries: int = 5) -> None:
    """Download url into tmp. A dropped connection goes on from where it stopped, up to `tries` times.

    Python's HTTP client ends a read quietly when the connection drops, so the length is checked here.
    """
    if os.path.exists(tmp):
        os.remove(tmp)  # a .part file from another run may be from another version of the file
    for attempt in range(tries):
        have = os.path.getsize(tmp) if os.path.exists(tmp) else 0
        req = _request(url)
        if have:
            req.add_header("Range", f"bytes={have}-")
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                if have and r.status != 206:  # the server sent the whole file again
                    have = 0
                expect = have + int(r.headers.get("Content-Length") or 0) if r.headers.get("Content-Length") else 0
                with open(tmp, "ab" if have else "wb") as f:
                    while True:
                        chunk = r.read(1 << 20)
                        if not chunk:
                            break
                        f.write(chunk)
                        have += len(chunk)
                        progress(have)
        except (OSError, http.client.HTTPException) as e:
            if attempt == tries - 1:
                raise IOError(f"the download stopped at {have / 2**20:.0f} MB: {e}") from e
            time.sleep(min(2 ** attempt, 10))
            continue
        want = size or expect
        if not want or have >= want:
            if size and have != size:
                raise IOError(f"got {have} bytes of {os.path.basename(tmp)[:-5]}, expected {size}")
            return
        time.sleep(min(2 ** attempt, 10))
    raise IOError(f"the download kept stopping part way ({have / 2**20:.0f} of {want / 2**20:.0f} MB)")


def remove(models_dir: str, mid: str) -> None:
    folder = os.path.abspath(os.path.join(models_dir, mid))
    if os.path.dirname(folder) == os.path.abspath(models_dir) and os.path.isdir(folder):
        shutil.rmtree(folder)
