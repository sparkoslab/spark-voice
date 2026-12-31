"""The Spark Orb V1's side of the conversation (github.com/sparkoslab/spark-orb-v1), exactly as its firmware speaks it.

    ws://this-computer:8336/mic?room=office&id=orb1            the orb's microphones, signed frames
    ws://this-computer:8336/play?speaker=office&key=...        what its speaker should play, 44.1 kHz

The orb has no wake word and no echo canceller of its own. So here everything it hears is recognized on this computer, sentences without the
wake phrase are dropped, and it doesn't listen while it speaks (set `barge_in: true` for an orb whose speaker is far from it)."""
import hashlib
import hmac
import struct
import sys
import threading

from . import net
from .session import SPEAKING, Session
from .ws import Closed

RATE_OUT = 44100
FACE = {"idle": "idle", "listening": "on", "thinking": "thinking", "speaking": "speaking"}      # the names its firmware knows


class BadFrame(ValueError):
    pass


def read_frame(key, data):
    """One microphone message -> (its number, 16 kHz sound). A "quiet" message turns into that much silence."""
    if len(data) < 28 or data[:3] != b"OM\x01":
        raise BadFrame("not a microphone message")
    if not hmac.compare_digest(hmac.new(key, data[:-16], hashlib.sha256).digest()[:16], data[-16:]):
        raise BadFrame("wrong signature: is ORB_KEY the same on both sides?")
    channels, seq, n = data[3], *struct.unpack_from("<IH", data, 4)
    body = data[12:-16]
    if channels == 0:
        return seq, bytes(min(n, 32) * 2048)                 # silence, 64 ms each. The orb sends 8 at a time
    if channels not in (1, 3) or len(body) != n * channels * 2:
        raise BadFrame("a damaged microphone message")
    if channels == 3:                                        # older firmware: microphone 1, microphone 2, its own speaker
        three = struct.unpack("<%dh" % (n * 3), body)
        body = struct.pack("<%dh" % n, *((three[i] + three[i + 1]) >> 1 for i in range(0, n * 3, 3)))
    return seq, body


class Orb:
    def __init__(self, conf, engines, talk, hub, ready=None):
        self.conf, self.room, self.hub = conf, conf["room"], hub or {}
        self.key, self.player, self.mic = bytes.fromhex(conf["key"]), None, None
        self.lock, self.face, self.face_new = threading.Lock(), None, threading.Event()
        self.session = Session(engines, self.event, self.sound, bool(conf.get("barge_in")), conf.get("wake") or talk["wake"], talk["pause_ms"], RATE_OUT, tail=1.2, start=.75, ready=ready)      # the orb starts to play at 0.7 s of sound
        if self.hub.get("url"):
            threading.Thread(target=self._show, daemon=True, name="orb face").start()

    # ---- to the orb ----
    def sound(self, pcm, rate):
        if self.player:
            self.player.send(pcm)

    def event(self, m):
        if m["type"] == "interrupted" and self.player:
            self.player.send('{"type":"flush"}')
        if m["type"] == "state":
            self.face = "hearing" if m["state"] == "listening" and self.session.ear.speaking else FACE[m["state"]]
            self.face_new.set()
        elif m["type"] == "speech":
            self.face = "hearing"
            self.face_new.set()

    def _show(self):
        """The glow on the glass goes through the orb's own hub. If the hub is off, the voice works on without it."""
        shown = None
        while True:
            self.face_new.wait()
            self.face_new.clear()
            now = self.face
            if now == shown:
                continue
            try:
                with net.ask(net.join(self.hub["url"], "/push"), {"t": "voice", "state": now, "rooms": [self.conf["id"]]}, self.hub.get("push_key") or "", timeout=5) as a:
                    a.all()
                shown = now
            except net.EngineError:
                shown = None

    # ---- from the orb ----
    def microphone(self, ws):
        with self.lock:
            old, self.mic = self.mic, ws
        if old:
            old.close()
        self.session.stop()
        self.session.listen()
        last, told = -1, False
        try:
            while True:
                data = ws.receive()
                if not isinstance(data, bytes):
                    continue
                try:
                    seq, pcm = read_frame(self.key, data)
                except BadFrame as e:
                    if not told:
                        print("%s: %s" % (self.conf["id"], e), file=sys.stderr, flush=True)
                        told = True
                    continue
                if seq <= last:
                    continue                                 # an old message played back by somebody else
                last = seq
                for i in range(0, len(pcm), 2048):
                    self.session.feed(pcm[i:i + 2048])
        except Closed:
            pass
        finally:
            with self.lock:
                mine = self.mic is ws
                if mine:
                    self.mic = None
            if mine:
                self.session.stop()

    def speaker(self, ws):
        with self.lock:
            old, self.player = self.player, ws
        if old:
            old.close()
        try:
            while True:
                ws.receive()
        except Closed:
            pass
        finally:
            with self.lock:
                if self.player is ws:
                    self.player = None

    def view(self):
        return {"id": self.conf["id"], "room": self.room, "mic": bool(self.mic), "player": bool(self.player), "speaking": self.session.state == SPEAKING}
