"""How long from your last word to the first sound? Measured from outside, against a Spark Voice that is already running.

    python3 scripts/latency.py question1.wav question2.wav            the way a browser on this computer talks to it
    python3 scripts/latency.py --lan --key KEY question1.wav          the way a phone does: https, with the key
    python3 scripts/latency.py --orb ~/.spark-os/voice.yaml q.wav     the way a Spark Orb does: signed frames, its player's 0.7 s of sound
    python3 scripts/latency.py                                        no files: the demo's phrases, for --demo

It plays each file at the speed of speech, as a microphone would. The clock starts at the last loud moment in the file and stops when the first
loud moment of the answer would leave the speaker. Not in it: the microphone, the loudspeaker and the radio of a real device."""
import argparse
import hashlib
import hmac
import queue
import statistics
import struct
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from spark_voice import config, demo                         # noqa: E402
from spark_voice.audio import RATE, loudness, read_wav, resample, samples, to_bytes      # noqa: E402
from tests.pretend import Client                             # noqa: E402

LOUD = 100                                                   # about -50 dBFS
PAGE = .02                                                   # the page starts a sound this long after it arrived
ORB = .7                                                     # the orb's player waits for this much sound


def edge(a, rate, last=False):
    """The first loud moment (or the end of the last one), in seconds. None when it is all quiet."""
    n = rate // 100
    loud = [i for i in range(0, len(a) - n + 1, n) if loudness(a[i:i + n]) > LOUD]
    return None if not loud else (loud[-1] + n) / rate if last else loud[0] / rate


def question(path):
    a, rate = read_wav(Path(path).read_bytes())
    return resample(a, rate, RATE)


class Page:
    """A browser or a phone."""
    size, wait = 640, PAGE

    def __init__(self, args):
        head = {"Host": "localhost:%d" % args.port, **({"Authorization": "Bearer " + args.key} if args.key else {})}
        self.ws, self.rate = Client(args.port, "/api/live", head, tls=args.lan), 24000
        assert self.ws.status == 101, "refused: %d" % self.ws.status
        self.ws.send({"type": "listen"})

    def send(self, pcm):
        self.ws.send(pcm)


    def answer(self, got):
        """got(samples, rate) for every piece, which says when it has heard enough. Returns the server's own account of the time."""
        ms = None
        while True:
            m = self.ws.get()
            if isinstance(m, bytes):
                if got(samples(m), self.rate):
                    self.ws.send({"type": "interrupt"})
                    self.ws.wait("state", state="listening")
                    return ms
            elif m is None or m["type"] in ("error", "unheard", "ignored"):
                raise SystemExit("no answer: %r" % (m,))
            elif m["type"] == "audio":
                self.rate = m["rate"]
            elif m["type"] == "times":
                ms = m["ms"]


class Orb:
    """The orb's two connections. Its microphone sends 64 ms at a time."""
    size, wait = 2048, None

    def __init__(self, args):
        o = config.check(config.load(args.orb))["orbs"][0]
        self.key, self.seq, self.came = bytes.fromhex(o["key"]), 0, queue.Queue()
        self.play = Client(args.port, "/play?speaker=%s&key=%s" % (o["room"], o["voice_key"]))
        self.mic = Client(args.port, "/mic?room=%s&id=%s" % (o["room"], o["id"]))
        assert (self.play.status, self.mic.status) == (101, 101), "refused"
        threading.Thread(target=lambda: [self.came.put(m) for m in iter(self.play.get, None)], daemon=True).start()

    def send(self, pcm):
        pcm += bytes(self.size - len(pcm))
        head = struct.pack("<2sBBIHH", b"OM", 1, 1, self.seq, len(pcm) // 2, 0)
        self.mic.send(head + pcm + hmac.new(self.key, head + pcm, hashlib.sha256).digest()[:16])
        self.seq += 1

    def answer(self, got):
        wait = 15
        while True:
            try:
                m = self.came.get(timeout=wait)
            except queue.Empty:                              # the whole answer is here, and its speaker is quiet: it doesn't listen before that
                return None
            if isinstance(m, bytes):
                got(samples(m), 44100)
                wait = 3.5


def ask(line, a):
    """-> milliseconds from the last loud moment of the question to the first loud moment of the answer"""
    pcm, end, stop = to_bytes(a), edge(a, RATE, last=True), threading.Event()
    began = time.monotonic() + .05

    def mic():
        at = 0
        while not stop.is_set():
            step = line.size // 2 / RATE                     # a piece leaves when its last sample has been spoken
            stop.wait(max(0, began + (at + 1) * step - time.monotonic()))
            line.send((pcm[at * line.size:(at + 1) * line.size] or b"").ljust(line.size, b"\0"))
            at += 1
    mouth = threading.Thread(target=mic, daemon=True)
    mouth.start()
    sound, came = samples(b""), []                           # came: (when, how much sound there was by then)

    def got(s, rate):
        sound.extend(s)
        came.append((time.monotonic(), len(sound) / rate, rate))
        return edge(sound, rate) is not None
    ms = line.answer(got)
    stop.set()
    mouth.join()
    first = edge(sound, came[0][2]) if came else None
    if first is None:
        raise SystemExit("no sound came back. Is the wake phrase off (talk: wake: [])?" if line.wait is None else "no sound came back")
    if line.wait is None:
        starts = next((t for t, n, _ in came if n >= ORB), came[-1][0])
    else:
        starts = came[0][0] + line.wait
    return round((starts + first - began - end) * 1000), ms


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("wav", nargs="*")
    p.add_argument("--port", type=int, default=8336)
    p.add_argument("--lan", action="store_true")
    p.add_argument("--key")
    p.add_argument("--orb", metavar="VOICE_YAML")
    p.add_argument("--rounds", type=int, default=1)
    p.add_argument("--page-wait", type=float, default=PAGE, help=argparse.SUPPRESS)      # older pages: .05, and pieces of 1280 bytes
    p.add_argument("--piece", type=int, default=Page.size, help=argparse.SUPPRESS)
    args = p.parse_args()
    asked = [(Path(w).stem, question(w)) for w in args.wav] or [(t, demo.tone_phrase(t)) for t in demo.PHRASES if "story" not in t]
    line = (Orb if args.orb else Page)(args)
    if not args.orb:
        line.wait, line.size = args.page_wait, args.piece
    took = []
    for name, a in asked * args.rounds:
        n, ms = ask(line, a)
        took.append(n)
        print("%5d ms  %-28s %s" % (n, name[:28], " ".join("%s %d" % kv for kv in ms.items()) if ms else ""), flush=True)
        time.sleep(.3)
    print("%5d ms  in the middle, %d the slowest, %d questions" % (statistics.median(took), max(took), len(took)))


if __name__ == "__main__":
    main()
