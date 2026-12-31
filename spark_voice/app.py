"""Puts the pieces together: settings, the three engines, the live connections, the orbs, and the Setup page's requests."""
import base64
import importlib.util
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import config, demo, llm, net, stt, tts, web
from .audio import RATE, BadSound, read_wav, resample, samples, to_bytes, wav
from .orb import Orb
from .session import Session, one_turn
from .ws import Closed

# where these programs answer unless told otherwise
USUAL = [(11434, "Ollama"), (1234, "LM Studio"), (8080, "llama.cpp or whisper.cpp"), (8000, "vLLM or Speaches"), (8880, "Kokoro"), (8091, "Qwen3-TTS"), (5000, "Piper")]
IDLE = 240                                                   # seconds


class Hub:
    def __init__(self, folder, is_demo=False):
        self.file, self.demo = Path(folder) / "voice.yaml", is_demo
        self.home, self.lock, self.live = demo.Home(), threading.RLock(), set()
        config.check(config.load(self.file))                 # a mistake in the file is told at the start, in the demo too
        self.conf = config.check({} if is_demo else config.load(self.file))
        self.used = 0.0
        self.build()
        self.orbs = {o["id"]: Orb(o, self.engines, self.conf["talk"], self.conf["orb_hub"], self.ready) for o in self.conf["orbs"]}

    # ---- engines ----
    def make(self, part, p, cloud):
        if part == "brain":
            return llm.make(p, self.home, cloud)
        return (stt if part == "ears" else tts).ENGINES[p["engine"]](p)

    def build(self):
        c = self.conf
        self.now = tuple(self.make(part, c[part], c["cloud_brain"]) for part in ("ears", "brain", "voice"))
        self.used = 0.0
        self.ready()

    def ready(self):
        """Wakes engines that may be asleep: at the start, and when somebody talks after a long silence (Ollama puts a model away after 5 minutes)."""
        if time.monotonic() - self.used < IDLE and self.used:
            return
        self.used = time.monotonic()
        for part, engine in zip(("ears", "brain", "voice"), self.now):
            if self.conf[part]["engine"] != "demo" and not getattr(engine, "cloud", False):      # nothing goes to the internet unasked
                threading.Thread(target=self._warm, args=(part, engine), daemon=True, name="warm").start()

    @staticmethod
    def _warm(part, engine):
        try:
            if part == "brain":                              # the first word is enough: the model is loaded and has read its instructions
                cancel = net.Cancel()
                next(iter(engine.reply([{"role": "user", "content": "Hi"}], cancel)), None)
                cancel.set()
            elif part == "voice":
                for _ in engine.speak("Ready.", net.Cancel()):
                    pass
            else:
                engine.hear(bytes(RATE * 2), net.Cancel())
        except net.Cancelled:
            pass
        except net.EngineError as e:                         # said again on the page when it is needed
            print("%s: %s" % (config.NAMES[part], e), flush=True)

    def engines(self):
        self.used = time.monotonic()
        return self.now

    def about(self):
        ears, brain, voice = self.now
        c = self.conf
        return {"type": "engines", "ears": ears.label, "brain": brain.label, "voice": voice.label, "cloud": brain.cloud, "demo": [p for p in ("ears", "brain", "voice") if c[p]["engine"] == "demo"],
                "phrases": demo.PHRASES if c["ears"]["engine"] == "demo" else [], "home": self.home.view() if c["brain"]["engine"] == "demo" else None, "pause_ms": c["talk"]["pause_ms"]}

    def tell(self, m):
        for ws in list(self.live):
            ws.send(m)

    # ---- talking ----
    def talk(self, r):
        """GET /api/live: one live conversation (docs/PROTOCOL.md)."""
        try:
            rate = int(r.arg("rate") or 0)
        except ValueError:
            rate = -1
        if rate and not 8000 <= rate <= 48000:
            raise web.Error(400, "rate is a number from 8000 to 48000")
        ws, playing = r.websocket(), [0]

        def event(m):
            ws.send(m)
            if m["type"] == "say" and self.conf["brain"]["engine"] == "demo":
                self.tell({"type": "home", "home": self.home.view()})

        def sound(pcm, hz):
            if playing[0] != hz:
                playing[0] = hz
                ws.send({"type": "audio", "rate": hz})
            ws.send(pcm)

        s = Session(self.engines, event, sound, r.arg("barge_in") != "0", [r.arg("wake")] if r.arg("wake") else (), self.conf["talk"]["pause_ms"], rate or None, ready=self.ready)
        ws.send(self.about())
        ws.send({"type": "state", "state": s.state, "turn": 0})
        self.live.add(ws)
        try:
            while True:
                m = ws.receive()
                if isinstance(m, bytes):
                    s.feed(m)
                    continue
                try:
                    m = json.loads(m)
                    what = m.get("type")
                except (ValueError, AttributeError):
                    what = None
                if what == "text" and isinstance(m.get("text"), str) and m["text"].strip():
                    s.say(m["text"].strip())
                elif what == "listen":
                    s.listen(cut=m.get("keep") is not True)
                elif what in ("stop", "end", "interrupt", "forget"):
                    getattr(s, what)()
                else:
                    ws.send({"type": "error", "turn": 0, "text": "unknown message"})
        except Closed:
            pass
        finally:
            self.live.discard(ws)
            s.close()

    def turn(self, r):
        """POST /api/turn: one question, one answer. Sound (WAV, or audio/l16;rate=16000) or {"text": "..."}."""
        pcm = text = None
        if isinstance(r.body, bytes):
            try:
                if "l16" in r.kind or "pcm" in r.kind:
                    m = re.search(r"rate=(\d+)", r.kind)
                    a, rate = samples(r.body), int(m.group(1)) if m else RATE
                    if not 4000 <= rate <= 192000:
                        raise BadSound("rate is a number from 4000 to 192000")
                else:
                    a, rate = read_wav(r.body)
            except BadSound as e:
                raise web.Error(400, str(e)) from None
            pcm = to_bytes(resample(a, rate, RATE))
        else:
            text = r.body.get("text")
            if not isinstance(text, str) or not text.strip():
                raise web.Error(400, 'send sound, or {"text": "your question"}')
        want = r.arg("want", "both")
        try:
            out, sound, rate = one_turn(self.now, pcm, text and text.strip(), speak=want != "text")
        except net.EngineError as e:
            raise web.Error(502, str(e)) from None
        self.tell({"type": "home", "home": self.home.view()}) if self.conf["brain"]["engine"] == "demo" else None
        if want == "wav":
            return wav(to_bytes(sound), rate or RATE), "audio/wav"
        if want != "text":
            out["wav"] = base64.b64encode(wav(to_bytes(sound), rate or RATE)).decode()
        return out

    def phrase(self, r):
        """The sound of a sample phrase, as the demo's ears know it."""
        if r.arg("text") not in demo.PHRASES:
            raise web.Error(404, "not a sample phrase")
        return wav(to_bytes(demo.tone_phrase(r.arg("text"))), RATE), "audio/wav"

    # ---- the orb ----
    def orb_mic(self, r):
        orb = self.orbs.get(r.arg("id"))
        if not orb:                                          # its frames are signed, so the name alone opens nothing
            raise web.Error(403, "unknown orb id")
        orb.microphone(r.websocket())

    def orb_play(self, r):
        import hmac
        orb = next((o for o in self.orbs.values() if o.room == r.arg("speaker")), None)
        if not orb or not hmac.compare_digest((r.arg("key") or "").encode(), orb.conf["voice_key"].encode()):
            raise web.Error(403, "unknown room or wrong key")
        orb.speaker(r.websocket())

    # ---- setup ----
    def setup(self, r=None):
        c = self.conf
        parts = {part: {**{k: v for k, v in c[part].items() if k != "key"}, "has_key": bool(c[part].get("key"))} for part in ("ears", "brain", "voice")}
        file = str(self.file)
        home = str(Path.home())
        return {**parts, "cloud_brain": c["cloud_brain"], "talk": c["talk"], "demo": self.demo, "file": "~" + file[len(home):] if file.startswith(home) else file, "saved": self.file.exists(),
                "faster_whisper": importlib.util.find_spec("faster_whisper") is not None, "orbs": [o.view() for o in self.orbs.values()]}

    def part(self, r):
        """The part of the settings a request is about, checked, with the stored key filled in when the address is the same."""
        part, p = r.body.get("part"), r.body.get("settings")
        if part not in config.ENGINES or not isinstance(p, dict):
            raise web.Error(400, "which part?")
        old = self.conf[part]
        if not p.get("key") and old.get("key") and p.get("url") and net.split_ok(p["url"]) == net.split_ok(old.get("url")):
            p = {**p, "key": old["key"]}
        try:
            return part, config.check_part(part, p, self.conf["cloud_brain"])
        except config.ConfigError as e:
            raise web.Error(400, str(e)) from None

    def test(self, r):
        part, p = self.part(r)
        engine = self.make(part, p, self.conf["cloud_brain"])
        try:
            if part != "voice":
                return {"say": engine.check()}
            line, sound, rate = tts.checked(engine)
            return {"say": line, "wav": base64.b64encode(wav(to_bytes(sound), rate)).decode()}
        except net.EngineError as e:
            return {"error": str(e)}

    def options(self, r):
        """The models or voices a server offers, for the lists on the Setup page."""
        part, p = r.body.get("part"), dict(r.body.get("settings") or {})
        if part == "brain":
            p["model"] = p.get("model") or "?"
        r.body["settings"] = p
        part, p = self.part(r)
        engine = self.make(part, p, self.conf["cloud_brain"])
        try:
            names = engine.voices() if hasattr(engine, "voices") else engine.models() if hasattr(engine, "models") else llm.OpenAIHttp({**p}).models()
        except net.EngineError as e:
            return {"names": [], "error": str(e)}
        return {"names": names}

    def save(self, r):
        with self.lock:
            stored = config.load(self.file)
            b = r.body
            if "cloud_brain" in b:
                on = b["cloud_brain"] is True
                if on and b.get("understood") is not True:
                    raise web.Error(400, "say that you understand where your words go")
                new = {"cloud_brain": on}
                if not on and self.now[1].cloud:
                    new["brain"] = {"engine": "demo"}         # off means off: the cloud brain is let go at once
            else:
                part, p = self.part(r)
                new = {part: p}
            try:
                conf = config.check({**self.conf, **new})
                if self.demo:                                # the demo leaves the rest of your file as it is
                    config.check({**stored, **new, **({} if "cloud_brain" in new else {"cloud_brain": conf["cloud_brain"]})})
            except config.ConfigError as e:
                raise web.Error(400, str(e)) from None
            stored.update(new)
            if conf["cloud_brain"]:
                stored["cloud_brain"] = True
            else:
                stored.pop("cloud_brain", None)
            try:
                config.save(self.file, stored)
            except OSError as e:
                raise web.Error(500, "Couldn't save %s (%s)." % (self.file.name, e.strerror or e)) from None
            self.conf = conf
            self.build()
        self.tell(self.about())
        return self.setup()

    def find(self, r):
        """Looks for speech and chat programs on this computer. Nothing beyond 127.0.0.1 is asked."""
        with ThreadPoolExecutor(len(USUAL)) as pool:
            found = [x for xs in pool.map(lambda pn: look(*pn), USUAL) for x in xs]
        if importlib.util.find_spec("faster_whisper"):
            found.insert(0, {"part": "ears", "engine": "faster_whisper", "model": "base.en", "name": "Whisper in this app"})
        return {"found": found}


def look(port, name):
    """What answers at this port, as ready-made settings."""
    url, out = "http://127.0.0.1:%d" % port, []

    def get(path):
        try:
            with net.ask(url + path, timeout=2) as a:
                return a.all(1_000_000)
        except net.EngineError:
            return b""

    def parsed(raw):
        try:
            return json.loads(raw)
        except ValueError:
            return None
    o = parsed(get("/v1/models"))
    ids = [m["id"] for m in o["data"] if isinstance(m, dict) and isinstance(m.get("id"), str)] if isinstance(o, dict) and isinstance(o.get("data"), list) else []
    for id in ids:
        low = id.lower()
        if re.search(r"embed|rerank|bge-|clip", low):
            continue
        if re.search(r"whisper|parakeet|asr|transcri", low):
            out.append({"part": "ears", "engine": "whisper_http", "url": url, "model": id, "name": name})
        elif re.search(r"tts|kokoro|piper|speech", low):
            out.append({"part": "voice", "engine": "speech_http", "url": url, "model": id, "name": name})
        else:
            out.append({"part": "brain", "engine": "openai_http", "url": url, "model": id, "name": name})
    if not ids and port == 5000 and isinstance(parsed(get("/voices")), (dict, list)):
        out.append({"part": "voice", "engine": "piper_http", "url": url, "name": "Piper"})
    if not ids and port == 8080 and b"whisper" in get("/").lower():
        out.append({"part": "ears", "engine": "whisper_cpp", "url": url, "name": "whisper.cpp"})
    return out


def build(hub):
    site = web.App("Spark Voice", Path(__file__).resolve().parent / "web")
    site.route("GET", "/api/live", hub.talk)
    site.route("POST", "/api/turn", hub.turn, sound=True)
    site.route("GET", "/api/phrase", hub.phrase)
    site.route("GET", "/api/setup", hub.setup)
    for name in ("test", "options", "save", "find"):
        site.route("POST", "/api/setup/" + name, getattr(hub, name))
    site.route("GET", "/mic", hub.orb_mic, own_key=True)
    site.route("GET", "/play", hub.orb_play, own_key=True)
    return site
