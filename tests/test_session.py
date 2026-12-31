import random
import threading
import time
import unittest

from spark_voice.net import EngineError
from spark_voice.session import ALLOWED, IDLE, LISTENING, SPEAKING, THINKING, Session, addressed, one_turn

from .pretend import SILENCE, Brain, Ears, Voice, beeps, until

WORDS = beeps("Turn on the lamp")


class Talk(unittest.TestCase):
    def session(self, ears=None, brain=None, voice=None, **kw):
        self.ears, self.brain, self.voice = ears or Ears(), brain or Brain(), voice or Voice()
        self.log, self.sound = [], []
        reply = self.brain.reply

        def noted(messages, cancel):
            self.brain_at = time.monotonic()
            return reply(messages, cancel)
        if isinstance(self.brain, Brain):
            self.brain.reply = noted
        s = self.s = Session(lambda: (self.ears, self.brain, self.voice), self.log.append, lambda b, r: (self.log.append({"type": "sound"}), self.sound.append((b, r))), **kw)
        self.addCleanup(s.close)
        return s

    def states(self):
        return [m["state"] for m in self.log if m["type"] == "state"]

    def types(self):
        return [m["type"] for m in self.log if m["type"] not in ("state", "sound", "times")]

    def wait(self, what, n=1):
        return until(lambda: (lambda x: x[n - 1] if len(x) >= n else None)([m for m in self.log if m["type"] == what]), what)

    def test_a_spoken_turn(self):
        s = self.session(Ears("what time is it"), Brain("It is ", "noon. ", "Time ", "to eat."))
        s.listen()
        s.feed(WORDS + SILENCE)
        self.wait("done")
        until(lambda: s.state == LISTENING)
        self.assertEqual(self.states(), [LISTENING, THINKING, SPEAKING, LISTENING])
        self.assertEqual(self.types(), ["speech", "heard", "say", "say", "done"])
        self.assertEqual(self.voice.said, ["It is noon.", "Time to eat."])
        self.assertEqual(s.history, [{"role": "user", "content": "what time is it"}, {"role": "assistant", "content": "It is noon. Time to eat."}])
        ms = self.wait("done")["ms"]
        self.assertEqual(ms["pause"], 340)
        self.assertAlmostEqual(ms["total"], ms["pause"] + ms["ears"] + ms["brain"] + ms["voice"], delta=3)
        s.stop()
        self.assertEqual(s.state, IDLE)

    def test_a_typed_turn_and_the_memory(self):
        s = self.session()
        s.say("one")
        self.wait("done")
        s.say("two")
        self.wait("done", 2)
        self.assertEqual([m["content"] for m in self.brain.asked[1]], ["one", "Fine.", "two"])
        until(lambda: s.state == IDLE)
        s.forget()
        self.assertEqual(s.history, [])

    def test_cutting_in_while_it_speaks(self):
        s = self.session(Ears("a story", "stop"), Brain("First. ", "Second. ", "Third."), Voice(seconds=30))
        s.listen()
        s.feed(WORDS + SILENCE)
        until(lambda: s.state == SPEAKING)
        until(lambda: len([1 for m in self.log if m["type"] == "sound"]) >= 10)
        time.sleep(.3)                                       # past the moment in which it would count as going on
        before = time.monotonic()
        s.feed(WORDS[:8000])                                 # a quarter second of talking is enough
        self.assertLess(time.monotonic() - before, 2)
        cut = self.wait("interrupted")
        self.assertEqual((cut["why"], cut["again"], s.state), ("voice", False, LISTENING))
        s.feed(WORDS + SILENCE)
        self.wait("heard", 2)
        i = next(i for i, m in enumerate(self.log) if m["type"] == "interrupted")
        j = next(i for i, m in enumerate(self.log) if m["type"] == "heard" and m["turn"] == 2)
        self.assertNotIn("sound", [m["type"] for m in self.log[i:j]])      # not one bit of the old answer afterwards
        until(lambda: self.brain.asked[1:])
        self.assertEqual([m["content"] for m in self.brain.asked[1]], ["a story", "First.", "stop"])      # only what was heard
        self.assertLessEqual(sum(len(b) / 2 / r for b, r in self.sound), 12)      # paced: never 30 seconds ahead

    def test_a_pause_for_breath_joins_both_halves(self):
        hold = threading.Event()
        s = self.session(Ears("turn on", "turn on the kitchen light"), Brain(hold=hold))
        s.listen()
        s.feed(WORDS + SILENCE)
        until(lambda: self.brain.asked)
        s.feed(WORDS + SILENCE)
        self.assertTrue(self.wait("interrupted")["again"])
        until(lambda: len(self.ears.got) == 2)
        self.assertGreater(len(self.ears.got[1]), len(self.ears.got[0]) * 1.8)
        self.assertTrue(self.ears.got[1].startswith(self.ears.got[0]))
        until(lambda: len(self.brain.asked) == 2)
        self.assertEqual(self.brain.asked[1], [{"role": "user", "content": "turn on the kitchen light"}])
        hold.set()
        self.wait("done")

    def test_going_on_just_as_the_answer_begins(self):
        s = self.session(Ears("turn on the kitchen light", "turn on the kitchen light and the fan"), Brain("It is on."), Voice(seconds=30))
        s.listen()
        s.feed(WORDS + SILENCE)
        until(lambda: s.state == SPEAKING)
        s.feed(WORDS + SILENCE)
        self.assertTrue(self.wait("interrupted")["again"])
        until(lambda: len(self.brain.asked) == 2)
        self.assertEqual(self.brain.asked[1], [{"role": "user", "content": "turn on the kitchen light and the fan"}])      # one question, not two

    def test_the_ears_start_before_the_pause_is_over(self):
        s = self.session(Ears("what time is it?"))
        s.listen()
        s.feed(WORDS + SILENCE[:4800])                       # 0.15 s of quiet
        until(lambda: self.ears.got)
        self.assertEqual(s.state, LISTENING)
        s.feed(SILENCE)
        self.wait("done")
        self.assertEqual(len(self.ears.got), 1)              # and what they understood is used, not asked for twice
        s.feed(WORDS + SILENCE[:4800] + WORDS)
        s.end()                                              # more was said after the gap: that needs to be heard again
        self.wait("done", 2)
        self.assertGreater(len(self.ears.got[-1]), len(WORDS) * 1.9)

    def test_a_brain_at_home_starts_early_and_nothing_gets_out(self):
        self.addCleanup(setattr, Brain, "ahead", False)
        Brain.ahead = True
        s = self.session(Ears("I can't sleep.", "I can't sleep. What should I do?"), Brain("Read a book."))
        s.listen()
        s.feed(WORDS + SILENCE[:4800])
        until(lambda: self.voice.said)
        time.sleep(.1)
        self.assertEqual(self.types(), ["speech"])           # thought up and spoken, and nobody has heard or seen any of it
        s.feed(WORDS + SILENCE)                              # it went on: the first answer is thrown away
        self.wait("done")
        self.assertEqual(self.types(), ["speech", "heard", "say", "done"])
        self.assertEqual([m[-1]["content"] for m in self.brain.asked], ["I can't sleep.", "I can't sleep. What should I do?"])
        self.assertEqual([m["content"] for m in s.history], ["I can't sleep. What should I do?", "Read a book."])
        self.assertLess(self.wait("done")["ms"]["total"], 700)

    def test_a_cloud_brain_never_gets_half_a_sentence(self):
        s = self.session(Ears("I can't sleep."))
        self.brain.ahead = self.brain.cloud = True
        s.listen()
        s.feed(WORDS + SILENCE[:4800])
        until(lambda: self.ears.got)
        time.sleep(.1)
        self.assertEqual(self.brain.asked, [])
        s.feed(SILENCE)
        self.wait("done")
        self.assertEqual(len(self.brain.asked), 1)

    def test_talk_that_is_not_for_us_never_reaches_the_brain(self):
        s = self.session(Ears("pass the salt."), wake=["hey spark"])
        self.brain.ahead = True
        s.listen()
        s.feed(WORDS + SILENCE)
        self.wait("ignored")
        self.assertEqual(self.brain.asked, [])

    def test_slow_ears_get_no_early_work(self):
        s = self.session()
        s.hearing = 3.0
        s.listen()
        s.feed(WORDS + SILENCE[:4800])
        self.assertIsNone(s.next)
        s.feed(SILENCE)
        self.wait("done")

    def test_ears_that_fail_early_are_asked_again(self):
        class Once(Ears):
            def hear(self, pcm, cancel):
                self.got.append(pcm)
                if len(self.got) == 1:
                    raise EngineError("busy")
                return "hello"
        s = self.session(Once())
        s.listen()
        s.feed(WORDS + SILENCE)
        self.wait("done")
        self.assertEqual(len(self.ears.got), 2)

    def test_an_unfinished_sentence_gets_more_time(self):
        for text, least, most in (("Turn on the lamp.", 0, .3), ("Turn on the", .33, .66)):
            s = self.session(Ears(text))
            s.listen()
            began = time.monotonic()
            s.feed(WORDS + SILENCE)
            ms = self.wait("done")["ms"]
            self.assertTrue(least < self.brain_at - began < most, (text, self.brain_at - began))
            self.assertEqual(ms["pause"] >= 690, text == "Turn on the")

    def test_a_player_that_waits_for_sound_gets_enough(self):
        s = self.session(brain=Brain("Yes. ", "Of course."), voice=Voice(seconds=.2), rate=44100, start=.75)
        s.say("hi")
        self.wait("done")
        i = [n for n, m in enumerate(self.log) if m["type"] == "say"]
        self.assertGreaterEqual(sum(len(b) for b, _ in self.sound[:len([1 for m in self.log[:i[1]] if m["type"] == "sound"])]) / 2 / 44100, .74)

    def test_tap_text_and_stop(self):
        s = self.session(voice=Voice(seconds=30))
        s.say("one")
        until(lambda: s.state == SPEAKING)
        s.interrupt()
        self.assertEqual((s.state, self.wait("interrupted")["why"]), (IDLE, "tap"))
        s.say("two")
        until(lambda: s.state == SPEAKING)
        s.say("three")
        self.assertEqual(self.wait("interrupted", 2)["why"], "text")
        until(lambda: s.state == SPEAKING)
        s.listen(cut=False)
        self.assertEqual(s.state, SPEAKING)
        s.stop()
        self.assertEqual(s.state, SPEAKING)                  # the microphone goes off, the answer plays on
        s.listen()
        self.assertEqual(s.state, LISTENING)

    def test_letting_go_of_the_button_ends_the_sentence(self):
        s = self.session()
        s.listen()
        s.end()
        self.assertEqual(s.state, LISTENING)                 # nothing was said
        s.feed(WORDS)
        s.end()
        self.wait("done")

    def test_no_words(self):
        s = self.session(Ears(""))
        s.listen()
        s.feed(WORDS + SILENCE)
        self.wait("unheard")
        until(lambda: s.state == LISTENING)
        self.assertEqual((self.brain.asked, s.history), ([], []))

    def test_microphone_off_means_off(self):
        s = self.session()
        s.feed(WORDS + SILENCE)
        s.listen()
        s.stop()
        s.feed(WORDS + SILENCE)
        self.assertEqual((self.ears.got, s.state), ([], IDLE))

    def test_a_broken_part_is_named_and_the_next_turn_works(self):
        class Broken:
            def hear(self, pcm, cancel):
                raise EngineError("no answer")

            def reply(self, m, cancel):
                raise EngineError("no answer")
        s = self.session(Broken())
        s.listen()
        s.feed(WORDS + SILENCE)
        self.assertEqual(self.wait("error")["text"], "Ears: no answer")
        until(lambda: s.state == LISTENING)
        self.brain = Broken()
        s.say("hi")
        self.assertEqual(self.wait("error", 2)["text"], "Brain: no answer")
        until(lambda: s.state == LISTENING)
        self.brain = Brain()
        s.say("hi")
        self.wait("done")

    def test_without_a_voice_the_answer_is_text(self):
        s = self.session(brain=Brain("One. ", "Two."), voice=Voice(error=EngineError("nothing is running")))
        s.say("hi")
        self.assertTrue(self.wait("done")["voiceless"])
        self.assertEqual([m.get("text") for m in self.log if m["type"] in ("say", "error")].count("Voice: nothing is running"), 1)
        self.assertEqual(s.history[1]["content"], "One. Two.")

    def test_a_bug_does_not_hang(self):
        class Bug:
            def reply(self, m, cancel):
                raise KeyError("oops")
        s = self.session(brain=Bug())
        import contextlib
        import io
        with contextlib.redirect_stderr(io.StringIO()):
            s.say("hi")
            self.assertIn("KeyError", self.wait("error")["text"])
        until(lambda: s.state == IDLE)

    def test_wake_phrase(self):
        s = self.session(Ears("pass the salt", "Hey, Spark! What time is it?", "and tomorrow?", "hey spark"), wake=["hey spark"])
        s.listen()
        s.feed(WORDS + SILENCE)
        self.wait("ignored")
        self.assertNotIn("pass the salt", str(self.log))
        until(lambda: s.state == LISTENING)
        s.feed(WORDS + SILENCE)
        self.assertEqual(self.wait("heard")["text"], "What time is it?")
        self.wait("done")
        until(lambda: s.state == LISTENING)
        s.feed(WORDS + SILENCE)                              # right after an answer no phrase is needed
        self.assertEqual(self.wait("heard", 2)["text"], "and tomorrow?")
        self.wait("done", 2)
        until(lambda: s.state == LISTENING)
        s.feed(WORDS + SILENCE)
        self.wait("done", 3)
        self.assertEqual(self.voice.said[-1], "Yes?")
        self.assertEqual(len(self.brain.asked), 2)

    def test_what_counts_as_the_wake_phrase(self):
        for text, rest in (("Hey Spark, lights off.", "lights off."), ("hey sparks lights off", "lights off"), ("Um, okay, hey spark dim it", "dim it"), ("Hey Spark.", ""), ("I saw a spark yesterday", None), ("hey", None), ("", None), ("the dog said hey to me and then hey spark", None)):
            self.assertEqual(addressed(text, ["hey spark"]), rest, text)

    def test_a_device_that_hears_itself(self):
        s = self.session(voice=Voice(seconds=.6), barge_in=False, tail=30)
        s.listen()
        s.feed(WORDS + SILENCE)
        until(lambda: s.state == SPEAKING)
        s.feed(WORDS + SILENCE)
        self.wait("done")
        s.feed(WORDS + SILENCE)                              # the speaker's last echo
        self.assertEqual(len(self.ears.got), 1)
        self.assertNotIn("interrupted", self.types())
        s.deaf_until = 0
        s.feed(WORDS + SILENCE)
        self.wait("done", 2)

    def test_another_sample_rate(self):
        s = self.session(voice=Voice(seconds=.5), rate=44100)
        s.say("hi")
        self.wait("done")
        self.assertEqual({r for _, r in self.sound}, {44100})
        self.assertAlmostEqual(sum(len(b) for b, _ in self.sound) / 2 / 44100, .5, delta=.01)

    def test_many_interruptions_leave_nothing_behind(self):
        s = self.session(brain=Brain(*["Word word word. "] * 20), voice=Voice(seconds=2))
        for i in range(60):
            s.say("go %d" % i)
            if i % 3 == 0:
                time.sleep(.004)
            if i % 7 == 0:
                s.interrupt()
        s.close()
        until(lambda: not [t for t in threading.enumerate() if t.name in ("turn", "maker")], "threads to end")
        was = None
        for state in [IDLE] + self.states():
            self.assertTrue(was is None or state in ALLOWED[was], (was, state))
            was = state
        now = 0
        for m in self.log:                                   # nothing of a turn after the turn is over
            if m["type"] == "interrupted":
                now = m["turn"]
            elif m["type"] in ("heard", "say", "done", "times"):
                self.assertGreater(m["turn"], now)

    def test_any_rhythm_of_speech_ends_in_listening(self):
        dice = random.Random(5)
        nap = lambda most: time.sleep(dice.random() * most)      # noqa: E731

        class E(Ears):
            def hear(self, pcm, cancel):
                nap(.02)
                if dice.random() < .1:
                    raise EngineError("busy")
                return dice.choice(["", "Hello.", "Turn on the", "What time is it?"])

        class B(Brain):
            ahead = True

            def reply(self, messages, cancel):
                for w in "Sure thing my friend, it is noon. And so on.".split():
                    nap(.004)
                    cancel.check()
                    yield w + " "
        for _ in range(3):
            s = self.session(E(), B(), Voice(seconds=.02))
            s.listen()
            for _ in range(12):
                s.feed(WORDS[:dice.randrange(4000, len(WORDS))] + bytes(2 * dice.randrange(800, 9000)))
                nap(.03)
            s.feed(SILENCE)
            until(lambda: s.state == LISTENING and not s.turn, "it to listen again", 8)
            asked = [m["turn"] for m in self.log if m["type"] in ("heard", "done", "unheard", "interrupted", "error")]
            self.assertEqual(asked, sorted(asked))           # turns never mix
            s.close()
        until(lambda: not [t for t in threading.enumerate() if t.name in ("turn", "maker", "early")], "threads to end")

    def test_one_turn(self):
        out, sound, rate = one_turn((Ears("hi"), Brain("One. ", "Two."), Voice(.1)), WORDS)
        self.assertEqual((out["heard"], out["reply"], len(sound), rate), ("hi", "One. Two.", 1600, 8000))
        out, sound, rate = one_turn((Ears("hi"), Brain(), Voice()), SILENCE)
        self.assertEqual((out["heard"], out["reply"], len(sound)), ("", "", 0))
