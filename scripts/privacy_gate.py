#!/usr/bin/env python3
"""Privacy gate: look for personal things in a repo before the world sees it. Works on any git repo, needs only Python.

    python3 scripts/privacy_gate.py                       this repo: every file, and everything ever committed
    python3 scripts/privacy_gate.py ../other --words ~/my-words.txt

It finds home and VPN addresses, public IP addresses, email addresses, home folders, keys and tokens, hardware addresses, network names
and passwords, and data hidden in pictures. It can't know your name or street: put those in a text file outside the repo, one per
line, and pass it with --words. A line in the repo that ends with `privacy-gate: ok` and a reason is skipped, unless one of your own words is on it.

Exit code 0: nothing found. 1: something found. 2: it couldn't check."""
import argparse
import gzip
import ipaddress
import re
import subprocess
import sys
from pathlib import Path

RULES = [(name, re.compile(rx)) for name, rx in {
    "home folder": r"(?:/Users/|/home/|[A-Z]:\\Users\\)(?!you\b|user\b|me\b|runner\b)[A-Za-z][\w.-]*",
    "VPN name": r"(?i)\b[\w-]+\.ts\.net\b|\btail[0-9a-f]{5,}\b",
    "private key": r"-----BEGIN [A-Z ]*PRIVATE KEY",
    "ssh key": r"\bssh-(?:rsa|ed25519) AAAA[\w+/=]{20,}",
    "token": r"\b(?:sk|pk|rk)[-_](?:live_|proj-|ant-)?[A-Za-z0-9_-]{20,}|\bhf_[A-Za-z0-9]{20,}|\bgh[pousr]_[A-Za-z0-9]{20,}|\bgithub_pat_\w{20,}|\bAKIA[0-9A-Z]{16}\b|\bAIza[\w-]{30,}|\bxox[abprs]-[\w-]{10,}|\beyJ[\w-]{15,}\.eyJ[\w-]{15,}",
    "hardware address": r"(?i)(?<![0-9a-f:])(?:[0-9a-f]{2}:){5}[0-9a-f]{2}(?![0-9a-f:])",
    "network name or password": r"(?i)\b(?:ssid|psk|wpa_passphrase|wifi_pass(?:word)?)\b[\"']?\s*[:=]\s*[\"']?(?!your|my-|example|\"\"|'')[^\s\"',;]{3,}",
}.items()]
IP = re.compile(r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w]|\.\d)")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[A-Za-z][\w-]*)+")
EXAMPLES = {"192.168.1.50"}                                        # the made-up home address used in our guides
DOCS = [ipaddress.ip_network(n) for n in ("192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24")]        # reserved for documentation
OK_MAIL = re.compile(r"(?i)@(?:[\w.-]+\.)?(?:example|test|invalid|localhost)$|@example\.(?:com|org|net)$|(?:^|[+.])noreply@|@users\.noreply\.github\.com$|^git@")
PICTURE = (b"Exif\0", b"eXIf", b"tEXt", b"iTXt", b"zTXt", b"http://ns.adobe.com", b"Photoshop 3.0")
WAIVER = re.compile(r"privacy-gate: ok \S+")


def address(text):
    try:
        ip = ipaddress.ip_address(text)
    except ValueError:
        return None
    if text in EXAMPLES or ip.is_loopback or ip.is_unspecified or ip.is_multicast or ip.packed[0] in (0, 255) or any(ip in n for n in DOCS):
        return None
    return "public IP address" if ip.is_global else "home or VPN address"


def scan(data, words=()):
    """[(line number, what, the text)] for one file's bytes."""
    if data[:2] == b"\x1f\x8b":
        try:
            data = gzip.decompress(data)
        except (OSError, EOFError):
            pass
    hits = []
    if data[:3] == b"\xff\xd8\xff" or data[:8] == b"\x89PNG\r\n\x1a\n" or data[8:12] == b"WEBP":
        hits += [(0, "data hidden in a picture", tag.decode("latin-1").strip("\0")) for tag in PICTURE if tag in data]
        for w in words:
            if w.lower().encode() in data.lower():
                hits.append((0, "one of your words", w))
        return hits
    for n, line in enumerate(data.decode("utf-8", "replace").splitlines(), 1):
        low = line.lower()
        hits += [(n, "one of your words", w) for w in words if w.lower() in low]
        if WAIVER.search(line):
            continue
        hits += [(n, name, m.group()) for name, rx in RULES for m in rx.finditer(line)]
        hits += [(n, address(m.group()), m.group()) for m in IP.finditer(line) if address(m.group())]
        hits += [(n, "email address", m.group()) for m in EMAIL.finditer(line) if not OK_MAIL.search(m.group())]
    return hits


def git(repo, *args, feed=None):
    p = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, input=feed)
    if p.returncode:
        raise RuntimeError(p.stderr.decode("utf-8", "replace").strip() or "git failed")
    return p.stdout


def blobs(repo):
    """(name, bytes) of every version of every file ever committed."""
    names = {}
    for line in git(repo, "rev-list", "--all", "--objects").decode("utf-8", "replace").splitlines():
        sha, _, name = line.partition(" ")
        if name:
            names[sha] = name
    out, at = git(repo, "cat-file", "--batch", feed="\n".join(names).encode() + b"\n") if names else b"", 0
    while at < len(out):
        end = out.index(b"\n", at)
        sha, kind, size = out[at:end].decode().split()
        body = out[end + 1:end + 1 + int(size)]
        at = end + int(size) + 2
        if kind == "blob":
            yield names[sha], body


def check(repo, words=(), history=True):
    """(hits, files looked at, commits looked at)"""
    repo, hits, files, commits = Path(repo), [], 0, 0
    tracked = git(repo, "ls-files", "-z", "--cached", "--others", "--exclude-standard").decode("utf-8", "replace").split("\0")
    for name in filter(None, tracked):
        f = repo / name
        hits += [("file name", name, 0, *h[1:]) for h in scan(name.encode(), words)]
        if f.is_file() and not f.is_symlink():
            files += 1
            hits += [("file", name, *h) for h in scan(f.read_bytes(), words)]
    if history:
        for name, body in blobs(repo):
            hits += [("history", name, *h) for h in scan(body, words)]
            hits += [("history file name", name, 0, *h[1:]) for h in scan(name.encode(), words)]
        for entry in git(repo, "log", "--all", "--format=%h %an <%ae> %cn <%ce>%n%B%x00").decode("utf-8", "replace").split("\0"):
            if entry.strip():
                commits += 1
                hits += [("commit", entry.strip().split()[0], *h) for h in scan(entry.strip().encode(), words)]
    return list(dict.fromkeys(hits)), files, commits


def main(argv=None):
    p = argparse.ArgumentParser(description="Look for personal things in a git repo before it goes public.")
    p.add_argument("repo", nargs="?", default=str(Path(__file__).resolve().parent.parent))
    p.add_argument("--words", metavar="FILE", help="your own private words, one per line; keep this file outside the repo")
    p.add_argument("--no-history", action="store_true", help="only the files as they are now")
    a = p.parse_args(argv)
    try:
        words = [w.strip() for w in Path(a.words).expanduser().read_text(encoding="utf-8").splitlines() if w.strip() and not w.startswith("#")] if a.words else []
        hits, files, commits = check(a.repo, words, not a.no_history)
    except (OSError, RuntimeError) as e:
        print("Couldn't check: %s" % e, file=sys.stderr)
        return 2
    for where, name, line, what, text in hits:
        print("%s %s%s: %s: %s" % (where, name, ":%d" % line if line else "", what, text if what not in ("token", "private key") else text[:8] + "..."))
    print("privacy gate: %d hits in %d files and %d commits%s" % (len(hits), files, commits, ", %d private words" % len(words) if words else ""))
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())
