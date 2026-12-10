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
"""
from __future__ import annotations

import json
import os
import socket
import threading
import time
import uuid
from dataclasses import dataclass, field

import numpy as np

from . import protocol, sysinfo
from .model import Config
from .plan import layer_bytes_from_store
from .weights import WeightStore
from .worker import DEFAULT_PORT, DISCOVERY_PORT, StageHost

HEARTBEAT_S = 1.0
GRACE_S = 10.0  # Wi-Fi power saving can drop a device for a few seconds; wait this long before "offline"
FORGET_S = 300.0
MODELS_CACHE_S = 5.0
MEM_SHARE = 0.8  # use at most this share of a device's free memory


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
                 device_id: str | None = None):
        self.models_dir = models_dir
        os.makedirs(models_dir, exist_ok=True)
        self.code = code or uuid.uuid4().hex[:8]
        self.grace_s = grace_s
        self.discovery = discovery
        self.local_host = StageHost(name or sysinfo.device_name(), models_dir, self.code, local_max_mem, device_id)
        self.lock = threading.RLock()
        self.gen_lock = threading.Lock()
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
        self._beat_lock = threading.Lock()
        self._models_cache: tuple[float, list[dict]] = (0.0, [])

    # ---- life ---------------------------------------------------------------
    def start(self) -> None:
        self._spawn(self._heartbeat_loop)
        if self.discovery:
            self._spawn(self._discovery_loop)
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
                        d.ctrl = RemoteLink(host, port, self.code, timeout=4)
                        d.data = RemoteLink(host, port, self.code, timeout=30)
                    return d
            d = Device(dev_id or f"{host}:{port}", name or host, host, port, "remote", source,
                       RemoteLink(host, port, self.code, timeout=4), RemoteLink(host, port, self.code, timeout=30))
            self.devices[d.id] = d
        self._spawn(lambda: self._probe(d))
        return d

    def _probe(self, d: Device) -> None:
        try:
            info, _ = d.ctrl.call({"op": "info"})
        except LinkError as e:
            d.error = str(e)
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

    def remove_device(self, dev_id: str) -> None:
        with self.lock:
            d = self.devices.get(dev_id)
            if d is None or d.kind == "local":
                return
            self.devices.pop(dev_id)
            if d in self.chain:
                self._invalidate(f"{d.name} was removed")
        try:
            d.ctrl.call({"op": "release"}, timeout=2)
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
        with self._beat_lock:  # one heartbeat in flight per device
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

    def _discovery_loop(self) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if hasattr(socket, "SO_REUSEPORT"):
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
            except OSError:
                pass
        try:
            sock.bind(("", DISCOVERY_PORT))
        except OSError as e:
            self.log("warn", f"Cannot listen for devices on this network ({e}). Add devices by address.")
            return
        sock.settimeout(1.0)
        while not self._stop.is_set():
            try:
                raw, (ip, _) = sock.recvfrom(4096)
                msg = json.loads(raw)
            except (socket.timeout, ValueError, OSError):
                continue
            if msg.get("app") != "swarmofhope" or msg.get("kind") != "worker" or msg.get("id") == self.local_host.id:
                continue
            with self.lock:
                known = self.devices.get(msg["id"])
            if known is None or (known.host, known.port) != (ip, int(msg.get("port", DEFAULT_PORT))):
                self.add_remote(ip, int(msg.get("port", DEFAULT_PORT)), "network", msg["id"], msg.get("name"))

    # ---- planning ---------------------------------------------------------------
    def candidates(self) -> list[Device]:
        with self.lock:
            devs = [d for d in self.devices.values() if d.enabled and d.state == "online" and d.info]
        devs.sort(key=lambda d: (d.kind != "local", d.latency_ms or 0, d.id))
        return devs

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

    def ensure_ready(self, on_event=None, timeout: float = 1800) -> list[Device]:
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
                 "generation_config": m.generation_config}
            if d.kind == "local":
                h["local_dir"] = m.folder
            else:
                h["index"] = {k: v for k, v in index.items() if _tensor_needed(k, s, e, m.cfg, "lm_head.weight" in index)}
                h["weights_url"] = self.weights_url_for(d)
            try:
                d.ctrl.call(h, timeout=30)
            except LinkError as err:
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
                 seed: int | None = None, on_event=None, cancel: threading.Event | None = None) -> tuple[list[int], dict]:
        """Run one answer through the chain. Heals and continues if a device fails."""
        emit = on_event or (lambda e: None)
        rng = np.random.default_rng(seed)
        out: list[int] = []
        stats = {"prefill_s": 0.0, "decode_s": 0.0, "decode_tokens": 0, "heals": 0}
        with self.gen_lock:
            m = self.model
            if m is None:
                raise RuntimeError("No model yet. Add a model first.")
            limit = context_limit(m)
            if len(ids) >= limit:
                raise ValueError(f"The conversation is {len(ids)} tokens; this model reads at most {limit}. "
                                 "Start a new chat.")
            max_new = min(max_new, limit - len(ids))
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
                            tok = int(cand_ids[sample_index(cand_logits, temperature, rng)])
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
                    for d in chain:  # free the KV cache; skip devices already known to be gone
                        if d is failed or d.state == "offline":
                            continue
                        try:
                            d.data.call({"op": "reset", "epoch": epoch, "session": session}, timeout=3)
                        except LinkError:
                            pass
        if stats["decode_tokens"]:
            self.stats["tokens_per_s"] = round(stats["decode_tokens"] / stats["decode_s"], 2)
        self.stats["answers"] += 1
        return out, stats

    # ---- for the UI -------------------------------------------------------------------
    def status(self) -> dict:
        t, models = self._models_cache
        if time.time() - t > MODELS_CACHE_S:  # the UI polls every second; do not read the disk each time
            models = self.list_models()
            self._models_cache = (time.time(), models)
        with self.lock:
            devs = sorted(self.devices.values(), key=lambda d: (d.kind != "local", d.state == "offline", d.name.lower()))
            chain_ids = [d.id for d in self.chain]
            return {
                "device_id": self.local_host.id,
                "model": self.model.public() if self.model else None,
                "model_error": self.model_error,
                "models": models,
                "devices": [d.public() for d in devs],
                "chain": chain_ids,
                "epoch": self.chain_epoch,
                "plan_state": self.plan_state,
                "plan_error": self.plan_error,
                "mode": self.mode,
                "busy": self.gen_lock.locked(),
                "stats": dict(self.stats),
                "events": list(self.events[-20:]),
                "downloads": dict(self.downloads),
            }


def context_limit(m: "LocalModel") -> int:
    """Longest prompt + answer the model was trained for (the KV cache grows with it)."""
    n = m.config.get("max_position_embeddings") or 4096
    return max(int(n), 16)


def sample_index(logits: np.ndarray, temperature: float, rng: np.random.Generator) -> int:
    """Pick one of the top-k candidates. Works in float64 so the weights always sum to 1."""
    z = (np.asarray(logits, dtype=np.float64) - float(np.max(logits))) / temperature
    p = np.exp(z)
    p /= p.sum()
    return int(rng.choice(len(p), p=p))


def _tensor_needed(name: str, start: int, end: int, cfg: Config, has_head: bool) -> bool:
    """Is this tensor part of layers [start, end) (plus the embedding or head that go with them)?"""
    if name.startswith("model.layers."):
        return start <= int(name.split(".")[2]) < end
    if name == "model.embed_tokens.weight":
        return start == 0 or (end == cfg.num_layers and (cfg.tie_embeddings or not has_head))
    if name in ("model.norm.weight", "lm_head.weight"):
        return end == cfg.num_layers
    return False
