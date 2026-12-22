"""The coordinator: finds devices, splits the model across them, runs each answer, and heals.

One device in a group runs the coordinator (the app). It:
  * keeps the model files and the tokenizer;
  * finds workers on the local network (UDP broadcast) or by address;
  * checks each device every second (heartbeat) and measures latency;
  * splits the layers across the online devices by their free memory;
  * sends each token through the chain of devices, in layer order;
  * when a device fails during an answer, splits again over the devices
    that are left and replays the prompt and the tokens made so far,
    so the answer continues and nothing is lost;
  * guesses several tokens on this device and lets the chain check them in one
    trip (speculative decoding, see speculative.py);
  * gives fewer layers to a device on a low battery, a hot device, or a device
    busy with other work, and moves layers while the model talks, with the KV
    cache of the answer, so the answer goes on without a restart (balance.py).

The coordinator also holds layers itself (it is a device too).

In a room, the host runs every question of the room, one at a time, in the order that
they arrive (Queue). A member sends its questions to the host that proved it knows the
room code (check_host). Traffic between devices is encrypted (secure.py).
"""
from __future__ import annotations

import json
import os
import secrets
import socket
import threading
import time
import urllib.parse
import uuid
from dataclasses import dataclass, field

import numpy as np

from . import __version__, balance, discovery, protocol, rooms, secure, sysinfo
from .model import FAMILIES, Config, Stage
from .mlx_engine import make_stage
from .plan import layer_bytes_from_store
from .speculative import AdaptiveK, LookupDrafter, ModelDrafter, same_tokens, verify
from .weights import WeightStore, incomplete_files
from .worker import DEFAULT_PORT, IDLE_S, StageHost, WorkerServer

HEARTBEAT_S = 1.0
GRACE_S = 10.0  # Wi-Fi power saving can drop a device for a few seconds; wait this long before "offline"
FORGET_S = 300.0
MEM_SHARE = 0.8  # use at most this share of a device's free memory
QUEUE_MAX = 20  # questions that can wait for the model at one time
HOST_INFO_S = 5.0  # a member asks its host for the room's model this often
HOST_FRESH_S = 15.0  # the host is "connected" when it answered in this time
BALANCE_S = 2.0  # look at the battery and load of the devices this often
DRAFT_MAX_SHARE = 0.25  # a draft model is at most this share of the size of the big model
SPEC_MODES = ("auto", "lookup", "model", "off")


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
    """One encrypted TCP connection to a worker. Thread-safe (one request at a time).

    The worker must prove that it knows the code. need_code=False (a device that a person added by its
    address) also takes a worker that was started with no code: checked is False then.
    """

    def __init__(self, host: str, port: int, code: str, timeout: float = 15.0, kind: str = "group",
                 need_code: bool = False):
        self.host, self.port, self.code, self.timeout = host, port, code, timeout
        self.kind, self.need_code = kind, need_code
        self.checked: bool | None = None  # None: not connected yet
        self.sock: socket.socket | None = None
        self.lock = threading.Lock()

    def _connect(self) -> socket.socket:
        # after one good proof, never go back to an unchecked link
        s, self.checked = secure.connect_node(self.host, self.port, self.code, self.kind, self.timeout,
                                              self.need_code or bool(self.checked))
        return s

    def call(self, header: dict, array: np.ndarray | None = None, timeout: float | None = None):
        with self.lock:
            for attempt in (0, 1):
                sent = False
                try:
                    if self.sock is None:
                        self.sock = self._connect()
                    sent = True
                    self.sock.settimeout(timeout or self.timeout)
                    protocol.send(self.sock, header, array)
                    reply, out = protocol.recv(self.sock)
                    break
                except (OSError, ConnectionError, ValueError) as e:
                    self.close_locked()
                    if isinstance(e, (secure.WrongCode, secure.Unverified, secure.NotEncrypted)):
                        raise LinkError(f"{self.host}:{self.port}: {e}") from e
                    # retry once, on a new connection, only for requests that are safe to send again (an
                    # assign with the same epoch gives the same layers), or when nothing was sent yet
                    if attempt == 1 or (sent and header.get("op") not in ("ping", "info", "reset", "assign")):
                        raise LinkError(f"{self.host}:{self.port}: {header.get('op')}"
                                        f"{'' if sent else ' (connecting)'}: {e}") from e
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
            "platform": i.get("platform", ""), "cpus": i.get("cpus", 0), "engine": i.get("engine", "numpy"),
            "mem_free_gb": round(i.get("mem_budget", 0) / 2**30, 2),
            "mem_total_gb": round(i.get("mem_total", 0) / 2**30, 1),
            "state": self.state, "enabled": self.enabled,
            "latency_ms": None if self.latency_ms is None else round(self.latency_ms, 1),
            "layers": None if self.start < 0 else [self.start, self.end],
            "load_state": i.get("state", ""), "load_progress": i.get("progress", 0), "fetched_mb": i.get("fetched_mb", 0),
            "load_error": i.get("error", ""), "compute_ms": round(self.last_compute_ms, 1),
            "network_ms": round(self.last_network_ms, 1), "tokens_served": self.tokens_served, "error": self.error,
            "owner": i.get("owner", ""), "owner_name": i.get("owner_name", ""),
            "power": i.get("power"), "factor": balance.power_factor(i.get("power")),
            "power_why": balance.why(i.get("power")),
            "checked": True if self.kind == "local" else getattr(self.ctrl, "checked", None),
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
    int8_sizes: tuple = ()  # (per_layer, embed, head) with int8 weights
    tokenizer: object = None
    chat_format: str = "plain"
    stop_ids: set = field(default_factory=set)
    template: object = None  # ChatTemplate, for chat_format "template" and "chatml"

    @property
    def total_bytes(self) -> int:
        return sum(self.per_layer) + self.embed + self.head

    def sizes(self, weights: str) -> tuple[list[int], int, int]:
        """Bytes in memory of each layer, the embedding and the head, for float32 or int8 weights."""
        return self.int8_sizes if weights == "int8" and self.int8_sizes else (self.per_layer, self.embed, self.head)

    def public(self) -> dict:
        per, embed, head = self.sizes("int8")
        return {"id": self.id, "name": display_name(self.id), "layers": self.cfg.num_layers,
                "memory_gb": round(self.total_bytes / 2**30, 2),
                "memory_gb_int8": round((sum(per) + embed + head) / 2**30, 2),
                "family": FAMILIES.get(self.cfg.model_type, self.cfg.model_type),
                "chat": self.chat_format}


def display_name(model_id: str) -> str:
    return model_id.split("--")[-1].replace("-", " ")


SUPPORTED = tuple(FAMILIES)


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
    m = LocalModel(model_id, folder, config, gen, cfg, store, per, embed, head,
                   layer_bytes_from_store(store, cfg, "int8"))
    m.stop_ids = set(cfg.eos_ids)
    tp = os.path.join(folder, "tokenizer.json")
    if os.path.exists(tp):
        from tokenizers import Tokenizer

        m.tokenizer = Tokenizer.from_file(tp)
        vocab = m.tokenizer.get_vocab()
        if "<|im_start|>" in vocab:
            m.chat_format = "chatml"
            # Many models share ChatML, but each has its own default system prompt ("You are Qwen,
            # created by Alibaba Cloud..."). Without it, Qwen2.5 can say that it is Claude.
            m.template = ChatTemplate.load(folder)
            m.stop_ids.add(vocab["<|im_end|>"])
        elif "<|start_header_id|>" in vocab:
            m.chat_format = "llama3"
            for t in ("<|eot_id|>", "<|end_of_text|>"):
                if t in vocab:
                    m.stop_ids.add(vocab[t])
        elif "<start_of_turn>" in vocab:  # Gemma
            m.chat_format = "gemma"
            m.stop_ids.add(vocab["<end_of_turn>"])
        elif "<|assistant|>" in vocab and "<|end|>" in vocab:  # Phi-3
            m.chat_format = "phi3"
            m.stop_ids.add(vocab["<|end|>"])
        else:  # any other model: the chat template that comes with it (Mistral, SmolLM, ...)
            m.template = ChatTemplate.load(folder)
            if m.template is not None:
                m.chat_format = "template"
                if m.template.eos_token in vocab:
                    m.stop_ids.add(vocab[m.template.eos_token])
    return m


class ChatTemplate:
    """The Jinja chat template of a model (tokenizer_config.json or chat_template.jinja)."""

    def __init__(self, source: str, bos_token: str = "", eos_token: str = ""):
        from jinja2.sandbox import ImmutableSandboxedEnvironment

        def raise_exception(msg):
            raise ValueError(msg)

        env = ImmutableSandboxedEnvironment(trim_blocks=True, lstrip_blocks=True)
        env.globals["raise_exception"] = raise_exception
        env.globals["strftime_now"] = lambda fmt: time.strftime(fmt)
        self.template = env.from_string(source)
        self.bos_token, self.eos_token = bos_token, eos_token

    @classmethod
    def load(cls, folder: str) -> "ChatTemplate | None":
        """None when the model has no template, or jinja2 is not installed."""
        tc = {}
        try:
            with open(os.path.join(folder, "tokenizer_config.json")) as f:
                tc = json.load(f)
        except (OSError, ValueError):
            pass
        source = tc.get("chat_template")
        if isinstance(source, list):  # named templates
            source = next((t.get("template") for t in source if t.get("name") == "default"), None)
        jp = os.path.join(folder, "chat_template.jinja")
        if os.path.exists(jp):
            with open(jp) as f:
                source = f.read()
        if not isinstance(source, str) or not source:
            return None
        token = lambda v: (v.get("content", "") if isinstance(v, dict) else v) or ""
        try:
            return cls(source, token(tc.get("bos_token")), token(tc.get("eos_token")))
        except Exception:  # no jinja2, or a template it cannot read
            return None

    def render(self, messages: list[dict]) -> str:
        return self.template.render(messages=messages, add_generation_prompt=True,
                                    bos_token=self.bos_token, eos_token=self.eos_token)


def render_chat(fmt: str, messages: list[dict], template: "ChatTemplate | None" = None) -> str:
    """Turn chat messages into the prompt text the model was trained on."""
    if fmt in ("template", "chatml") and template is not None:
        try:
            return template.render(messages)
        except Exception:
            pass  # a template that refuses these messages (for example a system message): the formats below
    if fmt == "gemma":  # no system role: it goes before the first user message
        out, system = "<bos>", ""
        for m in messages:
            if m["role"] == "system":
                system += m["content"] + "\n\n"
                continue
            content = system + m["content"] if m["role"] == "user" else m["content"]
            system = "" if m["role"] == "user" else system
            out += f"<start_of_turn>{'model' if m['role'] == 'assistant' else 'user'}\n{content}<end_of_turn>\n"
        return out + "<start_of_turn>model\n"
    if fmt == "phi3":
        return "".join(f"<|{m['role']}|>\n{m['content']}<|end|>\n" for m in messages) + "<|assistant|>\n"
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
def split_layers(per: list[int], embed: int, head: int, budgets: list[int],
                 weights: list[float] | None = None) -> list[tuple[int, int, int]] | None:
    """Give each device a run of layers, close to its share, and never over its memory budget.

    The share is in proportion to the budget, or to weights when given (budget x power factor).
    The first device also holds the embedding, the last the head. Returns
    (start, end, bytes) per device, or None if it does not fit.
    """
    n, d = len(per), len(budgets)
    if d == 0 or d > n or sum(per) + embed + head > sum(budgets):
        return None
    shares = list(weights) if weights is not None else list(budgets)
    if sum(shares) <= 0:
        shares = list(budgets)
    cum = [0]
    for b in per:
        cum.append(cum[-1] + b)  # bytes of layers [0, i)
    total = cum[n] + embed + head
    out, s, acc = [], 0, 0.0
    for k in range(d):
        acc += shares[k] / sum(shares) * total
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
        # How devices keep the weights. auto: float32 if the model fits, else int8 (a quarter of the memory).
        self.weights = "auto"
        self.chain_weights = ""  # what the devices of the chain use now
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
        self.weights_code = secrets.token_hex(16)  # opens only the weights; goes to a device with its layers
        self.weights_pin = ""  # the fingerprint of this app's certificate, set by the HTTP server
        self._old_told: set[str] = set()
        self._old_host_at = 0.0  # when a host of an older version last answered
        # Speculative decoding: mode auto = a draft model if one fits, else prompt lookup.
        self.spec = {"mode": "auto", "k": 4, "draft": ""}
        self._lookup = LookupDrafter()
        self._drafter = None
        self._drafter_key: tuple | None = None
        self._draft_bytes = 0
        self._draft_pick: dict[str, str] = {}
        self.spec_stats = {"drafter": "", "trips": 0, "drafted": 0, "kept": 0, "tokens": 0}
        # Live re-split by battery, charger, load and heat.
        self.balance = True  # split by memory x power factor (False: by memory only)
        self.auto_balance = True  # look every BALANCE_S and move layers by itself
        self.next_plan: dict | None = None  # {"epoch", "plan", "state", "why"}: layers that load for a move
        self._switch_epoch = 0
        self._last_move = 0.0
        self.run_lock = threading.Lock()  # held while an answer runs; a move between answers takes it
        self.stats.update(moves=0, tokens_per_trip=None, last_move_ms=None, last_move_mb=None)

    @property
    def link_code(self) -> str:
        """The code this app sends to other devices: the room code in a room, else the group code."""
        return self.room["code"] if self.room else self.code

    def _links(self, host: str, port: int, source: str) -> tuple[RemoteLink, RemoteLink]:
        """The links to a worker, for control and for data."""
        code, kind = self.link_code, "room" if self.room else "group"
        need = source != "address"  # only a person who typed an address can take a worker with no code
        return (RemoteLink(host, port, code, 4, kind, need), RemoteLink(host, port, code, 30, kind, need))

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
        self._spawn(self._balance_loop)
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
                    out.append({"id": name, "name": display_name(name),
                                "family": FAMILIES.get(c.get("model_type"), c.get("model_type")),
                                "layers": c.get("num_hidden_layers"), "supported": c.get("model_type") in SUPPORTED,
                                "incomplete": bool(incomplete_files(folder))})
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
                        d.ctrl, d.data = self._links(host, port, d.source)
                    return d
            d = Device(dev_id or f"{host}:{port}", name or host, host, port, "remote", source,
                       *self._links(host, port, source))
            self.devices[d.id] = d
        self._spawn(lambda: self._probe(d))
        return d

    def _probe(self, d: Device) -> None:
        try:
            info, _ = d.ctrl.call({"op": "info"})
        except LinkError as e:
            wrong = secure.WRONG_CODE in str(e) or secure.NO_CODE in str(e)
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
            if getattr(d.ctrl, "checked", None) is False:
                self.log("warn", f"The link to {d.name} is encrypted, but {d.name} was started with no code, so this "
                                 "device cannot check who answers there. Start its worker with --code or --room.")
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
            self.next_plan = None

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
                if d in self.chain and info.get("epoch") not in (self.chain_epoch, self._switch_epoch):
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
    def check_host(self, url: str) -> bool:
        """Is the app at url (https://address:port) the host of this device's room? It must prove that it
        knows the code. From then on this device talks only to that app, by its certificate (host_pin).

        Only a checked host gets anything from this device (for lending, room info and chat).
        """
        room = self.room
        if not room or room["role"] != "member":
            return False
        url = url.rstrip("/")
        u = urllib.parse.urlsplit(url)
        try:
            pin, data = secure.check_app(u.hostname, u.port or 8470, room["code"], "room")
        except secure.NotEncrypted:
            self._old_host_at = time.time()  # an older app: it does not talk encrypted
            return False
        except (OSError, ValueError):
            return False
        with self.lock:
            if self.room is not room:
                return False
            new = (room.get("host_url"), room.get("host_pin")) != (url, pin)
            room["host_url"], room["host_pin"], room["host_id"] = url, pin, str(data.get("id", ""))
        if new:
            self._host_info()
        return True

    def host_connection(self, timeout: float = 4.0) -> "tuple[secure.HTTPS, dict] | None":
        """An encrypted connection to the checked host, and the header with the room code for it."""
        with self.lock:
            room = self.room
            if not room or room["role"] != "member" or not room.get("host_url"):
                return None
            u = urllib.parse.urlsplit(room["host_url"])
            return (secure.HTTPS(u.hostname, u.port or 8470, timeout, room["host_pin"]),
                    {"X-Swarm-Code": room["code"]})

    def _drop_host(self) -> None:
        with self.lock:
            if self.room:
                for k in ("host_url", "host_pin", "host_id", "host_model", "info_at"):
                    self.room.pop(k, None)
            self._apps_joined.clear()

    def _host_info(self) -> None:
        """Ask the checked host for the room's model."""
        room = self.room
        url = room.get("host_url") if room else None
        to_host = self.host_connection()
        if not to_host:
            return
        conn, headers = to_host
        try:
            status, data = conn.ask("GET", "/api/room/info", None, headers)
        except secure.WrongCode:  # another certificate: check it again before it gets the code
            self._drop_host()
            return
        except Exception:
            return
        finally:
            conn.close()
        if status in (401, 404):  # the code changed, or it is not a host now
            self._drop_host()
        if status != 200:
            return
        with self.lock:
            if self.room is room and room.get("host_url") == url:
                m = data.get("model")
                room["host_model"] = {"id": str(m.get("id", "")), "name": str(m.get("name", ""))[:80]} \
                    if isinstance(m, dict) else None
                if data.get("host_name"):
                    room["host_name"] = str(data["host_name"])[:64]
                room["info_at"] = time.time()

    def _room_info_loop(self) -> None:
        while not self._stop.is_set():
            self._host_info()
            self._stop.wait(HOST_INFO_S)

    def old_device(self, ip: str) -> None:
        """A device with a version that does not talk encrypted tried to join. Say so, once per address."""
        if ip not in self._old_told and len(self._old_told) < 100:
            self._old_told.add(ip)
            self.log("warn", f"The device at {ip} runs an older version of Covalent that does not encrypt. Update it to join.")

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
        room = self.room
        if not room or room["role"] != "member":
            return
        url = f"https://{ip}:{int(msg.get('http_port', 8470))}"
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
        to_host = self.host_connection()
        if not to_host:
            return
        try:
            to_host[0].ask("POST", "/api/join", body, to_host[1])
        except Exception:
            pass
        finally:
            to_host[0].close()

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

    def make_plan(self) -> "Plan":
        """Which device holds which layers, and if the devices keep the weights as float32 or int8."""
        m = self.model
        if m is None:
            raise RuntimeError("No model yet. Add a model first.")
        devs = self.candidates()
        if not devs:
            raise RuntimeError("No device is lending memory. Turn on at least one device.")
        def budget(d: Device) -> int:
            b = int(d.info.get("mem_budget", 0) * MEM_SHARE)
            if d.kind == "local":
                b -= self._draft_bytes  # the draft model lives on this device too
            return max(b, 0)

        factor = lambda d: balance.power_factor(d.info.get("power")) if self.balance else 1.0
        weight = lambda d: budget(d) * factor(d)

        # int8 only if every device can (an older worker keeps float32), and only when float32
        # does not fit (auto), because int8 makes each token slower to compute
        all_int8 = all("int8" in (d.info.get("features") or []) for d in devs)
        tries = {"float32": ["float32"], "int8": ["int8"]}.get(self.weights, ["float32", "int8"])
        tries = [w for w in tries if w == "float32" or all_int8] or ["float32"]
        for w in tries:
            plan = self._plan_for(devs, m.sizes(w), budget, factor, weight)
            if plan:
                return Plan(plan, w)
        per, embed, head = m.sizes(tries[-1])
        need = (sum(per) + embed + head) / 2**30
        have = sum(budget(d) for d in self.candidates()) / 2**30
        raise RuntimeError(f"Not enough memory: {display_name(m.id)} needs about {need:.1f} GB, "
                           f"the swarm has {have:.1f} GB free. Add a device or pick a smaller model.")

    def _plan_for(self, devs: list[Device], sizes: tuple, budget, factor, weight):
        """The split for one weight format, or None if it does not fit."""
        m = self.model
        per, embed, head = sizes

        def fit(group: list[Device]):
            parts = split_layers(per, embed, head, [budget(d) for d in group],
                                 [weight(d) for d in group])
            return [(d, s, e, b) for d, (s, e, b) in zip(group, parts)] if parts else None

        if self.mode == "fewest":
            devs = sorted(devs, key=lambda d: -weight(d))
            for n in range(1, len(devs) + 1):
                plan = fit(devs[:n])
                if plan:
                    return plan
        else:
            devs = devs[: m.cfg.num_layers]
            # a device on a nearly empty battery (or very hot or busy) sits out if the others can hold the model
            strong = [d for d in devs if factor(d) >= balance.MIN_FACTOR]
            if strong and len(strong) < len(devs):
                plan = fit(strong)
                if plan:
                    return plan
            while devs:
                plan = fit(devs)
                if plan:
                    return plan
                # drop the device with the least memory and try again
                devs.remove(min(devs, key=budget))
        return None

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
            h = self._assign_header("assign", m, index, d, s, e, epoch, plan.weights)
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
                if d.kind == "remote" and _tries > 1:
                    try:
                        d.ctrl.call({"op": "ping"}, timeout=5)
                    except LinkError:  # it left too: the devices that are left can still hold the model
                        d.state, d.latency_ms, d.error = "offline", None, str(err)
                        self.log("leave", f"{d.name} is offline. Planning again without it.")
                        return self.ensure_ready(on_event, timeout, _tries - 1)
                self._fail_plan(f"{d.name} could not take layers {s}-{e - 1}: {err}")
        names = ", ".join(f"{d.name} {s}-{e - 1}" for d, s, e, _ in plan)
        kept = " The weights are kept as int8 to fit." if plan.weights == "int8" else ""
        self.log("plan", f"Split {m.cfg.num_layers} layers over {len(plan)} device(s): {names}.{kept}")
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
            self.chain_weights = plan.weights
            self.plan_state = "ready"
            self.next_plan = None
        self.log("plan", "Every device has its layers. Ready.")
        return self.chain

    def _assign_header(self, op: str, m: "LocalModel", index: dict, d: Device, s: int, e: int, epoch: int,
                       weights: str = "float32") -> dict:
        h = {"op": op, "epoch": epoch, "model": m.id, "start": s, "end": e, "config": m.config, "weights": weights,
             "owner": self.local_host.id, "owner_name": self.local_host.name,
             "generation_config": m.generation_config}
        if d.kind == "local":
            h["local_dir"] = m.folder
        else:
            h["index"] = {k: v for k, v in index.items() if _tensor_needed(k, s, e, m.cfg, "lm_head.weight" in index)}
            h["weights_url"] = self.weights_url_for(d)
            h["weights_code"], h["weights_pin"] = self.weights_code, self.weights_pin
        return h

    # ---- live re-split (battery, charger, load, heat) ---------------------------
    def _balance_loop(self) -> None:
        while not self._stop.wait(BALANCE_S):
            if self.balance and self.auto_balance:
                try:
                    self.rebalance_now()
                except Exception as e:  # never stop the loop
                    self.log("warn", f"Could not check the split: {e}")

    def rebalance_now(self, force: bool = False) -> str:
        """Start a move of layers if the power factors call for a new split. Returns what it did.

        The new layers load beside the old ones while answers go on. When all devices have
        them, the switch happens between two trips of the running answer (or at once when
        no answer runs). The KV cache of the answer moves with the layers.
        """
        with self.lock:
            if self.plan_state != "ready" or not self.chain or self.model is None:
                return "no split yet"
            if self.next_plan is not None:
                return "a move is in progress"
            if not force and time.time() - self._last_move < balance.MOVE_COOLDOWN_S:
                return "waiting after the last move"
            old = {d.id: (d.start, d.end) for d in self.chain}
            m = self.model
        try:
            plan = self.make_plan()
        except RuntimeError:
            return "no split fits"
        new = {d.id: (s, e) for d, s, e, _ in plan}
        moved = balance.layers_moved(old, new)
        if new == old and plan.weights == self.chain_weights:
            return "balanced"
        if not force and moved < balance.min_move(m.cfg.num_layers) and set(new) == set(old):
            return "change too small"
        if any("prepare" not in (d.info.get("features") or []) for d, *_ in plan):
            return "a device has an older version"
        reasons = [f"{d.name}: {balance.why(d.info.get('power'))}" for d, *_ in plan
                   if balance.why(d.info.get("power"))]
        gone = [d.name for d in self.chain if d.id not in new]
        if gone:
            reasons.append(f"{', '.join(gone)} sits out")
        with self.lock:
            if self.next_plan is not None or self.model is not m or self.plan_state != "ready":
                return "a move is in progress"
            self.epoch += 1
            self.next_plan = {"epoch": self.epoch, "plan": plan, "state": "loading", "why": "; ".join(reasons),
                              "moved": moved}
            np_ = self.next_plan
        self._spawn(lambda: self._prepare(np_, m))
        return "moving"

    def _prepare(self, np_: dict, m: "LocalModel") -> None:
        epoch, plan = np_["epoch"], np_["plan"]
        index = m.store.index()
        try:
            for d, s, e, _ in plan:
                d.ctrl.call(self._assign_header("prepare", m, index, d, s, e, epoch, plan.weights), timeout=30)
            t_end = time.time() + 900
            while True:
                if self.next_plan is not np_:
                    raise LinkError("the split changed while layers loaded")
                states = []
                for d, *_ in plan:
                    info, _ = d.ctrl.call({"op": "info"}, timeout=5)
                    d.info = info
                    nxt = info.get("next") or {}
                    if nxt.get("epoch") != epoch:
                        raise LinkError(f"{d.name} has other next layers")
                    if nxt.get("state") == "error":
                        raise LinkError(f"{d.name} could not load its next layers: {nxt.get('error')}")
                    states.append(nxt.get("state"))
                if all(st == "ready" for st in states):
                    break
                if time.time() > t_end:
                    raise LinkError("the next layers took too long to load")
                time.sleep(0.2)
        except LinkError as err:
            with self.lock:
                if self.next_plan is np_:
                    self.next_plan = None
            for d, *_ in plan:
                try:
                    d.ctrl.call({"op": "drop_next"}, timeout=3)
                except LinkError:
                    pass
            self.log("warn", f"Layers were not moved: {err}")
            return
        with self.lock:
            if self.next_plan is not np_:
                return
            np_["state"] = "ready"
        if self.run_lock.acquire(blocking=False):  # no answer runs: switch now
            try:
                self._switch(None, 0)
            except LinkError as err:
                self._invalidate(f"a move failed ({err})")
            finally:
                self.run_lock.release()

    def _switch(self, session: str | None, length: int) -> bool:
        """Use the prepared split now. Send the KV cache of session (length tokens) with each moved layer."""
        t_switch = time.perf_counter()
        with self.lock:
            np_ = self.next_plan
            if not np_ or np_["state"] != "ready" or not self.chain:
                return False
            plan, new_epoch = np_["plan"], np_["epoch"]
            old_chain, old_epoch = list(self.chain), self.chain_epoch
            self._switch_epoch = new_epoch
        try:
            transfers = []
            if session and length > 0:
                for d, s, e, _ in plan:
                    for od in old_chain:
                        a, b = max(s, od.start), min(e, od.end)
                        if od is not d and a < b:
                            _, kv = od.data.call({"op": "export_kv", "epoch": old_epoch, "session": session,
                                                  "start": a, "end": b, "length": length}, timeout=60)
                            transfers.append((d, a, kv))
            for d, *_ in plan:
                d.ctrl.call({"op": "commit", "epoch": new_epoch, "session": session or "",
                             "owner": self.local_host.id, "owner_name": self.local_host.name}, timeout=30)
            for d, a, kv in transfers:
                d.data.call({"op": "import_kv", "epoch": new_epoch, "session": session, "start": a}, kv, timeout=60)
        except LinkError:
            with self.lock:
                if self.next_plan is np_:
                    self.next_plan = None
                self._switch_epoch = 0
            raise
        new_ids = {d.id for d, *_ in plan}
        with self.lock:
            for d in self.devices.values():
                d.start = d.end = -1
            for d, s, e, _ in plan:
                d.start, d.end = s, e
            self.chain, self.chain_epoch, self.plan_state = [d for d, *_ in plan], new_epoch, "ready"
            self.chain_weights = plan.weights
            self.next_plan, self._switch_epoch = None, 0
            self.stats["moves"] += 1
            self.stats["last_move_ms"] = round((time.perf_counter() - t_switch) * 1000, 1)
            self.stats["last_move_mb"] = round(sum(kv.nbytes for *_, kv in transfers) / 2**20, 2)
            self._last_move = time.time()
        for od in old_chain:
            if od.id not in new_ids:
                try:
                    od.ctrl.call({"op": "release", "owner": self.local_host.id}, timeout=3)
                except LinkError:
                    pass
        names = ", ".join(f"{d.name} {s}-{e - 1}" for d, s, e, _ in plan)
        mb = sum(kv.nbytes for *_, kv in transfers) / 2**20
        moved = f" with {mb:.1f} MB of the answer's cache" if transfers else ""
        self.log("move", f"Moved {np_['moved']} layer(s) while the model ran{moved}: {names}."
                         + (f" Why: {np_['why']}." if np_["why"] else ""))
        return True

    # ---- speculative decoding -----------------------------------------------------
    def set_speed(self, body: dict) -> None:
        """Settings from /api/settings: speculative mode, draft model, guesses per round, weight format,
        battery-aware split."""
        with self.lock:
            if body.get("speculative") in SPEC_MODES:
                self.spec["mode"] = body["speculative"]
            if "draft" in body:
                self.spec["draft"] = str(body["draft"] or "")
                self._drafter_key = None
            if "draft_k" in body:
                self.spec["k"] = max(1, min(8, int(body["draft_k"])))
            if body.get("weights") in ("auto", "float32", "int8") and body["weights"] != self.weights:
                self.weights = body["weights"]
                self._invalidate("the weight format changed")
            if "balance" in body and bool(body["balance"]) != self.balance:
                self.balance = bool(body["balance"])
                self._last_move = 0.0

    def _pick_draft(self, m: "LocalModel") -> str:
        """The smallest local model that can draft for m (same tokens, at most a quarter of its size)."""
        if m.id in self._draft_pick:
            return self._draft_pick[m.id]
        size = lambda folder: sum(os.path.getsize(os.path.join(folder, f)) for f in os.listdir(folder)
                                  if f.endswith(".safetensors"))
        best, big = "", size(m.folder)
        for info in self.list_models():
            if info["id"] == m.id or not info.get("supported"):
                continue
            folder = os.path.join(self.models_dir, info["id"])
            try:
                with open(os.path.join(folder, "config.json")) as f:
                    cfg = Config.from_dict(json.load(f))
                n = size(folder)
                if n <= DRAFT_MAX_SHARE * big and same_tokens(m.folder, folder, m.cfg, cfg):
                    if not best or n < size(os.path.join(self.models_dir, best)):
                        best = info["id"]
            except Exception:
                continue
        self._draft_pick[m.id] = best
        return best

    def drafter(self, m: "LocalModel"):
        """The drafter for the next answer: a draft model, prompt lookup, or None (off)."""
        mode = self.spec.get("mode", "auto")
        if mode == "off":
            return None
        if mode in ("auto", "model"):
            draft_id = self.spec.get("draft") or self._pick_draft(m)
            if draft_id:
                key = (m.id, draft_id)
                if self._drafter_key != key:
                    self._drafter, self._drafter_key, self._draft_bytes = None, key, 0
                    try:
                        folder = os.path.join(self.models_dir, draft_id)
                        if os.path.dirname(os.path.abspath(folder)) != os.path.abspath(self.models_dir):
                            raise ValueError("bad model id")
                        cfg = Config.load(folder)
                        if not same_tokens(m.folder, folder, m.cfg, cfg):
                            raise ValueError("it does not use the same tokens as the big model")
                        stage = make_stage(folder, 0, cfg.num_layers, max_sessions=1)
                        self._drafter, self._draft_bytes = ModelDrafter(stage, draft_id), stage.nbytes()
                        self.log("info", f"{display_name(draft_id)} guesses tokens for {display_name(m.id)}.")
                    except Exception as e:
                        self.log("warn", f"Cannot use {display_name(draft_id)} to guess tokens: {e}")
                if self._drafter is not None:
                    return self._drafter
        return self._lookup

    # ---- one trip through the chain ------------------------------------------------

    def _fail_plan(self, why: str):
        with self.lock:
            self.plan_state, self.plan_error, self.chain = "error", why, []
        self.log("warn", why)
        raise RuntimeError(why)

    weights_base = ""  # set by the HTTP server: https://<this device>:<port>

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
        return f"https://{host}:{port}/weights/{self.model.id}"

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
        stats = {"prefill_s": 0.0, "decode_s": 0.0, "decode_tokens": 0, "heals": 0, "trips": 0}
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
            self.run_lock.acquire()
            try:
                m = self.model
                drafter = self.drafter(m)
                if isinstance(drafter, ModelDrafter):
                    drafter.reset()
                kctl = AdaptiveK(int(self.spec.get("k", 4)))
                self.spec_stats["drafter"] = drafter.name if drafter else "off"
                heals = 0
                done = False
                while not done:
                    chain = self.ensure_ready(on_event=emit)
                    epoch = self.chain_epoch
                    session = uuid.uuid4().hex
                    failed: list = [None]
                    guess = drafter is not None and "verify" in (chain[-1].info.get("features") or [])

                    def trip(feed: list[int], pos: int, rows: int):
                        """Send feed through the chain. Returns (reply kind, top_k array, hops, seconds)."""
                        t0 = time.perf_counter()
                        x: np.ndarray = np.asarray(feed, dtype=np.int64)
                        hops, reply = [], {}
                        for d in chain:
                            failed[0] = d
                            h0 = time.perf_counter()
                            header = {"op": "forward", "epoch": epoch, "session": session, "pos": pos,
                                      "top_k": max(top_k, 1)}
                            if rows > 1:
                                header["rows"] = rows
                            reply, x = d.data.call(header, x, timeout=120)
                            rt = (time.perf_counter() - h0) * 1000
                            d.last_compute_ms, d.last_network_ms = reply["compute_ms"], max(rt - reply["compute_ms"], 0)
                            d.tokens_served += 1
                            hops.append({"id": d.id, "name": d.name, "compute_ms": round(reply["compute_ms"], 1),
                                         "network_ms": round(d.last_network_ms, 1)})
                        failed[0] = None
                        return reply.get("kind"), x, hops, time.perf_counter() - t0

                    def sample(top: np.ndarray) -> int:
                        cand_ids, cand_logits = top[0].astype(np.int64), top[1]
                        if temperature <= 0:
                            return int(cand_ids[0])
                        p = np.exp((cand_logits - cand_logits.max()) / temperature)
                        return int(rng.choice(cand_ids, p=p / p.sum()))

                    def give(new: list[int], hops: list) -> bool:
                        """Add the new tokens to the answer. False when a stop token ends it."""
                        for tok in new:
                            if tok in m.stop_ids:
                                return False
                            out.append(tok)
                            tps = stats["decode_tokens"] / stats["decode_s"] if stats["decode_s"] > 0 else None
                            emit({"type": "token", "id": tok, "hops": hops, "tokens_per_s": tps, "trip_tokens": len(new)})
                            if len(out) >= max_new:
                                return False
                        return True

                    try:
                        # first trip: the prompt (and, after a heal, the tokens made so far)
                        context = ids + out
                        _, top, hops, dt = trip(context, 0, 1)
                        stats["prefill_s"] += dt
                        pos = len(context)
                        tok = sample(top)
                        if not give([tok], hops):
                            done = True
                            break
                        while True:
                            if cancel is not None and cancel.is_set():
                                emit({"type": "stopped"})
                                return out, stats
                            if self.next_plan is not None and self.next_plan.get("state") == "ready":
                                failed[0] = None
                                if self._switch(session, pos):
                                    chain, epoch = list(self.chain), self.chain_epoch
                                    emit({"type": "moved", "devices": [d.name for d in chain],
                                          "layers": [[d.start, d.end] for d in chain]})
                            k = min(kctl.want(), max_new - len(out) - 1)
                            drafts, qs = drafter.propose(ids + out, k, temperature, rng) if guess and k > 0 else ([], None)
                            feed = [out[-1]] + drafts
                            kind, top, hops, dt = trip(feed, pos, len(feed) if drafts else 1)
                            if drafts and kind != "topk_rows":  # the last device cannot check guesses: stop guessing
                                guess, drafts = False, []
                                kind, top, hops, dt2 = trip(feed[:1], pos, 1)
                                dt += dt2
                            if drafts:
                                kept, nxt = verify(top, drafts, qs, temperature, rng)
                                kctl.update(len(drafts), kept)
                                self.spec_stats["drafted"] += len(drafts)
                                self.spec_stats["kept"] += kept
                                new = drafts[:kept] + [nxt]
                            else:
                                kept, new = 0, [sample(top)]
                                kctl.made(1)
                            pos += 1 + kept  # the last token and the kept guesses are now in every cache
                            stats["decode_s"] += dt
                            stats["decode_tokens"] += len(new)
                            stats["trips"] = stats.get("trips", 0) + 1
                            self.spec_stats["trips"] += 1
                            self.spec_stats["tokens"] += len(new)
                            if not give(new, hops):
                                break
                        done = True
                    except LinkError as err:
                        heals += 1
                        stats["heals"] = heals
                        who = failed[0].name if failed[0] else "a device"
                        if failed[0] is not None and failed[0].kind == "remote":
                            failed[0].state, failed[0].latency_ms, failed[0].error = "offline", None, str(err)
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
                self.run_lock.release()
        finally:
            self.queue.leave(ticket)
        if stats["decode_tokens"] and stats["decode_s"] > 0:
            self.stats["tokens_per_s"] = round(stats["decode_tokens"] / stats["decode_s"], 2)
            self.stats["tokens_per_trip"] = round(stats["decode_tokens"] / max(stats.get("trips", 1), 1), 2)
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
                "speculative": dict(self.spec, **self.spec_stats,
                                    kept_share=round(self.spec_stats["kept"] / self.spec_stats["drafted"], 3)
                                    if self.spec_stats["drafted"] else None),
                "weights": {"setting": self.weights, "in_use": self.chain_weights if self.chain else ""},
                "balance": {"on": self.balance,
                            "moving": None if not self.next_plan else {"state": self.next_plan["state"],
                                                                       "why": self.next_plan["why"]}},
                "room": self.room_info(),
                "discovery": dict(self.disc, port=discovery.DISCOVERY_PORT,
                                  lan=[ip for ip in sysinfo.lan_addresses() if not ip.startswith("127.")]),
            }


class Plan(list):
    """A split: (device, start, end, bytes) for each device, and the weight format of all of them."""

    def __init__(self, parts, weights: str = "float32"):
        super().__init__(parts)
        self.weights = weights


def _tensor_needed(name: str, start: int, end: int, cfg: Config, has_head: bool) -> bool:
    """Is this tensor part of layers [start, end) (plus the embedding or head that go with them)?"""
    if name.startswith("model.layers."):
        return start <= int(name.split(".")[2]) < end
    if name == "model.embed_tokens.weight":
        return start == 0 or (end == cfg.num_layers and (cfg.tie_embeddings or not has_head))
    if name in ("model.norm.weight", "lm_head.weight"):
        return end == cfg.num_layers
    return False
