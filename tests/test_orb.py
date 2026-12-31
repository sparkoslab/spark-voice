import hashlib
import hmac
import struct
import tempfile
import unittest

from spark_voice import config
from spark_voice.audio import samples
from spark_voice.demo import tone_phrase
from spark_voice.orb import BadFrame, read_frame

from .pretend import Client, Server, js, start, until

# made by the orb's own C code (firmware/components/orbcore/orb_proto.c), key = bytes 0 to 31
KEY = bytes(range(32))
GOLD = ["4f4d01010700000006000000640038ff2c010080ff7f0000fbd3cf30c72f47b449c3cf60d16ae366",
        "4f4d010308000000020000000a001400e703e2ffceffe7034f83cc639ab7e054d600f0b80e7e37b5",
        "4f4d0100701101000800d2047171a07a1dad933781d2fd7657fcb52f"]
CONF = {"orbs": [{"id": "orb1", "room": "office", "key": KEY.hex(), "voice_key": "example-voice-key"}]}


def frame(seq, pcm, key=KEY, channels=1, n=None):
    head = struct.pack("<2sBBIHH", b"OM", 1, channels, seq, len(pcm) // 2 if n is None else n, 0)
    return head + pcm + hmac.new(key, head + pcm, hashlib.sha256).digest()[:16]


class Frames(unittest.TestCase):
    def test_what_the_orbs_own_code_makes(self):
        got = [read_frame(KEY, bytes.fromhex(g)) for g in GOLD]
        self.assertEqual([(s, list(samples(p))) for s, p in got[:2]], [(7, [100, -200, 300, -32768, 32767, 0]), (8, [15, -40])])
        self.assertEqual(got[2], (70000, bytes(8 * 2048)))
        self.assertEqual(frame(7, struct.pack("<6h", 100, -200, 300, -32768, 32767, 0)).hex(), GOLD[0])

    def test_forged_and_damaged(self):
        good = bytearray(bytes.fromhex(GOLD[0]))
        for bad in (b"", b"OM\x01", bytes(good[:-1]), bytes(good[:20]) + b"\0" + bytes(good[21:]), frame(1, bytes(8), b"x" * 32), frame(1, bytes(8), n=9), frame(1, bytes(8), channels=2)):
            with self.assertRaises(BadFrame):
                read_frame(KEY, bad)


class Bridge(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.folder = t.name

    def begin(self, **more):
        c = {**CONF, **more}
        c["orbs"] = [{**CONF["orbs"][0], "wake": []}]
        config.save(self.folder + "/voice.yaml", {**c, "talk": {"wake": []}})
        start(self, self.folder, demo=False)

    def connect(self):
        # an orb sends no Origin, and names the computer the way its config.h does
        self.play = Client(self.port, "/play?speaker=office&key=example-voice-key", {"Host": "192.168.1.50:8336"})
        self.mic = Client(self.port, "/mic?room=office&id=orb1", {"Host": "192.168.1.50:8336"})
        self.addCleanup(self.play.close)
        self.addCleanup(self.mic.close)
        self.assertEqual((self.play.status, self.mic.status), (101, 101))
        self.orb = self.hub.orbs["orb1"]
        until(lambda: self.orb.player and self.orb.mic)
        self.seq = 0

    def say(self, text):
        pcm = tone_phrase(text).tobytes()
        pcm += bytes(-len(pcm) % 2048)
        for i in range(0, len(pcm), 2048):
            self.mic.send(frame(self.seq, pcm[i:i + 2048]))
            self.seq += 1
        for _ in range(2):
            self.mic.send(frame(self.seq, b"", channels=0, n=8))
            self.seq += 1

    def test_question_and_answer(self):
        faces = Server(self, {("POST", "/push"): js({"sent_to": 1})})
        self.begin(orb_hub={"url": faces.url, "push_key": "example-push-key"})
        self.connect()
        self.say("Turn on the lamp")
        until(lambda: len(self.play.get()) and len(self.play.sound) >= 44100 * 2 * .75, "enough sound for the orb to start")
        self.assertEqual(self.hub.home.view()["Lamp"], "On")
        self.assertGreater(max(samples(self.play.sound)), 3000)
        until(lambda: any(b'"speaking"' in s[2] for s in faces.seen), "the glow")
        self.assertEqual(faces.seen[-1][3]["Authorization"], "Bearer example-push-key")
        self.assertIn(b'"rooms": ["orb1"]', faces.seen[-1][2])
        self.assertEqual(self.hub.setup()["orbs"][0]["mic"], True)
        self.assertNotIn(KEY.hex(), str(self.hub.setup()))

    def test_old_and_forged_messages_do_nothing(self):
        self.begin()
        self.connect()
        got = []
        self.orb.session.feed = lambda pcm: got.append(len(pcm))
        for m in (frame(5, bytes(2048)), frame(5, bytes(2048)), frame(4, bytes(2048)), frame(6, bytes(2048), b"x" * 32), frame(7, bytes(2048))):
            self.mic.send(m)
        until(lambda: len(got) >= 2)
        self.mic.frame(9, b"")
        self.assertEqual(self.mic.raw()[0], 10)
        self.assertEqual(got, [2048, 2048])

    def test_wrong_keys(self):
        self.begin()
        for path in ("/mic?id=nobody", "/mic", "/play?speaker=office&key=wrong", "/play?speaker=office", "/play?speaker=x&key=example-voice-key"):
            self.assertEqual(Client(self.port, path).status, 403, path)

    def test_a_new_connection_replaces_the_old_one(self):
        self.begin()
        self.connect()
        old = self.mic
        self.connect()
        self.assertIsNone(old.get())
        self.say("Turn on the lamp")
        until(lambda: self.hub.home.view()["Lamp"] == "On")

    def test_flush_when_interrupted(self):
        self.begin()
        self.connect()
        self.say("Tell me a long story")
        until(lambda: self.play.get() and self.play.sound)
        self.orb.session.interrupt()
        self.assertEqual(self.play.wait("flush"), {"type": "flush"})
