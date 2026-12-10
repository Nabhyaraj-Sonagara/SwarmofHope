"""Finding devices on the local network (IPv4 UDP broadcast on port 47474).

Two kinds of beacon go out every 2 seconds:
  * workers say "worker here, my TCP port is 7100": the app connects to them;
  * apps say "app here, my web port is 8470": a worker that hears one prints it,
    and joins it over HTTP when it has the group code.

Each beacon goes to 255.255.255.255 and to the subnet broadcast address of each
LAN address (x.y.z.255), because some systems send 255.255.255.255 on one
interface only. Nothing here works on IPv6-only networks, or on Wi-Fi with
client isolation (common on school, office and hotel networks). There, add
devices by address (`swarmofhope worker --join <app-address>:8470`).
"""
from __future__ import annotations

import json
import platform
import socket
import time

from . import sysinfo

DISCOVERY_PORT = 47474


def broadcast_targets() -> list[str]:
    out = ["255.255.255.255"]
    for ip in sysinfo.lan_addresses():
        if ip.startswith("127.") or ip.count(".") != 3:
            continue
        b = ip.rsplit(".", 1)[0] + ".255"
        if b not in out:
            out.append(b)
    return out


def sender() -> socket.socket:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    return s


def send(sock: socket.socket, msg: dict) -> str:
    """Send one beacon to every target. Return "" if at least one send worked, else the last error."""
    data = json.dumps(msg).encode()
    err, ok = "", False
    for t in broadcast_targets():
        try:
            sock.sendto(data, (t, DISCOVERY_PORT))
            ok = True
        except OSError as e:
            err = f"{t}: {e}"
    return "" if ok else err


def listener() -> socket.socket:
    """A socket that receives beacons. Several programs on one device can listen at once."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    if hasattr(socket, "SO_REUSEPORT"):
        try:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        except OSError:
            pass
    s.bind(("", DISCOVERY_PORT))
    s.settimeout(1.0)
    return s


def parse(raw: bytes) -> dict | None:
    try:
        msg = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(msg, dict) or msg.get("app") != "swarmofhope" or msg.get("kind") not in ("worker", "app"):
        return None
    return msg


def hint() -> str:
    s = platform.system()
    if s == "Darwin":
        return ("On macOS, allow Local Network access: System Settings > Privacy & Security > Local Network, "
                "turn on the app you started Swarm of Hope from (Terminal or Swarm of Hope). If the firewall is on, "
                "allow incoming connections for it too.")
    if s == "Windows":
        return "On Windows, allow Python (or Swarm of Hope) through Windows Defender Firewall on private networks."
    return "Check that the firewall allows UDP port 47474 and TCP ports 7100 and 8470."


def doctor_main(argv: list[str] | None = None) -> int:
    """`swarmofhope doctor`: check if this device can find others on this network."""
    import argparse
    import uuid

    ap = argparse.ArgumentParser(prog="swarmofhope doctor", description="Check device discovery on this network.")
    ap.add_argument("--seconds", type=float, default=8.0)
    args = ap.parse_args(argv)

    print("Swarm of Hope network check (IPv4 broadcast, UDP port 47474)\n")
    lan = [ip for ip in sysinfo.lan_addresses() if not ip.startswith("127.")]
    print("1. This device's LAN address:", ", ".join(lan) if lan else "NONE (not on a network?)")
    print("   Broadcast targets:", ", ".join(broadcast_targets()))
    try:
        ls = listener()
        print("2. Listening on UDP 47474: OK")
    except OSError as e:
        print(f"2. Listening on UDP 47474: FAILED ({e})")
        print("\n" + hint())
        return 1
    token = uuid.uuid4().hex
    err = send(sender(), {"app": "swarmofhope", "kind": "doctor", "token": token})
    print("3. Sending a broadcast:", "OK" if not err else f"FAILED ({err})")
    print(f"4. Listening for {args.seconds:.0f} s for apps and workers...")
    heard_self, seen = False, {}
    end = time.time() + args.seconds
    while time.time() < end:
        try:
            raw, (ip, _) = ls.recvfrom(4096)
        except socket.timeout:
            continue
        except OSError:
            break
        try:
            msg = json.loads(raw)
        except ValueError:
            continue
        if msg.get("token") == token:
            heard_self = True
            continue
        m = parse(raw)
        if m and m.get("id") not in seen:
            seen[m.get("id")] = (m["kind"], m.get("name", "?"), ip, m.get("port") or m.get("http_port"))
            print(f"   found {m['kind']} '{m.get('name', '?')}' at {ip}:{m.get('port') or m.get('http_port')}")
    print("   own broadcast came back:", "yes" if heard_self else "no")
    print()
    if seen:
        print("RESULT: discovery works on this network.")
        return 0
    if err or not heard_self:
        print("RESULT: this device cannot send or receive broadcasts.")
        print(hint())
    else:
        print("RESULT: this device works, but heard no other Swarm of Hope device.")
        print("  - Start `swarmofhope worker` (or the app) on the other device, on the same Wi-Fi.")
        print("  - Some Wi-Fi networks (school, office, hotel, phone hotspots) block devices from seeing each other.")
        print("    Then join by address: swarmofhope worker --join <app-address>:8470 --code <group-code>")
        print("  - " + hint())
    return 1
