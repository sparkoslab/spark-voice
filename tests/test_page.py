"""The real page in a hidden browser. Needs `pip install playwright` and `playwright install chromium`; skipped without them."""
import tempfile
import time
import unittest
from pathlib import Path

from spark_voice import config

from .pretend import Server, chat, js, start, until

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None


# The browser's microphone, replaced by a stream that plays a sample phrase once. From here on everything is the real thing: the page's sound
# clock, mic.js, the live connection. Only the device itself is pretend, because test machines have none.
MIC = """navigator.mediaDevices.getUserMedia = async asked => {
  window.asked = asked; const c = new AudioContext({sampleRate: 48000}), raw = await (await fetch("api/phrase?text=Turn%20on%20the%20lamp")).arrayBuffer();
  const s = c.createBufferSource(), d = c.createMediaStreamDestination(); s.buffer = await c.decodeAudioData(raw); s.connect(d); s.start(c.currentTime + .4); return d.stream; }"""


@unittest.skipUnless(sync_playwright, "playwright is not installed")
class Page(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pw = sync_playwright().start()
        cls.addClassCleanup(cls.pw.stop)
        cls.browser = cls.pw.chromium.launch(args=["--mute-audio", "--ignore-certificate-errors"])
        cls.addClassCleanup(cls.browser.close)

    def open(self, demo=True, folder=None, lan=False, **kw):
        if not folder:
            t = tempfile.TemporaryDirectory()
            self.addCleanup(t.cleanup)
            folder = t.name
        self.folder = Path(folder)
        start(self, folder, demo, lan, "key-for-the-test-only" if lan else None)
        self.url, self.bad, self.away = "%s://localhost:%d" % ("https" if lan else "http", self.port), [], []
        ctx = self.browser.new_context(**{"viewport": {"width": 1440, "height": 900}, **kw})
        self.addCleanup(ctx.close)
        p = self.p = ctx.new_page()
        p.on("pageerror", lambda e: self.bad.append(str(e)))
        p.on("console", lambda m: self.bad.append(m.text) if m.type == "error" else None)
        p.on("request", lambda r: self.away.append(r.url) if not r.url.startswith((self.url, "data:", "blob:")) else None)
        p.set_default_timeout(20000)
        p.add_init_script(MIC)
        p.goto(self.url + ("/?k=key-for-the-test-only" if lan else ""))
        self.holds("S.about")
        return p

    def holds(self, js):
        """Waits until this is true on the page. (The page's own rules forbid playwright's shorter way.)"""
        until(lambda: self.p.evaluate("() => !!(%s)" % js), js)

    def state(self, name):
        self.p.wait_for_selector("body[data-state=%s]" % name)

    def clean(self):
        self.assertEqual((self.bad, self.away), ([], []))

    def test_sample_phrases_and_talking_over(self):
        p = self.open()
        p.click("text=Turn on the lamp")
        p.wait_for_selector(".me >> text=Turn on the lamp")
        p.wait_for_selector(".it >> text=The lamp is on.")
        self.assertIn("On", p.inner_text("#house"))
        self.holds("S.played > 12000")
        self.state("idle")
        p.click("text=Tell me a long story")
        self.state("speaking")
        self.holds("Bubble.level > .05")            # the bubble moves with the real sound
        p.click("#chips >> text=Make it warmer")
        p.wait_for_selector(".it.cut >> text=Interrupted")
        self.assertNotIn("On the last night", p.inner_text(".it.cut"))
        p.wait_for_selector(".it >> text=The heat is set to 72 degrees.")
        self.assertIn("Waiting for you to finish 340 ms", p.inner_text("#legend"))
        self.assertIn("not a speed test", p.inner_text("#speed"))
        self.assertEqual((p.inner_text("#where"), p.evaluate("S.sent")), ("Local only", 0))      # the microphone was never touched
        self.clean()

    def test_the_microphone(self):
        p = self.open()
        p.click("#bubble")
        self.state("listening")
        p.wait_for_selector(".me >> text=Turn on the lamp")      # through mic.js and the live connection
        p.wait_for_selector(".it >> text=The lamp is on.")
        self.assertTrue(p.evaluate("asked.audio.echoCancellation"))
        self.state("listening")                              # hands-free: it listens again by itself
        p.click("#bubble")
        self.state("idle")
        self.assertEqual(p.evaluate("mic"), None)
        sent = p.evaluate("S.sent")
        p.wait_for_timeout(300)
        self.assertEqual(p.evaluate("S.sent"), sent)         # off is off
        self.clean()

    def test_the_microphone_keeps_time(self):
        p = self.open()
        # mic.js on a 44.1 kHz and a 48 kHz sound clock: right length, right pitch
        for rate in (44100, 48000):
            n, crossings = p.evaluate("""async rate => {
                const c = new OfflineAudioContext(1, rate, rate); await c.audioWorklet.addModule("mic.js");
                const o = c.createOscillator(), w = new AudioWorkletNode(c, "mic", {numberOfOutputs: 0}), got = []; o.frequency.value = 440;
                w.port.onmessage = e => got.push(...new Int16Array(e.data)); o.connect(w); o.start(); await c.startRendering(); await new Promise(r => setTimeout(r, 300));
                let k = 0; for (let i = 1; i < got.length; i++) k += got[i - 1] < 0 && got[i] >= 0; return [got.length, k]; }""", rate)
            self.assertTrue(15360 <= n <= 16000 and abs(crossings / (n / 16000) - 440) < 5, (rate, n, crossings))
        self.clean()

    def test_typing_and_tapping_to_interrupt(self):
        p = self.open()
        p.fill("#text", "tell me a long story")
        p.press("#text", "Enter")
        self.state("speaking")
        self.assertEqual(p.get_attribute("#bubble", "aria-label"), "Interrupt")
        p.click("#bubble")
        self.state("idle")
        self.assertEqual(p.evaluate("playing.size"), 0)      # silent at once
        p.wait_for_selector(".cut")
        p.click("#where")
        p.click("text=Forget this conversation")
        self.assertEqual(p.locator(".me").count(), 0)
        self.clean()

    def test_setup(self):
        s = Server(self, {("POST", "/v1/chat/completions"): chat(["A real <b>answer</b>."]), ("GET", "/v1/models"): js({"data": [{"id": "small"}]})})
        p = self.open()
        p.click("#setup")
        brain = p.locator("#part-brain")
        brain.locator("text=Local model").click()
        brain.locator("[name=url]").fill(s.url)
        brain.locator("[name=model]").click()
        p.wait_for_selector("#list-brain option[value=small]", state="attached")
        brain.locator("[name=model]").fill("small")
        brain.locator("[name=key]").fill("my-key")
        brain.locator("text=Try it").click()
        p.wait_for_selector("#part-brain .say.good >> text=A real")
        self.assertFalse((self.folder / "voice.yaml").exists())
        brain.locator("text=Use this").click()
        p.wait_for_selector("#part-brain >> text=Saved. In use now.")
        self.assertEqual(config.load(self.folder / "voice.yaml")["brain"], {"engine": "openai_http", "url": s.url, "model": "small", "key": "my-key"})
        self.assertNotIn("my-key", p.content())
        p.locator("#part-voice >> text=Try it").click()
        p.wait_for_selector("#part-voice .say.good >> text=seconds of speech")
        p.locator("#part-ears >> text=Whisper server").click()
        p.locator("#part-ears [name=url]").fill("not an address")
        p.locator("#part-ears >> text=Use this").click()
        p.wait_for_selector("#part-ears .say.bad >> text=needs an address")
        p.click("text=Done")
        self.assertEqual(p.inner_text("#demo"), "Demo ears and voice")
        self.bad = [b for b in self.bad if "400" not in b]   # the browser notes the refused address above
        p.fill("#text", "hi")
        p.click("#send")
        p.wait_for_selector(".it >> text=A real <b>answer</b>.")      # shown as text, never as page code
        self.clean()

    def test_the_cloud_switch_warns_first(self):
        p = self.open()
        p.click("#setup")
        p.click("#cloud")
        p.wait_for_selector("#toast.on >> text=Tick the box first")
        self.assertFalse(self.hub.conf["cloud_brain"])
        self.assertIn("go to that company as text", p.inner_text("#cloudcard"))
        p.check("#sure")
        p.click("#cloud")
        p.wait_for_selector("#cloud[aria-checked=true]")
        self.assertTrue(config.load(self.folder / "voice.yaml")["cloud_brain"])
        p.click("#cloud")
        p.wait_for_selector("#cloud[aria-checked=false]")
        self.assertNotIn("cloud_brain", config.load(self.folder / "voice.yaml"))
        self.clean()

    def test_the_top_row_fits_a_phone_with_wide_letters(self):
        for width in (390, 360, 320):
            p = self.open(viewport={"width": width, "height": 780})
            p.evaluate("document.querySelector('h1').style.letterSpacing = '.1em'")
            self.assertLessEqual(p.evaluate("document.querySelector('#setup').getBoundingClientRect().right"), width)
            self.assertLessEqual(p.evaluate("document.documentElement.scrollWidth"), width)

    def test_a_phone_over_https(self):
        import shutil
        if not shutil.which("openssl"):
            self.skipTest("openssl is not installed")
        p = self.open(lan=True, ignore_https_errors=True, viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        self.assertNotIn("k=", p.url)
        self.assertLessEqual(p.evaluate("document.documentElement.scrollWidth"), 390)
        self.assertTrue(p.evaluate("isSecureContext"))
        p.tap("text=Turn on the lamp")
        p.wait_for_selector(".it >> text=The lamp is on.")
        self.clean()

    def test_the_server_goes_away_and_comes_back(self):
        p = self.open()
        for ws in list(self.hub.live):
            ws._hang_up()
        p.wait_for_selector("#lost:not([hidden])")
        p.wait_for_selector("#lost", state="hidden")
        p.fill("#text", "hello")
        p.click("#send")
        p.wait_for_selector(".it >> text=This is the demo home.")

    def test_at_rest_the_bubble_rests(self):
        p = self.open()
        p.wait_for_timeout(1500)
        a, t = p.evaluate("Bubble.frames"), time.time()
        p.wait_for_timeout(1000)
        self.assertLess((p.evaluate("Bubble.frames") - a) / (time.time() - t), 14)


if __name__ == "__main__":
    unittest.main()
