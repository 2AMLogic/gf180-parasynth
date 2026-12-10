"""The ladder-floor search for the one partial row left with vol <= 1 (#2185).

Split out of tools/test_mono_artifact_probe.py: the search is 26 render_held +
2 measure_point calls, and that file is in the `make verify-fast` batch, which
has a 600 s cap that CI measured at 508 s already (PR #2203 review). This file
is NOT in verify-fast; `make verify` runs it under its 7200 s cap via
`pytest tools/`.
"""
from __future__ import annotations

import math
import pathlib
import sys

import numpy as np

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import mono_artifact_probe as p  # noqa: E402
from test_mono_artifact_probe import _refused_stages  # noqa: E402


# ---- the ladder's floor with vol <= 1: the bounded search for the other partial row ----
# With the volume at most 1.0 the output cannot exceed ladder_out sample by sample (the
# VCA's level is at most 32767 and the volume shift at most 1), so an output above the
# activity floor implies ladder_out above it. The one partial row left is
# ladder_out_96k refused while ladder_out -- its decimated image, rounded to the LSB --
# measures. The ladder reaches the floor only through quantisation limit cycles whose
# level jumps between modes, so that row needs a mode whose 96k sum of squares falls
# within 2 * delta below the threshold, delta being what the rounding adds to the 48k
# sum (the 48k window holds half the samples, so its threshold is half).
#
# Record (seed 2185, 60 random conditions, notes 36..127 x cutoff {200..12000} x q
# {0, 0.3, 0.6, 0.9}, 2026-11-28, model voice_fx.py bit-exact against the RTL): 57
# bracketed, 0 partial. The last mode below the floor sits a median 6192 sum-units
# (0.35 dB) from the threshold, minimum 29 (0.0016 dB) -- and on that mode the rounding
# SUBTRACTS (delta -163); the three closest modes all do. delta ranged -494..+170 and
# was positive in 12 of 57; the smallest margin on the unsafe side was 499 units
# (note 36, cutoff 800, q 0.6: gap 524, delta 12, so a 24-unit window). The window is
# narrower than the mode spacing in every condition examined: unresolved whether some
# unexamined condition lands in it, and the all-stage reports refuse such a row anyway.
FLOOR_SUM_96K = 72_000 * 10 ** (-9.0) * 32768 ** 2


def _floor_sums(note, cutoff, q, drive):
    r = p.render_held("r1", note, p.held_patch(waves=("saw",) * 3, cutoff=(cutoff, cutoff), q=q, drive=drive, vol=1.0))
    s = {n: float(np.sum(np.asarray(x) ** 2) * 32768 ** 2) for n, (x, sr, b) in r["stages"].items()}
    return s["ladder_out_96k"], s["ladder_out"], s["output"]


def ladder_floor_search(conditions):
    """Yield, per (note, cutoff, q), the record of the drive where the OUTPUT first
    clears the activity floor (saw, r1, vol 1.0, injection off): the real measure_point
    row there, whether it is partial, and for the last mode below the floor the gap of
    its 96k sum from the threshold and the 48k rounding's delta. A straddle is `partial`,
    or equivalently gap < 2 * max(delta, 0) on the mode that first clears."""
    for note, cutoff, q in conditions:
        patch = p.held_patch(waves=("saw",) * 3, cutoff=(cutoff, cutoff), q=q, vol=1.0)
        d_lo, d_hi = 1e-5, 1e-2
        lo, hi = _floor_sums(note, cutoff, q, d_lo)[2], _floor_sums(note, cutoff, q, d_hi)[2]
        if not lo < FLOOR_SUM_96K / 2 <= hi:
            yield {"note": note, "cutoff": cutoff, "q": q, "bracketed": False}
            continue
        for _ in range(10):
            m = math.sqrt(d_lo * d_hi)
            if _floor_sums(note, cutoff, q, m)[2] < FLOOR_SUM_96K / 2:
                d_lo = m
            else:
                d_hi = m
        s96, s48, _ = _floor_sums(note, cutoff, q, d_lo)
        row = p.measure_point("r1", note, {**patch, "drive": d_hi})
        yield {"note": note, "cutoff": cutoff, "q": q, "bracketed": True, "drive": d_hi, "row": row,
               "partial": bool(_refused_stages(row)),
               "gap": FLOOR_SUM_96K - s96, "delta": s48 - s96 / 2}


NEAREST_MISSES = ((124, 6000, 0.0), (79, 800, 0.3))   # the search's two closest calls with the unsafe sign available


def test_no_partial_row_at_the_ladder_floor_while_the_volume_is_at_most_one():
    """The in-verify size of the search, on its two nearest misses: with vol 1.0 the row
    that first clears the floor carries no refused stage, and the last mode below it
    sits farther from the threshold than the rounding could lift it."""
    for rec in ladder_floor_search(NEAREST_MISSES):
        assert rec["bracketed"], rec
        assert rec["row"]["verdict"] == "MEASURED" and not rec["partial"], rec
        assert rec["gap"] >= 2 * max(rec["delta"], 0.0), rec
