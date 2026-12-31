// Runs on the browser's sound thread: microphone in, 16 kHz 16-bit pieces of 20 ms out. Averaging on the way down keeps hiss out.
class Mic extends AudioWorkletProcessor {
  constructor() { super(); this.step = sampleRate / 16000; this.t = 0; this.sum = 0; this.out = new Int16Array(320); this.n = 0; }
  process(inputs) {
    const ch = inputs[0]; if (!ch.length) return true;
    for (let i = 0; i < ch[0].length; i++) {
      let v = 0; for (const c of ch) v += c[i]; v /= ch.length;
      let room = this.step - this.t;                       // how much of this output sample is still open
      if (room > 1) { this.sum += v; this.t += 1; continue; }
      let left = 1;
      while (left >= room) {
        this.sum += v * room; left -= room;
        this.out[this.n++] = Math.max(-1, Math.min(1, this.sum / this.step)) * 32767; this.sum = 0; this.t = 0; room = this.step;
        if (this.n === 320) { this.port.postMessage(this.out.buffer, [this.out.buffer]); this.out = new Int16Array(320); this.n = 0; }
        if (left < 1e-9) { left = 0; break; }
      }
      if (left > 0) { this.sum += v * left; this.t = left; }
    }
    return true;
  }
}
registerProcessor("mic", Mic);
