"""The demo: a made-up home, a few phrases made of tones, and nothing to install.

The demo can't understand real words. Instead every sample phrase has its own pair of telephone tones, so the whole path still runs for
real: sound goes in, the end of the sentence is found, the phrase is recognized, an answer is thought up and played back."""
import array
import math
import re
import time

from .audio import RATE, loudness, samples

ROWS, COLS = (697, 770, 852), (1209, 1336, 1477)
PHRASES = ["Turn on the lamp", "Make it warmer", "What time is it?", "Is the front door locked?", "Turn everything off", "Tell me a long story"]
TONES = {p: (ROWS[i // 3], COLS[i % 3]) for i, p in enumerate(PHRASES)}


def tone_phrase(text, rate=RATE):
    """The sound of a sample phrase: four short beeps in the phrase's two notes."""
    a, b = TONES[text]
    out, beep, gap = array.array("h"), int(rate * .17), int(rate * .07)
    for _ in range(4):
        for i in range(beep):
            edge = min(1.0, i / (rate * .01), (beep - i) / (rate * .01))
            out.append(int(5000 * edge * (math.sin(2 * math.pi * a * i / rate) + math.sin(2 * math.pi * b * i / rate))))
        out.extend([0] * gap)
    return out


def strength(a, hz, rate=RATE):
    """How much of one note is in the sound, 0 to 1 (Goertzel)."""
    c, s1, s2 = 2 * math.cos(2 * math.pi * hz / rate), 0.0, 0.0
    for x in a:
        s1, s2 = x + c * s1 - s2, s1
    power = s1 * s1 + s2 * s2 - c * s1 * s2
    return 2 * power / (len(a) * sum(x * x for x in a) + 1)


def which_phrase(pcm):
    """The sample phrase in this sound, or None."""
    a, n = samples(pcm), 800                                  # 50 ms windows; half of the loud ones must agree
    votes, loud = {}, 0
    for i in range(0, len(a) - n + 1, n):
        part = a[i:i + n]
        if loudness(part) < 400:
            continue
        loud += 1
        row, r = max(((f, strength(part, f)) for f in ROWS), key=lambda x: x[1])
        col, c = max(((f, strength(part, f)) for f in COLS), key=lambda x: x[1])
        if r > .25 and c > .25:
            votes[(row, col)] = votes.get((row, col), 0) + 1
    if not votes:
        return None
    best = max(votes, key=votes.get)
    return next((p for p, t in TONES.items() if t == best), None) if votes[best] * 2 > loud else None


# ---- the made-up home and the assistant in it ----
STORY = ("Once there was a small lamp that lived on a desk by the window. Every evening it waited for somebody to say good night. "
         "One winter the house was empty for a week, and the lamp counted the hours by the shadows on the wall. "
         "On the third night a moth tapped on the glass, and the two of them talked until morning about the moon. "
         "On the fifth night it snowed, and the lamp learned how quiet a street can be. "
         "On the last night there were footsteps, a key in the door, and a tired voice that said, turn on the lamp. "
         "And it did, brighter than it ever had.")


class Home:
    def __init__(self):
        self.lamp, self.degrees, self.locked = False, 70, True

    def view(self):
        return {"Lamp": "On" if self.lamp else "Off", "Heat": "%d°F" % self.degrees, "Front door": "Locked" if self.locked else "Unlocked"}

    def answer(self, text):
        t = " %s " % re.sub(r"[^a-z0-9 ]+", " ", text.lower())
        has = lambda *w: any(" %s " % x in t for x in w)      # noqa: E731
        n = next((int(x) for x in t.split() if x.isdigit() and 50 <= int(x) <= 85), None)
        if has("story"):
            return STORY
        if has("time"):
            return "It's %s." % time.strftime("%I:%M %p").lstrip("0")
        if has("door", "lock", "locked", "unlock"):
            if has("unlock"):
                self.locked = False
                return "The front door is unlocked."
            if has("lock") and not has("is"):
                self.locked = True
            return "Yes, the front door is locked." if self.locked and has("is") else "The front door is %s." % ("locked" if self.locked else "unlocked")
        if has("everything", "all") and has("off"):
            self.lamp, self.degrees = False, 66
            return "Everything is off, and the heat is down to 66."
        if has("lamp", "light", "lights"):
            if has("off", "on"):
                self.lamp = not has("off")
            return "The lamp is %s." % ("on" if self.lamp else "off")
        if n or has("warmer", "hotter", "colder", "cooler", "heat", "cold", "temperature", "degrees"):
            self.degrees = n or max(50, min(85, self.degrees + (2 if has("warmer", "hotter", "cold") else -2 if has("colder", "cooler") else 0)))
            return "The heat is set to %d degrees." % self.degrees
        if has("hello", "hi", "hey"):
            return "Hello. This is the demo home. Try the lamp, the heat or the front door."
        return "The demo only knows its lamp, heat, front door, the time and one long story. Connect a real brain on the Setup page and ask it anything."


# ---- the demo's voice ----
def hum(text, rate=24000, speed=1.0):
    """Speech-like humming: one soft note per syllable, falling at the end. Plainly not a person, and it needs no voice model."""
    out, words = array.array("h"), re.findall(r"[\w'°]+|[.,!?]", text)
    beats = [max(1, len(re.findall(r"[aeiouy]+|\d", w.lower()))) if w[0].isalnum() else 0 for w in words]
    total, at, phase = max(1, sum(beats)), 0, 0.0
    for w, n in zip(words, beats):
        if not n:
            out.extend([0] * int(rate * .12 / speed))
        for k in range(n):
            f = 235 - 60 * at / total + 22 * math.sin(at * 2.4)
            size, at = int(rate * .15 / speed), at + 1
            for i in range(size):
                phase += 2 * math.pi * f * (1 + .03 * math.sin(math.pi * i / size)) / rate
                out.append(int(5200 * math.sin(math.pi * i / size) ** .7 * (math.sin(phase) + .35 * math.sin(2 * phase) + .15 * math.sin(3 * phase))))
        out.extend([0] * int(rate * .03 / speed))
    return out

