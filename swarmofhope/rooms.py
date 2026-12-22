"""Rooms: a short code that lets other devices join this device's swarm.

A device runs models alone until it creates a room. The room code has 6 letters and digits
(no 0, O, 1 or I, so it is easy to read aloud). Other devices on the same network enter the
code to join: they find the room host by broadcast, and the host splits the model over them.

A 6-character code is short, so wrong codes are rate-limited (Throttle) on each device.

Two devices prove to each other that they know the code before anything else: see secure.py.
"""
from __future__ import annotations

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
