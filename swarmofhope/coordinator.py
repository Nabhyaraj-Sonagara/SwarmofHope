"""The coordinator: finds devices, splits the model across them, runs each answer, and heals.

One device in a group runs the coordinator (the app). It:
  * keeps the model files and the tokenizer;
  * finds workers on the local network (UDP broadcast) or by address;
  * checks each device every second (heartbeat) and measures latency;
  * splits the layers across the online devices by their free memory;
  * sends each token through the chain of devices, in layer order;
  * when a device fails during an answer, splits again over the devices
    that are left and replays the prompt and the tokens made so far,
    so the answer continues and nothing is lost.

The coordinator also holds layers itself (it is a device too).

In a room, the host runs every question of the room, one at a time, in the order that
they arrive (Queue). A member sends its questions to the host that proved it knows the
room code (check_host).
"""
from __future__ import annotations

import json
import os
import secrets
import socket
import threading
import time
import uuid
from dataclasses import dataclass, field

import numpy as np

from . import __version__, discovery, protocol, rooms, sysinfo
from .model import Config
from .plan import layer_bytes_from_store
from .weights import WeightStore
from .worker import DEFAULT_PORT, IDLE_S, StageHost, WorkerServer

HEARTBEAT_S = 1.0
GRACE_S = 10.0  # Wi-Fi power saving can drop a device for a few seconds; wait this long before "offline"
FORGET_S = 300.0
MEM_SHARE = 0.8  # use at most this share of a device's free memory
QUEUE_MAX = 20  # questions that can wait for the model at one time
HOST_INFO_S = 5.0  # a member asks its host for the room's model this often
HOST_FRESH_S = 15.0  # the host is "connected" when it answered in this time


class QueueFull(Exception):
    pass


class Ticket:
    __slots__ = ("n", "who")

    def __init__(self, n: int, who: str):
        self.n, self.who = n, who


class Queue:
    """One first-in, first-out line for every question to this device's model.

    join() gives each question the next number when it arrives here. The question at the
    front runs; the others wait. leave() lets the next one run. No clock of another device
    is used, so the order is the order of arrival.
    """

    def __init__(self, limit: int = QUEUE_MAX):
        self.limit = limit
        self.cond = threading.Condition()
        self.next = 0
        self.tickets: list[Ticket] = []
        self.running: Ticket | None = None

    def join(self, who: str = "here", force: bool = False) -> Ticket:
        with self.cond:
            if not force and len(self.tickets) >= self.limit:
                raise QueueFull("The queue is full. Try again when an answer is done.")
            t = Ticket(self.next, who)
            self.next += 1
            self.tickets.append(t)
            return t

    def wait_turn(self, t: Ticket, on_wait=None, gone=None) -> bool:
        """Wait until t is at the front. False when the asker went away (t has left then)."""
        last = None
        while True:
            with self.cond:
                if t not in self.tickets:
                    return False
                ahead = self.tickets.index(t)
                if ahead == 0 and self.running is None:
                    self.running = t
                    return True
            if gone is not None and gone():
                self.leave(t)
                return False
            if ahead != last and on_wait is not None:
                last = ahead
                on_wait(ahead)  # outside the lock: it can write to a slow socket
            with self.cond:
                if t in self.tickets and self.tickets.index(t) == ahead:
                    self.cond.wait(0.5)

    def leave(self, t: Ticket) -> None:
        with self.cond:
            if t in self.tickets:
                self.tickets.remove(t)
            if self.running is t:
                self.running = None
            self.cond.notify_all()

    def info(self) -> dict:
        with self.cond:
            run = self.running
            return {"answering": run is not None, "for": run.who if run else None,
                    "waiting": len(self.tickets) - (1 if run else 0)}


class LinkError(Exception):
    """A device did not answer, or answered with an error that means it cannot go on."""


# ---------------------------------------------------------------------------- links
class RemoteLink:
    """One TCP connection to a worker. Thread-safe (one request at a time)."""

    def __init__(self, host: str, port: int, code: str, timeout: float = 15.0):
        self.host, self.port, self.code, self.timeout = host, port, code, timeout
        self.sock: socket.socket | None = None
        self.lock = threading.Lock()

    def _connect(self) -> socket.socket:
        s = socket.create_connection((self.host, self.port), timeout=self.timeout)
        s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        return s

    def call(self, header: dict, array: np.ndarray | None = None, timeout: float | None = None):
        with self.lock:
            for attempt in (0, 1):
                try:
                    if self.sock is None:
                        self.sock = self._connect()
                    self.sock.settimeout(timeout or self.timeout)
                    protocol.send(self.sock, dict(header, code=self.code), array)
                    reply, out = protocol.recv(self.sock)
                    break
                except (OSError, ConnectionError, ValueError) as e:
                    self.close_locked()
                    # retry once only for requests that are safe to send again
                    if attempt == 1 or header.get("op") not in ("ping", "info", "reset"):
                        raise LinkError(f"{self.host}:{self.port}: {e}") from e
        if not reply.get("ok"):
            raise LinkError(f"{self.host}:{self.port}: {reply.get('error')}")
        return reply, out

    def close_locked(self) -> None:
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None

    def close(self) -> None:
        with self.lock:
            self.close_locked()


class LocalLink:
    """The coordinator's own layers, called in-process."""

    def __init__(self, host: StageHost):
        self.host = host

    def call(self, header: dict, array: np.ndarray | None = None, timeout: float | None = None):
        reply, out = self.host.handle(dict(header, code=self.host.code), array)
        if not reply.get("ok"):
            raise LinkError(f"this device: {reply.get('error')}")
        return reply, out

    def close(self) -> None:
        pass


# ---------------------------------------------------------------------------- devices
@dataclass
class Device:
    id: str
    name: str
    host: str
    port: int
    kind: str  # "local" or "remote"
    source: str  # "this device", "network", "address"
    ctrl: object = None  # link for ping/info/assign
    data: object = None  # link for forward/reset
    info: dict = field(default_factory=dict)
    latency_ms: float | None = None
    last_seen: float = 0.0
    state: str = "connecting"  # connecting | online | suspect | offline
    enabled: bool = True
    start: int = -1
    end: int = -1
    last_compute_ms: float = 0.0
    last_network_ms: float = 0.0
    tokens_served: int = 0
    error: str = ""

    @property
    def address(self) -> str:
        return "this device" if self.kind == "local" else f"{self.host}:{self.port}"

    def public(self) -> dict:
        i = self.info
        return {
            "id": self.id, "name": self.name, "address": self.address, "kind": self.kind, "source": self.source,
            "platform": i.get("platform", ""), "cpus": i.get("cpus", 0),
            "mem_free_gb": round(i.get("mem_budget", 0) / 2**30, 2),
            "mem_total_gb": round(i.get("mem_total", 0) / 2**30, 1),
            "state": self.state, "enabled": self.enabled,
            "latency_ms": None if self.latency_ms is None else round(self.latency_ms, 1),
            "layers": None if self.start < 0 else [self.start, self.end],
            "load_state": i.get("state", ""), "load_progress": i.get("progress", 0), "fetched_mb": i.get("fetched_mb", 0),
            "load_error": i.get("error", ""), "compute_ms": round(self.last_compute_ms, 1),
            "network_ms": round(self.last_network_ms, 1), "tokens_served": self.tokens_served, "error": self.error,
            "owner": i.get("owner", ""), "owner_name": i.get("owner_name", ""),
        }


# ---------------------------------------------------------------------------- model files
@dataclass
class LocalModel:
    id: str
    folder: str
    config: dict
    generation_config: dict | None
    cfg: Config
    store: WeightStore
    per_layer: list[int]
    embed: int
    head: int
    tokenizer: object = None
    chat_format: str = "plain"
    stop_ids: set = field(default_factory=set)

    @property
    def total_bytes(self) -> int:
        return sum(self.per_layer) + self.embed + self.head

    def public(self) -> dict:
        return {"id": self.id, "name": display_name(self.id), "layers": self.cfg.num_layers,
                "memory_gb": round(self.total_bytes / 2**30, 2), "family": self.cfg.model_type,
                "chat": self.chat_format}


def display_name(model_id: str) -> str:
    return model_id.split("--")[-1].replace("-", " ")


SUPPORTED = ("llama", "qwen2")


def load_local_model(folder: str, model_id: str) -> LocalModel:
    with open(os.path.join(folder, "config.json")) as f:
        config = json.load(f)
    gen = None
    gp = os.path.join(folder, "generation_config.json")
    if os.path.exists(gp):
        with open(gp) as f:
            gen = json.load(f)
    if config.get("model_type") not in SUPPORTED:
        raise ValueError(f"{model_id}: model type {config.get('model_type')!r} is not supported (only {', '.join(SUPPORTED)})")
    cfg = Config.from_dict(config, gen)
    store = WeightStore(folder)
    per, embed, head = layer_bytes_from_store(store, cfg)
    m = LocalModel(model_id, folder, config, gen, cfg, store, per, embed, head)
    m.stop_ids = set(cfg.eos_ids)
    tp = os.path.join(folder, "tokenizer.json")
    if os.path.exists(tp):
        from tokenizers import Tokenizer

        m.tokenizer = Tokenizer.from_file(tp)
        vocab = m.tokenizer.get_vocab()
        if "<|im_start|>" in vocab:
            m.chat_format = "chatml"
            m.stop_ids.add(vocab["<|im_end|>"])
        elif "<|start_header_id|>" in vocab:
            m.chat_format = "llama3"
            for t in ("<|eot_id|>", "<|end_of_text|>"):
                if t in vocab:
                    m.stop_ids.add(vocab[t])
    return m


def render_chat(fmt: str, messages: list[dict]) -> str:
    """Turn chat messages into the prompt text the model was trained on."""
    if fmt == "chatml":
        msgs = messages if messages and messages[0]["role"] == "system" else (
            [{"role": "system", "content": "You are a helpful assistant."}] + messages)
        return "".join(f"<|im_start|>{m['role']}\n{m['content']}<|im_end|>\n" for m in msgs) + "<|im_start|>assistant\n"
    if fmt == "llama3":
        out = "<|begin_of_text|>"
        for m in messages:
            out += f"<|start_header_id|>{m['role']}<|end_header_id|>\n\n{m['content']}<|eot_id|>"
        return out + "<|start_header_id|>assistant<|end_header_id|>\n\n"
    out = ""
    for m in messages:
        out += f"{m['role'].capitalize()}: {m['content']}\n"
    return out + "Assistant:"


# ---------------------------------------------------------------------------- planning
def split_layers(per: list[int], embed: int, head: int, budgets: list[int]) -> list[tuple[int, int, int]] | None:
    """Give each device a run of layers, close to its share of the memory, and never over its budget.

    The first device also holds the embedding, the last the head. Returns
    (start, end, bytes) per device, or None if it does not fit.
    """
    n, d = len(per), len(budgets)
    if d == 0 or d > n or sum(per) + embed + head > sum(budgets):
        return None
    cum = [0]
    for b in per:
        cum.append(cum[-1] + b)  # bytes of layers [0, i)
    total = cum[n] + embed + head
    out, s, acc = [], 0, 0.0
    for k in range(d):
        acc += budgets[k] / sum(budgets) * total
        extra = embed if k == 0 else 0
        if k == d - 1:
            ends = [n]
        else:
            ends = range(s + 1, n - (d - 1 - k) + 1)
        best = None
        for e in ends:
            own = cum[e] - cum[s] + extra + (head if e == n else 0)
            rest = cum[n] - cum[e] + (head if e < n else 0)
            if own > budgets[k] or rest > sum(budgets[k + 1:]):
                continue
            dist = abs(cum[e] + embed - acc)
            if best is None or dist < best[0]:
                best = (dist, e, own)
        if best is None:
            return None
        out.append((s, best[1], best[2]))
        s = best[1]
    return out


# ---------------------------------------------------------------------------- coordinator
class Coordinator:
    def __init__(self, models_dir: str, code: str = "", name: str | None = None, lend_local: bool = True,
                 grace_s: float = GRACE_S, local_max_mem: int = 0, discovery: bool = True,
                 device_id: str | None = None, lend_network: bool | None = None, state_dir: str | None = None):
        self.models_dir = models_dir
        os.makedirs(models_dir, exist_ok=True)
        # self.code opens this app's page on phones and tablets (the group link).
        # self.room is the room this device is in: {"code", "role": "host" | "member"}, or None.
        # Outside a room, this device runs models alone and lends itself to no one.
        self.code = code or uuid.uuid4().hex[:8]
        self.room: dict | None = None
        self.state_dir = state_dir  # where the room is kept between starts (None: not kept)
        self.grace_s = grace_s
        self.discovery = discovery
        self.local_host = StageHost(name or sysinfo.device_name(), models_dir, secrets.token_hex(16), local_max_mem,
                                    device_id)
        self.lock = threading.RLock()
        self.queue = Queue()
        self.devices: dict[str, Device] = {}
        local = Device(self.local_host.id, self.local_host.name, "127.0.0.1", 0, "local", "this device",
                       LocalLink(self.local_host), LocalLink(self.local_host), enabled=lend_local)
        local.info, local.state, local.latency_ms, local.last_seen = self.local_host.info(), "online", 0.0, time.time()
        self.devices[local.id] = local
        self.model: LocalModel | None = None
        self.model_error = ""
        self.epoch = int(time.time())  # starts above any epoch a worker kept from an earlier run
        self.chain: list[Device] = []
        self.chain_epoch = 0
        self.plan_state = "idle"  # idle | loading | ready | error
        self.plan_error = ""
        self.mode = "spread"  # spread: every enabled device; fewest: as few devices as fit
        self.events: list[dict] = []  # recent swarm events for the UI
        self.stats = {"tokens_per_s": None, "answers": 0, "heals": 0}
        self.downloads: dict[str, dict] = {}
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self.http_port = 0  # set by server.serve()
        self.last_local_poll = 0.0  # time of the last /api/status poll from a page on this device
        # Lend this device to other apps on the network too (same group code only).
        self.lend_network = (discovery and lend_local) if lend_network is None else lend_network
        self.worker_port = 0
        self._worker_srv = None
        self._apps_told: set[str] = set()
        self._apps_joined: dict[str, float] = {}
        self.disc = {"listening": False, "error": "", "send_error": "", "heard": 0, "last_heard": None}
        self._ignore: dict[str, float] = {}  # devices of other rooms, by id, until this time
        self.throttle = rooms.Throttle()
        self._old_host_at = 0.0  # when a host of an older version last answered

    @property
    def link_code(self) -> str:
        """The code this app sends to other devices: the room code in a room, else the group code."""
        return self.room["code"] if self.room else self.code

    @property
    def role(self) -> str:
        return self.room["role"] if self.room else ""

    # ---- life ---------------------------------------------------------------
    def start(self) -> None:
        self._restore_room()
        self._spawn(self._heartbeat_loop)
        if self.lend_network:
            self._start_worker_server()
        if self.discovery:
            self._spawn(self._discovery_loop)
            self._spawn(self._beacon_loop)
        self._spawn(self._room_info_loop)
        models = self.list_models()
        if models and self.model is None:
            try:
                self.select_model(models[0]["id"])
            except Exception as e:
                self.model_error = str(e)

    def _spawn(self, fn) -> None:
        t = threading.Thread(target=fn, daemon=True)
        t.start()
        self._threads.append(t)

    def stop(self) -> None:
        self._stop.set()
        if self._worker_srv is not None:
            self._worker_srv.shutdown()
            self._worker_srv.server_close()
        for d in self.devices.values():
            for link in (d.ctrl, d.data):
                if link:
                    link.close()

    def log(self, kind: str, text: str) -> None:
        with self.lock:
            self.events.append({"t": time.time(), "kind": kind, "text": text})
            del self.events[:-50]

    # ---- models ---------------------------------------------------------------
    def list_models(self) -> list[dict]:
        out = []
        for name in sorted(os.listdir(self.models_dir)):
            folder = os.path.join(self.models_dir, name)
            if os.path.isfile(os.path.join(folder, "config.json")) and not os.path.exists(os.path.join(folder, ".partial")):
                try:
                    with open(os.path.join(folder, "config.json")) as f:
                        c = json.load(f)
                    out.append({"id": name, "name": display_name(name), "family": c.get("model_type"),
                                "layers": c.get("num_hidden_layers"), "supported": c.get("model_type") in SUPPORTED})
                except Exception:
                    continue
        return out

    def select_model(self, model_id: str) -> None:
        folder = os.path.join(self.models_dir, model_id)
        if os.path.dirname(os.path.abspath(folder)) != os.path.abspath(self.models_dir):
            raise ValueError("bad model id")
        m = load_local_model(folder, model_id)
        with self.lock:
            self.model, self.model_error = m, ""
            self._invalidate("model changed")
        self.log("model", f"Model set to {display_name(model_id)}.")

    # ---- devices ---------------------------------------------------------------
    def add_remote(self, host: str, port: int, source: str, dev_id: str | None = None, name: str | None = None) -> Device:
        with self.lock:
            for d in self.devices.values():
                if d.kind == "remote" and ((dev_id and d.id == dev_id) or (d.host == host and d.port == port)):
                    if (d.host, d.port) != (host, port):
                        d.ctrl.close()
                        d.data.close()
                        d.host, d.port = host, port
                        d.ctrl = RemoteLink(host, port, self.link_code, timeout=4)
                        d.data = RemoteLink(host, port, self.link_code, timeout=30)
                    return d
            d = Device(dev_id or f"{host}:{port}", name or host, host, port, "remote", source,
                       RemoteLink(host, port, self.link_code, timeout=4), RemoteLink(host, port, self.link_code, timeout=30))
            self.devices[d.id] = d
        self._spawn(lambda: self._probe(d))
        return d

    def _probe(self, d: Device) -> None:
        try:
            info, _ = d.ctrl.call({"op": "info"})
        except LinkError as e:
            wrong = "wrong group code" in str(e)
            if wrong and d.source == "network":  # a device in another room: not ours, do not list it
                with self.lock:
                    if self.devices.get(d.id) is d:
                        self.devices.pop(d.id)
                    self._ignore[d.id] = time.time() + 30
                d.ctrl.close()
                d.data.close()
                return
            d.error = "This device is in another room or uses another code." if wrong else str(e)
            if d.state == "connecting":
                d.state = "offline"
            return
        with self.lock:
            if info["id"] == self.local_host.id:  # that is this device: do not count it twice
                self.devices.pop(d.id, None)
                return
            if d.id != info["id"]:
                self.devices.pop(d.id, None)
                old = self.devices.get(info["id"])
                if old is not None and old is not d:  # same device, new address
                    old.ctrl.close()
                    old.data.close()
                d.id = info["id"]
                self.devices[d.id] = d
            d.name, d.info, d.error = info["name"], info, ""
            first = d.state in ("connecting", "offline")
            d.state, d.last_seen = "online", time.time()
        if first:
            self.log("join", f"{d.name} joined the swarm.")
            if d.enabled:
                self._invalidate(f"{d.name} joined")  # the next answer uses it too

    def remove_device(self, dev_id: str) -> None:
        with self.lock:
            d = self.devices.get(dev_id)
            if d is None or d.kind == "local":
                return
            self.devices.pop(dev_id)
            if d in self.chain:
                self._invalidate(f"{d.name} was removed")
        try:
            d.ctrl.call({"op": "release", "owner": self.local_host.id}, timeout=2)
        except LinkError:
            pass
        d.ctrl.close()
        d.data.close()

    def set_enabled(self, dev_id: str, enabled: bool) -> None:
        with self.lock:
            d = self.devices.get(dev_id)
            if d is None:
                return
            d.enabled = enabled
            self._invalidate("devices changed")

    def _invalidate(self, why: str) -> None:
        with self.lock:
            if self.chain:
                self.log("plan", f"The model will be split again: {why}.")
            self.chain = []
            self.plan_state = "idle"

    def _heartbeat_loop(self) -> None:
        while not self._stop.wait(HEARTBEAT_S):
            with self.lock:
                devs = [d for d in self.devices.values() if d.kind == "remote"]
            for d in devs:
                self._spawn_once(d)
            local = self.devices.get(self.local_host.id)
            if local:
                local.info, local.last_seen = self.local_host.info(), time.time()

    def _spawn_once(self, d: Device) -> None:
        if getattr(d, "_beating", False):
            return
        d._beating = True  # type: ignore[attr-defined]

        def beat():
            try:
                t0 = time.perf_counter()
                info, _ = d.ctrl.call({"op": "info"}, timeout=3)
                ms = (time.perf_counter() - t0) * 1000
                d.latency_ms = ms if d.latency_ms is None else 0.7 * d.latency_ms + 0.3 * ms
                d.info, d.name, d.last_seen, d.error = info, info.get("name", d.name), time.time(), ""
                if d.state != "online":
                    was = d.state
                    d.state = "online"
                    if was in ("offline", "connecting"):
                        self.log("join", f"{d.name} is back.")
                if d in self.chain and info.get("epoch") != self.chain_epoch:
                    self._invalidate(f"{d.name} restarted")
            except LinkError as e:
                d.error = str(e)
                age = time.time() - d.last_seen
                if d.state == "connecting" or age > self.grace_s:
                    if d.state != "offline":
                        d.state, d.latency_ms = "offline", None
                        self.log("leave", f"{d.name} is offline.")
                        if d in self.chain:
                            self._invalidate(f"{d.name} went offline")
                    if d.source == "network" and age > FORGET_S:
                        with self.lock:
                            self.devices.pop(d.id, None)
                elif d.state == "online":
                    d.state = "suspect"
            finally:
                d._beating = False  # type: ignore[attr-defined]

        threading.Thread(target=beat, daemon=True).start()

    def _start_worker_server(self) -> None:
        """Serve this device's own layers to other apps on the network, like `swarmofhope worker`."""
        for port in range(DEFAULT_PORT, DEFAULT_PORT + 20):
            try:
                srv = WorkerServer(("0.0.0.0", port), self.local_host)
            except OSError:
                continue
            self._worker_srv, self.worker_port = srv, port
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            return
        self.log("warn", "Cannot lend this device to other apps: no free TCP port near 7100.")

    # ---- rooms ------------------------------------------------------------------
    def create_room(self) -> str:
        """Make a new room with this device as its host. Returns the 6-character room code."""
        code = rooms.new_code()
        self._enter_room(code, "host")
        return code

    def join_room(self, code: str) -> None:
        """Join the room with this code: lend this device to the room's host."""
        code = rooms.normalize(code)
        if self.room and self.room["code"] == code and self.room["role"] == "member":
            return
        if self.room and self.room["code"] == code and self.room["role"] == "host":
            raise ValueError("This device is the host of that room.")
        self._enter_room(code, "member")

    def leave_room(self) -> None:
        if not self.room:
            return
        self._clear_room()
        self._save_room()
        self.log("room", "This device left the room. It runs models alone now.")

    def _enter_room(self, code: str, role: str) -> None:
        if self.room:
            self._clear_room()
        with self.lock:
            self.room = {"code": code, "role": role, "since": time.time(), "host_name": ""}
            self.local_host.code = code
            self._ignore.clear()
            self._apps_told.clear()
            self._apps_joined.clear()
        self._save_room()
        if role == "host":
            threading.Thread(target=rooms.room_key, args=(code, self.local_host.id), daemon=True).start()
            self.log("room", f"Room {code} is open. Other devices on this network can join it with this code.")
        else:
            self.log("room", f"Looking for room {code} on this network…")

    def _clear_room(self) -> None:
        """Stop lending and drop the devices of the room."""
        with self.lock:
            remotes = [d for d in self.devices.values() if d.kind == "remote"]
            self.room = None
            self.local_host.code = secrets.token_hex(16)  # nobody else can use this device now
            if self.local_host.owner and self.local_host.owner != self.local_host.id:
                self.local_host.release(self.local_host.id)
        for d in remotes:
            self.remove_device(d.id)

    def _room_file(self) -> str | None:
        return os.path.join(self.state_dir, "room.json") if self.state_dir else None

    def _save_room(self) -> None:
        path = self._room_file()
        if not path:
            return
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            if self.room:
                with open(path, "w") as f:
                    json.dump({"code": self.room["code"], "role": self.room["role"]}, f)
                os.chmod(path, 0o600)
            elif os.path.exists(path):
                os.remove(path)
        except OSError:
            pass

    def _restore_room(self) -> None:
        path = self._room_file()
        if not path or not os.path.isfile(path) or self.room:
            return
        try:
            with open(path) as f:
                saved = json.load(f)
            self._enter_room(rooms.normalize(saved["code"]), "host" if saved.get("role") == "host" else "member")
        except (OSError, ValueError, KeyError, TypeError):
            pass

    def room_info(self) -> dict | None:
        if not self.room:
            return None
        with self.lock:
            members = [d.name for d in self.devices.values() if d.kind == "remote" and d.state != "offline"]
        info = {"code": self.room["code"], "role": self.room["role"], "host_name": self.room.get("host_name", "")}
        if self.room["role"] == "host":
            info["members"] = members
        else:
            room, now = self.room, time.time()
            info["connected"] = bool(self.local_host.last_contact and now - self.local_host.last_contact < 10)
            info["lent_to"] = self.local_host.owner_name if self.local_host.owner not in ("", self.local_host.id) else ""
            info["host_connected"] = bool(room.get("host_url") and now - room.get("info_at", 0) < HOST_FRESH_S)
            info["host_model"] = room.get("host_model") if info["host_connected"] else None
            info["host_old"] = bool(not room.get("host_url") and now - self._old_host_at < 30
                                    and now - room.get("since", now) > HOST_FRESH_S)
        return info

    # ---- the room host, seen from a member ----------------------------------------------
    def hello(self, nonce: str) -> dict | None:
        """The host's answer to /api/room/hello: a proof that it knows the room code."""
        room = self.room
        if not room or room["role"] != "host":
            return None
        nonce = str(nonce)[:128]
        return {"id": self.local_host.id, "version": __version__,
                "proof": rooms.proof(room["code"], self.local_host.id, nonce)}

    def check_host(self, url: str) -> bool:
        """Is the app at url the host of this device's room? It must prove that it knows the code.

        Only a checked host gets the room code from this device (for lending, room info and chat).
        """
        import urllib.error
        import urllib.request

        room = self.room
        if not room or room["role"] != "member":
            return False
        url = url.rstrip("/")
        nonce = secrets.token_hex(16)
        try:
            with urllib.request.urlopen(f"{url}/api/room/hello?nonce={nonce}", timeout=4) as r:
                data = json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code == 401 and str(e.headers.get("Server", "")).startswith("SwarmofHope/0."):
                self._old_host_at = time.time()  # an older app: it does not know /api/room/hello
            return False
        except Exception:
            return False
        if not isinstance(data, dict) or not rooms.proof_ok(room["code"], str(data.get("id", "")), nonce,
                                                            data.get("proof")):
            return False
        with self.lock:
            if self.room is not room:
                return False
            new = room.get("host_url") != url
            room["host_url"], room["host_id"] = url, str(data["id"])
        if new:
            self._host_info()
        return True

    def _drop_host(self) -> None:
        with self.lock:
            if self.room:
                for k in ("host_url", "host_id", "host_model", "info_at"):
                    self.room.pop(k, None)
            self._apps_joined.clear()

    def _host_info(self) -> None:
        """Ask the checked host for the room's model."""
        import urllib.error
        import urllib.request

        room = self.room
        url = room.get("host_url") if room and room["role"] == "member" else None
        if not url:
            return
        try:
            req = urllib.request.Request(f"{url}/api/room/info", headers={"X-Swarm-Code": room["code"]})
            with urllib.request.urlopen(req, timeout=4) as r:
                data = json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code in (401, 404):  # the code changed, or it is not a host now
                self._drop_host()
            return
        except Exception:
            return
        with self.lock:
            if self.room is room and room.get("host_url") == url:
                m = data.get("model") if isinstance(data, dict) else None
                room["host_model"] = {"id": str(m.get("id", "")), "name": str(m.get("name", ""))[:80]} \
                    if isinstance(m, dict) else None
                if data.get("host_name"):
                    room["host_name"] = str(data["host_name"])[:64]
                room["info_at"] = time.time()

    def _room_info_loop(self) -> None:
        while not self._stop.is_set():
            self._host_info()
            self._stop.wait(HOST_INFO_S)

    def host_room_info(self) -> dict:
        """The host's answer to /api/room/info."""
        m = self.model
        return {"version": __version__, "host_name": self.local_host.name,
                "model": {"id": m.id, "name": display_name(m.id)} if m else None}

    def _join_app(self, ip: str, msg: dict) -> None:
        """A room host is on the network. Check that it is this room's host (check_host).
        Then offer it this device for lending, if lending is on."""
        key = str(msg.get("id", ip))
        if time.time() - self._apps_joined.get(key, 0) < 10:
            return
        self._apps_joined[key] = time.time()
        import urllib.request

        room = self.room
        if not room or room["role"] != "member":
            return
        url = f"http://{ip}:{int(msg.get('http_port', 8470))}"
        if not self.check_host(url):
            return  # a host of another room, or a device that does not know the code
        if key not in self._apps_told:
            self._apps_told.add(key)
            room["host_name"] = room.get("host_name") or str(msg.get("name", ip))[:64]
            self.log("room", f"Joined room {room['code']}, hosted by {room['host_name']}.")
        local = self.devices.get(self.local_host.id)
        if not (self.worker_port and local is not None and local.enabled):
            return  # lending is off: this device only chats
        body = {"app": "swarmofhope", "v": 1, "kind": "worker", "id": self.local_host.id, "name": self.local_host.name,
                "port": self.worker_port, "platform": sysinfo.platform_label()}
        try:
            req = urllib.request.Request(f"{url}/api/join", data=json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json", "X-Swarm-Code": room["code"]})
            urllib.request.urlopen(req, timeout=4).read()
        except Exception:
            pass

    def _beacon_loop(self) -> None:
        """Say "app here" on the network, so workers can print it and join over HTTP."""
        sock = discovery.sender()
        told = False
        while not self._stop.is_set():
            if self.http_port:
                err = discovery.send(sock, {"app": "swarmofhope", "v": 1, "kind": "app", "id": self.local_host.id,
                                            "name": self.local_host.name, "http_port": self.http_port,
                                            "worker_port": self.worker_port, "room": self.role == "host"})
                local = self.devices.get(self.local_host.id)
                if self.role == "member" and self.worker_port and local is not None and local.enabled:
                    discovery.send(sock, {"app": "swarmofhope", "v": 1, "kind": "worker", "id": self.local_host.id,
                                          "name": self.local_host.name, "port": self.worker_port,
                                          "platform": sysinfo.platform_label()})
                self.disc["send_error"] = err
                if err and not told:
                    told = True
                    self.log("warn", f"Cannot send broadcasts on this network ({err}). {discovery.hint()}")
            self._stop.wait(2.0)

    def _discovery_loop(self) -> None:
        try:
            sock = discovery.listener()
        except OSError as e:
            self.disc["error"] = str(e)
            self.log("warn", f"Cannot listen for devices on this network ({e}). Add devices by address.")
            return
        self.disc["listening"] = True
        while not self._stop.is_set():
            try:
                raw, (ip, _) = sock.recvfrom(4096)
            except (socket.timeout, OSError):
                continue
            msg = discovery.parse(raw)
            if not msg or msg.get("id") == self.local_host.id:
                continue
            if msg["kind"] == "app":
                key = str(msg.get("id", ip))
                if (self.role == "member" and msg.get("room")
                        and time.time() - self._apps_joined.get(key, 0) >= 10):
                    threading.Thread(target=self._join_app, args=(ip, msg), daemon=True).start()
                continue
            self.disc["heard"] += 1
            self.disc["last_heard"] = time.time()
            if self.role != "host":
                continue  # only a room host splits a model over other devices
            if self._ignore.get(msg.get("id", ""), 0) > time.time():
                continue
            with self.lock:
                known = self.devices.get(msg.get("id", ""))
            port = int(msg.get("port", DEFAULT_PORT))
            if known is None or (known.host, known.port) != (ip, port):
                self.add_remote(ip, port, "network", msg.get("id"), msg.get("name"))
            elif known.state == "offline" and time.time() - (known.last_seen or 0) > 5:
                threading.Thread(target=self._probe, args=(known,), daemon=True).start()  # it came back

    # ---- planning ---------------------------------------------------------------
    def candidates(self) -> list[Device]:
        with self.lock:
            devs = [d for d in self.devices.values() if d.enabled and d.state == "online" and d.info
                    and not self._busy_elsewhere(d)]
        devs.sort(key=lambda d: (d.kind != "local", d.latency_ms or 0, d.id))
        return devs

    def _busy_elsewhere(self, d: Device) -> bool:
        """Is this device holding layers for another app's swarm, and in use?"""
        if d.kind == "local":
            return False
        owner = d.info.get("owner") or ""
        idle = d.info.get("idle_s")
        return bool(owner) and owner != self.local_host.id and (idle is None or idle < IDLE_S)

    def make_plan(self) -> list[tuple[Device, int, int, int]]:
        m = self.model
        if m is None:
            raise RuntimeError("No model yet. Add a model first.")
        devs = self.candidates()
        if not devs:
            raise RuntimeError("No device is lending memory. Turn on at least one device.")
        budget = lambda d: int(d.info.get("mem_budget", 0) * MEM_SHARE)
        if self.mode == "fewest":
            devs = sorted(devs, key=lambda d: -budget(d))
            for n in range(1, len(devs) + 1):
                parts = split_layers(m.per_layer, m.embed, m.head, [budget(d) for d in devs[:n]])
                if parts:
                    return [(d, s, e, b) for d, (s, e, b) in zip(devs[:n], parts)]
        else:
            devs = devs[: m.cfg.num_layers]
            while devs:
                parts = split_layers(m.per_layer, m.embed, m.head, [budget(d) for d in devs])
                if parts:
                    return [(d, s, e, b) for d, (s, e, b) in zip(devs, parts)]
                # drop the device with the least memory and try again
                devs.remove(min(devs, key=budget))
        need = m.total_bytes / 2**30
        have = sum(budget(d) for d in self.candidates()) / 2**30
        raise RuntimeError(f"Not enough memory: {display_name(m.id)} needs about {need:.1f} GB, "
                           f"the swarm has {have:.1f} GB free. Add a device or pick a smaller model.")

    def ensure_ready(self, on_event=None, timeout: float = 1800, _tries: int = 3) -> list[Device]:
        """Split the model over the devices and wait until each device has its layers."""
        with self.lock:
            if self.chain and all(d.state in ("online", "suspect") for d in self.chain):
                return self.chain
            plan = self.make_plan()
            self.epoch += 1
            epoch = self.epoch
            self.plan_state, self.plan_error = "loading", ""
            m = self.model
            for d in self.devices.values():
                d.start = d.end = -1
            for d, s, e, _ in plan:
                d.start, d.end = s, e
        index = m.store.index()
        for d, s, e, b in plan:
            h = {"op": "assign", "epoch": epoch, "model": m.id, "start": s, "end": e, "config": m.config,
                 "owner": self.local_host.id, "owner_name": self.local_host.name,
                 "generation_config": m.generation_config}
            if d.kind == "local":
                h["local_dir"] = m.folder
            else:
                h["index"] = {k: v for k, v in index.items() if _tensor_needed(k, s, e, m.cfg, "lm_head.weight" in index)}
                h["weights_url"] = self.weights_url_for(d)
            try:
                d.ctrl.call(h, timeout=30)
            except LinkError as err:
                if "busy:" in str(err) and _tries > 1:
                    # another app started to use this device since we last looked: plan again without it
                    try:
                        d.info, _ = d.ctrl.call({"op": "info"}, timeout=5)
                    except LinkError:
                        d.state = "offline"
                    self.log("info", f"{d.name} is in use by another app now. Planning again without it.")
                    return self.ensure_ready(on_event, timeout, _tries - 1)
                self._fail_plan(f"{d.name} could not take layers {s}-{e - 1}: {err}")
        names = ", ".join(f"{d.name} {s}-{e - 1}" for d, s, e, _ in plan)
        self.log("plan", f"Split {m.cfg.num_layers} layers over {len(plan)} device(s): {names}.")
        if on_event:
            on_event({"type": "plan", "devices": [d.name for d, *_ in plan]})
        t_end = time.time() + timeout
        while True:
            states = []
            for d, s, e, _ in plan:
                try:
                    info, _ = d.ctrl.call({"op": "info"}, timeout=5)
                    d.info = info
                except LinkError as err:
                    self._fail_plan(f"{d.name} stopped answering while it loaded its layers: {err}")
                if info.get("epoch") != epoch:
                    self._fail_plan(f"{d.name} has a newer assignment")
                if info["state"] == "error":
                    self._fail_plan(f"{d.name} could not load layers {s}-{e - 1}: {info['error']}")
                states.append(info["state"])
            if all(st == "ready" for st in states):
                break
            if time.time() > t_end:
                self._fail_plan("loading took too long")
            time.sleep(0.25)
        with self.lock:
            self.chain = [d for d, *_ in plan]
            self.chain_epoch = epoch
            self.plan_state = "ready"
        self.log("plan", "Every device has its layers. Ready.")
        return self.chain

    def _fail_plan(self, why: str):
        with self.lock:
            self.plan_state, self.plan_error, self.chain = "error", why, []
        self.log("warn", why)
        raise RuntimeError(why)

    weights_base = ""  # set by the HTTP server: http://<this device>:<port>

    def weights_url_for(self, d: Device) -> str:
        """The address a worker uses to fetch weights: this device's address on the worker's network."""
        host = "127.0.0.1"
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect((d.host, d.port or DEFAULT_PORT))
                host = s.getsockname()[0]
        except OSError:
            pass
        port = self.weights_base.rsplit(":", 1)[-1]
        return f"http://{host}:{port}/weights/{self.model.id}"

    # ---- generation ---------------------------------------------------------------
    def generate(self, ids: list[int], max_new: int = 256, temperature: float = 0.7, top_k: int = 40,
                 seed: int | None = None, on_event=None, cancel: threading.Event | None = None,
                 ticket: Ticket | None = None, gone=None) -> tuple[list[int], dict]:
        """Run one answer through the chain. Heals and continues if a device fails.

        The answer waits for its turn in the queue first. ticket: a place that the caller
        took with queue.join(); else this call takes one. gone(): true when the asker went away.
        """
        emit = on_event or (lambda e: None)
        rng = np.random.default_rng(seed)
        out: list[int] = []
        stats = {"prefill_s": 0.0, "decode_s": 0.0, "decode_tokens": 0, "heals": 0}
        if ticket is None:
            ticket = self.queue.join("here", force=True)
        waited = []

        def on_wait(ahead: int) -> None:
            waited.append(ahead)
            emit({"type": "queued", "ahead": ahead})

        if not self.queue.wait_turn(ticket, on_wait, gone or (lambda: cancel is not None and cancel.is_set())):
            emit({"type": "stopped"})
            return [], stats
        if waited:
            emit({"type": "queued", "ahead": 0})  # its turn now
        try:
            m = self.model
            heals = 0
            while True:
                chain = self.ensure_ready(on_event=emit)
                epoch = self.chain_epoch
                session = uuid.uuid4().hex
                feed = np.asarray(ids + out, dtype=np.int64)  # replay: prompt + tokens made so far
                pos = 0
                failed: Device | None = None
                try:
                    while len(out) < max_new:
                        if cancel is not None and cancel.is_set():
                            emit({"type": "stopped"})
                            return out, stats
                        t0 = time.perf_counter()
                        x: np.ndarray = feed
                        hops = []
                        for d in chain:
                            failed = d
                            h0 = time.perf_counter()
                            reply, x = d.data.call({"op": "forward", "epoch": epoch, "session": session, "pos": pos,
                                                    "top_k": max(top_k, 1)}, x, timeout=120)
                            rt = (time.perf_counter() - h0) * 1000
                            d.last_compute_ms, d.last_network_ms = reply["compute_ms"], max(rt - reply["compute_ms"], 0)
                            d.tokens_served += 1
                            hops.append({"id": d.id, "name": d.name, "compute_ms": round(reply["compute_ms"], 1),
                                         "network_ms": round(d.last_network_ms, 1)})
                        failed = None
                        dt = time.perf_counter() - t0
                        if len(feed) > 1:
                            stats["prefill_s"] += dt
                        else:
                            stats["decode_s"] += dt
                            stats["decode_tokens"] += 1
                        cand_ids, cand_logits = x[0].astype(np.int64), x[1]
                        if temperature <= 0:
                            tok = int(cand_ids[0])
                        else:
                            p = np.exp((cand_logits - cand_logits.max()) / temperature)
                            tok = int(rng.choice(cand_ids, p=p / p.sum()))
                        pos += len(feed)
                        if tok in m.stop_ids:
                            break
                        out.append(tok)
                        tps = stats["decode_tokens"] / stats["decode_s"] if stats["decode_s"] > 0 else None
                        emit({"type": "token", "id": tok, "hops": hops, "tokens_per_s": tps})
                        feed = np.asarray([tok], dtype=np.int64)
                    break
                except LinkError as err:
                    heals += 1
                    stats["heals"] = heals
                    who = failed.name if failed else "a device"
                    if failed is not None and failed.kind == "remote":
                        failed.state, failed.latency_ms, failed.error = "offline", None, str(err)
                    self._invalidate(f"{who} failed")
                    self.stats["heals"] += 1
                    self.log("heal", f"{who} stopped answering. Splitting the model over the devices that are left "
                                     f"and continuing from token {len(out)}.")
                    emit({"type": "heal", "device": who, "at_token": len(out), "error": str(err)})
                    if heals > 3:
                        raise RuntimeError(f"Too many failures in one answer. Last: {err}") from err
                finally:
                    for d in chain:
                        try:
                            d.data.call({"op": "reset", "epoch": epoch, "session": session}, timeout=3)
                        except LinkError:
                            pass
        finally:
            self.queue.leave(ticket)
        if stats["decode_tokens"]:
            self.stats["tokens_per_s"] = round(stats["decode_tokens"] / stats["decode_s"], 2)
        self.stats["answers"] += 1
        return out, stats

    # ---- for the UI -------------------------------------------------------------------
    def status(self) -> dict:
        with self.lock:
            devs = sorted(self.devices.values(), key=lambda d: (d.kind != "local", d.state == "offline", d.name.lower()))
            chain_ids = [d.id for d in self.chain]
            return {
                "device_id": self.local_host.id,
                "model": self.model.public() if self.model else None,
                "model_error": self.model_error,
                "models": self.list_models(),
                "devices": [d.public() for d in devs],
                "chain": chain_ids,
                "epoch": self.chain_epoch,
                "plan_state": self.plan_state,
                "plan_error": self.plan_error,
                "mode": self.mode,
                "busy": self.queue.running is not None,
                "queue": self.queue.info(),
                "stats": dict(self.stats),
                "events": list(self.events[-20:]),
                "downloads": dict(self.downloads),
                "room": self.room_info(),
                "discovery": dict(self.disc, port=discovery.DISCOVERY_PORT,
                                  lan=[ip for ip in sysinfo.lan_addresses() if not ip.startswith("127.")]),
            }


def _tensor_needed(name: str, start: int, end: int, cfg: Config, has_head: bool) -> bool:
    """Is this tensor part of layers [start, end) (plus the embedding or head that go with them)?"""
    if name.startswith("model.layers."):
        return start <= int(name.split(".")[2]) < end
    if name == "model.embed_tokens.weight":
        return start == 0 or (end == cfg.num_layers and (cfg.tie_embeddings or not has_head))
    if name in ("model.norm.weight", "lm_head.weight"):
        return end == cfg.num_layers
    return False
