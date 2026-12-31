"""One conversation: who is talking right now, and what happens when both do.

    idle       the microphone is off
    listening  waiting for you, or hearing you
    thinking   your sentence is finished; words are being recognized and an answer thought up
    speaking   the answer is playing

You can cut in at any time. The moment you start to speak during thinking or speaking, the player is told to be silent, the brain and the
voice are hung up on, and it listens. The brain is then told only the part of its answer you actually got to hear.

It answers fast because the work starts early: at the first short gap in your speech the ears begin on what you said so far. If you go on, that
is thrown away. If you don't, the words are there when the pause is over. A brain at home starts on them right away too, and nothing it says
gets out before the pause is over. A sentence that sounds unfinished ("turn on the ...") gets more time.

Threads: feed() and the commands run on the connection's thread. Each turn has a worker that sends the sound out in real time, and a maker
that thinks and speaks up to three pieces ahead. Everything they send goes through one lock and is dropped when the turn is over, so
nothing of an interrupted answer can slip out after "interrupted"."""
import array
import contextlib
import difflib
import queue
import re
import sys
import threading
import time

from .audio import Ear, RATE, Resampler, Trim, loudness, resample, samples, to_bytes
from .llm import finished, sentences
from .net import Cancel, Cancelled, EngineError

IDLE, LISTENING, THINKING, SPEAKING = "idle", "listening", "thinking", "speaking"
ALLOWED = {IDLE: {LISTENING, THINKING}, LISTENING: {IDLE, THINKING}, THINKING: {SPEAKING, LISTENING, IDLE}, SPEAKING: {LISTENING, IDLE}}
LEAD = 1.5                                                   # seconds of sound sent ahead of time: covers a network hiccup, and little is wasted when you cut in
AWAKE = 8                                                    # seconds after an answer in which no wake phrase is needed
PATIENCE = .7                                                # seconds of quiet that end a sentence which sounds unfinished
SLOW = 1.0                                                   # ears that need longer than this get no early work: they would still be busy with it when it counts
BREATH = .25                                                 # seconds. Speech is noticed a moment after it began, so this early in the answer you were still going on
REMEMBER = 40                                                # messages. Ollama's standard memory is 4,096 tokens, about this many short spoken ones
PARTS = {"ears": "Ears", "brain": "Brain", "voice": "Voice"}


class Turn:
    def __init__(self, pcm=None, text=None):
        self.id, self.pcm, self.text, self.cancel = 0, pcm, text, Cancel()
        self.pause, self.sure, self.turner = 0.0, False, None                          # pause: seconds of quiet before this turn began
        self.early, self.line = None, None                   # early: set when the early work on the words is over. line: from the maker to the player
        self.began, self.heard_at, self.first_text, self.first_sound = time.monotonic(), None, None, None
        self.said, self.play_end = [], 0.0                   # [(sentence, the moment it starts to play)]


def addressed(text, phrases):
    """What was said after the wake phrase, "" when it was only the phrase, None when nobody meant us."""
    found = list(re.finditer(r"[^\W_]+", text))
    said = [m.group().lower() for m in found]
    for phrase in phrases:
        want = re.findall(r"[^\W_]+", phrase.lower())
        for at in range(min(4, len(said) - len(want) + 1)):  # "um, okay, hey spark ..."
            if want and difflib.SequenceMatcher(None, " ".join(said[at:at + len(want)]), " ".join(want)).ratio() >= .85:
                return text[found[at + len(want) - 1].end():].lstrip(" ,.!?:;-").rstrip()
    return None


class Session:
    def __init__(self, engines, send, sound, barge_in=True, wake=(), pause_ms=340, rate=None, tail=0.0, start=0.0, ready=None):
        """engines() -> (ears, brain, voice). send(dict) and sound(bytes, rate) deliver to the listener, always in order.
        rate: turn all sound into this sample rate. tail: seconds a speaker keeps sounding after the last sample was sent.
        start: a player that begins only when it has this many seconds of sound. ready(): called when somebody starts to talk."""
        self.engines, self._send, self._sound = engines, send, sound
        self.barge_in, self.wake, self.pause, self.rate, self.tail = barge_in, [w for w in wake if w.strip()], pause_ms / 1000, rate, tail
        self.lock, self.ear = threading.RLock(), Ear(pause_ms)
        self.state, self.open, self.turn, self.count, self.history = IDLE, False, None, 0, []
        self.start, self.ready, self.next, self.hearing = start, ready, None, 0.0      # next: the turn this may become. hearing: seconds the ears needed last time
        self.carry, self.deaf_until, self.awake_until, self.closed = b"", 0.0, 0.0, False

    # ---- from the person ----
    def feed(self, pcm):
        """Microphone sound: 16 kHz, 16-bit, one channel."""
        with self.lock:
            if not self.open:
                return
            if not self.barge_in and (self.state == SPEAKING or time.monotonic() < self.deaf_until):
                self.ear.reset()                             # this device hears its own speaker, so it waits until that is quiet
                return
            for what, said in self.ear.add(pcm, strict=self.state == SPEAKING):
                if what == "start":
                    self._cut("voice")
                    self._send({"type": "speech"})
                    if self.ready:
                        self.ready()
                elif what == "peek":
                    self._drop()
                    if self.hearing < SLOW:
                        self.next = Turn(self.carry + said)
                        self.next.early = threading.Event()
                        threading.Thread(target=self._ahead, args=(self.next, list(self.history)), daemon=True, name="early").start()
                else:
                    self._begin(pcm=said, pause=self.pause)

    def listen(self, cut=True):
        """Microphone on. cut=False leaves a running answer alone until somebody speaks."""
        with self.lock:
            self.open = True
            if cut:
                self._cut("tap")
            if not self.turn:
                self._set(LISTENING)

    def stop(self):
        """Microphone off. An answer that is playing plays on."""
        with self.lock:
            self.open, self.carry = False, b""
            self.ear.reset()
            self._drop()
            if not self.turn:
                self._set(IDLE)

    def end(self):
        """The person let go of the talk button: don't wait for the pause."""
        with self.lock:
            said = self.ear.finish()
            if said:
                self._begin(pcm=said, sure=True)

    def say(self, text):
        """Typed instead of spoken."""
        with self.lock:
            self._cut("text")
            self.carry = b""
            self.ear.reset()
            self._drop()
            self._begin(text=text)

    def interrupt(self):
        with self.lock:
            self._cut("tap")

    def forget(self):
        with self.lock:
            self._cut("tap")
            self.history = []

    def close(self):
        with self.lock:
            self.closed, self.open = True, False
            self._drop()
            if self.turn:
                self.turn.cancel.set()
                self.turn = None

    # ---- the machine ----
    def _set(self, state):
        if state == self.state:
            return
        if state not in ALLOWED[self.state]:
            raise RuntimeError("%s can't follow %s" % (state, self.state))
        self.state = state
        self._send({"type": "state", "state": state, "turn": self.turn.id if self.turn else self.count})

    def _rest(self):
        self._set(LISTENING if self.open else IDLE)

    def _drop(self):
        if self.next:
            self.next.cancel.set()
            self.next = None

    def _begin(self, pcm=None, text=None, pause=0.0, sure=False):
        if self.closed:
            return
        if pcm is not None:
            pcm, self.carry = self.carry + pcm, b""
            if not self.ear.peeked:                          # more was said after the last gap
                self._drop()
        t, self.next = self.next or Turn(), None
        t.pcm, t.text, t.pause, t.sure, t.began = pcm, text or t.text, pause, sure, time.monotonic()
        self.count += 1
        t.id, self.turn = self.count, t
        self._set(THINKING)
        threading.Thread(target=self._run, args=(self.turn,), daemon=True, name="turn").start()

    def _cut(self, why):
        t = self.turn
        if not t:
            return
        t.cancel.set()
        if why == "voice" and t.pcm and (not t.said or time.monotonic() - (t.first_sound or time.monotonic()) < BREATH):
            self.carry = t.pcm                               # you only paused for breath: both halves are recognized together
        else:
            self._keep(t)
        self.turn = None
        self._send({"type": "interrupted", "turn": t.id, "why": why, "again": bool(self.carry)})
        self._rest()

    def _keep(self, t):
        """Into the memory goes what was heard, not what was planned."""
        now = time.monotonic()
        heard = " ".join(s for s, at in t.said if at <= now)
        if heard:
            self.history += [{"role": "user", "content": t.text}, {"role": "assistant", "content": heard}]
            del self.history[:-REMEMBER]

    @contextlib.contextmanager
    def _still(self, t):
        """The lock, but only while this turn is the one that counts."""
        with self.lock:
            if self.turn is not t:
                raise Cancelled
            yield

    def _run(self, t):
        why = None
        try:
            why = self._work(t)
        except Cancelled:
            return
        except EngineError as e:
            why = {"type": "error", "turn": t.id, "text": str(e)}
        except Exception as e:                               # a bug must show up on the page, not as an endless "thinking"
            print("Error in a turn: %r" % e, file=sys.stderr, flush=True)
            why = {"type": "error", "turn": t.id, "text": "%s: %s" % (type(e).__name__, e)}
        finally:
            t.cancel.set()                                   # the maker thread may still be waiting for something
        with contextlib.suppress(Cancelled), self._still(t):
            self._keep(t)
            if t.said:
                self.awake_until, self.deaf_until = time.monotonic() + AWAKE, time.monotonic() + self.tail
            self.turn = None
            self._send(why)
            self._rest()

    def _ahead(self, t, history):
        """What can be done before we know whether the sentence is over. A problem in here comes back when it is done again."""
        ears, brain, voice = self.engines()
        try:
            began = time.monotonic()
            text = ears.hear(t.pcm, t.cancel)
            t.heard_at = time.monotonic()
            self.hearing = t.heard_at - began
            t.text = text
            text, fixed = self._meant(t, text) if text else (None, None)
            if text and not fixed and finished(text) and getattr(brain, "ahead", False) and not brain.cloud:      # no half sentences to a cloud
                t.line = queue.Queue(3)
        except (Cancelled, EngineError):
            pass
        finally:
            t.early.set()
        if t.line:
            self._make(t, brain, voice, history + [{"role": "user", "content": text}], None, t.line)

    def _meant(self, t, text):
        """-> what was said to us, and a ready answer if it needs no thinking. None when people talk to each other."""
        if not self.wake:
            return text, None
        rest = addressed(text, self.wake)
        if rest is None and time.monotonic() - len(t.pcm) / 2 / RATE > self.awake_until:
            return None, None
        return rest or text, ["Yes?"] if rest == "" else None

    def _work(self, t):
        ears, brain, voice = self.engines()
        fixed = None
        if t.pcm is not None:
            while t.early and not t.early.wait(.05):
                t.cancel.check()
            if t.text is None:
                began = time.monotonic()
                with named("ears"):
                    t.text = ears.hear(t.pcm, t.cancel)
                t.heard_at = time.monotonic()
                self.hearing = t.heard_at - began
            if not t.text:
                return {"type": "unheard", "turn": t.id}
            t.text, fixed = self._meant(t, t.text)
            if not t.text:
                return {"type": "ignored", "turn": t.id}     # the words are dropped here
            if not t.sure and (fixed or not finished(t.text)):
                more = PATIENCE - t.pause - (time.monotonic() - t.began)
                if more > 0:
                    if t.cancel.wait(more):
                        raise Cancelled
                    t.pause, t.began, t.heard_at = t.pause + more, t.began + more, t.heard_at + more
        t.heard_at = t.heard_at or t.began
        with self._still(t):
            self._send({"type": "heard", "turn": t.id, "text": t.text, "typed": t.pcm is None})
            messages = self.history + [{"role": "user", "content": t.text}]
        if not t.line:
            t.line = queue.Queue(3)
            threading.Thread(target=self._make, args=(t, brain, voice, messages, fixed, t.line), daemon=True, name="maker").start()
        error = None
        while True:
            try:
                what, value, rate = t.line.get(timeout=.1)
            except queue.Empty:
                t.cancel.check()
                continue
            if what == "end":
                break
            if what == "bug":
                raise value
            if what == "error":
                error = value
                with self._still(t):
                    self._send({"type": "error", "turn": t.id, "text": value})
            elif what == "text":
                with self._still(t):
                    now = time.monotonic()
                    at = max(now, t.play_end)
                    t.said.append((value, at))
                    self._send({"type": "say", "turn": t.id, "text": value, "in": round(at - now, 3)})
            elif what == "said":
                short = self.start - (t.play_end - t.first_sound) if t.first_sound else 0
                if short > 0:                                # "Yes." alone would wait in the player for the next sentence
                    self._play(t, array.array("h", bytes(2 * int(short * rate + 1))), rate)
            else:
                self._play(t, value, rate)
        if t.cancel.wait(t.play_end - time.monotonic()):
            raise Cancelled
        if not t.said:
            raise EngineError("Brain: it answered with nothing")
        return {"type": "done", "turn": t.id, "ms": self._times(t), "voiceless": bool(error)}

    def _play(self, t, value, rate):
        step = rate // 10                                    # a tenth of a second at a time
        for i in range(0, len(value), step):
            part = value[i:i + step]
            if t.cancel.wait(t.play_end - time.monotonic() - LEAD):
                raise Cancelled
            with self._still(t):
                now = time.monotonic()
                if t.first_sound is None:
                    t.first_sound = now
                    self._set(SPEAKING)
                    self._send({"type": "times", "turn": t.id, "ms": self._times(t)})
                t.play_end = max(now, t.play_end) + len(part) / rate
                if self.rate:
                    if not t.turner or t.turner.old != rate:
                        t.turner = Resampler(rate, self.rate)
                    part = t.turner.add(part)
                if part:
                    self._sound(to_bytes(part), self.rate or rate)

    def _times(self, t):
        """Milliseconds from the end of your sentence to the first sound, and where they went."""
        end = t.first_sound or t.first_text or time.monotonic()
        heard = max(t.began, t.heard_at)                     # what was ready before the pause was over took no time at all
        first = max(heard, t.first_text or end)
        ms = {"pause": t.pause, "ears": heard - t.began, "brain": first - heard, "voice": end - first, "total": t.pause + end - t.began}
        return {k: max(0, round(v * 1000)) for k, v in ms.items()}

    # ---- the maker ----
    def _make(self, t, brain, voice, messages, fixed, line):
        def put(what, value=None, rate=0):
            while True:
                t.cancel.check()
                with contextlib.suppress(queue.Full):
                    return line.put((what, value, rate), timeout=.1)
        try:
            mute = False
            with named("brain"):
                source = iter(sentences(fixed or brain.reply(messages, t.cancel)))
            while True:
                with named("brain"):
                    sentence = next(source, None)
                if sentence is None:
                    break
                t.first_text = t.first_text or time.monotonic()
                put("text", sentence)
                if mute:
                    continue
                try:
                    with named("voice"):
                        trim = None
                        for s, rate in voice.speak(sentence, t.cancel):
                            trim = trim or Trim(rate, .25 if sentence[-1] in ".!?…。！？" else .1)
                            s = trim.add(s)
                            if s:
                                put("sound", s, rate)
                        if trim and trim.begun:
                            put("sound", trim.rest(), rate)
                            put("said", None, rate)
                except EngineError as e:                     # the voice is gone: the answer still arrives as text
                    mute = True
                    put("error", str(e))
            put("end")
        except Cancelled:
            pass
        except Exception as e:
            with contextlib.suppress(Cancelled):
                put("bug", e)


@contextlib.contextmanager
def named(part):
    """Says which of the three had the problem."""
    try:
        yield
    except EngineError as e:
        if str(e).startswith(tuple(p + ": " for p in PARTS.values())):
            raise
        raise EngineError("%s: %s" % (PARTS[part], e)) from None


def one_turn(engines, pcm=None, text=None, cancel=None, speak=True):
    """A single question and answer without a live connection. -> dict, samples, rate"""
    cancel = cancel or Cancel()
    ears, brain, voice = engines
    t0 = time.monotonic()
    if pcm is not None:
        with named("ears"):
            text = ears.hear(pcm, cancel) if loudness(samples(pcm)) > 0 else ""
    t1 = time.monotonic()
    out, sound, rate, voiced = [], samples(b""), 0, 0.0
    if text:
        with named("brain"):
            for sentence in sentences(brain.reply([{"role": "user", "content": text}], cancel)):
                out.append(sentence)
                if speak:
                    t = time.monotonic()
                    with named("voice"):
                        for s, r in voice.speak(sentence, cancel):
                            rate = rate or r
                            sound.extend(resample(s, r, rate))
                    voiced += time.monotonic() - t
        if not out:
            raise EngineError("Brain: it answered with nothing")
    end = time.monotonic()
    ms = {"ears": t1 - t0, "brain": end - t1 - voiced, "voice": voiced, "total": end - t0}
    return {"heard": text, "reply": " ".join(out), "ms": {k: round(v * 1000) for k, v in ms.items()}}, sound, rate
