"""The one door to other programs. It opens onto this computer and your own network, and nothing else.

A name is looked up once, every address behind it is checked, and the connection goes to the address that was checked, so a name can't
point home during the check and somewhere else a moment later. Redirects are never followed. The one exception is a cloud brain, and only
the brain's own requests pass `internet=True` after you switched that on."""
import base64
import http.client
import ipaddress
import json
import socket
import ssl
import threading
import urllib.parse

SHARED = ipaddress.ip_network("100.64.0.0/10")               # private overlay networks (WireGuard-style VPNs)  privacy-gate: ok the public name of a range


class EngineError(Exception):
    """Something the person should read: the speech or AI program is off, refused, or answered strangely."""


class NotLocal(EngineError):
    pass


class Cancelled(Exception):
    """The person interrupted. Nobody needs to read this one."""


class Cancel:
    """A stop button that also hangs up on whatever is being waited for, so an interrupted model stops working at once."""

    def __init__(self):
        self.event, self.lock, self.socks = threading.Event(), threading.Lock(), set()

    def set(self):
        with self.lock:
            self.event.set()
            socks, self.socks = self.socks, set()
        for s in socks:
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def is_set(self):
        return self.event.is_set()

    def wait(self, seconds):
        return self.event.wait(max(0, seconds))

    def check(self):
        if self.event.is_set():
            raise Cancelled

    def hold(self, sock):
        with self.lock:
            if self.event.is_set():
                raise Cancelled
            self.socks.add(sock)

    def drop(self, sock):
        with self.lock:
            self.socks.discard(sock)


def is_local(address):
    a = ipaddress.ip_address(address.split("%")[0])
    a = getattr(a, "ipv4_mapped", None) or a
    if a.is_unspecified or a.is_multicast:
        return False
    return a.is_private or a.is_loopback or a.is_link_local or (a.version == 4 and a in SHARED)


def split(url):
    try:
        u = urllib.parse.urlsplit(url.strip() if isinstance(url, str) else "")
        port = u.port
    except ValueError:
        u, port = None, None
    if not u or u.scheme not in ("http", "https") or not u.hostname or any(c <= " " for c in url.strip()):
        raise EngineError("needs an address like http://127.0.0.1:8880")
    return u, port or (443 if u.scheme == "https" else 80)


def look_up(host, port=0, internet=False):
    """The addresses to connect to. Raises NotLocal when any address behind this name is on the internet."""
    try:
        found = [a[4][0] for a in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)]
    except (OSError, UnicodeError):
        raise EngineError("can't find %s" % host) from None
    if not internet and not all(is_local(a) for a in found):
        raise NotLocal("%s is on the internet, so Spark Voice won't talk to it" % host)
    return list(dict.fromkeys(found))


def is_home(url):
    """True when this address is on this computer or your own network. A name that can't be looked up counts as not home."""
    try:
        u, port = split(url)
        look_up(u.hostname, port)
        return True
    except EngineError:
        return False


def split_ok(url):
    """(scheme, host, port), or None for something that isn't an address."""
    try:
        u, port = split(url)
        return u.scheme, u.hostname, port
    except EngineError:
        return None


def join(url, path):
    """http://x:1, http://x:1/v1 and http://x:1/v1/chat/completions all lead to the right place."""
    u, _ = split(url)
    base = u.path.rstrip("/")
    if path.startswith("/v1/"):
        base = base.split("/v1")[0] if base.endswith("/v1") or "/v1/" in base else base
    elif base.endswith(path):
        base = base[:-len(path)]
    return urllib.parse.urlunsplit((u.scheme, u.netloc, base + path, "", ""))


class Answer:
    """An answer that can be read bit by bit. Use it in a `with` block."""

    def __init__(self, conn, sock, r, cancel):
        self.conn, self.sock, self.r, self.cancel, self.type = conn, sock, r, cancel, r.headers.get("Content-Type", "").lower()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.cancel.drop(self.sock)
        self.conn.close()

    def _read(self, fn, *a):
        try:
            out = fn(*a)
        except (TimeoutError, socket.timeout):
            self.cancel.check()
            raise EngineError("it stopped answering") from None
        except (OSError, ValueError, http.client.HTTPException, AttributeError):      # hanging up mid-read surfaces as any of these
            self.cancel.check()
            raise EngineError("it hung up in the middle of its answer") from None
        self.cancel.check()
        return out

    def pieces(self, size=8192):
        while True:
            b = self._read(self.r.read1, size)
            if not b:
                return
            yield b

    def lines(self):
        while True:
            b = self._read(self.r.readline)
            if not b:
                return
            yield b.decode("utf-8", "replace").rstrip("\r\n")

    def all(self, biggest=64_000_000):                       # bytes. No spoken answer is this long; an endless one stops here
        return self._read(self.r.read, biggest)

    def json(self):
        try:
            return json.loads(self.all() or b"{}")
        except ValueError:
            raise EngineError("it answered, but not with the JSON this app expects") from None


def ask(url, body=None, key="", timeout=60, internet=False, cancel=None, kind="application/json", method=None):
    """One request, POST when there is a body. body: a dict (sent as JSON) or bytes of the given kind. Returns an Answer, or EngineError."""
    cancel = cancel or Cancel()
    u, port = split(url)
    addresses = look_up(u.hostname, port, internet)
    head = {"Connection": "close"}
    if key:
        head["Authorization"] = "Bearer " + key
    elif u.username is not None:
        pair = "%s:%s" % (urllib.parse.unquote(u.username), urllib.parse.unquote(u.password or ""))
        head["Authorization"] = "Basic " + base64.b64encode(pair.encode()).decode()
    if body is not None:
        head["Content-Type"] = kind
        body = json.dumps(body).encode() if isinstance(body, dict) else body
    conn, sock = http.client.HTTPConnection(u.hostname, port, timeout=timeout), None
    done = False
    try:
        for i, address in enumerate(addresses):              # localhost is often two addresses, and most programs answer on one of them
            try:
                sock = socket.create_connection((address, port), timeout=5)
                break
            except OSError:
                if i == len(addresses) - 1:
                    raise
        cancel.hold(sock)
        sock.settimeout(timeout)
        if u.scheme == "https":
            sock2 = ssl.create_default_context().wrap_socket(sock, server_hostname=u.hostname)
            cancel.drop(sock)
            sock = sock2
            cancel.hold(sock)
        conn.sock = sock
        conn.request(method or ("GET" if body is None else "POST"), (u.path or "/") + ("?" + u.query if u.query else ""), body, head)
        r = conn.getresponse()
        cancel.check()
        if not 200 <= r.status < 300:
            text = ""
            if r.status >= 400:
                text = complaint(r.read(4000))
            e = EngineError({401: "it wants a key, or a different one", 403: "it refused the key", 404: "it has nothing at that address"}.get(r.status, "it answered with error %d" % r.status) + (": " + text if text else ""))
            e.status = r.status
            raise e
        done = True
        return Answer(conn, sock, r, cancel)
    except ssl.SSLError:
        cancel.check()
        raise EngineError("its https certificate isn't trusted") from None
    except (TimeoutError, socket.timeout):
        cancel.check()
        raise EngineError("no answer") from None
    except (OSError, http.client.HTTPException) as e:
        cancel.check()
        raise EngineError("nothing is running at %s:%d" % (u.hostname, port) if isinstance(e, ConnectionRefusedError) else "can't reach it (%s)" % (getattr(e, "strerror", None) or type(e).__name__)) from None
    finally:
        if not done:
            if sock:
                cancel.drop(sock)
                sock.close()
            conn.close()


def complaint(raw):
    """The human part of an error answer, in the shapes these servers use."""
    try:
        o = json.loads(raw)
    except ValueError:
        return ""
    for name in ("error", "detail", "message"):
        v = o.get(name) if isinstance(o, dict) else None
        v = v.get("message") if isinstance(v, dict) else v
        if isinstance(v, str) and v.strip():
            return " ".join(v.split())[:200]
    return ""


def form(fields, name, data):
    """A web form with one file in it. -> (bytes, content type)"""
    import secrets
    edge = "spark" + secrets.token_hex(12)
    out = [("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n" % (edge, k, v)).encode() for k, v in fields.items() if v not in (None, "")]
    out.append(("--%s\r\nContent-Disposition: form-data; name=\"file\"; filename=\"%s\"\r\nContent-Type: audio/wav\r\n\r\n" % (edge, name)).encode() + data + b"\r\n")
    return b"".join(out) + ("--%s--\r\n" % edge).encode(), "multipart/form-data; boundary=" + edge
