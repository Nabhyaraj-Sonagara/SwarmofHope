"""Encryption between devices: TLS for every link, and a proof that ties each link to the room code.

Two questions, two parts:

1. "Can others on the Wi-Fi read this?"  No: every connection between devices is TLS (Python's own
   ssl module, so a worker needs no extra package). Each device makes its own certificate the first
   time (make_certificate) and keeps it in its data folder.

2. "Is the device at the other end really the one I want?"  A self-made certificate proves nothing by
   itself, so a device in the middle could show its own. The two devices therefore run a password-
   authenticated key exchange (PAKE) with the room code (or the group code) as the password, inside the
   TLS connection. Both sides then prove that they know the result, over the fingerprint of the
   certificate that they see. A device in the middle shows a different certificate, so its proofs fail.

The PAKE is SPEKE / CPace over the 3072-bit safe-prime group of RFC 3526: both sides make a generator g
from the code, send g^a and g^b, and share g^(ab). The point of a PAKE is that a 6-character code is
short: with a plain hash or HMAC proof, one recorded proof is enough to try all codes on a fast computer.
Here each try needs a new exchange with a real device, and devices refuse an address after 10 wrong codes.
The client proves first, so a device that only knocks learns nothing.

What this does not do: devices that hold layers compute on the text, so they can read it. And a
worker that was started with no code has nothing to prove: its link is encrypted, but not checked.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import http.client
import json
import os
import secrets
import socket
import ssl
import tempfile
import threading
import time

WRONG_CODE = "wrong group code"  # the error text that the coordinator looks for
NO_CODE = "this device was started with no code, so it cannot prove who it is"
UPDATE = "This Swarm of Hope is newer and only talks encrypted. Update Swarm of Hope on the other device."
HANDSHAKE_S = 10.0


class NotEncrypted(ConnectionError):
    """The other end does not speak TLS: an older version of Swarm of Hope, or something else."""


class WrongCode(ConnectionError):
    """The other end does not know the code, or a device in the middle changed the certificate."""


class Unverified(ConnectionError):
    """The other end has no code, and this link needs one."""


# ------------------------------------------------------------------ the code: a PAKE
_P = int(
    "FFFFFFFFFFFFFFFFC90FDAA22168C234C4C6628B80DC1CD129024E088A67CC74020BBEA63B139B22514A08798E3404DD"
    "EF9519B3CD3A431B302B0A6DF25F14374FE1356D6D51C245E485B576625E7EC6F44C42E9A637ED6B0BFF5CB6F406B7ED"
    "EE386BFB5A899FA5AE9F24117C4B1FE649286651ECE45B3DC2007CB8A163BF0598DA48361C55D39A69163FA8FD24CF5F"
    "83655D23DCA3AD961C62F356208552BB9ED529077096966D670C354E4ABC9804F1746C08CA18217C32905E462E36CE3B"
    "E39E772C180E86039B2783A2EC07A28FB5C55DF06F4C52C9DE2BCBF6955817183995497CEA956AE515D2261898FA0510"
    "15728E5A8AAAC42DAD33170D04507A33A85521ABDF1CBA64ECFB850458DBEF0A8AEA71575D060C7DB3970F85A6E1E4C7"
    "ABF5AE8CDB0933D71E8C94E04A25619DCEE3D2261AD2EE6BF12FFA06D98A0864D87602733EC86A64521F2B18177B200C"
    "BBE117577A615D6C770988C0BAD946E208E24FA074E5AB3143DB5BFCE0FD108E4B82D120A93AD2CAFFFFFFFFFFFFFFFF", 16)  # RFC 3526, group 15
_LEN = 384


def _generator(kind: str, code: str) -> int:
    """A square mod p made from the code by a hash, so nobody knows its logarithm to another one."""
    seed = b"swarmofhope-pake-1\0" + kind.encode() + b"\0" + code.encode()
    wide = b"".join(hashlib.sha512(seed + bytes([i])).digest() for i in range(7))  # 448 bytes: no bias mod p
    return pow(int.from_bytes(wide, "big") % _P, 2, _P)


class Exchange:
    """One side of one exchange. kind is "room" or "group": which code is the password."""

    def __init__(self, kind: str, code: str):
        self._secret = secrets.randbits(512) | 1 << 511
        self.public = pow(_generator(kind, code), self._secret, _P).to_bytes(_LEN, "big").hex()

    def key(self, other: str, client: bool) -> bytes:
        """The shared key. Raises ValueError for a value that is not in the group."""
        if not isinstance(other, str) or len(other) != 2 * _LEN:
            raise ValueError("bad key exchange")
        y = int(other, 16)
        if not 2 <= y <= _P - 2:
            raise ValueError("bad key exchange")
        shared = pow(y, self._secret, _P).to_bytes(_LEN, "big")
        first, second = (self.public, other.lower()) if client else (other.lower(), self.public)
        return hashlib.sha256(b"swarmofhope-pake-key" + bytes.fromhex(first) + bytes.fromhex(second) + shared).digest()


def _proof(key: bytes, who: str, fingerprint: str) -> str:
    return hmac.new(key, f"{who}:{fingerprint}".encode(), hashlib.sha256).hexdigest()


class ServerSide:
    """The answering side of one exchange. fingerprint: of this device's own certificate."""

    def __init__(self, kind: str, code: str, x: str, fingerprint: str):
        ex = Exchange(kind, code)
        self._key, self._fp, self.y = ex.key(x, client=False), fingerprint, ex.public
        self.code = code
        self.made = time.monotonic()

    def finish(self, proof: str) -> str | None:
        """This device's proof, or None when the client does not know the code."""
        if not hmac.compare_digest(_proof(self._key, "client", self._fp).encode(), str(proof).encode()):
            return None
        return _proof(self._key, "server", self._fp)


class ClientSide:
    def __init__(self, kind: str, code: str):
        self._ex = Exchange(kind, code)
        self.x = self._ex.public

    def prove(self, y: str, fingerprint: str) -> str:
        """fingerprint: of the certificate that the other end showed on this connection."""
        self._key, self._fp = self._ex.key(y, client=True), fingerprint
        return _proof(self._key, "client", fingerprint)

    def check(self, proof: str) -> bool:
        return hmac.compare_digest(_proof(self._key, "server", self._fp).encode(), str(proof).encode())


# ------------------------------------------------------------------ this device's certificate
# Python's ssl module can use a certificate but cannot make one, and a worker has only numpy. So this
# writes the few DER fields of a self-signed P-256 certificate itself. The curve arithmetic here is
# used once, for the key and its one signature; every connection uses OpenSSL.
_CP = 2**256 - 2**224 + 2**192 + 2**96 - 1
_CN = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
_CG = (0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296,
       0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5)
VALID_DAYS = 800  # iOS and Android refuse to open a page whose certificate lasts longer than 825 days
RENEW_DAYS = 365


def _ec_add(a, b):
    if a is None or b is None:
        return a or b
    if a[0] == b[0]:
        if (a[1] + b[1]) % _CP == 0:
            return None
        m = 3 * (a[0] * a[0] - 1) * pow(2 * a[1], -1, _CP)  # the curve has a = -3
    else:
        m = (b[1] - a[1]) * pow(b[0] - a[0], -1, _CP)
    x = (m * m - a[0] - b[0]) % _CP
    return x, (m * (a[0] - x) - a[1]) % _CP


def _ec_mul(k: int, pt=_CG):
    out = None
    while k:
        if k & 1:
            out = _ec_add(out, pt)
        pt = _ec_add(pt, pt)
        k >>= 1
    return out


def _der(tag: int, *parts: bytes) -> bytes:
    body = b"".join(parts)
    n = len(body)
    size = bytes([n]) if n < 128 else bytes([0x80 | (n.bit_length() + 7) // 8]) + n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([tag]) + size + body


def _der_int(v: int) -> bytes:
    return _der(2, v.to_bytes(v.bit_length() // 8 + 1, "big"))


def _oid(hexed: str) -> bytes:
    return _der(6, bytes.fromhex(hexed))


def make_certificate() -> bytes:
    """A new P-256 key and a self-signed certificate for it, as PEM text for ssl.load_cert_chain."""
    key = secrets.randbelow(_CN - 1) + 1
    x, y = _ec_mul(key)
    point = b"\x04" + x.to_bytes(32, "big") + y.to_bytes(32, "big")
    curve = _oid("2a8648ce3d030107")
    ecdsa_sha256 = _der(0x30, _oid("2a8648ce3d040302"))
    name = _der(0x30, _der(0x31, _der(0x30, _oid("550403"), _der(0x0C, b"Swarm of Hope"))))
    stamp = lambda t: _der(0x17, time.strftime("%y%m%d%H%M%SZ", time.gmtime(t)).encode())
    now = time.time()
    extensions = _der(0xA3, _der(0x30,
        _der(0x30, _oid("551d11"), _der(4, _der(0x30, _der(0x82, b"swarmofhope.local")))),  # a name
        _der(0x30, _oid("551d25"), _der(4, _der(0x30, _oid("2b06010505070301"))))))  # for servers
    tbs = _der(0x30, _der(0xA0, _der_int(2)), _der_int(secrets.randbits(120) | 1), ecdsa_sha256, name,
               _der(0x30, stamp(now - 86400), stamp(now + VALID_DAYS * 86400)), name,
               _der(0x30, _der(0x30, _oid("2a8648ce3d0201"), curve), _der(3, b"\0" + point)), extensions)
    digest = int.from_bytes(hashlib.sha256(tbs).digest(), "big")
    r = s = 0
    while not r or not s:
        k = secrets.randbelow(_CN - 1) + 1
        r = _ec_mul(k)[0] % _CN
        s = pow(k, -1, _CN) * (digest + r * key) % _CN
    cert = _der(0x30, tbs, ecdsa_sha256, _der(3, b"\0", _der(0x30, _der_int(r), _der_int(s))))
    private = _der(0x30, _der_int(1), _der(4, key.to_bytes(32, "big")), _der(0xA0, curve), _der(0xA1, _der(3, b"\0" + point)))

    def pem(label: str, der: bytes) -> str:
        b = base64.b64encode(der).decode()
        return f"-----BEGIN {label}-----\n" + "".join(b[i:i + 64] + "\n" for i in range(0, len(b), 64)) + f"-----END {label}-----\n"

    return (pem("EC PRIVATE KEY", private) + pem("CERTIFICATE", cert)).encode()


def _strict(ctx: ssl.SSLContext) -> ssl.SSLContext:
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.set_ciphers("ECDHE+AESGCM:ECDHE+CHACHA20")  # for TLS 1.2; TLS 1.3 has only good ones
    return ctx


class Identity:
    """This device's certificate. folder: where to keep it; None makes one for this run only."""

    def __init__(self, folder: str | None = None):
        path = os.path.join(folder, "device.pem") if folder else ""
        self.context = None
        if path:
            try:
                if time.time() - os.path.getmtime(path) < RENEW_DAYS * 86400:
                    self._load(path)
            except (OSError, ValueError):  # not there yet, or damaged (ssl.SSLError is an OSError)
                self.context = None
        if self.context is None:
            pem = make_certificate()
            if not (path and self._save(path, pem)):
                fd, tmp = tempfile.mkstemp(prefix="swarmofhope-")  # mode 0600
                try:
                    with os.fdopen(fd, "wb") as f:
                        f.write(pem)
                    self._load(tmp)
                finally:
                    os.remove(tmp)

    def _save(self, path: str, pem: bytes) -> bool:
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path))
            with os.fdopen(fd, "wb") as f:
                f.write(pem)
            self._load(tmp)  # before the rename: another process can replace the file at any time
            os.replace(tmp, path)
            return True
        except OSError:
            return self.context is not None  # loaded, but not kept: a new one the next time

    def _load(self, path: str) -> None:
        ctx = _strict(ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER))
        ctx.load_cert_chain(path)
        with open(path) as f:
            text = f.read()
        self.fingerprint = _fingerprint(ssl.PEM_cert_to_DER_cert(text[text.index("-----BEGIN CERTIFICATE"):]))
        self.context = ctx


def _fingerprint(der: bytes) -> str:
    return hashlib.sha256(der).hexdigest()


_identity: Identity | None = None
_identity_lock = threading.Lock()


def identity() -> Identity:
    """The certificate of this device, made on first use."""
    global _identity
    with _identity_lock:
        if _identity is None:
            from . import sysinfo

            _identity = Identity(sysinfo.data_dir())
        return _identity


# ------------------------------------------------------------------ connections
def accept(sock: socket.socket, ident: Identity, wait: float = HANDSHAKE_S) -> ssl.SSLSocket | None:
    """The encrypted form of a new incoming connection, or None when the other end does not start TLS.

    A TLS connection starts with the byte 0x16. The byte stays in the socket, so on None the caller
    can still answer in plain. Raises OSError when the connection breaks. sock is used up on success.
    """
    sock.settimeout(wait)
    first = sock.recv(1, socket.MSG_PEEK)
    if not first:
        raise ConnectionError("connection closed")
    if first != b"\x16":
        sock.settimeout(None)
        return None
    tls = ident.context.wrap_socket(sock, server_side=True)
    tls.settimeout(None)
    return tls


def connect(host: str, port: int, timeout: float, pin: str = "") -> tuple[ssl.SSLSocket, str]:
    """An encrypted connection and the fingerprint of the certificate at the other end.

    pin: the fingerprint that it must have. Without a pin the other end is not checked yet: send
    nothing private before a proof (see ClientSide).
    """
    sock = socket.create_connection((host, port), timeout=timeout)
    try:
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        ctx = _strict(ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT))
        ctx.check_hostname = False  # self-made certificates: the pin or the proof checks them
        ctx.verify_mode = ssl.CERT_NONE
        try:
            tls = ctx.wrap_socket(sock)
        except socket.timeout:
            raise
        except (ssl.SSLError, ConnectionError) as e:
            raise NotEncrypted(f"no encrypted answer. Is Swarm of Hope up to date there? ({e})") from e
    except BaseException:
        sock.close()
        raise
    fp = _fingerprint(tls.getpeercert(True) or b"")
    if pin and not hmac.compare_digest(fp, pin):
        tls.close()
        raise WrongCode("the certificate of the other device changed")
    return tls, fp


_calls = None
_calls_lock = threading.Lock()


def _calls_to(host: str):
    """Wrong codes per address, counted on the calling side: a false device learns from each call if one
    guess of the code was right, so stop calling it after some."""
    global _calls
    from . import rooms

    with _calls_lock:
        if _calls is None:
            _calls = rooms.Throttle()
    if _calls.blocked(host):
        raise WrongCode(f"{WRONG_CODE} (too many wrong answers from this address)")
    return _calls


def connect_node(host: str, port: int, code: str, kind: str, timeout: float, need_code: bool) -> tuple[ssl.SSLSocket, bool]:
    """Connect to the TCP port of a worker. Returns (socket, checked): checked is False when the
    worker has no code. need_code: then refuse it, because a device in the middle can say that too."""
    from . import protocol

    calls = _calls_to(host)
    tls, fp = connect(host, port, timeout)
    try:
        me = ClientSide(kind, code)
        protocol.send(tls, {"op": "hello", "x": me.x})
        reply, _ = protocol.recv(tls)
        if reply.get("ok") and reply.get("no_code"):
            if need_code:
                raise Unverified(NO_CODE)
            return tls, False
        if not reply.get("ok"):
            raise WrongCode(str(reply.get("error")))
        proof, good = me.prove(reply.get("y"), fp), False
        try:
            protocol.send(tls, {"op": "prove", "proof": proof})
            reply, _ = protocol.recv(tls)
            good = bool(reply.get("ok")) and me.check(reply.get("proof"))
        finally:
            if not good:
                calls.fail(host)
        if not good:
            raise WrongCode(WRONG_CODE)
        return tls, True
    except BaseException:
        tls.close()
        raise


class HTTPS(http.client.HTTPConnection):
    """An HTTP connection to the app on another device. Fails when its certificate does not match pin."""

    def __init__(self, host: str, port: int, timeout: float, pin: str = ""):
        super().__init__(host, port, timeout=timeout)
        self.pin, self.fingerprint = pin, ""

    def connect(self) -> None:
        self.sock, self.fingerprint = connect(self.host, self.port, self.timeout, self.pin)

    def ask(self, method: str, path: str, body: dict | None = None, headers: dict | None = None) -> tuple[int, dict]:
        """One JSON request. Returns (status, reply)."""
        data = None if body is None else json.dumps(body).encode()
        self.request(method, path, body=data, headers={"Content-Type": "application/json", **(headers or {})})
        r = self.getresponse()
        raw = r.read(1 << 20)
        try:
            out = json.loads(raw)
        except ValueError:
            out = {}
        return r.status, out if isinstance(out, dict) else {}


def check_app(host: str, port: int, code: str, kind: str, timeout: float = 4.0) -> tuple[str, dict]:
    """Check that the app at this address knows the code. Returns (fingerprint, its hello).

    After this, use HTTPS(..., pin=fingerprint): it is the same app, and nobody else reads along.
    Raises WrongCode, NotEncrypted or another OSError.
    """
    calls = _calls_to(host)
    conn = HTTPS(host, port, timeout)
    try:
        me = ClientSide(kind, code)
        status, hello = conn.ask("POST", "/api/secure/hello", {"kind": kind, "x": me.x})
        if status != 200:
            raise WrongCode(hello.get("error") or f"HTTP {status}")
        try:
            proof = me.prove(hello.get("y"), conn.fingerprint)
        except ValueError as e:
            raise WrongCode(str(e)) from e
        fp = conn.fingerprint
        conn.pin = fp  # if the connection has to open again, it must be the same app
        good = False
        try:
            status, reply = conn.ask("POST", "/api/secure/prove", {"sid": hello.get("sid"), "proof": proof})
            good = status == 200 and me.check(reply.get("proof"))
        finally:
            if not good:
                calls.fail(host)
        if not good:
            raise WrongCode(reply.get("error") or WRONG_CODE)
        return fp, hello
    except http.client.HTTPException as e:
        raise ConnectionError(str(e) or type(e).__name__) from e
    finally:
        conn.close()


def gone(sock: socket.socket) -> bool:
    """Did the other end close this connection? Call it only when there is something to read.

    On TLS a goodbye can come first: an alert record (type 21; in TLS 1.3 it looks like data, 19 bytes long).
    """
    head = socket.socket.recv(sock, 5, socket.MSG_PEEK)  # the bytes on the wire, also for an SSLSocket
    if not head:
        return True
    return isinstance(sock, ssl.SSLSocket) and (head[0] == 21 or head == b"\x17\x03\x03\x00\x13")
