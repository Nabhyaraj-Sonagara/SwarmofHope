"""Facts about this device: a stable id, a display name, free memory and CPU count."""
from __future__ import annotations

import os
import platform
import socket
import time
import uuid


def data_dir() -> str:
    """Where SwarmofHope keeps models, the cache and the device id."""
    env = os.environ.get("SWARMOFHOPE_HOME")
    if env:
        return env
    if platform.system() == "Darwin":
        return os.path.expanduser("~/Library/Application Support/SwarmofHope")
    if platform.system() == "Windows":
        return os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "SwarmofHope")
    return os.path.join(os.environ.get("XDG_DATA_HOME", os.path.expanduser("~/.local/share")), "swarmofhope")


def device_id() -> str:
    """A random id made once per device and kept in the data folder."""
    path = os.path.join(data_dir(), "device-id")
    try:
        with open(path) as f:
            v = f.read().strip()
            if v:
                return v
    except OSError:
        pass
    v = uuid.uuid4().hex[:12]
    try:
        os.makedirs(data_dir(), exist_ok=True)
        with open(path, "w") as f:
            f.write(v)
    except OSError:
        pass
    return v


def device_name() -> str:
    name = socket.gethostname().split(".")[0] or "This device"
    return name


def platform_label() -> str:
    s = platform.system()
    if "ANDROID_ROOT" in os.environ or "TERMUX_VERSION" in os.environ:
        return "Android"
    return {"Darwin": "macOS"}.get(s, s or "Unknown")


def cpu_count() -> int:
    return os.cpu_count() or 1


def total_memory() -> int:
    """Total RAM in bytes (0 if unknown)."""
    try:
        if hasattr(os, "sysconf") and "SC_PHYS_PAGES" in os.sysconf_names:
            return os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
    except (ValueError, OSError):
        pass
    if platform.system() == "Windows":
        try:
            import ctypes

            class MS(ctypes.Structure):
                _fields_ = [("l", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong),
                            ("avail", ctypes.c_ulonglong), ("a", ctypes.c_ulonglong), ("b", ctypes.c_ulonglong),
                            ("c", ctypes.c_ulonglong), ("d", ctypes.c_ulonglong), ("e", ctypes.c_ulonglong)]
            m = MS()
            m.l = ctypes.sizeof(MS)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            return int(m.total)
        except Exception:
            return 0
    return 0


def free_memory() -> int:
    """Memory that a new process can use, in bytes. A careful estimate."""
    try:
        with open("/proc/meminfo") as f:
            info = {line.split(":")[0]: int(line.split()[1]) * 1024 for line in f}
        return info.get("MemAvailable", info.get("MemFree", 0))
    except OSError:
        pass
    if platform.system() == "Darwin":
        try:
            import subprocess

            out = subprocess.run(["vm_stat"], capture_output=True, text=True, timeout=2).stdout
            page = 16384 if "16384" in out.splitlines()[0] else 4096
            vals = {}
            for line in out.splitlines()[1:]:
                k, _, v = line.partition(":")
                vals[k.strip()] = int(v.strip().rstrip(".") or 0)
            pages = vals.get("Pages free", 0) + vals.get("Pages inactive", 0) + vals.get("Pages purgeable", 0)
            return pages * page
        except Exception:
            pass
    if platform.system() == "Windows":
        try:
            import ctypes

            class MS(ctypes.Structure):
                _fields_ = [("l", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong),
                            ("avail", ctypes.c_ulonglong), ("a", ctypes.c_ulonglong), ("b", ctypes.c_ulonglong),
                            ("c", ctypes.c_ulonglong), ("d", ctypes.c_ulonglong), ("e", ctypes.c_ulonglong)]
            m = MS()
            m.l = ctypes.sizeof(MS)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            return int(m.avail)
        except Exception:
            pass
    return total_memory() // 2


_LAN_CACHE: tuple[float, list[str]] = (0.0, [])


def lan_addresses() -> list[str]:
    """This device's addresses on the local network (best guess, no traffic is sent).

    The answer is kept for 30 s. A name lookup of this host can take many seconds on
    macOS, so it is used only when the route check finds nothing.
    """
    global _LAN_CACHE
    now = time.time()
    if _LAN_CACHE[1] and now - _LAN_CACHE[0] < 30:
        return list(_LAN_CACHE[1])
    out = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))  # no packet is sent for UDP connect
            ip = s.getsockname()[0]
            if ip and ip != "0.0.0.0":
                out.append(ip)
    except OSError:
        pass
    if not out:
        try:
            for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
                ip = info[4][0]
                if ip not in out and not ip.startswith("127."):
                    out.append(ip)
        except OSError:
            pass
    out = out or ["127.0.0.1"]
    _LAN_CACHE = (now, out)
    return list(out)
