"""Ears: sound in, words out. Every adapter has

    hear(pcm, cancel) -> text          pcm is 16 kHz, 16-bit, one channel; "" means no words in it
    check() -> a line for the Setup page, or EngineError

Sound only ever goes to this computer or your own network. There is no switch that changes that."""
import re
import threading
import time

from . import demo, net
from .audio import RATE, wav
from .net import EngineError

NOT_WORDS = re.compile(r"\[[^\]]*\]|\([^)]*\)|\*[^*]*\*|[♪♫]+")      # "[BLANK_AUDIO]", "(music)": what Whisper writes when nobody spoke


def words(text):
    text = " ".join(NOT_WORDS.sub(" ", text or "").split())
    return text if re.search(r"\w", text) else ""


class Demo:
    """Knows the sample phrases by their tones, and says so honestly when it gets anything else."""
    label = "Demo"

    def __init__(self, conf=None):
        pass

    def hear(self, pcm, cancel):
        return demo.which_phrase(pcm) or "(%.1f seconds of sound)" % (len(pcm) / 2 / RATE)

    def check(self):
        return "The demo ears only know the sample phrases."


class FasterWhisper:
    """Whisper inside this app, with the free faster-whisper package. The model has to be on this computer already: nothing is
    downloaded behind your back. `python3 -m spark_voice --get-whisper base.en` fetches it once."""

    def __init__(self, conf):
        self.name = conf.get("model") or "base.en"
        self.language, self.label = conf.get("language") or None, "Whisper " + self.name
        self.device, self.kind = conf.get("device") or "auto", conf.get("compute_type") or "default"
        self.model, self.lock = None, threading.Lock()

    def load(self):
        with self.lock:
            if self.model:
                return self.model
            try:
                from faster_whisper import WhisperModel
            except ImportError:
                raise EngineError("this needs one free package. Install it with: python3 -m pip install faster-whisper") from None
            try:
                self.model = WhisperModel(self.name, device=self.device, compute_type=self.kind, local_files_only=True)
            except Exception as e:                           # the package raises many kinds; the person needs one line either way
                if "LocalEntryNotFound" in type(e).__name__ or "snapshot" in str(e) or "local_files_only" in str(e):
                    raise EngineError("the model %s isn't on this computer yet. Fetch it once with: python3 -m spark_voice --get-whisper %s" % (self.name, self.name)) from None
                raise EngineError("Whisper couldn't start: %s" % " ".join(str(e).split())[:200]) from None
            return self.model

    def hear(self, pcm, cancel):
        model = self.load()
        import numpy
        sound = numpy.frombuffer(pcm, "<i2").astype("float32") / 32768
        with self.lock:
            cancel.check()
            parts = []
            segments, _ = model.transcribe(sound, language=self.language, beam_size=1, condition_on_previous_text=False)
            for s in segments:                               # it works while we walk through the list, so an interruption stops it here
                cancel.check()
                parts.append(s.text)
        return words("".join(parts))

    def check(self):
        t = time.time()
        self.load()
        return "Loaded in %.1f seconds." % (time.time() - t)


class WhisperHttp:
    """Any speech-to-text server with the OpenAI address /v1/audio/transcriptions (Speaches, LocalAI, vLLM), or whisper.cpp's own
    server with its /inference."""

    def __init__(self, conf):
        self.url, self.model, self.key, self.language = conf.get("url"), conf.get("model") or "", conf.get("key") or "", conf.get("language") or ""
        self.path = "/inference" if conf.get("engine") == "whisper_cpp" else "/v1/audio/transcriptions"
        self.label = "whisper.cpp" if conf.get("engine") == "whisper_cpp" else self.model.rsplit("/", 1)[-1] or "Whisper server"

    def hear(self, pcm, cancel):
        body, kind = net.form({"model": self.model, "language": self.language, "response_format": "json", "temperature": "0"}, "speech.wav", wav(pcm, RATE))
        with net.ask(net.join(self.url, self.path), body, self.key, cancel=cancel, kind=kind) as a:
            o = a.json()
        text = o.get("text") if isinstance(o, dict) else None
        if not isinstance(text, str):
            raise EngineError("it answered without any text")
        return words(text)

    def check(self):
        t = time.time()
        self.hear(bytes(RATE * 2), net.Cancel())            # one second of silence
        return "It answered in %d ms." % ((time.time() - t) * 1000)


ENGINES = {"demo": Demo, "faster_whisper": FasterWhisper, "whisper_http": WhisperHttp, "whisper_cpp": WhisperHttp}
