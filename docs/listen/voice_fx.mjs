// The gf180-parasynth voice in exact integer arithmetic: a port of
// model/voice_fx.py (VoiceFx) + model/fixed.py (LadderFx), the fixed-point
// model that rtl-sketch/voice_dp.v is checked against sample for sample.
//
// SINGLE-RATE VOICE ONLY (VOICE_OSC_2X and VOICE_FILTER_2X off) -- the
// configuration docs/pnr-voice-only.md reports as fitting one quarter slot at
// placement. The 2x voice the FPGA image builds is not implemented here.
//
// The control surface is the chip's own voice register page (DR 0007 revision
// 2, SEC = 0): write(addr, data, flag), then step() once per 48 kHz frame.
//
// JavaScript numbers are doubles, which hold every integer below 2^53 exactly.
// Products that fit 32 bits use >>; wider ones use Math.floor(p * 2^-n), the
// same arithmetic (floor) shift. The one product that can pass 2^53, the
// glide step, is split into halves (mulShift24). tools/listen_parity.mjs
// compares this file with the Python model; do not edit one without the other.

import { SINE, TANH, G_ROM, K_ROM, EXP_ROM } from "./data.mjs";

export const SR = 48000;
export const CONFIG = "single-rate voice (oscillator 1x, filter path 1x)";

export const REG = Object.freeze({
  INC: 0x00, WAVE: 0x04, W: 0x08, WN: 0x0b, GLIDE: 0x0c, VOL: 0x0d,
  AMP: 0x10, FILT: 0x14, CUT_LO: 0x18, CUT_HI: 0x19, TRACK: 0x1a, NSEL: 0x1b,
  K: 0x1c, GAIN: 0x1d, OGAIN: 0x1e, MROUTE: 0x1f,
  GATE_ON: 0x20, GATE_OFF: 0x21, TRIG: 0x22, RESET: 0x23,
  MMIX: 0x24, MWHEEL: 0x25, MPD: 0x26, MFD: 0x27, DRIFT: 0x2d,
});

const floor = Math.floor;
const CYCLE = 1 << 24, MASK = CYCLE - 1, HALF = CYCLE >> 1, FULL = CYCLE - 1;
const P15 = 1 / 32768, P16 = 1 / 65536, P17 = 1 / 131072, P20 = 1 / 1048576, P24 = 1 / CYCLE;
const CUT_MIN = 30, CUT_MAX = 21600;
const SAW = 0, SQUARE = 1, PULSE25 = 2, TRI = 3, SHARK = 5, REVSAW = 6, PULSE29 = 7, PULSE15 = 8;
const DUTY = [0, 1 << 23, 1 << 22, 0, 0, 0, 0, 4865393, 2516582];
const LFSR_SEED = 0x7f215ff7;
const W24 = 0xffffff, W20 = 0xfffff, W17 = 0x1ffff, W16 = 0xffff;

const sat16 = (v) => (v < -32768 ? -32768 : v > 32767 ? 32767 : v);
const satS = (v, hi) => (v < -hi - 1 ? -hi - 1 : v > hi ? hi : v);

// floor(a * b / 2^24) for a < 2^32, b < 2^24: a*b can reach 2^56.
function mulShift24(a, b) {
  const ah = floor(a * P16), al = a - ah * 65536;
  const hi = ah * b, q = floor(hi / 256);
  return q + floor(((hi - q * 256) * 65536 + al * b) * P24);
}

// ---- waveforms, Q1.15 ------------------------------------------------------
const saw = (ph) => (ph >> 8) - 32768;
function tri(ph) { const v = ph >> 7; return v < 65536 ? v - 32768 : 98303 - v; }
function sine(ph) {
  const idx = ph >> 14, i = idx & 255;
  const q = SINE[idx & 256 ? 255 - i : i];
  return idx & 512 ? -q : q;
}
function naive(shape, ph) {
  switch (shape) {
    case SAW: return saw(ph);
    case REVSAW: return sat16(-saw(ph));
    case TRI: return tri(ph);
    case SHARK: return sat16((5749 * saw(ph) + 27019 * tri(ph)) >> 15);
    case SQUARE: case PULSE25: case PULSE29: case PULSE15:
      return ph < DUTY[shape] ? 32767 : -32768;
    default: return sine(ph); // codes 4 and 9..15
  }
}

// ---- PolyBLEP / PolyBLAMP --------------------------------------------------
function frac(x, e, r) {
  const p = e >= 0 ? x >> e : x << -e;
  const u = floor(p * r * P15);
  return u < 65535 ? u : 65535;
}
// The correction to SUBTRACT from a saw at its wrap.
function blep(ph, inc, e, r) {
  const q = CYCLE - ph;
  if (q < inc) { const s = 65536 - frac(q, e, r); return floor(s * s * P17); }
  if (ph < inc) { const s = 65536 - frac(ph, e, r); return -floor(s * s * P17); }
  return 0;
}
// The ramp residual at a corner, never negative.
function blamp(ph, inc, m3, e, r) {
  const q = CYCLE - ph;
  let s;
  if (q < inc) s = 65536 - frac(q, e, r);
  else if (ph < inc) s = 65536 - frac(ph, e, r);
  else return 0;
  return floor(m3 * floor(floor(s * s * P16) * s * P16) * P24);
}

// ---- ROM reads -------------------------------------------------------------
function romRead(rom, x, fb) {
  const i = x >> fb;
  return rom[i] + (((rom[i + 1] - rom[i]) * (x & ((1 << fb) - 1))) >> fb);
}
// v * 2^(o / 4096) for a Q3.12 octave word o, as one ROM read and one shift.
function exp2Scale(v, o) {
  const fr = o & 4095, idx = fr >> 6;
  const mant = 32768 + EXP_ROM[idx] + (((EXP_ROM[idx + 1] - EXP_ROM[idx]) * (fr & 63)) >> 6);
  return floor((v * mant) / (1 << (15 - (o >> 12))));
}
const clampOct = (v) => (v < -16384 ? -16384 : v > 16383 ? 16383 : v);

// tanh of a 24-bit Q4.20 state word: 16 entries over [0, 4), interpolated.
function tanhFx(y) {
  const a = y < 0 ? -y : y;
  let t;
  if (a >= 4194304) t = 32767;
  else {
    const i = a >> 18, t0 = TANH[i];
    t = t0 + (((TANH[i + 1] - t0) * (a & 262143)) >> 18);
  }
  return y < 0 ? -t : t;
}

// ---- envelope --------------------------------------------------------------
class Adsr {
  constructor() { this.reset(); }
  reset() {
    this.level = 0; this.seg = 0;
    this.aInc = 0; this.dDec = 0; this.sus = 0; this.setRate(0);
  }
  setRate(code) {
    this.rate = code; this.mant = code & 65535;
    this.scale = 2 ** -(16 + (code >>> 16));
  }
  set(j, v) {
    if (j === 0) this.aInc = v; else if (j === 1) this.dDec = v;
    else if (j === 2) this.sus = v; else this.setRate(v);
  }
  regs() { return [this.aInc, this.dDec, this.sus, this.rate]; }
  step(gate) {
    const out = this.level >> 9;
    let L = this.level;
    if (gate) {
      if (this.seg === 0) { L += this.aInc; if (L >= FULL) { L = FULL; this.seg = 1; } }
      else if (this.seg === 1) { L -= this.dDec; if (L <= this.sus) { L = this.sus; this.seg = 2; } }
      else L = this.sus;
    } else {
      const dec = floor(L * this.mant * this.scale);
      L -= dec > 0 ? dec : 1;
      if (L < 0) L = 0;
    }
    this.level = L;
    return out;
  }
}

export class VoiceFx {
  constructor() { this.reset(); }

  // The RESET write: every voice register and every state word.
  reset() {
    this.wave = [0, 0, 0]; this.w = [0, 0, 0, 0];
    this.glide = 0; this.vol = 0; this.cutLo = 0; this.cutHi = 0; this.track = 0;
    this.nsel = 0; this.k = 0; this.gain = 0; this.ogain = 0;
    this.mroute = 0; this.mmix = 0; this.mwheel = 0; this.mpd = 0; this.mfd = 0; this.drift = 0;
    this.gate = 0;
    this.phase = [0, 0, 0]; this.acc = [0, 0, 0]; this.tgt = [0, 0, 0];
    this.erInc = [0, 0, 0]; this.e = [0, 0, 0]; this.r = [0, 0, 0];
    this.amp = new Adsr(); this.filt = new Adsr();
    this.lfsr = LFSR_SEED; this.x1 = 0; this.x2 = 0; this.y1 = 0; this.y2 = 0; this.red = 0;
    this.driftCnt = 0; this.driftAcc = [0, 0, 0]; this.modSig = 0;
    this.ly0 = 0; this.ly1 = 0; this.ly2 = 0; this.ly3 = 0;
    this.lw0 = 0; this.lw1 = 0; this.lw2 = 0; this.lw3 = 0;
    this.d1 = 0; this.d2 = 0;
  }

  // One register write, effective at the start of the next step(). Order
  // within a frame matters, as it does on the chip (GLIDE before INC).
  write(addr, data, flag = 0) {
    const d = data >>> 0;
    if (addr <= 2) {
      this.tgt[addr] = d & W24;
      if (flag || this.glide === 0) this.acc[addr] = (d & W24) * 256;
    } else if (addr >= REG.WAVE && addr <= REG.WAVE + 2) this.wave[addr - REG.WAVE] = d & 15;
    else if (addr >= REG.W && addr <= REG.WN) this.w[addr - REG.W] = d & W16;
    else if (addr >= REG.AMP && addr <= REG.AMP + 3) this.amp.set(addr - REG.AMP, d & W24);
    else if (addr >= REG.FILT && addr <= REG.FILT + 3) this.filt.set(addr - REG.FILT, d & W24);
    else switch (addr) {
      case REG.GLIDE: this.glide = d & W24; break;
      case REG.VOL: this.vol = d & W16; break;
      case REG.CUT_LO: this.cutLo = d & W16; break;
      case REG.CUT_HI: this.cutHi = d & W16; break;
      case REG.TRACK: this.track = d & W16; break;
      case REG.NSEL: this.nsel = d & 1; break;
      case REG.K: this.k = d & W17; break;
      case REG.GAIN: this.gain = d & W20; break;
      case REG.OGAIN: this.ogain = d & W20; break;
      case REG.MROUTE: this.mroute = d & 7; break;
      case REG.GATE_ON: this.gate = 1; this.amp.seg = 0; this.filt.seg = 0; break;
      case REG.GATE_OFF: this.gate = 0; break;
      case REG.TRIG: this.amp.seg = 0; this.filt.seg = 0; break;
      case REG.RESET: this.reset(); break;
      case REG.MMIX: this.mmix = d & W16; break;
      case REG.MWHEEL: this.mwheel = d & W16; break;
      case REG.MPD: this.mpd = d & W16; break;
      case REG.MFD: this.mfd = d & W16; break;
      case REG.DRIFT: this.drift = d & W16; break;
      default: break; // reserved: no effect
    }
  }

  slew(k) {
    const acc = this.acc[k], out = floor(acc / 256), tgt = this.tgt[k] * 256;
    if (acc !== tgt) {
      if (this.glide === 0) this.acc[k] = tgt;
      else {
        let d = mulShift24(acc, this.glide);
        if (d < 1) d = 1;
        this.acc[k] = tgt > acc ? Math.min(tgt, acc + d) : Math.max(tgt, acc - d);
      }
    }
    return out;
  }

  osc(k, inc) {
    const ph = this.phase[k], shape = this.wave[k];
    this.phase[k] = (ph + inc) & MASK;
    if (shape === TRI || shape === 4 || shape > PULSE15) return naive(shape, ph);
    if (inc !== this.erInc[k]) {
      this.erInc[k] = inc;
      if (inc === 0) { this.e[k] = 0; this.r[k] = 0; } else {
        const e = 16 - Math.clz32(inc);
        const r = floor(2147483648 / (e >= 0 ? inc >> e : inc << -e));
        this.e[k] = e; this.r[k] = r < 65535 ? r : 65535;
      }
    }
    const e = this.e[k], r = this.r[k], c = blep(ph, inc, e, r);
    if (shape === SAW) return sat16(saw(ph) - c);
    if (shape === REVSAW) return sat16(-sat16(saw(ph) - c));
    if (shape === SHARK) {
      const m3 = floor(inc * 21845 * P15);
      const t = sat16(tri(ph) + blamp(ph, inc, m3, e, r)
        - blamp((ph + HALF) & MASK, inc, m3, e, r));
      return sat16((5749 * sat16(saw(ph) - c) + 27019 * t) >> 15);
    }
    const duty = DUTY[shape];
    return sat16((ph < duty ? 32767 : -32768) + c - blep((ph + CYCLE - duty) & MASK, inc, e, r));
  }

  // One 48 kHz frame. Returns the chip's 16-bit sample as an integer.
  step() {
    let i0 = this.slew(0), i1 = this.slew(1), i2 = this.slew(2);

    // noise: 16 LFSR steps, then pink and red
    const s = this.lfsr;
    const word = ((s >> 15) ^ s ^ (s >> 2) ^ (s >> 4)) & 65535;
    this.lfsr = ((s << 16) | word) & 0x7fffffff;
    const x0 = word & 32768 ? word - 65536 : word;
    const y0 = satS(floor(((912164 * x0 - 741208 * this.x1 - 117831 * this.x2) * 32
      + 28689 * this.y1 - 12348 * this.y2) / 16384), 2147483647);
    this.x2 = this.x1; this.x1 = x0; this.y2 = this.y1; this.y1 = y0;
    this.red = satS(this.red + floor((y0 - this.red) * 904 * P16), 2147483647);
    const pink = sat16(y0 >> 14);

    // drift: three bounded walks, updated every 1024 frames
    const da = this.driftAcc;
    if (this.driftCnt === 0) {
      for (let k = 0; k < 3; k++) {
        const b = (word >> (11 - 5 * k)) & 31;
        da[k] = sat16(da[k] + (2 * b - 31) * 32 - ((da[k] + 32) >> 6));
      }
    }
    this.driftCnt = (this.driftCnt + 1) & 1023;

    // modulation: last frame's registered value drives this frame
    const amt = sat16(floor(this.modSig * this.mwheel * P15));
    let fOct = 0;
    if (this.mroute & 2) fOct = clampOct(floor(amt * this.mfd * P15));
    if (this.mroute & 1) {
      const o = clampOct(floor(amt * this.mpd * P15));
      i0 = Math.min(exp2Scale(i0, o), FULL);
      i1 = Math.min(exp2Scale(i1, o), FULL);
      if (this.mroute & 4) i2 = Math.min(exp2Scale(i2, o), FULL);
    }
    if (this.drift) {
      const dr = (inc, a) => {
        const v = inc + floor(inc * sat16(floor(a * this.drift * P16)) * P20);
        return v < 0 ? 0 : v > FULL ? FULL : v;
      };
      i0 = dr(i0, da[0]); i1 = dr(i1, da[1]); i2 = dr(i2, da[2]);
    }
    const mm = this.mmix < 32768 ? this.mmix : 32768;
    const noiseMod = this.nsel
      ? sat16(floor((this.red * 29841) / 268435456)) : pink;
    this.modSig = sat16((naive(this.wave[2], this.phase[2]) * (32768 - mm) + noiseMod * mm) >> 15);

    // oscillators and the four-source mixer
    const w = this.w;
    const mixed = sat16(floor((this.osc(0, i0) * w[0] + this.osc(1, i1) * w[1]
      + this.osc(2, i2) * w[2] + (this.nsel ? pink : x0 >> 2) * w[3]) * P15));

    // envelopes and the cutoff path
    const ae = this.amp.step(this.gate), fe = this.filt.step(this.gate);
    let cut = this.cutLo + floor((this.cutHi - this.cutLo) * fe * P15) + this.track;
    cut = cut < CUT_MIN ? CUT_MIN : cut > CUT_MAX ? CUT_MAX : cut;
    cut = exp2Scale(cut, fOct);
    cut = cut < CUT_MIN ? CUT_MIN : cut > CUT_MAX ? CUT_MAX : cut;
    const g = romRead(G_ROM, cut, 8);
    const ke = Math.min(floor(this.k * romRead(K_ROM, cut, 10) * P15), 131071);

    // the ladder, two passes per frame (this is its own internal rate, and is
    // part of the single-rate configuration)
    const drive = floor((mixed * this.gain) / 2048);
    for (let pass = 0; pass < 2; pass++) {
      const u = satS(drive - floor((ke * ((this.d1 + this.d2) >> 1)) / 16384), 8388607);
      this.ly0 = satS(this.ly0 + floor((g * (tanhFx(u) - this.lw0)) / 2048), 8388607);
      this.lw0 = tanhFx(this.ly0);
      this.ly1 = satS(this.ly1 + floor((g * (this.lw0 - this.lw1)) / 2048), 8388607);
      this.lw1 = tanhFx(this.ly1);
      this.ly2 = satS(this.ly2 + floor((g * (this.lw1 - this.lw2)) / 2048), 8388607);
      this.lw2 = tanhFx(this.ly2);
      this.ly3 = satS(this.ly3 + floor((g * (this.lw2 - this.lw3)) / 2048), 8388607);
      this.lw3 = tanhFx(this.ly3);
      this.d2 = this.d1; this.d1 = this.ly3;
    }
    const y = satS(floor((this.ly3 >> 5) * this.ogain * P16), 262143);

    // VCA after the filter, then the host volume and the one output clamp
    return sat16(floor(floor(y * ae * P15) * this.vol * P15));
  }

  // The state words the parity check compares after the last frame.
  state() {
    return [...this.phase, ...this.acc, this.amp.level, this.filt.level, this.amp.seg,
      this.filt.seg, this.driftCnt, ...this.driftAcc, this.lfsr, this.y1, this.y2, this.red,
      this.modSig, this.ly0, this.ly1, this.ly2, this.ly3, this.d1, this.d2].map((v) => v + 0);
  }
}
