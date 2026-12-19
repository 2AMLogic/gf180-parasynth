#!/usr/bin/env python3
"""A QUALIFIED 1-2.5 kHz decay for the 808 cymbal (#400; #369 step 6).

`docs/scorecard/cymbal-369/candidate3/README.md` section 6 found that our
1-2.5 kHz energy falls 5-11 dB further than the 808's between the strike window
(0-50 ms) and 50-300 ms, identically in the shipped kit, candidate 2 and
candidate 3 -- and labelled the finding NOT QUALIFIED in those words, because it
is an energy ratio between two fixed windows and none of
`tools/cymbal_bands.BANDS` (L 2-5 kHz, Ln 2.9-4.1 kHz, H 6-14 kHz) covers
1-2.5 kHz. This module is the qualified measurement it asked for. It does NOT
touch `cymbal_bands.BANDS` or `cymbal_bands.measure()`: every number already
committed under `docs/scorecard/cymbal-369/` stays reproducible byte for byte,
and this is a new, separately-frozen quantity rather than a redefinition of the
frozen one.

WHAT IS MEASURED, and why it is a ratio
---------------------------------------
Per record, per band, the time the band's floor-subtracted backward-integrated
(Schroeder) energy curve takes to fall to each of -5, -10, -15, -20, -25 and
-30 dB. No line is fitted, so the measurement never has to assume the decay is
one exponential -- which matters here, because the 808's own 1-2.5 kHz is not
(`cymbal_bands.band_decay` refuses its late T20 at a 1.5 dB residual bound).

The reported quantity is the WITHIN-RECORD ratio

    rho(d) = T_M(d) / T_Ln(d)

against Ln (2.9-4.1 kHz, the low band's own 3.45 kHz peak, imported from
`cymbal_bands.BANDS` so it cannot drift from the frozen definition). A ratio
taken inside one record is invariant to that record's gain, to peak
normalisation and to the loudness matching of the listening pack, so the 808
and our render can be compared without any level rule linking them -- which is
exactly what the level rule's known 2.7 dB error (the shipped kit's own H-L)
makes impossible for an absolute comparison.

    rho > 1  the 1-2.5 kHz band outlasts the low band's own peak
    rho < 1  it dies first

BANDS, frozen here before this module was used to judge anything
----------------------------------------------------------------
    M   891-2828 Hz   exactly the union of the five 1/3-octave bands the
                      section-6 finding reports (centres 1.0, 1.26, 1.59, 2.0,
                      2.5 kHz; edges 1000/2^(1/6) and 2500*2^(1/6))
    Mn  891-1782 Hz   the union of the lowest three of those (centres 1.0-1.59
                      kHz): the part furthest from the low band's 3.45 kHz
                      band-pass peak and from Hh1's 2.5 kHz corner, and so the
                      one least exposed to skirt leakage
    Ln  2900-4100 Hz  cymbal_bands.BANDS["Ln"], unchanged

ANALYSIS-FILTER REJECTION, stated because #101 was window leakage
-----------------------------------------------------------------
The band-pass is `cymbal_bands._bp` unchanged -- a 4th-order Butterworth run
zero-phase through `sosfiltfilt`, so its effective amplitude response is
|H(f)|^2. `rejection_db()` reports that response at the three frequencies that
could leak in, and `test_cymbal_low_tail.py` asserts the numbers:

    band  at 3450 Hz (low band-pass)  at 7100 Hz (shared)  at 10320 Hz (Hh3)
    M          -24.6 dB                    -91.3 dB            -125.8 dB
    Mn         -85.1 dB                   -147.0 dB            -180.8 dB

M's -24.6 dB at the low band's own peak is the honest weak point of the wide
band, and it is why Mn exists and is reported beside it in every table: Mn puts
60 dB more between itself and 3.45 kHz, so a conclusion that holds in M and NOT
in Mn is analysis leakage, and one that holds in both is not.

That is the ANALYSIS filter only. The physical leakage -- the 3.45 kHz Q 6
band-pass's own skirt reaching down into M -- is real, is not removable, and is
the thing the `skirt-blind` property below exists to bound: a record whose
1-2.5 kHz content is nothing but that skirt must read rho ~ 1, because the
skirt carries the low band's envelope and nothing else. `detection_floor()`
states, in the M band's own energy, how large a separate low component has to
be before rho(-10) can see it at all.

REFUSALS (a depth is refused, not answered)
-------------------------------------------
  * the band's Schroeder curve never reaches the depth;
  * the band's 50 ms envelope at the end of the analysed window is less than
    TRUNC_MARGIN_DB below its level where the curve crosses that depth (the
    missing tail would bias it). For a single exponential that bounds what is
    measurable in a window T to depths |d| < 8.686*T/tau - TRUNC_MARGIN_DB, so
    in the 2.0 s window the Fischer files force, -30 dB needs tau < ~0.39 s;
  * the band holds no energy above its floor;
  * the record is shorter than the common analysis window (see next).

THE EXIT STATUS OF A RUN IN WHICH SOMETHING REFUSED (#1765, the #1699 ruling)
------------------------------------------------------------------------------
A refusal that is recorded in band ({"refused": ...}) and printed is still a
row with no number in it, so a process that goes on to exit 0 reads as PASS to
anything that looks only at the exit status. `main` therefore returns
`exit_contract.REFUSED` (2, which `tools/run_all.py` renders NO-VERDICT) when a
row that was SUPPOSED to answer refused: a requested setting refusing in every
window that ran for any reason but the documented short-record one, any
refusal in the noise-floor control, or a refused `--candidate`. The measured
rows are still printed and still written to `--out`, which carries the list
under `unexpected_refusals`. The short-record refusals are not refusals of the
run -- a Fischer record shorter than one window is what three windows exist
for -- and a clean `--all-settings` corpus exits 0 with its twenty by-design
refusals (five at 2.0 s, fifteen at 3.5 s) present. `unexpected_refusals()`
states the whole rule, including the one case in which "refused in every
window" is still by design.

THE PRECONDITION THAT IS ASSERTED, NOT ASSUMED
----------------------------------------------
A Schroeder curve is computed from the END of the record backwards, so its
depths are NOT comparable between records of different length. Every record is
therefore trimmed to the same window after t = 0 before anything is measured,
and a record that cannot supply that window REFUSES.

**And the Fischer set does not have one length.** An earlier draft of this
docstring said "the Fischer CY files are 2.013 s", which is false and would have
made every cross-DECAY comparison in this module an artefact. Measured, all 25
files (`test_the_real_corpus_record_lengths_force_two_windows`), the record
length is a function of the DECAY code alone:

    DECAY   00      25      50      75      10
    length  1.501 s 2.001 s 2.501 s 3.501 s 4.001 s

So NO single window covers all 25 settings, and this module reports TWO frozen
windows, never mixed inside one comparison:

    1.5 s   all 25 records are long enough; rho answers at DECAY 00 and 25
    2.0 s   20 records are long enough (the five DECAY 00 files REFUSE as too
            short); rho answers at DECAY 25 and 50. This is the window the D14A
            anchor CY5025 (a DECAY 25 file, 2.001 s) is measured in.
    3.5 s   10 records are long enough; rho answers at DECAY 75 and 10, and at
            all six depths.

Being long enough is necessary and not sufficient: at DECAY 10 and 75 the LOW
band is still ringing at 2.0 s (CY5010's Ln has 12.5 dB of end margin against
the 15 dB the guard requires), so the REFERENCE band refuses and rho refuses
with it at every depth. That is why a third window exists rather than two.

The UNION of the three covers all 25 settings, which is #369 acceptance 3's
"report every setting" for this quantity; two windows cover 15. `coverage()`
computes it and a test asserts it, so the claim cannot go stale.

`run_case.render_drum_solo("CY")` is 3.6 s, so our renders support both.

Honest note on how much the trim buys: on the shipped render the untrimmed
(3.6 s) and trimmed (2.0 s) readings differ by 0.6 % at T_M(-10) (517.3 ->
514.4 ms), because the floor is subtracted and there is almost no energy left
out there to integrate. The trim is therefore a cheap precondition rather than a
large correction -- but the SHORT side of it is not cheap: the same record cut
to 1.5 s reads 500 ms, and the `refuse-short-record` property below is what
stops the tool answering at all when the window is not there.

RHO'S ZERO POINT IS NOT 1.0, AND THAT IS MEASURED
-------------------------------------------------
`skirt_baseline()` sweeps tau_l over 0.10-0.60 s on records whose ONLY
891-2828 Hz content is the 3.45 kHz Q 6 band-pass's own skirt -- i.e. records
with, by construction, no separate low component at all. rho should read 1.0
there. It does not:

    band  rho(-10) over the sweep   rho(-5) over the sweep
    M     0.943 - 1.017             0.914 - 1.012
    Mn    0.892 - 0.985             0.847 - 0.916

Mn's zero point sits near 0.92 at -10 dB and near 0.87 at -5 dB, roughly 8-13 %
below 1.0. The reason is physical rather than a defect: the skirt's own spectrum
falls steeply below 3.45 kHz, so Mn's copy of the low band's envelope is more
noise-limited than M's, and its floor-subtracted curve crosses each depth
slightly early. A reading of rho_Mn = 0.92 on a real record is therefore NOT
evidence that the 1-2.5 kHz band dies before the low band; it is the
instrument's own zero. Every downward claim in this module is stated as a
DEPARTURE from this baseline at the same tau, not as a distance from 1.0
(wrong-then-right 5 below is exactly that mistake).

CONTROLS: `--check`
-------------------
Eight named properties over synthetic strikes with planted time constants, and a
properties x defects matrix over six injected defects (each of which must turn
at least one property red) plus one transformation asserted BLIND by
construction and verified to stay blind. `--check` exits non-zero if any
property fails on the clean measurement, if any defect is caught by nothing, or
if the blind transformation moves anything. `main()` runs it BEFORE measuring
any record and REFUSES to report a result if it does not pass.

Both DIRECTIONS are properties, which matters because the direction our own
renders read is the downward one: `rho-tracks` is a planted SLOWER low component
(rho must rise) and `rho-inverts` is a planted FASTER one (rho must fall below
its own skirt baseline). A suite with only the first would have had no control
at all on the sign it is actually used to report.

`FORWARD_INTEGRAL` must ANSWER WRONG, never refuse (#1869). It integrates
from the strike instead of from the end, so its curve is the cumulative energy
ARRIVED, rising to 0 dB, and the level crossing is read where that curve
REACHES the depth: T(d) becomes the time by which a fraction 10^(d/10) of the
energy has arrived, -(tau/2)ln(1-10^(d/10)) for one exponential -- 1/21.9 of
the Schroeder time at -10 dB. That reddens `edt-known` on a NUMBER (0.052 of
the planted time), which no defect had ever done. Until #1869 the defect
normalised by `sch[0]`, the first sample rather than the total, and produced
no measurement at all: it raised Refused where that sample sat below the
floor and answered None at every depth where it sat above, and `check()`
credited the refusal as a catch. Two readings were traced first and rejected.
Normalised by its own total but still read as the first sample AT OR BELOW the
depth, the rising curve answers 0.00 ms at every depth on every record, and
`measure()` then dies on 0/0 computing rho. Integrated forward and read
back-to-front, it crosses late and the end-margin guard refuses every depth:
red through None, which is the refusal again. All four readings are re-run by
`tools/probes/cymbal_low_tail_forward_trace.py`, which fails if any of them
stops behaving this way.

Wrong-then-right rate of this module: 5 of the numbers below were wrong before
they were right, and the controls caught all five rather than inspection.
  1. `t_edt` said a Schroeder curve falls 2*8.686/tau dB/s, so every planted
     time was half what it should have been; `edt-known` failed on the first
     run. See `t_edt`'s docstring.
  2. The first control matrix had THREE defects that turned nothing red
     (NO_TRIM, NO_TRUNC_GUARD, NO_FLOOR_SUB) and a separate noise-floor guard
     that could never fire before the end-margin guard. The cases were rebuilt
     until each defect had a property it genuinely moved, and the redundant
     guard was deleted rather than kept as a control that cannot fail.
  3. The onset-confound control was a single-sample impulse whose amplitude was
     swept 0 -> 0.4. A one-sample impulse carries so little ENERGY next to a
     1 s strike that rho(-10) moved by 0.0001 across the whole sweep: the
     control could not fail. It is now a 0.2 ms broadband burst specified in
     dB relative to the record's own first-second energy (`click_db`), and the
     test asserts both that rho moves DOWN and that the onset share moves by
     more than 3 dB -- so the confound is bounded rather than assumed away.
  4. "The Fischer CY files are 2.013 s." They are 1.501-4.001 s and the length
     is set by the DECAY code (table above). A single 2.0 s window would have
     silently refused the five DECAY 00 settings; a single 1.5 s window would
     have thrown away half of DECAY 10's record with no note. Caught by writing
     the corpus length down as a test rather than as prose.
  5. The paired negative for the downward direction asserted rho_M(-10) < 0.92
     on a planted FASTER low component and read 0.944 -- a FAIL. The assertion
     was wrong, not the instrument: it measured distance from 1.0, and 1.0 is
     not this instrument's zero (see the section above). Restated as a departure
     from the same-tau skirt baseline, the same record reads 0.966 against a
     baseline of 0.996, and `detection_floor_fast()` now states how large a
     faster component must be before that departure is visible at all.
"""
from __future__ import annotations

import argparse
import json
import math
import pathlib
import subprocess
import sys

import numpy as np
from scipy.signal import butter, lfilter, sosfilt, sosfreqz

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "model"), str(ROOT / "tools")]
import run_case as rc  # noqa: E402
import cymbal_bands as cb  # noqa: E402
from exit_contract import REFUSED  # noqa: E402  -- 2: the declared refusal status
import refusal
from finite_number import is_finite_number  # noqa: E402

# FROZEN before this module was used to judge anything (#400 acceptance 1).
LOW_BANDS = {"M": (891.0, 2828.0), "Mn": (891.0, 1782.0)}
REF_BAND = "Ln"                                   # cymbal_bands.BANDS["Ln"]
BANDS = dict(LOW_BANDS, **{REF_BAND: cb.BANDS[REF_BAND]})
DEPTHS = (-5.0, -10.0, -15.0, -20.0, -25.0, -30.0)
TRIM_S = 2.0                     # the default; see WINDOWS_S and the docstring
# The three frozen common analysis windows. Their UNION covers all 25 Fischer
# settings and no single one of them does -- see `coverage()`, which asserts it,
# and the DECAY-to-length table in the module docstring. A comparison is only
# ever made inside one window.
WINDOWS_S = (1.5, 2.0, 3.5)
TRUNC_MARGIN_DB = 15.0
ENERGY_S = 1.0
ONSET_S = 0.005                  # the click window of the onset-confound figure

# The three frequencies that could leak into M or Mn: the low band's own
# band-pass, the shared high band-pass, and Hh3's 2-pole corner (§10).
LEAK_HZ = (3450.0, 7100.0, 10320.0)


class Refused(refusal.Refused, RuntimeError):
    pass


class TooShort(Refused):
    """`_trim`'s refusal: the record LOADED, and is shorter than the window
    asked for -- the one refusal this module documents as by design (the
    DECAY-length table in the module docstring). It carries the record's own
    length because that is what `unexpected_refusals` excuses a refusal on: a
    1.501 s DECAY 00 file refusing a 3.5 s window is the table, and a 1.0 s
    file refusing all three is a damaged corpus, and both say "less than the
    common analysis window"."""

    def __init__(self, have_s: float, need_s: float):
        super().__init__(f"record is {have_s:.3f} s after t=0, "
                         f"less than the {need_s:.3f} s common analysis window")
        self.have_s, self.need_s = have_s, need_s


# --------------------------------------------------------------------------
# the measurement
# --------------------------------------------------------------------------
def rejection_db(sr: int = 48_000) -> dict:
    """The ANALYSIS band-pass's effective rejection at LEAK_HZ, relative to its
    own peak. `cymbal_bands._bp` runs `butter(4, ...)` through `sosfiltfilt`,
    which applies it forward and backward, so the effective amplitude response
    is |H(f)|^2 -- that square is included here rather than quoted as the
    one-way response, because the square is what the measurement sees."""
    out = {}
    for name, (lo, hi) in BANDS.items():
        sos = butter(4, [lo, min(hi, 0.45 * sr)], btype="bandpass", fs=sr, output="sos")
        w, h = sosfreqz(sos, worN=1 << 17, fs=sr)
        eff = 20 * np.log10(np.abs(h) ** 2 + 1e-300)
        peak = float(eff.max())
        out[name] = {f"{f:.0f}": round(float(eff[np.argmin(np.abs(w - f))]) - peak, 2) for f in LEAK_HZ}
    return out


def _trim(y, sr, trim_s):
    """`y` must come through run_case.prepare. Cut to exactly `trim_s` after
    t = 0, keeping the guaranteed lead, and REFUSE if it is not there."""
    o = rc.required_lead_samples(sr)
    need = o + int(round(trim_s * sr))
    if len(y) < need:
        raise TooShort((len(y) - o) / sr, trim_s)
    return np.asarray(y[:need], dtype=np.float64)


def schroeder_times(x, sr, depths=DEPTHS, *, defect=None) -> dict:
    """Times (ms) for one band's floor-subtracted Schroeder curve to reach each
    depth, or None with a reason. No line is fitted: the quantity is a crossing
    time, so it is defined whether or not the decay is one exponential."""
    x = np.asarray(x, dtype=np.float64)
    p = x * x
    nf = max(4, int(0.1 * sr))
    floor = float(np.mean(p[-nf:]))
    sm = max(1, int(0.05 * sr))
    env = np.convolve(p, np.ones(sm) / sm, mode="same")
    pk = float(np.max(env))
    if pk <= 0:
        raise Refused("band is silent")
    q = p - (0.0 if defect == "NO_FLOOR_SUB" else floor)
    q = np.maximum(q, 0.0)
    fwd = defect == "FORWARD_INTEGRAL"
    sch = np.cumsum(q) if fwd else np.cumsum(q[::-1])[::-1]
    ref = float(sch[-1] if fwd else sch[0])     # the band's total energy, whichever end it lands at
    if ref <= 0:
        raise Refused("band holds no energy above its floor")
    c = 10 * np.log10(np.maximum(sch / ref, 1e-30))
    t = np.arange(len(c)) / sr
    lvl_end = 10 * math.log10(max(float(np.mean(env[-sm:])), 1e-30) / pk)
    floor_db = 10 * math.log10(max(floor, 1e-30) / pk)
    out = {"floor_db_re_peak": round(floor_db, 2), "times_ms": {}, "refused": {}, "margin_db": {}}
    for d in depths:
        key = f"{d:.0f}"
        i = np.nonzero(c >= d)[0] if fwd else np.nonzero(c <= d)[0]
        if not len(i):
            out["times_ms"][key] = None
            out["refused"][key] = f"the energy curve never reaches {d:.0f} dB"
            continue
        j = int(i[0])
        lvl = 10 * math.log10(max(env[j], 1e-30) / pk)
        out["margin_db"][key] = round(lvl - lvl_end, 2)
        if defect != "NO_TRUNC_GUARD" and lvl - lvl_end < TRUNC_MARGIN_DB:
            out["times_ms"][key] = None
            out["refused"][key] = (f"analysed window too short: the envelope at its end is only "
                                   f"{lvl - lvl_end:.1f} dB below its level at the {d:.0f} dB "
                                   f"crossing (need {TRUNC_MARGIN_DB})")
            continue
        out["times_ms"][key] = round(1e3 * float(t[j]), 2)
    return out


def measure(y, sr, *, trim_s=TRIM_S, defect=None) -> dict:
    """Per-band Schroeder times, the within-record ratios rho(d) against Ln, and
    the onset-energy share each band carries (the confound rho's early depths
    are exposed to). `y` must come through run_case.prepare."""
    y = _trim(y, sr, trim_s) if defect != "NO_TRIM" else np.asarray(y, dtype=np.float64)
    bands = dict(BANDS)
    if defect == "WIDE_M":
        bands["M"] = (891.0, 4100.0)              # swallows Ln's own peak (#101's failure mode)
    if defect == "SWAP_BANDS":
        bands = dict(bands, M=BANDS[REF_BAND], **{REF_BAND: BANDS["M"]})
    n_e = int(ENERGY_S * sr)
    n_on = max(1, int(ONSET_S * sr))
    res = {"sr": sr, "trim_s": trim_s, "window_s": round((len(y) - rc.required_lead_samples(sr)) / sr, 4),
           "bands": {}}
    for name, (lo, hi) in bands.items():
        xb = cb._bp(y, sr, lo, hi)
        r = schroeder_times(xb, sr, defect=defect)
        e1 = float(np.sum(xb[:n_e] ** 2))
        e_on = float(np.sum(xb[:n_on] ** 2))
        r["onset_share_db"] = (round(10 * math.log10(e_on / e1), 2) if e1 > 0 and e_on > 0 else None)
        r["energy_j"] = e1
        res["bands"][name] = r
    ref = res["bands"][REF_BAND]["times_ms"]
    res["rho"] = {}
    for name in ("M", "Mn"):
        res["rho"][name] = {k: (None if res["bands"][name]["times_ms"].get(k) is None or ref.get(k) is None
                                else round(res["bands"][name]["times_ms"][k] / ref[k], 4))
                            for k in (f"{d:.0f}" for d in DEPTHS)}
    res["onset_excess_db"] = {
        name: (None if res["bands"][name]["onset_share_db"] is None or ref_on is None
               else round(res["bands"][name]["onset_share_db"] - ref_on, 2))
        for name, ref_on in ((n, res["bands"][REF_BAND]["onset_share_db"]) for n in ("M", "Mn"))}
    return res


# --------------------------------------------------------------------------
# synthetic strikes with planted constants (the known answers)
# --------------------------------------------------------------------------
SR = 48_000


def _q6(f0, q, n, seed, fs=SR):
    """The 808's own band-pass shape: a 2-pole/2-zero constant-skirt-gain
    band-pass (RBJ cookbook), the same analytic filter
    `test_cymbal_bands._q6_skirt_noise` uses -- so the synthetic low band has a
    REAL skirt reaching down into M, not a steep synthetic window with none
    (#376: a control with no skirt cannot fail)."""
    w0 = 2 * math.pi * f0 / fs
    al = math.sin(w0) / (2 * q)
    b = [q * al, 0.0, -q * al]
    a = [1 + al, -2 * math.cos(w0), 1 - al]
    b, a = [c / a[0] for c in b], [c / a[0] for c in a]
    return lfilter(b, a, np.random.default_rng(seed).standard_normal(n))


def _bandnoise(lo, hi, n, seed, fs=SR):
    return sosfilt(butter(6, [lo, hi], btype="bandpass", fs=fs, output="sos"),
                   np.random.default_rng(seed).standard_normal(n))


CLICK_S = 2e-4          # 0.2 ms: short enough to be broadband over 0.9-2.9 kHz


def synth(*, tau_l=0.35, tau_m=None, a_m=0.0, tau_h=0.05, a_h=0.5,
          click_db=None, floor=0.0, dur=3.0, seed=7, sr=SR):
    """A three-band strike with every constant planted.

    low band   3.45 kHz Q 6 skirt noise x exp(-t/tau_l). Its own skirt is the
               ONLY 891-2828 Hz content unless `a_m > 0`, which is what makes
               the `skirt-blind` property a real test.
    M source   891-2828 Hz noise x exp(-t/tau_m) at amplitude `a_m` -- a
               deliberately separate low component, the thing the 808 might
               have and we might not.
    high band  7.1 kHz Q 6 skirt noise x exp(-t/tau_h) at `a_h`.
    click_db   a CLICK_S (0.2 ms) broadband burst at t = 0, scaled so that its
               energy is this many dB relative to the record's own first-second
               energy: the onset confound. Specified in energy, not amplitude,
               because a single-sample impulse -- what an earlier revision used
               -- carries so little energy next to a 1 s strike that it moved
               rho by 0.0001 over a 20x amplitude sweep. That control could not
               fail (wrong-then-right 3 of this module).
    floor      additive white noise at this amplitude.
    """
    n = int(dur * sr)
    t = np.arange(n) / sr
    y = _q6(3450.0, 6.0, n, seed, sr) * np.exp(-t / tau_l)
    y = y + a_h * _q6(7100.0, 6.0, n, seed + 1, sr) * np.exp(-t / tau_h)
    if a_m > 0.0:
        y = y + a_m * _bandnoise(891.0, 2828.0, n, seed + 2, sr) * np.exp(-t / (tau_m or tau_l))
    y = y / float(np.max(np.abs(y)))
    if click_db is not None:
        nc = max(1, int(CLICK_S * sr))
        c = np.random.default_rng(seed + 4).standard_normal(nc)
        e1 = float(np.sum(y[:int(ENERGY_S * sr)] ** 2))
        c *= math.sqrt(e1 * 10 ** (click_db / 10.0) / float(np.sum(c * c)))
        y[:nc] = y[:nc] + c
        y = y / float(np.max(np.abs(y)))
    if floor:
        y = y + floor * np.random.default_rng(seed + 3).standard_normal(n)
    return rc.prepare(np.concatenate([np.zeros(sr // 20), y]), sr, side="synthetic"), sr


def t_edt(tau, depth=-10.0):
    """When does a planted single exponential's Schroeder curve reach `depth`?

    An AMPLITUDE envelope exp(-t/tau) has power exp(-2t/tau), whose backward
    integral is (tau/2)exp(-2t/tau), so in dB the Schroeder curve is
    10*log10(exp(-2t/tau)) = -(20/ln 10)*t/tau = -8.686*t/tau dB -- that is
    8.686/tau dB per second, NOT 2*8.686/tau. An earlier revision of this
    docstring said the latter and the value below was therefore twice the
    planted time; the `edt-known` property below caught it on the first run
    (wrong-then-right 1 of this module). Consequence worth keeping in mind: a
    depth d needs |d|*tau/8.686 seconds of RECORD, so inside the 2.0 s window
    the Fischer files force, -30 dB is only reachable with TRUNC_MARGIN_DB to
    spare when tau < ~0.39 s."""
    return -depth * tau / (20.0 / math.log(10.0)) * 1e3


# --------------------------------------------------------------------------
# properties and the injected defects that must turn them red
# --------------------------------------------------------------------------
PROPERTIES = ("rho-tracks", "rho-inverts", "skirt-blind", "edt-known", "depth-monotone",
              "refuse-truncated", "refuse-short-record", "floor-subtracted")
DEFECTS = ("FORWARD_INTEGRAL", "WIDE_M", "SWAP_BANDS", "NO_TRIM",
           "NO_TRUNC_GUARD", "NO_FLOOR_SUB")
BLIND_BY_CONSTRUCTION = ("SCALE_2X",)
# There is deliberately NO separate noise-floor guard, and that is a measured
# decision rather than an omission. A band-level "the floor's energy must be
# FLOOR_MARGIN_DB below the band's own" test was written first and then dropped:
# on every synthetic case tried (tau 0.10-0.80 x floor 0-3e-2) the END-MARGIN
# guard already refuses at or before it, because a record whose tail is
# noise-limited has, by construction, a small envelope margin at the end. A
# second guard that cannot fire first is a control that cannot fail (#376's
# vacuous-crosstalk lesson), so it is not claimed as one. The floor is reported
# (`floor_db_re_peak`) and subtracted (`floor-subtracted` below is the property
# that the subtraction works), just not separately gated.

# One planted case per property, built once (they are the expensive part).
_CACHE: dict = {}


def _case(name):
    if name not in _CACHE:
        _CACHE[name] = _build(name)
    return _CACHE[name]


def _build(name):
    if name == "slow_m":
        # A planted M component decaying 2.5x slower than the low band. At
        # tau_m = 0.875 s the 2.0 s window supports M down to -10 dB and Mn only
        # to -5; the deeper depths REFUSE, which is the end-margin guard being
        # right rather than a defect. `rho-tracks` therefore reads M at -10.
        # The same ratio scaled into the window's measurable range (tau_l 0.15,
        # tau_m 0.375) answers all six depths in both bands and is the known
        # answer `test_rho_reads_a_planted_slower_low_component` uses.
        return synth(tau_l=0.35, tau_m=0.875, a_m=0.35)
    if name == "fast_m":
        # The paired OPPOSITE of `slow_m`, and the direction our own renders
        # read: a planted M component decaying 3.5x FASTER than the low band, at
        # a level (a_m = 1.0) that adds only 1.2 dB to the M band's own energy.
        # Judged against `skirt_only`'s rho at the SAME tau_l, never against 1.0.
        return synth(tau_l=0.35, tau_m=0.10, a_m=1.0)
    if name == "skirt_only":
        return synth(tau_l=0.35, a_m=0.0)
    if name == "single":
        # One band only, so every band reads the same planted exponential.
        return synth(tau_l=0.35, a_h=0.0, a_m=0.0)
    if name == "slow_tail":
        # Signal-limited: at tau 0.5 the margin at a depth d inside a 2.0 s
        # window is 8.686/tau*2.0 - |d| = 34.7 - |d| dB, so -10 answers with
        # 24.7 dB to spare and -30 must refuse with 4.7. Not a noise case --
        # this record's floor is the signal itself.
        return synth(tau_l=0.50, a_h=0.0, dur=3.0)
    if name == "too_short":
        y, sr = synth(tau_l=0.20, a_h=0.0, dur=3.0)
        return y[: rc.required_lead_samples(sr) + int(1.0 * sr)], sr
    if name == "quiet":
        return synth(tau_l=0.10, a_h=0.0, dur=3.0)
    if name == "noisy":
        # The SAME planted decay with a noise floor added: 0.03 puts the Ln
        # band's floor at -30.6 dB re its peak, big enough to bend the tail and
        # small enough that -10 dB still answers with margin. The paired
        # `quiet` case above is what it is compared against, so the property is
        # "adding a floor must not move the reading", which the subtraction is
        # the only thing making true.
        return synth(tau_l=0.10, a_h=0.0, dur=3.0, floor=0.03)
    raise KeyError(name)


def _tf(v, *bounds):
    lo, hi = bounds
    return (lo <= v <= hi), v


def properties(*, defect=None) -> dict:
    """Each property is (passed, value). `defect` injects a fault into the
    MEASUREMENT (never into the synthetic signal), so a defect that is caught
    by nothing is a property that cannot fail."""
    scale = 2.0 if defect == "SCALE_2X" else 1.0
    d = None if defect == "SCALE_2X" else defect
    out = {}

    y, sr = _case("slow_m")
    m = measure(scale * y, sr, defect=d)
    out["rho-tracks"] = _tf(m["rho"]["M"]["-10"] or 0.0, 1.10, 2.50)

    y, sr = _case("skirt_only")
    m = measure(scale * y, sr, defect=d)
    base = m["rho"]["M"]["-10"] or 0.0
    out["skirt-blind"] = _tf(base, 0.90, 1.10)

    # The DOWNWARD direction, judged against the line above at the same tau_l --
    # not against 1.0, which is not this instrument's zero (wrong-then-right 5).
    y, sr = _case("fast_m")
    m = measure(scale * y, sr, defect=d)
    fast = m["rho"]["M"]["-10"]
    out["rho-inverts"] = ((fast is not None and base > 0.0 and fast <= base - 0.05),
                          None if fast is None else round(fast - base, 4))

    y, sr = _case("single")
    m = measure(scale * y, sr, defect=d)
    got = m["bands"][REF_BAND]["times_ms"]["-10"]
    want = t_edt(0.35, -10.0)
    out["edt-known"] = ((got is not None and abs(got - want) / want < 0.05),
                        None if got is None else round(got / want, 4))
    ts = [m["bands"][REF_BAND]["times_ms"][f"{x:.0f}"] for x in (-10.0, -20.0, -30.0)]
    out["depth-monotone"] = ((all(v is not None for v in ts) and ts[0] < ts[1] < ts[2]
                              and abs(ts[1] / ts[0] - 2.0) < 0.10),
                             None if ts[0] in (None, 0) or ts[1] is None else round(ts[1] / ts[0], 3))

    y, sr = _case("slow_tail")
    m = measure(scale * y, sr, defect=d)
    ref = m["bands"][REF_BAND]
    out["refuse-truncated"] = ((ref["times_ms"]["-30"] is None and "-30" in ref["refused"]
                                and ref["times_ms"]["-10"] is not None),
                               ref["times_ms"]["-30"])

    y, sr = _case("too_short")
    try:
        measure(scale * y, sr, defect=d)
        out["refuse-short-record"] = (False, "answered a 1.0 s record on a 2.0 s window")
    except Refused as e:
        out["refuse-short-record"] = (True, str(e)[:44])

    y, sr = _case("quiet")
    q = measure(scale * y, sr, defect=d)["bands"][REF_BAND]["times_ms"]["-10"]
    y, sr = _case("noisy")
    nz = measure(scale * y, sr, defect=d)["bands"][REF_BAND]["times_ms"]["-10"]
    out["floor-subtracted"] = ((q is not None and nz is not None and abs(nz / q - 1.0) < 0.04),
                               None if q in (None, 0) or nz is None else round(nz / q, 4))
    return out


def check() -> tuple[bool, list[str]]:
    lines, ok = [], True
    clean = properties()
    lines.append("  clean measurement")
    for p in PROPERTIES:
        passed, v = clean[p]
        lines.append(f"    {p:18s} {'PASS' if passed else 'FAIL'}   {v}")
        ok = ok and passed
    lines.append("")
    lines.append(f"  {'defect':18s} " + " ".join(f"{p:>17s}" for p in PROPERTIES))
    caught = []
    for name in DEFECTS + BLIND_BY_CONSTRUCTION:
        try:
            got = properties(defect=name)
            cells = ["MOVED" if got[p][0] is False else "blind" for p in PROPERTIES]
        except Refused as e:                  # a defect that makes the tool refuse is caught
            got, cells = None, ["REFUSED"] + [""] * (len(PROPERTIES) - 1)
        lines.append(f"  {name:18s} " + " ".join(f"{c:>17s}" for c in cells))
        n = sum(1 for c in cells if c in ("MOVED", "REFUSED"))
        if name in DEFECTS:
            caught.append(n > 0)
            if n == 0:
                ok = False
                lines.append(f"    ^ CONTROL CANNOT FAIL: {name} turned nothing red")
        elif n:
            ok = False
            lines.append(f"    ^ {name} is asserted BLIND by construction and moved something")
    lines.append("")
    lines.append(f"  {sum(caught)}/{len(DEFECTS)} injected defects turned at least one property red; "
                 f"{len(BLIND_BY_CONSTRUCTION)} asserted blind and verified blind")
    return ok, lines


# --------------------------------------------------------------------------
# against the recordings and our renders
# --------------------------------------------------------------------------
def fischer(refs: pathlib.Path, settings=None, *, trim_s=TRIM_S) -> dict:
    """Every requested Fischer CY file, or a REFUSED entry for the ones whose
    record is shorter than `trim_s`. The Fischer set's record length is a
    function of the DECAY code -- 1.501 s at DECAY 00, 2.001 at 25, 2.501 at 50,
    3.501 at 75 and 4.001 at 10 -- so NO single window covers all 25, and the
    two frozen windows this module reports (1.5 s, which every file supports,
    and 2.0 s, which 20 of 25 support) are never mixed in one comparison.

    A short record's entry carries its length as `record_s` beside the reason
    (`TooShort`): the mark `unexpected_refusals` excuses a refusal on."""
    out = {}
    for s in (settings or [f"CY{t}{d}" for t in cb.CODES for d in cb.CODES]):
        p = refs / "cy8" / f"{s}.WAV"
        # the base class, not this module's sibling: cb._load and rc.prepare
        # raise THEIR modules' Refused (#1160), which `except Refused` here
        # never caught -- a refusing record exited 1 as a traceback, a refusal
        # rendered as a FAIL result.
        try:
            x, sr = cb._load(p)
            out[s] = measure(rc.prepare(x, sr, side=p.name), sr, trim_s=trim_s)
        except refusal.Refused as e:
            out[s] = {"refused": str(e)}
            if isinstance(e, TooShort):
                out[s]["record_s"] = round(e.have_s, 3)
    return out


def shipped(*, trim_s=TRIM_S) -> dict:
    x, sr = rc.render_drum_solo("CY")
    return measure(rc.prepare(x, sr, side="shipped CY"), sr, trim_s=trim_s)


def candidate(*, trim_s=TRIM_S) -> dict:
    """The #369 candidate at the shipped setting, through the same calibration
    and render path `tools/cymbal_candidate_eval.py` uses (so the candidate
    measured here is the candidate that tool reports on). ~2 min."""
    import cymbal_candidate as cc
    import cymbal_candidate_eval as ce
    cal = ce.calibrate()
    y, sr = cc.render(ce.kit_with_levels(cal["amps"]), "CY")
    return measure(rc.prepare(y, sr, side="candidate CY"), sr, trim_s=trim_s)


def onset_sensitivity(levels=(None, -30.0, -20.0, -13.0, -10.0, -6.0)) -> list[dict]:
    """How far a broadband click at t = 0 can move rho, and what it costs in the
    onset-energy share that the same measurement reports for every record.

    This bounds the one confound rho's shallow depths have. A click is
    broadband, so it lands in M (1937 Hz wide) harder than in Ln (1200 Hz wide)
    and drags rho DOWN -- so it can only ever explain a rho BELOW 1, never one
    above. And it cannot do so invisibly: the same measurement reports each
    band's first-5-ms energy share, so a click large enough to matter has to
    appear there too."""
    rows = []
    for c in levels:
        y, sr = synth(tau_l=0.35, a_h=0.5, click_db=c)
        m = measure(y, sr)
        rows.append({"click_db": c,
                     "rho_M_-10": m["rho"]["M"]["-10"],
                     "onset_excess_db": m["onset_excess_db"]["M"],
                     "M_onset_share_db": m["bands"]["M"]["onset_share_db"]})
    return rows


def detection_floor(levels=(0.0, 0.05, 0.1, 0.2, 0.35, 0.5)) -> list[dict]:
    """The smallest planted M component (tau 2.5x the low band's) that rho(-10)
    can see, expressed in the M band's own energy -- the instrument's floor,
    stated rather than assumed, and the thing that turns a measured rho into a
    size for whatever the 808 has that we do not."""
    base = measure(*_case("skirt_only"))
    e0 = base["bands"]["M"]["energy_j"]
    rows = [{"a_m": 0.0, "M_energy_vs_skirt_db": 0.0, "rho_M_-10": base["rho"]["M"]["-10"]}]
    for a in levels[1:]:
        y, sr = synth(tau_l=0.35, tau_m=0.875, a_m=a)
        m = measure(y, sr)
        rows.append({"a_m": a,
                     "M_energy_vs_skirt_db": round(10 * math.log10(m["bands"]["M"]["energy_j"] / e0), 2),
                     "rho_M_-10": m["rho"]["M"]["-10"]})
    return rows


SKIRT_TAUS = (0.10, 0.15, 0.20, 0.25, 0.30, 0.35, 0.40, 0.50, 0.60)


def skirt_baseline(taus=SKIRT_TAUS) -> dict:
    """rho on records that have NO separate low component at all: their entire
    891-2828 Hz content is the 3.45 kHz Q 6 band-pass's own skirt, which carries
    the low band's envelope and nothing else. rho ought to read 1.0 for every
    tau. It does not, and this is the instrument's measured zero point rather
    than a number anyone chose -- see the module docstring. Reported beside every
    real reading, because a downward claim smaller than this is not a claim."""
    rows, out = [], {}
    for tau in taus:
        m = measure(*synth(tau_l=tau, a_m=0.0))
        rows.append({"tau_l": tau,
                     **{f"rho_{b}_{d:.0f}": m["rho"][b][f"{d:.0f}"]
                        for b in ("M", "Mn") for d in (-5.0, -10.0, -20.0)}})
    out["rows"] = rows
    for b in ("M", "Mn"):
        for d in (-5.0, -10.0, -20.0):
            v = [r[f"rho_{b}_{d:.0f}"] for r in rows if r[f"rho_{b}_{d:.0f}"] is not None]
            out[f"{b}_{d:.0f}"] = {"min": min(v), "max": max(v), "median": float(np.median(v)),
                                   "n": len(v), "refused": len(rows) - len(v)}
    return out


def detection_floor_fast(levels=(0.0, 0.25, 0.5, 0.75, 1.0, 1.5, 2.0, 3.0)) -> list[dict]:
    """The DOWNWARD twin of `detection_floor`, and the one that matters for our
    own renders, because ours read rho below their skirt baseline rather than
    above it.

    A planted M component decaying 3.5x FASTER than the low band (tau 0.10 s
    against 0.35 s), swept in level, against the same-tau skirt baseline. The
    two columns are the departure from that baseline, so a measured departure on
    a real record can be converted into a size. `d_rho` is signed and must be
    <= 0; `M_energy_vs_skirt_db` is what the same component costs in the M
    band's own first-second energy.

    The asymmetry this reports is the reason Mn is quoted beside M everywhere:
    Mn is about 3x more sensitive downward than M (at a_m = 1.0, M departs 0.12
    from its baseline and Mn departs 0.33), because M is dominated by the skirt
    it shares with the low band and Mn is not."""
    base = measure(*_case("skirt_only"))
    e0 = base["bands"]["M"]["energy_j"]
    b_m, b_mn = base["rho"]["M"]["-10"], base["rho"]["Mn"]["-10"]
    rows = []
    for a in levels:
        m = base if a == 0.0 else measure(*synth(tau_l=0.35, tau_m=0.10, a_m=a))
        r_m, r_mn = m["rho"]["M"]["-10"], m["rho"]["Mn"]["-10"]
        rows.append({"a_m": a,
                     "M_energy_vs_skirt_db": round(10 * math.log10(m["bands"]["M"]["energy_j"] / e0), 2),
                     "rho_M_-10": r_m, "d_rho_M": None if r_m is None else round(r_m - b_m, 4),
                     "rho_Mn_-10": r_mn, "d_rho_Mn": None if r_mn is None else round(r_mn - b_mn, 4)})
    return rows


FLOOR_TOL_DB = 0.5


def match_floor(y, sr, target_db, band="M", *, trim_s=TRIM_S, seed=11) -> tuple:
    """Add white noise to `y` until its `band` floor sits at `target_db` re that
    band's peak. Bisects on the noise amplitude and returns (record, amplitude,
    achieved_db).

    REFUSES rather than answering when the target is at or below the record's
    existing floor, because noise can only be ADDED: there is no amplitude that
    makes a record quieter, and a bisection asked to find one converges silently
    on zero and hands back the unmodified record. That is not a hypothetical --
    it is wrong-then-right 6 of this module. `noise_floor_control` called this
    function with a target 27 dB below our render's own floor and printed three
    IDENTICAL rows (M floor -33.87 dB, rho 0.8709, three times) without a word.
    A control whose three conditions all report the same number did not run, and
    looked exactly like one that had."""
    y = np.asarray(y, dtype=np.float64)
    have = measure(y, sr, trim_s=trim_s)["bands"][band]["floor_db_re_peak"]
    if target_db <= have + FLOOR_TOL_DB:
        raise Refused(
            f"cannot raise the {band} floor to {target_db:.2f} dB: it is already "
            f"{have:.2f} dB re peak, and noise can only be added. Run the control "
            f"in the other direction (add noise to the quieter record).")
    rng = np.random.default_rng(seed)
    w = rng.standard_normal(len(y))
    lo, hi = 1e-12, 100.0
    a = got = None
    for _ in range(80):
        a = math.sqrt(lo * hi)
        got = measure(y + a * w, sr, trim_s=trim_s)["bands"][band]["floor_db_re_peak"]
        if got < target_db:
            lo = a
        else:
            hi = a
        if abs(got - target_db) < 0.05:
            return y + a * w, a, got
    raise Refused(f"the {band} floor did not converge on {target_db:.2f} dB "
                  f"(reached {got:.2f} dB at amplitude {a:.3g})")


def noise_floor_control(refs, setting="CY5025", *, trim_s=TRIM_S, band="M") -> dict:
    """THE control that decides whether the 808-vs-ours rho gap is a floor
    artefact. A Schroeder curve is a floor-SUBTRACTED backward integral, so a
    residual floor is the most plausible way an apparatus could manufacture a
    longer apparent tail for one record than another.

    The direction of the test is DECIDED BY MEASUREMENT, not assumed. An earlier
    version assumed our renders were numerically noiseless ("the shipped kit's M
    floor is -266 dB re its peak") and the recordings noisy, and so only knew how
    to add noise to ours. Both halves of that were wrong: our shipped render's M
    floor is -33.87 dB re its peak and the 808 CY5025's is -60.88 dB, so the
    RECORDING is 27 dB cleaner in this band than the thing we make. The control
    therefore runs the only direction that is physically available -- noise is
    added to whichever record is cleaner, until its floor matches the noisier
    one's -- and REFUSES if asked for the impossible direction.

    If the gap were a floor artefact, putting OUR floor onto the 808's record
    would drag the 808's rho down toward ours. Reported whatever it shows, at
    the matched floor and 10 dB noisier still."""
    x, sr = rc.render_drum_solo("CY")
    ours = rc.prepare(x, sr, side="shipped CY")
    m_ours = measure(ours, sr, trim_s=trim_s)
    p = pathlib.Path(refs) / "cy8" / f"{setting}.WAV"
    # base class again (#1160): a refusing reference record is a refusal of the
    # whole control, reported as such, not an exit-1 traceback out of main.
    try:
        rx, rsr = cb._load(p)
        ref = rc.prepare(rx, rsr, side=p.name)
        m_ref = measure(ref, rsr, trim_s=trim_s)
    except refusal.Refused as e:
        return {"setting": setting, "band": band, "trim_s": trim_s,
                "ours": {"rho_M": m_ours["rho"]["M"], "rho_Mn": m_ours["rho"]["Mn"]},
                "refused": str(e)}
    f_ours = m_ours["bands"][band]["floor_db_re_peak"]
    f_ref = m_ref["bands"][band]["floor_db_re_peak"]
    out = {"setting": setting, "band": band, "trim_s": trim_s,
           "ours_floor_db": f_ours, "ref_floor_db": f_ref,
           "cleaner": "ref" if f_ref < f_ours else "ours",
           "ours": {"rho_M": m_ours["rho"]["M"], "rho_Mn": m_ours["rho"]["Mn"]},
           "ref": {"rho_M": m_ref["rho"]["M"], "rho_Mn": m_ref["rho"]["Mn"]},
           "runs": {}}
    if f_ref < f_ours:
        y, y_sr, target, who = ref, rsr, f_ours, "808 " + setting
    else:
        y, y_sr, target, who = ours, sr, f_ref, "shipped"
    out["noise_added_to"] = who
    for tag, t in (("matched", target), ("ten_db_noisier", target + 10.0)):
        try:
            yn, amp, got = match_floor(y, y_sr, t, band, trim_s=trim_s)
        except Refused as e:
            out["runs"][tag] = {"refused": str(e)}
            continue
        m = measure(yn, y_sr, trim_s=trim_s)
        out["runs"][tag] = {"noise_amp": amp, "achieved_floor_db": got,
                            "rho_M": m["rho"]["M"], "rho_Mn": m["rho"]["Mn"],
                            "floor_db": m["bands"][band]["floor_db_re_peak"]}
    # The assertion the control exists to make, computed rather than eyeballed:
    # did the noisier floor move the cleaner record's rho toward the other one's?
    a = out["runs"].get("matched", {}).get("rho_M", {}).get("-10")
    b = (m_ref if f_ref < f_ours else m_ours)["rho"]["M"]["-10"]
    other = (m_ours if f_ref < f_ours else m_ref)["rho"]["M"]["-10"]
    if None not in (a, b, other):
        out["moved_toward_other_by"] = round(abs(b - other) - abs(a - other), 4)
        out["gap_before"] = round(abs(b - other), 4)
    return out


def coverage(res: dict, band="M", depth="-10") -> dict:
    """Per setting, which of the frozen windows actually ANSWERS rho -- and the
    union, which is the claim #369 acceptance 3 makes ("report every setting").

    This is the number that has to be stated rather than implied, because no
    single window can do it: a 1.5 s window reaches DECAY 00 and 25, a 2.0 s one
    reaches 25 and 50, and only a 3.5 s one reaches 75 and 10, whose LOW band is
    still ringing at 2.0 s (CY5010's Ln has 12.5 dB of end margin against the
    15 dB the guard requires, so the REFERENCE band refuses and rho refuses with
    it at every depth). Three windows cover all 25; two cover 15."""
    out, per_window = {}, {}
    for wname, w in res["windows"].items():
        answered = set()
        for s, m in w["fischer"].items():
            if "rho" in m and m["rho"][band][depth] is not None:
                answered.add(s)
                out.setdefault(s, []).append(wname)
        per_window[wname] = sorted(answered)
    settings = set()
    for w in res["windows"].values():
        settings |= set(w["fischer"])
    return {"band": band, "depth": depth,
            "by_setting": {s: out.get(s, []) for s in sorted(settings)},
            "by_window": {k: len(v) for k, v in per_window.items()},
            "n_settings": len(settings),
            "n_covered": sum(1 for s in settings if out.get(s)),
            "uncovered": sorted(s for s in settings if not out.get(s))}


def summarise(res: dict) -> dict:
    """The comparison the scorecard quotes, computed from a `--out` JSON rather
    than retyped: per window, per band, per depth, the 808's range across the
    settings that ANSWER, the instrument's own skirt baseline, our two renders,
    and the count of 808 settings lying above the baseline's top.

    REFUSES a JSON whose `controls_pass` is not true. The tool that wrote the
    file already refuses in that case, so this is the second gate on the same
    precondition -- deliberately, because the JSON is what a reader picks up
    later, by which time the console output is gone.

    REFUSES also a skirt-baseline aggregate or a render's rho that is not a
    finite number (#2110). Five numbers are read here rather than computed, and
    a NaN compares with nothing: a NaN baseline top had every 808 FAIL to clear
    it, so the row printed 0/10 where the scorecard quotes 10/10, and a NaN in
    any of the other four printed as `nan` in its column -- exit 0 either way.
    `None` is not that: it is a depth that record refused, and it stays.

    REFUSES also a rho that is not a finite number (#2081). `min()` and
    `max()` drop a NaN that is not the first setting and keep one that is, so
    `argmin` / `argmax` would name another 808 and the median would come back
    NaN, in a row that still prints. `None` is not that: it is a depth the 808
    refused, and the setting stays out of the row."""
    if not res.get("controls_pass"):
        raise Refused("this result file's own controls did not pass; it may not be summarised")
    sb = res["skirt_baseline"]
    out = {"commit": res.get("commit"), "sources_dirty": res.get("sources_dirty"), "windows": {}}
    for wname, w in res["windows"].items():
        answered = {k: m for k, m in w["fischer"].items() if "rho" in m}
        rows = {}
        for band in ("M", "Mn"):
            for depth in ("-5", "-10"):
                v = {}
                for k, m in answered.items():
                    x = m["rho"][band][depth]
                    if x is None:
                        continue
                    if not is_finite_number(x):
                        raise Refused(f"window {wname}: 808 {k}'s rho_{band}({depth}) is {x!r}, "
                                      "which is not a finite number; the file may not be summarised")
                    v[k] = x
                if not v:
                    continue
                b = sb[f"{band}_{depth}"]
                cand = w.get("candidate", {}).get("rho", {}).get(band, {}).get(depth)
                for field, x in ((f"skirt_baseline {band}_{depth} min", b["min"]),
                                 (f"skirt_baseline {band}_{depth} max", b["max"]),
                                 (f"skirt_baseline {band}_{depth} median", b["median"]),
                                 (f"shipped rho_{band}({depth})", w["shipped"]["rho"][band][depth]),
                                 (f"candidate rho_{band}({depth})", cand)):
                    if x is not None and not is_finite_number(x):
                        raise Refused(f"window {wname}: {field} is {x!r}, which is not a finite number; "
                                      "the file may not be summarised")
                vals = sorted(v.values())
                rows[f"{band}{depth}"] = {
                    "n_808": len(v), "min": vals[0], "max": vals[-1],
                    "median": float(np.median(vals)),
                    "argmin": min(v, key=v.get), "argmax": max(v, key=v.get),
                    "baseline_min": b["min"], "baseline_max": b["max"], "baseline_median": b["median"],
                    "n_808_above_baseline_max": sum(1 for x in vals if x > b["max"]),
                    "shipped": w["shipped"]["rho"][band][depth],
                    "candidate": cand,
                }
        out["windows"][wname] = {
            "n_answered": len(answered),
            "n_refused_short": sum(1 for m in w["fischer"].values() if "refused" in m),
            "n_settings": len(w["fischer"]),
            "rows": rows,
        }
    return out


def print_summary(res: dict) -> None:
    s = summarise(res)
    c = coverage(res)
    print(f"coverage of rho_{c['band']}({c['depth']}): {c['n_covered']}/{c['n_settings']} settings answer in "
          f"at least one frozen window; per window " + ", ".join(f"{k} {v}" for k, v in c["by_window"].items())
          + (f"; NOT covered anywhere: {', '.join(c['uncovered'])}" if c["uncovered"] else ""))
    for wname, w in s["windows"].items():
        print(f"\n=== {wname} window: {w['n_answered']}/{w['n_settings']} settings ACCEPT the window "
              f"({w['n_refused_short']} refuse it as too short). How many then answer a given DEPTH "
              f"is the (n) below, and it is smaller. ===")
        print(f"  {'band/depth':11s} {'808 range (n of those that answer)':34s} {'median':>7s}  "
              f"{'baseline':17s} {'shipped':>8s} {'cand':>8s}  above-baseline")
        for k, r in w["rows"].items():
            print(f"  {k:11s} {r['min']:.3f} ({r['argmin']}) - {r['max']:.3f} ({r['argmax']})"
                  f"  {r['median']:7.3f}  {r['baseline_min']:.3f}-{r['baseline_max']:.3f}"
                  f" ({r['baseline_median']:.3f}) {r['shipped']:8.3f} "
                  f"{r['candidate'] if r['candidate'] is None else format(r['candidate'], '8.3f')}"
                  f"  {r['n_808_above_baseline_max']}/{r['n_808']}")


def _row(label, m) -> str:
    if "rho" not in m:
        return f"{label:14s} REFUSED: {m['refused']}"
    r, rn = m["rho"]["M"], m["rho"]["Mn"]
    f = lambda v: " REF " if v is None else f"{v:5.3f}"
    return (f"{label:14s} " + " ".join(f(r[f'{d:.0f}']) for d in DEPTHS) + "  | Mn "
            + " ".join(f(rn[f'{d:.0f}']) for d in DEPTHS)
            + f"  | onset M-Ln {m['onset_excess_db']['M']}")


def unexpected_refusals(res: dict) -> list[str]:
    """The rows of a `main` result that were supposed to answer and hold no
    number, named; empty on a clean run. `main` returns `exit_contract.REFUSED`
    when it is not (#1765, the #1699 ruling). Meant for a result `main` has just
    built: every place that records a refusal and lets the run continue is read
    here, and there are three.

    A requested Fischer setting is UNEXPECTED when it refused in every window
    that ran AND its refusals are not all the documented short-record kind:
    `_trim` refusing (`TooShort`) a record at least as long as the shortest
    frozen window, 1.5 s, which every setting supports. DECAY 00 at 2.0 s and at
    3.5 s is that, and answers at 1.5 s. An unreadable file, a record cut into
    its strike, or one shorter than 1.5 s is not, and refuses wherever it is
    asked. The record's LENGTH is read, not only the count of windows, because
    `--windows 3.5` alone makes fifteen settings refuse in the only window that
    ran and every one of them is by design: counting windows alone would make
    that run REFUSED for good, and excusing the KIND alone would pass a 1.0 s
    file that refuses with the same words. A record between 1.5 s and its DECAY
    code's documented length is classed by design -- that table is prose and a
    test, not something this function looks up.

    Any refusal in the noise-floor control -- at its top level, or in either of
    its two runs -- or in a `--candidate` result is unexpected: the control is
    what decides whether the rho gap is a floor artefact, the candidate is half
    of the comparison, and nothing documents either one refusing."""
    out, windows = [], res.get("windows", {})
    for s in sorted({s for w in windows.values() for s in w["fischer"]}):
        refused = {wn: w["fischer"][s] for wn, w in windows.items() if "refused" in w["fischer"].get(s, {})}
        if not refused:
            continue
        lengths = [m["record_s"] for m in refused.values() if "record_s" in m]
        if len(lengths) == len(refused) and min(lengths) >= min(WINDOWS_S):
            continue                        # shorter than these windows: by design
        if len(refused) < len(windows):
            continue                        # it answered in another window
        out.append(f"808 {s} refused in every window ({', '.join(refused)}): "
                   f"{next(iter(refused.values()))['refused']}")
    n = res.get("noise_floor_control") or {}
    if "refused" in n:
        out.append(f"noise-floor control ({n['setting']}, {n['band']} band): {n['refused']}")
    for tag, r in n.get("runs", {}).items():
        if "refused" in r:
            out.append(f"noise-floor control, {tag} run: {r['refused']}")
    for wname, w in windows.items():
        c = w.get("candidate")
        if c is not None and "refused" in c:
            out.append(f"candidate in the {wname} window: {c['refused']}")
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--refs", default=str(rc.configured_refs()))
    ap.add_argument("--out", type=pathlib.Path, default=None)
    ap.add_argument("--check", action="store_true", help="the properties x defects matrix only")
    ap.add_argument("--all-settings", action="store_true", help="all 25 Fischer CY files, not just CY5025")
    ap.add_argument("--candidate", action="store_true", help="also render and measure the #369 candidate (~2 min)")
    ap.add_argument("--windows", default=",".join(f"{w:g}" for w in WINDOWS_S),
                    help="comma-separated common analysis windows, seconds. A comparison may only be "
                         "made inside one window; the Fischer set's record length varies with DECAY.")
    ap.add_argument("--report", type=pathlib.Path, default=None,
                    help="summarise an existing --out JSON instead of measuring anything")
    a = ap.parse_args(argv)

    if a.report:
        try:
            print_summary(json.loads(a.report.read_text()))
        except Refused as e:
            print(f"REFUSED: {e}")
            return REFUSED            # was 1: run_all.py reads 1 as a RESULT
        return 0

    if a.check:
        ok, lines = check()
        print("\n".join(lines))
        print("\n".join(f"  rejection {b}: " + " ".join(f"{k} Hz {v:+.1f} dB" for k, v in d.items())
                        for b, d in rejection_db().items()))
        return 0 if ok else 1

    res = {"rejection_db": rejection_db(), "depths": list(DEPTHS), "trim_s": TRIM_S,
           "bands": {k: list(v) for k, v in BANDS.items()}}
    ok, lines = check()
    res["controls_pass"] = ok
    print("\n".join(lines))
    if not ok:
        print("REFUSED: the measurement's own controls do not pass; no result is reported")
        return REFUSED            # was 1: a refusal, not a mismatch -- no result exists

    settings = None if a.all_settings else ["CY5025"]
    res["windows"] = {}
    for trim_s in (float(w) for w in a.windows.split(",")):
        w = {"fischer": fischer(pathlib.Path(a.refs), settings, trim_s=trim_s),
             "shipped": shipped(trim_s=trim_s)}
        if a.candidate:
            try:
                w["candidate"] = candidate(trim_s=trim_s)
            except refusal.Refused as e:      # ce.calibrate raises the base (#1160)
                w["candidate"] = {"refused": str(e)}
        res["windows"][f"{trim_s:.1f}s"] = w
        print(f"\n=== common analysis window {trim_s:.1f} s ===")
        print(f"{'record':14s} " + " ".join(f"{d:>5.0f}" for d in DEPTHS)
              + "  | Mn at the same depths" + " " * 20 + "| onset M-Ln")
        for s, m in w["fischer"].items():
            print(_row("808 " + s, m))
        print(_row("shipped", w["shipped"]))
        if a.candidate:
            print(_row("candidate", w["candidate"]))
    res["onset_sensitivity"] = onset_sensitivity()
    res["detection_floor"] = detection_floor()
    res["detection_floor_fast"] = detection_floor_fast()
    res["skirt_baseline"] = skirt_baseline()
    sb = res["skirt_baseline"]
    print("\nthe instrument's own zero point (records with NO separate low component):")
    for b in ("M", "Mn"):
        print("  " + b.ljust(3) + "  " + "   ".join(
            f"rho({d:.0f}) {sb[f'{b}_{d:.0f}']['min']:.3f}-{sb[f'{b}_{d:.0f}']['max']:.3f} "
            f"(median {sb[f'{b}_{d:.0f}']['median']:.3f})" for d in (-5.0, -10.0, -20.0)))
    if "2.0s" in res["windows"]:
        n = res["noise_floor_control"] = noise_floor_control(a.refs, "CY5025")
        if "refused" in n:
            print(f"\nnoise-floor control (M band, {n['setting']}, {n['trim_s']} s window): "
                  f"REFUSED: {n['refused']}")
        else:
            print(f"\nnoise-floor control (M band, {n['setting']}, {n['trim_s']} s window):")
            print(f"  as measured:  ours floor {n['ours_floor_db']:8.2f} dB  rho(-10) {n['ours']['rho_M']['-10']}"
                  f"   |   808 floor {n['ref_floor_db']:8.2f} dB  rho(-10) {n['ref']['rho_M']['-10']}")
            print(f"  the {n['cleaner']} record is the cleaner one, so noise is added to {n['noise_added_to']}")
            for tag, r in n["runs"].items():
                if "refused" in r:
                    print(f"  {tag:16s} REFUSED: {r['refused']}")
                else:
                    print(f"  {tag:16s} floor {r['floor_db']:8.2f} dB   rho(-10) {r['rho_M']['-10']}")
            if "moved_toward_other_by" in n:
                print(f"  gap in rho(-10) before {n['gap_before']}; the matched floor closed it by "
                      f"{n['moved_toward_other_by']}")

    print("\nonset (click) sensitivity: " + ", ".join(
        f"click {r['click_db']} dB: rho {r['rho_M_-10']}, onset M-Ln {r['onset_excess_db']} dB"
        for r in res["onset_sensitivity"]))
    print("detection floor (a SLOWER planted low component): " + ", ".join(
        f"+{r['M_energy_vs_skirt_db']} dB -> rho {r['rho_M_-10']}" for r in res["detection_floor"]))
    print("detection floor (a FASTER one, vs the skirt baseline): " + ", ".join(
        f"+{r['M_energy_vs_skirt_db']} dB -> drho M {r['d_rho_M']} / Mn {r['d_rho_Mn']}"
        for r in res["detection_floor_fast"]))

    res["commit"] = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT,
                                   capture_output=True, text=True).stdout.strip()
    res["sources_dirty"] = subprocess.run(["git", "diff", "--quiet", "HEAD", "--", "model", "tools"],
                                          cwd=ROOT).returncode != 0
    # Decided before `--out` is written, so the file carries its own verdict:
    # the console line is gone by the time someone picks the JSON up.
    res["unexpected_refusals"] = bad = unexpected_refusals(res)
    if a.out:
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_text(json.dumps(res, indent=1, default=float) + "\n")
    if bad:
        print(f"\nREFUSED: {len(bad)} row(s) that were supposed to answer hold no number: "
              + " | ".join(bad)
              + ". (A short-record refusal of a record the 1.5 s window covers is by design, "
                "and is not counted.)")
        return REFUSED       # was 0: a row with no number is a refusal, not a pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
