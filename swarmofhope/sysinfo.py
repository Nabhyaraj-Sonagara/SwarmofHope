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


# ---------------------------------------------------------------------------- power, load and heat
POWER_CACHE_S = 10.0
_POWER: dict = {"t": 0.0, "value": None}
_CPU_PREV: dict = {}


def _read(path: str) -> str:
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return ""


def _battery_linux() -> tuple:
    """(percent, charging) from /sys/class/power_supply, or (None, None) when there is no battery."""
    base = "/sys/class/power_supply"
    try:
        names = sorted(os.listdir(base))
    except OSError:
        names = []
    on_ac = None
    for n in names:
        kind = _read(os.path.join(base, n, "type")).lower()
        if kind == "mains" and _read(os.path.join(base, n, "online")) == "1":
            on_ac = True
    for n in names:
        kind = _read(os.path.join(base, n, "type")).lower()
        cap = _read(os.path.join(base, n, "capacity"))
        if kind == "battery" and cap.isdigit():
            status = _read(os.path.join(base, n, "status")).lower()
            charging = status in ("charging", "full") or (on_ac is True and status != "discharging")
            return int(cap), charging
    if "TERMUX_VERSION" in os.environ:  # Android 8+ hides /sys from apps; Termux:API can tell
        try:
            import json
            import shutil
            import subprocess

            if shutil.which("termux-battery-status"):
                out = subprocess.run(["termux-battery-status"], capture_output=True, text=True, timeout=5).stdout
                b = json.loads(out)
                return int(b["percentage"]), str(b.get("status", "")).upper() in ("CHARGING", "FULL")
        except Exception:
            pass
    return None, None


def _battery_mac() -> tuple:
    import subprocess

    try:
        out = subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True, timeout=3).stdout
    except Exception:
        return None, None
    for line in out.splitlines():
        if "InternalBattery" in line and "%" in line:
            pct = line.split("\t")[-1].split("%")[0].strip().split()[-1]
            state = line.split(";")[1].strip().lower() if ";" in line else ""
            on_ac = "'AC Power'" in out
            charging = state in ("charging", "charged", "finishing charge") or (on_ac and state != "discharging")
            try:
                return int(pct), charging
            except ValueError:
                return None, None
    return None, None  # a desktop Mac: no battery


def _battery_windows() -> tuple:
    try:
        import ctypes

        class SPS(ctypes.Structure):
            _fields_ = [("ac", ctypes.c_ubyte), ("flag", ctypes.c_ubyte), ("pct", ctypes.c_ubyte),
                        ("saver", ctypes.c_ubyte), ("life", ctypes.c_ulong), ("full", ctypes.c_ulong)]
        s = SPS()
        if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(s)):
            return None, None
        if s.flag & 128 or s.pct == 255:  # 128: no system battery
            return None, None
        return int(s.pct), s.ac == 1
    except Exception:
        return None, None


def _cpu_times() -> tuple:
    """(busy, total) CPU time of the whole system, in any unit; (None, None) if unknown."""
    if os.path.exists("/proc/stat"):
        line = _read("/proc/stat").split("\n", 1)[0]
        parts = line.split()
        if parts and parts[0] == "cpu":
            v = [int(x) for x in parts[1:]]
            idle = v[3] + (v[4] if len(v) > 4 else 0)
            return sum(v) - idle, sum(v)
    if platform.system() == "Windows":
        try:
            import ctypes

            idle, kernel, user = (ctypes.c_ulonglong() for _ in range(3))
            if ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
                total = kernel.value + user.value  # kernel time includes idle time
                return total - idle.value, total
        except Exception:
            pass
    return None, None


def other_load() -> float | None:
    """How busy the CPUs are with work that is not this app, from 0 (free) to 1 (full).

    The swarm's own compute is not counted, so a device does not lose layers only because
    it works for the swarm.
    """
    now = time.monotonic()
    own = time.process_time()
    busy, total = _cpu_times()
    prev = dict(_CPU_PREV)
    _CPU_PREV.update(t=now, own=own, busy=busy, total=total)
    if busy is not None and prev.get("busy") is not None and total > prev["total"]:
        wall = now - prev["t"]
        share = (busy - prev["busy"]) / (total - prev["total"])  # 0..1 of all CPUs
        own_share = (own - prev["own"]) / max(wall, 1e-6) / cpu_count()
        return round(min(max(share - own_share, 0.0), 1.0), 3)
    if hasattr(os, "getloadavg") and busy is None:  # macOS: a 1-minute average, the swarm's work included
        try:
            return round(min(os.getloadavg()[0] / cpu_count(), 1.0), 3)
        except OSError:
            return None
    return None


def cpu_temp() -> tuple:
    """(degrees C or None, hot: bool). Hot means the CPU slows itself to cool down, or is near that."""
    if platform.system() == "Darwin":
        import subprocess

        try:
            out = subprocess.run(["pmset", "-g", "therm"], capture_output=True, text=True, timeout=3).stdout
            for line in out.splitlines():
                if "CPU_Speed_Limit" in line:
                    return None, int(line.split("=")[1].strip()) < 100
        except Exception:
            pass
        return None, False
    temps = []
    base = "/sys/class/thermal"
    try:
        for n in os.listdir(base):
            if n.startswith("thermal_zone"):
                t = _read(os.path.join(base, n, "temp"))
                if t.lstrip("-").isdigit():
                    c = int(t) / 1000 if abs(int(t)) > 200 else int(t)
                    if 0 < c < 130:
                        temps.append(c)
    except OSError:
        pass
    if temps:
        hot = max(temps)
        return round(hot, 1), hot >= 85
    return None, False


def power(force: bool = False) -> dict:
    """Battery, charger, CPU load from other work, and heat. Kept for 10 s (some checks start a program).

    battery is None on a device without a battery (most desktops). Then only the load and heat count.
    """
    now = time.monotonic()
    if not force and _POWER["value"] is not None and now - _POWER["t"] < POWER_CACHE_S:
        return dict(_POWER["value"])
    system = platform.system()
    if system == "Darwin":
        battery, charging = _battery_mac()
    elif system == "Windows":
        battery, charging = _battery_windows()
    else:
        battery, charging = _battery_linux()
    temp, hot = cpu_temp()
    value = {"battery": battery, "charging": charging, "load": other_load(), "temp_c": temp, "hot": hot}
    _POWER.update(t=now, value=value)
    return dict(value)
