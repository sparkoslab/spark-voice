# Spark Voice

[![License: free for personal use](https://img.shields.io/badge/license-PolyForm_Noncommercial_1.0.0-blue)](LICENSE) [![Commercial use: paid license](https://img.shields.io/badge/commercial_use-paid_license-orange)](COMMERCIAL_LICENSE.md)

Talk to your own computer. It listens, thinks and answers out loud, and you can cut in at any time.

The sound of your voice never leaves your home. With a model at home, neither do your words. A cloud model is optional and off: [what it would get](#privacy-and-safety).

![Spark Voice answering, in the demo](docs/speaking.jpg)

## Try it in three commands

You need Python 3.9 or newer, and git. Nothing else: no models, no graphics card, no microphone.

```bash
git clone https://github.com/sparkoslab/spark-voice
cd spark-voice
python3 -m spark_voice --demo
```

Open <http://localhost:8336> and press **Tell me a long story**. Then press another phrase while it speaks: it stops at once and listens.

The demo is honest about being one. Its phrases are beeps and its voice hums, but they take the same path real speech takes. If the port is taken, add `--port 18336`.

> **Tried:** the demo, on a Mac (Python 3.9) and in a bare Linux container (Python 3.14), clicked through in Chromium and in WebKit, the engine Safari uses. **Not proven yet:** a person talking into a real microphone, a real phone, Windows.

## What it does

- **Hands-free:** tap the bubble once and talk. It notices when you are done
- **Real interruptions:** start talking and the answer stops, the model is hung up on, and it remembers only the part you heard
- **Usually answers in under a second** on good home hardware: [measured](#how-fast), not promised
- **Speaks early:** the first few words play while the rest is still being thought up
- **Shows its speed:** after every answer you see where the time went
- **Browser, phone and [Spark Orb V1](docs/ORB.md)**, or [your own device](docs/PROTOCOL.md)

| Interrupted | On a phone-sized screen |
|---|---|
| ![An interrupted answer](docs/interrupted.jpg) | <img src="docs/phone.jpg" width="270" alt="Spark Voice on a phone-sized screen"> |

## Connect real engines

Start it without `--demo`, press **Setup**, and change one part at a time. Each part can stay on Demo until you have something better.

| Part | What works |
|---|---|
| **Ears** | [faster-whisper](https://github.com/SYSTRAN/faster-whisper) inside this app, [whisper.cpp](https://github.com/ggml-org/whisper.cpp)'s server, or any server with `/v1/audio/transcriptions` |
| **Brain** | [Ollama](https://ollama.com), llama.cpp, vLLM, LM Studio, or any server with `/v1/chat/completions` |
| **Voice** | [Kokoro-FastAPI](https://github.com/remsky/Kokoro-FastAPI), Qwen3-TTS on [vLLM-Omni](https://github.com/vllm-project/vllm-omni), [Piper](https://github.com/OHF-Voice/piper1-gpl), or any server with `/v1/audio/speech` |

A good first set, on one computer:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install faster-whisper
.venv/bin/python -m spark_voice --get-whisper base.en        # fetched once from huggingface.co
.venv/bin/python -m spark_voice
```

Then start Ollama and Kokoro the way their guides say, and press **Look on this computer** in Setup. On Windows it is `.venv\Scripts\python`.

**Try it** tests a part without saving. **Use this** saves it to `~/.spark-os/voice.yaml`, a file you can read and edit: [voice.example.yaml](voice.example.yaml).

![Setup](docs/setup.jpg)

## On your phone

```bash
python3 -m spark_voice --lan
```

It prints an https address with a key in it. Open that once on the phone. Browsers only give a microphone to encrypted pages, so Spark Voice makes its own certificate with `openssl`, and the browser warns about it once. If you have a certificate your phone already trusts, use `--cert` and `--cert-key`. Never open it to the internet.

## Privacy and safety

- Sound goes only to this computer or your own network. Internet addresses are refused for the ears and the voice, and no setting changes that.
- **Cloud brain:** off. If you switch it on and add your own key, what you say goes to that company **as text**, along with the conversation so far. The page shows it in amber the whole time, and switching it off lets go of it at once.
- Nothing is recorded. The conversation is in memory until you close the page.
- No fonts, scripts or statistics from elsewhere.
- Keys are in `voice.yaml` in plain text, readable only by your user (on Windows: whoever can open your folder). The page never gets to see them.

## How fast

From the last word you say to the first sound you could hear, measured from outside with `scripts/latency.py`:

| | Before | Now, typical | Now, slowest |
|---|---|---|---|
| Browser | 1.63 s | **0.69 s** | 1.09 s |
| Phone connection (https, with key) | 1.99 s | **0.73 s** | 1.25 s |
| Spark Orb connection | 1.95 s | **0.70 s** | 1.17 s |

Six spoken questions, 60 answers in all, with Whisper large-v3-turbo and Kokoro on one DGX Spark and a 30B model on a second one. Both were doing other work too, and 7 of the 60 answers took longer than a second. With Kokoro on the processor instead of the graphics card it is around 0.8 to 1.3 s. The questions were synthetic speech, and a phone's or orb's own microphone, speaker and radio come on top.

Where the time went:

- **The pause that ends a sentence is 0.34 s** instead of 0.7. If the words sound unfinished ("turn on the ..."), it still waits 0.7 s.
- **The work starts in the pause.** Ears, a brain at home and the voice begin at the first short gap. If you go on, it is thrown away and nothing gets out. A cloud brain only ever gets whole sentences.
- **The opening is spoken at the first natural break** after four words, not at the end of the sentence.
- **The silence** many voices put in front of a sentence is cut off.
- **Engines are woken** when the app starts, and when you talk after a long quiet.

If you go on talking before the answer starts, both halves count as one question. On 26 recordings of a real person talking, it started to speak too early in 4 (a 0.7 s pause ends 2 of them too early as well). If it cuts you off, raise `pause_ms` in `voice.yaml`.

Measure your own, with questions you recorded as WAV files:

```bash
python3 scripts/latency.py question1.wav question2.wav
```

## What it can't do

- It doesn't control your home. The lamp in the demo is made up, and a real brain here has no tools.
- No voice cloning, and no voices included. You use the ones that come with your speech server.
- It tells speech from silence by loudness. A slammed door can interrupt an answer.
- With loud speakers and a weak microphone it may hear itself. The browser's echo canceller helps; headphones settle it.

## How far it is tested

| | State |
|---|---|
| Demo, interruptions, Setup, phone-sized page, https | Tested in a real browser engine (Chromium), without a screen. The microphone there was a sound stream, not a device |
| Whisper, a 30B chat model and Kokoro | Tested with the real models on Linux, behind small test servers: see [How fast](#how-fast). Kokoro-FastAPI and Speaches themselves: not tried |
| faster-whisper, Ollama, llama.cpp, vLLM, LM Studio, whisper.cpp, Piper, Qwen3-TTS | Written from their documentation, tested against **pretend** servers and a pretend package. **Not tried with the real programs** |
| Spark Orb V1 | Messages made by the orb's own C code are understood, and it gets sound in its format. **Not tried with a real orb** |
| **A person talking into a real microphone** | **Not tried yet** |
| A real phone, Safari, Firefox, Windows | Not tried yet |

```bash
python3 -m unittest                     # the browser tests need playwright with its Chromium, or they are skipped
python3 scripts/privacy_gate.py         # looks for personal things in every file and every commit
```

## How it is built

Plain Python and plain JavaScript, no packages. `stt.py`, `llm.py` and `tts.py` are the three parts, `session.py` decides who is talking, `orb.py` speaks the orb's language. A new engine is one small class.

## Part of Spark OS

It works alone, and with the other [Spark OS Lab](https://sparkoslab.github.io) apps: `spark-os install voice`.

| | |
|---|---|
| **Start here** | [Spark OS](https://github.com/sparkoslab/spark-os): one command and one page for everything below |
| **Home** | [Home](https://github.com/sparkoslab/spark-home) lights, plugs, climate · [Cams](https://github.com/sparkoslab/spark-security-cams) every camera on one page · [Eye](https://github.com/sparkoslab/sparks-eye) weather, earthquakes and aircraft on one map · [VPN](https://github.com/sparkoslab/spark-vpn) a private way into your home |
| **AI** | [Voice](https://github.com/sparkoslab/spark-voice) talk to your own model · [Cortex](https://github.com/sparkoslab/spark-cortex) one memory for every model · [Room](https://github.com/sparkoslab/spark-room) agents that settle objections before they act · [Switch](https://github.com/sparkoslab/spark-switch) one address for all your models |
| **Every day** | [Orders](https://github.com/sparkoslab/spark-orders) deliveries from your own mailbox · [GPS](https://github.com/sparkoslab/spark-gps) maps and directions that work offline · [Auto](https://github.com/sparkoslab/spark-auto) your car in 3D · [Stream](https://github.com/sparkoslab/spark-stream) your own films and music · [Remote](https://github.com/sparkoslab/spark-remote) your phone as a trackpad |
| **3D printing** | [Printer](https://github.com/sparkoslab/spark-printer) watch and steer a Bambu Lab printer · [Glow](https://github.com/sparkoslab/spark-gridfinity-glow) drawers that light up · [Labels](https://github.com/sparkoslab/spark-labels) two-color drawer labels · [AMS Stacker](https://github.com/sparkoslab/spark-ams-stacker) two AMS units over a P2S |
| **Build it** | [Glass Orb V1](https://github.com/sparkoslab/spark-orb-v1) a glass orb for your desk · [Dual Rack](https://github.com/sparkoslab/spark-dual-rack) a tower for two small AI computers |

Found it useful? A star helps other people find it. Something broken? [Open an issue](https://github.com/sparkoslab/spark-voice/issues), and leave your keys and addresses out of it.

**Building a local voice and agent stack?** See the [Local MCP Server & Agent Automation Kit](https://sparkoslab.github.io/kits/#mcp-kit) and the [Dual-DGX Spark Local AI Field Guide](https://sparkoslab.github.io/kits/#field-guide).

## License

**Free for personal use**: your home, your home lab, learning and hobby projects, under the [PolyForm Noncommercial License 1.0.0](LICENSE). **If you use it to make money, you need a paid license**: [what counts, and how to get one](COMMERCIAL_LICENSE.md) ([sparkoslab.github.io/licensing](https://sparkoslab.github.io/licensing/)).

Everything up to commit [`6961f47`](https://github.com/sparkoslab/spark-voice/tree/6961f47) came out under MIT, and those copies stay MIT.

Not made by or connected with the makers of the programs named here.
