# Connect your own device

With `--lan`, send the key as `Authorization: Bearer KEY` or `?k=KEY`. Without it, only this computer can connect and no key is needed. Plain `http`/`ws` and `https`/`wss` work on the same port.

## One question, one answer

`POST /api/turn` with the header `X-Spark: 1`. The body is a WAV file, raw 16-bit sound, or text. Each call stands alone; it remembers nothing.

```bash
curl -H "X-Spark: 1" -H "Content-Type: audio/wav" --data-binary @question.wav http://localhost:8336/api/turn
curl -H "X-Spark: 1" -H "Content-Type: audio/l16;rate=16000" --data-binary @question.raw http://localhost:8336/api/turn
curl -H "X-Spark: 1" -H "Content-Type: application/json" -d '{"text": "What time is it?"}' "http://localhost:8336/api/turn?want=wav" -o answer.wav
```

You get `{"heard", "reply", "ms", "wav"}`, where `wav` is a WAV file in base64. `?want=text` leaves the sound out, `?want=wav` returns only the sound. When an engine fails you get code 502 and `{"error": "Brain: nothing is running at 127.0.0.1:11434"}`.

## A live conversation

A WebSocket at `/api/live`. Options: `?rate=16000` (all sound in this sample rate), `?barge_in=0` (for a device that hears its own speaker), `?wake=hey%20spark`.

**You send**

| | |
|---|---|
| binary | microphone sound: 16 kHz, 16-bit little-endian, one channel, pieces of any size |
| `{"type": "listen"}` | microphone on. With `"keep": true` a running answer plays on until somebody speaks |
| `{"type": "stop"}` | microphone off |
| `{"type": "end"}` | the sentence is over, don't wait for the pause (for a talk button) |
| `{"type": "text", "text": "..."}` | typed instead of spoken |
| `{"type": "interrupt"}` | be quiet |
| `{"type": "forget"}` | forget the conversation |

**You get**

| `type` | |
|---|---|
| `engines` | what is connected, first and after every change in Setup. `cloud`: words leave home |
| `state` | `idle`, `listening`, `thinking` or `speaking` |
| `speech` | somebody started to talk |
| `heard` | `text`: what was understood |
| `say` | `text`: the next sentence; `in`: seconds until it is heard |
| `audio` | `rate`: the sample rate of the sound that follows |
| binary | the answer: 16-bit little-endian, one channel, at most 1.5 seconds ahead of time |
| `interrupted` | **throw away all sound you haven't played.** `again`: you only paused, and both halves are recognized together |
| `times`, `done` | `ms`: `pause`, `ears`, `brain`, `voice`, `total` |
| `unheard`, `ignored` | no words in it; not meant for us (no wake phrase) |
| `error` | `text`: one line for the person |

After `interrupted`, nothing of the old answer follows.
