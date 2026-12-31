"""Just enough WebSocket for this app (RFC 6455, the server's side). Plain Python, nothing to install."""
import base64
import hashlib
import json
import select
import socket
import ssl
import struct
import threading

BIGGEST = 1 << 20                                            # bytes in one message: 33 seconds of microphone sound. Real ones are a few KB
QUIET = 20                                                   # seconds without a word before we ask "still there?"; twice in a row = gone


class Closed(Exception):
    pass


def accept(handler):
    """Turns a GET request into a Socket, or raises ValueError with a line for the person."""
    h = handler.headers
    key = h.get("Sec-WebSocket-Key") or ""
    try:
        good = len(base64.b64decode(key, validate=True)) == 16
    except ValueError:
        good = False
    if "websocket" not in (h.get("Upgrade") or "").lower() or h.get("Sec-WebSocket-Version") != "13" or not good:
        raise ValueError("this address is for WebSocket connections")
    answer = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
    handler.close_connection = True
    handler.wfile.write(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: %s\r\n\r\n" % answer).encode())
    handler.wfile.flush()
    return Socket(handler.connection)


class Socket:
    def __init__(self, sock):
        self.sock, self.buf, self.gone = sock, bytearray(), False
        self.lock = threading.Lock()                         # one message at a time goes out
        self.tls = threading.Lock() if isinstance(sock, ssl.SSLSocket) else None     # an encrypted socket can't read and write at once
        sock.settimeout(10)
        try:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass

    # ---- out ----
    def send(self, data):
        """str, dict (as JSON) or bytes. A listener that left is not an error here: the reading side notices."""
        if isinstance(data, (bytes, bytearray)):
            self._frame(2, bytes(data))
        else:
            self._frame(1, (data if isinstance(data, str) else json.dumps(data, ensure_ascii=False)).encode())

    def _frame(self, kind, body):
        n = len(body)
        head = struct.pack(">BB", 128 | kind, n) if n < 126 else struct.pack(">BBH", 128 | kind, 126, n) if n < 65536 else struct.pack(">BBQ", 128 | kind, 127, n)
        with self.lock:
            if self.gone:
                return
            try:
                if self.tls:
                    with self.tls:
                        self.sock.sendall(head + body)
                else:
                    self.sock.sendall(head + body)
            except (OSError, ValueError):                    # half a frame may be out, so this connection is over
                self.gone = True
                self._hang_up()

    def close(self, code=1000, why=""):
        self._frame(8, struct.pack(">H", code) + why.encode()[:120])
        self.gone = True
        self._hang_up()

    def _hang_up(self):
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    # ---- in ----
    def _fill(self):
        asked = 0
        while True:
            if self.gone:
                raise Closed
            try:
                ready = (self.tls and self.sock.pending()) or select.select([self.sock], [], [], QUIET)[0]
                if not ready:
                    asked += 1
                    if asked > 2:
                        raise Closed
                    self._frame(9, b"")
                    continue
                if self.tls:
                    with self.tls:
                        data = self.sock.recv(65536)
                else:
                    data = self.sock.recv(65536)
            except (OSError, ValueError):
                raise Closed from None
            if not data:
                raise Closed
            self.buf += data
            return

    def _take(self, n):
        while len(self.buf) < n:
            self._fill()
        out = bytes(self.buf[:n])
        del self.buf[:n]
        return out

    def receive(self):
        """The next message: str or bytes. Raises Closed when the other side is gone."""
        whole, kind = b"", None
        while True:
            a, b = self._take(2)
            op, last, n = a & 15, a & 128, b & 127
            if n > 125:
                n = struct.unpack(">H", self._take(2))[0] if n == 126 else struct.unpack(">Q", self._take(8))[0]
            if a & 0x70 or not b & 128 or (op >= 8 and (n > 125 or not last)):
                self.close(1002, "that is not how WebSocket works")
                raise Closed
            if n + len(whole) > BIGGEST:
                self.close(1009, "too big")
                raise Closed
            mask, body = self._take(4), self._take(n)
            if n:
                body = (int.from_bytes(body, "big") ^ int.from_bytes((mask * (n // 4 + 1))[:n], "big")).to_bytes(n, "big")
            if op == 8:
                self.close()
                raise Closed
            if op == 9:
                self._frame(10, body)
            elif op in (1, 2) and kind is None or op == 0 and kind is not None:
                kind, whole = kind or op, whole + body
                if last:
                    try:
                        return whole if kind == 2 else whole.decode()
                    except UnicodeDecodeError:
                        self.close(1007, "not text")
                        raise Closed from None
            elif op != 10:
                self.close(1002, "that is not how WebSocket works")
                raise Closed
