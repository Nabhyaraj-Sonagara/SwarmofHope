"""Command line.

    swarmofhope                      start the app (coordinator + web app) and open it
    swarmofhope app --no-browser     the same, without opening a browser
    swarmofhope worker               lend this device to a swarm (phones, laptops, desktops)
    swarmofhope download Qwen/Qwen2.5-0.5B-Instruct
    swarmofhope selftest             check this install with a tiny built-in model
    swarmofhope doctor               check if this device can find others on this network
    swarmofhope node | client | plan the stage 1 tools (fixed layer ranges, no app)
"""
from __future__ import annotations

import argparse
import os
import sys
import time
import webbrowser


def app_main(argv: list[str]) -> None:
    from . import __version__, sysinfo
    from .coordinator import Coordinator
    from .server import DEFAULT_HTTP_PORT, serve

    ap = argparse.ArgumentParser(prog="swarmofhope app", description="Start the SwarmofHope app on this device.")
    ap.add_argument("--port", type=int, default=DEFAULT_HTTP_PORT)
    ap.add_argument("--host", default="0.0.0.0", help="0.0.0.0 lets phones and tablets on this network open the app")
    ap.add_argument("--models", default=os.path.join(sysinfo.data_dir(), "models"))
    ap.add_argument("--code", default=os.environ.get("SWARMOFHOPE_CODE", ""), help="group code (default: a new one)")
    ap.add_argument("--no-lend", action="store_true", help="do not hold layers on this device")
    ap.add_argument("--new-room", action="store_true", help="open a new room: other devices join with its code")
    ap.add_argument("--room", default="", help="join the room with this code (6 letters and digits)")
    ap.add_argument("--leave-room", action="store_true", help="leave the room and run models alone")
    ap.add_argument("--max-mem", type=float, default=0, help="most memory this device lends, in GB")
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args(argv)
    code = args.code or _saved_code()
    coord = Coordinator(args.models, code=code, lend_local=not args.no_lend, local_max_mem=int(args.max_mem * 2**30),
                        state_dir=sysinfo.data_dir())
    srv = serve(coord, args.host, args.port)
    coord.start()
    try:
        if args.leave_room:
            coord.leave_room()
        if args.new_room:
            coord.create_room()
        elif args.room:
            coord.join_room(args.room)
    except ValueError as e:
        ap.error(str(e))
    port = srv.server_address[1]
    url = f"http://127.0.0.1:{port}/"
    print(f"SwarmofHope {__version__} is running: {url}", flush=True)
    for ip in sysinfo.lan_addresses():
        if not ip.startswith("127."):
            print(f"  on a phone or tablet on this network: http://{ip}:{port}/?code={coord.code}")
            break
    room = coord.room_info()
    if room and room["role"] == "host":
        print(f"  room {room['code']} is open. On other devices on this network, enter this code in the app,")
        print(f"  or run: swarmofhope worker --room {room['code']}")
    elif room:
        print(f"  this device is in room {room['code']}: it lends its memory to the room host.")
    else:
        print("  no room: this device runs models alone. Use --new-room to let other devices join.")
    if not args.no_browser:
        webbrowser.open(url)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        coord.stop()


def _saved_code() -> str:
    """Keep the same group code between starts, so saved links on phones keep working."""
    import uuid

    from . import sysinfo

    path = os.path.join(sysinfo.data_dir(), "group-code")
    try:
        with open(path) as f:
            v = f.read().strip()
            if v:
                return v
    except OSError:
        pass
    v = uuid.uuid4().hex[:8]
    try:
        os.makedirs(sysinfo.data_dir(), exist_ok=True)
        with open(path, "w") as f:
            f.write(v)
        os.chmod(path, 0o600)
    except OSError:
        pass
    return v


def download_main(argv: list[str]) -> None:
    from . import hub, sysinfo

    ap = argparse.ArgumentParser(prog="swarmofhope download")
    ap.add_argument("repo", help="Hugging Face model, for example Qwen/Qwen2.5-0.5B-Instruct")
    ap.add_argument("--models", default=os.path.join(sysinfo.data_dir(), "models"))
    args = ap.parse_args(argv)

    def prog(done, total):
        sys.stdout.write(f"\r{done / 2**20:8.1f} of {total / 2**20:.1f} MB")
        sys.stdout.flush()

    mid = hub.download(args.repo, args.models, prog)
    print(f"\nSaved as {mid} in {args.models}")


def main() -> None:
    argv = sys.argv[1:]
    if argv[:1] in (["--version"], ["-V"]):
        argv = ["version"]
    cmd = argv[0] if argv and not argv[0].startswith("-") else "app"
    rest = argv[1:] if argv and not argv[0].startswith("-") else argv
    if cmd == "app":
        app_main(rest)
    elif cmd == "worker":
        from .worker import main as m
        m(rest)
    elif cmd == "download":
        download_main(rest)
    elif cmd == "doctor":
        from .discovery import doctor_main
        sys.exit(doctor_main(rest))
    elif cmd == "selftest":
        from .selftest import main as m
        sys.exit(m(rest))
    elif cmd in ("node", "client", "plan"):
        import importlib

        sys.argv = [f"swarmofhope {cmd}"] + rest
        importlib.import_module(f".{cmd}", __package__).main()
    elif cmd in ("version", "--version"):
        from . import __version__
        print(__version__)
    else:
        print(__doc__)
        sys.exit(2)


if __name__ == "__main__":
    main()
