#!/usr/bin/env node
// Keys pressed while the playground's audio is still starting. Runs the real
// docs/listen/app.mjs against a stub page and a stub audio context whose
// start-up steps finish when this script says so, and plays the writes the
// page posts through the real voice.
//
//   node tools/listen_startup.mjs              exit 0 pass, 1 fail, 2 did not run
//   node tools/listen_startup.mjs --control    take the guard out of press(): must exit 1
import { cpSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const LISTEN = join(dirname(fileURLToPath(import.meta.url)), "..", "docs", "listen");
const GUARD = "if (!node || down.get(src) === note) return;";
const settle = () => new Promise((ok) => setTimeout(ok, 5));

// ---- the page and the audio context, as far as app.mjs uses them -------------
function element() {
  const on = {};
  return {
    on, dataset: {}, style: {}, classList: { toggle() {} }, value: "", textContent: "",
    addEventListener(t, f) { on[t] = f; }, append() {}, replaceChildren() {}, setAttribute() {}, blur() {},
    getContext: () => ({ clearRect() {}, beginPath() {}, lineTo() {}, stroke() {} }),
  };
}
let ids, win, posts, gates;
function freshPage() {
  ids = new Map(); win = {}; posts = []; gates = {};
  const step = (name) => new Promise((ok) => { gates[name] = ok; });
  Object.assign(globalThis, {
    document: {
      getElementById(id) { if (!ids.has(id)) ids.set(id, element()); return ids.get(id); },
      createElement: element, querySelector: () => null, addEventListener() {}, hidden: false,
    },
    addEventListener(t, f) { win[t] = f; },
    Option: class {}, getComputedStyle: () => ({}), requestAnimationFrame() {},
    fetch: async () => ({ ok: true, json: async () => [] }),
    AudioContext: class {
      constructor({ sampleRate }) { this.sampleRate = sampleRate; this.audioWorklet = { addModule: () => step("module") }; }
      resume() { return step("resume"); }
    },
    AudioWorkletNode: class {
      constructor() { this.port = { postMessage: (w) => posts.push(...w) }; }
      connect(x) { return x; }
    },
    AnalyserNode: class { connect(x) { return x; } getFloatTimeDomainData() {} },
  });
}
const key = (type, code) => win[type]({ code, target: {}, preventDefault() {} });

// ---- start-up sequences --------------------------------------------------------
// `before`, `loading`, `resuming`: what the player does at each stage. Then, with
// audio on, `play` is pressed: it must sound, at once and at its own pitch.
const SCENARIOS = {
  "no early key": { play: "KeyA" },
  "A held from resume(), then S": { resuming: () => key("keydown", "KeyA"), play: "KeyS" },
  "A held from module load, then S": { loading: () => key("keydown", "KeyA"), play: "KeyS" },
  "A tapped before start, then the self-oscillating preset, then A": {
    before() {
      key("keydown", "KeyA"); key("keyup", "KeyA");
      ids.get("preset").on.change({ target: { value: "whistle", blur() {} } });
    },
    play: "KeyA",
  },
};
const NOTE = { KeyA: 48, KeyS: 50 };

async function scenario(dir, n, s) {
  freshPage();
  const url = (f) => pathToFileURL(join(dir, f)).href;
  const { REG, VoiceFx } = await import(url("voice_fx.mjs")), { noteInc } = await import(url("host.mjs"));
  await import(`${url("app.mjs")}?run=${n}`); // the query makes a fresh copy of the page's state
  s.before?.();
  ids.get("start").on.click();
  await settle(); s.loading?.();
  gates.module(); await settle(); s.resuming?.();
  gates.resume(); await settle();
  if (ids.get("start").textContent !== "Audio is on") throw new Error(`the page did not start: ${ids.get("status").textContent}`);
  const patch = posts.splice(0), bad = [];
  if (patch.some(([a]) => a === REG.GATE_ON || a === REG.INC)) bad.push("a note was sent before any key");
  key("keydown", s.play);
  const inc = posts.find(([a]) => a === REG.INC), want = noteInc(NOTE[s.play], 0);
  if (!posts.some(([a]) => a === REG.GATE_ON)) bad.push("no gate");
  if (!inc || inc[1] !== want || inc[2] !== 1) bad.push(`oscillator 1 got ${JSON.stringify(inc)}, want a jump to ${want}`);
  const v = new VoiceFx();
  let peak = 0;
  for (const w of [...patch, ...posts.splice(0)]) v.write(...w);
  for (let i = 0; i < 9600; i++) peak = Math.max(peak, Math.abs(v.step()));
  if (peak < 1000) bad.push(`peak ${peak} of 32767 in 0.2 s`);
  key("keyup", s.play);
  if (!posts.some(([a]) => a === REG.GATE_OFF)) bad.push("the gate stays on after key up");
  return { bad, peak };
}

async function main(control) {
  const dir = mkdtempSync(join(tmpdir(), "listen-startup-"));
  try {
    for (const f of ["app.mjs", "host.mjs", "voice_fx.mjs", "data.mjs"]) cpSync(join(LISTEN, f), join(dir, f));
    if (control) {
      const src = readFileSync(join(dir, "app.mjs"), "utf8");
      if (src.split(GUARD).length !== 2) throw new Error("the guard is not in app.mjs exactly once");
      writeFileSync(join(dir, "app.mjs"), src.replace(GUARD, "if (down.get(src) === note) return;"));
    }
    let n = 0, failed = 0;
    for (const [name, s] of Object.entries(SCENARIOS)) {
      const { bad, peak } = await scenario(dir, n++, s);
      if (bad.length) failed++;
      console.log(bad.length ? `FAIL ${name}: ${bad.join("; ")}` : `ok   ${name}: peak ${peak}`);
    }
    return failed ? 1 : 0;
  } finally { rmSync(dir, { recursive: true }); }
}

try { process.exitCode = await main(process.argv[2] === "--control"); } catch (e) { console.error(`DID NOT RUN: ${e.stack}`); process.exitCode = 2; }
