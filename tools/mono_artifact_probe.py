#!/usr/bin/env python3
"""Stage-by-stage unwanted-energy probe for the mono voice (issue #333, plan098 5B).

What it answers: for a held note on the fixed-point voice, how much energy at
each stage is NOT at a harmonic of the programmed pitch, in absolute dBFS and
relative to the intended (harmonic) signal -- and how much of the intended
upper spectrum survives, so a candidate cannot win by getting darker.

Why no oracle is needed in its domain. A held note with drift, noise and
modulation off is periodic at the programmed increment. Every stage the voice
has -- PolyBLEP oscillator, 2x decimator, mixer, rate converter, the tanh
ladder, VCA, volume -- is either linear time-invariant or memoryless within a
held note, so the ideal (infinite-rate) output contains energy ONLY at k * f0.
The exact f0 is computed from the increment register, not estimated. So:

  intended  = power within +-guard bins of k * f0, k * f0 < band edge
  image     = power at the predicted fold of k * f0 above the stage's Nyquist
              (aliasing, including images the tanh generates)
  residual  = everything else except DC: spurs, quantisation, dropouts
  unwanted  = image + residual (the always-valid headline)

Out of domain, and REFUSED rather than answered: silence, self-oscillation,
drift/noise/modulation, glides and transitions (time-varying: they need a
validated oracle, which this tool does not supply), and notes too low for the
analysis window to resolve harmonics.

The window is a 4-term Blackman-Harris (-92 dB sidelobes), so leakage from a
-10 dBFS harmonic stays far below the unwanted levels measured here; the
known-answer suite (tools/test_mono_artifact_probe.py) pins that.

Dimensions are reported separately and never averaged: absolute unwanted dBFS,
unwanted relative to intended, upper wanted power, clipping counts, dropout
depth, activity. Pitch is not measured here (the programmed increment is the
input), so nothing here can pay for aliasing with pitch.

A stage the analysis cannot split is REFUSED in place -- {"refused": "<text>"}
where its spectrum would be -- and the row keeps its MEASURED verdict, so three
questions have three answers. Did the OUTPUT measure (`_output_status`)? That
alone decides the pulse2x-versus-R1 comparison, which reads output numbers. Did
EVERY stage measure (`_all_stage_status`)? That decides the all-stage reports --
sweep, summarize and point exit REFUSED (2) on a row whose output measured while
a stage refused (#2185). Such a row is reachable: at the ladder's quantisation
floor a volume above 1.0 (the 16-bit register admits ~2.0) lifts only the output
over the activity floor. With the volume at most 1.0 the output cannot exceed
ladder_out, and the one row left -- ladder_out_96k refused under a measured
ladder_out -- needs a limit-cycle mode within 2 * delta of the floor; none in the
57 bracketed conditions of the committed search
(tools/test_mono_artifact_probe_floor.py::ladder_floor_search). Did THIS stage measure
(`require_measured`)? Ask it for the fields about to be read.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import pathlib
import subprocess
import sys

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "model"), str(ROOT / "tools")]
import exit_contract  # noqa: E402
import voice_fx as vf  # noqa: E402
import refusal

SR = 48_000
PHASE_ONE = 1 << vf.PHASE_BITS
BH4 = (0.35875, 0.48829, 0.14128, 0.01168)
GUARD_BINS = 6            # BH4 main lobe is +-4 bins; +2 for f0 rounding and AM
MIN_BINS_PER_F0 = 16      # below this the harmonic masks swallow the spectrum
UPPER_BAND = (5_000.0, 20_000.0)
SILENT_DBFS = -90.0       # activity floor: well above a 16-bit LSB's -101 dBFS
DROPOUT_BLOCK = 240       # 5 ms blocks
DROPOUT_DB = -12.0        # a block this far under the median block is a dropout
ANALYSIS_VERSION = "mono-artifact-probe-v1"

# ---- controls: each must MOVE the property it names (rule 4 matrix) ---------
INJECTIONS = ("ALIAS_NOBLEP", "DARKEN_LP4K", "SPUR_M70", "CLIP_2XFS",
              "DROPOUT_10MS", "SILENCE")
MOVE_DB = 1.0             # a dB property "moved" when it changed by more than this


class Refused(refusal.Refused, RuntimeError):
    pass


def bh4(n: int) -> np.ndarray:
    t = 2.0 * np.pi * np.arange(n) / n
    a0, a1, a2, a3 = BH4
    return a0 - a1 * np.cos(t) + a2 * np.cos(2 * t) - a3 * np.cos(3 * t)


def fold(hz: float, sr: float) -> float:
    r = hz % sr
    return sr - r if r > sr / 2 else r


def _dbfs(power: float) -> float:
    return 10.0 * math.log10(max(power, 1e-30))


def split_spectrum(x, sr: float, f0: float, *, band_hz: float | None = None,
                   guard: int = GUARD_BINS, kmax_mult: int = 16) -> dict:
    """Split the mean-square power of `x` (full scale = 1.0) into intended,
    image, residual (and, for an oversampled stage, supra-band) power.

    `band_hz`: the audio band this stage must deliver (default the stage's
    Nyquist). Harmonics between band_hz and sr/2 are `supra`: legitimate at
    this rate, but content the next decimator must remove."""
    x = np.asarray(x, dtype=np.float64)
    n = len(x)
    if n < 1024:
        raise Refused("analysis window shorter than 1024 samples")
    level = _dbfs(float(np.mean(x * x)))
    if not np.isfinite(x).all():
        raise Refused("non-finite samples")
    if level < SILENT_DBFS:
        raise Refused(f"silent: {level:.1f} dBFS < activity floor {SILENT_DBFS} dBFS")
    bin_hz = sr / n
    if f0 / bin_hz < MIN_BINS_PER_F0:
        raise Refused(f"f0 {f0:.2f} Hz is {f0 / bin_hz:.1f} bins; need >= {MIN_BINS_PER_F0}")
    band = sr / 2 if band_hz is None else float(band_hz)
    w = bh4(n)
    X = np.fft.rfft((x - x.mean()) * w)
    p = np.abs(X) ** 2
    one_sided = np.full(len(p), 2.0)
    one_sided[0] = 1.0
    if n % 2 == 0:
        one_sided[-1] = 1.0
    scale = float(n * n * np.mean(w * w))
    pw = p * one_sided / scale                     # mean-square per bin, Parseval-exact
    nb = len(pw)

    def mask_at(hz):
        c = int(round(hz / bin_hz))
        return max(0, c - guard), min(nb, c + guard + 1)

    intended = np.zeros(nb, bool)
    supra = np.zeros(nb, bool)
    harmonics = {}
    k = 1
    while k * f0 < sr / 2 - guard * bin_hz:
        lo, hi = mask_at(k * f0)
        (intended if k * f0 < band else supra)[lo:hi] = True
        if k * f0 < band:
            harmonics[k] = float(pw[lo:hi].sum())
        k += 1
    kn = k - 1
    image = np.zeros(nb, bool)
    collided = used = 0
    for k in range(kn + 1, kn * kmax_mult + 1):
        fa = fold(k * f0, sr)
        if fa < guard * bin_hz or fa > sr / 2 - guard * bin_hz:
            continue
        lo, hi = mask_at(fa)
        if intended[lo:hi].any() or supra[lo:hi].any():
            collided += 1
            continue
        image[lo:hi] = True
        used += 1
    dc = np.zeros(nb, bool)
    dc[:guard + 1] = True
    residual = ~(intended | supra | image | dc)
    p_int = float(pw[intended].sum())
    p_img = float(pw[image].sum())
    p_res = float(pw[residual].sum())
    p_sup = float(pw[supra].sum())
    freqs = np.arange(nb) * bin_hz
    inb = freqs < band
    p_unw_in = float(pw[(image | residual) & inb].sum())
    p_unw_out = float(pw[(image | residual) & ~inb].sum())
    up = intended & (freqs >= UPPER_BAND[0]) & (freqs < min(UPPER_BAND[1], band))
    p_up = float(pw[up].sum())
    hk = np.array(sorted(harmonics))
    hp = np.array([harmonics[k] for k in hk])
    centroid = float((hk * f0 * hp).sum() / hp.sum()) if hp.sum() > 0 else 0.0
    h1 = harmonics.get(1, 0.0)
    return {
        "f0_hz": round(f0, 6), "sr": sr, "band_hz": band, "samples": n,
        "bin_hz": round(bin_hz, 6), "guard_bins": guard,
        "level_dbfs": round(level, 4),
        "intended_dbfs": round(_dbfs(p_int), 4),
        "image_dbfs": round(_dbfs(p_img), 4),
        "residual_dbfs": round(_dbfs(p_res), 4),
        "unwanted_dbfs": round(_dbfs(p_img + p_res), 4),
        "supra_dbfs": round(_dbfs(p_sup), 4) if supra.any() else None,
        # below the stage's audio band vs above it (the part a decimator must remove)
        "unwanted_inband_dbfs": round(_dbfs(p_unw_in), 4),
        "unwanted_outband_dbfs": round(_dbfs(p_unw_out), 4) if (~inb).any() else None,
        "image_rel_db": round(_dbfs(p_img) - _dbfs(p_int), 4),
        "residual_rel_db": round(_dbfs(p_res) - _dbfs(p_int), 4),
        "unwanted_rel_db": round(_dbfs(p_img + p_res) - _dbfs(p_int), 4),
        "upper_wanted_dbfs": round(_dbfs(p_up), 4) if up.any() else None,
        "upper_wanted_rel_db": round(_dbfs(p_up) - _dbfs(p_int), 4) if up.any() else None,
        "harmonic_centroid_hz": round(centroid, 3),
        "harmonics_rel_h1_db": {f"h{k}": round(_dbfs(harmonics[k]) - _dbfs(h1), 3)
                                for k in list(hk)[:16]},
        "harmonics_below_band": int(len(hk)),
        "images_used": used, "images_collided": collided,
        "mask_fraction": round(float((intended | supra | image).mean()), 4),
    }


def dropout_depth_db(x) -> float:
    """Worst 5 ms block RMS relative to the median block, in dB (0 = steady)."""
    x = np.asarray(x, dtype=np.float64)
    m = len(x) // DROPOUT_BLOCK
    if m < 8:
        raise Refused("window too short for dropout blocks")
    blocks = x[:m * DROPOUT_BLOCK].reshape(m, DROPOUT_BLOCK)
    r = np.sqrt(np.mean(blocks * blocks, axis=1))
    med = float(np.median(r))
    if med <= 0:
        raise Refused("silent: median block RMS is zero")
    return round(20.0 * math.log10(max(float(r.min()), 1e-12) / med), 3)


# ---- rendering -----------------------------------------------------------------
ENGINES = {
    # R1 as published: OSC2X=1 FILTER2X=1 PULSE2X=0 (fpga/release/r1-candidate.json)
    "r1": dict(oversample_2x=True, rate_converted_ladder=True, preserve_filter_headroom=True,
               causal_filter=True, pulse479_filter_candidate=True, oversample_pulse_2x=False),
    # the #192/#205 pulse-enabled candidate: OSC2X=1 FILTER2X=1 PULSE2X=1
    "pulse2x": dict(oversample_2x=True, rate_converted_ladder=True, preserve_filter_headroom=True,
                    causal_filter=True, pulse479_filter_candidate=True, oversample_pulse_2x=True),
}


def make_voice(engine: str, *, blep: bool = True) -> vf.VoiceFx:
    if engine not in ENGINES:
        raise Refused(f"unknown engine {engine!r}")
    return vf.VoiceFx(blep=blep, ladder_cfg={**vf.LADDER_CFG, "oversample": 2},
                      **ENGINES[engine])


def osc_f0(voice: vf.VoiceFx, inc: int, shape: str) -> float:
    """Exact programmed pitch. The 2x chain advances 2*floor(inc/2) per frame."""
    two_x = voice.oversample_2x and (shape == "saw" or
                                     (voice.oversample_pulse_2x and shape in vf.TWO_EDGE))
    step = 2 * (inc // 2) if two_x else inc
    return step * SR / PHASE_ONE


def held_patch(**over) -> dict:
    """A steady single-oscillator patch: sustain 1.0 on both envelopes so the
    analysis window is stationary. Everything else is an explicit parameter."""
    p = dict(waves=("saw", "saw", "saw"), detune=(0.0, 0.0, 0.0), mix=(1.0, 0.0, 0.0),
             noise=0.0, cutoff=(20000, 20000), q=0.0, drive=0.75,
             amp=(0.004, 0.05, 1.0, 0.1), fenv=(0.004, 0.05, 1.0, 0.1), track=0.0, vol=0.45,
             mod_mix=0.0, mod_wheel=0.0, osc_mod=False, filt_mod=False)
    p.update(over)
    return p


def render_held(engine: str, note: int, patch: dict, *, blep: bool = True,
                dur: float = 1.4, start: float = 0.5, n_fft: int = 36_000) -> dict:
    """Render one held note and return the stage arrays and exact f0."""
    if patch.get("mod_wheel") or patch.get("noise") or patch.get("drift_cents"):
        raise Refused("modulation, noise and drift are outside the stationary domain")
    if float(patch.get("q", 0.0)) >= 0.97:
        raise Refused("resonance at or above the self-oscillation boundary is out of domain")
    voice = make_voice(engine, blep=blep)
    voice.reset()
    cap = {}
    inner = getattr(voice.ladder, "_ladder", None)
    if inner is not None:                               # rate-converted: capture the 96 kHz stage
        orig = inner.process

        def process(x_hi, *a, **kw):
            y_hi = orig(x_hi, *a, **kw)
            cap.setdefault("x_hi", []).append(np.asarray(x_hi, dtype=np.int64).copy())
            cap.setdefault("y_hi", []).append(np.asarray(y_hi, dtype=np.int64).copy())
            return y_hi
        inner.process = process
    r = voice.note_on(note, dur, gate=dur, **patch)
    out = voice.run(r)
    tr = voice.trace
    if len(tr["osc"][0]) != len(out):
        raise Refused("the voice rendered in several chunks; the trace covers only the last")
    a = int(start * SR)
    b = a + n_fft
    if b > len(out):
        raise Refused("analysis window runs past the render")
    incs = [int(np.asarray(tr["incs"][k])[a]) for k in range(3)]
    shape0 = voice.oscs[0].shape
    f0 = osc_f0(voice, incs[0], shape0)
    for k in (1, 2):
        if voice.weights[k] and osc_f0(voice, incs[k], voice.oscs[k].shape) != f0:
            raise Refused("oscillators at different pitches: multi-f0 patches are out of domain")
    stages = {
        "oscillator": (np.asarray(tr["osc"][0], dtype=np.float64)[a:b] / 32768.0, SR, None),
        "mixer": (np.asarray(tr["mixed"], dtype=np.float64)[a:b] / 32768.0, SR, None),
    }
    if cap:
        xh = np.concatenate(cap["x_hi"]).astype(np.float64) / 32768.0
        yh = np.concatenate(cap["y_hi"]).astype(np.float64) / 32768.0
        stages["ladder_in_96k"] = (xh[2 * a:2 * b], 2 * SR, SR / 2)
        stages["ladder_out_96k"] = (yh[2 * a:2 * b], 2 * SR, SR / 2)
    stages["ladder_out"] = (np.asarray(tr["ladder"], dtype=np.float64)[a:b] / 32768.0, SR, None)
    stages["output"] = (np.asarray(out, dtype=np.float64)[a:b] / 32768.0, SR, None)
    clip = {
        "output_rail_samples": int(np.count_nonzero((out[a:b] >= 32767) | (out[a:b] <= -32768))),
        "oscillator_rail_samples": int(np.count_nonzero(np.abs(np.asarray(tr["osc"][0])[a:b]) >= 32767)),
        "mixer_rail_samples": int(np.count_nonzero(np.abs(np.asarray(tr["mixed"])[a:b]) >= 32767)),
        "reconstruction_would_clip": (tr.get("filter_reconstruction") or {}).get("would_clip_count"),
        "decimation_would_clip": (tr.get("filter_decimation") or {}).get("would_clip_count"),
    }
    return {"f0": f0, "inc": incs[0], "stages": stages, "clip": clip, "voice": voice}


def _apply_output_injection(name: str, y: np.ndarray, f0: float) -> np.ndarray:
    """Output-side defects. ALIAS_NOBLEP is a model mutation, handled at render."""
    y = y.copy()
    if name == "DARKEN_LP4K":                      # loss of wanted harmonics
        from scipy.signal import butter, sosfilt
        y = sosfilt(butter(2, 4000, fs=SR, output="sos"), y)
    elif name == "SPUR_M70":                       # a quiet steady spurious tone
        hz = 0.5 * f0 + 3131.0
        kn = int(SR / 2 / f0)
        busy = [k * f0 for k in range(1, kn + 2)] + [fold(k * f0, SR) for k in range(kn + 1, 16 * kn + 1)]
        while min(abs(hz - b) for b in busy) < 40:
            hz += 7.0
        y = y + math.sqrt(2) * 10 ** (-70 / 20) * np.sin(2 * np.pi * hz * np.arange(len(y)) / SR)
    elif name == "CLIP_2XFS":                      # clipping outside intentional drive
        # overdrive to twice full scale whatever the preset level, then the rail
        y = np.clip(np.round(y * (2.0 / max(np.max(np.abs(y)), 1e-9)) * 32768.0),
                    -32768, 32767) / 32768.0
    elif name == "DROPOUT_10MS":
        m = len(y) // 2
        y[m:m + 480] = 0.0
    elif name == "SILENCE":
        y = np.zeros_like(y)
    elif name not in ("", "ALIAS_NOBLEP"):
        raise Refused(f"unknown injection {name!r}")
    return y


def measure_point(engine: str, note: int, patch: dict, *, inject: str = "") -> dict:
    """All stages for one held note, plus output-level clipping/dropout/activity.
    A silent output fails ACTIVITY before any artifact number is reported."""
    if inject and inject not in INJECTIONS:
        raise Refused(f"unknown injection {inject!r}")
    r = render_held(engine, note, patch, blep=(inject != "ALIAS_NOBLEP"))
    f0 = r["f0"]
    out_x = _apply_output_injection(inject, r["stages"]["output"][0], f0)
    row = {"engine": engine, "note": note, "inc": r["inc"], "f0_hz": round(f0, 6),
           "patch": {k: patch[k] for k in ("waves", "cutoff", "q", "drive", "vol", "mix")},
           "inject": inject or None, "stages": {}, "clip": r["clip"]}
    level = _dbfs(float(np.mean(out_x * out_x)))
    row["activity"] = {"output_level_dbfs": round(level, 3), "ok": level >= SILENT_DBFS}
    if not row["activity"]["ok"]:
        row["verdict"] = "FAIL-ACTIVITY"
        return row
    row["clip"]["output_rail_samples"] = int(np.count_nonzero(np.abs(out_x) >= 32767 / 32768))
    row["dropout_depth_db"] = dropout_depth_db(out_x)
    for name, (x, sr, band) in r["stages"].items():
        if name == "output":
            x = out_x
        try:
            row["stages"][name] = split_spectrum(x, sr, f0, band_hz=band)
        except Refused as e:
            row["stages"][name] = {"refused": str(e)}
    row["verdict"] = "MEASURED"
    return row


def require_measured(row: dict, stage: str, fields, where: str) -> dict:
    """`row["stages"][stage]` of a measure_point row that measured it, else Refused.

    measure_point answers a silent note with verdict FAIL-ACTIVITY and no
    stages, and a stage it could not split with {"refused": "<text>"}; a
    reader that indexes either shows a KeyError -- an implementation error
    where a stated refusal belongs (#1628, #1692). `fields` are the keys the
    reader is about to read: each must be PRESENT, a None value is not a
    refusal (upper_wanted_rel_db is None for a stage with no 5-20 kHz harmonic)."""
    fields = (fields,) if isinstance(fields, str) else tuple(fields)
    verdict = row.get("verdict")
    if verdict != "MEASURED":
        detail = ""
        activity = row.get("activity")
        if isinstance(activity, dict) and "output_level_dbfs" in activity:
            detail += f", output {activity['output_level_dbfs']} dBFS"
        if row.get("reason"):
            detail += f"; reason: {row['reason']}"
        raise Refused(f"{where}: measure_point did not measure (verdict {verdict}{detail})")
    stages = row.get("stages")
    got = stages.get(stage) if isinstance(stages, dict) else None
    if not isinstance(got, dict):
        raise Refused(f"{where}: measure_point verdict MEASURED has no '{stage}' stage")
    if "refused" in got:
        raise Refused(f"{where}: {stage} stage refused: {got['refused']}")
    missing = [f for f in fields if f not in got]
    if missing:
        raise Refused(f"{where}: {stage} stage has no {', '.join(repr(m) for m in missing)}")
    return got


# ---- controls: properties x defects (verification-rules.md rule 4) -------------
PROPERTIES = {
    "unwanted_dbfs": lambda r: r["stages"]["output"].get("unwanted_dbfs"),
    "image_dbfs": lambda r: r["stages"]["output"].get("image_dbfs"),
    "residual_dbfs": lambda r: r["stages"]["output"].get("residual_dbfs"),
    "upper_wanted_rel_db": lambda r: r["stages"]["output"].get("upper_wanted_rel_db"),
    "output_rail_samples": lambda r: r["clip"]["output_rail_samples"],
    "dropout_depth_db": lambda r: r["dropout_depth_db"],
}
OUTPUT_FIELDS = ("unwanted_dbfs", "image_dbfs", "residual_dbfs", "upper_wanted_rel_db")
EXPECTED = {   # the property each control exists to move
    "ALIAS_NOBLEP": "image_dbfs", "DARKEN_LP4K": "upper_wanted_rel_db",
    "SPUR_M70": "residual_dbfs", "CLIP_2XFS": "output_rail_samples",
    "DROPOUT_10MS": "dropout_depth_db", "SILENCE": "activity",
}
# The direction each defect must push its property: +1 up, -1 down. A control
# that moves its property the WRONG way is not caught (the matrix still says
# MOVED, but `caught` requires the sign).
DIRECTION = {"ALIAS_NOBLEP": +1, "DARKEN_LP4K": -1, "SPUR_M70": +1,
             "CLIP_2XFS": +1, "DROPOUT_10MS": -1}


def _moved(prop, clean, dirty) -> bool:
    if clean is None or dirty is None:
        return clean is not dirty
    if prop == "output_rail_samples":
        return dirty != clean
    return abs(dirty - clean) > MOVE_DB


def _moved_way(prop, clean, dirty, sign) -> bool:
    if not _moved(prop, clean, dirty) or clean is None or dirty is None:
        return False
    return (dirty - clean) * sign > 0


def _output_stage_problem(stage) -> str | None:
    """Why a MEASURED row's output stage cannot feed the control matrix, else
    None. measure_point keeps the row MEASURED while a stage refuses, so the
    stage's own text is returned for a refusal; a stage holding no number
    for a field the matrix reads is named instead."""
    if not isinstance(stage, dict):
        return f"output stage is {type(stage).__name__}, not a measurement"
    if "refused" in stage:
        return str(stage["refused"])
    missing = [f for f in OUTPUT_FIELDS if stage.get(f) is None]
    return f"output stage lacks {', '.join(missing)}" if missing else None


def controls(engine="r1", note=84, wave="saw") -> dict:
    """Run every injection on one canary; exit status says whether each control
    moved its intended property on a clean baseline whose output stage measured."""
    patch = held_patch(waves=(wave,) * 3)
    clean = measure_point(engine, note, patch)
    if clean["verdict"] != "MEASURED":
        raise Refused("clean control baseline did not measure")
    why = _output_stage_problem(clean["stages"].get("output"))
    if why is not None:
        raise Refused(f"clean control baseline output stage refused: {why}")
    matrix, caught = {}, {}
    for inj in INJECTIONS:
        dirty = measure_point(engine, note, patch, inject=inj)
        if inj == "SILENCE":
            caught[inj] = dirty["verdict"] == "FAIL-ACTIVITY"
            matrix[inj] = {p: ("REFUSED" if dirty["verdict"] == "FAIL-ACTIVITY" else "MEASURED")
                           for p in PROPERTIES}
            continue
        row = {}
        for p, get in PROPERTIES.items():
            c, d = get(clean), get(dirty)
            row[p] = {"clean": c, "dirty": d, "state": "MOVED" if _moved(p, c, d) else "BLIND"}
        matrix[inj] = row
        p = EXPECTED[inj]
        caught[inj] = _moved_way(p, row[p]["clean"], row[p]["dirty"], DIRECTION[inj])
    return {"canary": {"engine": engine, "note": note, "wave": wave},
            "clean_output": clean["stages"]["output"], "matrix": matrix, "caught": caught,
            "all_caught": all(caught.values())}


# ---- the sweep schedule -----------------------------------------------------------
CANARY_NOTES = (84, 96)
RANGE_NOTES = (24, 36, 48, 60, 72, 84, 96, 108, 120, 127)
WAVES = ("saw", "pulse29", "square", "pulse15", "pulse25", "tri", "sine", "shark", "revsaw")
R1_WAVES = ("saw", "pulse29", "square")   # audible in R1's supported sets


def schedule() -> list:
    """Stage 1: every note x wave x engine at the M5A preset's filter settings
    (drive 0.75, q 0, cutoff 20 kHz). Stage 2: boundary/pairwise over cutoff,
    resonance and drive at the canaries plus the range ends, R1 waves only."""
    pts = []
    for engine in ENGINES:
        for wave in WAVES:
            if engine == "pulse2x" and wave not in vf.TWO_EDGE:
                continue                   # identical to r1 by construction (tested below)
            for note in RANGE_NOTES:
                pts.append(("grid", engine, note, dict(waves=(wave,) * 3)))
    # pairwise over (cutoff, q, drive) x note x wave: every pair of levels appears
    cut = (400, 4000, 20000, 21600)
    qs = (0.0, 0.5, 0.9)
    drv = (0.75, 1.6, 4.0)
    notes = (36, 84, 96, 120)
    rows = []
    for i, c in enumerate(cut):
        for j, q in enumerate(qs):
            for kd, d in enumerate(drv):
                rows.append((c, q, d))
    for engine in ENGINES:
        for wave in R1_WAVES:
            if engine == "pulse2x" and wave == "saw":
                continue
            for idx, (c, q, d) in enumerate(rows):
                note = notes[idx % len(notes)]
                pts.append(("pairwise", engine, note,
                            dict(waves=(wave,) * 3, cutoff=(c, c), q=q, drive=d)))
    return pts


RECT_GAIN_Q15 = None      # None: the model's own; else the pulse2x engine's rectangle gain (R2: 24248)
RECT_MIX_COMP = None      # None: unchanged; else the pulse2x rectangles' mixer weight. NOTE: the host's
                          # mix_weights normalises a single oscillator back to 1.0, so this is a
                          # no-op through patch_regs (measured: identical records) -- kept only
                          # so that record stays reproducible
RECT_DRIVE_COMP = None    # None: unchanged; else the pulse2x rectangles' ladder drive multiplier:
                          # restores R1's level INTO the ladder (rectangles at 0.74 in the 2x chain)


def _rect_ctx(engine):
    import contextlib
    if engine != "pulse2x" or RECT_GAIN_Q15 is None:
        return contextlib.nullcontext()
    import measure_pulse2x_headroom as hr
    return hr.candidate(RECT_GAIN_Q15, "rect")


FRESH_NOTES = (42, 54, 66, 78, 90, 102, 114)   # never in schedule(): 24/36/48/.../127


def schedule_fresh() -> list:
    """Fresh confirmation conditions for a repair TUNED on schedule()'s points
    (plan101 §2: re-examined points do not replenish a holdout): notes not in
    schedule(), the R1 rectangles, both preset drives, preset and CC74-ceiling
    cutoffs, resonance 0 and 0.5."""
    pts = []
    for engine in ENGINES:
        for wave in ("pulse29", "square"):
            for note in FRESH_NOTES:
                for cut in (20000, 8000):
                    for q in (0.0, 0.5):
                        for d in (0.75, 1.6):
                            pts.append(("fresh", engine, note, dict(waves=(wave,) * 3, cutoff=(cut, cut),
                                                                    q=q, drive=d)))
    return pts


SCHEDULES = {"standard": schedule, "fresh": schedule_fresh}


def run_sweep(out: pathlib.Path, part: int = 0, parts: int = 1, which: str = "standard") -> dict:
    rows = []
    for i, (group, engine, note, over) in enumerate(SCHEDULES[which]()):
        if i % parts != part:
            continue
        patch = held_patch(**over)
        if RECT_MIX_COMP is not None and engine == "pulse2x" and over["waves"][0] in vf.TWO_EDGE:
            patch = {**patch, "mix": (RECT_MIX_COMP, 0.0, 0.0)}
        if RECT_DRIVE_COMP is not None and engine == "pulse2x" and over["waves"][0] in vf.TWO_EDGE:
            patch = {**patch, "drive": patch["drive"] * RECT_DRIVE_COMP}
        try:
            with _rect_ctx(engine):
                row = measure_point(engine, note, patch)
        except Refused as e:
            row = {"engine": engine, "note": note, "patch": over, "verdict": "REFUSED",
                   "reason": str(e)}
        row["group"] = group
        row["nominal"] = {"waves": list(over["waves"]), "cutoff": list(over.get("cutoff", (20000, 20000))),
                          "q": over.get("q", 0.0), "drive": over.get("drive", 0.75)}   # the schedule's point, before any repair
        rows.append(row)
        o = row.get("stages", {}).get("output", {})
        print(f"{group:8s} {engine:7s} {over['waves'][0]:8s} n{note:3d} "
              f"c{over.get('cutoff', (20000,))[0]:5d} q{over.get('q', 0.0):.2f} d{over.get('drive', 0.75):.2f} "
              f"{row['verdict']:13s} unwanted {o.get('unwanted_dbfs')} dBFS "
              f"rel {o.get('unwanted_rel_db')} dB", flush=True)
    return {"rows": rows}


REFUSED_SHOWN = 5           # rows the sweep's REFUSED line names before "and N more"


def _sweep_refusal_line(rows) -> str | None:
    """The sweep's one REFUSED line when any row holds a stage the sweep cannot
    report, else None.

    `_all_stage_status` is the definition of a refused row -- the one summarize
    reads over the record this sweep writes -- so every shape counts: a
    whole-row REFUSED, a FAIL-ACTIVITY, a row still stamped MEASURED whose
    output stage refused (measure_point keeps that verdict, #1770), and a row
    whose output measured while another stage refused (#2185). run_sweep
    prints such a row with `None` where that stage's numbers belong, and the
    sweep exited 0 on it (#1796, #2185). The reason is the text summarize
    reports for the same row."""
    refused = [(r["engine"], r["note"], r.get("reason", _all_stage_status(r))) for r in rows
               if _all_stage_status(r) != "MEASURED"]
    if not refused:
        return None
    named = "; ".join(f"{engine} note {note}: {reason}" for engine, note, reason in refused[:REFUSED_SHOWN])
    if len(refused) > REFUSED_SHOWN:
        named += f"; and {len(refused) - REFUSED_SHOWN} more"
    verb = "holds" if len(refused) == 1 else "hold"
    return (f"REFUSED: {len(refused)} of {len(rows)} rows {verb} no output number or a refused stage, "
            f"so this sweep is NO-VERDICT, not a pass: {named}")


def drive_sweep(notes=(72, 84, 96), drives=(0.05, 0.25, 0.5, 0.75, 1.0, 1.6),
                wave="saw", cutoff=20000) -> dict:
    """Localize the M5 harmonic-shape deficit: the same held note at the M5A
    preset's cutoff with only the ladder drive varied. If the deficit is the
    ladder's linear response it is independent of drive; if it is the tanh
    stages it vanishes as drive -> 0. Also reports the analytic small-signal
    4-pole response at the programmed cutoff as the linear known answer."""
    out = []
    for note in notes:
        for d in drives:
            row = measure_point("r1", note, held_patch(waves=(wave,) * 3,
                                                       cutoff=(cutoff, cutoff), drive=d))
            where = f"drive_sweep: note {note}, drive {d}, {wave}, cutoff {cutoff}"
            ladder = require_measured(row, "ladder_out", ("harmonics_rel_h1_db",), where)
            osc = require_measured(row, "oscillator", ("harmonics_rel_h1_db",), where)
            o = require_measured(row, "output", ("unwanted_dbfs", "unwanted_rel_db", "intended_dbfs",
                                                 "upper_wanted_rel_db"), where)
            f0 = row["f0_hz"]
            lin = {f"h{k}": round(-20 * math.log10(1 + (k * f0 / cutoff) ** 2) * 2
                                  + 20 * math.log10(1 + (f0 / cutoff) ** 2) * 2, 3)
                   for k in range(2, 13) if k * f0 < SR / 2}
            ideal = {f"h{k}": -20 * math.log10(k) for k in range(2, 13)}
            def deficit(stage):
                return {k: round(v - ideal[k], 3) for k, v in stage["harmonics_rel_h1_db"].items() if k in lin}
            out.append({"note": note, "drive": d, "f0_hz": f0,
                        "ladder_deficit_db": deficit(ladder),
                        "oscillator_deficit_db": deficit(osc),
                        "linear_4pole_db": lin,
                        "output_unwanted_dbfs": o["unwanted_dbfs"],
                        "output_unwanted_rel_db": o["unwanted_rel_db"],
                        "output_intended_dbfs": o["intended_dbfs"],
                        "upper_wanted_rel_db": o["upper_wanted_rel_db"]})
            print(f"n{note} drive {d:4.2f}: ladder deficit h2..h6 "
                  f"{[out[-1]['ladder_deficit_db'].get(f'h{k}') for k in range(2, 7)]} "
                  f"(linear {[lin.get(f'h{k}') for k in range(2, 7)]}); unwanted "
                  f"{out[-1]['output_unwanted_rel_db']} dB rel", flush=True)
    return {"rows": out}


DEV_CONDITIONS = {(84, 20000, 0.0, 0.75), (96, 20000, 0.0, 0.75), (72, 20000, 0.0, 0.75)}
STAGES = ("oscillator", "mixer", "ladder_in_96k", "ladder_out_96k", "ladder_out", "output")
NO_R1_ROW = "NOT RUN (no R1 row)"


def _output_status(row):
    """The OUTPUT-ONLY view of a row: MEASURED when its output stage holds a
    number, whatever the other stages did.

    This is the definition the pulse2x-versus-R1 comparison reads, and it is
    right for that: the comparison uses output numbers alone, so an
    intermediate stage refusing does not withhold its evidence (#2185). It is
    NOT the definition of a row every stage of which an all-stage report can
    use -- `_sweep_refusal_line`, `summarize` and `point` read
    `_all_stage_status` for that."""
    if row["verdict"] == "MEASURED":
        output = row["stages"]["output"]
        if "refused" in output:
            return f"output REFUSED: {output['refused']}"
    return row["verdict"]


def _refused_stages(row) -> dict:
    """{stage: reason} for every stage measure_point could not split on this row,
    in stage order; {} when it split them all. Only a verdict-MEASURED row
    carries stage refusals (a FAIL-ACTIVITY row has no stages; a REFUSED row has
    its `reason`). A None FIELD is a number a stage legitimately has no value
    for (supra-band power, an upper-band harmonic), not a refusal."""
    stages = row.get("stages")
    if row["verdict"] != "MEASURED" or not isinstance(stages, dict):
        return {}
    return {name: s["refused"] for name, s in stages.items() if isinstance(s, dict) and "refused" in s}


def _name_refused(refused: dict) -> str:
    """`a, b REFUSED: <why>`: the stages that share one reason are named together."""
    by_reason = {}
    for stage, why in refused.items():
        by_reason.setdefault(why, []).append(stage)
    return " and ".join(f"{', '.join(names)} REFUSED: {why}" for why, names in by_reason.items())


def _all_stage_status(row):
    """The status an all-stage report reads. `_output_status` when the row holds
    no output number; else the stages that refused although the output measured
    (#2185); else MEASURED. One row with several refused stages is one refusal."""
    status = _output_status(row)
    if status != "MEASURED":
        return status
    refused = _refused_stages(row)
    return _name_refused(refused) if refused else "MEASURED"


def _output_refusal(row):
    """The output stage's refusal text on a row whose verdict is MEASURED, else None.

    measure_point keeps the verdict on a row whose stage refused and writes
    {"refused": "<text>"} in place of that stage's spectrum, so the verdict
    alone cannot tell a reader that the row holds no number (#1770)."""
    if row["verdict"] != "MEASURED":
        return None
    output = row["stages"].get("output")
    return output["refused"] if isinstance(output, dict) and "refused" in output else None


def _point_refusal(row):
    """What `point` prints REFUSED for on a verdict-MEASURED row, else None: the
    output stage's refusal (#1770), else the stages that refused although the
    output measured (#2185). The record is written either way, with every
    number the row has."""
    why = _output_refusal(row)
    if why is not None:
        return f"output stage refused: {why}"
    refused = _refused_stages(row)
    return f"{_name_refused(refused)} although the output measured" if refused else None


def _resolve_measurement(rows):
    """Count repeated evidence once. Disagreement withholds the measurement,
    including when one run measured and another refused. Group and nominal
    patch describe scheduling rather than the rendered measurement."""
    first = rows[0]
    if len(rows) > 1:
        def evidence(row):
            return {k: v for k, v in row.items() if k not in ("group", "nominal")}

        reference = evidence(first)
        if any(evidence(row) != reference for row in rows[1:]):
            statuses = sorted({_output_status(row) for row in rows})
            return None, f"conflicting duplicate rows ({', '.join(statuses)})"
    return first, _output_status(first)


def scheduled_pulse_pairs(rows):
    """Yield each pulse2x condition, its R1 and candidate rows, and any reason
    the comparison is unavailable. A drive repair changes the rendered patch
    while the two engines still share the same scheduled condition."""
    rows_by_condition = {}
    for row in rows:
        patch = row.get("nominal") or row["patch"]
        if row["verdict"] == "REFUSED" and not row.get("nominal"):
            # Early sweeps stored only held_patch overrides on refusal.
            patch = held_patch(**patch)
        condition = (
            patch["waves"][0],
            row["note"],
            patch["cutoff"][0],
            patch["q"],
            patch["drive"],
        )
        rows_by_condition.setdefault((row["engine"], condition), []).append(row)

    for (engine, condition), group in sorted(rows_by_condition.items()):
        if engine != "pulse2x":
            continue
        candidate, candidate_status = _resolve_measurement(group)
        baselines = rows_by_condition.get(("r1", condition))
        if baselines is None:
            yield condition, None, candidate, NO_R1_ROW
            continue
        base, base_status = _resolve_measurement(baselines)
        reason = None
        if base_status != "MEASURED" or candidate_status != "MEASURED":
            reason = f"NO VERDICT (r1 {base_status}, candidate {candidate_status})"
        yield condition, base, candidate, reason


def summarize(paths) -> dict:
    """Stage localization and the pulse2x-versus-R1 confirmation from sweep
    records. Development conditions (the M5A/M5B notes at the preset filter)
    are separated from the untouched ones; nothing is averaged across
    properties -- each is counted on its own.

    `refused` reads every stage (#2185): a run whose output measured while a
    stage refused is listed once, flagged `partial`, with the stage named. The
    localization table shows preset-filter rows, whose ladder output is about
    -10 dBFS, so no stage can refuse there under a measured output; and the
    pulse2x-versus-R1 pairs read output numbers alone through
    `_resolve_measurement`, which keeps a partial run's output evidence."""
    rows = [r for pth in paths for r in json.loads(pathlib.Path(pth).read_text())["rows"]]
    refused = []
    preset_rows = {}
    for r in rows:
        status = _all_stage_status(r)
        if status != "MEASURED":
            refused.append({"engine": r["engine"], "note": r["note"], "patch": r["patch"],
                            "reason": r.get("reason", status),
                            **({"partial": True} if _output_status(r) == "MEASURED" else {})})
        if r["verdict"] != "MEASURED":
            continue
        patch = r["patch"]
        if patch["cutoff"] == [20000, 20000] and patch["q"] == 0.0 and patch["drive"] == 0.75:
            preset_rows.setdefault((r["engine"], patch["waves"][0], r["note"]), []).append(r)

    loc = []
    for (eng, wave, note), group in sorted(preset_rows.items()):
        r, status = _resolve_measurement(group)
        st = r["stages"] if r is not None else {}
        local = {"engine": eng, "wave": wave, "note": note,
                 "unwanted_inband_dbfs": {n: st[n].get("unwanted_inband_dbfs") for n in STAGES if n in st},
                 "unwanted_outband_96k_dbfs": {n: st[n].get("unwanted_outband_dbfs")
                                               for n in ("ladder_in_96k", "ladder_out_96k") if n in st}}
        for prop in ("unwanted_rel_db", "upper_wanted_rel_db", "intended_dbfs"):
            local[f"output_{prop}"] = st["output"][prop] if status == "MEASURED" else None
        if status != "MEASURED":
            local["refused"] = status
        loc.append(local)
    pairs = []
    unavailable = []
    for (wave, note, cut, q, drv), base, cand, reason in scheduled_pulse_pairs(rows):
        point = {"wave": wave, "note": note, "cutoff": cut, "q": q, "drive": drv}
        if reason is not None:
            unavailable.append({**point, "verdict": reason})
            continue
        o_b, o_c = base["stages"]["output"], cand["stages"]["output"]
        pairs.append({**point, "dev": (note, cut, q, drv) in DEV_CONDITIONS and wave == "pulse29",
                      "d_unwanted_dbfs": round(o_c["unwanted_dbfs"] - o_b["unwanted_dbfs"], 3),
                      "d_unwanted_rel_db": round(o_c["unwanted_rel_db"] - o_b["unwanted_rel_db"], 3),
                      "d_residual_dbfs": round(o_c["residual_dbfs"] - o_b["residual_dbfs"], 3),
                      "d_intended_db": round(o_c["intended_dbfs"] - o_b["intended_dbfs"], 3),
                      "d_upper_wanted_rel_db": (None if o_b["upper_wanted_rel_db"] is None else
                                                round(o_c["upper_wanted_rel_db"] - o_b["upper_wanted_rel_db"], 3)),
                      "base_rail": base["clip"]["output_rail_samples"],
                      "cand_rail": cand["clip"]["output_rail_samples"],
                      "base_dropout_db": base["dropout_depth_db"], "cand_dropout_db": cand["dropout_depth_db"]})

    def tally(sel):
        t = {"points": len(sel)}
        for prop, better in (("d_unwanted_dbfs", -1), ("d_unwanted_rel_db", -1),
                             ("d_upper_wanted_rel_db", +1)):
            v = [p[prop] for p in sel if p[prop] is not None]
            t[prop] = {"improved_gt_1db": sum(1 for x in v if x * better > MOVE_DB),
                       "regressed_gt_1db": sum(1 for x in v if -x * better > MOVE_DB),
                       "min": min(v) if v else None, "max": max(v) if v else None}
        v = [p["d_intended_db"] for p in sel]
        t["d_intended_db"] = {"min": min(v) if v else None, "max": max(v) if v else None}
        t["new_rail_samples"] = sum(1 for p in sel if p["cand_rail"] > p["base_rail"])
        t["new_dropouts"] = sum(1 for p in sel if p["cand_dropout_db"] < DROPOUT_DB <= p["base_dropout_db"])
        return t
    return {"refused": refused,
            "localization": loc, "pulse2x_vs_r1": pairs,
            "confirmation": {"development": tally([p for p in pairs if p["dev"]]),
                             "untouched": tally([p for p in pairs if not p["dev"]]),
                             "unavailable_pairs": unavailable}}


def _refusal_lines(summary) -> list[str]:
    """One REFUSED line per kind of result the summary gives no number to, else [].

    `refused` holds the runs whose own output did not measure, and the runs
    flagged `partial` -- output measured, another stage refused (#2185). A
    result can also be withheld with every run measured -- duplicate runs of
    one point that disagree, or a candidate with no R1 row -- which the summary
    records in `confirmation.unavailable_pairs` and in a localization point's
    `refused`, not in `refused` (#1770). Those are named only when no run
    refused: a refused run already accounts for its own pair and point."""
    runs = summary["refused"]
    partial = [e for e in runs if e.get("partial")]
    no_output = [e for e in runs if not e.get("partial")]
    lines = []
    for kind, group in (("no output number", no_output),
                        ("a refused stage although the output measured", partial)):
        if group:
            named = "; ".join(f"{e['engine']} note {e['note']}: {e['reason']}" for e in group)
            count = "1 run holds" if len(group) == 1 else f"{len(group)} runs hold"
            lines.append(f"REFUSED: {count} {kind}, so this summary is NO-VERDICT, not a pass: {named}")
    if lines:
        return lines
    pairs = summary["confirmation"]["unavailable_pairs"]
    points = [entry for entry in summary["localization"] if "refused" in entry]
    if not pairs and not points:
        return []
    named = "; ".join(
        [f"{x['wave']} note {x['note']} c{x['cutoff']} q{x['q']} d{x['drive']}: {x['verdict']}" for x in pairs]
        + [f"{entry['engine']} {entry['wave']} note {entry['note']}: {entry['refused']}" for entry in points])
    n = len(pairs) + len(points)
    noun, verb = ("result", "holds") if n == 1 else ("results", "hold")
    return [f"REFUSED: {n} {noun} {verb} no verdict although every run measured "
            f"(duplicate runs that disagree, or no R1 row), so this summary is NO-VERDICT, not a pass: {named}"]


def provenance() -> dict:
    srcs = ["tools/mono_artifact_probe.py", "model/voice_fx.py", "model/filter_rate_chain.py",
            "model/fixed.py"]
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True,
                          text=True).stdout.strip()
    dirty = subprocess.run(["git", "diff", "--quiet", "HEAD", "--", *srcs], cwd=ROOT).returncode
    return {"analysis_version": ANALYSIS_VERSION, "commit": head, "sources_dirty": dirty != 0,
            "sha256": {s: hashlib.sha256((ROOT / s).read_bytes()).hexdigest()[:16] for s in srcs}}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("point")
    s.add_argument("--engine", default="r1", choices=tuple(ENGINES))
    s.add_argument("--note", type=int, required=True)
    s.add_argument("--wave", default="saw")
    s.add_argument("--cutoff", type=int, default=20000)
    s.add_argument("--q", type=float, default=0.0)
    s.add_argument("--drive", type=float, default=0.75)
    s.add_argument("--inject", default="")
    c = sub.add_parser("controls")
    c.add_argument("--engine", default="r1", choices=tuple(ENGINES))
    c.add_argument("--note", type=int, default=84)
    c.add_argument("--wave", default="saw")
    dv = sub.add_parser("drive")
    sm = sub.add_parser("summarize")
    sm.add_argument("records", nargs="+")
    w = sub.add_parser("sweep")
    w.add_argument("--part", type=int, default=0)
    w.add_argument("--parts", type=int, default=1)
    w.add_argument("--schedule", choices=("standard", "fresh"), default="standard")
    w.add_argument("--rect-drive-comp", type=float, default=None,
                   help="pulse2x rectangles' ladder drive multiplier (the bounded level repair)")
    w.add_argument("--rect-mix-comp", type=float, default=None,
                   help="pulse2x rectangles' mixer weight (the bounded level repair); r1 rows unaffected")
    w.add_argument("--rect-gain-q15", type=int, default=None,
                   help="pulse2x rectangles at this gain (R2: 24248); r1 rows are unaffected")
    for p in (s, c, w, dv, sm):
        p.add_argument("--out", type=pathlib.Path, required=True)
    a = ap.parse_args(argv)
    try:
        if a.cmd == "point":
            res = measure_point(a.engine, a.note, held_patch(
                waves=(a.wave,) * 3, cutoff=(a.cutoff, a.cutoff), q=a.q, drive=a.drive),
                inject=a.inject)
            why = _point_refusal(res)
            if why is not None:
                print(f"REFUSED: {a.engine} note {a.note}: {why}")
            rc = exit_contract.REFUSED if why is not None else (0 if res["verdict"] == "MEASURED" else 1)
        elif a.cmd == "controls":
            res = controls(a.engine, a.note, a.wave)
            for inj, ok in res["caught"].items():
                print(f"{inj:14s} {'CAUGHT' if ok else 'MISSED'}  expected {EXPECTED[inj]}")
            rc = 0 if res["all_caught"] else 1
        elif a.cmd == "summarize":
            res = summarize(a.records)
            print(json.dumps(res["confirmation"], indent=1))
            refusals = _refusal_lines(res)
            for line in refusals:
                print(line)
            rc = exit_contract.REFUSED if refusals else 0
        elif a.cmd == "drive":
            res = drive_sweep()
            rc = 0
        else:
            global RECT_GAIN_Q15, RECT_MIX_COMP, RECT_DRIVE_COMP
            RECT_GAIN_Q15 = a.rect_gain_q15
            RECT_MIX_COMP = a.rect_mix_comp
            RECT_DRIVE_COMP = a.rect_drive_comp
            res = run_sweep(a.out, a.part, a.parts, a.schedule)
            res["schedule"] = a.schedule
            res["pulse2x_rect_gain_q15"] = RECT_GAIN_Q15
            res["pulse2x_rect_mix_comp"] = RECT_MIX_COMP
            res["pulse2x_rect_drive_comp"] = RECT_DRIVE_COMP
            refusal = _sweep_refusal_line(res["rows"])
            if refusal is not None:
                print(refusal)
            rc = exit_contract.REFUSED if refusal is not None else exit_contract.PASS
    except Refused as e:
        print(f"REFUSED: {e}")
        return exit_contract.REFUSED
    res["provenance"] = provenance()
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(res, indent=1, default=float) + "\n")
    print(f"wrote {a.out} (exit {rc})")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
