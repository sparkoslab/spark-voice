"""The voice: a sentence in, sound out. Every adapter has

    speak(text, cancel) -> yields (samples, rate) pieces as they are ready, or raises EngineError

No voice recordings come with this app. You pick one of the voices that come with your speech server. Text to be spoken only ever goes to
this computer or your own network."""
import time

from . import demo, net
from .audio import BadSound, WavReader, samples
from .net import EngineError


class Demo:
    """Hums. It shows when and how long an answer is spoken, and nobody will mistake it for a person."""
    label = "Demo"

    def __init__(self, conf=None):
        self.speed = (conf or {}).get("speed") or 1.0

    def speak(self, text, cancel):
        cancel.check()
        yield demo.hum(text, 24000, self.speed), 24000


def read_sound(a, raw_rate):
    """Turns a server's answer into samples while it arrives."""
    reader, got = None, False
    raw = "pcm" in a.type or "l16" in a.type
    left = b""
    for piece in a.pieces():
        if raw and reader is None and not (left + piece).startswith(b"RIFF"[:len(left + piece)]):
            left += piece
            n = len(left) & ~1
            got = got or n > 0
            yield samples(left[:n]), raw_rate
            left = left[n:]
            continue
        if reader is None:
            reader, raw, piece, left = WavReader(), False, left + piece, b""
        try:
            s = reader.add(piece)
        except BadSound as e:
            raise EngineError("%s (it sent %s)" % (e, a.type or "something unnamed")) from None
        if s:
            got = True
            yield s, reader.rate
    if not got:
        raise EngineError("it answered without any sound")


class SpeechHttp:
    """Any text-to-speech server with the OpenAI address /v1/audio/speech: Kokoro-FastAPI, Qwen3-TTS on vLLM-Omni, Speaches, LocalAI."""

    def __init__(self, conf):
        self.url, self.model, self.key = conf.get("url"), conf.get("model") or "", conf.get("key") or ""
        self.voice, self.speed, self.language, self.rate = conf.get("voice") or "", conf.get("speed"), conf.get("language") or "", conf.get("rate") or 24000
        self.label = self.voice or self.model.rsplit("/", 1)[-1] or "Speech server"

    def speak(self, text, cancel):
        body = {"model": self.model, "input": text, "voice": self.voice, "speed": self.speed, "language": self.language, "response_format": "wav"}
        with net.ask(net.join(self.url, "/v1/audio/speech"), {k: v for k, v in body.items() if v not in (None, "")}, self.key, cancel=cancel) as a:
            yield from read_sound(a, self.rate)

    def voices(self):
        with net.ask(net.join(self.url, "/v1/audio/voices"), key=self.key, timeout=8) as a:
            o = a.json()
        found = o.get("voices") if isinstance(o, dict) else o
        names = [v if isinstance(v, str) else (v.get("id") or v.get("name")) if isinstance(v, dict) else None for v in found or []]
        return [n for n in names if isinstance(n, str)]


class PiperHttp:
    """Piper's own small server (python3 -m piper_tts.http_server). Older versions answer at / instead of /synthesize."""

    def __init__(self, conf):
        self.url, self.voice, self.speed, self.old = conf.get("url"), conf.get("voice") or "", conf.get("speed") or 0, False
        self.label = self.voice or "Piper"

    def speak(self, text, cancel):
        body = {"text": text}
        if self.voice:
            body["voice"] = self.voice
        if self.speed:
            body["length_scale"] = round(1 / self.speed, 3)
        try:
            a = net.ask(net.join(self.url, "/" if self.old else "/synthesize"), body, cancel=cancel)
        except EngineError as e:
            if self.old or getattr(e, "status", 0) not in (404, 405):
                raise
            a = net.ask(net.join(self.url, "/"), body, cancel=cancel)
            self.old = True
        with a:
            yield from read_sound(a, 22050)

    def voices(self):
        with net.ask(net.join(self.url, "/voices"), timeout=8) as a:
            o = a.json()
        return sorted(v for v in o if isinstance(v, str)) if isinstance(o, (dict, list)) else []


def checked(engine):
    """Speaks one sentence. -> a line for the Setup page, the sound, its rate"""
    t, sound, first, hz = time.time(), samples(b""), None, 0
    for s, rate in engine.speak("Hello from Spark Voice.", net.Cancel()):
        first, hz = first or time.time() - t, rate
        sound.extend(s)
    return "%.1f seconds of speech, first sound after %d ms." % (len(sound) / hz, first * 1000), sound, hz


ENGINES = {"demo": Demo, "speech_http": SpeechHttp, "piper_http": PiperHttp}
