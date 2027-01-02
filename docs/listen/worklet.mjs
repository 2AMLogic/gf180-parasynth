// AudioWorklet wrapper: applies register writes at the start of the next
// 128-frame block and runs the integer voice. The only float operation is the
// final divide by 32768, which Float32 represents exactly.
import { VoiceFx } from "./voice_fx.mjs";

class ParasynthProcessor extends AudioWorkletProcessor {
  constructor(options) {
    super();
    this.voice = new VoiceFx();
    this.queue = [];
    // Offline verification: [frame, addr, data, flag] writes, sample-accurate.
    this.script = options.processorOptions?.script ?? null;
    this.pos = 0; this.frame = 0;
    this.frames = 0; this.peak = 0;
    this.port.onmessage = (e) => { this.queue.push(...e.data); };
  }

  process(_inputs, outputs) {
    const out = outputs[0], ch = out[0], v = this.voice;
    for (const [a, d, f] of this.queue) v.write(a, d, f);
    this.queue.length = 0;
    for (let i = 0; i < ch.length; i++) {
      if (this.script) {
        while (this.pos < this.script.length && this.script[this.pos][0] === this.frame) {
          const w = this.script[this.pos++];
          v.write(w[1], w[2], w[3]);
        }
      }
      const s = v.step();
      const m = s < 0 ? -s : s;
      if (m > this.peak) this.peak = m;
      ch[i] = s / 32768;
      this.frame++;
    }
    for (let c = 1; c < out.length; c++) out[c].set(ch);
    this.frames += ch.length;
    if (this.frames >= 4800) {
      this.port.postMessage({ frame: this.frame, frames: this.frames, peak: this.peak });
      this.frames = 0; this.peak = 0;
    }
    return true;
  }
}
registerProcessor("parasynth", ParasynthProcessor);
