import array
import math
import struct
import unittest

from spark_voice import demo
from spark_voice.audio import RATE, BadSound, Ear, Resampler, Trim, loudness, read_wav, resample, to_bytes, wav, WavReader


def tone(hz, secs, rate=RATE, size=8000):
    return array.array("h", (int(size * math.sin(2 * math.pi * hz * i / rate)) for i in range(int(rate * secs))))


def noise(secs, size):
    x, out = 1, array.array("h")
    for _ in range(int(RATE * secs)):
        x = x * 1103515245 + 12345 & 0x7FFFFFFF
        out.append(int((x / 0x7FFFFFFF * 2 - 1) * size))
    return out


class Rates(unittest.TestCase):
    def test_keeps_pitch_length_and_loudness(self):
        for old, new in ((48000, 16000), (44100, 16000), (24000, 44100), (22050, 16000), (8000, 16000), (24000, 16000)):
            with self.subTest(old=old, new=new):
                a = tone(440, .5, old)
                b = resample(a, old, new)
                self.assertAlmostEqual(len(b) / new, .5, delta=.001)
                self.assertGreater(demo.strength(b, 440, new), .97)
                self.assertAlmostEqual(loudness(b) / loudness(a), 1, delta=.03)

    def test_in_pieces_is_the_same_as_at_once(self):
        a = tone(300, .4, 24000)
        for new in (44100, 16000, 24000):
            r, out = Resampler(24000, new), array.array("h")
            for i in range(0, len(a), 777):
                out.extend(r.add(a[i:i + 777]))
            whole = resample(a, 24000, new)
            self.assertLess(len(whole) - len(out), new / 10 + 1)
            self.assertLess(max(abs(x - y) for x, y in zip(out, whole)), 900)      # a click at a seam would be thousands


class Wav(unittest.TestCase):
    def test_there_and_back(self):
        a = tone(440, .1)
        self.assertEqual(read_wav(wav(to_bytes(a), 22050)), (a, 22050))

    def test_kinds(self):
        stereo = struct.pack("<4h", 100, 300, -100, -300)
        head = lambda kind, ch, bits, body, extra=b"": b"RIFF\0\0\0\0WAVEfmt " + struct.pack("<IHHIIHH", 16 + len(extra), kind, ch, 24000, 0, 0, bits) + extra + b"LIST\x03\0\0\0abc\0data" + struct.pack("<I", len(body)) + body      # noqa: E731
        self.assertEqual(list(read_wav(head(1, 2, 16, stereo))[0]), [200, -200])
        self.assertEqual(list(read_wav(head(3, 1, 32, struct.pack("<4f", 0, 1, -2, float("nan"))))[0]), [0, 32767, -32767, 0])
        self.assertEqual(list(read_wav(head(0xFFFE, 1, 16, struct.pack("<h", 5), b"\x16\0\x10\0\0\0\0\0\x01\0" + bytes(14)))[0]), [5])

    def test_while_it_arrives_with_a_made_up_length(self):
        a = tone(440, .1)
        for size in (0, 0xFFFFFFFF, 0x7FFFFFFF):
            data = bytearray(wav(to_bytes(a), 24000))
            data[40:44] = struct.pack("<I", size)
            r, out = WavReader(), array.array("h")
            for i in range(0, len(data), 7):
                out.extend(r.add(bytes(data[i:i + 7])))
            self.assertEqual((out, r.rate), (a, 24000))

    def test_what_follows_the_sound_is_not_sound(self):
        self.assertEqual(len(read_wav(wav(bytes(20), 16000) + b"LIST\x04\0\0\0abcd")[0]), 10)

    def test_damaged(self):
        good = wav(bytes(20), 16000)
        for bad in (b"", b"RIFF", b"ID3 this is an mp3", good[:30], good[:20] + b"\x55\0" + good[22:], good[:22] + b"\0\0" + good[24:]):
            with self.assertRaises(BadSound):
                read_wav(bad)


class Trimming(unittest.TestCase):
    def test_the_silence_around_a_sentence(self):
        rate, silent = 24000, lambda s: array.array("h", bytes(2 * int(24000 * s)))      # noqa: E731
        whole = silent(.35) + tone(300, .5, rate) + silent(.3) + tone(300, .5, rate) + silent(.6)
        for size in (100000, 2400, 777):
            t, out = Trim(rate, .25), array.array("h")
            for i in range(0, len(whole), size):
                out.extend(t.add(whole[i:i + size]))
            out.extend(t.rest())
            self.assertAlmostEqual(len(out) / rate, .02 + .5 + .3 + .5 + .25, delta=.012 if size != 777 else .03)      # the pause in the middle stays
            self.assertGreater(loudness(out[int(rate * .03):int(rate * .1)]), 3000)

    def test_nothing_but_silence(self):
        t = Trim(24000, .25)
        self.assertEqual((len(t.add(array.array("h", bytes(48000)))), len(t.rest())), (0, 0))


class Listening(unittest.TestCase):
    def run_ear(self, *parts, strict=False, size=640):
        data, ear = b"".join(to_bytes(p) for p in parts), Ear()
        return [(w, v) for i in range(0, len(data), size) for w, v in ear.add(data[i:i + size], strict) if w != "peek"]

    def test_a_sentence(self):
        words = demo.tone_phrase(demo.PHRASES[0])
        for size in (640, 2048, 333):
            got = self.run_ear(noise(1, 40), words, noise(1, 40), size=size)
            self.assertEqual([w for w, _ in got], ["start", "end"])
            said = len(got[1][1]) / 2 / RATE
            self.assertTrue(len(words) / RATE + .25 < said < len(words) / RATE + .85, said)      # all of it, and a little before

    def test_short_noises_and_quiet_do_not_count(self):
        self.assertEqual(self.run_ear(noise(1, 40), noise(.06, 20000), noise(1, 40)), [])
        self.assertEqual(self.run_ear(noise(3, 150)), [])

    def test_a_fan_stops_counting(self):
        got = self.run_ear(noise(1, 40), noise(6, 1500))
        self.assertEqual([w for w, _ in got], ["start", "end"])
        words = demo.tone_phrase(demo.PHRASES[0])
        got = self.run_ear(noise(4, 1500), words, noise(1.2, 1500))
        self.assertEqual([w for w, _ in got][-2:], ["start", "end"])

    def test_a_peek_at_every_gap_and_none_inside_a_word(self):
        ear, words, seen = Ear(), noise(.4, 9000), []
        for part in (noise(1, 40), words, noise(.06, 40), words, noise(.2, 40), words, noise(1, 40)):
            pcm = to_bytes(part)
            for i in range(0, len(pcm), 640):
                seen += ear.add(pcm[i:i + 640])
        self.assertEqual([w for w, _ in seen], ["start", "peek", "peek", "end"])      # 0.06 s is a consonant, 0.2 s may be the end, and wasn't
        self.assertTrue(seen[3][1].startswith(seen[2][1]))
        self.assertAlmostEqual((len(seen[3][1]) - len(seen[2][1])) / 2 / RATE, .24, delta=.001)
        self.assertTrue(ear.peeked)

    def test_breaths_in_a_sentence_do_not_end_it(self):
        words = noise(.5, 9000)
        for gap in (.1, .2, .3):
            self.assertEqual([w for w, _ in self.run_ear(noise(1, 40), words, noise(gap, 40), words, noise(gap, 40), words, noise(1, 40))], ["start", "end"], gap)

    def test_strict_takes_more(self):
        self.assertEqual(self.run_ear(noise(1, 40), noise(.14, 9000), noise(1, 40), strict=True), [])
        self.assertEqual(len(self.run_ear(noise(1, 40), noise(.14, 9000), noise(1, 40))), 2)
        self.assertEqual(len(self.run_ear(noise(1, 40), demo.tone_phrase(demo.PHRASES[0]), noise(1, 40), strict=True)), 2)


class Demo(unittest.TestCase):
    def test_every_phrase_is_recognized(self):
        for p in demo.PHRASES:
            self.assertEqual(demo.which_phrase(to_bytes(demo.tone_phrase(p))), p)
            mixed = array.array("h", (int(a * .4) + b for a, b in zip(demo.tone_phrase(p), noise(2, 500))))
            self.assertEqual(demo.which_phrase(to_bytes(mixed)), p)

    def test_other_sound_is_not_a_phrase(self):
        for a in (noise(1, 9000), tone(440, 1), tone(697, 1), demo.hum("Hello there, how are you?", 16000), array.array("h")):
            self.assertIsNone(demo.which_phrase(to_bytes(a)))

    def test_the_home(self):
        h = demo.Home()
        for ask, answer, key, value in (("Turn on the lamp", "The lamp is on.", "Lamp", "On"), ("make it warmer", "The heat is set to 72 degrees.", "Heat", "72°F"), ("Set the heat to 65", "The heat is set to 65 degrees.", "Heat", "65°F"),
                                        ("unlock the door", "The front door is unlocked.", "Front door", "Unlocked"), ("Is the front door locked?", "The front door is unlocked.", "Front door", "Unlocked"),
                                        ("Turn everything off", "Everything is off, and the heat is down to 66.", "Lamp", "Off"), ("Tell me a long story", demo.STORY, "Lamp", "Off")):
            self.assertEqual((h.answer(ask), h.view()[key]), (answer, value))
        self.assertRegex(h.answer("What time is it?"), r"^It's \d{1,2}:\d\d [AP]M\.$")
