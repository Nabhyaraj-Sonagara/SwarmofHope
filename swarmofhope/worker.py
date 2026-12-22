"""A worker: a device that lends its memory and CPU to the swarm.

    swarmofhope worker                     # find the coordinator on this network by itself
    swarmofhope worker --room K7Q2PM
    swarmofhope worker --join 192.168.1.20:8470 --code abcd1234

A worker starts empty. The coordinator tells it which layers to hold
("assign"), and the worker gets only those weights: from its own model
folder if it has one, otherwise from the coordinator over HTTP.

Every assignment has an epoch number from the coordinator. Requests with
an older epoch are refused, so a device that drops off and comes back
cannot mix old work into a new answer.

Every connection is encrypted, and starts with a proof of the room code or group code (secure.py):
    {"op": "hello", "x"}                    -> {"y"}, or {"no_code": true} when this worker has no code
    {"op": "prove", "proof"}                -> {"proof"}

Requests (see protocol.py for the wire format):
    {"op": "info"} {"op": "ping"}
    {"op": "assign", "epoch", "model", "start", "end", "config", "generation_config", "index", "weights_url",
     "weights_code", "weights_pin", "weights": "float32" | "int8"}
    {"op": "release"}
    {"op": "forward", "epoch", "session", "pos", "top_k"?, "all_logits"?} + array
    {"op": "reset", "epoch", "session"}

Live re-split (layers move while the model talks; see Coordinator.rebalance_now):
    {"op": "prepare", ...same as assign}   load the next layers next to the ones in use
    {"op": "commit", "epoch", "session"?}  use the next layers now; keep that session's cache
    {"op": "export_kv", "epoch", "session", "start", "end"}  -> keys and values of those layers
    {"op": "import_kv", "epoch", "session", "start"} + array  put moved keys and values in place
    {"op": "drop_next"}                    forget prepared layers

A forward with "rows": n returns the top_k of the last n positions (n, 2, top_k): the
swarm checks n - 1 guessed tokens in one trip (speculative decoding).
"""
from __future__ import annotations

import argparse
import hmac
import os
import socket
import socketserver
import threading
import time
import urllib.parse

import numpy as np

from . import discovery, protocol, rooms, secure, sysinfo
from .discovery import DISCOVERY_PORT
from . import mlx_engine
from .model import Config, Stage
from .weights import RemoteWeightStore, WeightStore

DEFAULT_PORT = 7100
IDLE_S = 120  # a device lent to one swarm can go to another swarm after this many idle seconds
FEATURES = ["verify", "prepare", "kv", "int8"]  # what this version can do (older workers send none)


def _weights(h: dict) -> str:
    """How the app asks this device to keep its weights (older apps send nothing: float32)."""
    return "int8" if h.get("weights") == "int8" else "float32"


def top_k_pack(row: np.ndarray, top_k: int) -> np.ndarray:
    k = min(top_k, row.shape[0])
    ids = np.argpartition(-row, k - 1)[:k]
    ids = ids[np.argsort(-row[ids])]
    return np.stack([ids.astype(np.float32), row[ids]])


class StageHost:
    """Holds at most one Stage, and runs the ops on it. Used by workers and by the coordinator itself."""

    def __init__(self, name: str, models_dir: str | None = None, code: str = "", max_mem: int = 0,
                 device_id: str | None = None):
        self.id = device_id or sysinfo.device_id()
        self.name = name
        self.models_dir = models_dir
        self.code = code
        self.code_kind = "room"  # "group" when code is the group code of an app (worker --code)
        self.max_mem = max_mem
        self.stage: Stage | None = None
        self.model = ""
        self.epoch = 0
        self.state = "idle"  # idle | loading | ready | error
        self.error = ""
        self.progress = 0.0
        self.fetched_mb = 0.0
        self.lock = threading.RLock()
        self._load_token = 0
        self.last_contact = 0.0
        # Which swarm (coordinator id) holds the layers. The app on this device (owner == self.id)
        # always comes first; another swarm can take the device only when it is free or idle.
        self.owner = ""
        self.owner_name = ""
        self.last_use = 0.0
        # The next layers, loaded beside the ones in use for a live re-split.
        self.next_stage: Stage | None = None
        self.next_state = ""  # "" | loading | ready | error
        self.next_epoch = 0
        self.next_error = ""
        self.next_model = ""
        self.power_override: dict | None = None  # pretend battery values, for demos and tests

    def power(self) -> dict:
        p = sysinfo.power()
        if self.power_override:
            p.update(self.power_override)
        return p

    # ---- facts ------------------------------------------------------------
    def info(self) -> dict:
        free = sysinfo.free_memory()
        held = self.stage.nbytes() if self.stage else 0
        budget = free + held
        if self.max_mem:
            budget = min(budget, self.max_mem)
        return {
            "ok": True, "id": self.id, "name": self.name, "platform": sysinfo.platform_label(),
            "cpus": sysinfo.cpu_count(), "mem_free": free, "mem_budget": budget, "mem_total": sysinfo.total_memory(),
            "state": self.state, "error": self.error, "progress": round(self.progress, 3),
            "fetched_mb": round(self.fetched_mb, 1), "epoch": self.epoch, "model": self.model,
            "owner": self.owner if self.state in ("loading", "ready") else "",
            "owner_name": self.owner_name if self.state in ("loading", "ready") else "",
            "idle_s": round(time.time() - self.last_use, 1) if self.last_use else None,
            "stage": self.stage.info() if self.stage and self.state == "ready" else None,
            "power": self.power(), "features": FEATURES, "engine": mlx_engine.status()["engine"],
            "next": {"state": self.next_state, "epoch": self.next_epoch, "error": self.next_error,
                     "start": self.next_stage.start if self.next_stage else None,
                     "end": self.next_stage.end if self.next_stage else None},
        }

    # ---- assignment ------------------------------------------------------
    def assign(self, h: dict) -> dict:
        epoch, model, start, end = int(h["epoch"]), str(h["model"]), int(h["start"]), int(h["end"])
        owner, owner_name = str(h.get("owner", "")), str(h.get("owner_name", ""))
        with self.lock:
            held = self.state in ("loading", "ready") and self.owner
            if held and owner != self.owner and owner != self.id and time.time() - self.last_use < IDLE_S:
                return {"ok": False, "error": f"busy: this device is in the swarm of {self.owner_name or 'another app'}"}
            if owner != self.owner:
                self.epoch = 0  # a new swarm: its epochs start fresh
            if epoch < self.epoch:
                return {"ok": False, "error": f"stale epoch {epoch} (now {self.epoch})"}
            self.owner, self.owner_name, self.last_use = owner, owner_name, time.time()
            same = (self.stage is not None and self.state == "ready" and self.model == model
                    and self.stage.start == start and self.stage.end == end
                    and self.stage.weights == _weights(h))
            self.epoch = epoch
            if same:
                self.stage.sessions.clear()
                return {"ok": True, "state": "ready"}
            self._drop_next_locked()
            self.stage = None  # free the old layers first
            self.state, self.error, self.progress, self.fetched_mb = "loading", "", 0.0, 0.0
            self.model = model
            self._load_token += 1
            token = self._load_token
        threading.Thread(target=self._load, args=(h, token), daemon=True).start()
        return {"ok": True, "state": "loading"}

    def _store(self, h: dict):
        local = os.path.join(self.models_dir, h["model"]) if self.models_dir else ""
        if h.get("local_dir"):
            return WeightStore(h["local_dir"])
        if local and os.path.exists(os.path.join(local, "config.json")):
            return WeightStore(local)
        cache = os.path.join(sysinfo.data_dir(), "cache", h["model"].replace("/", "--"))
        return RemoteWeightStore(h["weights_url"], h["index"], cache_dir=cache, token=h.get("weights_code", ""),
                                 pin=h.get("weights_pin", ""))

    def _load(self, h: dict, token: int) -> None:
        try:
            cfg = Config.from_dict(h["config"], h.get("generation_config"))
            store = self._store(h)

            def tick(done: int, total: int) -> None:
                if token == self._load_token:
                    self.progress = done / max(total, 1)
                    self.fetched_mb = getattr(store, "fetched_bytes", 0) / 2**20

            stage = mlx_engine.make_stage(None, int(h["start"]), int(h["end"]), store=store, cfg=cfg, progress=tick,
                                          weights=_weights(h))
            store.close()
            with self.lock:
                if token != self._load_token:
                    return  # a newer assignment replaced this one
                self.stage, self.state, self.progress = stage, "ready", 1.0
        except Exception as e:
            with self.lock:
                if token == self._load_token:
                    self.stage, self.state, self.error = None, "error", f"{type(e).__name__}: {e}"

    # ---- live re-split ------------------------------------------------------
    def _drop_next_locked(self) -> None:
        self._next_token = getattr(self, "_next_token", 0) + 1
        self.next_stage, self.next_state, self.next_error, self.next_epoch, self.next_model = None, "", "", 0, ""

    def prepare(self, h: dict) -> dict:
        """Load layers [start, end) beside the ones in use. Layers that this device holds now are shared."""
        epoch, model, start, end = int(h["epoch"]), str(h["model"]), int(h["start"]), int(h["end"])
        owner = str(h.get("owner", ""))
        with self.lock:
            if self.owner and owner not in (self.owner, self.id) and time.time() - self.last_use < IDLE_S:
                return {"ok": False, "error": f"busy: this device is in the swarm of {self.owner_name or 'another app'}"}
            if epoch <= self.epoch and owner == self.owner:
                return {"ok": False, "error": f"stale epoch {epoch} (now {self.epoch})"}
            self._drop_next_locked()
            token = self._next_token
            self.next_state, self.next_epoch, self.next_model = "loading", epoch, model
            base = self.stage if (self.stage is not None and self.state == "ready" and self.model == model
                                  and self.stage.weights == _weights(h)) else None

        def load() -> None:
            try:
                cfg = Config.from_dict(h["config"], h.get("generation_config"))
                need_store = base is None or start < base.start or end > base.end or (
                    end == cfg.num_layers and not base.is_last) or (start == 0 and not base.is_first)
                store = self._store(h) if need_store else None
                stage = mlx_engine.make_stage(None, start, end, store=store, cfg=cfg, reuse=base, weights=_weights(h))
                if store is not None:
                    store.close()
                with self.lock:
                    if token == self._next_token:
                        self.next_stage, self.next_state = stage, "ready"
            except Exception as e:
                with self.lock:
                    if token == self._next_token:
                        self.next_stage, self.next_state, self.next_error = None, "error", f"{type(e).__name__}: {e}"

        threading.Thread(target=load, daemon=True).start()
        return {"ok": True, "state": "loading"}

    def commit(self, h: dict) -> dict:
        """Use the prepared layers from now on. The cache of h["session"] moves with the layers kept."""
        epoch = int(h["epoch"])
        with self.lock:
            if self.next_state != "ready" or self.next_epoch != epoch or self.next_stage is None:
                return {"ok": False, "error": f"no prepared layers for epoch {epoch} (state {self.next_state or 'none'})"}
            new = self.next_stage
            if self.stage is not None:
                new.adopt(self.stage, h.get("session"))
            self.stage, self.state, self.epoch, self.model = new, "ready", epoch, self.next_model
            self.owner = str(h.get("owner", self.owner)) or self.owner
            self.owner_name = str(h.get("owner_name", self.owner_name)) or self.owner_name
            self.last_use = time.time()
            self.next_stage, self.next_state, self.next_epoch, self.next_model = None, "", 0, ""
        return {"ok": True}

    def export_kv(self, h: dict) -> tuple[dict, np.ndarray]:
        with self.lock:
            stage = self._check_epoch(h)
            n = h.get("length")
            kv = stage.export_kv(str(h["session"]), int(h["start"]), int(h["end"]), None if n is None else int(n))
        return {"ok": True, "tokens": int(kv.shape[3])}, kv

    def import_kv(self, h: dict, kv: np.ndarray | None) -> dict:
        if kv is None or kv.ndim != 5:
            return {"ok": False, "error": "import_kv needs an array (layers, 2, kv_heads, tokens, head_dim)"}
        with self.lock:
            stage = self._check_epoch(h)
            stage.import_kv(str(h["session"]), int(h["start"]), np.asarray(kv, np.float32))
        return {"ok": True}

    def release(self, owner: str | None = None) -> None:
        with self.lock:
            if owner is not None and self.owner and owner not in (self.owner, self.id):
                return  # only the swarm that holds the layers (or this device's own app) can free them
            self._load_token += 1
            self._drop_next_locked()
            self.stage, self.state, self.model, self.progress = None, "idle", "", 0.0
            self.owner = self.owner_name = ""

    # ---- compute ---------------------------------------------------------
    def _check_epoch(self, h: dict) -> Stage:
        if int(h.get("epoch", -1)) != self.epoch:
            raise PermissionError(f"stale epoch {h.get('epoch')} (now {self.epoch})")
        if self.stage is None or self.state != "ready":
            raise RuntimeError(f"no layers loaded (state {self.state})")
        return self.stage

    def forward(self, h: dict, array: np.ndarray) -> tuple[dict, np.ndarray]:
        with self.lock:
            stage = self._check_epoch(h)
            self.last_use = time.time()
            rows = max(1, int(h.get("rows", 1)))
            t0 = time.perf_counter()
            out = stage.forward(str(h["session"]), int(h["pos"]), array,
                                all_logits=bool(h.get("all_logits")) or (rows > 1 and stage.is_last))
            ms = (time.perf_counter() - t0) * 1000
        top_k = int(h.get("top_k", 0))
        if stage.is_last and top_k > 0:
            if rows > 1:  # the top_k after each of the last rows positions (speculative check)
                packed = np.stack([top_k_pack(r, top_k) for r in out[-rows:]])
                return {"ok": True, "kind": "topk_rows", "compute_ms": ms}, packed
            return {"ok": True, "kind": "topk", "compute_ms": ms}, top_k_pack(out[-1], top_k)
        return {"ok": True, "kind": "logits" if stage.is_last else "hidden", "compute_ms": ms}, out

    def reset(self, h: dict) -> None:
        with self.lock:
            if self.stage is not None and int(h.get("epoch", -1)) == self.epoch:
                self.stage.reset(str(h["session"]))

    # ---- one request ------------------------------------------------------
    def handle(self, h: dict, array: np.ndarray | None) -> tuple[dict, np.ndarray | None]:
        op = h.get("op")
        if self.code and not hmac.compare_digest(str(h.get("code", "")), self.code):
            return {"ok": False, "error": "wrong group code"}, None
        self.last_contact = time.time()
        if op == "ping":
            return {"ok": True, "t": time.time(), "state": self.state, "epoch": self.epoch}, None
        if op == "info":
            return self.info(), None
        if op == "assign":
            return self.assign(h), None
        if op == "release":
            self.release(str(h.get("owner", "")))
            return {"ok": True}, None
        if op == "forward":
            return self.forward(h, array)
        if op == "reset":
            self.reset(h)
            return {"ok": True}, None
        if op == "prepare":
            return self.prepare(h), None
        if op == "commit":
            return self.commit(h), None
        if op == "export_kv":
            return self.export_kv(h)
        if op == "import_kv":
            return self.import_kv(h, array), None
        if op == "drop_next":
            with self.lock:
                self._drop_next_locked()
            return {"ok": True}, None
        return {"ok": False, "error": f"unknown op {op!r}"}, None


_THROTTLE = rooms.Throttle()  # wrong codes per address, so a short room code cannot be guessed


class _Handler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        self.request.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        if _THROTTLE.blocked(self.client_address[0]):
            return
        try:
            tls = secure.accept(self.request, self.server.identity)  # type: ignore[attr-defined]
            if tls is None:  # an app of an older version: it reads this error and shows it
                protocol.send(self.request, {"ok": False, "error": secure.UPDATE})
                return
        except OSError:
            return
        with tls:
            self._serve(tls)

    def _serve(self, sock: socket.socket) -> None:
        host: StageHost = self.server.host  # type: ignore[attr-defined]
        ip = self.client_address[0]
        side: secure.ServerSide | None = None
        proved = ""  # the code that the other end proved on this connection
        while True:
            if _THROTTLE.blocked(ip):
                return
            try:
                h, array = protocol.recv(sock)
            except (ConnectionError, OSError, ValueError):
                return
            if h.get("op") in ("hello", "prove"):
                try:
                    if h["op"] == "hello":
                        code = host.code
                        side = secure.ServerSide(host.code_kind, code, h.get("x"), self.server.identity.fingerprint) \
                            if code else None
                        protocol.send(sock, {"ok": True, "y": side.y} if side else {"ok": True, "no_code": True})
                        continue
                    proof, tried, side = side.finish(h.get("proof", "")) if side else None, side, None  # one try each
                    if proof is None:
                        _THROTTLE.fail(ip)
                        protocol.send(sock, {"ok": False, "error": secure.WRONG_CODE})
                        return
                    proved = tried.code
                    protocol.send(sock, {"ok": True, "proof": proof})
                    continue
                except (OSError, ValueError):
                    return
            h["code"] = proved  # never a code from the message: only a proof counts
            try:
                reply, out = host.handle(h, array)
            except Exception as e:  # report the error and keep serving
                reply, out = {"ok": False, "error": f"{type(e).__name__}: {e}"}, None
            try:
                protocol.send(sock, reply, out)
            except OSError:
                return


class WorkerServer(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr, host: StageHost, identity: secure.Identity | None = None):
        super().__init__(addr, _Handler)
        self.host = host
        self.identity = identity or secure.identity()


def announce_loop(host: StageHost, port: int, join: str | None, stop: threading.Event, interval: float = 2.0,
                  quiet: bool = False) -> None:
    """Tell apps on this network that this worker is here (UDP broadcast, and HTTP if --join).

    It also listens for app beacons, prints the apps it finds, and joins them over HTTP when it
    has the group code. When nothing works, it prints what to check, once.
    """
    say = (lambda *_: None) if quiet else (lambda t: print(f"[worker] {t}", flush=True))
    sock = discovery.sender()
    apps: dict[str, tuple[str, int]] = {}
    joined: dict[tuple, float] = {}
    pins: dict[tuple, str] = {}  # the certificates of the apps that proved the code
    send_error_told = hint_told = False
    started = time.time()

    def listen() -> None:
        try:
            ls = discovery.listener()
        except OSError as e:
            say(f"cannot listen for apps on UDP {DISCOVERY_PORT} ({e}).")
            return
        while not stop.is_set():
            try:
                raw, (ip, _) = ls.recvfrom(4096)
            except (socket.timeout, OSError):
                continue
            m = discovery.parse(raw)
            if not m or m["kind"] != "app" or m.get("id") == host.id:
                continue
            key = m.get("id", ip)
            addr = (ip, int(m.get("http_port", 8470)))
            if not m.get("room"):
                continue  # only room hosts take workers that they find
            if apps.get(key) != addr:
                apps[key] = addr
                say(f"found a room host, '{m.get('name', '?')}', at {ip}:{addr[1]}.")

    threading.Thread(target=listen, daemon=True).start()
    msg = {"app": "swarmofhope", "v": 1, "kind": "worker", "id": host.id, "name": host.name,
           "port": port, "platform": sysinfo.platform_label()}
    while not stop.is_set():
        err = discovery.send(sock, msg)
        if err and not send_error_told:
            send_error_told = True
            say(f"cannot send broadcasts ({err}). {discovery.hint()}")
        targets = []
        if join:
            u = urllib.parse.urlsplit(join if "://" in join else f"//{join}")
            targets.append((u.hostname or "", u.port or 8470))
        elif host.code:
            targets += list(apps.values())
        for at in targets:
            if time.time() - joined.get(at, 0) < 5:
                continue
            joined[at] = time.time()
            try:
                if at not in pins:  # the app must prove that it knows the code before it gets anything
                    pins[at], _ = secure.check_app(*at, host.code, host.code_kind)
                conn = secure.HTTPS(*at, timeout=4, pin=pins[at])
                try:
                    status, _ = conn.ask("POST", "/api/join", msg, {"X-Swarm-Code": host.code})
                finally:
                    conn.close()
                if status in (401, 429):
                    raise secure.WrongCode(f"HTTP {status}")
            except secure.WrongCode:
                pins.pop(at, None)  # also when the app started again with a new certificate
                if join and not hint_told:
                    hint_told = True
                    say(f"{at[0]}:{at[1]} refused the join: the room code or group code is wrong or missing.")
            except secure.NotEncrypted:
                if not hint_told:
                    hint_told = True
                    say(f"the app at {at[0]}:{at[1]} does not talk encrypted. Update Swarm of Hope on that device.")
            except Exception:
                pass
        if not hint_told and host.last_contact == 0 and time.time() - started > 20:
            hint_told = True
            if apps and host.code:
                say("a room host is on this network, but none took this device. Check the room code, and that this "
                    f"device allows incoming TCP on port {port}.")
            else:
                say("no room host has taken this device yet. Check that the app runs on the same Wi-Fi and has a "
                    "room open, run `swarmofhope doctor` on both devices, or use --join <app-address>:8470 --code <code>.")
        if host.last_contact and not getattr(host, "_told_contact", False):
            host._told_contact = True  # type: ignore[attr-defined]
            say("an app connected. This device is in the swarm.")
        stop.wait(interval)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="swarmofhope worker", description="Lend this device's memory and CPU to a swarm.")
    ap.add_argument("--name", default=sysinfo.device_name(), help="name shown in the app")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--join", help="coordinator address (host:port) if broadcast does not work on this network")
    ap.add_argument("--room", default="", help="room code (6 letters and digits) of the room to join")
    ap.add_argument("--code", default="", help="group code shown in the app (use with --join)")
    ap.add_argument("--max-mem", type=float, default=0, help="most memory to use, in GB (default: what is free)")
    ap.add_argument("--models", default=os.path.join(sysinfo.data_dir(), "models"),
                    help="folder with local model copies (optional; else weights come from the coordinator)")
    ap.add_argument("--pretend-battery", type=int, metavar="PERCENT",
                    help="act as if this device runs on battery at PERCENT (for demos and tests on a desktop)")
    args = ap.parse_args(argv)
    if args.room:
        try:
            args.code = rooms.normalize(args.room)
        except ValueError as e:
            ap.error(str(e))
    host = StageHost(args.name, args.models, args.code, int(args.max_mem * 2**30))
    host.code_kind = "room" if args.room else "group"
    if args.pretend_battery is not None:
        host.power_override = {"battery": max(0, min(100, args.pretend_battery)), "charging": False}
    server = WorkerServer((args.host, args.port), host)
    stop = threading.Event()
    threading.Thread(target=announce_loop, args=(host, args.port, args.join, stop), daemon=True).start()
    free = sysinfo.free_memory() / 2**30
    print(f"[worker] {args.name}: {free:.1f} GB free, {sysinfo.cpu_count()} CPUs, listening on port {args.port}. "
          f"Waiting for a coordinator…", flush=True)
    if args.room:
        print(f"[worker] looking for room {args.code} on this network…", flush=True)
    elif not args.code:
        print("[worker] no room code: only an app that adds this device by address can use it. "
              "Use --room <code> to join a room.", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()


if __name__ == "__main__":
    main()
