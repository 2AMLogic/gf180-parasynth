#!/usr/bin/env node
// Compare docs/listen/voice_fx.mjs (the browser port) with the Python
// fixed-point model, sample for sample, on docs/listen/vectors/.
//
//   node tools/listen_parity.mjs                  exit 0 identical, 1 different, 2 did not run
//   node tools/listen_parity.mjs --inject NAME    break the port, after a clean run matched: must exit 1
//   node tools/listen_parity.mjs --controls       every injected bug must be caught
//   node tools/listen_parity.mjs --bench          render speed against real time
//
// The injected bugs are defects the RTL bench (rtl-sketch/verify_voice.py)
// also injects, plus two that only a JavaScript port can have.
import { readFileSync, mkdtempSync, writeFileSync, copyFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const LISTEN = join(dirname(fileURLToPath(import.meta.url)), "..", "docs", "listen");

// name: [text in voice_fx.mjs (exactly one occurrence), replacement]
const BUGS = {
  SQUARE_SIGN: ["+ c - blep((ph + CYCLE - duty)", "- c - blep((ph + CYCLE - duty)"],
  ENV_FLOOR: ["L -= dec > 0 ? dec : 1;", "L -= dec;"],
  KEFF: ["floor(this.k * romRead(K_ROM, cut, 10) * P15)", "this.k"],
  MIX_WRAP: ["const mixed = sat16(", "const mixed = ((v) => (v << 16) >> 16)("],
  GLIDE_FLOOR: ["if (d < 1) d = 1;", ""],
  RECIP_CLAMP: ["this.r[k] = r < 65535 ? r : 65535;", "this.r[k] = r & 65535;"],
  TRIG_RESET: ["this.gate = 1; this.amp.seg = 0;", "this.gate = 1; this.amp.level = 0; this.amp.seg = 0;"],
  OUT_WRAP: ["return sat16(floor(floor(y * ae", "return ((v) => (v << 16) >> 16)(floor(floor(y * ae"],
  LFSR_TAP: ["(s >> 15) ^ s ^", "(s >> 14) ^ s ^"],
  SHARK_BLAMP_SIGN: ["tri(ph) + blamp(", "tri(ph) - blamp("],
  DRIFT_LEAK_FLOOR: ["((da[k] + 32) >> 6)", "(da[k] >> 6)"],
  // JavaScript-only defects: a 32-bit shift where the product needs 38 bits,
  // and truncation toward zero where the model floors.
  INT32_OVERFLOW: ["floor((g * (tanhFx(u) - this.lw0)) / 2048)", "((g * (tanhFx(u) - this.lw0)) >> 11)"],
  TRUNC_NOT_FLOOR: ["floor((this.ly3 >> 5) * this.ogain * P16)", "Math.trunc((this.ly3 >> 5) * this.ogain * P16)"],
};

async function loadEngine(bug) {
  if (!bug) return import(pathToFileURL(join(LISTEN, "voice_fx.mjs")));
  const [from, to] = BUGS[bug];
  const src = readFileSync(join(LISTEN, "voice_fx.mjs"), "utf8");
  if (src.split(from).length !== 2) throw new Error(`${bug}: its text is not in voice_fx.mjs exactly once`);
  const dir = mkdtempSync(join(tmpdir(), "listen-parity-"));
  try {
    writeFileSync(join(dir, "voice_fx.mjs"), src.replace(from, () => to));
    copyFileSync(join(LISTEN, "data.mjs"), join(dir, "data.mjs"));
    return await import(pathToFileURL(join(dir, "voice_fx.mjs")));
  } finally { rmSync(dir, { recursive: true }); }
}

let meta, want;
// Called inside main's error handler: an unhandled throw exits 1, which is the
// code for "the samples differ".
function loadVectors() {
  meta = JSON.parse(readFileSync(join(LISTEN, "vectors", "voice.json"), "utf8"));
  const raw = readFileSync(join(LISTEN, "vectors", meta.samples));
  if (raw.length !== 2 * meta.frames || meta.frames < 48000) throw new Error("vector file is short");
  want = Array.from({ length: meta.frames }, (_, i) => raw.readInt16LE(2 * i));
}

function run({ VoiceFx }) {
  const v = new VoiceFx(), y = new Array(meta.frames);
  let p = 0;
  for (let i = 0; i < meta.frames; i++) {
    for (; p < meta.writes.length && meta.writes[p][0] === i; p++) {
      const [, a, d, f] = meta.writes[p];
      v.write(a, d, f);
    }
    y[i] = v.step();
  }
  if (p !== meta.writes.length) throw new Error("not every write was applied");
  return { y, state: v.state() };
}

function compare({ y, state }) {
  let n = 0, first = -1;
  for (let i = 0; i < y.length; i++) if (y[i] !== want[i]) { n++; if (first < 0) first = i; }
  const st = state.length !== meta.state.length || state.some((s, i) => s !== meta.state[i]);
  const seg = first < 0 ? null : meta.segments.findLast(([, f0]) => f0 <= first)[0];
  return { n, first, seg, st };
}
const text = (r) => `${r.n} of ${meta.frames} samples differ`
  + (r.first < 0 ? "" : `, first at frame ${r.first} (${r.seg})`) + `; final state ${r.st ? "DIFFERS" : "identical"}`;

// Register values the page's host computes, against the Python host's.
async function compareHost() {
  const h = await import(pathToFileURL(join(LISTEN, "host.mjs")));
  let n = 0, bad = 0;
  const eq = (a, b) => { n++; if (JSON.stringify(a) !== JSON.stringify(b)) bad++; };
  const sorted = (w) => [...w].sort((a, b) => a[0] - b[0]);
  for (const c of meta.host) {
    // patch_to_writes lists WN twice; compare the resulting image.
    eq(sorted(Object.entries(Object.fromEntries(h.patchWrites(c.patch)))), sorted(Object.entries(Object.fromEntries(c.writes))));
  }
  for (const c of meta.keys) {
    const host = new h.KeyHost(), got = [];
    for (const [f, kind, note] of c.events) for (const w of host.event(kind === "on", note, c.patch)) got.push([f, ...w]);
    eq(got, c.writes);
  }
  for (const [note, dt, inc, trk] of meta.notes) eq([h.noteInc(note, dt), h.noteTrack(note, 0.35)], [inc, trk]);
  return { n, bad };
}

async function main(args) {
  loadVectors();
  const clean = await loadEngine(null);
  if (args[0] === "--bench") {
    run(clean); // warm up
    const t0 = performance.now();
    for (let i = 0; i < 5; i++) run(clean);
    const s = (performance.now() - t0) / 1000, audio = (5 * meta.frames) / 48000;
    console.log(`${audio.toFixed(1)} s of audio in ${s.toFixed(3)} s: ${(audio / s).toFixed(0)}x real time (node ${process.version})`);
    return 0;
  }
  if (args[0] === "--inject") {
    if (!BUGS[args[1]]) { console.log(`unknown bug; one of ${Object.keys(BUGS).join(" ")}`); return 2; }
    const c = compare(run(clean));
    if (c.n || c.st) throw new Error(`the unbroken port does not match, so a mismatch would prove nothing: ${text(c)}`);
    const r = compare(run(await loadEngine(args[1])));
    console.log(`${args[1]}: ${text(r)}`);
    return r.n || r.st ? 1 : 0;
  }
  const r = compare(run(clean));
  if (r.n || r.st) { console.log(`FAIL: ${text(r)}`); return 1; }
  if (args[0] === "--controls") {
    let missed = 0;
    for (const bug of Object.keys(BUGS)) {
      const m = compare(run(await loadEngine(bug)));
      const caught = m.n > 0;
      if (!caught) missed++;
      console.log(`${caught ? "CAUGHT" : "MISSED"} ${bug}: ${text(m)}`);
    }
    console.log(missed ? `FAIL: ${missed} injected bug(s) not caught` : `PASS: clean run identical, ${Object.keys(BUGS).length} injected bugs all caught`);
    return missed ? 1 : 0;
  }
  const h = await compareHost();
  if (h.bad) { console.log(`FAIL: ${h.bad} of ${h.n} host conversions differ`); return 1; }
  console.log(`PASS: ${text(r)}; ${meta.writes.length} register writes; ${h.n} host conversions identical`);
  return 0;
}

try { process.exitCode = await main(process.argv.slice(2)); } catch (e) { console.error(`DID NOT RUN: ${e.message}`); process.exitCode = 2; }
