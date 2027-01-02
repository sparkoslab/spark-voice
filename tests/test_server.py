import base64
import http.client
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from spark_voice import config, web
from spark_voice.audio import read_wav, to_bytes, wav
from spark_voice.demo import PHRASES, tone_phrase

from .pretend import SILENCE, Client, Server, beeps, chat, js, start

ROOT = Path(__file__).resolve().parent.parent


class Base(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.folder = Path(t.name)

    def ask(self, method, path, body=None, head=None, host=None, kind="application/json"):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        h = {"Host": "localhost:%d" % self.port if host is None else host, **({"X-Spark": "1", "Content-Type": kind} if method == "POST" else {}), **(head or {})}
        c.request(method, path, json.dumps(body).encode() if isinstance(body, dict) else body, {k: v for k, v in h.items() if v is not None})
        r = c.getresponse()
        raw = r.read()
        c.close()
        self.head = r.headers
        return r.status, json.loads(raw) if r.headers.get("Content-Type") == "application/json" else raw


class Http(Base):
    def test_the_page_and_its_rules(self):
        start(self, self.folder)
        code, page = self.ask("GET", "/")
        self.assertEqual(code, 200)
        csp = self.head["Content-Security-Policy"]
        self.assertIn("default-src 'self'", csp)
        self.assertIn("ws://localhost:%d" % self.port, csp)
        for f in re.findall(r'(?:src|href)="([^"]+)"', page.decode()):
            self.assertNotIn("//", f)                        # nothing from elsewhere
            self.assertEqual(self.ask("GET", "/" + f)[0], 200, f)
        for bad in ("/../app.py", "/%2e%2e/app.py", "/nothing", "/web", "//etc/passwd"):
            self.assertEqual(self.ask("GET", bad)[0], 404, bad)

    def test_strangers(self):
        start(self, self.folder)
        for host in ("evil.example", "localhost.evil.example", "a b", "x';script-src *", ""):
            self.assertEqual(self.ask("GET", "/api/setup", host=host)[0], 403, host)
        self.assertEqual(self.ask("POST", "/api/turn", {"text": "hi"}, {"X-Spark": None})[0], 403)
        self.assertEqual(self.ask("GET", "/api/setup", host="[::1]:%d" % self.port)[0], 200)

    def test_one_turn_with_sound(self):
        start(self, self.folder)
        a = tone_phrase("Turn on the lamp", 48000)
        for body, kind in ((beeps("Turn on the lamp"), "audio/l16;rate=16000"), (wav(to_bytes(a), 48000), "audio/wav")):
            code, o = self.ask("POST", "/api/turn", body, kind=kind)
            self.assertEqual((code, o["heard"], o["reply"]), (200, "Turn on the lamp", "The lamp is on."))
            sound, rate = read_wav(base64.b64decode(o["wav"]))
            self.assertTrue(rate == 24000 and len(sound) > 12000)
            self.assertEqual(set(o["ms"]), {"ears", "brain", "voice", "total"})
        code, raw = self.ask("POST", "/api/turn?want=wav", {"text": "what time is it"})
        self.assertEqual((code, self.head["Content-Type"], raw[:4]), (200, "audio/wav", b"RIFF"))
        self.assertNotIn("wav", self.ask("POST", "/api/turn?want=text", {"text": "hi"})[1])
        self.assertIn("I heard 0.5 seconds of sound", self.ask("POST", "/api/turn?want=text", b"\x00\x10" * 8000, kind="audio/l16")[1]["reply"])

    def test_wrong_turns(self):
        start(self, self.folder)
        for body, kind, words in ((b"ID3", "audio/wav", "stops too early"), (b"x" * 50, "audio/wav", "not a WAV"), (bytes(4), "audio/l16;rate=1", "rate"), ({}, "application/json", "send sound"), ({"text": 5}, "application/json", "send sound"), (b"[", "application/json", "not JSON"), (b"[]", "application/json", "JSON object")):
            code, o = self.ask("POST", "/api/turn", body, kind=kind)
            self.assertEqual(code, 400)
            self.assertIn(words, o["error"])
        self.assertEqual(self.ask("POST", "/api/turn", head={"Content-Length": "99999999"})[0], 413)
        self.assertEqual(self.ask("GET", "/api/phrase?text=nope")[0], 404)


class Live(Base):
    def test_a_conversation_by_sound(self):
        start(self, self.folder)
        c = Client(self.port, "/api/live")
        self.addCleanup(c.close)
        about = c.wait("engines")
        self.assertEqual((about["phrases"], about["cloud"], about["home"]["Lamp"]), (PHRASES, False, "Off"))
        c.send({"type": "listen"})
        c.talk(beeps("Turn on the lamp") + SILENCE)
        self.assertEqual(c.wait("heard")["text"], "Turn on the lamp")
        self.assertEqual(c.wait("home")["home"]["Lamp"], "On")
        self.assertEqual(c.wait("audio")["rate"], 24000)
        c.wait("done")
        self.assertGreater(len(c.sound), 24000)
        c.send({"type": "text", "text": "tell me a long story"})
        c.wait("state", state="speaking")
        c.talk(beeps("What time is it?"))
        self.assertEqual(c.wait("interrupted")["why"], "voice")
        c.sound = b""
        c.talk(SILENCE)
        self.assertEqual(c.wait("heard")["text"], "What time is it?")
        self.assertEqual(c.sound, b"")

    def test_messages_it_does_not_know(self):
        start(self, self.folder)
        c = Client(self.port, "/api/live?rate=16000")
        self.addCleanup(c.close)
        for bad in (5, {"type": "x"}, {"type": "text"}, {"type": "close"}, {"type": "text", "text": " "}):
            c.send(bad)
            c.wait("error")
        c.frame(1, b"not json")
        c.wait("error")
        c.send({"type": "text", "text": "hello"})
        self.assertEqual(c.wait("audio")["rate"], 16000)

    def test_the_websocket_itself(self):
        start(self, self.folder)
        c = Client(self.port, "/api/live")
        self.addCleanup(c.close)
        c.wait("state")
        c.frame(9, b"ping")
        self.assertEqual(c.raw(), (10, b"ping"))
        m = json.dumps({"type": "text", "text": "hello"}).encode()
        c.frame(1, m[:5], last=False)
        c.frame(9, b"")
        c.frame(0, m[5:9], last=False)
        c.frame(0, m[9:])
        self.assertEqual(c.raw(), (10, b""))
        self.assertEqual(c.wait("heard")["text"], "hello")
        c.send(bytes(70000))                                 # the long kind of length
        c.frame(8, b"\x03\xe8")
        while c.get() is not None:                           # it says goodbye and hangs up
            pass

    def test_broken_frames_end_the_connection(self):
        start(self, self.folder)
        for breaks in (lambda c: c.frame(1, b"{}", mask=False), lambda c: c.s.sendall(b"\x82\xff" + b"\x00\x00\x00\x00\x7f\x00\x00\x00"), lambda c: c.frame(0, b"x"), lambda c: c.frame(3, b"x"), lambda c: c.frame(1, b"\xff\xff"), lambda c: c.frame(9, b"x", last=False)):
            c = Client(self.port, "/api/live")
            breaks(c)
            while c.get() is not None:
                pass
            c.close()
        self.assertEqual(self.ask("GET", "/api/setup")[0], 200)

    def test_other_pages_can_not_connect(self):
        start(self, self.folder)
        for head, code in (({"Origin": "http://evil.example"}, 403), ({"Origin": "null"}, 403), ({"Host": "evil.example"}, 403), ({"Origin": "http://localhost:%d" % self.port}, 101), ({"Sec-WebSocket-Version": "8"}, 400), ({"Sec-WebSocket-Key": "x"}, 400)):
            c = Client(self.port, "/api/live", head)
            self.assertEqual(c.status, code, head)
            c.close()
        self.assertEqual(self.ask("GET", "/api/live")[0], 400)
        self.assertEqual(Client(self.port, "/api/live?rate=5").status, 400)


class Lan(Base):
    @unittest.skipUnless(shutil.which("openssl"), "openssl is not installed")
    def test_key_and_https(self):
        start(self, self.folder, lan=True, key="secret-key-of-the-test")
        self.assertRegex(self.said, r"https://[\d.]+:%d/\?k=secret-key-of-the-test" % self.port)
        self.assertEqual(self.ask("GET", "/")[0], 303)       # the page moves to https, with its key
        self.ask("GET", "/?k=secret-key-of-the-test")
        self.assertEqual(self.head["Location"], "https://localhost:%d/?k=secret-key-of-the-test" % self.port)
        for path in ("/api/setup", "/api/setup?k=wrong", "/api/live"):
            self.assertEqual(self.ask("GET", path)[0], 401, path)
        self.assertEqual(self.ask("POST", "/api/turn", {"text": "hi"})[0], 401)
        self.assertEqual(self.ask("POST", "/api/turn?want=text", {"text": "hi"}, {"Authorization": "Bearer secret-key-of-the-test"})[0], 200)
        self.assertEqual(Client(self.port, "/api/live").status, 401)
        import ssl
        ctx = ssl.create_default_context(cafile=str(self.folder / "voice-cert.pem"))      # the certificate is right for this name
        c = http.client.HTTPSConnection("localhost", self.port, timeout=20, context=ctx)
        c.request("GET", "/?k=secret-key-of-the-test")
        r = c.getresponse()
        r.read()
        cookie = r.headers["Set-Cookie"]
        self.assertEqual((r.status, r.headers["Location"]), (303, "./"))
        for flag in ("HttpOnly", "SameSite=Strict", "Secure"):
            self.assertIn(flag, cookie)
        c.request("GET", "/", headers={"Cookie": cookie.split(";")[0]})
        r = c.getresponse()
        self.assertEqual((r.status, b"Spark Voice" in r.read()), (200, True))
        c.close()
        w = Client(self.port, "/api/live", {"Cookie": cookie.split(";")[0]}, tls=True)
        self.addCleanup(w.close)
        w.send({"type": "listen"})
        w.talk(beeps("Turn on the lamp") + SILENCE)          # reading and writing at once, encrypted
        w.wait("done")
        self.assertGreater(len(w.sound), 24000)
        if sys.platform != "win32":
            self.assertEqual(os.stat(self.folder / "voice-cert.key").st_mode & 0o077, 0)
        made = (self.folder / "voice-cert.pem").read_bytes()
        names = {"localhost", "127.0.0.1", web.lan_address()}
        web.home_made_certificate(self.folder, names)
        self.assertEqual(made, (self.folder / "voice-cert.pem").read_bytes())      # made once
        web.home_made_certificate(self.folder, names | {"box.local"})
        self.assertNotEqual(made, (self.folder / "voice-cert.pem").read_bytes())

    def test_without_openssl(self):
        with mock.patch("shutil.which", return_value=None):
            start(self, self.folder, lan=True, key="k" * 20)
        self.assertIn("can type but not talk", self.said)
        self.assertEqual(self.ask("GET", "/")[0], 401)


class Setup(Base):
    def test_save_from_the_demo(self):
        s = Server(self, {("POST", "/v1/chat/completions"): chat(["Real answer."]), ("GET", "/v1/models"): js({"data": [{"id": "small"}, {"id": "big"}]})})
        config.save(self.folder / "voice.yaml", {"talk": {"pause_ms": 900}, "note": "mine"})
        start(self, self.folder)
        c = Client(self.port, "/api/live")
        self.addCleanup(c.close)
        brain = {"engine": "openai_http", "url": s.url, "model": "small", "key": "my-key"}
        self.assertEqual(self.ask("POST", "/api/setup/options", {"part": "brain", "settings": {"engine": "openai_http", "url": s.url}})[1]["names"], ["small", "big"])
        self.assertIn("Real answer.", self.ask("POST", "/api/setup/test", {"part": "brain", "settings": brain})[1]["say"])
        self.assertNotIn("brain", config.load(self.folder / "voice.yaml"))      # trying is not saving
        code, o = self.ask("POST", "/api/setup/save", {"part": "brain", "settings": brain})
        self.assertEqual((code, o["brain"]["model"], o["brain"]["has_key"]), (200, "small", True))
        self.assertNotIn("my-key", json.dumps(o) + json.dumps(self.ask("GET", "/api/setup")[1]))
        self.assertEqual(config.load(self.folder / "voice.yaml"), {"talk": {"pause_ms": 900}, "note": "mine", "brain": brain})
        self.assertEqual(c.wait("engines", brain="small")["demo"], ["ears", "voice"])
        c.send({"type": "text", "text": "hi"})               # in use at once, also on pages that were open
        self.assertEqual(c.wait("say")["text"], "Real answer.")
        self.ask("POST", "/api/setup/save", {"part": "brain", "settings": {"engine": "openai_http", "url": s.url, "model": "big"}})
        self.assertEqual(config.load(self.folder / "voice.yaml")["brain"]["key"], "my-key")      # same place: the key stays
        self.ask("POST", "/api/setup/save", {"part": "brain", "settings": {"engine": "openai_http", "url": "http://127.0.0.1:9", "model": "big"}})
        self.assertNotIn("key", config.load(self.folder / "voice.yaml")["brain"])                # another place never gets it

    def test_the_voice_test_can_be_heard(self):
        start(self, self.folder)
        o = self.ask("POST", "/api/setup/test", {"part": "voice", "settings": {"engine": "demo"}})[1]
        self.assertIn("seconds of speech", o["say"])
        self.assertGreater(len(read_wav(base64.b64decode(o["wav"]))[0]), 9000)
        o = self.ask("POST", "/api/setup/test", {"part": "voice", "settings": {"engine": "speech_http", "url": "http://127.0.0.1:9"}})[1]
        self.assertIn("nothing is running at 127.0.0.1:9", o["error"])

    def test_the_cloud_switch(self):
        real, away = socket.getaddrinfo, [(2, 1, 6, "", ("203.0.114.1", 443))]      # privacy-gate: ok made-up public address
        fake = lambda host, *a, **k: away if host == "ai.example" else real(host, *a, **k)      # noqa: E731
        brain = {"engine": "openai_http", "url": "https://ai.example", "model": "m", "key": "k"}
        with mock.patch("socket.getaddrinfo", side_effect=fake):
            start(self, self.folder, demo=False)
            save = lambda b: self.ask("POST", "/api/setup/save", b)      # noqa: E731
            code, o = save({"part": "brain", "settings": brain})
            self.assertEqual(code, 400)
            self.assertIn("switch on the cloud brain", o["error"])
            self.assertEqual(save({"cloud_brain": True})[0], 400)            # not without "I understand"
            self.assertFalse(self.hub.conf["cloud_brain"])
            self.assertEqual(save({"cloud_brain": True, "understood": True})[0], 200)
            self.assertEqual(save({"part": "voice", "settings": {"engine": "speech_http", "url": "https://ai.example"}})[0], 400)
            self.assertEqual(save({"part": "brain", "settings": brain})[0], 200)
            self.assertTrue(self.hub.about()["cloud"])
            o = save({"cloud_brain": False})[1]
            self.assertEqual((o["brain"]["engine"], o["cloud_brain"], self.hub.about()["cloud"]), ("demo", False, False))
            self.assertNotIn("cloud_brain", config.load(self.folder / "voice.yaml"))

    def test_find(self):
        s = Server(self, {("GET", "/v1/models"): js({"data": [{"id": "qwen3:8b"}, {"id": "nomic-embed"}, {"id": "Systran/faster-whisper-small"}, {"id": "kokoro"}]})})
        port = int(s.url.rsplit(":", 1)[1])
        start(self, self.folder)
        with mock.patch("spark_voice.app.USUAL", [(port, "Pretend"), (9, "Nobody")]), mock.patch("importlib.util.find_spec", return_value=None):
            found = self.ask("POST", "/api/setup/find", {})[1]["found"]
        self.assertEqual([(f["part"], f["engine"], f["model"]) for f in found], [("brain", "openai_http", "qwen3:8b"), ("ears", "whisper_http", "Systran/faster-whisper-small"), ("voice", "speech_http", "kokoro")])

    def test_find_piper_and_whisper_cpp(self):
        from spark_voice.app import look
        p = Server(self, {("GET", "/voices"): js({"a": {}})})
        w = Server(self, {("GET", "/"): lambda h, b: (200, "text/html", b"<title>Whisper.cpp Server</title>")})
        with mock.patch("spark_voice.app.net.ask", side_effect=lambda url, **k: ASK(url.replace("127.0.0.1:5000", p.url[7:]).replace("127.0.0.1:8080", w.url[7:]), **k)):
            self.assertEqual([x["engine"] for x in look(5000, "Piper") + look(8080, "x")], ["piper_http", "whisper_cpp"])


from spark_voice.net import ask as ASK      # noqa: E402  the real one, for the test above


class Command(Base):
    def run_it(self, *args):
        return subprocess.Popen([sys.executable, "-m", "spark_voice", "--folder", str(self.folder), *args], cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def test_starts_fast(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        t = time.time()
        p = self.run_it("--demo", "--port", str(port))
        try:
            self.assertEqual(p.stdout.readline(), "Spark Voice is running. Open http://localhost:%d\n" % port)
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            c.request("GET", "/")
            self.assertEqual(c.getresponse().status, 200)
            self.assertLess(time.time() - t, 2)
            c.close()
        finally:
            p.terminate()
            p.communicate(timeout=10)
        self.assertEqual(list(self.folder.iterdir()), [])    # the demo leaves nothing behind

    def test_port_in_use(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            s.listen()
            port = s.getsockname()[1]
            out, err = (p := self.run_it("--demo", "--port", str(port))).communicate(timeout=20)
        self.assertEqual((p.returncode, out), (1, ""))
        self.assertRegex(err, r"^Port %d is already in use, maybe by another copy of Spark Voice\. Try: python3 -m spark_voice --demo --port \d+\n$" % port)

    def test_a_mistake_in_the_file(self):
        (self.folder / "voice.yaml").write_text("ears:\n  engine: magic\n")
        out, err = (p := self.run_it("--port", "0")).communicate(timeout=20)
        self.assertEqual((p.returncode, err), (1, "There is a mistake in voice.yaml. ears: engine is one of demo, faster_whisper, whisper_http, whisper_cpp\n"))


class Strange(Base):
    def test_short_answers(self):
        start(self, self.folder)
        for path, code in (("/%00", 404), ("/" + "a" * 5000, 404)):
            self.assertEqual(self.ask("GET", path)[0], code)
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        for body in (b"{", b"[" * 100000, b'{"text": "\\ud800"}'):
            c.request("POST", "/api/turn", body, {"X-Spark": "1", "Content-Type": "application/json"})
            r = c.getresponse()
            self.assertEqual((r.status, json.loads(r.read())), (400, {"error": "not JSON"}))

    def test_an_empty_key_file_gets_a_new_key(self):
        f = self.folder / "voice.key"
        for left in ("", "abc"):                             # what a full disk or a crash can leave behind: an empty key would let everybody in
            f.write_text(left)
            key = config.lan_key(self.folder)
            self.assertGreaterEqual(len(key), 24)
            self.assertEqual(config.lan_key(self.folder), key)
        if sys.platform != "win32":
            self.assertEqual(f.stat().st_mode & 0o777, 0o600)
