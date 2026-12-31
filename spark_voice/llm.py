"""The brain: a conversation in, an answer out, word by word. Every adapter has

    reply(messages, cancel) -> yields pieces of text as they are thought up
    check() -> a line for the Setup page, or EngineError

It stays on your own network. A cloud brain works only when `cloud_brain: true` is in the settings, which you switch on yourself on the
Setup page. Then your words (as text, never your sound) go to that company with every sentence."""
import json
import re
import time

from . import demo, net
from .net import EngineError

INSTRUCTIONS = ("You are a voice assistant in someone's home. Your words are spoken aloud, so answer in one to three short sentences of plain "
                "speech. Start with the answer itself, in a short first sentence. No lists, no markdown, no emoji. You can't switch anything in the home or look things up on the internet. If asked to, say so.")
CLOUD_OFF = "this brain is on the internet, and the cloud brain switch is off"


class Demo:
    label, cloud = "Demo", False

    def __init__(self, conf=None, home=None):
        self.home = home or demo.Home()

    def reply(self, messages, cancel):
        text = messages[-1]["content"]
        m = re.fullmatch(r"\(([\d.]+) seconds of sound\)", text)
        out = ("I heard %s seconds of sound, so your microphone works. The demo can't make out words. Connect Whisper on the Setup page for that." % m.group(1)) if m else self.home.answer(text)
        for piece in re.findall(r"\S+\s*", out):
            cancel.check()
            yield piece

    def check(self):
        return "The demo brain runs the made-up home."


class OpenAIHttp:
    """Any chat server with the OpenAI address /v1/chat/completions: Ollama, llama.cpp, vLLM, LM Studio. Or, with the switch on, a cloud one."""
    ahead = True                                             # it only talks, so it may start on a sentence that turns out to go on
    def __init__(self, conf, home=None, cloud_ok=False):
        self.url, self.model, self.key = conf.get("url"), conf.get("model") or "", conf.get("key") or ""
        self.instructions, self.cloud_ok = conf.get("instructions") or INSTRUCTIONS, cloud_ok
        self.label, self.quiet = self.model.rsplit("/", 1)[-1] or "Chat server", True
        self.cloud = False
        try:
            self.cloud = self._away()
        except EngineError:
            pass                                             # that computer is off right now; it is looked up again with every request

    def _away(self):
        u, port = net.split(self.url)
        try:
            net.look_up(u.hostname, port)
            return False
        except net.NotLocal:
            return True

    def _ask(self, path, body=None, cancel=None, timeout=120):
        self.cloud = self._away()
        if self.cloud:
            if not self.cloud_ok:
                raise EngineError(CLOUD_OFF)
            if not self.url.lower().startswith("https://"):
                raise EngineError("a cloud address has to start with https://, or anyone on the way could read along")
        return net.ask(net.join(self.url, path), body, self.key, timeout, self.cloud, cancel)

    def models(self):
        with self._ask("/v1/models", timeout=8) as a:
            o = a.json()
        return [m["id"] for m in (o.get("data") or []) if isinstance(m, dict) and isinstance(m.get("id"), str)] if isinstance(o, dict) else []

    def reply(self, messages, cancel):
        body = {"model": self.model, "messages": [{"role": "system", "content": self.instructions}] + messages, "stream": True}
        try:
            # models that think before they speak are silent for many seconds. Local servers can switch that off with this
            a = self._ask("/v1/chat/completions", {**body, "reasoning_effort": "none"} if self.quiet and not self.cloud else body, cancel)
        except EngineError as e:
            if not (self.quiet and not self.cloud and getattr(e, "status", 0) in (400, 422)):
                raise
            a = self._ask("/v1/chat/completions", body, cancel)
            self.quiet = False                               # this server doesn't know the setting; don't ask again
        with a:
            yield from without_thoughts(json_answer(a) if "json" in a.type and "stream" not in a.type else stream(a))

    def check(self):
        t, out = time.time(), []
        for piece in self.reply([{"role": "user", "content": "Say hello in five words or fewer."}], net.Cancel()):
            out.append(piece)
        text = " ".join("".join(out).split())
        if not text:
            raise EngineError("it answered with nothing")
        return "It said \"%s\" in %.1f seconds." % (text[:120], time.time() - t)


def json_answer(a):
    o = a.json()
    try:
        yield o["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, TypeError):
        raise EngineError("it answered without any text") from None


def stream(a):
    for line in a.lines():
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if data == "[DONE]":
            return
        try:
            o = json.loads(data)
        except ValueError:
            continue
        if isinstance(o, dict) and o.get("error"):
            raise EngineError(net.complaint(data) or "it stopped with an error")
        try:
            piece = (o["choices"][0].get("delta") or {}).get("content")
        except (KeyError, IndexError, TypeError, AttributeError):
            continue                                         # a line with only statistics
        if piece:
            yield piece


def without_thoughts(pieces):
    """Drops <think> ... </think>, which some servers leave in the text. The tags may arrive in halves."""
    buf, inside = "", False
    for p in pieces:
        buf += p
        while buf:
            tag = "</think>" if inside else "<think>"
            at = buf.find(tag)
            if at >= 0:
                if not inside and at:
                    yield buf[:at]
                buf, inside = buf[at + len(tag):], not inside
                continue
            keep = next((n for n in range(min(len(tag) - 1, len(buf)), 0, -1) if tag.startswith(buf[-n:])), 0)
            out, buf = buf[:len(buf) - keep], buf[len(buf) - keep:]
            if out and not inside:
                yield out
            break
    if buf and not inside:
        yield buf


# ---- from a stream of words to sentences worth speaking ----
SHORT = re.compile(r"(?:\b(?:Mr|Mrs|Ms|Dr|St|Jr|Sr|vs|No|approx|e\.g|i\.e|a\.m|p\.m)|\b[A-Z]|(?m:^)\s*\d{1,2})\.$")
STOP = re.compile(r"[.!?…]+[\"')\]”’]*(?=\s)|[。！？]|\n+")
COMMA = re.compile(r"(?<!\d)[,;:](?=\s|$)|(?<=\d)[,;:](?=\s)|\s[–—-]+(?=\s)|—")
CLAUSE = 4                                                   # words. Shorter openings ("Well, ") sound chopped off when spoken alone
# places inside an opening where a person could take a breath as well: "The sky looks blue | because ...", "It has never been seen | by ..."
JOINT = re.compile(r"\s(?=(?:because|but|so|which|when|while|if|since|until|before|after|where|although|(and|or|in|on|at|by|for|from|with|into|about))\s)")
HANGING = set("a an the my your our their his her its this these those and or but nor so because if unless while although when whether that than as of to at for from with "
              "by in on into onto about between i i'm i'd i'll we you he she they um uh er hmm is are was were please could would should can will".split())


def finished(text):
    """Does this sound like a whole sentence? "Turn on the" does not, so the person gets more time. A wrong no costs a moment, a wrong yes interrupts."""
    text = text.rstrip(" \"')”’")
    if text.endswith(("?", "!")):
        return True
    if not text or text.endswith((",", "-", "–", "—", "…", "...", ":", ";")):
        return False
    said = re.findall(r"[^\W_]+(?:['’][^\W_]+)*", text.lower())
    return bool(said) and said[-1].replace("’", "'") not in HANGING


def sentences(pieces):
    """Yields each sentence as soon as it is complete, so speaking starts before the whole answer is there."""
    buf, first = "", True
    for p in pieces:
        buf += p
        while True:
            cut = next((m.end() for m in STOP.finditer(buf) if not SHORT.search(buf[:m.end()]) and speakable(buf[:m.end()])), None)
            if cut is None and first:
                cut = opening(buf)
            if cut is None:
                break
            out, buf = speakable(buf[:cut]), buf[cut:]
            if out:
                first = False
                yield out
    if speakable(buf):
        yield speakable(buf)


def opening(buf):
    """The person is waiting for the very first words, so they may go out before their sentence is complete. -> where to cut, or None"""
    if re.search(r"[a-z]{2}[.!?]$", buf) and not re.search(r'["“(]', buf) and not SHORT.search(buf):
        return len(buf)                                      # don't wait for the next word to see that this one was the last
    words = lambda m: len(re.findall(r"[^\W_]+(?:['’.][^\W_]+)*", speakable(buf[:m.start()])))      # noqa: E731
    return min([m.end() for m in COMMA.finditer(buf) if words(m) >= CLAUSE] + [m.end() for m in JOINT.finditer(buf) if words(m) >= (CLAUSE + 2 if m[1] else CLAUSE)], default=None)


def speakable(text):
    """Without the signs nobody says aloud: markdown, links, emoji."""
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"https?://\S+", "a link", text)
    text = re.sub(r"(?m)^\s*(?:[-*•]|#{1,6}|>|\d+\.)\s+", "", text)
    text = re.sub(r"[*_`#~|]+|[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200D]", "", text)
    text = " ".join(text.split())
    return text if re.search(r"\w", text) else ""


def make(conf, home=None, cloud_ok=False):
    return Demo(conf, home) if conf.get("engine", "demo") == "demo" else OpenAIHttp(conf, home, cloud_ok)
