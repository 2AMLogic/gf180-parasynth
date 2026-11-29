#!/usr/bin/env python3
"""#2330: can FINITE ordinates drive an Hh* curve to a non-finite pass_db?

    python3 tools/probes/pass_db_reachability.py [--samples N] [--seed S]
    python3 tools/probes/pass_db_reachability.py --control --samples 9

`filter_record()`'s level guard (tools/cymbal_band_balance.py:290) covers two
collections, `peak_db` and `pass_db`, and only the `peak_db` half has a control
that is red without it: `test_finite_ordinates_whose_parabola_overflows_are_refused`
drives Hbp1 -> `wf.peak` -> NaN. Nothing drives Hh1/Hh2/Hh3 -> `wf.fit_structure`
-> a non-finite `gain_db`, so the `pass_db` half of that guard was unpinned.
Before writing a control, this probe asks whether any finite-ordinate input can
REACH it -- a control needs an input that occurs, and a monkeypatched
`fit_structure` returning NaN would pass whether or not one does.

Method. For each of Hh1/Hh2/Hh3, read through the structure `filter_record()`
gives it (hp2, hp2, hp3), a seeded sample of finite-ordinate variants of the
committed curve, in three regimes:

    wild      ordinates replaced / offset / hz rescaled by 10**U(-200, 308), plus
              the existing control's 3-point overflow spike
    tame      the same perturbations within 10**U(-6, 3): the fit RUNS on these
    outlier   the top octave held inside [-60, 60] so the fit's initial gain is
              feasible, with wild spikes elsewhere: the fit RUNS on hostile data

Each sample's ordinates are asserted finite (a sample whose generation overflowed
is dropped and counted, not run: `:268` refuses those). `wf.fit_structure` is
called directly and classified: RAISE, RETURN finite, RETURN NON-FINITE.

Recorded result (2026-11-29, scipy 1.18.1 / numpy 2.5.5; 400 samples per curve,
seeds 2330 and 7, 2400 samples):

    returned a non-finite gain_db    0
    raised                         852   all ValueError: 752 "Initial guess is
                                          outside of provided bounds", 100
                                          "Residuals are not finite in the initial
                                          point."
    returned a finite gain_db     1544   every one inside [-60, +60], the bound
                                          `fit_structure` puts on gain_db
    dropped (generation overflowed)   4

So the `pass_db` half of :290 is defence in depth. `fit_structure` seeds
`gain_db` with the curve's own plateau and `least_squares` raises rather than
start outside [-60, 60] or on a non-finite residual, and when it does return,
`gain_db` is inside its bounds. The raise is caught at :279 and refused as
"could not be read as band-pass peaks / high-pass pass bands" -- the OTHER
Refused, not :290's. `tools/test_cymbal_band_balance.py::
test_finite_ordinates_do_not_reach_the_pass_db_half_of_the_level_guard` pins the
three designed recipes; this probe is the wider search behind it.

`--control` injects the defect this probe exists to see -- `fit_structure`
answering a NaN gain to every input but the committed curve -- and exits 0 only
if the probe then reports it (`--samples 9`: 21 of 27 NON-FINITE, CONTROL FIRED).
A probe that cannot fire cannot be read as UNREACHABLE.

Exit status. 0 when every sample raised or returned a finite `gain_db`.
1 when any sample RETURNED a non-finite `gain_db`: that half is then REACHABLE
and the control the issue asks for can be written from the printed sample.
2 when the run could not establish either (a committed curve whose own fit
does not return a finite gain).
"""
from __future__ import annotations

import argparse
import collections
import pathlib
import sys
import warnings

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import werner_fig4 as wf  # noqa: E402

#: What `filter_record()` reads each high-pass curve through.
STRUCT = {"Hh1": "hp2", "Hh2": "hp2", "Hh3": "hp3"}
REGIMES = ("wild", "tame", "outlier")
MAX = 1e308


def _mag(rng, lo, hi):
    return 10.0 ** rng.uniform(lo, hi)


def sample(rng, hz, db, regime):
    """One finite-or-not variant of `(hz, db)`; the caller drops a non-finite one."""
    h = np.array(hz, dtype=float)
    d = np.array(db, dtype=float)
    n = len(d)
    span = (-200.0, 308.0) if regime != "tame" else (-6.0, 3.0)
    if rng.random() < 0.5:
        k = int(rng.integers(1, n + 1))
        at = rng.choice(n, size=k, replace=False)
        d[at] = rng.choice([-1.0, 1.0], size=k) * np.array(
            [_mag(rng, *span) for _ in range(k)])
    if rng.random() < 0.5:
        d += rng.choice([-1.0, 1.0]) * _mag(rng, *span)
    if rng.random() < 0.3:
        h = h * _mag(rng, *span)
    if regime == "wild" and rng.random() < 0.3:
        lo = min(max(int(np.argmax(d)) - 1, 0), n - 3)
        d[lo:lo + 3] = [0.0, MAX, MAX - 2e304]
    if regime == "outlier":
        top = h > h.max() / 1.25
        d[top] = rng.uniform(-60.0, 60.0, size=int(top.sum()))
    return h, d


def classify(hz, db, struct):
    """`('RAISE', type, message)` or `('RETURN', finite, gain_db)`."""
    with np.errstate(all="ignore"):
        try:
            gain = wf.fit_structure(hz, db, struct)["gain_db"]
        except Exception as exc:                          # noqa: BLE001
            return "RAISE", type(exc).__name__, str(exc)[:48]
    return "RETURN", bool(np.isfinite(gain)), float(gain)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--samples", type=int, default=400)
    ap.add_argument("--seed", type=int, default=2330)
    ap.add_argument("--control", action="store_true",
                    help="inject the defect this probe exists to see -- fit_structure "
                         "answering a NaN gain to every input but the committed curve "
                         "-- and exit 0 only if the probe then reports it")
    a = ap.parse_args(argv)
    curves, _ = wf.from_artifact()
    print(f"werner_fig4 curves read from {wf.ARTIFACT}")
    if a.control:
        real_fit = wf.fit_structure
        committed = [(np.asarray(curves[c][0], dtype=float),
                      np.asarray(curves[c][1], dtype=float)) for c in STRUCT]

        def patched(hz, db, name):
            if any(np.array_equal(hz, h0) and np.array_equal(db, d0) for h0, d0 in committed):
                return real_fit(hz, db, name)
            return {"gain_db": float("nan"), "structure": name}

        wf.fit_structure = patched
    print(f"scipy {__import__('scipy').__version__}, numpy {np.__version__}; "
          f"{a.samples} seeded samples per curve, seed {a.seed}"
          + ("  [--control: a NaN gain injected for every non-committed input]"
             if a.control else ""))
    any_non_finite = inconclusive = 0
    shown = collections.Counter()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        for ci, (curve, struct) in enumerate(STRUCT.items()):
            hz0, db0 = curves[curve]
            rng = np.random.default_rng([a.seed, ci])
            # The committed curve first: a reader whose own fit is not a finite
            # RETURN measures nothing about the variants.
            kind, ok, gain0 = classify(hz0, db0, struct)
            if kind != "RETURN" or not ok:
                print(f"REFUSED {curve}: the committed curve does not fit to a finite gain")
                inconclusive += 1
                continue
            tally = collections.Counter()
            raised = collections.Counter()
            dropped = 0
            gains = []
            for i in range(a.samples):
                regime = REGIMES[i % len(REGIMES)]
                h, d = sample(rng, hz0, db0, regime)
                if not (np.isfinite(h).all() and np.isfinite(d).all()):
                    dropped += 1
                    continue
                kind, ok, detail = classify(h, d, struct)
                if kind == "RAISE":
                    tally[(regime, "RAISE")] += 1
                    raised[detail] += 1
                elif ok:
                    tally[(regime, "RETURN finite")] += 1
                    gains.append(detail)
                else:
                    tally[(regime, "RETURN NON-FINITE")] += 1
                    any_non_finite += 1
                    if shown[curve] < 3:
                        shown[curve] += 1
                        moved = ([f"hz[{j}]={v:.6g}" for j, v in enumerate(h) if v != hz0[j]]
                                 + [f"db[{j}]={v:.6g}" for j, v in enumerate(d) if v != db0[j]])
                        print(f"REACHES :290  {curve} {regime} gain_db={detail!r}; "
                              f"{len(moved)} ordinates moved from the committed curve: "
                              + " ".join(moved[:12]) + (f" ... (+{len(moved) - 12})"
                                                        if len(moved) > 12 else ""))
            print(f"\n{curve} through {struct} ({len(db0)} points; committed gain_db "
                  f"{gain0:+.4f}):")
            for regime in REGIMES:
                n_raise, n_fin = tally[(regime, "RAISE")], tally[(regime, "RETURN finite")]
                bad = tally[(regime, "RETURN NON-FINITE")]
                print(f"  {regime:9s} raise {n_raise:4d}   return finite {n_fin:4d}   "
                      f"return NON-FINITE {bad}")
            if gains:
                print(f"  every returned gain_db in [{min(gains):+.4f}, {max(gains):+.4f}]")
            print(f"  dropped as not finite-ordinate (not run): {dropped}")
            for msg, c in raised.most_common():
                print(f"  raised {c:4d}x {msg}")
    total = 3 * a.samples
    print(f"\n{total} samples seeded; returned a non-finite gain_db: {any_non_finite}; "
          f"inconclusive curves: {inconclusive}")
    if a.control:
        if any_non_finite and not inconclusive:
            print("CONTROL FIRED  the probe reported the injected NaN gain as REACHABLE")
            return 0
        print("CONTROL DID NOT FIRE  the probe is blind to a non-finite gain_db; "
              "its UNREACHABLE means nothing")
        return 1
    if inconclusive:
        print("NO VERDICT  a committed curve did not fit to a finite gain")
        return 2
    if any_non_finite:
        print("REACHABLE   the pass_db half of :290 has an input that reaches it: "
              "write the control")
        return 1
    print("UNREACHABLE every finite-ordinate sample raised or returned a finite "
          "gain_db: the pass_db half of :290 is defence in depth")
    return 0


if __name__ == "__main__":
    sys.exit(main())
