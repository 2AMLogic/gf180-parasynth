// The host side of the playground: physical units -> register values, and keys
// -> register writes. In the product this is the microcontroller's job, so
// float is allowed here and nowhere in voice_fx.mjs. Ported from
// VoiceFx.patch_regs, AdsrFx.regs_from, glide_reg, drift_reg and KeyHost in
// model/voice_fx.py; tools/listen_parity.mjs compares the register values.

import { REG, SR } from "./voice_fx.mjs";

const usat = (v, bits) => Math.min(Math.max(v, 0), 2 ** bits - 1);
// Python's round(): halves go to even.
function round(x) {
  const f = Math.floor(x), d = x - f;
  return d < 0.5 ? f : d > 0.5 ? f + 1 : f % 2 === 0 ? f : f + 1;
}

const WAVE_CODE = { saw: 0, square: 1, pulse25: 2, tri: 3, sine: 4, shark: 5, revsaw: 6, pulse29: 7, pulse15: 8 };
const FULL = 2 ** 24 - 1;
const MPD_REF = 3072, MFD_REF = 5325; // modulation depths, Q3.12 octaves

export const noteHz = (n) => 440 * 2 ** ((n - 69) / 12);
export const noteInc = (n, detune) => usat(round((noteHz(n) * 2 ** (detune / 12) * 2 ** 24) / SR), 24);
export const noteTrack = (n, track) => usat(round(track * noteHz(n) * 4), 16);

export function envRegs([a, d, sus, r]) {
  const an = Math.max(1, Math.trunc(a * SR)), dn = Math.max(1, Math.trunc(d * SR));
  const s = usat(round(sus * FULL), 24);
  const alpha = Math.min(1, Math.max(0, 1 - (r > 0 ? Math.exp(-4 / (r * SR)) : 0)));
  let rate = 0;
  if (alpha > 0) {
    const ex = Math.min(Math.max(0, Math.ceil(-Math.log2(alpha)) - 1), 255);
    rate = ex * 65536 + Math.min(65535, Math.max(1, round(alpha * 2 ** (16 + ex))));
  }
  return [usat(Math.ceil(2 ** 24 / an), 24), usat(Math.ceil((FULL - s) / dn), 24), s, rate];
}

export const glideReg = (secPerOct) => (secPerOct > 0
  ? usat(Math.max(1, round((2 ** (1 / (secPerOct * SR)) - 1) * 2 ** 24)), 24) : 0);

// A patch in physical units -> [[addr, data], ...], in the order the model
// applies its register image.
export function patchWrites(p) {
  const pad = (a, n, v) => [...a, ...Array(Math.max(0, n - a.length)).fill(v)];
  const mix = [...pad(p.mix, 3, 0), p.noise ?? 0];
  const tot = mix.reduce((x, y) => x + y, 0);
  const w = mix.map((m) => (tot > 0 ? usat(Math.floor((m / tot) * 32768), 16) : 0));
  const out = [];
  pad(p.waves, 3, "saw").forEach((s, k) => out.push([REG.WAVE + k, WAVE_CODE[s]]));
  w.forEach((v, k) => out.push([REG.W + k, v]));
  envRegs(p.amp).forEach((v, j) => out.push([REG.AMP + j, v]));
  envRegs(p.fenv).forEach((v, j) => out.push([REG.FILT + j, v]));
  out.push(
    [REG.CUT_LO, usat(round(p.cutoff[0]), 16)], [REG.CUT_HI, usat(round(p.cutoff[1]), 16)],
    [REG.K, usat(round(4 * p.q * 16384), 17)],
    [REG.GAIN, usat(round(((p.drive * 0.13) / 0.05) * 65536), 20)],
    [REG.OGAIN, usat(round((0.05 / 0.13) * (1 + 0.5 * p.q * 4) * 65536), 20)],
    [REG.VOL, usat(round(p.vol * 32768), 16)], [REG.GLIDE, glideReg(p.glide_s)],
    [REG.NSEL, p.nsel ?? 0], [REG.MROUTE, 4], [REG.MMIX, 0], [REG.MWHEEL, 0],
    [REG.MPD, MPD_REF], [REG.MFD, MFD_REF],
    [REG.DRIFT, p.drift_cents > 0
      ? usat(round(((p.drift_cents * ((2 ** 20 * Math.log(2)) / 1200)) / 3394) * 65536), 16) : 0],
  );
  return out;
}

// Held keys -> writes: last-note priority, single trigger. In "para" mode the
// first three held keys go to the three oscillators and share one filter.
export class KeyHost {
  constructor() { this.held = []; this.cur = null; this.first = true; }

  sounding(mode) {
    const h = this.held;
    if (!h.length) return null;
    const last = h[h.length - 1];
    return [0, 1, 2].map((i) => (mode === "para" && i < h.length ? h[i] : last));
  }

  // Returns [[addr, data, flag], ...].
  event(on, note, patch) {
    const was = this.held.length > 0, at = this.held.indexOf(note);
    if (!on && at < 0) return [];
    if (at >= 0) this.held.splice(at, 1);
    if (on) this.held.push(note);
    const now = this.sounding(patch.mode), out = [];
    if (!now) { this.cur = null; return [[REG.GATE_OFF, 0, 0]]; }
    const cur = this.cur;
    if (!cur || now.some((n, k) => n !== cur[k])) {
      const jump = patch.glide === "off" || (patch.glide === "legato" && !was) || this.first;
      const det = [...patch.detune, 0, 0];
      now.forEach((n, k) => {
        if (!cur || n !== cur[k] || jump) out.push([REG.INC + k, noteInc(n, det[k]), jump ? 1 : 0]);
      });
      out.push([REG.TRACK, noteTrack(patch.mode === "para" ? now[2] : now[0], patch.track), 0]);
      this.cur = now; this.first = false;
    }
    if (on && !was) out.push([REG.GATE_ON, 0, 0]);
    return out;
  }
}
