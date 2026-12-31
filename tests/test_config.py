import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from spark_voice import config
from spark_voice.config import ConfigError

ORB = {"id": "orb1", "room": "office", "key": "0" * 64, "voice_key": "example-voice-key"}


class File(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.f = Path(t.name) / "sub" / "voice.yaml"

    def test_the_example_is_valid(self):
        c = config.check(config.load(Path(__file__).resolve().parent.parent / "voice.example.yaml"))
        self.assertEqual((c["ears"]["engine"], c["brain"]["engine"], c["voice"]["engine"], c["cloud_brain"]), ("faster_whisper", "openai_http", "speech_http", False))
        self.assertEqual(c["orbs"][0]["room"], "office")

    def test_there_and_back(self):
        c = {"ears": {"engine": "whisper_http", "url": "http://127.0.0.1:8000", "language": "no"}, "brain": {"engine": "openai_http", "url": "http://127.0.0.1:1", "model": 'odd: "name" # 1', "instructions": "two\nlines"},
             "voice": {"engine": "speech_http", "url": "http://127.0.0.1:2", "speed": 1.25}, "talk": {"pause_ms": 500, "wake": ["hey spark", "computer"]}, "orbs": [ORB], "note": "mine"}
        config.save(self.f, c)
        self.assertEqual(config.load(self.f), c)
        config.save(self.f, {})
        self.assertEqual(config.load(self.f), {})
        self.assertIn("computer", self.f.with_name("voice.yaml.bak").read_text())
        if sys.platform != "win32":
            self.assertEqual(stat.S_IMODE(os.stat(self.f).st_mode), 0o600)

    def test_other_yaml_readers_agree(self):
        try:
            import yaml
        except ImportError:
            self.skipTest("PyYAML is not installed")
        c = {"a": {"b": ["x: y", "no", "1", "it's", 'q"q', "#"]}, "orbs": [ORB, {**ORB, "n": 1.5, "t": True}]}
        self.assertEqual(yaml.safe_load(config.dump(c)), c)
        self.assertEqual(config.parse(config.dump(c)), c)

    def test_no_file_is_fine_and_a_strange_one_is_not(self):
        self.assertEqual(config.check(config.load(self.f))["brain"], {"engine": "demo"})
        self.f.parent.mkdir()
        self.f.write_bytes(b"\xff\xfe\x00")
        with self.assertRaises(ConfigError):
            config.load(self.f)
        self.f.write_text("ears:\n\tengine: demo")
        with self.assertRaisesRegex(ConfigError, "line 2"):
            config.load(self.f)

    def test_the_key_is_made_once(self):
        k = config.lan_key(self.f.parent)
        self.assertEqual(k, config.lan_key(self.f.parent))
        self.assertGreaterEqual(len(k), 24)


class Check(unittest.TestCase):
    def test_mistakes_are_named(self):
        U = "http://127.0.0.1:1"
        for c, words in (([], "example"), ({"ears": {"engine": "x"}}, "ears: engine is one of demo"), ({"ears": "x"}, "ears: should hold"), ({"ears": {"engine": "whisper_http"}}, "Ears needs an address"),
                         ({"brain": {"engine": "openai_http", "url": U}}, "name of a model"), ({"voice": {"engine": "speech_http", "url": U, "speed": 9}}, "speed is a number"), ({"voice": {"engine": "speech_http", "url": U, "voice": ["a"]}}, "should be text"),
                         ({"cloud_brain": "yes"}, "true or false"), ({"talk": {"pause_ms": 50}}, "pause_ms"), ({"talk": {"wake": 5}}, "wake"), ({"orbs": [{"id": "a"}]}, "orb 1 needs"), ({"orbs": [{**ORB, "key": "1"}]}, "64 digits"),
                         ({"orbs": [{**ORB, "voice_key": "short"}]}, "voice_key"), ({"orbs": [ORB, {**ORB, "id": "b"}]}, "own room"), ({"orbs": [{**ORB, "barge_in": "x"}]}, "barge_in")):
            with self.assertRaisesRegex(ConfigError, words):
                config.check(c)

    def test_internet_addresses(self):
        away = [(2, 1, 6, "", ("203.0.114.1", 443))]         # privacy-gate: ok made-up public address
        U = "https://ai.example"
        with mock.patch("socket.getaddrinfo", return_value=away):
            for cloud in (False, True):
                for part, engine in (("ears", "whisper_http"), ("voice", "speech_http")):
                    with self.assertRaisesRegex(ConfigError, "own network"):
                        config.check({"cloud_brain": cloud, part: {"engine": engine, "url": U}})
            brain = {"engine": "openai_http", "url": U, "model": "m"}
            with self.assertRaisesRegex(ConfigError, "switch on the cloud brain"):
                config.check({"brain": brain})
            self.assertEqual(config.check({"cloud_brain": True, "brain": brain})["brain"], brain)
            with self.assertRaisesRegex(ConfigError, "https://"):
                config.check({"cloud_brain": True, "brain": {**brain, "url": "http://ai.example"}})
        with mock.patch("socket.getaddrinfo", side_effect=OSError):      # the other computer is off: not a mistake in the file
            config.check({"brain": brain})
