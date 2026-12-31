"""From the last word to the first sound in under a second: over real connections, at the speed of speech, with engines as slow as real ones.

The delays are what Whisper large-v3-turbo, a 30B model and Kokoro needed on ordinary home hardware (see the README), so these tests fail when
somebody makes the parts wait for each other again. The real thing is measured with scripts/latency.py."""
import array
import tempfile
import time
import types
import unittest

from scripts import latency
from spark_voice import config
from spark_voice.audio import samples

from .pretend import start
from .test_orb import CONF

TOKEN, EARS, FIRST_TOKEN = .016, .45, .06
SILENT, SPOKEN = array.array("h", bytes(2 * 8160)), samples(b"\x00\x10\x00\xf0" * 6000)      # 0.34 s of nothing in front, as Kokoro does


class SlowEars:
    label = "ears"

    def hear(self, pcm, cancel):
        time.sleep(EARS)
        return "What is a good name for a cat?"


class SlowBrain:
    label, cloud = "brain", False

    def reply(self, messages, cancel):
        due = time.monotonic() + FIRST_TOKEN
        for word in "You could call it Luna, because cats like the night and everybody likes the moon. Another nice one is Pepper.".split():
            due += TOKEN                                     # by the clock, so that a busy test machine doesn't add up its delays
            time.sleep(max(0, due - time.monotonic()))
            yield word + " "


class SlowVoice:
    label = "voice"

    def speak(self, text, cancel):
        time.sleep(.09 + .018 * len(text.split()))
        yield SILENT + SPOKEN + SILENT, 24000


def coarse():
    """macOS stretches every short wait of a background job (nice, launchd) to 70 ms. Nothing can be measured there."""
    took = []
    for _ in range(9):
        began = time.monotonic()
        time.sleep(.01)
        took.append(time.monotonic() - began)
    return sorted(took)[4] > .025


@unittest.skipIf(coarse(), "this process runs in the background, where the clock is too coarse to measure anything")
class UnderOneSecond(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.folder = t.name

    def measure(self, line, **kw):
        config.save(self.folder + "/voice.yaml", {**CONF, "talk": {"wake": []}})
        start(self, self.folder, demo=False, **kw)
        self.hub.now = SlowEars(), SlowBrain(), SlowVoice()
        way = line(types.SimpleNamespace(port=self.port, lan=bool(kw), key=kw.get("key"), orb=self.folder + "/voice.yaml"))
        took, ms = latency.ask(way, latency.demo.tone_phrase("Turn on the lamp"))
        self.assertGreater(took, 400)                        # less would mean that the measurement is broken
        self.assertLess(took, 1000, ms)
        return took, ms

    def test_browser(self):
        took, ms = self.measure(latency.Page)
        self.assertEqual(ms["pause"], 340)
        self.assertLess(ms["ears"], EARS * 1000 - 100)       # part of the hearing happened during the pause
        self.assertLess(abs(took - ms["total"]), 150)        # the page's own number is the truth

    def test_phone(self):
        self.measure(latency.Page, lan=True, key="key-for-the-test-only")

    def test_orb(self):
        self.measure(latency.Orb)
