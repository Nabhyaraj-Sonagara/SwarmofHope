"""Run one sub-network node.

Example, on two machines on the same Wi-Fi (Qwen2.5-0.5B has 24 layers):

    machine A:  python -m swarmofhope.node --model ./Qwen2.5-0.5B-Instruct --layers 0:12 --port 7001
    machine B:  python -m swarmofhope.node --model ./Qwen2.5-0.5B-Instruct --layers 12:24 --port 7002

Each machine needs the model folder, but loads only its own layers.
Requests:
    {"op": "info"}                                        -> stage info
    {"op": "forward", "session", "pos", "all_logits"?, "top_k"?} + array
        first stage takes token ids, others take hidden states.
        last stage returns the top_k logits (ids + values), or all logits
        when top_k is 0.
    {"op": "reset", "session"}                            -> drops that KV cache
"""
from __future__ import annotations

import argparse
import socket
import socketserver
import threading
import time

import numpy as np

from . import protocol, secure
from .model import Stage


class Handler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        self.request.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        try:
            tls = secure.accept(self.request, secure.identity())
        except OSError:
            return
        if tls is not None:  # this tool has no code: encrypted, but nobody checks who asks
            with tls:
                self._serve(tls)

    def _serve(self, sock: socket.socket) -> None:
        stage: Stage = self.server.stage  # type: ignore[attr-defined]
        lock: threading.Lock = self.server.lock  # type: ignore[attr-defined]
        while True:
            try:
                header, array = protocol.recv(sock)
            except (ConnectionError, OSError):
                return
            try:
                op = header.get("op")
                if op == "info":
                    protocol.send(sock, {"ok": True, **stage.info()})
                elif op == "reset":
                    with lock:
                        stage.reset(str(header["session"]))
                    protocol.send(sock, {"ok": True})
                elif op == "forward":
                    t0 = time.perf_counter()
                    with lock:
                        out = stage.forward(
                            str(header["session"]), int(header["pos"]), array,
                            all_logits=bool(header.get("all_logits", False)),
                        )
                    ms = (time.perf_counter() - t0) * 1000
                    top_k = int(header.get("top_k", 0))
                    if stage.is_last and top_k > 0:
                        row = out[-1]
                        k = min(top_k, row.shape[0])
                        ids = np.argpartition(-row, k - 1)[:k]
                        ids = ids[np.argsort(-row[ids])]
                        packed = np.stack([ids.astype(np.float32), row[ids]])
                        protocol.send(sock, {"ok": True, "kind": "topk", "compute_ms": ms}, packed)
                    else:
                        kind = "logits" if stage.is_last else "hidden"
                        protocol.send(sock, {"ok": True, "kind": kind, "compute_ms": ms}, out)
                else:
                    protocol.send(sock, {"ok": False, "error": f"unknown op {op!r}"})
            except Exception as e:  # report the error, keep the node running
                protocol.send(sock, {"ok": False, "error": f"{type(e).__name__}: {e}"})


class Server(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True


def main() -> None:
    ap = argparse.ArgumentParser(description="Serve layers [start:end) of a model as one swarm node.")
    ap.add_argument("--model", required=True, help="Hugging Face model folder (config.json + *.safetensors)")
    ap.add_argument("--layers", required=True, help="layer range, for example 0:12")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=7001)
    ap.add_argument("--weights", choices=("float32", "int8"), default="float32",
                    help="keep the weights as float32, or as int8 (a quarter of the memory, slower)")
    args = ap.parse_args()
    start, end = (int(v) for v in args.layers.split(":"))
    from .mlx_engine import make_stage
    stage = make_stage(args.model, start, end, weights=args.weights)
    info = stage.info()
    server = Server((args.host, args.port), Handler)
    server.stage = stage  # type: ignore[attr-defined]
    server.lock = threading.Lock()  # type: ignore[attr-defined]
    role = ("embed + " if info["is_first"] else "") + f"layers {start}-{end - 1}" + (" + head" if info["is_last"] else "")
    print(f"[node] {role} of {info['num_layers']}, {info['weights_mb']} MB, loaded in {info['load_seconds']} s, "
          f"listening on {args.host}:{args.port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
