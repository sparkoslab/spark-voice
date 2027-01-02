"""voice.yaml: reading, checking and writing it. No package needed.

This reads the plain part of YAML that a settings file uses: names, values, lists and comments, indented with spaces. Anything fancier
gets an error with the line number instead of a guess. What it writes is ordinary YAML that any other YAML reader understands."""
import json
import os
import re
import secrets
import shutil
from pathlib import Path

TOP = """# Spark Voice settings. The app writes this file when you use Setup, and you can edit it by hand while the app is stopped.
# Comments you add yourself are lost the next time the app saves. The version before that is always in voice.yaml.bak.
"""


class ConfigError(Exception):
    pass


# ---- reading ----
def uncomment(s):
    quote, i = "", 0
    while i < len(s):
        c = s[i]
        if quote:
            if c == "\\" and quote == '"':
                i += 1
            elif c == quote:
                quote = ""
        elif c in "\"'" and (i == 0 or s[i - 1] in " :-[{,"):
            quote = c
        elif c == "#" and (i == 0 or s[i - 1] == " "):
            return s[:i]
        i += 1
    return s


def scalar(s, n):
    if s[0] in '"[{':
        try:
            return json.loads(s)
        except ValueError:
            raise ConfigError("line %d: can't read %s" % (n, s)) from None
    if s[0] == "'":
        if len(s) < 2 or s[-1] != "'":
            raise ConfigError("line %d: a quote is missing" % n)
        return s[1:-1].replace("''", "'")
    if s[0] in "|>&*!%@`" or s.startswith(("- ", "? ")):
        raise ConfigError("line %d: put this value in quotes" % n)
    if s in ("true", "false", "null", "~"):
        return {"true": True, "false": False}.get(s)
    if re.fullmatch(r"-?(0|[1-9]\d*)", s):
        return int(s)
    if re.fullmatch(r"-?\d+\.\d+", s):
        return float(s)
    return s


PAIR = re.compile(r"""("(?:[^"\\]|\\.)*"|'(?:[^']|'')*'|[^\s"'\-\[{#][^:]*?|-[^\s:][^:]*?)\s*:(?:\s+(.*))?$""")


def parse(text):
    lines = []
    for n, raw in enumerate(text.lstrip("\ufeff").splitlines(), 1):
        s = uncomment(raw).rstrip()
        if not s.strip() or s == "---":
            continue
        lead = s[:len(s) - len(s.lstrip())]
        if "\t" in lead:
            raise ConfigError("line %d: indent with spaces, not tabs" % n)
        lines.append((len(lead), s.strip(), n))
    if not lines:
        return {}
    value, rest = block(lines, 0, lines[0][0])
    if rest < len(lines):
        raise ConfigError("line %d: the indentation doesn't line up" % lines[rest][2])
    return value


def block(lines, i, indent):
    """The list or the group of names that starts at line i. Returns it and the first line after it."""
    if lines[i][1] == "-" or lines[i][1].startswith("- "):
        out = []
        while i < len(lines) and lines[i][0] == indent and (lines[i][1] == "-" or lines[i][1].startswith("- ")):
            _, s, n = lines[i]
            item = s[1:].strip()
            if not item:
                if i + 1 < len(lines) and lines[i + 1][0] > indent:
                    value, i = block(lines, i + 1, lines[i + 1][0])
                else:
                    value, i = None, i + 1
            elif item[0] not in "[{" and PAIR.match(item):     # "- name: x": a group whose first line shares the dash's line
                inner = indent + len(s) - len(item)
                lines[i] = (inner, item, n)
                value, i = block(lines, i, inner)
            else:
                value, i = scalar(item, n), i + 1
            out.append(value)
        return out, i
    out = {}
    while i < len(lines) and lines[i][0] == indent:
        _, s, n = lines[i]
        m = PAIR.match(s)
        if not m:
            raise ConfigError('line %d: expected "name: value"' % n)
        key = m.group(1) if m.group(1)[0] not in "\"'" else scalar(m.group(1), n)
        if key in out:
            raise ConfigError('line %d: "%s" is there twice' % (n, key))
        if m.group(2):
            out[key], i = scalar(m.group(2).strip(), n), i + 1
            continue
        i += 1
        deeper = i < len(lines) and (lines[i][0] > indent or lines[i][0] == indent and lines[i][1].startswith("- "))
        if deeper:
            out[key], i = block(lines, i, lines[i][0])
        else:
            out[key] = None
    return out, i


# ---- writing ----
def dump(value, indent=0):
    pad, out = "  " * indent, []
    name = lambda k: k if re.fullmatch(r"[A-Za-z_]\w*", k) and k.lower() not in ("true", "false", "null", "yes", "no", "on", "off", "y", "n") else quote(k)      # noqa: E731
    pairs = value.items() if isinstance(value, dict) else [(None, v) for v in value]
    for k, v in pairs:
        head = pad + ("- " if k is None else name(k) + ":")
        if isinstance(v, (dict, list)) and v:
            inner = dump(v, indent + 1)
            out.append(head + inner[len(pad) + 2:] if k is None else head + "\n" + inner)
        else:
            out.append(head + (" " if k is not None else "") + (quote(v) if isinstance(v, str) else json.dumps(v)) + "\n")
    return "".join(out)


def quote(s):
    """JSON's quoting is also YAML's, as long as the few characters YAML doesn't allow are escaped."""
    return re.sub("[\x7f-\x9f\u2028\u2029\ufeff\ufffe\uffff\ud800-\udfff]", lambda m: "\\u%04x" % ord(m.group()), json.dumps(s, ensure_ascii=False))


def write(path, text):
    """All or nothing, readable only by you. The file before this one is kept as .bak."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    new = path.with_name(path.name + ".new")
    with open(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    if path.exists():
        shutil.copy2(path, path.with_name(path.name + ".bak"))
    os.replace(new, path)


# ---- the settings themselves ----
ENGINES = {"ears": ("demo", "faster_whisper", "whisper_http", "whisper_cpp"), "brain": ("demo", "openai_http"), "voice": ("demo", "speech_http", "piper_http")}
FIELDS = {"ears": ("url", "model", "language", "key", "device", "compute_type"), "brain": ("url", "model", "key", "instructions"),
          "voice": ("url", "model", "voice", "language", "speed", "rate", "key")}
NEEDS_URL = ("whisper_http", "whisper_cpp", "openai_http", "speech_http", "piper_http")
NAMES = {"ears": "Ears", "brain": "Brain", "voice": "Voice"}
CLOUD = ("This brain is on the internet. Everything you say would be sent there as text. If you want that, switch on the cloud brain first "
         "(cloud_brain: true).")


def check_part(part, p, cloud=False):
    """One of ears, brain, voice, tidied. Raises ConfigError with a line for the person."""
    from .net import EngineError, is_home, split
    name = NAMES[part]
    if p is None:
        p = {}
    if not isinstance(p, dict):
        raise ConfigError("%s: should hold an engine and its settings" % part)
    engine = p.get("engine") or "demo"
    if engine not in ENGINES[part]:
        raise ConfigError("%s: engine is one of %s" % (part, ", ".join(ENGINES[part])))
    out = {"engine": engine}
    for k in FIELDS[part]:
        v = p.get(k)
        if v in (None, ""):
            continue
        if k in ("speed", "rate"):
            low, high = (.25, 4) if k == "speed" else (8000, 48000)       # what speech servers and players accept
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not low <= v <= high:
                raise ConfigError("%s: %s is a number from %s to %s" % (part, k, low, high))
        elif not isinstance(v, (str, int, float)) or isinstance(v, bool):
            raise ConfigError("%s: %s should be text" % (part, k))
        else:
            v = str(v).strip()
        out[k] = v
    if engine in NEEDS_URL:
        try:
            split(out.get("url"))
        except EngineError as e:
            raise ConfigError("%s %s" % (name, e)) from None
        if part == "brain" and not out.get("model"):
            raise ConfigError("Brain needs the name of a model")
        # a name that can't be looked up right now (the other computer is off) is not a mistake in the settings; every request is checked again
        if not is_home(out["url"]) and resolves(out["url"]):
            if part != "brain":
                raise ConfigError("%s has to be on this computer or your own network. This address is on the internet" % name)
            if not cloud:
                raise ConfigError(CLOUD)
            if not out["url"].lower().startswith("https://"):
                raise ConfigError("Brain: a cloud address has to start with https://, or anyone on the way could read along")
    return out


def resolves(url):
    from .net import EngineError, look_up, split
    try:
        u, port = split(url)
        look_up(u.hostname, port, True)
        return True
    except EngineError:
        return False


def check(c):
    """All settings, tidied and complete."""
    if not isinstance(c, dict):
        raise ConfigError("voice.yaml should look like voice.example.yaml")
    cloud = c.get("cloud_brain") or False
    if not isinstance(cloud, bool):
        raise ConfigError("cloud_brain is true or false")
    out = {"cloud_brain": cloud, **{part: check_part(part, c.get(part), cloud) for part in ENGINES}}
    talk = c.get("talk") or {}
    if not isinstance(talk, dict):
        raise ConfigError("talk: should hold pause_ms and wake")
    pause = talk.get("pause_ms", 340)
    if isinstance(pause, bool) or not isinstance(pause, int) or not 200 <= pause <= 5000:
        raise ConfigError("talk: pause_ms is a whole number from 200 to 5000 (shorter cuts words in half)")
    out["talk"] = {"pause_ms": pause, "wake": phrases(talk.get("wake", "hey spark"))}
    orbs, seen = c.get("orbs") or [], set()
    if not isinstance(orbs, list):
        raise ConfigError("orbs: should be a list, one entry per orb, each starting with a dash")
    out["orbs"] = []
    for i, o in enumerate(orbs, 1):
        if not isinstance(o, dict) or not isinstance(o.get("id"), str) or not isinstance(o.get("room"), str):
            raise ConfigError("orb %d needs an id and a room, the same as ORB_ID and ORB_ROOM in its config.h" % i)
        if not re.fullmatch(r"[0-9a-fA-F]{64}", str(o.get("key") or "")):
            raise ConfigError("orb %s: key is the 64 digits of ORB_KEY in its config.h (in quotes)" % o["id"])
        if not re.fullmatch(r"[\w-]{16,}", str(o.get("voice_key") or "")):
            raise ConfigError("orb %s: voice_key is ORB_VOICE_KEY in its config.h, at least 16 letters and digits (in quotes)" % o["id"])
        if o["id"] in seen or o["room"] in {x["room"] for x in out["orbs"]}:
            raise ConfigError("orb %s: every orb needs its own id and its own room" % o["id"])
        if not isinstance(o.get("barge_in", False), bool):
            raise ConfigError("orb %s: barge_in is true or false" % o["id"])
        seen.add(o["id"])
        out["orbs"].append({**o, "wake": phrases(o["wake"]) if o.get("wake") else None})
    hub = c.get("orb_hub") or {}
    if not isinstance(hub, dict):
        raise ConfigError("orb_hub: should hold url and push_key")
    out["orb_hub"] = {k: str(v) for k, v in hub.items() if k in ("url", "push_key") and v}
    return out


def phrases(v):
    v = [v] if isinstance(v, str) else v or []
    if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
        raise ConfigError("wake is a phrase in quotes, or a list of them")
    return [x.strip() for x in v if x.strip()]


def load(path):
    """-> what is in the file, as it is. An absent file is an empty one."""
    try:
        return parse(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except UnicodeDecodeError:
        raise ConfigError("%s is not a text file" % path) from None


def save(path, c):
    write(path, TOP + dump({k: v for k, v in c.items() if v not in (None, {}, [])}))


def lan_key(folder):
    """The key other devices need, made once and readable only by you. An empty or cut-off file (a full disk, a crash) gets a new key, because an
    empty key would let everybody in."""
    f = Path(folder) / "voice.key"
    key = f.read_text(errors="replace").strip() if f.exists() else ""
    if len(key) < 16:
        key, new = secrets.token_urlsafe(18), f.with_name(f.name + ".new")
        f.parent.mkdir(parents=True, exist_ok=True)
        with open(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as fh:
            fh.write(key)
        os.replace(new, f)
    return key
