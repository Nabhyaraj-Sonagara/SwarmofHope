"""Tests for model files that a download left cut short.

Checks:
  1. a model folder with a cut-short .safetensors file: the store says which file and that the
     download stopped (not "cannot reshape array of size 0"), the model list marks it, and a
     whole model is not marked
  2. the download goes on from where a dropped connection stopped (a Range request), and the
     files it keeps are whole
  3. a server that keeps sending a short file: the download fails and keeps no cut-short file
  4. "download again" over a cut-short model fetches only the cut-short file and makes it whole
  5. a Python with no root certificates (python.org on a Mac): certifi's are used, SSL_CERT_FILE wins
     over them, and a server that no root certificate vouches for is still refused, with a clear error

Needs only numpy and certifi (no tokenizers package). Runs on Linux, macOS and Windows.
Run:  python -m tests.test_download
"""
from __future__ import annotations

import http.server
import os
import shutil
import sys
import tempfile
import threading
os.environ["SWARMOFHOPE_ENGINE"] = "numpy"  # these tests check the numpy engine (tests/test_mlx.py checks MLX)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["SWARMOFHOPE_HOME"] = tempfile.mkdtemp(prefix="soh-dl-")

from swarmofhope import hub  # noqa: E402
from swarmofhope.coordinator import Coordinator  # noqa: E402
from swarmofhope.model import Stage  # noqa: E402
from swarmofhope.testmodel import make_tiny_model  # noqa: E402
from swarmofhope.weights import IncompleteModel, WeightStore, incomplete_files  # noqa: E402

failures = 0
REPO = "test/tiny"


def check(name: str, ok: bool, detail="") -> None:
    global failures
    failures += 0 if ok else 1
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"   ({detail})" if detail != "" else ""), flush=True)


def cut(path: str, keep: float = 0.5) -> None:
    with open(path, "r+b") as f:
        f.truncate(int(os.path.getsize(path) * keep))


class FakeHub:
    """A tiny stand-in for huggingface.co: the tree API and /resolve/main/<file>, with Range.

    drop: how many times a weights file is cut off half way (the connection just ends).
    always_short: every answer for a weights file ends half way.
    """

    def __init__(self, folder: str):
        self.folder, self.drop, self.always_short, self.fetched = folder, 0, False, []
        hubself = self

        class H(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def do_GET(self):
                import json
                if self.path.startswith("/api/models/"):
                    items = [{"type": "file", "path": n, "size": os.path.getsize(os.path.join(hubself.folder, n))}
                             for n in sorted(os.listdir(hubself.folder))]
                    body = json.dumps(items).encode()
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                name = self.path.rsplit("/", 1)[1]
                with open(os.path.join(hubself.folder, name), "rb") as f:
                    data = f.read()
                start = 0
                rng = self.headers.get("Range", "")
                if rng.startswith("bytes="):
                    start = int(rng[6:].split("-")[0])
                hubself.fetched.append((name, start))
                part = data[start:]
                self.send_response(206 if start else 200)
                self.send_header("Content-Length", str(len(part)))
                self.send_header("Connection", "close")
                self.end_headers()
                if name.endswith(".safetensors") and (hubself.drop > 0 or hubself.always_short):
                    hubself.drop -= 1
                    self.wfile.write(part[: len(part) // 2])
                    self.wfile.flush()
                    self.close_connection = True
                    return
                self.wfile.write(part)

        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"


def section_1(tmp: str) -> None:
    print("1. a cut-short weights file")
    models = os.path.join(tmp, "models1")
    folder = os.path.join(models, "tiny")
    make_tiny_model(folder, layers=4, hidden=64, heads=4, kv_heads=2, tokenizer=False, seed=0)
    c = Coordinator(models_dir=models, discovery=False)
    check("a whole model is not marked", not any(m["incomplete"] for m in c.list_models()))
    check("a whole model loads", Stage(folder, 0, 4).end == 4)
    weights = [n for n in os.listdir(folder) if n.endswith(".safetensors")]
    cut(os.path.join(folder, weights[0]))
    check("the cut-short file is found", incomplete_files(folder) == weights, incomplete_files(folder))
    check("the model list marks it", all(m["incomplete"] for m in c.list_models()))
    try:
        Stage(folder, 0, 4)
        check("loading it fails", False)
    except IncompleteModel as e:
        check("loading it says the download stopped", "download stopped" in str(e) and weights[0] in str(e), e)
    except Exception as e:
        check("loading it says the download stopped", False, f"{type(e).__name__}: {e}")
    os.remove(os.path.join(folder, weights[0]))
    try:
        WeightStore(folder)
        check("a missing file fails", False)
    except (IncompleteModel, FileNotFoundError) as e:
        check("a missing file fails with a clear error", True, e)


def section_2_3_4(tmp: str) -> None:
    src = os.path.join(tmp, "src")
    make_tiny_model(src, layers=4, hidden=64, heads=4, kv_heads=2, tokenizer=False, seed=1)
    fake = FakeHub(src)
    hub.HF = fake.url
    models = os.path.join(tmp, "models2")
    os.makedirs(models)

    print("2. a dropped connection")
    fake.drop = 2
    mid = hub.download(REPO, models)
    folder = os.path.join(models, mid)
    check("the download finishes", not os.path.exists(os.path.join(folder, ".partial")))
    check("it went on with Range requests", any(start > 0 for _, start in fake.fetched), fake.fetched)
    check("the files are whole", incomplete_files(folder) == [] and all(
        os.path.getsize(os.path.join(folder, n)) == os.path.getsize(os.path.join(src, n)) for n in os.listdir(src)))
    check("the model loads", Stage(folder, 0, 4).end == 4)

    print("3. a server that keeps sending a short file")
    models3 = os.path.join(tmp, "models3")
    os.makedirs(models3)
    fake.always_short = True
    import swarmofhope.hub as h
    real_sleep = h.time.sleep
    h.time.sleep = lambda s: None
    try:
        hub.download(REPO, models3)
        check("the download fails", False)
    except IOError as e:
        check("the download fails", True, e)
    finally:
        h.time.sleep = real_sleep
        fake.always_short = False
    f3 = os.path.join(models3, hub.model_id(REPO))
    check("no cut-short weights file is kept", not any(n.endswith(".safetensors") for n in os.listdir(f3)), os.listdir(f3))
    check("the folder is still marked partial", os.path.exists(os.path.join(f3, ".partial")))

    print("4. download again over a cut-short model")
    weights = [n for n in os.listdir(folder) if n.endswith(".safetensors")][0]
    cut(os.path.join(folder, weights))
    fake.fetched.clear()
    hub.download(REPO, models)
    got = [n for n, _ in fake.fetched if n.endswith(".safetensors")]
    check("only the cut-short weights file is fetched again", got == [weights], got)
    check("the model is whole again", incomplete_files(folder) == [] and Stage(folder, 0, 4).end == 4)


def section_5(tmp: str) -> None:
    print("5. root certificates")
    import ssl
    import urllib.request

    from swarmofhope import secure

    old = {k: os.environ.get(k) for k in ("SSL_CERT_FILE", "SSL_CERT_DIR")}
    ident = secure.Identity(os.path.join(tmp, "id"))
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), http.server.SimpleHTTPRequestHandler)
    srv.socket = ident.context.wrap_socket(srv.socket, server_side=True)
    srv.handle_error = lambda *a: None
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        os.environ["SSL_CERT_FILE"] = os.environ["SSL_CERT_DIR"] = os.path.join(tmp, "nothing-here")
        if sys.platform != "win32":  # Windows has its own store
            check("this Python has no root certificates now", not ssl.create_default_context().get_ca_certs())
        ctx = hub._tls()
        check("certifi's are used", len(ctx.get_ca_certs()) > 50, len(ctx.get_ca_certs()))
        check("certificates are still checked", ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname)
        try:
            hub._open(urllib.request.Request(f"https://127.0.0.1:{srv.server_address[1]}/"), 10)
            check("an unknown certificate is refused", False)
        except IOError as e:
            check("an unknown certificate is refused, with a clear error", "could not check the certificate" in str(e), e)
        if sys.platform != "win32":
            own = os.path.join(tmp, "own.pem")
            with open(own, "w") as f:
                f.write(ssl.get_server_certificate(srv.server_address))
            os.environ["SSL_CERT_FILE"] = own
            check("SSL_CERT_FILE is used alone", len(hub._tls().get_ca_certs()) <= 1)
    finally:
        srv.shutdown()
        for k, v in old.items():
            os.environ.pop(k, None)
            if v is not None:
                os.environ[k] = v


def main() -> int:
    tmp = tempfile.mkdtemp(prefix="soh-dl-test-")
    try:
        section_1(tmp)
        section_2_3_4(tmp)
        section_5(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"\n{'ALL PASS' if failures == 0 else f'{failures} FAILED'}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
