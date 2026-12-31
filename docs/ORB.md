# Voice for a Spark Orb V1

The [Spark Orb V1](https://github.com/sparkoslab/spark-orb-v1) has microphones and sends sound to its speaker, but it brings no assistant. Spark Voice is one.

**Not tried with a real orb yet.** The message format is checked against the orb's own C code.

You need the orb's hub (`server/orb_hub.py` in the orb's repo) running first, because the orb keeps its microphones off until the hub says otherwise. Run Spark Voice **on the same computer** as the hub: the orb looks for both at one address.

1. Make a voice key: `python3 -c "import secrets; print(secrets.token_hex(16))"`

2. In the orb's `config.h`, then flash it:

   ```c
   #define ORB_VOICE_PORT      8336
   #define ORB_VOICE_KEY       "the voice key you just made"
   ```

3. In `~/.spark-os/voice.yaml` on the computer:

   ```yaml
   orbs:
     - id: orb1                 # ORB_ID
       room: office             # ORB_ROOM
       key: "64 digits"         # ORB_KEY
       voice_key: "..."         # ORB_VOICE_KEY

   orb_hub:                     # optional: the orb glows while it listens, thinks and speaks
     url: "http://127.0.0.1:9341"
     push_key: "..."            # push_key in hub.json
   ```

4. `python3 -m spark_voice --lan`. If `ORB_HUB_HOST` is a name and not a number, add `--host-name that-name`.

Then say **"Hey Spark, what's a good name for a cat?"** For 8 seconds after an answer you don't need the phrase.

## Good to know

- **The orb hears the whole room.** Every sentence is turned into words on your computer, and dropped there if it doesn't start with the wake phrase. Change it with `wake: "hey spark"` under `talk:` or per orb. `wake: []` under `talk:` answers everything.
- It doesn't listen while it speaks, because it would hear itself. If its speaker is far away, `barge_in: true` on that orb lets you interrupt.
- It needs real ears. The demo ears can't make out words, so the wake phrase never matches.
- Setup shows whether the orb's microphone and speaker are connected.
- The orb's connection is signed but not encrypted. Somebody on your network could listen in or play an old recording of it back. Use a network you trust.
