import json
import re
import threading
import time
import unittest
from unittest import mock

from spark_voice import llm, net, stt, tts
from spark_voice.audio import read_wav, samples, wav
from spark_voice.net import Cancel, Cancelled, EngineError

from .pretend import SILENCE, Server, chat, js

ASK = [{"role": "user", "content": "hi"}]


class Net(unittest.TestCase):
    def test_only_home_addresses(self):
        for a in ("127.0.0.1", "192.168.1.50", "::1", "fe80::1", "::ffff:127.0.0.1"):
            self.assertTrue(net.is_local(a), a)
        for a in ("203.0.114.1", "::ffff:203.0.114.1", "0.0.0.0", "224.0.0.1", "2001:4860::1"):      # privacy-gate: ok made-up public addresses
            self.assertFalse(net.is_local(a), a)

    def test_a_name_with_one_foot_on_the_internet_is_refused(self):
        both = [(2, 1, 6, "", ("127.0.0.1", 80)), (2, 1, 6, "", ("203.0.114.1", 80))]      # privacy-gate: ok made-up public address
        with mock.patch("socket.getaddrinfo", return_value=both), self.assertRaises(net.NotLocal):
            net.ask("http://two-faced.example/")

    def test_redirects_are_not_followed(self):
        s = Server(self, {("GET", "/"): lambda h, b: (302, "text/plain", b"")})
        with self.assertRaisesRegex(EngineError, "302"):
            net.ask(s.url)

    def test_plain_words_for_problems(self):
        s = Server(self, {("GET", "/key"): js({}, 401), ("GET", "/say"): js({"error": {"message": "model not found"}}, 500), ("GET", "/text"): lambda h, b: (200, "text/html", b"<html>")})
        for path, words in (("/key", "wants a key"), ("/nothing", "nothing at that address"), ("/say", "error 500: model not found")):
            with self.assertRaisesRegex(EngineError, words):
                net.ask(s.url + path)
        with self.assertRaisesRegex(EngineError, "JSON"), net.ask(s.url + "/text") as a:
            a.json()
        with self.assertRaisesRegex(EngineError, "nothing is running at 127.0.0.1:1"):
            net.ask("http://127.0.0.1:1/")
        for bad in ("", None, "ftp://x", "http://", "http://a b", "http://x:99999"):
            with self.assertRaisesRegex(EngineError, "needs an address"):
                net.ask(bad)

    def test_addresses_people_type(self):
        for typed in ("http://x:1", "http://x:1/", "http://x:1/v1", "http://x:1/v1/", "http://x:1/v1/chat/completions"):
            self.assertEqual(net.join(typed, "/v1/chat/completions"), "http://x:1/v1/chat/completions")
        self.assertEqual(net.join("https://x/api/v1", "/v1/models"), "https://x/api/v1/models")
        self.assertEqual(net.join("http://x:1/synthesize", "/synthesize"), "http://x:1/synthesize")

    def test_hanging_up(self):
        free, gone = threading.Event(), threading.Event()
        self.addCleanup(free.set)

        def slow(h, body):
            free.wait(20)
        s, c = Server(self, {("GET", "/"): slow}), Cancel()

        def run():
            try:
                net.ask(s.url, cancel=c)
            except Cancelled:
                gone.set()
        threading.Thread(target=run, daemon=True).start()
        while not s.seen:
            time.sleep(.01)
        c.set()
        self.assertTrue(gone.wait(5))                        # long before the 60 second limit
        with self.assertRaises(Cancelled):
            net.ask(s.url, cancel=c)


class Ears(unittest.TestCase):
    def test_whisper_server(self):
        s = Server(self, {("POST", "/v1/audio/transcriptions"): js({"text": " Turn on\nthe lamp. "}), ("POST", "/inference"): js({"text": "[BLANK_AUDIO]"})})
        e = stt.WhisperHttp({"engine": "whisper_http", "url": s.url + "/v1", "model": "base", "language": "en", "key": "abc"})
        self.assertEqual(e.hear(SILENCE, Cancel()), "Turn on the lamp.")
        _, _, body, head = s.seen[0]
        self.assertEqual(head["Authorization"], "Bearer abc")
        edge = head["Content-Type"].split("boundary=")[1].encode()
        parts = {p.split(b'name="')[1].split(b'"')[0].decode(): p.split(b"\r\n\r\n", 1)[1][:-2] for p in body.split(b"--" + edge)[1:-1]}
        self.assertEqual((parts["model"], parts["language"], parts["response_format"]), (b"base", b"en", b"json"))
        self.assertEqual(read_wav(parts["file"]), (samples(SILENCE), 16000))
        self.assertEqual(stt.WhisperHttp({"engine": "whisper_cpp", "url": s.url}).hear(SILENCE, Cancel()), "")
        self.assertRegex(e.check(), "answered in")

    def test_what_is_not_words(self):
        for t in ("[BLANK_AUDIO]", "(music)", " ♪♪ ", "*sighs*", "...", "", None):
            self.assertEqual(stt.words(t), "")
        self.assertEqual(stt.words(" Yes (laughs) please. "), "Yes please.")

    def test_whisper_in_the_app(self):
        class Segment:
            text = " Hello there."

        class Model:
            def __init__(self, name, **kw):
                self.kw = kw
                if name == "missing":
                    raise type("LocalEntryNotFoundError", (Exception,), {})("x")

            def transcribe(self, sound, **kw):
                assert len(sound) == 16000
                return iter([Segment, Segment]), None
        try:
            import numpy                                     # noqa: F401
        except ImportError:
            self.skipTest("numpy is not installed")
        with mock.patch.dict("sys.modules", {"faster_whisper": mock.Mock(WhisperModel=Model)}):
            e = stt.FasterWhisper({})
            self.assertEqual(e.hear(SILENCE, Cancel()), "Hello there. Hello there.")
            self.assertTrue(e.model.kw["local_files_only"])  # it may never download by itself
            c = Cancel()
            c.set()
            with self.assertRaises(Cancelled):
                e.hear(SILENCE, c)
            with self.assertRaisesRegex(EngineError, "--get-whisper missing"):
                stt.FasterWhisper({"model": "missing"}).load()
        with mock.patch.dict("sys.modules", {"faster_whisper": None}), self.assertRaisesRegex(EngineError, "pip install faster-whisper"):
            stt.FasterWhisper({}).load()


class Brains(unittest.TestCase):
    def brain(self, answers, **kw):
        self.s = Server(self, answers)
        return llm.OpenAIHttp({"url": self.s.url, "model": "small", **kw})

    def test_streaming(self):
        b = self.brain({("POST", "/v1/chat/completions"): chat(["Hel", "lo ", "<thi", "nk>hmm</th", "ink>there."])}, instructions="Be kind.")
        self.assertEqual("".join(b.reply(ASK, Cancel())), "Hello there.")
        sent = json.loads(self.s.seen[0][2])
        self.assertEqual((sent["model"], sent["stream"], sent["reasoning_effort"]), ("small", True, "none"))
        self.assertEqual(sent["messages"], [{"role": "system", "content": "Be kind."}] + ASK)
        self.assertFalse(b.cloud)

    def test_a_server_that_does_not_know_the_thinking_setting(self):
        b = self.brain({("POST", "/v1/chat/completions"): chat(["ok"], refuse_setting=True)})
        self.assertEqual("".join(b.reply(ASK, Cancel())), "ok")
        self.assertEqual("".join(b.reply(ASK, Cancel())), "ok")
        self.assertEqual(len(self.s.seen), 3)                # tried once, then never again

    def test_answers_in_one_piece_and_errors(self):
        b = self.brain({("POST", "/v1/chat/completions"): js({"choices": [{"message": {"content": "whole"}}]})})
        self.assertEqual("".join(b.reply(ASK, Cancel())), "whole")
        b = self.brain({("POST", "/v1/chat/completions"): js({"error": {"message": "model 'small' not found"}}, 404)})
        with self.assertRaisesRegex(EngineError, "not found"):
            list(b.reply(ASK, Cancel()))

        def broken(h, body):
            return 200, "text/event-stream", b'data: {"error": {"message": "out of memory"}}\n\n'
        with self.assertRaisesRegex(EngineError, "out of memory"):
            list(self.brain({("POST", "/v1/chat/completions"): broken}).reply(ASK, Cancel()))

    def test_interrupting_hangs_up(self):
        wait = threading.Event()
        self.addCleanup(wait.set)
        b, c = self.brain({("POST", "/v1/chat/completions"): chat(["One. ", "Two."], wait)}), Cancel()
        it = b.reply(ASK, c)
        self.assertEqual(next(it), "One. ")
        threading.Timer(.1, c.set).start()
        with self.assertRaises(Cancelled):
            next(it)

    def test_the_cloud_switch(self):
        away = [(2, 1, 6, "", ("203.0.114.1", 443))]         # privacy-gate: ok made-up public address
        with mock.patch("socket.getaddrinfo", return_value=away), mock.patch("socket.create_connection", side_effect=AssertionError("it connected")) as conn:
            b = llm.OpenAIHttp({"url": "https://ai.example", "model": "x", "key": "k"})
            self.assertTrue(b.cloud)
            with self.assertRaisesRegex(EngineError, "switch is off"):
                list(b.reply(ASK, Cancel()))
            b = llm.OpenAIHttp({"url": "http://ai.example", "model": "x", "key": "k"}, cloud_ok=True)
            with self.assertRaisesRegex(EngineError, "https://"):
                list(b.reply(ASK, Cancel()))
            conn.assert_not_called()
            for e in (stt.WhisperHttp({"url": "https://ai.example"}), ):
                with self.assertRaises(net.NotLocal):
                    e.hear(SILENCE, Cancel())
            for e in (tts.SpeechHttp({"url": "https://ai.example"}), tts.PiperHttp({"url": "https://ai.example"})):
                with self.assertRaises(net.NotLocal):
                    list(e.speak("hi", Cancel()))
            conn.assert_not_called()                         # sound and spoken text: never, whatever the switch says

    def test_sentences(self):
        def cut(text, n=3):
            return list(llm.sentences(text[i:i + n] for i in range(0, len(text), n)))
        self.assertEqual(cut("Dr. Smith is in. It is 72.5 degrees! \"Really?\" Yes"), ["Dr. Smith is in.", "It is 72.5 degrees!", '"Really?"', "Yes"])
        self.assertEqual(cut("At 5 p.m. it rains. OK."), ["At 5 p.m. it rains.", "OK."])
        self.assertEqual(cut("## Title\n- **one** thing\n- [two](http://x.example)\n1. three 😀"), ["Title", "one thing", "two", "three"])
        self.assertEqual(cut("今日は晴れです。明日は雨です。"), ["今日は晴れです。", "明日は雨です。"])
        long = "When the sun goes down behind the hills in the west, the lamp on the desk comes on by itself, and then it stays on until midnight."
        self.assertEqual(cut(long)[0], "When the sun goes down behind the hills")
        self.assertEqual(" ".join(cut(long)), long)
        self.assertEqual(cut("... \n 😀"), [])

    def test_the_first_words_go_out_early(self):
        def first(text):                                     # -> the first piece, and how many words had to arrive for it
            seen = []

            def arrive():
                for w in re.findall(r"\s*\S+", text):
                    seen.append(w)
                    yield w
            return next(llm.sentences(arrive())), len(seen)
        for text, want, words in (
                ("The sky looks blue because sunlight scatters off air molecules.", "The sky looks blue", 6),
                ("Pick Miso. It is short.", "Pick Miso.", 2),
                ("Boil it for ten minutes, then drain it.", "Boil it for ten minutes,", 5),
                ("Well, that depends on the weather in your town today.", "Well, that depends on the weather", 8),
                ("Season it with salt and pepper.", "Season it with salt and pepper.", 6),
                ("It costs 1,200 dollars at 3:45 today.", "It costs 1,200 dollars at 3:45 today.", 7),
                ("Ask Dr. Smith about it.", "Ask Dr. Smith about it.", 5)):
            self.assertEqual(first(text), (want, words))
            self.assertEqual(" ".join(llm.sentences(iter(text))), text)
        self.assertEqual(list(llm.sentences(["One two three four, five. Six seven eight nine, ten because eleven."])), ["One two three four, five.", "Six seven eight nine, ten because eleven."])      # only the opening is cut

    def test_does_it_sound_finished(self):
        for text in ("Turn on the lamp.", "Turn on the lamp", "What's that for?", "Stop!", "Yes.", "It's 72.", 'He said "no."'):
            self.assertTrue(llm.finished(text), text)
        for text in ("Turn on the", "Turn on the.", "I want eggs and", "I was thinking,", "Well...", "So um", "Tell her that I'll", "", "Remind me to –"):
            self.assertFalse(llm.finished(text), text)


class Voices(unittest.TestCase):
    def test_speech_server(self):
        sound = wav(bytes(range(200)), 24000)

        def slowly(h, body):
            h.send_response(200)
            h.send_header("Content-Type", "audio/wav")
            h.end_headers()
            for i in range(0, len(sound), 33):
                h.wfile.write(sound[i:i + 33])
                h.wfile.flush()
        s = Server(self, {("POST", "/v1/audio/speech"): slowly, ("GET", "/v1/audio/voices"): js({"voices": ["af_heart", {"id": "vivian"}, 5]})})
        e = tts.SpeechHttp({"url": s.url, "model": "kokoro", "voice": "af_heart", "speed": 1.1})
        got = list(e.speak("Hello.", Cancel()))
        self.assertEqual((b"".join(a.tobytes() for a, _ in got), {r for _, r in got}), (bytes(range(200)), {24000}))
        self.assertEqual(json.loads(s.seen[0][2]), {"model": "kokoro", "input": "Hello.", "voice": "af_heart", "speed": 1.1, "response_format": "wav"})
        self.assertEqual(e.voices(), ["af_heart", "vivian"])

    def test_raw_sound_and_wrong_sound(self):
        kinds = {"/a": ("audio/pcm", bytes(100)), "/b": ("audio/mpeg", b"ID3" + bytes(100)), "/c": ("audio/wav", b""), "/d": ("audio/pcm", wav(bytes(100), 8000))}
        s = Server(self, {("POST", k + "/v1/audio/speech"): (lambda h, b, v=v: (200, *v)) for k, v in kinds.items()})
        say = lambda k: list(tts.SpeechHttp({"url": s.url + k, "rate": 22050}).speak("x", Cancel()))      # noqa: E731
        self.assertEqual([(len(a), r) for a, r in say("/a")], [(50, 22050)])
        self.assertEqual([(len(a), r) for a, r in say("/d")], [(50, 8000)])
        with self.assertRaisesRegex(EngineError, "audio/mpeg"):
            say("/b")
        with self.assertRaisesRegex(EngineError, "without any sound"):
            say("/c")

    def test_piper_new_and_old(self):
        ok = lambda h, b: (200, "audio/wav", wav(bytes(100), 22050))      # noqa: E731
        for path in ("/synthesize", "/"):
            s = Server(self, {("POST", path): ok, ("GET", "/voices"): js({"en_US-b": {}, "en_US-a": {}})})
            e = tts.PiperHttp({"url": s.url, "voice": "en_US-a", "speed": 2})
            for _ in range(2):
                self.assertEqual([(len(a), r) for a, r in e.speak("Hi", Cancel())], [(50, 22050)])
            self.assertEqual(json.loads(s.seen[-1][2]), {"text": "Hi", "voice": "en_US-a", "length_scale": .5})
            self.assertEqual(e.voices(), ["en_US-a", "en_US-b"])
            self.assertEqual(len([1 for x in s.seen if x[0] == "POST"]), 2 if path == "/synthesize" else 3)

    def test_the_demo_hums(self):
        (a, rate), = tts.Demo().speak("The lamp is on.", Cancel())
        self.assertTrue(.5 < len(a) / rate < 2)
