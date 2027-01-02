"""The small web server this app runs on. Plain Python, nothing to install.

Safe by default:
- it only listens on this computer (127.0.0.1) unless you start it with --lan
- with --lan every request needs the key printed at startup, so other people on your network can't use it
- with --lan the page moves to https by itself, because browsers only give a microphone to encrypted pages
- requests that arrive under a strange host name are refused (stops DNS rebinding from web pages)
- actions need a header a web page on another site can't send, and a live connection has to come from this page (stops cross-site tricks)
- the page itself may only talk to this server: the browser enforces that with the Content-Security-Policy below
"""
import hmac
import ipaddress
import json
import re
import shutil
import socket
import ssl
import subprocess
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import ws

CSP = ("default-src 'self'; img-src 'self' data:; media-src 'self' blob:; style-src 'self' 'unsafe-inline'; connect-src 'self' ws://%s wss://%s; "
       "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
MIME = {".js": "text/javascript", ".css": "text/css", ".html": "text/html; charset=utf-8", ".svg": "image/svg+xml", ".png": "image/png", ".webp": "image/webp"}
COOKIE = "spark_voice_key"                                   # browsers share cookies between ports, so every Spark app needs its own name
BIGGEST_JSON, BIGGEST_SOUND = 2_000_000, 64_000_000          # bytes. 64 MB is 5 minutes of 48 kHz stereo, as long as one sentence can get


class Error(Exception):
    """An answer the person should see, with an HTTP code."""

    def __init__(self, code, text):
        super().__init__(text)
        self.code = code


class Request:
    def __init__(self, handler, path, query, body, kind):
        self.handler, self.path, self.query, self.body, self.kind = handler, path, query, body, kind

    def arg(self, name, default=None):
        return self.query.get(name, [default])[0]

    def websocket(self):
        """The live connection. A browser says which page it comes from; only our own page may open one."""
        h = self.handler.headers
        origin = h.get("Origin")
        if origin and urllib.parse.urlsplit(origin).netloc.lower() != (h.get("Host") or "").lower():
            raise Error(403, "this page may not connect here")
        try:
            return ws.accept(self.handler)
        except ValueError as e:
            raise Error(400, str(e)) from None


class App:
    """Routes: app.route("GET", "/api/x", fn). fn(request) returns a dict (sent as JSON), (bytes, mime), or None when it already wrote its
    own answer. sound=True: the body may be sound. own_key=True: the route checks a key of its own (the orb's)."""

    def __init__(self, name, web_dir):
        self.name, self.web = name, Path(web_dir).resolve()
        self.routes, self.sound, self.own_key = {}, set(), set()
        self.key, self.hosts, self.tls = None, {"localhost"}, None

    def route(self, method, path, fn, sound=False, own_key=False):
        self.routes[(method, path)] = fn
        if sound:
            self.sound.add(path)
        if own_key:
            self.own_key.add(path)

    def host_ok(self, host):
        m = re.fullmatch(r"(\[[0-9a-fA-F:.]+\]|[\w.-]+)(?::\d{1,5})?", host or "")
        if not m:
            return False
        name = m.group(1).strip("[]").lower()
        if name in self.hosts:
            return True
        try:
            ipaddress.ip_address(name)
            return True
        except ValueError:
            return False

    def file_for(self, path):
        try:
            f = (self.web / (path.lstrip("/") or "index.html")).resolve()
            return f if f.is_relative_to(self.web) and f.is_file() else None
        except (OSError, ValueError):                        # a name no file can have: too long, or with a zero byte in it
            return None


def make_handler(app):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = app.name
        sys_version = ""

        def setup(self):
            """Encrypted and plain connections share one port: an encrypted one starts with the byte 0x16. The orb can only do plain."""
            self.encrypted = False
            self.request.settimeout(75)                      # an idle browser connection is let go after this
            if app.tls:
                first = self.request.recv(1, socket.MSG_PEEK)
                if first == b"\x16":
                    self.request = app.tls.wrap_socket(self.request, server_side=True)
                    self.encrypted = True
            super().setup()

        def finish(self):
            super().finish()
            if self.encrypted:                               # the server only knows the plain socket underneath
                self.request.close()

        def log_message(self, *a):
            pass

        def send(self, code, body, mime, extra=()):
            self.send_response(code)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
            host = self.headers.get("Host") or "localhost"
            host = host if app.host_ok(host) else "localhost"
            for k, v in (("Content-Security-Policy", CSP % (host, host)), ("X-Content-Type-Options", "nosniff"), ("Referrer-Policy", "no-referrer"), ("Cache-Control", "no-store"), *extra):
                self.send_header(k, v)
            if self.close_connection:
                self.send_header("Connection", "close")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def fail(self, code, text):
            self.close_connection = True
            self.send(code, json.dumps({"error": text}).encode(), "application/json")

        def allowed(self, path, query):
            """False: an answer was already sent."""
            if not app.host_ok(self.headers.get("Host")):
                self.fail(403, "unknown host name; add it with --host-name")
                return False
            if app.key is None or path in app.own_key:
                return True
            page = not path.startswith("/api/")
            asked = query.get("k", [""])[0]
            if app.tls and page and not self.encrypted and self.command == "GET":
                self.send(303, b"", "text/plain", [("Location", "https://%s%s" % (self.headers["Host"], "/?k=" + urllib.parse.quote(asked) if asked else "/"))])
                return False
            cookie = dict(p.strip().split("=", 1) for p in (self.headers.get("Cookie") or "").split(";") if "=" in p).get(COOKIE, "")
            bearer = (self.headers.get("Authorization") or "").partition("Bearer ")[2]
            good = [hmac.compare_digest(x.encode(), app.key.encode()) for x in (cookie, bearer, asked)]
            if page and good[2]:                             # from now on the key is a cookie, and out of the address bar
                self.send(303, b"", "text/plain", [("Location", "./"), ("Set-Cookie", "%s=%s; HttpOnly; SameSite=Strict; Path=/; Max-Age=31536000%s" % (COOKIE, app.key, "; Secure" if self.encrypted else ""))])
                return False
            if any(good):
                return True
            self.fail(401, "open the full address printed when the app started (it carries the key)")
            return False

        def run(self, method):
            try:
                u = urllib.parse.urlsplit(self.path)
            except ValueError:
                return self.fail(400, "bad address")
            path, query = urllib.parse.unquote(u.path), urllib.parse.parse_qs(u.query)
            if not self.allowed(path, query):
                return
            body, kind = None, (self.headers.get("Content-Type") or "").lower()
            if method == "POST":
                if self.headers.get("X-Spark") != "1":
                    return self.fail(403, "missing X-Spark header")
                sound = path in app.sound and kind.startswith("audio/")
                try:
                    n = int(self.headers.get("Content-Length") or 0)
                except ValueError:
                    return self.fail(400, "bad length")
                if not 0 <= n <= (BIGGEST_SOUND if sound else BIGGEST_JSON):
                    return self.fail(413, "too big")
                body = self.rfile.read(n)
                if not sound:
                    try:
                        body = json.loads(body or b"{}")
                        json.dumps(body, ensure_ascii=False).encode()          # half an emoji can't be saved or sent back, so it stops here
                    except (ValueError, RecursionError):
                        return self.fail(400, "not JSON")
                    if not isinstance(body, dict):
                        return self.fail(400, "expected a JSON object")
            fn = app.routes.get((method, path))
            if fn:
                try:
                    out = fn(Request(self, path, query, body, kind))
                except Error as e:
                    return self.fail(e.code, str(e))
                except (BrokenPipeError, ConnectionResetError):
                    raise
                except Exception as e:                       # a bug must show up as an error on the page, not as a hung request
                    print("Error in %s: %r" % (path, e), file=sys.stderr, flush=True)
                    return self.fail(500, "%s: %s" % (type(e).__name__, e))
                if out is None:
                    return
                if isinstance(out, tuple):
                    return self.send(200, out[0], out[1])
                return self.send(200, json.dumps(out, ensure_ascii=False).encode(), "application/json")
            f = app.file_for(path) if method == "GET" else None
            if not f:
                return self.fail(404, "not found")
            self.send(200, f.read_bytes(), MIME.get(f.suffix, "application/octet-stream"))

        def safely(self, method):
            try:
                self.run(method)
            except OSError:                                  # the browser left
                self.close_connection = True

        def do_GET(self):
            self.safely("GET")

        do_HEAD = do_GET

        def do_POST(self):
            self.safely("POST")

    return Handler


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = sys.platform != "win32"             # on Windows this would let two programs share a port
    request_queue_size = 128

    def handle_error(self, request, address):
        """A browser that doesn't trust the certificate yet hangs up in the middle. That is not worth a page of text."""
        if not isinstance(sys.exc_info()[1], OSError):
            super().handle_error(request, address)


def lan_address():
    """This computer's address on the home network. Nothing is sent: a UDP 'connect' only picks the network card."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1", 9))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def taken(port):
    """Is somebody already answering there? Asked first, because macOS and Windows sometimes let two programs share one port."""
    try:
        socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
        return True
    except (OSError, OverflowError):
        return False


def home_made_certificate(folder, names):
    """A certificate this computer signs itself, made with the `openssl` most systems have. None without it. Browsers warn about it once."""
    openssl = shutil.which("openssl")
    if not openssl:
        return None
    cert, key, note = (Path(folder) / ("voice-cert" + x) for x in (".pem", ".key", ".txt"))
    alt = ",".join(sorted(("IP:" if re.fullmatch(r"[\d.]+", n) else "DNS:") + n for n in names))
    if cert.exists() and key.exists() and note.exists() and note.read_text() == alt:
        return cert, key
    conf = Path(folder) / "voice-cert.conf"
    conf.write_text("[req]\ndistinguished_name=d\nx509_extensions=x\nprompt=no\n[d]\nCN=Spark Voice\n[x]\nsubjectAltName=%s\nextendedKeyUsage=serverAuth\n" % alt)
    key.touch(0o600)
    made = subprocess.run([openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "820", "-config", str(conf), "-keyout", str(key), "-out", str(cert)], capture_output=True, stdin=subprocess.DEVNULL)
    if made.returncode:
        return None
    key.chmod(0o600)
    note.write_text(alt)
    return cert, key


def start(app, port, lan, folder, key=None, names=(), cert=None, cert_key=None, demo=False):
    """Prints where to open the page, in one or two plain lines. Every problem is one line and exit code 1."""
    other = port + 10000 if port < 55536 else port - 10000
    app.hosts.update(n.lower() for n in names)
    if port and taken(port):
        raise SystemExit("Port %d is already in use, maybe by another copy of %s. Try: python3 -m spark_voice %s--port %d" % (port, app.name, "".join(w + " " for w, on in (("--demo", demo), ("--lan", lan)) if on), other))
    if lan:
        app.key = key
        mine = lan_address()
        pair = (cert, cert_key or cert) if cert else home_made_certificate(folder, {"localhost", "127.0.0.1", mine, *app.hosts})
        if pair:
            app.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            try:
                app.tls.load_cert_chain(*map(str, pair))
            except (OSError, ssl.SSLError) as e:
                raise SystemExit("Can't use that certificate (%s)." % (getattr(e, "strerror", None) or e)) from None
    try:
        srv = Server(("0.0.0.0" if lan else "127.0.0.1", port), make_handler(app))
    except (OSError, OverflowError) as e:
        raise SystemExit("Can't use port %d (%s). Try: python3 -m spark_voice --port %d" % (port, getattr(e, "strerror", None) or e, 18336)) from None
    port = srv.server_address[1]
    if lan:
        print("%s is on your home network. Open this once on each device:\n  %s://%s:%d/?k=%s" % (app.name, "https" if app.tls else "http", mine, port, app.key), flush=True)
        if app.tls and not cert:
            print("The browser warns once, because this computer made the certificate itself.", flush=True)
        if not app.tls:
            print("Other devices can type but not talk: that needs https, and `openssl` wasn't found to make a certificate.", flush=True)
    else:
        print("%s is running. Open http://localhost:%d" % (app.name, port), flush=True)
    return srv
