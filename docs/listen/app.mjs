// The playground page: keys and sliders -> register writes -> AudioWorklet.
import { PRESETS } from "./data.mjs";
import { CONFIG, REG, SR } from "./voice_fx.mjs";
import { KeyHost, patchWrites } from "./host.mjs";

const $ = (id) => document.getElementById(id);
const clone = (x) => JSON.parse(JSON.stringify(x));
const secs = (v) => (v < 1 ? `${Math.round(v * 1000)} ms` : `${v.toFixed(2)} s`);

// label, min, max, logarithmic?, read, write, format
const env = (key, i, label, min, max) => [label, min, max, i !== 2, (p) => p[key][i],
  (p, v) => { p[key][i] = v; }, i === 2 ? (v) => `${Math.round(v * 100)} %` : secs];
const KNOBS = {
  cutoff: ["Cutoff", 30, 12000, true, (p) => p.cutoff[0], (p, v) => {
    const r = p.cutoff[1] / p.cutoff[0];
    p.cutoff = [v, v * r];
  }, (v) => `${Math.round(v)} Hz`],
  depth: ["Filter envelope depth", 0, 7, false, (p) => Math.log2(p.cutoff[1] / p.cutoff[0]),
    (p, v) => { p.cutoff[1] = p.cutoff[0] * 2 ** v; }, (v) => `${v.toFixed(1)} octaves`],
  res: ["Resonance", 0, 1.1, false, (p) => p.q, (p, v) => { p.q = v; },
    (v) => (v >= 1 ? `${v.toFixed(2)} (rings)` : v.toFixed(2))],
  drive: ["Filter drive", 0.3, 5, true, (p) => p.drive, (p, v) => { p.drive = v; }, (v) => v.toFixed(1)],
  fa: env("fenv", 0, "Filter attack", 0.001, 2),
  fd: env("fenv", 1, "Filter decay", 0.005, 4),
  fs: env("fenv", 2, "Filter sustain", 0, 1),
  fr: env("fenv", 3, "Filter release", 0.005, 4),
  aa: env("amp", 0, "Volume attack", 0.001, 2),
  ad: env("amp", 1, "Volume decay", 0.005, 4),
  as: env("amp", 2, "Volume sustain", 0, 1),
  ar: env("amp", 3, "Volume release", 0.005, 4),
  vol: ["Output level", 0, 1, false, (p) => p.vol, (p, v) => { p.vol = v; }, (v) => `${Math.round(v * 100)} %`],
};

let patch = clone(Object.values(PRESETS)[0]), base = 48;
let ctx = null, node = null, analyser = null, origin = null, last = null;
let image = new Map(); // register address -> value last sent
const host = new KeyHost();
const down = new Map(); // what pressed it -> MIDI note

function send(writes) { if (node && writes.length) node.port.postMessage(writes); }
function sendPatch() {
  if (!node) return;
  const fresh = patchWrites(patch).filter(([a, d]) => image.get(a) !== d);
  for (const [a, d] of fresh) image.set(a, d);
  send(fresh.map(([a, d]) => [a, d, 0]));
}

// ---- audio -----------------------------------------------------------------
async function start() {
  if (!globalThis.AudioWorkletNode) throw new Error("This browser cannot run the voice here. Open the page over https or from localhost.");
  const c = new AudioContext({ sampleRate: SR, latencyHint: "interactive" });
  if (c.sampleRate !== SR) {
    await c.close();
    throw new Error(`The voice runs at ${SR} Hz only; this browser gave ${c.sampleRate} Hz.`);
  }
  await c.audioWorklet.addModule("worklet.mjs");
  const n = new AudioWorkletNode(c, "parasynth", { numberOfInputs: 0, outputChannelCount: [2] });
  n.onprocessorerror = () => { $("status").textContent = "The audio code stopped with an error. Reload the page."; };
  n.port.onmessage = (e) => onStats(e.data);
  analyser = new AnalyserNode(c, { fftSize: 2048 });
  n.connect(analyser).connect(c.destination);
  await c.resume();
  ctx = c; node = n; image = new Map(); origin = null;
  sendPatch();
  $("start").textContent = "Audio is on";
  draw();
}

function onStats(s) {
  const now = performance.now();
  if (!origin) origin = { now, frame: s.frame };
  last = { ...s, wall: (now - origin.now) / 1000, rendered: (s.frame - origin.frame) / SR };
  const db = s.peak ? `${(20 * Math.log10(s.peak / 32768)).toFixed(1)} dBFS` : "silent";
  $("status").textContent = `Peak ${db}${s.peak >= 32767 ? " (clipping)" : ""}.`;
}

function draw() {
  const cv = $("scope"), g = cv.getContext("2d"), buf = new Float32Array(1024);
  const tick = () => {
    analyser.getFloatTimeDomainData(buf);
    g.clearRect(0, 0, cv.width, cv.height);
    g.strokeStyle = getComputedStyle(cv).color;
    g.lineWidth = 2;
    g.beginPath();
    buf.forEach((v, i) => g.lineTo((i / 1023) * cv.width, (0.5 - v * 0.48) * cv.height));
    g.stroke();
    requestAnimationFrame(tick);
  };
  tick();
}

// ---- keys ------------------------------------------------------------------
const PC = ["KeyA", "KeyW", "KeyS", "KeyE", "KeyD", "KeyF", "KeyT", "KeyG", "KeyY", "KeyH", "KeyU", "KeyJ",
  "KeyK", "KeyO", "KeyL", "KeyP", "Semicolon"];
const NAMES = ["C", "C sharp", "D", "D sharp", "E", "F", "F sharp", "G", "G sharp", "A", "A sharp", "B"];

function light(n, on) { document.querySelector(`[data-note="${n}"]`)?.classList.toggle("on", on); }
function press(src, note) {
  // Until the voice can hear it, a key must not count as held or as the first
  // note: the host would then leave out the gate or the jump to pitch.
  if (!node || down.get(src) === note) return;
  const sounding = [...down.values()].includes(note), old = down.get(src);
  down.set(src, note);
  light(note, true);
  // the new key goes down before the old one comes up, so a slide is legato
  if (!sounding) send(host.event(true, note, patch));
  if (old !== undefined) lift(old);
}
function release(src) {
  const note = down.get(src);
  if (note === undefined) return;
  down.delete(src);
  lift(note);
}
function lift(note) {
  if ([...down.values()].includes(note)) return;
  light(note, false);
  send(host.event(false, note, patch));
}
function releaseAll() { [...down.keys()].forEach(release); }

function buildKeys() {
  releaseAll();
  const el = $("keys"), w = 100 / 15;
  el.replaceChildren();
  let x = 0;
  for (let i = 0; i <= 24; i++) {
    const b = document.createElement("button"), black = NAMES[i % 12].includes("sharp");
    b.className = `key ${black ? "b" : "w"}`;
    b.dataset.note = base + i;
    b.tabIndex = -1;
    b.setAttribute("aria-label", `${NAMES[i % 12]} ${Math.floor((base + i) / 12) - 1}`);
    b.style.left = `${black ? x * w - w * 0.3 : x * w}%`;
    b.style.width = `${black ? w * 0.6 : w}%`;
    b.textContent = PC[i] ? PC[i].replace("Key", "").replace("Semicolon", ";") : "";
    if (!black) x++;
    el.append(b);
  }
  $("octave").textContent = base / 12 - 1;
}
function shift(d) {
  if (base + d < 24 || base + d > 84) return;
  releaseAll();
  base += d;
  buildKeys();
}
function noteAt(e) {
  const k = document.elementFromPoint(e.clientX, e.clientY)?.closest(".key");
  return k ? Number(k.dataset.note) : null;
}
function setupKeys() {
  const el = $("keys"), id = (e) => `p${e.pointerId}`;
  el.addEventListener("pointerdown", (e) => {
    e.preventDefault();
    el.setPointerCapture(e.pointerId);
    const n = noteAt(e);
    if (n !== null) press(id(e), n);
  });
  el.addEventListener("pointermove", (e) => {
    if (!el.hasPointerCapture(e.pointerId)) return;
    const n = noteAt(e);
    if (n === null) release(id(e)); else press(id(e), n);
  });
  for (const t of ["pointerup", "pointercancel", "lostpointercapture"]) el.addEventListener(t, (e) => release(id(e)));
  addEventListener("keydown", (e) => {
    if (e.ctrlKey || e.metaKey || e.altKey || e.repeat || e.target.tagName === "SELECT") return;
    const i = PC.indexOf(e.code);
    if (i >= 0) { e.preventDefault(); press(e.code, base + i); }
    else if (e.code === "KeyZ") shift(-12);
    else if (e.code === "KeyX") shift(12);
  });
  addEventListener("keyup", (e) => release(e.code));
  addEventListener("blur", releaseAll);
  document.addEventListener("visibilitychange", () => { if (document.hidden) releaseAll(); });
}

// ---- presets and sliders ---------------------------------------------------
function buildKnobs() {
  for (const [id, [label, min, max, log, , set, fmt]] of Object.entries(KNOBS)) {
    const l = document.createElement("label"), o = document.createElement("output"), i = document.createElement("input");
    Object.assign(i, { type: "range", min: 0, max: 1000, step: 1, id: `k-${id}` });
    o.id = `o-${id}`;
    i.addEventListener("input", () => {
      const x = i.value / 1000, v = log ? min * (max / min) ** x : min + (max - min) * x;
      set(patch, v);
      o.textContent = fmt(v);
      i.setAttribute("aria-valuetext", fmt(v));
      sendPatch();
    });
    l.append(label, o, i);
    $("knobs").append(l);
  }
}
function showKnobs() {
  for (const [id, [, min, max, log, get, , fmt]] of Object.entries(KNOBS)) {
    const v = get(patch), x = log ? Math.log(v / min) / Math.log(max / min) : (v - min) / (max - min);
    $(`k-${id}`).value = Math.round(1000 * Math.min(1, Math.max(0, x)));
    $(`k-${id}`).setAttribute("aria-valuetext", fmt(v));
    $(`o-${id}`).textContent = fmt(v);
  }
  $("mode").value = patch.mode;
}
function choose(name) {
  releaseAll();
  patch = clone(PRESETS[name]);
  $("preset").value = name;
  showKnobs();
  sendPatch();
}

// ---- clips -----------------------------------------------------------------
async function showClips() {
  const r = await fetch("audio/clips.json");
  if (!r.ok) throw new Error(`error ${r.status}`);
  for (const c of await r.json()) {
    const li = document.createElement("li"), t = document.createElement("b"), m = document.createElement("p");
    const a = document.createElement("audio"), d = document.createElement("a");
    t.textContent = c.title;
    m.className = "meta";
    Object.assign(a, { controls: true, preload: "none", src: `audio/${c.name}.mp3` });
    a.setAttribute("aria-label", c.title);
    Object.assign(d, { href: `audio/${c.name}.wav`, textContent: "WAV", download: "" });
    m.append(`Configuration: ${c.config}. ${c.seconds.toFixed(1)} s. `, d);
    li.append(t, a, m);
    $("clips").append(li);
  }
}

// ---- in-browser comparison -------------------------------------------------
// Renders the committed vectors through the same worklet, offline, and counts
// differing samples. `breakIt` changes one register by one step: a control.
async function verify(breakIt = false) {
  const get = async (p) => {
    const r = await fetch(`vectors/${p}`);
    if (!r.ok) throw new Error(`${p}: error ${r.status}`);
    return r;
  };
  const meta = await (await get("voice.json")).json();
  const view = new DataView(await (await get(meta.samples)).arrayBuffer());
  if (view.byteLength !== 2 * meta.frames) throw new Error("the recorded answer is the wrong length");
  const script = meta.writes;
  if (breakIt) script.find((w) => w[1] === REG.K)[2] += 1;
  const off = new OfflineAudioContext(1, meta.frames, SR);
  await off.audioWorklet.addModule("worklet.mjs");
  new AudioWorkletNode(off, "parasynth", { numberOfInputs: 0, outputChannelCount: [1], processorOptions: { script } })
    .connect(off.destination);
  const t0 = performance.now(), y = (await off.startRendering()).getChannelData(0), ms = performance.now() - t0;
  let bad = 0;
  for (let i = 0; i < meta.frames; i++) if (y[i] * 32768 !== view.getInt16(2 * i, true)) bad++;
  return { frames: meta.frames, bad, ms, speed: meta.frames / SR / (ms / 1000) };
}

$("config").textContent = `${CONFIG}. This is the one that fits a quarter slot at placement.`;
for (const [k, p] of Object.entries(PRESETS)) $("preset").append(new Option(p.label, k));
buildKnobs();
setupKeys();
buildKeys();
choose(Object.keys(PRESETS)[0]);
$("start").addEventListener("click", async () => {
  $("start").disabled = true;
  try { await start(); } catch (e) { $("status").textContent = e.message; $("start").disabled = false; }
});
$("preset").addEventListener("change", (e) => { choose(e.target.value); e.target.blur(); });
$("mode").addEventListener("change", (e) => { releaseAll(); patch.mode = e.target.value; e.target.blur(); });
$("down").addEventListener("click", () => shift(-12));
$("up").addEventListener("click", () => shift(12));
$("verify").addEventListener("click", async () => {
  $("verify").disabled = true;
  $("result").textContent = "Running.";
  try {
    const r = await verify();
    $("result").textContent = r.bad ? `${r.bad} of ${r.frames} samples differ. This browser does not match the model.`
      : `All ${r.frames} samples match. Rendered ${r.speed.toFixed(0)} times faster than real time.`;
  } catch (e) { $("result").textContent = `Could not run: ${e.message}`; }
  $("verify").disabled = false;
});
showClips().catch((e) => { $("clips").textContent = `The clip list did not load (${e.message}).`; });

// For tools/listen_browser_check.mjs.
globalThis.parasynth = { verify, analyser: () => analyser, stats: () => last, context: () => ctx };
