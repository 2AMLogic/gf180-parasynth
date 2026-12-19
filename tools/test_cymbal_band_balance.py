"""Known answers and controls for tools/cymbal_band_balance.py (#369/#396).

Four kinds of test, and the third and fourth are the ones that matter:

  * closed-form known answers -- a 2-pole band-pass is 0 dB at its own f0, a
    single RC pole is 3.01 dB down at its corner, a 2-pole high-pass reaches its
    stated pass band far above its corner;
  * cross-checks against numbers this tool did not produce -- Figure 9's own
    digitised curve (not its 2-pole fit), `werner_fig9.tilt_table`, and
    `model/cymbal_candidate.TONE_K1[*]["peak_db"]`;
  * the REFUSAL, asserted in both directions -- it must fire on this tree and it
    must LIFT on a complete precondition set, or it is an opinion compiled into
    a function rather than an assertion (CLAUDE.md: run a gate against the
    current state before committing it);
  * controls that must fail, as the properties x defects matrix, plus one
    control asserted BLIND by construction -- a gain common to all three bands
    is a level, not a balance, and a suite that reported it would be reading the
    wrong quantity.

And one binding test: the committed ablation record's own numbers must be the
ones this tool computes, so the scorecard's verdict cannot drift from the
instrument that produced it.
"""
from __future__ import annotations

import copy
from decimal import Decimal
import json
import math
import pathlib
import sys

import numpy as np
import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "model"), str(ROOT / "tools")]
import cymbal_candidate as cc                  # noqa: E402
import cymbal_band_balance as bb               # noqa: E402
import cymbal_tone_realisation as ct           # noqa: E402
import tone_stage_schematic as ts              # noqa: E402
import werner_fig4 as wf                       # noqa: E402
import werner_fig9 as w9                       # noqa: E402
import exit_contract                           # noqa: E402

ABLATION = bb.SCORECARD / "balance" / "balance-ablation.json"


@pytest.fixture(scope="module")
def figs():
    return w9.from_artifact()[0], ct.level_corner_hz()


# ---- closed-form known answers --------------------------------------------


def test_the_bandpass_is_unity_at_its_own_centre():
    """`bandpass_db` carries Figure 4's recorded PEAK, so it must be normalised
    at the peak. One dB of error here is one dB of balance error in every band."""
    for f0 in (3450.0, 7100.0, 274.4):
        assert float(bb.bandpass_db(np.array([f0]), f0, 6.0)[0]) == pytest.approx(0.0, abs=1e-9)


def test_the_bandpass_falls_6_db_per_octave_far_from_its_centre():
    f0 = 3450.0
    d = bb.bandpass_db(np.array([f0 * 16, f0 * 32]), f0, 6.0)
    assert float(d[1] - d[0]) == pytest.approx(-6.02, abs=0.1)


def test_the_2_pole_highpass_reaches_its_stated_pass_band():
    """`highpass2_db` carries Figure 4's recorded PASS BAND, so it must be
    normalised where f >> f0, not at the corner."""
    f0, q = 2500.0, 0.97
    assert float(bb.highpass2_db(np.array([f0 * 1000]), f0, q)[0]) == pytest.approx(0.0, abs=1e-3)
    # ...and at the corner a Q 0.97 section is NOT 3 dB down; that is the point
    # of keeping the two normalisations separate.
    assert abs(float(bb.highpass2_db(np.array([f0]), f0, q)[0])) > 0.1


def test_a_single_rc_pole_is_3_01_db_down_at_its_corner():
    f = bb.cc.LEVEL_CORNER_HZ
    d = bb.highpass1_db(np.array([f, f * 1000]), f)
    assert float(d[0] - d[1]) == pytest.approx(-3.0103, abs=0.01)


def test_the_chain_at_its_own_peak_is_the_recorded_constants():
    """The gate's `chain-normalisation` property as a standalone assertion: at
    the band-pass peak the chain contributes exactly BP peak + HP pass + the
    high-pass's own shape there, and nothing else."""
    for band in bb.BANDS:
        f = np.array([bb.BP_HZ[band]])
        got = float(bb.band_filter_db(band, f)[0])
        hp_pass = {"low": cc.HH1_PASS_DB, "decay": cc.HH2_PASS_DB,
                   "short": cc.HH3_PASS_DB}[band]
        if band == "low":
            shape = float(bb.highpass2_db(f, cc.HH1_HZ, cc.HH1_Q)[0])
        elif band == "decay":
            shape = float(bb.highpass2_db(f, cc.HH2_HZ, cc.HH2_Q)[0])
        else:
            shape = float(bb.highpass2_db(f, cc.HH3_HZ, cc.HH3_Q)[0]
                          + bb.highpass1_db(f, cc.HH3_P1_HZ)[0])
        want = cc.BP_PEAK_DB[bb.BP_KEY[band]] + hp_pass + shape
        assert got == pytest.approx(want, abs=bb.CHAIN_TOL_DB), band


# ---- cross-checks against numbers this tool did not produce ---------------


def test_the_tone_term_matches_figure_9s_own_digitised_curve(figs):
    """Not the 2-pole fit -- the DIGITISED POINTS. Ht3 is plotted across the
    whole band, so its value at the short band's 10079 Hz calibration third is
    read off the figure and owes nothing to this tool's model of it.

    Both routes are checked against it, which is the point: the short band is
    the ONE place where the figure and the solved network can be compared at
    the frequency the balance actually uses, and they must agree there."""
    fig9, _ = figs
    hz, db, _ = bb.tone_fit("short", fig9)
    f = bb.CENTRE_HZ["short"]
    assert hz.min() <= f <= hz.max()
    truth = float(np.interp(math.log10(f), np.log10(hz), db))
    ours = float(bb.tone_db("short", np.array([f]), fig9)[0])
    assert ours == pytest.approx(truth, abs=0.2), (ours, truth)
    nodal = bb.schematic_tone_term("short")["db"]
    assert nodal == pytest.approx(truth, abs=0.2), (nodal, truth)


def test_the_tone_terms_shape_reproduces_werner_fig9s_tilt_table(figs):
    """`tone_db` keeps the absolute gain where `tilt_table` normalises it away;
    normalised at 1 kHz the two must be the same curve."""
    fig9, _ = figs
    tilt = w9.tilt_table(fig9)
    for band, name in bb.BAND_OF.items():
        ours = bb.tone_db(band, ct.THIRDS, fig9)
        ours = ours - float(np.interp(1000.0, ct.THIRDS, ours))
        theirs = np.array([v for _, v, _ in tilt[name]])
        assert np.max(np.abs(ours - theirs)) < ct.TILT_TOL_DB, band


def test_the_models_recorded_peak_db_literals_are_the_artifacts(figs):
    """`model/cymbal_candidate.TONE_K1[*]["peak_db"]` are the values #396 asked
    to apply. Whatever is decided about applying them, they must be the
    artifact's -- a literal that drifts from its evidence is failure-modes.md's
    "claims outliving their evidence"."""
    fig9, _ = figs
    for band, name in bb.BAND_OF.items():
        _, _, fit = bb.tone_fit(band, fig9)
        assert cc.TONE_K1[band]["peak_db"] == pytest.approx(fit["gain_db"], abs=0.01), name


def test_the_models_recorded_bounds_and_gap_are_the_tools(figs):
    """`TONE_BOUND_AT_CENTRE_DB`, `FIGURE_TONE_BOUND_AT_CENTRE_DB` and
    `BALANCE_GAP_DB` are the numbers the model's docstring argues from. A
    literal that drifts from the tool that produced it is failure-modes.md's
    "claims outliving their evidence"."""
    fig9, corner = figs
    for band in bb.BANDS:
        got = bb.tone_term(band, fig9)["width_db"]
        assert got == pytest.approx(cc.TONE_BOUND_AT_CENTRE_DB[band], abs=1e-3), band
        fig = bb.figure_tone_term(band, fig9)["width_db"]
        assert fig == pytest.approx(cc.FIGURE_TONE_BOUND_AT_CENTRE_DB[band], abs=0.01), band
    g = bb.gap_db(fig9, corner)
    for band in bb.BANDS:
        assert g[band]["gap_db"] == pytest.approx(cc.BALANCE_GAP_DB[band], abs=0.01), band


# ---- the tone term is #390's nodal solution, pinned to it (#420) ----------


def test_the_tone_term_is_tone_stage_schematics_own_nodal_solution(figs):
    """THE binding test for #420. Every `tone` value the balance uses must be
    `tone_stage_schematic.db_at` at the fitted wiper fraction, at the frequency
    that band's level is set at -- not a transcription of it, and not a number
    that can drift the way #410's four prose figures did.

    Exact equality to 1e-9 dB, not a tolerance: one side is read from the
    committed record and the other is recomputed from the module that wrote it,
    so any difference at all means the record has gone stale.
    """
    fig9, _ = figs
    for band, name in ct.BAND_OF.items():
        f = bb.CENTRE_HZ[band]
        want = float(ts.db_at(np.array([f]), ts.ALPHA_K1, name)[0])
        got = bb.tone_term(band, fig9)
        assert got["db"] == pytest.approx(want, abs=1e-9), (band, name)
        assert got["hz"] == pytest.approx(f, abs=1e-9), band
        assert got["family"] == name
        assert got["route"] == bb.ROUTE_SCHEMATIC


def test_the_committed_schematic_artifact_is_the_modules_own_solution(figs):
    """`sn-p13-vr4.json` is the `schematic-vr4` precondition, so it must be the
    nodal solution rather than a snapshot of one. Re-emitted from the module
    and compared field by field: an artifact that could drift from its emitter
    would be a precondition satisfied by a stale file."""
    fig9, _ = figs
    assert bb.SCHEMATIC_ARTIFACT.exists()
    committed = json.loads(bb.SCHEMATIC_ARTIFACT.read_text())
    fresh = ts.balance_record(fig9)
    assert committed["alpha_k1"] == pytest.approx(ts.ALPHA_K1, abs=1e-12)
    assert committed["source"]["sha256"] == ts.SN_PDF_SHA256
    for band, name in ct.BAND_OF.items():
        assert committed["bands"][band]["family"] == name
        for key, entry in fresh["bands"][band]["at_hz"].items():
            got = committed["bands"][band]["at_hz"][key]
            for field in ("db", "bound_db", "lo_db", "hi_db", "residual_db"):
                assert got[field] == pytest.approx(entry[field], abs=1e-9), (band, key, field)


def test_the_tone_bound_collapsed_to_the_solutions_own_residual(figs):
    """#420's second deliverable. The `tone ±` column was 7.4 / 13.9 / 0.04 dB
    of Figure 9 extrapolation spread; resolving the network replaces it with
    that solution's largest disagreement with Figure 9's digitised curves plus
    3 sigma on its one fitted parameter. It must COLLAPSE -- and it must not
    collapse to zero, which would mean the bound had been dropped rather than
    re-derived."""
    fig9, _ = figs
    stats = ts.residual_stats(fig9)
    _, _, sigma, _ = ts.fit_alpha_k1_with_sigma(fig9)
    for band, name in ct.BAND_OF.items():
        t = bb.tone_term(band, fig9)
        want = ts.resolved_bound_db(bb.CENTRE_HZ[band], name,
                                    stats=stats, sigma_alpha=sigma)
        assert t["width_db"] == pytest.approx(2.0 * want["bound_db"], abs=1e-9), band
        assert 0.0 < t["width_db"] < 0.1, band
        assert t["width_db"] < bb.figure_tone_term(band, fig9)["width_db"] \
            or band == "short", band
    # ...and the whole point of the collapse: the propagated balance is now
    # inside the tolerance that the figure route is outside of.
    rel = bb.relative_db(fig9, ct.level_corner_hz())
    assert all(v["width_db"] < bb.BALANCE_BOUND_DB for v in rel.values()), rel


def test_the_short_bands_bound_is_the_one_place_both_routes_can_be_compared(figs):
    """Stated rather than smoothed over. 10079 Hz is inside Ht3's plotted
    window, so the short band is the only band where Figure 9's bound and the
    nodal solution meet at the frequency the balance uses -- and the nodal
    value lands just OUTSIDE Figure 9's 0.041 dB-wide bound there.

    That is a bound marginally too tight, not a disagreement between methods:
    the excursion is 0.02 dB, smaller than the solution's own residual against
    the same digitised curve, and three orders of magnitude below the
    applicability bound. Asserted with both a floor and a ceiling so it cannot
    grow silently in either direction."""
    fig9, _ = figs
    fig = bb.figure_tone_term("short", fig9)
    nodal = bb.schematic_tone_term("short")
    assert fig["measured"] is True and nodal["measured"] is True
    assert fig["width_db"] < 0.05
    outside = max(fig["lo_db"] - nodal["db"], nodal["db"] - fig["hi_db"])
    assert 0.0 < outside < 0.05, (outside, fig, nodal)
    assert outside < nodal["residual_db"] + nodal["alpha_db"]


def test_the_schematic_tone_term_refuses_a_frequency_it_never_solved(figs):
    """The record answers at the frequencies it was emitted for and REFUSES
    elsewhere rather than interpolating. A tool that answers where it cannot is
    worse than one that is absent, because its output looks like data."""
    with pytest.raises(bb.Refused) as e:
        bb.schematic_tone_term("low", at_hz=1234.0)
    assert "1234.0" in str(e.value)


def test_the_schematic_record_refuses_when_absent_or_malformed(tmp_path):
    with pytest.raises(bb.Refused) as e:
        bb.schematic_record(tmp_path / "nope.json")
    assert "--emit" in str(e.value)
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"artifact": "something-else"}))
    with pytest.raises(bb.Refused):
        bb.schematic_record(bad)


# ---- #431: `filter-figure` and `vca-drive` used to gate on `path.exists()` -
# and never read the file. An empty file at either path lifted the refusal
# without a single number reaching the balance; these mirror the schematic
# control above, which already got this right.


def test_the_filter_record_refuses_when_absent_or_malformed(tmp_path):
    with pytest.raises(bb.Refused) as e:
        bb.filter_record(tmp_path / "nope.json")
    assert "werner_fig4.py" in str(e.value)

    empty = tmp_path / "empty.json"
    empty.write_text("")
    with pytest.raises(bb.Refused):
        bb.filter_record(empty)

    no_curves = tmp_path / "no-curves.json"
    no_curves.write_text(json.dumps({"source": {}}))
    with pytest.raises(bb.Refused):
        bb.filter_record(no_curves)

    missing_curve = tmp_path / "missing-curve.json"
    missing_curve.write_text(json.dumps({"curves": {"Hbp1": {"hz": [1, 2, 3, 4, 5],
                                                              "db": [1, 2, 3, 4, 5]}}}))
    with pytest.raises(bb.Refused) as e:
        bb.filter_record(missing_curve)
    assert "Hbp2" in str(e.value)


def test_the_filter_record_refuses_a_curve_that_disagrees_with_the_pinned_constants(tmp_path):
    """A well-formed artifact carrying an obviously wrong peak must move the
    gate, not just a missing one -- the control CLAUDE.md asks for: hand it a
    wrong drive term and require the computed answer to move."""
    curves, blob = wf.from_artifact()
    moved = {k: {"hz": [round(float(v), 4) for v in h], "db": [round(float(v), 4) for v in d]}
             for k, (h, d) in curves.items()}
    moved["Hbp1"] = {k: [v + 6.0 if k == "db" else v for v in vv]
                     for k, vv in moved["Hbp1"].items()}
    bad = tmp_path / "moved-peak.json"
    bad.write_text(json.dumps({"curves": moved}))
    with pytest.raises(bb.Refused) as e:
        bb.filter_record(bad)
    assert "BP_PEAK_DB[low]" in str(e.value)


# ---- #1837: a non-finite ordinate is REFUSED, not read as a NaN peak ------
# The cross-check above asks `abs(v - want) > FILTER_TOL_DB`, and a NaN makes
# every ordering comparison False (#134's shape). `wf.peak` answers a NaN
# ordinate with a NaN peak and raises nothing, so that peak was in no mismatch
# list: the artifact was accepted, cached, and `preconditions()` counted the
# figure present.

FIG4_CURVES = ("Hbp1", "Hbp2", "Hh1", "Hh2", "Hh3")


def _fig4_variant(folder, name, curve, axis, which, value):
    """`werner-fig4.json` with ordinate(s) `which` of one curve replaced by
    `value`, written the way the committed one is. `json.dumps` writes a
    non-finite float as the bare token `NaN` / `Infinity` and `json.loads`
    reads it back: that is the path a non-finite ordinate takes from the file
    to the reader."""
    curves, _ = wf.from_artifact()
    out = {k: {"hz": [float(v) for v in h], "db": [float(v) for v in d]}
           for k, (h, d) in curves.items()}
    out[curve][axis][which] = value
    p = folder / name
    p.write_text(json.dumps({"curves": out}))
    return p


def test_the_committed_filter_record_still_passes():
    """The guards are satisfiable on the current state: every ordinate of the
    committed artifact is finite, and its band-pass peaks read 22.95 dB (low)
    and 24.10 dB (high)."""
    got = bb.filter_record()
    assert got["peak_db"]["low"] == pytest.approx(22.95, abs=0.01)
    assert got["peak_db"]["high"] == pytest.approx(24.10, abs=0.01)


@pytest.mark.parametrize("curve", FIG4_CURVES)
@pytest.mark.parametrize("axis", ["hz", "db"])
@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")],
                         ids=["nan", "inf", "-inf"])
def test_the_filter_record_refuses_a_non_finite_ordinate_naming_the_curve(
        tmp_path, curve, axis, value):
    """Ordinate 0 is away from every peak. For Hbp1/Hbp2 the reader never
    looked there: a NaN in `hz`, or a -inf in `db`, left the artifact accepted
    with its peak reading exactly right."""
    p = _fig4_variant(tmp_path, "one-ordinate.json", curve, axis, 0, value)
    with pytest.raises(bb.Refused) as e:
        bb.filter_record(p)
    assert f"curve {curve!r}" in str(e.value) and "non-finite" in str(e.value)
    assert str(p) not in bb._FILTER_CACHE


@pytest.mark.parametrize("every", [False, True], ids=["one-ordinate", "every-ordinate"])
def test_a_nan_low_band_pass_peak_is_refused_and_not_cached(tmp_path, every):
    """The issue's own control: one NaN in `Hbp1.db`, and every `Hbp1.db`
    ordinate NaN, were each ACCEPTED with `peak_db['low'] = nan` and written
    to `_FILTER_CACHE`."""
    curves, _ = wf.from_artifact()
    at = int(np.argmax(curves["Hbp1"][1]))
    which, value = ((slice(None), [float("nan")] * len(curves["Hbp1"][1])) if every
                    else (at, float("nan")))
    p = _fig4_variant(tmp_path, "nan-peak.json", "Hbp1", "db", which, value)
    with pytest.raises(bb.Refused, match="non-finite") as e:
        bb.filter_record(p)
    assert "curve 'Hbp1'" in str(e.value)
    assert str(p) not in bb._FILTER_CACHE


def test_finite_ordinates_whose_parabola_overflows_are_refused(tmp_path):
    """The adversary for the ordinate guard itself (verification-rules rule
    8): every ordinate finite, and the peak still NaN. Three finite dB
    ordinates around Hbp1's peak with a second difference near the float range
    overflow `np.polyfit`, and `wf.peak` returns NaN without raising. The
    premise is asserted, so a numpy that stopped overflowing fails this test
    at its premise instead of passing on a peak that is finite."""
    curves, _ = wf.from_artifact()
    at = int(np.argmax(curves["Hbp1"][1]))
    p = _fig4_variant(tmp_path, "overflow.json", "Hbp1", "db", slice(at - 1, at + 2),
                      [0.0, 1e308, 1e308 - 2e304])
    hz, db = wf.from_artifact(p)[0]["Hbp1"]
    assert np.isfinite(hz).all() and np.isfinite(db).all()
    with np.errstate(all="ignore"):
        assert not np.isfinite(wf.peak(hz, db)[1])
        with pytest.raises(bb.Refused, match="non-finite") as e:
            bb.filter_record(p)
    assert "curve 'Hbp1'" in str(e.value)
    assert str(p) not in bb._FILTER_CACHE


@pytest.mark.parametrize("not_a_number", [None, "x"], ids=["null", "string"])
def test_an_ordinate_that_is_not_a_number_at_all_is_still_refused(tmp_path, not_a_number):
    """JSON `null`, or a string, gives `np.array` a dtype `np.isfinite` cannot
    read. That must stay a REFUSAL naming the curve, not a TypeError out of
    the guard added to catch it."""
    p = _fig4_variant(tmp_path, "not-a-number.json", "Hbp2", "db", 4, not_a_number)
    with pytest.raises(bb.Refused) as e:
        bb.filter_record(p)
    assert "curve 'Hbp2'" in str(e.value) and "non-finite" in str(e.value)
    assert str(p) not in bb._FILTER_CACHE


def test_a_nan_peak_at_the_filter_figure_path_does_not_lift_the_refusal(monkeypatch):
    """Through the acceptance path, not only the reader: `preconditions()`
    counted `filter-figure` present for this artifact. As in the #431 test
    below, the substitute is a sibling of the real artifact, because the
    table reports each path relative to the repo root."""
    p = _fig4_variant(bb.wf.ARTIFACT.parent, "_test_1837_nan_werner-fig4.json",
                      "Hbp1", "db", 0, float("nan"))
    monkeypatch.setattr(bb.wf, "ARTIFACT", p)
    try:
        by_name = {q["name"]: q for q in bb.preconditions()}
        assert by_name["filter-figure"]["present"] is False
    finally:
        p.unlink()


def test_an_empty_file_at_the_filter_figure_path_does_not_lift_the_refusal(monkeypatch):
    """`preconditions()` reports each path relative to the repo root, so the
    substitute has to live under it too -- this is the real configured path
    (`werner_fig4.ARTIFACT`), monkeypatched to an empty sibling file and
    cleaned up unconditionally."""
    empty = bb.wf.ARTIFACT.parent / "_test_431_empty_werner-fig4.json"
    empty.write_text("")
    monkeypatch.setattr(bb.wf, "ARTIFACT", empty)
    try:
        by_name = {p["name"]: p for p in bb.preconditions()}
        assert by_name["filter-figure"]["present"] is False
    finally:
        empty.unlink()


def test_the_vca_drive_record_refuses_when_absent_or_malformed(tmp_path):
    with pytest.raises(bb.Refused) as e:
        bb.vca_drive_record(tmp_path / "nope.json")
    assert "#432" in str(e.value) or "PR #433" in str(e.value)

    empty = tmp_path / "empty.json"
    empty.write_text("")
    with pytest.raises(bb.Refused):
        bb.vca_drive_record(empty)

    no_term = tmp_path / "no-term.json"
    no_term.write_text(json.dumps({"tool": "tools/cymbal_vca_drive.py"}))
    with pytest.raises(bb.Refused):
        bb.vca_drive_record(no_term)

    partial = tmp_path / "partial.json"
    partial.write_text(json.dumps({"vca_term_db": {"chain_db": {"low": 0.0}}}))
    with pytest.raises(bb.Refused):
        bb.vca_drive_record(partial)


def test_a_well_formed_vca_drive_record_is_read_but_not_a_reason_to_answer(tmp_path):
    """A complete, well-formed `vca-drive.json` satisfies the precondition --
    but `balance_gains` still does not fold its term into the arithmetic
    (#432/PR #433 is not settled); this is the decision stated explicitly,
    not a silent gap."""
    ok = tmp_path / "vca-drive.json"
    ok.write_text(json.dumps({"vca_term_db": {
        "chain_db": {"low": 0.0, "decay": 3.52, "short": 4.97},
        "bound_db": {"low": 0.0, "decay": 7.26, "short": 8.72},
    }}))
    rec = bb.vca_drive_record(ok)
    assert rec["chain_db"]["short"] == pytest.approx(4.97)


def test_an_empty_file_at_the_vca_drive_path_does_not_lift_the_refusal(monkeypatch, figs):
    """The acceptance test #431 asks for directly: drop a content-free file at
    the REAL `vca-drive.json` path and confirm `balance_gains` still refuses,
    naming `vca-drive`, rather than answering because a file happens to exist."""
    fig9, corner = figs
    empty = bb.VCA_ARTIFACT.parent / "_test_431_empty_vca-drive.json"
    empty.write_text("")
    monkeypatch.setattr(bb, "VCA_ARTIFACT", empty)
    try:
        by_name = {p["name"]: p for p in bb.preconditions()}
        assert by_name["vca-drive"]["present"] is False
        with pytest.raises(bb.Refused) as e:
            bb.balance_gains(fig9, corner)
        assert "vca-drive" in str(e.value)
    finally:
        empty.unlink()


# ---- the bound, evaluated where the levels are actually set ---------------


def test_the_low_bands_bound_is_tighter_at_its_own_centre_than_at_7100(figs):
    """The headline correction. #396 and reference §18 quote 18 dB for Ht1; that
    is the bound at 7.1 kHz, and the low band is levelled at 3175 Hz. It is a
    statement about FIGURE 9's window, so it stays on the figure route after
    #420 moved the balance itself onto the solved network."""
    fig9, _ = figs
    here = bb.figure_tone_term("low", fig9)["width_db"]
    there = bb.figure_tone_term("low", fig9, at_hz=7100.0)["width_db"]
    assert here < there
    assert there > 15.0        # the figure #396 quotes is reproduced...
    assert here < 10.0         # ...and is not the number that applies


def test_the_short_bands_figure_tone_term_is_measured_not_extrapolated(figs):
    fig9, _ = figs
    t = bb.figure_tone_term("short", fig9)
    assert t["measured"] is True
    assert t["width_db"] < 1.0
    for band in ("low", "decay"):
        assert bb.figure_tone_term(band, fig9)["measured"] is False


def test_the_figure_route_is_wide_and_the_schematic_route_is_not(figs):
    """The gate's `tone-bound` property as a standalone assertion, in both
    halves. If the first ever became false, #396's exclusion of the figure
    route would be unearned; if the second ever became false, #390's solution
    would not have resolved the term #420 says it resolved."""
    fig9, corner = figs
    fig = bb.relative_db(fig9, corner, route=bb.ROUTE_FIGURE)
    nodal = bb.relative_db(fig9, corner, route=bb.ROUTE_SCHEMATIC)
    assert any(v["width_db"] > bb.BALANCE_BOUND_DB for v in fig.values()), fig
    assert all(v["width_db"] <= bb.BALANCE_BOUND_DB for v in nodal.values()), nodal


# ---- the refusal, in both directions -------------------------------------


def test_the_vca_drive_precondition_refuses_on_this_tree_and_schematic_vr4_no_longer_does(figs):
    """The refusal, asserted in the direction #420 changed. `schematic-vr4` was
    absent when #396's step was written and #390/#417 supplied it, so the
    refusal must now name `vca-drive` and NOT `schematic-vr4` -- a refusal that
    went on naming a resolved input would be reporting a state of the
    repository that stopped being true."""
    fig9, corner = figs
    assert bb.SCHEMATIC_ARTIFACT.exists()
    assert not bb.VCA_ARTIFACT.exists()
    by_name = {p["name"]: p for p in bb.preconditions()}
    assert by_name["schematic-vr4"]["present"] is True
    assert by_name["vca-drive"]["present"] is False
    with pytest.raises(bb.Refused) as e:
        bb.balance_gains(fig9, corner)
    assert "vca-drive" in str(e.value)
    assert "schematic-vr4" not in str(e.value)


def test_the_refusal_is_not_vacuous(figs):
    """Hand it a complete precondition set and it ANSWERS. An unsatisfiable
    gate trains everyone to ignore gates, including the ones that work."""
    fig9, corner = figs
    got = bb.balance_gains(fig9, corner,
                           present={p["name"]: True for p in bb.preconditions()})
    assert set(got) == set(bb.BANDS)
    assert got["low"] == pytest.approx(0.0, abs=1e-9)
    assert got["short"] > got["decay"] > 0.0


def test_each_missing_precondition_refuses_on_its_own(figs):
    fig9, corner = figs
    names = [p["name"] for p in bb.preconditions()]
    for missing in names:
        present = {n: n != missing for n in names}
        with pytest.raises(bb.Refused) as e:
            bb.balance_gains(fig9, corner, present=present)
        assert missing in str(e.value), missing


def test_the_excluded_figure_route_refuses_on_its_measured_bound(figs):
    """#396 excludes further figure-fitting. That exclusion is a measurement
    here, not a decree: the propagated bound does not fit the 3.0 dB tolerance."""
    fig9, corner = figs
    with pytest.raises(bb.Refused) as e:
        bb.figure_route_gains(fig9, corner)
    assert str(bb.BALANCE_BOUND_DB) in str(e.value)


def test_an_absent_or_malformed_level_record_refuses(tmp_path):
    with pytest.raises(bb.Refused):
        bb.shipped_rule_levels(tmp_path / "nope.json")
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"levels": {"per_band": {"low": {}}}}))
    with pytest.raises(bb.Refused):
        bb.shipped_rule_levels(bad)


# ---- the gap, and the rule it is measured against ------------------------


def test_the_shipped_rule_relative_levels_bind_to_the_registers_it_wrote():
    """candidate3.json records each band's energies AND the amp / envelope
    registers the rule wrote to reach them. Two records of one level, so each
    must reproduce the other -- otherwise the gap is arithmetic about a level
    rule nothing implements."""
    lv = bb.shipped_rule_levels()
    for band, v in lv.items():
        want = math.sqrt(v["shipped_abs"] / v["unit_abs"]) * bb.UNIT_AMP
        got = v["amp"] * v["env_gain"]
        assert 20 * math.log10(got / want) == pytest.approx(0.0, abs=bb.RULE_BIND_TOL), band


def test_the_gap_is_larger_than_the_figure_bound_it_was_blamed_on(figs):
    """The finding. If the 9-18 dB figure uncertainty were what blocks the
    balance, the gap would be of that size. It is 39.8 dB in the short band,
    against the widest bound the FIGURE route ever offered (21.3 dB) -- the
    comparison is made against that one, not against the resolved bound, because
    "39.8 exceeds 0.07" asserts nothing."""
    fig9, corner = figs
    g = bb.gap_db(fig9, corner)
    figg = bb.gap_db(fig9, corner, route=bb.ROUTE_FIGURE)
    assert g["low"]["gap_db"] == pytest.approx(0.0, abs=1e-9)
    assert max(abs(v["gap_db"]) for v in g.values()) \
        > max(v["bound_db"] for v in figg.values())
    assert g["short"]["gap_db"] > 30.0


def test_resolving_the_tone_term_made_the_gaps_bigger_not_smaller(figs):
    """#420's item 3, as an assertion rather than a sentence. If VR4's network
    had been the missing explanation for the 38 dB residual, resolving it would
    have shrunk the gaps. It grew them: +0.28 dB (decay) and +1.56 dB (short).
    The refusal's rationale therefore survives its own re-derivation, and the
    direction is the one that would have falsified it."""
    fig9, corner = figs
    g = bb.gap_db(fig9, corner)
    figg = bb.gap_db(fig9, corner, route=bb.ROUTE_FIGURE)
    moved = {b: g[b]["gap_db"] - figg[b]["gap_db"] for b in bb.BANDS}
    assert moved["low"] == pytest.approx(0.0, abs=1e-9)
    assert moved["decay"] == pytest.approx(0.28, abs=0.02), moved
    assert moved["short"] == pytest.approx(1.56, abs=0.02), moved


# ---- #1928: a NON-FINITE figure-route bound or gap used to pass rule-bind
#
# `rule-bind` takes `max()` over the three bands' gaps and over the FIGURE
# route's bounds, and Python's `max()` drops a NaN that is not its first
# argument. A non-finite FIGURE bound in the `decay` band shrank "the widest
# bound anyone has offered for the tone term" from 21.3 dB to 14.7 dB and the
# magnitude claim passed against that smaller number; an infinite gap
# satisfied `biggest > widest` outright. The figure route's numbers come from
# `werner_fig9.extrapolation_bound`, which no record loader guards. Measured
# through `properties()` on `origin/main` @ `dd0449e0`, before the guards: 12
# of the 18 `rule-bind` rows below PASSED and the other 6 FAILED printing the
# non-finite value where a bound belongs (`widest FIGURE tone bound nan`);
# `figure_tone_term` returned every one of its 39 rows as a level.

#: `isnan` alone is blind to the two infinities (#134).
NON_FINITE_FIGURE = (("nan", float("nan")), ("+inf", float("inf")),
                     ("-inf", float("-inf")))


def _wrap(monkeypatch, name, alter):
    """`bb.<name>` := `alter(real, *args, **kwargs)`. The real function is
    handed to `alter`, so every call it leaves alone is still the real one."""
    real = getattr(bb, name)

    def wrapped(*args, **kwargs):
        return alter(real, *args, **kwargs)

    monkeypatch.setattr(bb, name, wrapped)


def _bound_with(monkeypatch, bands, **override):
    """`extrapolation_bound`'s result for `bands`, as `_bound_cached` returns
    it, with `override` on top -- a copy, so the real `_BOUND_CACHE` is never
    poisoned."""
    def alter(real, band, hz, db, f):
        got = real(band, hz, db, f)
        return {**got, **override} if band in bands else got
    _wrap(monkeypatch, "_bound_cached", alter)


def _figure_term_with(monkeypatch, bands, **override):
    """`figure_tone_term`'s result for `bands` with `override` on top: the
    term function itself bypassed, which is what a mock -- or any future
    caller -- handing `rule-bind` a non-finite bound looks like."""
    def alter(real, band, fig9, **kwargs):
        got = real(band, fig9, **kwargs)
        return {**got, **override} if band in bands else got
    _wrap(monkeypatch, "figure_tone_term", alter)


def _gap_with(monkeypatch, bands, **override):
    """`gap_db`'s SCHEMATIC-route result for `bands` with `override` on top.
    The figure-route call passes through: `rule-bind` reads only `bound_db`
    from it, and the gap it compares is the schematic route's."""
    def alter(real, fig9, corner_hz, **kwargs):
        got = real(fig9, corner_hz, **kwargs)
        if kwargs.get("route", None) in (None, bb.ROUTE_SCHEMATIC):
            got = {**got, **{b: {**got[b], **override} for b in bands}}
        return got
    _wrap(monkeypatch, "gap_db", alter)


@pytest.mark.parametrize("value", [v for _, v in NON_FINITE_FIGURE],
                         ids=[n for n, _ in NON_FINITE_FIGURE])
@pytest.mark.parametrize("field", ("lo_db", "hi_db"))
@pytest.mark.parametrize("band", bb.BANDS)
def test_figure_tone_term_refuses_a_non_finite_bound_naming_band_and_field(
        figs, monkeypatch, band, field, value):
    """Injected where the figure route's numbers come from: the output of
    `werner_fig9.extrapolation_bound`, which no record guard reads."""
    fig9, _ = figs
    _bound_with(monkeypatch, (band,), **{field: value})
    with pytest.raises(bb.Refused) as e:
        bb.figure_tone_term(band, fig9)
    assert f"{band} band" in str(e.value), str(e.value)
    assert f"{field} = " in str(e.value), str(e.value)


@pytest.mark.parametrize("value", [v for _, v in NON_FINITE_FIGURE],
                         ids=[n for n, _ in NON_FINITE_FIGURE])
@pytest.mark.parametrize("field", ("hz", "db"))
@pytest.mark.parametrize("band", bb.BANDS)
def test_figure_tone_term_refuses_a_non_finite_frequency_or_level(
        figs, monkeypatch, band, field, value):
    """`hz` is the frequency asked for and `db` is `tone_db`'s answer; neither
    passes through the bound, so a guard on the bound alone returns both."""
    fig9, _ = figs
    ask = {"at_hz": value} if field == "hz" else {}
    if field == "db":
        _wrap(monkeypatch, "tone_db", lambda real, *a, **k: np.array([value]))
    with pytest.raises(bb.Refused) as e:
        bb.figure_tone_term(band, fig9, **ask)
    assert f"{band} band" in str(e.value), str(e.value)
    assert f"{field} = " in str(e.value), str(e.value)


@pytest.mark.parametrize("band", bb.BANDS)
def test_figure_tone_term_refuses_a_width_that_overflows_two_finite_bounds(
        figs, monkeypatch, band):
    """`width_db` is `hi_db - lo_db`, and two FINITE bounds can differ by more
    than a float holds. Only `width_db` is non-finite here, so a guard over
    `lo_db` / `hi_db` alone returns `inf` as a bound."""
    fig9, _ = figs
    _bound_with(monkeypatch, (band,), lo_db=-1e308, hi_db=1e308)
    with pytest.raises(bb.Refused) as e:
        bb.figure_tone_term(band, fig9)
    assert "width_db = inf" in str(e.value), str(e.value)
    assert "lo_db = " not in str(e.value) and "hi_db = " not in str(e.value)


@pytest.mark.parametrize("value", [v for _, v in NON_FINITE_FIGURE],
                         ids=[n for n, _ in NON_FINITE_FIGURE])
@pytest.mark.parametrize("band", bb.BANDS)
def test_the_gate_refuses_a_non_finite_figure_bound_from_its_source(
        figs, monkeypatch, band, value):
    """The issue's rows through the gate that ships. Before #1928 the bound
    reached `rule-bind`'s `max()` unguarded, and the property PASSED for
    `decay` (on a widest bound of 14.7 dB) and for `short`."""
    fig9, corner = figs
    _bound_with(monkeypatch, (band,), lo_db=value, hi_db=value)
    with pytest.raises(bb.Refused) as e:
        bb.properties(fig9, corner)
    assert f"{band} band" in str(e.value), str(e.value)
    assert "lo_db = " in str(e.value), str(e.value)


#: `(lo_db, hi_db)` handed to one band's figure term, and the width each
#: propagates to that band's `bound_db`: (nan, nan) a NaN width, (-inf, +inf)
#: a +inf width, (+inf, -inf) a -inf width.
POISONED_BOUNDS = (("nan", float("nan"), float("nan")),
                   ("+inf", float("-inf"), float("inf")),
                   ("-inf", float("inf"), float("-inf")))


@pytest.mark.parametrize("lo, hi", [(lo, hi) for _, lo, hi in POISONED_BOUNDS],
                         ids=[n for n, _, _ in POISONED_BOUNDS])
@pytest.mark.parametrize("band", bb.BANDS)
def test_rule_bind_refuses_a_non_finite_figure_bound_even_from_a_bypassed_term(
        figs, monkeypatch, band, lo, hi):
    """The issue's table row by row, with the term function mocked directly so
    `figure_tone_term`'s own guard is not what refuses. `rule-bind`'s `max()`
    is then the last thing that can see the non-finite bound -- and it
    dropped it: `low` is the reference, so poisoning it poisons all three."""
    fig9, corner = figs
    _figure_term_with(monkeypatch, (band,), lo_db=lo, hi_db=hi)
    reached = bb.gap_db(fig9, corner, route=bb.ROUTE_FIGURE)[band]["bound_db"]
    assert not math.isfinite(reached), f"the poison never reached {band}'s bound_db: {reached}"
    ok, detail = bb.properties(fig9, corner)["rule-bind"]
    assert ok is not True, detail
    assert f"figure {band} bound_db = " in detail, detail


@pytest.mark.parametrize("value", [v for _, v in NON_FINITE_FIGURE],
                         ids=[n for n, _ in NON_FINITE_FIGURE])
@pytest.mark.parametrize("band", bb.BANDS)
def test_rule_bind_refuses_a_non_finite_gap_even_from_a_bypassed_gap_db(
        figs, monkeypatch, band, value):
    """`biggest = max(abs(v["gap_db"]) ...)`. A NaN in `decay` or `short` was
    dropped -- the short band's 39.8 dB gap left the claim -- and an infinite
    gap in ANY band satisfied `biggest > widest` outright."""
    fig9, corner = figs
    _gap_with(monkeypatch, (band,), gap_db=value)
    reached = bb.gap_db(fig9, corner)[band]["gap_db"]
    assert not math.isfinite(reached), f"the poison never reached {band}'s gap_db: {reached}"
    ok, detail = bb.properties(fig9, corner)["rule-bind"]
    assert ok is not True, detail
    assert f"schematic {band} gap_db = " in detail, detail


def test_the_unmodified_figure_route_still_passes_in_the_same_harness(figs, monkeypatch):
    """The control row: every wrapper installed and altering nothing. The
    committed artifacts pass every property THROUGH the harness, and
    `rule-bind` still reads the widest FIGURE bound at 21.3 dB."""
    fig9, corner = figs
    _bound_with(monkeypatch, ())
    _figure_term_with(monkeypatch, ())
    _gap_with(monkeypatch, ())
    got = bb.properties(fig9, corner)
    assert all(ok is True for ok, _ in got.values()), got
    assert got["rule-bind"][1].endswith("widest FIGURE tone bound 21.3"), got["rule-bind"][1]


@pytest.mark.parametrize("mode", ["--check", "--json"])
@pytest.mark.parametrize("band", ("decay", "short"))
def test_cli_refuses_a_non_finite_figure_bound(mode, band, monkeypatch, tmp_path, capsys):
    """What a CI step runs: exit 2 with `REFUSED:` naming the band and the
    field, and no evidence record written. Before #1928 both of these bands
    printed `gate: PASS` and exited 0."""
    _bound_with(monkeypatch, (band,), lo_db=float("nan"), hi_db=float("nan"))
    dest = tmp_path / "evidence.json"
    args = [mode, str(dest)] if mode == "--json" else [mode]
    assert bb.main(args) == 2
    out = capsys.readouterr().out
    assert out.startswith("REFUSED:") and f"{band} band" in out and "lo_db = nan" in out, out
    assert not dest.exists()


# ---- the ablation's level solver ------------------------------------------


def _fake_cal():
    lv = bb.shipped_rule_levels()
    return {"per_band": {b: dict(v) for b, v in lv.items()}, "amps": {}}


def test_the_ablation_imposes_exactly_the_gaps_and_nothing_else(figs):
    """`rebalance` may move the absolute level (the anchor is not the claim) but
    every band-to-band RATIO must move by exactly its gap."""
    fig9, corner = figs
    cal = _fake_cal()
    out = bb.rebalance(cal, fig9, corner)
    gaps = bb.gap_db(fig9, corner)
    base = {b: math.sqrt(cal["per_band"][b]["shipped_abs"] / cal["per_band"][b]["unit_abs"])
            for b in bb.BANDS}
    new = {b: out["per_band"][b]["amp"] * out["per_band"][b]["env_gain"] / bb.UNIT_AMP
           for b in bb.BANDS}
    for b in bb.BANDS:
        moved = 20 * math.log10((new[b] / new["low"]) / (base[b] / base["low"]))
        assert moved == pytest.approx(gaps[b]["gap_db"], abs=0.05), b


def test_the_ablation_keeps_every_band_inside_its_registers(figs):
    fig9, corner = figs
    out = bb.rebalance(_fake_cal(), fig9, corner)
    for b, v in out["per_band"].items():
        assert v["amp"] <= bb.AMP_MAX + 1e-9, b
        assert bb._env_base_peak(b) * v["env_gain"] <= bb.ENV_PEAK_MAX + 1e-9, b
    # the anchor is the LARGEST common scale that fits, so at least one band
    # must be hard against a ceiling -- otherwise the solver left level unused.
    tight = [b for b, v in out["per_band"].items()
             if bb._env_base_peak(b) * v["env_gain"] > bb.ENV_PEAK_MAX - 1e-6
             or v["amp"] > bb.AMP_MAX - 1e-9]
    assert tight, out["per_band"]


def test_the_ablation_refuses_a_target_it_cannot_reach(figs):
    """A level the registers cannot hold must refuse, not clip: a silently
    clamped band is a different balance."""
    fig9, corner = figs
    cal = _fake_cal()
    cal["per_band"]["short"]["unit_abs"] = 1e-30       # demands ~300 dB of gain
    saved = bb.ENV_PEAK_MAX
    try:
        bb.ENV_PEAK_MAX = 1e-12                       # every band now over the top
        with pytest.raises(bb.Refused):
            bb.rebalance(cal, fig9, corner)
    finally:
        bb.ENV_PEAK_MAX = saved


def test_the_ablation_refuses_a_non_finite_level_or_gap_before_min_drops_it(figs, monkeypatch):
    """#2014. `k = min(ceiling[b] / want[b] for b in BANDS)` is the anchor every
    band is scaled by, and min() drops a NaN that is not its first argument: a
    non-finite `want` in DECAY or SHORT used to leave the anchor to the other
    two bands, and the band then passed both ceiling checks (False for a NaN)
    and came back as NaN. `calibrate()` cannot emit one -- its render is the
    fixed-point model's int16 clip cast to float -- but `rebalance` takes
    `cal` as a dict and `gap_db()` as it comes, and nothing said so. The
    refusal names the band and the field."""
    fig9, corner = figs
    clean = bb.rebalance(_fake_cal(), fig9, corner)      # the anchor's own arithmetic
    cal = _fake_cal()
    cal["per_band"]["short"]["shipped_abs"] = math.nan
    with pytest.raises(bb.Refused) as exc:
        bb.rebalance(cal, fig9, corner)
    assert "short band shipped_abs" in str(exc.value)

    real = bb.gap_db
    monkeypatch.setattr(bb, "gap_db", lambda f, c, **kw: {
        **real(f, c, **kw), "decay": {**real(f, c, **kw)["decay"], "gap_db": math.inf}})
    with pytest.raises(bb.Refused) as exc:
        bb.rebalance(_fake_cal(), fig9, corner)
    assert "decay band gap_db" in str(exc.value)
    # and every band still lands inside its registers on the clean tree
    for v in clean["per_band"].values():
        assert math.isfinite(v["amp"]) and math.isfinite(v["env_gain"])


# ---- the committed ablation record binds to this tool --------------------
@pytest.mark.skipif(not ABLATION.exists(), reason="ablation record not present")
def test_the_committed_ablation_used_the_gaps_this_tool_computes(figs):
    fig9, corner = figs
    blob = json.loads(ABLATION.read_text())
    gaps = bb.gap_db(fig9, corner)
    for b, v in blob["levels"]["ablation"]["gap_db"].items():
        assert v == pytest.approx(gaps[b]["gap_db"], abs=0.01), b
    assert blob["variant"] == "balance"
    assert blob["sources_dirty"] is False


# `docs/scorecard/cymbal-369/balance/README.md` §4, as (tilt, worst, n>6) per
# window. A table in a document is not a fact: these are re-derived from the
# record on every run, so a scorecard number that drifts from its render breaks
# the suite instead of quietly outliving its evidence.
ABLATION_SUMMARY = {"0-50ms": (9.0, 18.0, 8),
                    "50-300ms": (19.3, 17.3, 9),
                    "300-1000ms": (21.3, 14.5, 10)}


@pytest.mark.skipif(not ABLATION.exists(), reason="ablation record not present")
def test_the_scorecard_summary_table_is_the_records_own_numbers():
    blob = json.loads(ABLATION.read_text())
    for window, (tilt, worst, n) in ABLATION_SUMMARY.items():
        r = blob["thirds"][window]["candidate_minus_808"]
        keys = list(r)
        assert r[keys[-1]] - r[keys[0]] == pytest.approx(tilt, abs=0.05), window
        assert max(abs(v) for v in r.values()) == pytest.approx(worst, abs=0.05), window
        assert sum(1 for v in r.values() if abs(v) > 6.0) == n, window
    assert blob["bands"]["candidate"]["H_minus_L_db"] == pytest.approx(25.07, abs=0.01)
    assert blob["bands"]["candidate"]["H"]["edt10_ms"] == pytest.approx(58.8, abs=0.1)
    assert blob["levels"]["ablation"]["common_scale_db"] == pytest.approx(-35.38, abs=0.01)


@pytest.mark.skipif(not ABLATION.exists(), reason="ablation record not present")
def test_the_ablation_refutes_the_equal_vca_drive_assumption():
    """The render's verdict, bound to the record rather than to the prose: with
    every resolved factor applied and the three VCA drives held equal, the band
    split lands FURTHER from the 808 than the shipped-kit rule it replaced."""
    blob = json.loads(ABLATION.read_text())
    ref = blob["bands"]["fischer_CY5025"]["H_minus_L_db"]
    ours = blob["bands"]["candidate"]["H_minus_L_db"]
    shipped = blob["bands"]["shipped"]["H_minus_L_db"]
    assert abs(ours - ref) > abs(shipped - ref) + 10.0, (ours, shipped, ref)
    assert all(blob["preservation"].values())


# ---- controls that must fail ---------------------------------------------


EXPECTED = {
    #  defect                 the properties it MUST move
    "SWAP_PEAKS":            {"chain-normalisation"},
    "NO_TONE_TERM":          {"tone-bound", "centre-bound-tighter", "refusal-live"},
    "TONE_AT_7100_FOR_ALL":  {"centre-bound-tighter"},
    "SHIPPED_RULE_IS_FLAT":  {"rule-bind"},
    "PRECOND_ALWAYS_OK":     {"refusal-live"},
}


@pytest.mark.parametrize("defect", sorted(EXPECTED))
def test_each_control_moves_exactly_the_properties_it_should(defect, figs):
    fig9, corner = figs
    got = bb.properties(fig9, corner, defect=defect)
    moved = {p for p, (ok, _) in got.items() if not ok}
    assert moved == EXPECTED[defect], (defect, moved, EXPECTED[defect])


def test_a_gain_common_to_all_three_bands_is_blind_everywhere(figs):
    """A balance is a ratio. A tool that moved on a common gain would be
    reporting a level in the place a ratio belongs."""
    fig9, corner = figs
    got = bb.properties(fig9, corner, defect="UNIFORM_6DB_ALL_BANDS")
    assert all(ok for ok, _ in got.values()), got


def test_the_clean_gate_passes_and_every_control_is_caught(figs):
    fig9, corner = figs
    status, lines = bb.check(fig9, corner)
    assert status == exit_contract.PASS, "\n".join(lines)
    assert any("5/5 controls" in ln for ln in lines), "\n".join(lines)
    assert any("1/1 blind-by-construction" in ln for ln in lines), "\n".join(lines)


# ---- #1207: a zero denominator in the committed record is refused --------

@pytest.mark.parametrize("key", ["shipped_abs", "unit_abs", "amp", "env_gain"])
def test_a_zero_level_in_the_committed_record_refuses(tmp_path, key):
    """Every factor read from the committed level record must be positive."""
    blob = json.loads(bb.CANDIDATE3_ARTIFACT.read_text())
    bb.shipped_rule_levels()                                   # control: real input passes
    blob["levels"]["per_band"]["low"][key] = 0.0
    p = tmp_path / "zero.json"
    p.write_text(json.dumps(blob))
    with pytest.raises(bb.Refused, match="positive"):
        bb.shipped_rule_levels(p)


@pytest.fixture
def low_level_record(monkeypatch):
    """Replace just candidate3.json's bytes at the CLI's normal input path."""
    artifact = bb.CANDIDATE3_ARTIFACT
    blob = json.loads(artifact.read_text())
    read_text = pathlib.Path.read_text

    def read(path, *args, **kwargs):
        if path == artifact:
            return json.dumps(blob)
        return read_text(path, *args, **kwargs)

    monkeypatch.setattr(pathlib.Path, "read_text", read)
    return blob["levels"]["per_band"]["low"]


@pytest.mark.parametrize("mode", ["--report", "--json"])
def test_cli_refuses_a_zero_unit_energy(mode, low_level_record, tmp_path, capsys):
    low_level_record["unit_abs"] = 0.0
    dest = tmp_path / "report.json"
    args = [mode, str(dest)] if mode == "--json" else [mode]
    assert bb.main(args) == 2
    diagnostic = capsys.readouterr().out
    assert diagnostic.startswith("REFUSED:") and "['low'].unit_abs" in diagnostic
    assert not dest.exists()


@pytest.mark.parametrize("registers", [{}, {"amp": 1e308, "env_gain": 2.0}])
def test_rule_bind_rejects_extreme_finite_factors(registers, low_level_record, capsys):
    """The second record previously produced inf/inf and a false 0 dB PASS."""
    low_level_record.update(unit_abs=1e-320, **registers)
    # Decimal can form the linear products and quotients that overflow floats.
    lv = {k: Decimal.from_float(v) for k, v in low_level_record.items()}
    gain = lv["amp"] * lv["env_gain"]
    target = Decimal.from_float(bb.UNIT_AMP) * (lv["shipped_abs"] / lv["unit_abs"]).sqrt()
    expected_error = abs(20 * (gain / target).log10())
    assert bb.main(["--check"]) == 1
    out = capsys.readouterr().out
    failure = next(line for line in out.splitlines() if "FAIL  rule-bind" in line)
    assert f"{expected_error:.5f} dB (low," in failure
    assert "gate: FAIL" in out


def test_report_prints_finite_balance_for_a_subnormal_reference(low_level_record, capsys):
    low_level_record["shipped_abs"] = 1e-320
    decay = bb.shipped_rule_levels()["decay"]["shipped_abs"]
    expected = 10 * (Decimal.from_float(decay) / Decimal.from_float(1e-320)).log10()
    assert bb.main(["--report"]) == 0
    table = capsys.readouterr().out.split("Balance relative to the low band:")[1]
    row = next(line for line in table.splitlines() if line.strip().startswith("decay "))
    assert row.split()[-2] == f"{expected:+.2f}"


# ---- #1870: a NON-FINITE value in either record used to pass the gate -----
#
# `schematic_tone_term` compared `abs(entry["hz"] - centre) > 1e-6`, which a
# NaN passes, and returned `db` / `lo_db` / `hi_db` / `bound_db` with no
# finiteness assertion; `tone-bound` and `figure_route_gains` asked
# `width_db > BALANCE_BOUND_DB`, False for a NaN; `vca_drive_record` cached
# whatever it read. Measured through `properties()` on `origin/main` @
# `a92ba38b`, one field of the committed record made non-finite: of the 63 rows
# below, 47 passed EVERY property, 10 went red without refusing, and 6 (`hz` at
# +-inf) were refused by the frequency guard without naming the field.

NAN, POS_INF, NEG_INF = float("nan"), float("inf"), float("-inf")
NON_FINITE = (("nan", NAN), ("pos-inf", POS_INF), ("neg-inf", NEG_INF))

#: Every scalar the term reads off one `at_hz` entry. `residual_db` and
#: `alpha_db` are RETURNED but read by no property today; `hz` is compared but
#: not returned.
SCHEMATIC_TERM_FIELDS = ("hz", "db", "lo_db", "hi_db", "bound_db",
                         "residual_db", "alpha_db")


def _schematic_record(tmp_path, band, field, value):
    """The committed record with ONE field of `band`'s centre entry replaced,
    written the way a Python writer emits a non-finite float: a JSON `NaN` /
    `Infinity` token."""
    blob = json.loads(bb.SCHEMATIC_ARTIFACT.read_text())
    blob["bands"][band]["at_hz"][f"{bb.CENTRE_HZ[band]:.1f}"][field] = value
    p = tmp_path / "sn-p13-vr4.json"
    p.write_text(json.dumps(blob))
    return p


@pytest.fixture
def schematic_record_bytes(monkeypatch):
    """Replace just `sn-p13-vr4.json`'s BYTES at the gate's normal input path.

    `preconditions()` reports each path relative to the repo root, so a
    substitute at a /tmp path raises `ValueError` there instead of measuring
    anything; and `schematic_record` caches by path, so that cache is reset
    for the test. `install(band, field, value)` sets one field of the band's
    centre entry; `field=None` installs the unmodified record (the control
    row)."""
    artifact = bb.SCHEMATIC_ARTIFACT
    blob = json.loads(pathlib.Path.read_text(artifact))
    installed = {"text": None}
    read_text = pathlib.Path.read_text

    def read(path, *args, **kwargs):
        return installed["text"] if path == artifact else read_text(path, *args, **kwargs)

    monkeypatch.setattr(pathlib.Path, "read_text", read)
    monkeypatch.setattr(bb, "_SCHEMATIC_CACHE", {})

    def install(band, field, value):
        mod = copy.deepcopy(blob)
        if field is not None:
            mod["bands"][band]["at_hz"][f"{bb.CENTRE_HZ[band]:.1f}"][field] = value
        installed["text"] = json.dumps(mod)
    return install


@pytest.mark.parametrize("value", [v for _, v in NON_FINITE], ids=[n for n, _ in NON_FINITE])
@pytest.mark.parametrize("field", SCHEMATIC_TERM_FIELDS)
@pytest.mark.parametrize("band", bb.BANDS)
def test_schematic_tone_term_refuses_a_non_finite_field_naming_band_and_field(
        tmp_path, monkeypatch, band, field, value):
    """Rule 8's inputs, each of which defeats a narrower guard: +-inf as well
    as NaN (`isnan` is blind to them); every band; and `residual_db` /
    `alpha_db`, which no property reads today (a guard over only the fields a
    property reads lets those out). Refused on a SECOND call as well: the
    record is cached as read, so a guard that ran only on the first read would
    let the cached value through."""
    monkeypatch.setattr(bb, "_SCHEMATIC_CACHE", {})
    p = _schematic_record(tmp_path, band, field, value)
    for call in range(2):
        with pytest.raises(bb.Refused) as e:
            bb.schematic_tone_term(band, path=p)
        assert f"bands.{band}." in str(e.value), (call, str(e.value))
        assert f"{field} = " in str(e.value), (call, str(e.value))


@pytest.mark.parametrize("value", [v for _, v in NON_FINITE], ids=[n for n, _ in NON_FINITE])
@pytest.mark.parametrize("field", SCHEMATIC_TERM_FIELDS)
@pytest.mark.parametrize("band", bb.BANDS)
def test_the_gate_refuses_every_non_finite_field_of_the_schematic_record(
        figs, schematic_record_bytes, band, field, value):
    """The issue's table row by row, through the gate that ships: one field of
    the committed record made non-finite, then `properties()`."""
    schematic_record_bytes(band, field, value)
    fig9, corner = figs
    with pytest.raises(bb.Refused) as e:
        bb.properties(fig9, corner)
    assert f"bands.{band}." in str(e.value), str(e.value)
    assert f"{field} = " in str(e.value), str(e.value)


def test_the_unmodified_schematic_record_still_passes_in_the_same_harness(
        figs, schematic_record_bytes):
    """The control row. The substitute keeps the real path and resets the
    cache, so this proves the harness itself refuses nothing: the committed
    record passes every property THROUGH it, before and after the guards."""
    schematic_record_bytes("decay", None, None)
    fig9, corner = figs
    got = bb.properties(fig9, corner)
    assert all(ok for ok, _ in got.values()), got


VCA_WELL_FORMED = {"vca_term_db": {
    "chain_db": {"low": 0.0, "decay": 3.52, "short": 4.97},
    "bound_db": {"low": 0.0, "decay": 7.26, "short": 8.72},
}}


@pytest.mark.parametrize("value", [v for _, v in NON_FINITE], ids=[n for n, _ in NON_FINITE])
@pytest.mark.parametrize("band", bb.BANDS)
@pytest.mark.parametrize("section", ["chain_db", "bound_db"])
def test_vca_drive_record_refuses_a_non_finite_term_naming_band_and_field(
        tmp_path, section, band, value):
    """`chain_db` is the field no property reads today -- it is not folded
    into `balance_gains` (#432) -- so a guard over only what is read would
    have skipped the issue's own `chain_db.low = NaN` case. Refused before the
    cache is written, and on a second call."""
    blob = copy.deepcopy(VCA_WELL_FORMED)
    blob["vca_term_db"][section][band] = value
    p = tmp_path / "vca-drive.json"
    p.write_text(json.dumps(blob))
    for call in range(2):
        with pytest.raises(bb.Refused) as e:
            bb.vca_drive_record(p)
        assert f"{section}.{band} = " in str(e.value), (call, str(e.value))
        assert str(p) not in bb._VCA_CACHE, "a refused record was cached"


def test_the_committed_vca_drive_measurement_still_reads():
    """The control row for `vca-drive.json`. `VCA_ARTIFACT` is deliberately
    absent (#432), so the committed record is the measured one at its sibling
    path; it must still be accepted, with its own numbers."""
    p = bb.SCORECARD / "vca-drive" / "vca-drive.json"
    assert p.exists(), p
    rec = bb.vca_drive_record(p)
    assert rec["chain_db"]["decay"] == pytest.approx(3.522, abs=1e-3)
    assert rec["chain_db"]["short"] == pytest.approx(4.973, abs=1e-3)
    assert rec["bound_db"]["short"] == pytest.approx(8.715, abs=1e-3)


def test_a_non_finite_vca_drive_record_does_not_satisfy_the_precondition(monkeypatch):
    """The issue left this unrun. `balance_gains` reads this table, so a
    record the reader refuses must count as ABSENT. A well-formed file at the
    same kind of path is the control that the table CAN report PRESENT."""
    good = bb.VCA_ARTIFACT.parent / "_test_1870_vca-drive.json"
    bad = bb.VCA_ARTIFACT.parent / "_test_1870_nan_vca-drive.json"
    blob = copy.deepcopy(VCA_WELL_FORMED)
    blob["vca_term_db"]["chain_db"]["low"] = NAN
    good.write_text(json.dumps(VCA_WELL_FORMED))
    bad.write_text(json.dumps(blob))
    try:
        monkeypatch.setattr(bb, "VCA_ARTIFACT", good)
        present = {p["name"]: p["present"] for p in bb.preconditions()}
        assert present["vca-drive"] is True
        monkeypatch.setattr(bb, "VCA_ARTIFACT", bad)
        present = {p["name"]: p["present"] for p in bb.preconditions()}
        assert present["vca-drive"] is False
    finally:
        good.unlink(missing_ok=True)
        bad.unlink(missing_ok=True)


def _figure_term_with_non_finite_bound(monkeypatch, bands):
    """The FIGURE route's term with a non-finite bound for `bands`: the source
    the record guards cannot see, because these numbers come from
    `werner_fig9.extrapolation_bound` and not from either JSON record."""
    real = bb.figure_tone_term

    def poisoned(band, fig9, *, at_hz=None, defect=None):
        term = real(band, fig9, at_hz=at_hz, defect=defect)
        if band in bands and at_hz is None:
            term["lo_db"] = term["hi_db"] = NAN
        return term

    monkeypatch.setattr(bb, "figure_tone_term", poisoned)


def test_tone_bound_does_not_pass_on_a_non_finite_width_from_another_source(figs, monkeypatch):
    """Fixing only the record readers leaves this. `w > BOUND` is False for a
    NaN, so the decay band's non-finite FIGURE width counted as inside the
    bound and the property passed on it."""
    _figure_term_with_non_finite_bound(monkeypatch, ("decay",))
    fig9, corner = figs
    fig = bb.relative_db(fig9, corner, route=bb.ROUTE_FIGURE)
    assert math.isnan(fig["decay"]["width_db"]), fig
    ok, detail = bb.properties(fig9, corner)["tone-bound"]
    assert ok is False, detail
    assert "figure decay" in detail, detail


def test_the_figure_route_refuses_to_apply_a_balance_bounded_by_a_non_finite_width(
        figs, monkeypatch):
    """`figure_route_gains` asked the same `w > BOUND`. With every figure width
    non-finite (the low band is the reference, so poisoning it poisons all
    three ratios) nothing was wider than the bound, and a balance known only
    to +-nan dB was RETURNED as applicable."""
    _figure_term_with_non_finite_bound(monkeypatch, ("low",))
    fig9, corner = figs
    fig = bb.relative_db(fig9, corner, route=bb.ROUTE_FIGURE)
    assert all(math.isnan(v["width_db"]) for v in fig.values()), fig
    with pytest.raises(bb.Refused) as e:
        bb.figure_route_gains(fig9, corner)
    assert "non-finite" in str(e.value), str(e.value)


@pytest.mark.parametrize("mode", ["--check", "--json"])
def test_cli_refuses_a_non_finite_schematic_record(
        mode, schematic_record_bytes, tmp_path, capsys):
    """What a CI step runs: exit 2 with `REFUSED:` naming the band and the
    field, and no evidence record written."""
    schematic_record_bytes("decay", "db", NAN)
    dest = tmp_path / "evidence.json"
    args = [mode, str(dest)] if mode == "--json" else [mode]
    assert bb.main(args) == 2
    out = capsys.readouterr().out
    assert out.startswith("REFUSED:") and "bands.decay." in out and "db = nan" in out, out
    assert not dest.exists()


# ---- #1852: a rule-bind refusal is REFUSED, never FAIL ----------------------
#
# Measured on the unmodified base, main @ 528a228b, red-first: with
# `shipped_rule_levels` planted to refuse, `--check` printed
# `FAIL rule-bind  REFUSED: <reason>` under `gate: FAIL` and exited 1, while
# `--report` and `--json` on the same input printed `REFUSED: <reason>` and
# exited 2. Nothing had been measured -- the registers could not be READ --
# and the reader was told they disagreed with the energies.


PLANTED = "planted: candidate3.json is unreadable"
LABEL = {exit_contract.PASS: "PASS", exit_contract.FAIL: "FAIL",
         exit_contract.REFUSED: "REFUSED"}


def _refusing_rule_bind(monkeypatch, *, once=False):
    """Make the rule-bind read REFUSE: `shipped_rule_levels` raises with
    `PLANTED`. With `once` it answers from its second call on, which is the
    only way a WRITTEN record comes to carry a refused gate: `record()` reads
    the gate before its own tables, and a really unreadable record refuses
    those too, so no file is written at all (the `--json` case of
    `test_cli_refuses_a_zero_unit_energy`)."""
    real = bb.shipped_rule_levels
    calls = []

    def plant(*args, **kwargs):
        calls.append(1)
        if once and len(calls) > 1:
            return real(*args, **kwargs)
        raise bb.Refused(PLANTED)

    monkeypatch.setattr(bb, "shipped_rule_levels", plant)


def _swap_peaks_on_the_clean_path(monkeypatch):
    """A MEASURED failure in a row other than rule-bind: every `properties()`
    call runs under the existing SWAP_PEAKS control, which `EXPECTED` pins to
    `chain-normalisation` alone. `main()` never passes `defect=`, so the
    control is applied by wrapping the call rather than the keyword."""
    real = bb.properties
    monkeypatch.setattr(bb, "properties", lambda fig9, corner, *, defect=None:
                        real(fig9, corner, defect="SWAP_PEAKS"))


def _row(out, name):
    """The gate's one `<PASS|FAIL|REFUSED>  <name>  ...` row, unindented."""
    hits = [ln for ln in out.splitlines() if ln.split()
            and ln.split()[0] in LABEL.values() and ln.split()[1:2] == [name]]
    assert len(hits) == 1, f"expected one {name!r} row in:\n{out}"
    return hits[0].strip()


def test_a_rule_bind_refusal_is_printed_refused_and_exits_with_the_refusal_status(
        capsys, monkeypatch, figs):
    """The issue's reproduction. The row carries the reader's own reason, the
    other four properties still report, the gate says REFUSED, and the exit
    status is this tool's declared refusal status -- not FAIL's 1."""
    _refusing_rule_bind(monkeypatch)
    status, lines = bb.check(*figs)
    assert status == exit_contract.REFUSED, "\n".join(lines)
    assert bb.main(["--check"]) == exit_contract.REFUSED
    out = capsys.readouterr().out
    row = _row(out, "rule-bind")
    assert row.startswith("REFUSED  rule-bind"), row
    assert PLANTED in row, row
    for name in ("chain-normalisation", "tone-bound", "centre-bound-tighter", "refusal-live"):
        assert _row(out, name).startswith("PASS  "), out
    assert "gate: REFUSED" in out and "gate: FAIL" not in out, out
    # The controls did not run, and are not reported as if they had.
    assert "the clean run does not pass; the controls below mean nothing" in out, out
    assert "MOVED" not in out and "controls turned" not in out, out


@pytest.mark.parametrize("mode", ["--check", "--json"])
@pytest.mark.parametrize("refuse, swap_peaks, expected", [
    (False, False, exit_contract.PASS),
    (False, True, exit_contract.FAIL),
    (True, False, exit_contract.REFUSED),
    (True, True, exit_contract.FAIL)],
    ids=["clean", "measured-failure", "refusal", "failure-over-refusal"])
def test_the_gate_answers_fail_over_refused_over_pass(
        capsys, tmp_path, monkeypatch, mode, refuse, swap_peaks, expected):
    """FAIL outranks REFUSED and REFUSED is not PASS, through both `--check`
    and `--json`, whose `gate` block carries the outcome instead of a bare
    `pass: false` that a measured failure would print identically."""
    if refuse:
        _refusing_rule_bind(monkeypatch, once=True)
    if swap_peaks:
        _swap_peaks_on_the_clean_path(monkeypatch)
    dest = tmp_path / "record.json"
    rc = bb.main([mode, str(dest)] if mode == "--json" else [mode])
    assert rc == expected, capsys.readouterr().out
    if mode == "--json":
        gate = json.loads(dest.read_text())["gate"]
        assert (gate["status"], gate["outcome"], gate["pass"]) == (
            expected, LABEL[expected], expected == exit_contract.PASS), gate
