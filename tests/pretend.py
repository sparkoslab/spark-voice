"""Pretend programs for the tests: speech and chat servers on this computer that answer like the real ones, and a small WebSocket client."""
import base64
import json
import os
import socket
import ssl
import struct
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from spark_voice import app, web
from spark_voice.audio import samples, to_bytes
from spark_voice.demo import tone_phrase

SILENCE = bytes(32000)                                       # one second


def beeps(text):
    return to_bytes(tone_phrase(text))


def until(fn, what="", secs=20):
    end = time.time() + secs
    while True:
        got = fn()
        if got:
            return got
        if time.time() > end:
            raise AssertionError("waited too long: " + what)
        time.sleep(.01)


class Server:
    """answers: {(method, path): fn(handler, body)}, where fn returns (code, type, bytes), or None when it wrote the answer itself."""

    def __init__(self, test, answers):
        self.seen = seen = []

        class H(BaseHTTPRequestHandler):
            def reply(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                seen.append((self.command, self.path, body, dict(self.headers)))
                fn = answers.get((self.command, self.path))
                got = fn(self, body) if fn else (404, "application/json", b"{}")
                if got:
                    code, kind, out = got
                    self.send_response(code)
                    if code == 302:
                        self.send_header("Location", "http://example.com/")
                    self.send_header("Content-Type", kind)
                    self.send_header("Content-Length", str(len(out)))
                    self.end_headers()
                    self.wfile.write(out)

            do_GET = do_POST = reply

            def log_message(self, *a):
                pass

        srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        srv.daemon_threads = True
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        test.addCleanup(srv.server_close)
        test.addCleanup(srv.shutdown)
        self.url = "http://127.0.0.1:%d" % srv.server_address[1]


def js(o, code=200):
    return lambda h, body: (code, "application/json", json.dumps(o).encode())


def chat(pieces, wait=None, refuse_setting=False):
    """An OpenAI-style streaming chat. wait: an Event to wait for before the last piece."""
    def fn(h, body):
        if refuse_setting and "reasoning_effort" in json.loads(body):
            return 400, "application/json", b'{"error": {"message": "unknown field reasoning_effort"}}'
        h.send_response(200)
        h.send_header("Content-Type", "text/event-stream")
        h.end_headers()
        for i, p in enumerate(pieces):
            if wait and i == len(pieces) - 1:
                wait.wait(20)
            h.wfile.write(b"data: " + json.dumps({"choices": [{"delta": {"content": p}}]}).encode() + b"\n\n")
            h.wfile.flush()
        h.wfile.write(b"data: [DONE]\n\n")
    return fn


class Client:
    """A WebSocket client that masks its frames like a browser does."""

    def __init__(self, port, path, headers=(), tls=False):
        self.s = socket.create_connection(("127.0.0.1", port), timeout=20)
        if tls:
            c = ssl.create_default_context()
            c.check_hostname, c.verify_mode = False, ssl.CERT_NONE
            self.s = c.wrap_socket(self.s)
        head = {"Host": "localhost:%d" % port, "Upgrade": "websocket", "Connection": "Upgrade", "Sec-WebSocket-Version": "13",
                "Sec-WebSocket-Key": base64.b64encode(os.urandom(16)).decode(), **dict(headers)}
        self.s.sendall(("GET %s HTTP/1.1\r\n%s\r\n\r\n" % (path, "\r\n".join("%s: %s" % kv for kv in head.items()))).encode())
        self.f = self.s.makefile("rb")
        self.status = int(self.f.readline().split()[1])
        self.head = {}
        while True:
            line = self.f.readline().strip()
            if not line:
                break
            k, _, v = line.decode().partition(": ")
            self.head[k.lower()] = v
        self.seen, self.sound = [], b""

    def frame(self, kind, body, last=True, mask=True):
        n, m = len(body), os.urandom(4)
        head = struct.pack(">BB", (128 if last else 0) | kind, (128 if mask else 0) | (n if n < 126 else 126 if n < 65536 else 127))
        head += b"" if n < 126 else struct.pack(">H", n) if n < 65536 else struct.pack(">Q", n)
        self.s.sendall(head + (m + bytes(b ^ m[i & 3] for i, b in enumerate(body)) if mask else body))

    def send(self, m):
        self.frame(2, m) if isinstance(m, bytes) else self.frame(1, json.dumps(m).encode())

    def talk(self, pcm, size=1280):
        for i in range(0, len(pcm), size):
            self.send(pcm[i:i + size])

    def raw(self):
        """(kind, body) of the next frame; (None, b"") at the end."""
        h = self.f.read(2)
        if len(h) < 2:
            return None, b""
        n = h[1] & 127
        n = struct.unpack(">H", self.f.read(2))[0] if n == 126 else struct.unpack(">Q", self.f.read(8))[0] if n == 127 else n
        return h[0] & 15, self.f.read(n)

    def get(self):
        """The next message: a dict or bytes. None when the connection is over."""
        while True:
            kind, body = self.raw()
            if kind in (None, 8):
                return None
            if kind == 9:
                self.frame(10, body)                         # every browser and the orb do this by themselves
            if kind == 1:
                self.seen.append(json.loads(body))
                return self.seen[-1]
            if kind == 2:
                self.sound += body
                return body

    def wait(self, what, **fields):
        while True:
            m = self.get()
            assert m is not None, "the connection ended while waiting for " + what
            if isinstance(m, dict) and m["type"] == what and all(m.get(k) == v for k, v in fields.items()):
                return m

    def close(self):
        self.f.close()
        self.s.close()


def start(test, folder, demo=True, lan=False, key=None, **kw):
    """The real app on a free port."""
    hub = app.Hub(folder, demo)
    import contextlib
    import io
    said = io.StringIO()
    with contextlib.redirect_stdout(said):
        srv = web.start(app.build(hub), 0, lan, Path(folder), key, **kw)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    test.addCleanup(srv.server_close)
    test.addCleanup(srv.shutdown)
    test.hub, test.port, test.said = hub, srv.server_address[1], said.getvalue()
    return srv


class Ears:
    """Knows what will be said. words: one answer per sentence, "" = no words in it."""
    label = "ears"

    def __init__(self, *words):
        self.words, self.got = list(words), []

    def hear(self, pcm, cancel):
        self.got.append(pcm)
        return self.words.pop(0) if self.words else "hello"


class Brain:
    label, cloud = "brain", False

    def __init__(self, *pieces, hold=None):
        self.pieces, self.hold, self.asked = pieces or ("Fine.",), hold, []

    def reply(self, messages, cancel):
        self.asked.append(messages)
        for p in self.pieces:
            yield p
        if self.hold:
            while not self.hold.wait(.01):
                cancel.check()


class Voice:
    label = "voice"

    def __init__(self, seconds=.05, error=None):
        self.seconds, self.error, self.said = seconds, error, []

    def speak(self, text, cancel):
        if self.error:
            raise self.error
        self.said.append(text)
        yield samples(b"\x00\x10\x00\xf0" * int(self.seconds * 4000)), 8000
