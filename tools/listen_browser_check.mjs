#!/usr/bin/env node
// Load docs/listen/ in a real headless Chrome and play it. Needs Node 22+ and
// Chrome (CHROME=/path/to/chrome to override); no npm packages.
//
//   node tools/listen_browser_check.mjs [--seconds 10] [--shot page.png] [--record out.json]
//
// Checks, in the page itself: it starts on a click; a computer key and a mouse
// press on an on-screen key each make non-silent audio and stop again; the
// cutoff slider darkens the sound; a held chord sounds for the full interval; the
// committed vectors match sample for sample through the AudioWorklet, and stop
// matching when one register is changed by one step; nothing was requested
// from any other host. Exit 0 pass, 1 fail, 2 REFUSED (bad interval or no browser).
import { spawn } from "node:child_process";
import { createServer } from "node:http";
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { cpus, tmpdir } from "node:os";
import { dirname, extname, join, normalize } from "node:path";
import { fileURLToPath } from "node:url";

const LISTEN = join(dirname(fileURLToPath(import.meta.url)), "..", "docs", "listen");
const arg = (n, d) => { const i = process.argv.indexOf(n); return i < 0 ? d : process.argv[i + 1]; };
const seconds = Number(arg("--seconds", 10));
if (!Number.isFinite(seconds) || seconds < 0.25 || seconds * 1000 > 0x7fffffff) {
  console.log("REFUSED: --seconds must cover two worklet reports (at least 0.25 s) and fit a browser timer");
  process.exit(2);
}
const chrome = [process.env.CHROME, "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
  "/usr/bin/google-chrome", "/usr/bin/chromium"].find((p) => p && existsSync(p));
if (!chrome || typeof WebSocket === "undefined") { console.log("REFUSED: needs Chrome and Node 22 or later"); process.exit(2); }

const TYPES = { ".html": "text/html", ".mjs": "text/javascript", ".css": "text/css", ".json": "application/json", ".svg": "image/svg+xml", ".mp3": "audio/mpeg", ".wav": "audio/wav" };
const server = createServer((q, r) => {
  const p = normalize(decodeURIComponent(new URL(q.url, "http://x").pathname)), f = join(LISTEN, p === "/" ? "index.html" : p);
  if (!f.startsWith(LISTEN) || !existsSync(f)) { r.writeHead(404).end(); return; }
  r.writeHead(200, { "content-type": TYPES[extname(f)] ?? "application/octet-stream" }).end(readFileSync(f));
});
await new Promise((ok) => server.listen(0, "127.0.0.1", ok));
const url = `http://127.0.0.1:${server.address().port}/`;

const profile = mkdtempSync(join(tmpdir(), "listen-chrome-"));
// No autoplay override: the page must start from a real click.
const proc = spawn(chrome, ["--headless=new", "--remote-debugging-port=0", `--user-data-dir=${profile}`, "--no-first-run",
  "--mute-audio", "--window-size=1000,1500", "about:blank"], { stdio: ["ignore", "ignore", "pipe"] });
const sleep = (ms) => new Promise((ok) => setTimeout(ok, ms));
const fails = [], result = { seconds };
const check = (ok, what) => { console.log(`${ok ? "ok  " : "FAIL"} ${what}`); if (!ok) fails.push(what); };

// Runs in the page. The timer must finish even when the context is suspended
// or the worklet stops reporting. Only new reports count, including for silence.
async function observe(ms) {
  const ctx = parasynth.context(), under = () => ctx.playbackStats?.underrunDuration ?? null;
  const a = parasynth.stats(), u0 = under(), start = performance.now();
  if (!a) throw new Error("no worklet reports after startup");
  let peak = null, minPeak = null, frame = a.frame, continuous = ctx.state === "running";
  parasynth.onStats = (s) => {
    if (s.frames <= 0 || s.frame !== frame + s.frames) continuous = false;
    frame = s.frame;
    peak = Math.max(peak ?? 0, s.peak);
    minPeak = Math.min(minPeak ?? Infinity, s.peak);
  };
  try {
    // A fractional delay can be rounded down by setTimeout.
    while (performance.now() - start < ms) {
      await new Promise((ok) => setTimeout(ok, Math.ceil(ms - (performance.now() - start))));
    }
  } finally { delete parasynth.onStats; }
  const end = performance.now(), b = parasynth.stats(), u1 = under();
  const wallSeconds = (end - start) / 1000, audioSeconds = (b.frame - a.frame) / ctx.sampleRate;
  // The worklet reports every 4,800 frames rounded up to a block (4,864
  // frames, 101.3 ms). Allow one report plus scheduling jitter at the edges.
  const slackMs = 125;
  const fresh = continuous && ctx.state === "running" && b.frame > a.frame && peak !== null
    && start - a.at <= slackMs && end - b.at <= slackMs && Math.abs(audioSeconds - wallSeconds) <= slackMs / 1000;
  return { wallSeconds, audioSeconds, fresh, peak, minPeak, underrunSeconds: u0 === null ? null : u1 - u0 };
}

try {
  const ws = await new Promise((ok, no) => {
    let buf = "";
    proc.stderr.on("data", (d) => { buf += d; const m = buf.match(/DevTools listening on (ws:\S+)/); if (m) ok(m[1]); });
    proc.on("exit", () => no(new Error("Chrome exited before it was ready")));
    setTimeout(() => no(new Error("Chrome did not start in 30 s")), 30000).unref();
  });
  const sock = new WebSocket(ws);
  await new Promise((ok, no) => { sock.onopen = ok; sock.onerror = no; });
  let id = 0;
  const waiting = new Map(), requests = [], errors = [];
  sock.onmessage = (e) => {
    const m = JSON.parse(e.data);
    if (m.id) { const w = waiting.get(m.id); waiting.delete(m.id); if (m.error) w.no(new Error(m.error.message)); else w.ok(m.result); }
    else if (m.method === "Network.requestWillBeSent") requests.push(m.params.request.url);
    else if (m.method === "Runtime.exceptionThrown") errors.push(m.params.exceptionDetails.exception?.description ?? m.params.exceptionDetails.text);
    else if (m.method === "Log.entryAdded" && m.params.entry.level === "error") errors.push(m.params.entry.text);
  };
  const call = (method, params = {}, sessionId) => new Promise((ok, no) => {
    waiting.set(++id, { ok, no });
    sock.send(JSON.stringify({ id, method, params, sessionId }));
  });
  const { targetInfos } = await call("Target.getTargets");
  const { sessionId } = await call("Target.attachToTarget", { targetId: targetInfos.find((t) => t.type === "page").targetId, flatten: true });
  const cdp = (m, p) => call(m, p, sessionId);
  const js = async (expression) => {
    const r = await cdp("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
    if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description ?? r.exceptionDetails.text);
    return r.result.value;
  };
  const centre = (sel) => js(`(() => { const e = document.querySelector(${JSON.stringify(sel)}); e.scrollIntoView({ block: "center" }); const b = e.getBoundingClientRect(); return [b.x + b.width / 2, b.y + b.height * 0.8]; })()`);
  const mouse = async (type, [x, y]) => cdp("Input.dispatchMouseEvent", { type, x, y, button: "left", buttons: type === "mouseReleased" ? 0 : 1, clickCount: 1 });
  const click = async (sel) => { const at = await centre(sel); await mouse("mousePressed", at); await mouse("mouseReleased", at); };
  const key = (type, code, k) => cdp("Input.dispatchKeyEvent", { type, code, key: k, windowsVirtualKeyCode: k.toUpperCase().charCodeAt(0) });
  const playback = (ms) => js(`(${observe})(${ms})`);
  const peakOver = async (ms) => {
    const r = await playback(ms);
    return r.fresh ? r.peak : null;
  };

  const slide = (k, v) => js(`(() => { const e = document.getElementById("k-${k}"); e.value = ${v}; e.dispatchEvent(new Event("input")); })()`);
  // sample-to-sample change over level, averaged over 10 windows: rises with high-frequency content
  const brightness = () => js(`(async () => { let d = 0, e = 0; const b = new Float32Array(2048);
    for (let n = 0; n < 10; n++) { await new Promise((ok) => setTimeout(ok, 50)); parasynth.analyser().getFloatTimeDomainData(b);
      for (let i = 1; i < b.length; i++) { d += (b[i] - b[i - 1]) ** 2; e += b[i] ** 2; } } return Math.sqrt(d / e); })()`);

  for (const d of ["Network", "Runtime", "Log", "Page"]) await cdp(`${d}.enable`);
  await cdp("Page.navigate", { url });
  for (let i = 0; i < 100 && !(await js("!!globalThis.parasynth && document.querySelectorAll('#clips li').length > 0")); i++) await sleep(50);
  const clips = await js("[...document.querySelectorAll('#clips .meta')].map((m) => m.textContent)");
  check(clips.length === 6 && clips.every((c) => c.startsWith("Configuration: ")), `${clips.length} clips listed, each with its configuration`);

  await click("#start");
  for (let i = 0; i < 100 && !(await js("!!parasynth.stats()")); i++) await sleep(50);
  check(await js("parasynth.context().currentTime > 0"), "audio starts on a click");
  await sleep(300);
  check(await peakOver(400) === 0, "silent before any key");

  await key("keyDown", "KeyA", "a");
  await sleep(200);
  result.keyPeak = await peakOver(400);
  check(result.keyPeak > 1000, `computer key A: peak ${result.keyPeak} of 32767`);
  await key("keyUp", "KeyA", "a");
  await sleep(900);
  check(await peakOver(300) === 0, "silent again after key up");

  const at = await centre('[data-note="57"]');
  await mouse("mousePressed", at);
  await sleep(600);
  result.mousePeak = await peakOver(300);
  const bright = [await brightness()];
  await slide("cutoff", 1000);
  await sleep(600);
  bright.push(await brightness());
  await slide("cutoff", 0);
  await slide("depth", 0);
  await sleep(600);
  bright.push(await brightness());
  result.brightness = bright;
  await mouse("mouseReleased", at);
  check(result.mousePeak > 1000, `on-screen key: peak ${result.mousePeak} of 32767`);
  // Peak level would be the wrong test: a low-pass filter still passes the fundamental. A pure
  // 220 Hz sine reads 2*pi*220/48000 = 0.0288 here; a closed filter must leave no more than that.
  check(bright[1] > 2 * bright[0] && bright[2] > 0 && bright[2] < 0.0288,
    `cutoff slider: brightness ${bright[0].toFixed(4)} as set, ${bright[1].toFixed(4)} fully open, ${bright[2].toFixed(4)} closed`);
  // Changing presets calls releaseAll(), which would hide a lost pointer-up.
  await sleep(900);
  result.mouseReleasePeak = await peakOver(300);
  check(result.mouseReleasePeak === 0 && await js("!document.querySelector('.key.on')"),
    `silent after mouse release, no key lit (peak ${result.mouseReleasePeak})`);

  // real time: a held three-note chord, audio produced against the wall clock
  await js("(() => { const p = document.getElementById('preset'); p.value = 'para'; p.dispatchEvent(new Event('change')); })()");
  for (const [c, k] of [["KeyA", "a"], ["KeyD", "d"], ["KeyG", "g"]]) await key("keyDown", c, k);
  await sleep(600);
  const { wallSeconds, audioSeconds, fresh, peak, minPeak, underrunSeconds } = await playback(seconds * 1000);
  if (arg("--shot")) writeFileSync(arg("--shot"), Buffer.from((await cdp("Page.captureScreenshot", { captureBeyondViewport: true })).data, "base64"));
  for (const [c, k] of [["KeyA", "a"], ["KeyD", "d"], ["KeyG", "g"]]) await key("keyUp", c, k);
  Object.assign(result, { wallSeconds, audioSeconds, freshFrames: fresh, realtimeRatio: audioSeconds / wallSeconds,
    underrunSeconds, chordPeak: peak, minChordPeak: minPeak });
  check(fresh && wallSeconds >= seconds && (underrunSeconds === null || underrunSeconds === 0),
    `live playback: ${audioSeconds.toFixed(2)} s of audio in ${wallSeconds.toFixed(2)} s of wall time (${seconds} s requested)`
    + `${fresh ? "" : ", missing or stale frames"}; Chrome reports ${underrunSeconds ?? "no figure for"} s of dropouts`);
  check(peak > 1000 && minPeak > 0, `held chord: peaks ${minPeak} to ${peak} of 32767`);

  const good = await js("parasynth.verify()"), bad = await js("parasynth.verify(true)");
  Object.assign(result, { verify: good, control: bad });
  check(good.bad === 0 && good.frames > 48000, `in-page comparison: ${good.bad} of ${good.frames} samples differ; ${good.speed.toFixed(1)}x real time offline`);
  check(bad.bad > 0, `control, one register changed by one step: ${bad.bad} samples differ`);

  const outside = requests.filter((u) => !u.startsWith(url) && !u.startsWith("data:") && !u.startsWith("blob:"));
  check(requests.length > 5 && outside.length === 0, `${requests.length} requests, ${outside.length} to other hosts`);
  check(errors.length === 0, `no page errors${errors.length ? `: ${errors.join(" | ")}` : ""}`);
  result.browser = (await call("Browser.getVersion")).product;
  result.cpu = cpus()[0].model;
  result.pass = fails.length === 0;
  console.log(`${result.pass ? "PASS" : "FAIL"}: ${result.browser}, ${result.cpu}`);
  if (arg("--record")) writeFileSync(arg("--record"), `${JSON.stringify(result, null, 1)}\n`);
  sock.close();
} catch (e) { console.log(`FAIL: ${e.message}`); fails.push(e.message); } finally {
  const gone = new Promise((ok) => proc.on("exit", ok));
  proc.kill();
  await Promise.race([gone, sleep(5000)]);
  server.close();
  rmSync(profile, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
}
process.exit(fails.length ? 1 : 0);
