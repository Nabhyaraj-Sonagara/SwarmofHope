"""Read only the tensors a node needs from a Hugging Face model folder.

This reader needs only numpy, so it also runs on an Android phone in Termux.
It reads .safetensors files (one file, or many files with an index) and
converts bfloat16 and float16 weights to float32.
"""
from __future__ import annotations

import json
import os
import struct
import threading

import numpy as np

_NP_DTYPES = {
    "F32": np.float32,
    "F16": np.float16,
    "F64": np.float64,
    "I64": np.int64,
    "I32": np.int32,
    "I8": np.int8,
    "U8": np.uint8,
}


def _read_header(path: str) -> tuple[dict, int]:
    with open(path, "rb") as f:
        (n,) = struct.unpack("<Q", f.read(8))
        header = json.loads(f.read(n))
    header.pop("__metadata__", None)
    return header, 8 + n


class IncompleteModel(ValueError):
    """A .safetensors file is shorter than its own header says: the download stopped part way."""


def missing_bytes(path: str) -> int:
    """How many bytes the .safetensors file at path lacks (0 when it is whole)."""
    header, start = _read_header(path)
    need = start + max((info["data_offsets"][1] for info in header.values()), default=0)
    return max(0, need - os.path.getsize(path))


_checked: dict[str, tuple[tuple, bool]] = {}  # file -> ((size, mtime), cut short?)


def incomplete_files(model_dir: str) -> list[str]:
    """The .safetensors files in model_dir that are cut short (or cannot be read at all)."""
    bad = []
    for name in sorted(os.listdir(model_dir)):
        if not name.endswith(".safetensors"):
            continue
        path = os.path.join(model_dir, name)
        try:
            st = os.stat(path)
            sig = (st.st_size, st.st_mtime_ns)
            if path in _checked and _checked[path][0] == sig:
                short = _checked[path][1]
            else:
                short = missing_bytes(path) > 0
                _checked[path] = (sig, short)
        except (OSError, ValueError, KeyError, struct.error):
            short = True
        if short:
            bad.append(name)
    index_path = os.path.join(model_dir, "model.safetensors.index.json")
    if os.path.exists(index_path):
        try:
            with open(index_path) as f:
                listed = set(json.load(f)["weight_map"].values())
            bad += sorted(n for n in listed if not os.path.exists(os.path.join(model_dir, n)))
        except (OSError, ValueError, KeyError):
            bad.append("model.safetensors.index.json")
    return bad


def _incomplete(model_dir: str, name: str, have: int, need: int) -> IncompleteModel:
    model = os.path.basename(os.path.normpath(model_dir))
    size = f" ({have / 2**20:.0f} of {need / 2**20:.0f} MB)" if need else ""
    return IncompleteModel(f"{name} of {model} is incomplete{size}: the download stopped part way. "
                           "Download the model again to finish it.")


class WeightStore:
    """Index of every tensor in a model folder. Loads tensors on request."""

    def __init__(self, model_dir: str):
        self.model_dir = model_dir
        index_path = os.path.join(model_dir, "model.safetensors.index.json")
        if os.path.exists(index_path):
            with open(index_path) as f:
                files = sorted(set(json.load(f)["weight_map"].values()))
        else:
            files = [n for n in os.listdir(model_dir) if n.endswith(".safetensors")]
        if not files:
            raise FileNotFoundError(f"no .safetensors files in {model_dir}")
        self._where: dict[str, tuple[str, dict, int]] = {}
        for name in files:
            path = os.path.join(model_dir, name)
            if not os.path.exists(path):
                raise IncompleteModel(f"{name} is missing from {os.path.basename(os.path.normpath(model_dir))}. "
                                      "Download the model again to finish it.")
            try:
                header, start = _read_header(path)
            except (ValueError, struct.error) as e:
                raise _incomplete(model_dir, name, os.path.getsize(path), 0) from e
            need = start + max((info["data_offsets"][1] for info in header.values()), default=0)
            if os.path.getsize(path) < need:
                raise _incomplete(model_dir, name, os.path.getsize(path), need)
            for tensor_name, info in header.items():
                self._where[tensor_name] = (path, info, start)

    def close(self) -> None:
        pass  # files open for each read

    def names(self) -> list[str]:
        return list(self._where)

    def __contains__(self, name: str) -> bool:
        return name in self._where

    def nbytes(self, name: str) -> int:
        _, info, _ = self._where[name]
        a, b = info["data_offsets"]
        return b - a

    def get(self, name: str) -> np.ndarray:
        """Return the tensor as a float32 (or integer) numpy array."""
        path, info, start = self._where[name]
        a, b = info["data_offsets"]
        with open(path, "rb") as f:
            f.seek(start + a)
            raw = f.read(b - a)
        if len(raw) != b - a:
            raise _incomplete(self.model_dir, os.path.basename(path), os.path.getsize(path),
                              start + b)
        return decode(raw, info["dtype"], info["shape"], name)

    def index(self) -> dict:
        """Where each tensor is: file name, byte offset in that file, length, dtype, shape.

        The coordinator sends this to workers, so they can fetch only their tensors over HTTP.
        """
        out = {}
        for name, (path, info, start) in self._where.items():
            a, b = info["data_offsets"]
            out[name] = {"file": os.path.basename(path), "offset": start + a, "length": b - a,
                         "dtype": info["dtype"], "shape": info["shape"]}
        return out

    def dtype(self, name: str) -> str:
        return self._where[name][1]["dtype"]

    def shape(self, name: str) -> list[int]:
        return list(self._where[name][1]["shape"])


def decode(raw: bytes, dtype: str, shape: list[int], name: str = "") -> np.ndarray:
    """Turn the raw bytes of one safetensors tensor into a numpy array (floats become float32)."""
    if dtype == "BF16":
        u16 = np.frombuffer(raw, dtype=np.uint16)
        arr = (u16.astype(np.uint32) << 16).view(np.float32)
    elif dtype in _NP_DTYPES:
        arr = np.frombuffer(raw, dtype=_NP_DTYPES[dtype])
    else:
        raise ValueError(f"unsupported dtype {dtype} for {name}")
    arr = arr.reshape(shape)
    if arr.dtype in (np.float16, np.float64):
        arr = arr.astype(np.float32)
    return arr.copy() if not arr.flags.writeable else arr


class RemoteWeightStore:
    """Fetch single tensors from a coordinator over HTTPS (byte ranges), with a disk cache.

    A worker uses this, so only the coordinator has to download the whole model.
    """

    def __init__(self, base_url: str, index: dict, cache_dir: str | None = None, token: str = "",
                 pin: str = ""):
        self.base_url = base_url.rstrip("/")
        self._index = index
        self.cache_dir = cache_dir
        self.token = token
        self.pin = pin  # fingerprint of the coordinator's certificate (secure.py)
        self._conn = None  # one connection for all tensors
        self._lock = threading.Lock()
        self.fetched_bytes = 0
        if cache_dir:
            os.makedirs(cache_dir, exist_ok=True)

    def names(self) -> list[str]:
        return list(self._index)

    def __contains__(self, name: str) -> bool:
        return name in self._index

    def nbytes(self, name: str) -> int:
        return self._index[name]["length"]

    def _cache_path(self, name: str) -> str | None:
        if not self.cache_dir:
            return None
        e = self._index[name]
        safe = name.replace("/", "_")
        return os.path.join(self.cache_dir, f"{safe}.{e['file']}.{e['offset']}.{e['length']}.bin")

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    def _fetch(self, path: str, headers: dict) -> bytes:
        import http.client
        import urllib.parse

        from . import secure

        if not self.pin:
            raise IOError("this app does not send weights encrypted. Update Swarm of Hope on it.")
        with self._lock:
            for attempt in (0, 1):
                try:
                    if self._conn is None:
                        u = urllib.parse.urlsplit(self.base_url)
                        self._conn = secure.HTTPS(u.hostname, u.port or 8470, timeout=120, pin=self.pin)
                    self._conn.request("GET", path, headers=headers)
                    r = self._conn.getresponse()
                    raw = r.read()
                    if r.status not in (200, 206):
                        raise IOError(f"HTTP {r.status} for {path}")
                    return raw
                except (http.client.HTTPException, ConnectionError) as e:  # the kept connection closed: once more
                    self._conn.close()
                    self._conn = None
                    if attempt or isinstance(e, secure.WrongCode):
                        raise IOError(str(e) or type(e).__name__) from e
                except OSError:
                    self._conn.close()
                    self._conn = None
                    raise
        raise AssertionError("unreachable")

    def get(self, name: str) -> np.ndarray:
        import urllib.parse

        e = self._index[name]
        cache = self._cache_path(name)
        raw = None
        if cache and os.path.exists(cache) and os.path.getsize(cache) == e["length"]:
            with open(cache, "rb") as f:
                raw = f.read()
        if raw is None:
            raw = self._fetch(f"{urllib.parse.urlsplit(self.base_url).path}/{urllib.parse.quote(e['file'])}", {
                "Range": f"bytes={e['offset']}-{e['offset'] + e['length'] - 1}",
                "X-Swarm-Code": self.token,
            })
            if len(raw) != e["length"]:
                raise IOError(f"{name}: got {len(raw)} bytes, expected {e['length']}")
            self.fetched_bytes += len(raw)
            if cache:
                # Two loads can run at once (a new split while the old one still loads): a file each.
                tmp = f"{cache}.{os.getpid()}-{threading.get_ident()}.part"
                with open(tmp, "wb") as f:
                    f.write(raw)
                os.replace(tmp, cache)
        return decode(raw, e["dtype"], e["shape"], name)
