"""A worker: a device that lends its memory and CPU to the swarm.

    swarmofhope worker                     # find the coordinator on this network by itself
    swarmofhope worker --join 192.168.1.20:8470 --code abcd1234

A worker starts empty. The coordinator tells it which layers to hold
("assign"), and the worker gets only those weights: from its own model
folder if it has one, otherwise from the coordinator over HTTP.

Every assignment has an epoch number from the coordinator. Requests with
an older epoch are refused, so a device that drops off and comes back
cannot mix old work into a new answer.

Requests (see protocol.py for the wire format):
    {"op": "info"} {"op": "ping"}
    {"op": "assign", "epoch", "model", "start", "end", "config", "generation_config", "index", "weights_url"}
    {"op": "release"}
    {"op": "forward", "epoch", "session", "pos", "top_k"?, "all_logits"?} + array
    {"op": "reset", "epoch", "session"}
"""
from __future__ import annotations

import argparse
import hmac
import json
import os
import socket
import socketserver
import threading
import time
import urllib.request

import numpy as np

from . import protocol, sysinfo
from .model import Config, Stage
from .weights import RemoteWeightStore, WeightStore

DISCOVERY_PORT = 47474
DEFAULT_PORT = 7100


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
            "stage": self.stage.info() if self.stage and self.state == "ready" else None,
        }

    # ---- assignment ------------------------------------------------------
    def assign(self, h: dict) -> dict:
        epoch, model, start, end = int(h["epoch"]), str(h["model"]), int(h["start"]), int(h["end"])
        with self.lock:
            if epoch < self.epoch:
                return {"ok": False, "error": f"stale epoch {epoch} (now {self.epoch})"}
            same = (self.stage is not None and self.state == "ready" and self.model == model
                    and self.stage.start == start and self.stage.end == end)
            self.epoch = epoch
            if same:
                self.stage.sessions.clear()
                return {"ok": True, "state": "ready"}
            self.stage = None  # free the old layers first
            self.state, self.error, self.progress, self.fetched_mb = "loading", "", 0.0, 0.0
            self.model = model
            self._load_token += 1
            token = self._load_token
        threading.Thread(target=self._load, args=(h, token), daemon=True).start()
        return {"ok": True, "state": "loading"}

    def _load(self, h: dict, token: int) -> None:
        try:
            cfg = Config.from_dict(h["config"], h.get("generation_config"))
            local = os.path.join(self.models_dir, h["model"]) if self.models_dir else ""
            if h.get("local_dir"):
                store = WeightStore(h["local_dir"])
            elif local and os.path.exists(os.path.join(local, "config.json")):
                store = WeightStore(local)
            else:
                cache = os.path.join(sysinfo.data_dir(), "cache", h["model"].replace("/", "--"))
                store = RemoteWeightStore(h["weights_url"], h["index"], cache_dir=cache, token=h.get("code", ""))

            def tick(done: int, total: int) -> None:
                if token == self._load_token:
                    self.progress = done / max(total, 1)
                    self.fetched_mb = getattr(store, "fetched_bytes", 0) / 2**20

            stage = Stage(None, int(h["start"]), int(h["end"]), store=store, cfg=cfg, progress=tick)
            with self.lock:
                if token != self._load_token:
                    return  # a newer assignment replaced this one
                self.stage, self.state, self.progress = stage, "ready", 1.0
        except Exception as e:
            with self.lock:
                if token == self._load_token:
                    self.stage, self.state, self.error = None, "error", f"{type(e).__name__}: {e}"

    def release(self) -> None:
        with self.lock:
            self._load_token += 1
            self.stage, self.state, self.model, self.progress = None, "idle", "", 0.0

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
            t0 = time.perf_counter()
            out = stage.forward(str(h["session"]), int(h["pos"]), array, all_logits=bool(h.get("all_logits")))
            ms = (time.perf_counter() - t0) * 1000
        top_k = int(h.get("top_k", 0))
        if stage.is_last and top_k > 0:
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
        if op == "ping":
            return {"ok": True, "t": time.time(), "state": self.state, "epoch": self.epoch}, None
        if op == "info":
            return self.info(), None
        if op == "assign":
            return self.assign(h), None
        if op == "release":
            self.release()
            return {"ok": True}, None
        if op == "forward":
            return self.forward(h, array)
        if op == "reset":
            self.reset(h)
            return {"ok": True}, None
        return {"ok": False, "error": f"unknown op {op!r}"}, None


class _Handler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        sock: socket.socket = self.request
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        host: StageHost = self.server.host  # type: ignore[attr-defined]
        while True:
            try:
                h, array = protocol.recv(sock)
            except (ConnectionError, OSError, ValueError):
                return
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

    def __init__(self, addr, host: StageHost):
        super().__init__(addr, _Handler)
        self.host = host


def announce_loop(host: StageHost, port: int, join: str | None, stop: threading.Event, interval: float = 2.0) -> None:
    """Tell coordinators on this network that this worker is here (UDP broadcast, and HTTP if --join)."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    last_join = 0.0
    while not stop.is_set():
        msg = {"app": "swarmofhope", "v": 1, "kind": "worker", "id": host.id, "name": host.name,
               "port": port, "platform": sysinfo.platform_label()}
        try:
            sock.sendto(json.dumps(msg).encode(), ("255.255.255.255", DISCOVERY_PORT))
        except OSError:
            pass  # no broadcast on this network; --join still works
        if join and time.time() - last_join > 5:
            last_join = time.time()
            url = join if join.startswith("http") else f"http://{join}"
            try:
                req = urllib.request.Request(url.rstrip("/") + "/api/join", data=json.dumps(msg).encode(),
                                             headers={"Content-Type": "application/json", "X-Swarm-Code": host.code})
                urllib.request.urlopen(req, timeout=4).read()
            except Exception:
                pass
        stop.wait(interval)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="swarmofhope worker", description="Lend this device's memory and CPU to a swarm.")
    ap.add_argument("--name", default=sysinfo.device_name(), help="name shown in the app")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--join", help="coordinator address (host:port) if broadcast does not work on this network")
    ap.add_argument("--code", default="", help="group code shown in the app; the worker then refuses other coordinators")
    ap.add_argument("--max-mem", type=float, default=0, help="most memory to use, in GB (default: what is free)")
    ap.add_argument("--models", default=os.path.join(sysinfo.data_dir(), "models"),
                    help="folder with local model copies (optional; else weights come from the coordinator)")
    args = ap.parse_args(argv)
    host = StageHost(args.name, args.models, args.code, int(args.max_mem * 2**30))
    server = WorkerServer((args.host, args.port), host)
    stop = threading.Event()
    threading.Thread(target=announce_loop, args=(host, args.port, args.join, stop), daemon=True).start()
    free = sysinfo.free_memory() / 2**30
    print(f"[worker] {args.name}: {free:.1f} GB free, {sysinfo.cpu_count()} CPUs, listening on port {args.port}. "
          f"Waiting for a coordinator…", flush=True)
    if not args.code:
        print("[worker] no group code set: any coordinator on this network can use this device.", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()


if __name__ == "__main__":
    main()
