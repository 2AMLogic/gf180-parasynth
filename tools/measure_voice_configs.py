#!/usr/bin/env python3
"""What each quarter-slot voice configuration costs in sound (issue #1048).

    python3 tools/measure_voice_configs.py --out docs/voice-area-options/sound.json

Four integer models, one patch each time, through the WHOLE voice (oscillator,
mixer, ladder, VCA), read with the repository's own estimators:

  single   VoiceFx()                        the single-rate voice
  osc2x    oversample_2x                    2x saw, single-rate filter input
  ship     2x saw and the 2x filter         VoiceFx with R1's switches, pulse 2x off
  direct   model/voice_direct2x.py          96 kHz from oscillator to ladder

Questions:
  alias     one waveform, filter open at resonance 0, by note: inharmonic
            energy (model/audio_measure.inharmonic_fraction_db). A reading
            inside the estimator's own floor is REFUSED and printed as such.
  driven    the same at drive 3 and a mid cutoff, where the ladder's
            nonlinearity folds and the filter's own rate matters.
  whistle   self-oscillation pitch against the commanded cutoff, kicked by a
            short burst, at res 1.05: the filter played as an oscillator.
  level     rms of a held saw, so a level change is not read as a tone change.

Every alias run carries a control: the mean of the saw's own naive form (no
PolyBLEP) through `single`, which must read at least 6 dB worse than `single`.
The estimators and their domains are the repository's; nothing is fitted here.
"""
from __future__ import annotations

import argparse
import json
import math
import pathlib
import subprocess
import sys

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "model"))
import audio_measure as am  # noqa: E402
import voice_fx as vf  # noqa: E402
from voice_direct2x import VoiceDirect2x  # noqa: E402

F2X = dict(oversample_2x=True, rate_converted_ladder=True, preserve_filter_headroom=True,
           causal_filter=True, pulse479_filter_candidate=True)
CONFIGS = {
    "single": lambda: vf.VoiceFx(),
    "osc2x": lambda: vf.VoiceFx(oversample_2x=True),
    "ship": lambda: vf.VoiceFx(**F2X),
    "direct": lambda: VoiceDirect2x(),
}
NAIVE = lambda: vf.VoiceFx(blep=False)  # noqa: E731
NOTES = (40, 52, 64, 76, 88, 100)
SHAPES = ("saw", "square", "pulse25", "shark", "tri")
CUTS = (200, 400, 800, 1600, 3000, 6000, 10000)
SETTLE = 4800                                            # frames dropped: attack and filter settling


def held(make, shape, note, *, cutoff, res, drive, dur=0.75):
    """One oscillator held at full level, the envelopes flat. Returns int16, f0."""
    v = make()
    r = v.note_on(note, dur, gate=dur, waves=(shape,) * 3, detune=(0.0, 0.0, 0.0), mix=(1.0, 0.0, 0.0),
                  cutoff=(cutoff, cutoff), q=res, drive=drive, track=0.0,
                  amp=(0.001, 0.01, 1.0, 0.05), fenv=(0.001, 0.01, 1.0, 0.05))
    y = v.run(r)
    inc = r["writes"][0][3]
    return y[SETTLE:].astype(np.float64), inc * vf.SR / (1 << 24)


def reading(y, f0):
    e = am.inharmonic_fraction_db(y / 32768.0, f0)
    d = e.detail or {}
    return {"db": None if e.value is None else round(float(e.value), 2),
            "refused": None if e.value is not None else str(e.reason),
            "reading_db": round(float(d["value_db"]), 2) if "value_db" in d else None,
            "headroom_db": round(float(d["headroom_db"]), 1) if "headroom_db" in d else None,
            "rms": round(float(am.rms(y)), 1)}


def whistle(make, cut, res=1.05):
    """Kick the filter with 5 ms of saw, then silence its input and listen."""
    v = make()
    regs = v.patch_regs(waves=("saw",) * 3, detune=(0.0,) * 3, mix=(1.0, 0.0, 0.0), cutoff=(cut, cut), q=res,
                        drive=1.0, track=0.0, amp=(0.001, 0.01, 1.0, 0.05), fenv=(0.001, 0.01, 1.0, 0.05))
    inc = vf.VoiceFx.note_incs(57, regs["detune"])
    v.play(regs, [(0, "INC", k, x, True) for k, x in enumerate(inc)] + [(0, "GATE", 1)], 240)
    quiet = dict(regs, weights=[0, 0, 0, 0])
    y = v.play(quiet, [], int(1.2 * vf.SR))[-vf.SR // 2:].astype(np.float64)
    if am.rms(y) < 100.0:
        return {"hz": None, "refused": f"not sustaining (rms {am.rms(y):.1f})"}
    e = am.dominant_frequency(y, 0.5 * cut, min(2.0 * cut, 20000.0))
    if e.value is None:
        return {"hz": None, "refused": str(e.reason)}
    return {"hz": round(float(e.value), 2), "cents": round(1200 * math.log2(e.value / cut), 2),
            "rms": round(float(am.rms(y)), 1)}


def measure(shapes=SHAPES, notes=NOTES, cuts=CUTS) -> dict:
    out = {"alias": {}, "driven": {}, "whistle": {}, "control": {}}
    for what, patch in (("alias", dict(cutoff=20000, res=0.0, drive=0.5)),
                        ("driven", dict(cutoff=3000, res=0.7, drive=3.0))):
        for name, make in CONFIGS.items():
            out[what][name] = {s: {n: reading(*held(make, s, n, **patch)) for n in notes} for s in shapes}
    for name, make in CONFIGS.items():
        out["whistle"][name] = {c: whistle(make, c) for c in cuts}
    naive = {n: reading(*held(NAIVE, "saw", n, cutoff=20000, res=0.0, drive=0.5)) for n in notes}
    gap = [naive[n]["db"] - out["alias"]["single"]["saw"][n]["db"] for n in notes
           if naive[n]["db"] is not None and out["alias"]["single"]["saw"][n]["db"] is not None]
    out["control"] = {"naive_saw": naive, "mean_worse_db": round(float(np.mean(gap)), 2) if gap else None,
                      "caught": bool(gap) and min(gap) >= 6.0}
    return out


def table(res: dict, what: str, shape: str) -> str:
    notes = list(res[what]["single"][shape])
    lines = [f"{what} / {shape}: inharmonic energy, dB ('<' = refused, inside the estimator's floor)",
             "  config   " + "".join(f"{n:>9}" for n in notes)]
    for name in res[what]:
        row = res[what][name][shape]
        lines.append(f"  {name:8} " + "".join(
            f"{row[n]['db']:9.1f}" if row[n]["db"] is not None else
            (f"{'<' + format(row[n]['reading_db'], '.1f'):>9}" if row[n]["reading_db"] is not None else f"{'REF':>9}")
            for n in notes))
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=pathlib.Path)
    a = ap.parse_args(argv)
    res = measure()
    for what in ("alias", "driven"):
        for s in SHAPES:
            print(table(res, what, s))
    print("whistle: self-oscillation pitch, cents from the commanded cutoff (res 1.05)")
    print("  config   " + "".join(f"{c:>9}" for c in CUTS))
    for name, row in res["whistle"].items():
        print(f"  {name:8} " + "".join(f"{row[c]['cents']:9.1f}" if row[c]["hz"] else f"{'REF':>9}" for c in CUTS))
    c = res["control"]
    print(f"control: saw without PolyBLEP reads {c['mean_worse_db']} dB worse than single on average -- "
          f"{'caught' if c['caught'] else 'NOT CAUGHT, no reading above is usable'}")
    if a.out:
        git = lambda *w: subprocess.run(["git", *w], cwd=ROOT, capture_output=True, text=True).stdout.strip()  # noqa: E731
        res["provenance"] = {"commit": git("rev-parse", "HEAD"), "dirty": bool(git("status", "--porcelain")),
                             "numpy": np.__version__, "python": sys.version.split()[0]}
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_text(json.dumps(res, indent=1) + "\n")
    return 0 if c["caught"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
