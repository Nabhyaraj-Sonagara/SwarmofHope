"""Rooms: a short code that lets other devices join this device's swarm.

A device runs models alone until it creates a room. The room code has 6 letters and digits
(no 0, O, 1 or I, so it is easy to read aloud). Other devices on the same network enter the
code to join: they find the room host by broadcast, and the host splits the model over them.

A 6-character code is short, so wrong codes are rate-limited (Throttle) on each device.

A member sends the code only to a host that has proved that it knows the code (room_key, proof):
the member sends a random nonce, the host answers HMAC(K, nonce), K = PBKDF2(code, host id).
The slow key makes it too slow to find the code from one proof.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import threading
import time

ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
LENGTH = 6
_CODE_RE = re.compile(r"^[A-Z0-9]{6}$")


def new_code() -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(LENGTH))


def normalize(code: str) -> str:
    """'k7q-2pm ' -> 'K7Q2PM'. Raises ValueError when it is not a room code."""
    c = re.sub(r"[\s-]", "", str(code or "")).upper()
    if not _CODE_RE.match(c):
        raise ValueError("A room code has 6 letters and digits, for example K7Q2PM.")
    return c


KEY_ROUNDS = 200_000
_keys: dict[tuple[str, str], bytes] = {}
_keys_lock = threading.Lock()


def room_key(code: str, host_id: str) -> bytes:
    """The slow key for one room and one host. About 0.1 s the first time, then kept."""
    k = (code, host_id)
    with _keys_lock:
        if k in _keys:
            return _keys[k]
    key = hashlib.pbkdf2_hmac("sha256", code.encode(), b"swarmofhope-room:" + host_id.encode(), KEY_ROUNDS)
    with _keys_lock:
        if len(_keys) > 256:
            _keys.clear()
        _keys[k] = key
    return key


def proof(code: str, host_id: str, nonce: str) -> str:
    return hmac.new(room_key(code, host_id), nonce.encode(), hashlib.sha256).hexdigest()


def proof_ok(code: str, host_id: str, nonce: str, given: str) -> bool:
    return hmac.compare_digest(proof(code, host_id, nonce), str(given or ""))


def is_code(code: str) -> bool:
    try:
        normalize(code)
        return True
    except ValueError:
        return False


class Throttle:
    """Count wrong codes per address. After `limit` wrong codes in `window` seconds, refuse that
    address for `block` seconds. Guessing a 6-character code is then far too slow."""

    def __init__(self, limit: int = 10, window: float = 60.0, block: float = 120.0):
        self.limit, self.window, self.block = limit, window, block
        self._fails: dict[str, list[float]] = {}
        self._blocked: dict[str, float] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _exempt(addr: str) -> bool:
        return addr.startswith("127.") or addr in ("::1", "::ffff:127.0.0.1")

    def blocked(self, addr: str) -> bool:
        if self._exempt(addr):
            return False
        with self._lock:
            until = self._blocked.get(addr, 0)
            if until and until < time.time():
                self._blocked.pop(addr, None)
                return False
            return bool(until)

    def fail(self, addr: str) -> None:
        if self._exempt(addr):
            return
        now = time.time()
        with self._lock:
            fails = [t for t in self._fails.get(addr, []) if now - t < self.window] + [now]
            self._fails[addr] = fails
            if len(fails) >= self.limit:
                self._blocked[addr] = now + self.block
                self._fails.pop(addr, None)
            if len(self._fails) > 4096:  # keep memory small
                self._fails.clear()
