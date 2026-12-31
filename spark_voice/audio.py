"""Sound as plain 16-bit numbers: loudness, changing the rate, WAV files, and telling speech from silence. No package needed."""
import array
import math
import struct
import sys
from collections import deque

RATE = 16000                                                 # what speech recognizers want: 16,000 samples a second, one channel
FRAME = 320                                                  # 20 ms


class BadSound(ValueError):
    pass


def samples(pcm):
    """bytes (16-bit, little-endian) -> array of numbers"""
    a = array.array("h", pcm[:len(pcm) & ~1])
    if sys.byteorder == "big":
        a.byteswap()
    return a


def to_bytes(a):
    if sys.byteorder == "big":
        a = array.array("h", a)
        a.byteswap()
    return a.tobytes()


def loudness(a):
    """Root mean square, 0 to 32767."""
    return math.sqrt(sum(x * x for x in a) / len(a)) if a else 0.0


def resample(a, old, new):
    """Another sample rate. Going down averages (so high notes don't turn into noise), going up draws straight lines."""
    if old == new or not a:
        return a
    n = max(1, int(len(a) * new / old))
    step, last = old / new, len(a) - 1
    if step > 1:
        if step == int(step):
            k = int(step)
            return array.array("h", (sum(a[i:i + k]) // k for i in range(0, n * k, k)))
        total, sums = 0, [0]
        for x in a:
            total += x
            sums.append(total)

        def upto(t):                                         # the sum of everything before the moment t
            i = min(int(t), last)
            return sums[i] + a[i] * min(t - i, 1)
        return array.array("h", (int((upto((i + 1) * step) - upto(i * step)) / step) for i in range(n)))
    out = array.array("h")
    for i in range(n):
        t = i * step
        j = int(t)
        out.append(int(a[j] + (a[min(j + 1, last)] - a[j]) * (t - j)))
    return out


class Resampler:
    """The same for sound that arrives in pieces: cuts it where both rates land on a whole sample, so the seams can't click."""

    def __init__(self, old, new):
        g = math.gcd(old, new)
        self.old, self.new, self.block, self.left = old, new, old // g, array.array("h")

    def add(self, a, last=False):
        if self.old == self.new:
            return a
        self.left.extend(a)
        n = len(self.left) if last else len(self.left) // self.block * self.block
        piece, self.left = self.left[:n], self.left[n:]
        return resample(piece, self.old, self.new)


# ---- WAV ----
def wav(pcm, rate):
    return struct.pack("<4sI4s4sIHHIIHH4sI", b"RIFF", 36 + len(pcm), b"WAVE", b"fmt ", 16, 1, 1, rate, rate * 2, 2, 16, b"data", len(pcm)) + pcm


class WavReader:
    """Reads a WAV file while it is still arriving. Any 16-bit or 32-bit-float WAV; several channels are mixed to one.

    Speech servers that stream write a made-up length in the header, so everything after "data" counts as sound."""

    def __init__(self):
        self.buf, self.rate, self.data, self.kind, self.channels, self.left = b"", 0, False, None, 1, None

    def add(self, piece):
        """-> array of samples (maybe empty)"""
        self.buf += piece
        if not self.data and not self._header():
            return array.array("h")
        size = self.channels * (2 if self.kind == 1 else 4)
        n = len(self.buf) // size * size
        if self.left is not None:
            n = min(n, self.left // size * size)
            self.left -= n
        body, self.buf = self.buf[:n], self.buf[n:]
        if self.kind == 1:
            a = samples(body)
        else:
            f = array.array("f", body)
            if sys.byteorder == "big":
                f.byteswap()
            a = array.array("h", (int(max(-1.0, min(1.0, x if x == x else 0.0)) * 32767) for x in f))
        if self.channels > 1:
            c = self.channels
            a = array.array("h", (sum(a[i:i + c]) // c for i in range(0, len(a), c)))
        return a

    def _header(self):
        b = self.buf
        if len(b) < 12:
            return False
        if b[:4] != b"RIFF" or b[8:12] != b"WAVE":
            raise BadSound("that is not a WAV file")
        at = 12
        while len(b) >= at + 8:
            name, size = struct.unpack_from("<4sI", b, at)
            if name == b"data":
                if self.kind is None:
                    raise BadSound("the WAV file has no format")
                if 0 < size < 0x7FFFF000:
                    self.left = size
                self.buf, self.data = b[at + 8:], True
                return True
            if size > 1 << 20:
                raise BadSound("the WAV header is damaged")
            if len(b) < at + 8 + size:
                return False
            if name == b"fmt ":
                if size < 16:
                    raise BadSound("the WAV header is damaged")
                kind, self.channels, self.rate, _, _, bits = struct.unpack_from("<HHIIHH", b, at + 8)
                if kind == 0xFFFE and size >= 26:            # "extensible": the real kind comes later
                    kind = struct.unpack_from("<H", b, at + 8 + 24)[0]
                if (kind, bits) not in ((1, 16), (3, 32)) or not 1 <= self.channels <= 32 or not 4000 <= self.rate <= 192000:
                    raise BadSound("only 16-bit or 32-bit-float WAV works, 4 to 192 kHz")
                self.kind = kind
            at += 8 + size + (size & 1)
        return False


def read_wav(data):
    """-> (samples, rate)"""
    r = WavReader()
    a = r.add(data)
    if not r.data:
        raise BadSound("the WAV file stops too early")
    return a, r.rate


class Trim:
    """Takes the silence off both ends of a spoken sentence. Voices put up to 0.4 s of nothing in front, and that is 0.4 s of waiting for you."""

    FLOOR, FRONT = 60.0, .02                                 # about -55 dBFS; a little is left in front so that no soft consonant is cut

    def __init__(self, rate, tail):
        """tail: how much of the silence at the end stays, in seconds"""
        self.rate, self.tail, self.size = rate, tail, rate // 100
        self.held, self.begun = array.array("h"), False

    def add(self, a):
        """-> what can be played now. Silence is held back until something follows it."""
        self.held.extend(a)
        loud = [i for i in range(0, len(self.held), self.size) if loudness(self.held[i:i + self.size]) > self.FLOOR]
        if not loud:
            if not self.begun:
                self.held = self.held[-int(self.rate * self.FRONT) - self.size:]
            return array.array("h")
        begin = 0 if self.begun else max(0, loud[0] - int(self.rate * self.FRONT))
        end, self.begun = loud[-1] + self.size, True
        out, self.held = self.held[begin:end], self.held[end:]
        return out

    def rest(self):
        return self.held[:int(self.rate * self.tail)] if self.begun else array.array("h")


# ---- who is talking ----
class Ear:
    """Tells speech from silence by loudness, against the quietest moment of the last 3 seconds. So a steady fan or fridge stops counting
    as speech by itself. It is not a voice recognizer: a slammed door also starts it, and the speech model then finds no words in it."""

    QUIETEST = 180.0                                         # about -45 dBFS. Softer than this never counts, however quiet the room is
    PEEK = 5                                                 # 0.1 s of quiet: longer than the gap inside a word, so the sentence may be over

    def __init__(self, pause_ms=340):
        self.pause = max(1, pause_ms // 20)
        self.rest, self.recent, self.lows = b"", deque(maxlen=5), deque(maxlen=150)
        self.before = deque(maxlen=20)                       # 0.4 s kept from before the first loud moment, so no word loses its start
        self.peeked = False                                  # was the sentence that just ended the same as the last peek?
        self.reset()

    def reset(self):
        """Forget the current sentence, keep what is known about the room."""
        self.hits, self.speaking, self.quiet, self.taken = deque(maxlen=15), False, 0, []
        self.before.clear()

    def add(self, pcm, strict=False):
        """Feed any amount of 16 kHz sound. Yields ("start", None), ("peek", the sound so far) at every short gap, and ("end", the sentence's sound).

        strict: something is playing in the room, so it takes more to count as a person: louder, and 0.18 of the last 0.3 seconds (syllables have gaps) instead of 0.1."""
        data = self.rest + pcm
        whole = len(data) // (FRAME * 2) * FRAME * 2
        self.rest = data[whole:]
        for at in range(0, whole, FRAME * 2):
            frame = data[at:at + FRAME * 2]
            level = loudness(samples(frame))
            self.recent.append(level)
            self.lows.append(sum(self.recent) / len(self.recent))
            bar = max(self.QUIETEST, min(self.lows) * 3) * (1.8 if strict else 1)
            loud = level > bar
            if not self.speaking:
                self.before.append(frame)
                self.hits.append(loud)
                if sum(self.hits) >= (9 if strict else 5):
                    self.speaking, self.quiet = True, 0
                    self.taken = list(self.before)
                    yield "start", None
                continue
            self.taken.append(frame)
            self.quiet = 0 if loud else self.quiet + 1
            if self.quiet == self.PEEK < self.pause:
                yield "peek", b"".join(self.taken)
            if self.quiet >= self.pause or len(self.taken) >= 15000:       # 5 minutes: a sound that never pauses must not fill the memory
                yield "end", self.finish()

    def finish(self):
        """The sentence so far, and start over. None when nobody spoke."""
        said = b"".join(self.taken) if self.speaking else None
        self.peeked = self.PEEK <= self.quiet and self.PEEK < self.pause
        self.reset()
        return said
