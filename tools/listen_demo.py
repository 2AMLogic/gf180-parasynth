#!/usr/bin/env python3
"""The listening demo under docs/listen/: clips, browser-playground data and
the parity vectors, all from the FIXED-POINT model (model/voice_fx.py), never
from the float audition code.

    python tools/listen_demo.py data              # docs/listen/data.mjs (ROMs, presets)
    python tools/listen_demo.py vectors           # docs/listen/vectors/ (what the JS port must match)
    python tools/listen_demo.py clips [--jobs 4]  # docs/listen/audio/*.wav, *.mp3, clips.json (needs lame)
    python tools/listen_demo.py check             # data + vectors + clip files are what this tree yields
    python tools/listen_demo.py check --clips     # ... and re-render every clip (minutes)
    python tools/listen_demo.py rtl NAME          # play one voice clip through rtl-sketch/voice_dp.v
    python tools/listen_demo.py rtl NAME --inject KEFF   # require a clean pass, then a mismatch at k_eff

Exit: 0 ok, 1 something differs, 2 REFUSED (could not be checked).

CONFIGURATION. Every voice render here is the SINGLE-RATE voice
(VoiceFx() with no 2x option; the RTL without VOICE_OSC_2X / VOICE_FILTER_2X),
the one docs/pnr-voice-only.md reports as fitting a quarter slot at placement.
The 2x voice of the FPGA image does not fit one and is not rendered.

THE VECTORS are rtl-sketch/verify_voice.py's own `quick` scenarios -- the
stimulus the RTL is compared on -- followed by every playground preset with
its filter, resonance and envelope registers moved under a held note. So the
port is held to the same answers as the RTL, plus the thing only the
playground does.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile
import wave
from concurrent.futures import ProcessPoolExecutor

ROOT = pathlib.Path(__file__).resolve().parent.parent
for _p in ("model", "audition", "rtl-sketch"):
    sys.path.insert(0, str(ROOT / _p))

import numpy as np  # noqa: E402

import dsp  # noqa: E402
import fixed  # noqa: E402
import voice_fx as vf  # noqa: E402
from voice_fx import KeyHost, VoiceFx  # noqa: E402

SR = vf.SR
OUT = ROOT / "docs" / "listen"
CONFIG_VOICE = "single-rate voice (oscillator 1x, filter path 1x)"
CONFIG_DRUMS = "drum block alone, simulation-verified; NOT on the planned voice-only chip"

# ---- presets: physical units, the same keywords as VoiceFx.patch_regs ---------
# `mode` and `glide` are KeyHost policies. `vol` is the host's volume register.
PRESETS = {
    "bass": dict(label="Classic bass", mode="mono", glide="legato",
                 waves=["saw", "saw", "square"], detune=[0.0, 0.06, -12.0], mix=[1.0, 0.9, 0.6],
                 cutoff=[180, 2100], q=0.70, drive=1.9, track=0.25, vol=0.8, glide_s=0.06, drift_cents=1.5,
                 amp=[0.003, 0.18, 0.72, 0.09], fenv=[0.002, 0.16, 0.18, 0.08]),
    "growl": dict(label="Growl bass", mode="mono", glide="legato",
                  waves=["saw", "saw", "square"], detune=[0.0, 0.18, -12.0], mix=[1.0, 1.0, 0.8],
                  cutoff=[150, 1500], q=0.95, drive=3.2, track=0.2, vol=0.45, glide_s=0.05, drift_cents=1.5,
                  amp=[0.004, 0.3, 0.85, 0.12], fenv=[0.01, 0.35, 0.30, 0.15]),
    "lead": dict(label="Three-saw lead", mode="mono", glide="legato",
                 waves=["saw", "saw", "saw"], detune=[0.0, 0.08, -0.07], mix=[1.0, 0.8, 0.8],
                 cutoff=[700, 5200], q=0.66, drive=1.5, track=0.5, vol=0.85, glide_s=0.12, drift_cents=2.0,
                 amp=[0.02, 0.5, 0.80, 0.25], fenv=[0.05, 0.9, 0.35, 0.30]),
    "pluck": dict(label="Pluck", mode="mono", glide="off",
                  waves=["square", "saw", "square"], detune=[0.0, 0.05, -12.0], mix=[1.0, 0.7, 0.4],
                  cutoff=[260, 4600], q=0.72, drive=1.3, track=0.5, vol=0.8, glide_s=0.0, drift_cents=1.5,
                  amp=[0.001, 0.45, 0.0, 0.16], fenv=[0.001, 0.22, 0.0, 0.12]),
    "para": dict(label="Three-note chords (one filter)", mode="para", glide="off",
                 waves=["saw", "saw", "saw"], detune=[0.0, 0.04, -0.04], mix=[1.0, 1.0, 1.0],
                 cutoff=[300, 2600], q=0.45, drive=1.2, track=0.2, vol=0.8, glide_s=0.0, drift_cents=2.0,
                 amp=[0.06, 0.6, 0.85, 0.5], fenv=[0.25, 1.0, 0.45, 0.5]),
    "sweep": dict(label="Resonant sweep", mode="mono", glide="legato",
                  waves=["saw", "square", "saw"], detune=[0.0, -12.0, 0.08], mix=[1.0, 0.7, 0.9],
                  cutoff=[120, 7000], q=0.92, drive=1.4, track=0.1, vol=0.6, glide_s=0.08, drift_cents=1.5,
                  amp=[0.01, 1.2, 0.95, 0.6], fenv=[0.9, 1.6, 0.10, 0.9]),
    "whistle": dict(label="Self-oscillating filter", mode="mono", glide="always",
                    waves=["sine"], detune=[0.0], mix=[1.0],
                    cutoff=[200, 2600], q=1.06, drive=0.5, track=0.9, vol=0.7, glide_s=0.15, drift_cents=0.0,
                    amp=[0.03, 0.4, 0.85, 0.4], fenv=[0.25, 1.0, 0.5, 0.5]),
}


def image(preset: dict) -> dict:
    return VoiceFx.patch_regs(**{k: v for k, v in preset.items() if k not in ("label", "mode", "glide")})


# ---- data.mjs -------------------------------------------------------------------
def data_text() -> str:
    lad = fixed.LadderFx(**vf.LADDER_CFG)
    rom = dict(SINE=dsp._QUARTER, TANH=list(lad.tbl) + [fixed.TANH_GUARD],
               G_ROM=vf.make_g_rom(), K_ROM=vf.make_k_rom(), EXP_ROM=vf.EXP_ROM)
    lines = ["// GENERATED by tools/listen_demo.py data -- do not edit.",
             "// The voice's ROM contents and the playground's presets."]
    for name, t in rom.items():
        lines.append(f"export const {name} = [{','.join(str(int(x)) for x in t)}];")
    lines.append("export const PRESETS = " + json.dumps(PRESETS, indent=1) + ";")
    return "\n".join(lines) + "\n"


# ---- vectors --------------------------------------------------------------------
def final_state(v: VoiceFx) -> list:
    nz, lad = v.noise, v.ladder
    return [int(x) for x in (
        [o.phase for o in v.oscs] + [o.inc_acc for o in v.oscs]
        + [v.amp_env.level, v.filt_env.level, v.amp_env.seg, v.filt_env.seg, v.drift_cnt]
        + list(v.drift_acc) + [nz.lfsr, nz.y1, nz.y2, nz.rl, v.mod_sig]
        + list(lad.y) + [lad.d1, lad.d2])]


def preset_scenarios() -> list:
    """Each preset through the reference host, its knobs moved mid-note: the
    image changes every 480 frames while keys are held and released."""
    out = []
    for name, p in PRESETS.items():
        n, hop = 4800, 480
        regs = image(p)
        ev = [(0, "on", 45), (900, "on", 52), (1700, "on", 57), (2500, "off", 52),
              (3100, "off", 57), (3900, "off", 45)]
        writes = KeyHost(glide=p["glide"], mode=p["mode"]).writes(ev, regs, first_from_reset=True)
        for s in range(n // hop):
            x = s / (n // hop - 1)
            q = dict(p, cutoff=[p["cutoff"][0] * (1 + 3 * x), p["cutoff"][1] * (1 - 0.6 * x)],
                     q=p["q"] * (1 - 0.5 * x), amp=[p["amp"][0], p["amp"][1], p["amp"][2], 0.02 + 0.2 * x])
            out.append((f"preset-{name}", f"{p['label']}, knob step {s}", image(q),
                        [(w[0] - s * hop, *w[1:]) for w in writes if s * hop <= w[0] < (s + 1) * hop], hop))
    return out


def canon(x, eps: int = 0):
    """`x` with every float cut to 12 significant digits. Python's `**` is the
    C library's pow, whose last bit differs between macOS and Linux; the cut
    makes the committed value, and every write computed from it, the same on
    both. `eps` shifts each float by that many 2^-52 parts first: the test's
    stand-in for another libm."""
    if isinstance(x, dict):
        return {k: canon(v, eps) for k, v in x.items()}
    if isinstance(x, list):
        return [canon(v, eps) for v in x]
    return float(f"{x * (1 + eps * sys.float_info.epsilon):.12g}") if isinstance(x, float) else x


def host_patches(eps: int = 0) -> list:
    """Every preset with the sliders moved over their ranges (host conversions only)."""
    out = []
    for i, p in enumerate(PRESETS.values()):
        for j in range(24):
            x = j / 23
            out.append(canon(dict(
                p, cutoff=[30 * 300 ** x, 60 * 300 ** ((x * 7 + i / 7) % 1)], q=1.1 * x,
                drive=0.25 + 4 * x, vol=x, glide_s=0.5 * x * x,
                amp=[0.001 * 2000 ** x, 0.005 * 800 ** x, x, 0.005 * 800 ** x],
                fenv=[0.001 * 2000 ** x, 0.005 * 800 ** x, 1 - x, 0.005 * 800 ** x]), eps))
    return out


def make_vectors() -> tuple:
    import verify_voice as vv
    v = VoiceFx()
    f0, writes, ys, segs = 0, [], [], []
    for key, name, regs, wr, n in vv.scenarios("quick") + preset_scenarios():
        ys.append(v.play(regs, wr, n))
        writes += [[f, a, d, fl] for f, fl, a, d in
                   vv.patch_to_writes(regs, f0) + vv.model_writes_to_regs(wr, f0)]
        if segs and segs[-1][0] == key:
            segs[-1][2] += n
        else:
            segs.append([key, f0, n])
        f0 += n
    writes.sort(key=lambda w: w[0])                          # stable: list order within a frame
    host = [dict(patch=q, writes=[[a, d] for _, _, a, d in vv.patch_to_writes(image(q), 0)])
            for q in host_patches()]
    keys = []
    for p in PRESETS.values():
        ev = [(0, "on", 40), (1, "on", 47), (2, "on", 52), (3, "on", 59), (4, "off", 47), (5, "off", 59),
              (6, "off", 40), (7, "off", 52), (8, "on", 64), (9, "on", 64), (10, "off", 64)]
        w = KeyHost(glide=p["glide"], mode=p["mode"]).writes(ev, image(p))
        keys.append(dict(patch=p, events=ev,
                         writes=[[f, a, d, fl] for f, fl, a, d in vv.model_writes_to_regs(w, 0)]))
    notes = [[n, dt, VoiceFx.note_incs(n, [dt])[0], VoiceFx.note_track(n, 0.35)]
             for n in range(128) for dt in (0.0, 0.07, -12.0)]
    y = np.concatenate(ys).astype("<i2").tobytes()
    meta = dict(config=CONFIG_VOICE, frames=f0, samples="voice.i16", sha256=hashlib.sha256(y).hexdigest(),
                segments=segs, writes=writes, state=final_state(v), host=host, keys=keys, notes=notes)
    return json.dumps(meta, separators=(",", ":")) + "\n", y


# ---- scores ---------------------------------------------------------------------
# All note material is original to this file except BACH: the opening four bars
# of the Prelude, Cello Suite No. 1, BWV 1007 (J. S. Bach, c. 1720; public domain).
BPM = 120.0
STEP = 60.0 / BPM / 4.0                                       # one sixteenth
BACH = [43, 50, 59, 57, 59, 50, 59, 50] * 2 + [43, 52, 60, 59, 60, 52, 60, 52] * 2 \
    + [43, 54, 60, 59, 60, 54, 60, 54] * 2 + [43, 55, 59, 57, 59, 55, 59, 55] \
    + [43, 55, 59, 57, 59, 55, 59, 54]
BASS_BARS = [[(0, 33, 2), (2, 33, 1), (3, 45, 1), (5, 33, 1), (6, 36, 2), (8, 38, 2), (10, 38, 1), (12, 40, 2), (14, 31, 2)],
             [(0, 29, 2), (2, 29, 1), (3, 41, 1), (5, 29, 1), (6, 33, 2), (8, 36, 2), (10, 36, 1), (12, 41, 2), (14, 36, 2)],
             [(0, 31, 2), (2, 31, 1), (3, 43, 1), (5, 31, 1), (6, 35, 2), (8, 28, 2), (10, 40, 1), (12, 32, 2), (14, 35, 2)]]
LEAD_BARS = [[(0, 69, 4), (4, 72, 2), (6, 74, 2), (8, 76, 6), (14, 74, 2)],
             [(0, 72, 4), (4, 71, 2), (6, 72, 2), (8, 69, 6), (14, 64, 2)],
             [(0, 65, 4), (4, 69, 2), (6, 72, 2), (8, 74, 4), (12, 76, 2), (14, 77, 2)],
             [(0, 76, 6), (6, 74, 2), (8, 71, 4), (12, 68, 4)]]
CHORDS = [(57, 60, 64), (53, 57, 60), (55, 60, 64), (56, 59, 64)]
ARP_BARS = [[(i, n, 1) for i, n in enumerate([45, 52, 57, 60, 64, 60, 57, 52, 40, 47, 52, 56, 59, 56, 52, 47])]]
KNOB_HOP = 240                                                # the host turns knobs every 5 ms


def bars(rows, gate=0.8, step=STEP) -> list:
    """Key events (frame, 'on'|'off', note) from rows of (step, note, length)."""
    ev = []
    for b, row in enumerate(rows):
        for st, note, ln in row:
            t = (b * 16 + st) * step
            ev += [(int(t * SR), "on", note), (int((t + ln * step * gate) * SR), "off", note)]
    return ev


def section(preset: str, events: list, seconds: float, knobs=None, **over) -> list:
    """[(regs, writes, n)] for VoiceFx.play: one patch, its key events, and
    optionally `knobs(x)` -> patch overrides as x runs 0..1."""
    p = dict(PRESETS[preset], **over)
    n = int(seconds * SR)
    # the last key of a section comes up 60 ms before the patch changes
    events = [(min(f, n - 2880) if kind == "off" else f, kind, note) for f, kind, note in events]
    w = KeyHost(glide=p["glide"], mode=p["mode"]).writes(events, image(p))
    if knobs is None:
        return [(image(p), w, n)]
    out = []
    for f in range(0, n, KNOB_HOP):
        m = min(KNOB_HOP, n - f)
        out.append((image(dict(p, **knobs(f / n))), [(x[0] - f, *x[1:]) for x in w if f <= x[0] < f + m], m))
    return out


def chord_events(seconds_each: float) -> list:
    ev = []
    for i, c in enumerate(CHORDS):
        for n in c:
            ev += [(int(i * seconds_each * SR), "on", n), (int((i + 0.9) * seconds_each * SR), "off", n)]
    return ev


def score(name: str) -> list:
    bar = 16 * STEP
    if name == "demo":
        # 21.7 s: under the 2^20 frames rtl-sketch/tb_voice.v holds, so the whole
        # demo can be played through the RTL in one run (`rtl demo`).
        return (section("bass", bars(BASS_BARS), 3 * bar,
                        lambda x: dict(cutoff=[150 + 250 * x, 900 + 2600 * x], q=0.6 + 0.2 * x), vol=0.7)
                + section("lead", bars(LEAD_BARS, gate=1.02), 4 * bar)
                + section("para", chord_events(0.375 * bar), 1.5 * bar)
                + section("pluck", bars(ARP_BARS, gate=0.7), bar,
                          lambda x: dict(cutoff=[200 + 900 * x, 2000 + 5000 * x], q=0.75))
                + section("sweep", [(0, "on", 33), (int(0.9 * bar * SR), "off", 33)], 1.35 * bar,
                          fenv=[0.5, 1.3, 0.05, 0.9], vol=0.7))
    if name == "growl-bass":
        return section("growl", bars(BASS_BARS[:2]), 2 * bar + 0.3)
    if name == "bach-pluck":
        return section("pluck", bars([[(i % 16, n, 1) for i, n in enumerate(BACH[b * 16:b * 16 + 16])]
                                      for b in range(4)], gate=0.9, step=0.15), 64 * 0.15 + 0.4)
    if name == "filter-sweep":
        return section("sweep", [(0, "on", 33), (int(4.6 * SR), "off", 33)], 5.6)
    if name == "chords":
        return section("para", chord_events(1.2), 5.6)
    raise KeyError(name)


CLIPS = {
    "demo": "Demo: one voice, five patches in turn. No overdubs, no effects, no drums.",
    "growl-bass": "Growl bass: one patch, two bars",
    "bach-pluck": "Pluck: one patch, Bach BWV 1007 prelude, bars 1-4",
    "filter-sweep": "Resonant filter sweep: one patch, one held note",
    "chords": "Three-note chords: one oscillator per note, all through one filter and envelope",
    "drums": "Drum block, original one-bar pattern played four times (separate block, not the voice)",
}
DRUM_PATTERN = {"BD": "X..x..x...X..x..", "SD": "....X.......X..o", "CH": "x.xxx.x.x.xxx.x.",
                "OH": "......x.......x.", "CP": "............x...", "CB": "..x........x....",
                "LT": ".........x......"}
DRUM_GAIN = 0.6


def render(name: str) -> np.ndarray:
    if name == "drums":
        import drums_fx as dx
        kit = dx.kit_with_sounds(*DRUM_PATTERN)
        hits = dx.pattern_hits(DRUM_PATTERN, bpm=BPM, bars=4, swing=0.08, start_s=0.05)
        n = int((4 * 16 * STEP + 1.0) * SR)
        dmix, body = dx.DrumsFx().play(dx.hit_writes(hits, kit), n)
        g = dx.accent_reg(DRUM_GAIN)
        return dx.output_fx(np.zeros(n), 0, dmix, g, body, g)
    v = VoiceFx()
    return np.concatenate([v.play(r, w, n) for r, w, n in score(name)])


def levels(y: np.ndarray) -> dict:
    """Level, clipping and DC of the int16 samples themselves."""
    x = y.astype(np.float64) / 32768.0
    peak, rms = float(np.abs(x).max()), float(np.sqrt(np.mean(x * x)))
    w = SR // 10                                             # every 100 ms window, one sample apart
    c = np.concatenate([[0], np.cumsum(y.astype(np.int64))])
    win = np.abs(c[w:] - c[:-w]) / (w * 32768.0)
    db = lambda a: round(20 * np.log10(a), 2) if a > 0 else None  # noqa: E731
    return dict(seconds=round(len(y) / SR, 3), peak_dbfs=db(peak), rms_dbfs=db(rms),
                samples_at_rail=int(np.sum((y == 32767) | (y == -32768))),
                dc_lsb=round(float(np.mean(y.astype(np.float64))), 2),
                worst_100ms_dc_dbfs=db(float(win.max())),
                largest_step_fs=round(float(np.abs(np.diff(x)).max()), 4))


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def read_wav(path: pathlib.Path) -> bytes:
    with wave.open(str(path), "rb") as w:
        if (w.getnchannels(), w.getsampwidth(), w.getframerate()) != (1, 2, SR):
            raise ValueError(f"{path.name} is not 48 kHz 16-bit mono")
        return w.readframes(w.getnframes())


def cmd_clips(jobs: int) -> int:
    if not shutil.which("lame"):
        print("REFUSED: lame is not on PATH, so the MP3 copies cannot be made"); return 2
    (OUT / "audio").mkdir(parents=True, exist_ok=True)
    rows = []
    with ProcessPoolExecutor(jobs) as ex:
        for name, y in zip(CLIPS, ex.map(render, CLIPS)):
            pcm = y.astype("<i2").tobytes()
            wav, mp3 = (OUT / "audio" / f"{name}.{x}" for x in ("wav", "mp3"))
            with wave.open(str(wav), "wb") as w:
                w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR); w.writeframes(pcm)
            subprocess.run(["lame", "--quiet", "-m", "m", "-b", "128", str(wav), str(mp3)], check=True)
            rows.append(dict(name=name, title=CLIPS[name],
                             config=CONFIG_DRUMS if name == "drums" else CONFIG_VOICE,
                             pcm_sha256=sha(pcm), mp3_sha256=sha(mp3.read_bytes()), **levels(y)))
            print(json.dumps(rows[-1]))
    (OUT / "audio" / "clips.json").write_text(json.dumps(rows, indent=1) + "\n")
    return 0


def check(clips: bool, jobs: int) -> int:
    bad = []
    if (OUT / "data.mjs").read_text() != data_text():
        bad.append("data.mjs is not what the model yields (run: listen_demo.py data)")
    meta, y = make_vectors()
    for name, same in (("voice.json", (OUT / "vectors/voice.json").read_text() == meta),
                       ("voice.i16", (OUT / "vectors/voice.i16").read_bytes() == y)):
        if not same:
            bad.append(f"vectors/{name} is not what the model yields (run: listen_demo.py vectors)")
    rows = json.loads((OUT / "audio/clips.json").read_text())
    if [r["name"] for r in rows] != list(CLIPS):
        bad.append("clips.json does not list the clips this tool defines")
    fresh = {}
    if clips:
        with ProcessPoolExecutor(jobs) as ex:
            fresh = dict(zip(CLIPS, ex.map(render, CLIPS)))
    for r in rows:
        name, pcm = r["name"], read_wav(OUT / "audio" / f"{r['name']}.wav")
        if sha(pcm) != r["pcm_sha256"] or sha((OUT / "audio" / f"{name}.mp3").read_bytes()) != r["mp3_sha256"]:
            bad.append(f"{name}: audio file does not match clips.json")
        if {k: r.get(k) for k in levels(np.frombuffer(pcm, "<i2"))} != levels(np.frombuffer(pcm, "<i2")):
            bad.append(f"{name}: levels in clips.json are not the file's")
        if r["config"] != (CONFIG_DRUMS if name == "drums" else CONFIG_VOICE):
            bad.append(f"{name}: wrong configuration label")
        if clips and fresh[name].astype("<i2").tobytes() != pcm:
            bad.append(f"{name}: the model no longer renders this clip (run: listen_demo.py clips)")
    print("\n".join(f"FAIL: {b}" for b in bad) or
          f"PASS: data, {len(y) // 2} vector frames and {len(rows)} clips match"
          + (", every clip re-rendered" if clips else " (clips not re-rendered; --clips does that)"))
    return 1 if bad else 0


# Where an injected RTL defect first shows, in verify_voice.FIELDS order.
RTL_DEFECT_TAP = {"KEFF": "k_eff"}


def defect_verdict(inject: str, frames: int, status: int, compared: dict, deadline: dict) -> tuple:
    """(exit status, text) for an injected run, from verify_voice's exit status,
    LAST_COMPARE and DEADLINE. CAUGHT needs all `frames` compared, the defect's own tap wrong
    and every tap computed before it right. A missed deadline is not a catch."""
    tap = RTL_DEFECT_TAP[inject]
    if status not in (0, 1) or compared.get("n") != frames:
        return 2, (f"REFUSED: {inject}: the comparison did not complete "
                   f"(exit {status}, deadline: {deadline or 'nothing reported'})")
    if "overrun_frame" in deadline or deadline.get("late_samples"):
        return 2, f"REFUSED: {inject}: the run missed its frame deadline ({deadline})"
    taps = [f for f in compared["mism"] if f != "sample"]    # `sample` is the last result, listed first
    upstream = [f for f in taps[:taps.index(tap)] if compared["mism"][f]]
    if upstream:
        return 1, f"FAIL: {inject}: {', '.join(upstream)} differ before {tap}, so this is not the injected defect"
    if not compared["mism"][tap]:
        return 1, f"FAIL: {inject} NOT CAUGHT: {tap} is identical on all {frames} frames"
    return 0, f"{inject} CAUGHT: {tap} differs on {compared['mism'][tap]} of {frames} frames, every tap before it identical"


def cmd_rtl(name: str, outdir: str | None, inject: str | None) -> int:
    """One clip's own register writes through voice_dp.v under Verilator, every
    sample and tap compared by rtl-sketch/verify_voice.py."""
    from unittest.mock import patch
    import verify_voice as vv
    if name == "drums" or name not in CLIPS:
        print("REFUSED: rtl takes a voice clip: " + ", ".join(c for c in CLIPS if c != "drums")); return 2
    if inject and inject not in RTL_DEFECT_TAP:
        print(f"REFUSED: no expected tap is recorded for {inject}; one of {', '.join(RTL_DEFECT_TAP)}"); return 2
    segs = score(name)
    frames = sum(n for _, _, n in segs)

    def clip_scenarios(which, only=None):
        return [(name, f"{name} segment {i}", r, w, n) for i, (r, w, n) in enumerate(segs)]

    def run(directory, *flags):
        # verify_voice stores its inputs and results in module globals. Give each
        # build fresh evidence and restore the normal scenarios even on error.
        with patch.multiple(vv, scenarios=clip_scenarios, LAST_COMPARE={}, DEADLINE={}, F1CAL_FAULT=None):
            status = vv.main(["--simulator", "verilator", "--outdir", str(directory), *flags])
            return status, vv.LAST_COMPARE, vv.DEADLINE

    with tempfile.TemporaryDirectory() as tmp:
        directory = pathlib.Path(outdir or tmp)
        status, clean, _ = run(directory / "clean" if inject else directory)
        if not inject:
            return status
        if status != 0 or clean.get("n") != frames:
            print(f"REFUSED: {inject}: clean {name} run did not pass "
                  f"(exit {status}, compared {clean.get('n', 0)} of {frames} frames)")
            return 2
        status, compared, deadline = run(directory, "--inject", inject)
    status, text = defect_verdict(inject, frames, status, compared, deadline)
    print(text)
    return status


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=("data", "vectors", "clips", "check", "rtl"))
    ap.add_argument("name", nargs="?")
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--clips", action="store_true")
    ap.add_argument("--outdir")
    ap.add_argument("--inject")
    a = ap.parse_args(argv)
    if a.what == "data":
        (OUT / "data.mjs").write_text(data_text()); return 0
    if a.what == "vectors":
        meta, y = make_vectors()
        (OUT / "vectors").mkdir(parents=True, exist_ok=True)
        (OUT / "vectors/voice.json").write_text(meta)
        (OUT / "vectors/voice.i16").write_bytes(y)
        print(f"{len(y) // 2} frames, sha256 {sha(y)}"); return 0
    if a.what == "clips":
        return cmd_clips(a.jobs)
    if a.what == "check":
        return check(a.clips, a.jobs)
    return cmd_rtl(a.name or "", a.outdir, a.inject)


if __name__ == "__main__":
    sys.exit(main())
