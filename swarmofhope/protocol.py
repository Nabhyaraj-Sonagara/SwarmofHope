"""Wire format between the coordinator and the sub-network nodes.

Each message is:  4-byte length of header | JSON header | 4-byte length of payload | payload
The payload is the raw bytes of one numpy array, described by the header
("dtype" and "shape"). In decode, one hop moves hidden_size floats only
(3.5 KB for Qwen2.5-0.5B), so ordinary Wi-Fi is enough.
"""
from __future__ import annotations

import json
import socket
import struct

import numpy as np

MAX_HEADER = 1 << 20
MAX_PAYLOAD = 1 << 30


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray(n)
    view = memoryview(buf)
    got = 0
    while got < n:
        k = sock.recv_into(view[got:], n - got)
        if k == 0:
            raise ConnectionError("connection closed")
        got += k
    return bytes(buf)


def send(sock: socket.socket, header: dict, array: np.ndarray | None = None) -> None:
    payload = b""
    if array is not None:
        array = np.ascontiguousarray(array)
        header = dict(header, dtype=str(array.dtype), shape=list(array.shape))
        payload = array.tobytes()
    h = json.dumps(header).encode()
    sock.sendall(struct.pack("<I", len(h)) + h + struct.pack("<I", len(payload)) + payload)


def recv(sock: socket.socket) -> tuple[dict, np.ndarray | None]:
    (hn,) = struct.unpack("<I", _recv_exact(sock, 4))
    if hn > MAX_HEADER:
        raise ValueError("header too large")
    header = json.loads(_recv_exact(sock, hn))
    (pn,) = struct.unpack("<I", _recv_exact(sock, 4))
    if pn > MAX_PAYLOAD:
        raise ValueError("payload too large")
    array = None
    if pn:
        dtype = np.dtype(header["dtype"])
        if dtype.kind not in "fiu":
            raise ValueError(f"refused dtype {dtype}")
        array = np.frombuffer(_recv_exact(sock, pn), dtype=dtype).reshape(header["shape"])
    return header, array


def parse_addr(text: str, default_host: str = "127.0.0.1") -> tuple[str, int]:
    host, _, port = text.rpartition(":")
    return (host or default_host), int(port)
