"""The injections that settled #2014's 61 UNDETERMINED `max()` / `min()` sites (#2086).

Every entry `tools/nan_guard_audit.py::AGGREGATE_VERDICTS` carried as UNDETERMINED
named an injection: "a NaN in <the producer's output> and <the property> read
beside it". These tests perform each one, against a finite baseline, and pin
what the property reads. 58 sites are REACHABLE from their producer's output
-- the NaN is dropped (or, in first position, returned) and the property
passes, or reads `nan`, on a population with a hole in it -- and 3 are
UNREACHABLE, a guard reporting the NaN before or beside the call.

WHAT THIS DOES NOT SHOW, stated rather than left to be found: the NaN is
PLACED at the producer's return. Whether any producer can emit one is a
question about that producer, and is #2086's follow-up's; a green test here
says the site is NaN-blind, never that a NaN arrives in production.

A NaN is injected in a non-first position unless the test says otherwise:
that is the direction `max()` / `min()` hides, and first position is #1929's
shape one comparison later.
"""

from __future__ import annotations

import copy
import io
import contextlib
import json
import math
import pathlib
import sys
import types

import numpy as np
import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

NAN = float("nan")
quiet = lambda: contextlib.redirect_stdout(io.StringIO())  # noqa: E731


def _nan_at(seq, i, key=None):
    """A copy of `seq` with element `i` set to NaN -- a dict is indexed by its
    `i`-th key in iteration order; in a dict of dicts, `key` names the leaf."""
    seq = copy.deepcopy(seq)
    k = i if i in seq else (list(seq)[i] if isinstance(seq, dict) else i)
    if key is None:
        seq[k] = NAN
    else:
        seq[k][key] = NAN
    return seq


# ---------------------------------------------------------------------------
# in-process producers: the property read beside the injection
# ---------------------------------------------------------------------------
def test_a_nan_level_in_one_window_narrows_or_nans_the_phase_cycle_range():
    """analyse_m1a_phase_cycle.summarise: `max(binned)` / `min(binned)`. `_pmean` hands a
    NaN level on, so the bin reads nan; not first, it is dropped and `range_db` is
    the range of the OTHER bins while `dark_db` reads nan and `darkest_bin_deg`
    names the nan bin; first, `range_db` is nan."""
    import analyse_m1a_phase_cycle as apc
    windows = [{"psi_deg": apc.bin_centre(i), "levels_dbfs": [-40.0 - k for k in range(apc.KMAX)]}
               for i in range(apc.NBINS) for _ in range(3)]
    base = apc.summarise(windows)["partials"]["h1"]
    assert base["range_db"] == 0.0 and math.isfinite(base["dark_db"])
    w = copy.deepcopy(windows)
    w[3 + 1]["levels_dbfs"][0] = NAN                       # bin 1, second of eighteen
    got = apc.summarise(w)["partials"]["h1"]
    assert math.isnan(got["binned_dbfs"][1])
    assert got["range_db"] == 0.0 and math.isnan(got["dark_db"])   # the nan bin is gone from both
    assert got["darkest_bin_deg"] == apc.bin_centre(1)            # and argmin lands on it anyway
    w[1]["levels_dbfs"][0] = NAN                            # bin 0, first
    assert math.isnan(apc.summarise(w)["partials"]["h1"]["range_db"])


def test_a_nan_at_one_tone_code_passes_the_superposition_check():
    """cymbal_tone_render.superposition_check: `max(abs(v) for v in err.values())`. A
    NaN in the render's anchored H - L at one TONE code is dropped and `worst_db`
    reads 0.0 with `ok: True`; the same NaN from `predict_anchored` reads the same."""
    import cymbal_tone_render as ctr
    shares = {b: {"H": -20.0, "L": -10.0} for b in ("low", "decay", "short")}
    pred = ctr.predict_anchored(shares)
    assert ctr.superposition_check(shares, pred)["worst_db"] == 0.0
    got = ctr.superposition_check(shares, _nan_at(pred, 1))
    assert math.isnan(got["error_db"][ctr.CODES[1]]) and got["worst_db"] == 0.0 and got["ok"]
    assert not ctr.superposition_check(shares, _nan_at(pred, 0))["ok"]    # first: returned, loud


def test_a_nan_in_one_band_or_tone_is_dropped_by_every_nodal_property(monkeypatch):
    """cymbal_tone_nodal.properties: fourteen sites, one per producer's output.
    Each injection is placed at the producer's return and the property read
    beside it; every one passes on the remaining values."""
    import cymbal_tone_nodal as ctn
    cfg = ctn.config()
    base = ctn.properties(cfg)
    assert all(v["ok"] for k, v in base.items() if isinstance(v, dict) and "ok" in v)
    real = {n: getattr(ctn, n) for n in ("rev3_realisation", "chosen", "shape_error_db", "tone_gain_db")}

    def _r3(b, c, first=False):                        # property 3: min over the five TONE positions
        r = copy.deepcopy(real["rev3_realisation"](b, c))
        if "per_tone_nodal_db_raw" in r:
            v = r["per_tone_nodal_db_raw"]
            v[list(v)[0 if first else 1]] = NAN
        return r
    monkeypatch.setattr(ctn, "rev3_realisation", lambda b, c: _r3(b, c))
    got = ctn.properties(cfg)["rev3-low-out-of-bound"]
    assert got["value_db"] == base["rev3-low-out-of-bound"]["value_db"] and got["ok"]
    monkeypatch.setattr(ctn, "rev3_realisation", lambda b, c: _r3(b, c, first=True))
    assert not ctn.properties(cfg)["rev3-low-out-of-bound"]["ok"]
    monkeypatch.undo()

    # property 4: max over the bands' worst_db -- the NaN band is out of "every band"
    def ch_worst(c, i=1):
        ch = copy.deepcopy(real["chosen"](c))
        b = list(ch)[i]
        ch[b]["worst_db"] = NAN
        return ch
    monkeypatch.setattr(ctn, "chosen", ch_worst)
    got = ctn.properties(cfg)
    assert got["chosen-in-bound"]["ok"] and got["chosen-in-bound"]["value_db"] == base["chosen-in-bound"]["value_db"]
    # property 5: a NaN pole's distance is dropped by the running worst
    def ch_pole(c):
        ch = copy.deepcopy(real["chosen"](c))
        ch[list(ch)[0]]["poles"] = [NAN] + list(ch[list(ch)[0]]["poles"])
        return ch
    monkeypatch.setattr(ctn, "chosen", ch_pole)
    assert ctn.properties(cfg)["poles-from-network"]["ok"]
    # property 6: a NaN per-TONE dB leaves fixed_db as the max over the other tones
    def ch_pt(c):
        ch = copy.deepcopy(real["chosen"](c))
        b = list(ch)[1]
        v = ch[b]["per_tone_db"]
        v[list(v)[1]] = NAN
        return ch
    monkeypatch.setattr(ctn, "chosen", ch_pt)
    got = ctn.properties(cfg)["one-register-set"]
    assert got["ok"] and got["value_db"] == base["one-register-set"]["value_db"]
    # property 6: a NaN tracking error on the second call is dropped the same way
    calls = {"n": 0}
    def se_nan(*a, **k):
        calls["n"] += 1
        return NAN if calls["n"] == 2 else real["shape_error_db"](*a, **k)
    monkeypatch.setattr(ctn, "chosen", real["chosen"])
    monkeypatch.setattr(ctn, "shape_error_db", se_nan)
    got = ctn.properties(cfg)["one-register-set"]
    assert got["ok"] and math.isclose(got["per_band"]["low"]["tracking_db"], base["one-register-set"]["per_band"]["low"]["tracking_db"])
    monkeypatch.setattr(ctn, "shape_error_db", real["shape_error_db"])
    # property 6: a NaN in the FIRST fixed_db is dropped by `max(gain, ...)` from 0.0
    def ch_pt0(c):
        ch = copy.deepcopy(real["chosen"](c))
        b = list(ch)[0]
        v = ch[b]["per_tone_db"]
        v[list(v)[0]] = NAN
        return ch
    monkeypatch.setattr(ctn, "chosen", ch_pt0)
    got = ctn.properties(cfg)["one-register-set"]
    assert got["ok"] and got["value_db"] == 0.0 and math.isnan(got["per_band"]["low"]["fixed_db"])
    # property 8: a NaN gain at one TONE code narrows the span; first, the span reads nan
    def tg(c, idx=1, band="decay"):
        g = copy.deepcopy(real["tone_gain_db"](c))
        g[list(g)[idx]][band] = NAN
        return g
    monkeypatch.setattr(ctn, "chosen", real["chosen"])
    monkeypatch.setattr(ctn, "tone_gain_db", lambda c: tg(c))
    got = ctn.properties(cfg)["tone-load-bearing"]
    assert got["ok"] and got["spans_db"] == base["tone-load-bearing"]["spans_db"]
    monkeypatch.setattr(ctn, "tone_gain_db", lambda c: tg(c, 0, "short"))
    got = ctn.properties(cfg)["tone-load-bearing"]
    assert math.isnan(got["spans_db"]["short"]) and got["ok"]
    assert got["value_db"] == pytest.approx(8.278)      # 51.1 dB read as the low band's span


def test_a_nan_network_pole_is_reported_or_raises_before_the_properties_ship(monkeypatch):
    """cymbal_tone_nodal.properties: `max(network_poles(...))` at the three `top_pole_hz`
    / `rotation_hz` sites. Reported, not judged. When `chosen()` answers, the same
    pole reaches `real_pole_regs` through `_tracked` and `int(round(nan))` raises
    before `properties` returns; when `chosen()` refuses, the dict ships with the
    NaN dropped out of the reported maximum."""
    import cymbal_tone_nodal as ctn
    cfg = ctn.config()
    real_np, real_ch = ctn.network_poles, ctn.chosen

    def np_nan(a):
        p = list(real_np(a))
        p[1] = NAN
        return tuple(p)
    monkeypatch.setattr(ctn, "network_poles", np_nan)
    with pytest.raises(ValueError, match="NaN to integer"):
        ctn.properties(cfg)
    def refuse(c):
        raise ctn.Refused("forced")
    monkeypatch.setattr(ctn, "chosen", refuse)
    got = ctn.properties(cfg)["one-register-set"]
    assert got["ok"] is False and all(math.isfinite(v) for v in got["top_pole_hz"]["rotation_hz"])


def test_a_nan_from_the_vca_drive_producers_is_dropped_by_properties_1_2_3_7_and_11(monkeypatch):
    """cymbal_vca_drive.properties and .envelope_properties: seven sites. Each producer
    is wrapped to return a NaN in one position; each property passes on the rest,
    and property 7's margin is OVERSTATED (31.1 -> 34.8 dB)."""
    import cymbal_vca_drive as cvd
    cfg, targets = cvd.config(), cvd.balance_targets()
    base = cvd.properties(cfg, targets)
    assert all(base[k]["ok"] for k in ("bp-peak-matches-figure4", "bp-f0-matches-reference",
                                       "bp-q-matches-reference", "vca-term-far-below-the-gap"))
    real_bp, real_f0q, real_term, real_ep = (cvd.bandpass_peak, cvd.bandpass_f0_q,
                                              cvd.vca_term_db, cvd.envelope_peaks)
    for which in ("low", "high"):                     # first AND second: `worst` starts at 0.0
        monkeypatch.setattr(cvd, "bandpass_peak",
                            lambda w, c, which=which: (real_bp(w, c)[0], NAN if w == which else real_bp(w, c)[1]))
        got = cvd.properties(cfg, targets)["bp-peak-matches-figure4"]
        assert got["ok"] and got["value_db"] == pytest.approx(base["bp-peak-matches-figure4"]["per_band"]
                                                              ["high" if which == "low" else "low"]["delta_db"], abs=1e-3)
        monkeypatch.setattr(cvd, "bandpass_f0_q",
                            lambda w, c, which=which: (NAN, NAN) if w == which else real_f0q(w, c))
        got = cvd.properties(cfg, targets)
        assert got["bp-f0-matches-reference"]["ok"] and got["bp-q-matches-reference"]["ok"]
    monkeypatch.setattr(cvd, "bandpass_peak", real_bp)
    monkeypatch.setattr(cvd, "bandpass_f0_q", real_f0q)
    for field, expect in (("chain_db", False), ("bound_db", True)):
        def term(c, field=field):
            t = copy.deepcopy(real_term(c))
            t[field]["short"] = NAN
            return t
        monkeypatch.setattr(cvd, "vca_term_db", term)
        got = cvd.properties(cfg, targets)["vca-term-far-below-the-gap"]
        assert got["ok"] is expect
        if expect:
            assert got["margin_db"] > base["vca-term-far-below-the-gap"]["margin_db"]
    monkeypatch.setattr(cvd, "vca_term_db", real_term)
    duties = list(cvd.ENV_DUTY)
    for i in (1,):
        def ep(c, duty, *a, **k):
            pk = copy.deepcopy(real_ep(c, duty, *a, **k))
            if duty == duties[i]:
                pk["short"]["collector_peak_db_re_low"] = NAN
                pk["decay"]["collector_peak_db_re_low"] = NAN
            return pk
        monkeypatch.setattr(cvd, "envelope_peaks", ep)
        got = cvd.envelope_properties(cfg)
        assert got["env-collector-peaks-are-not-equal"]["ok"]
        assert got["env-decay-band-ceiling-below-the-low-band"]["ok"]
        assert got["env-collector-ceiling-still-below-the-gap"]["ok"]
    monkeypatch.setattr(cvd, "envelope_peaks", real_ep)


def test_a_nan_alias_or_pitch_in_one_event_is_dropped_from_the_lead_drive_summary():
    """lead_drive_337.summarise: `max(e["alias"])` / `max(abs(e["pitch"]))`. The
    harmonic cells are asserted finite (L49); these two are not, and a NaN in
    any event but the first leaves the summary's numbers unchanged."""
    import lead_drive_337 as ld
    events = [{"errors": {1: -20.0, 2: -30.0}, "gain_model": -6.0, "alias": -45.0, "pitch": 3.0}
              for _ in range(5)]
    base = ld.summarise(events)
    e = copy.deepcopy(events)
    e[1]["alias"], e[1]["pitch"] = NAN, NAN
    got = ld.summarise(e)
    assert got == base                                   # both NaNs gone, nothing says so
    e[0]["alias"] = NAN
    assert math.isnan(ld.summarise(e)["alias_max"])      # first: returned


def test_a_nan_fit_in_one_known_attack_case_leaves_the_known_signal_gate_green():
    """measure_mono_m1a_reference.qualify_attack_basis: `max(abs(error_ms))`, the 40 ms
    window's `min(...)`, the 5 ms lead's `max(lead_errors)`, and `min(explained_ratio)`.
    One case's fit returns NaN: `max_known_error` is unchanged at 0.5 ms and the
    suite passes without that case; both must-stay-red controls stay red on the
    other rows; `min_explained_ratio` reports nan when the NaN is first."""
    import measure_mono_m1a_reference as mmr
    base = mmr.qualify_attack_basis()
    assert base["max_known_error_ms"] < 1.0 and base["window_control"]["min_error_ms"] > 5.0
    real_af, real_et = mmr.attack_fit, mmr.ref.envelope_timing

    def af_nan(audio, sr, hz, on, off, _n={"i": 0}):
        r = dict(real_af(audio, sr, hz, on, off))
        _n["i"] += 1
        if _n["i"] == 2:
            r["attack_10_90_ms"] = NAN
        return r
    mmr.attack_fit = af_nan
    try:
        got = mmr.qualify_attack_basis()
        assert math.isnan(got["observations"][1]["error_ms"])
        assert got["max_known_error_ms"] == base["max_known_error_ms"] and got["valid"]
    finally:
        mmr.attack_fit = real_af

    def af_ratio(audio, sr, hz, on, off, _n={"i": 0}):
        r = dict(real_af(audio, sr, hz, on, off))
        _n["i"] += 1
        if _n["i"] == 1:
            r["explained_ratio"] = NAN
        return r
    mmr.attack_fit = af_ratio
    try:
        assert math.isnan(mmr.qualify_attack_basis()["min_explained_ratio"])
    finally:
        mmr.attack_fit = real_af

    def et_nan(env, sr, on, off, _n={"i": 0}):
        r = dict(real_et(env, sr, on, off))
        _n["i"] += 1
        if _n["i"] in (2, 2 + 8 + 1):                   # a 40 ms window row, then a 5 ms lead row
            r["attack_10_90_ms"], r["valid"] = NAN, True
        return r
    mmr.ref.envelope_timing = et_nan
    try:
        with quiet():
            got = mmr.qualify_attack_basis()
        assert got["window_control"]["min_error_ms"] == base["window_control"]["min_error_ms"]
        assert any(r["error_ms"] is not None and math.isnan(r["error_ms"]) for r in got["lead_window_observations"])
    finally:
        mmr.ref.envelope_timing = real_et


def test_a_nan_release_makes_the_envelope_basis_controls_pass_vacuously():
    """measure_mono_m1a_reference.qualify_envelope_basis and
    mono_m1a_score.qualify_envelope_basis: `max(abs(v - expected))`. The bass window's
    error must stay under 10 ms and the lead window's over it; a NaN release in
    the first event makes `max_error_ms` nan, `nan >= 10` and `nan <= 10` are both
    False, and neither refusal fires."""
    import measure_mono_m1a_reference as mmr
    import mono_m1a_score as m1
    for mod, owner in ((mmr, mmr.ref), (m1, m1.reference.ref)):
        real = owner.envelope_timing
        def et_nan(env, sr, on, off, _n={"i": 0}, real=real):
            r = dict(real(env, sr, on, off))
            _n["i"] += 1
            if _n["i"] == 1:
                r["release_t20_ms"] = NAN
            return r
        owner.envelope_timing = et_nan
        try:
            with quiet():
                got = mod.qualify_envelope_basis()
            assert math.isnan(got["lead_window"]["max_error_ms"])
        finally:
            owner.envelope_timing = real


def test_a_nan_amplitude_in_the_balance_trajectory_leaves_the_worst_error_understated(monkeypatch):
    """measure_partial_balance.cmd_validate: `max(worst, abs(got - truth))`. `worst`
    starts at 0.0, so a NaN balance at any time point is dropped and the printed
    worst error is the finite rows'."""
    import measure_partial_balance as mpb
    real = mpb.balance_traj
    def traj(x, sr, f_lo, f_hi, op):
        tl, a_l, th, a_h = real(x, sr, f_lo, f_hi, op)
        a_l = a_l.copy()
        a_l[len(a_l) // 2] = NAN
        return tl, a_l, th, a_h
    monkeypatch.setattr(mpb, "balance_traj", traj)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = mpb.cmd_validate()
    assert rc in (0, None)
    rows = [l for l in buf.getvalue().splitlines() if "worst balance error" in l]
    assert rows and all("-- OK" in l for l in rows)


def test_a_nan_metric_at_one_tone_is_left_out_of_the_repeatability_span(monkeypatch):
    """measure_repeatability.audit: `max(v) - min(v)` over the TONE settings. A NaN
    at one tone is dropped and the span is reported over the others, with the
    nan visible only in the `values` list beside it; first, the span reads nan."""
    import measure_repeatability as mr
    monkeypatch.setattr(mr, "travel_grids", lambda: {"A": {(d, t): f"{d}-{t}" for d in mr.DECAYS for t in mr.TONES}})
    monkeypatch.setattr(mr, "load", lambda p: (np.zeros(1000), 48000))
    monkeypatch.setattr(mr, "metrics", lambda: {"m": 0})
    monkeypatch.setattr(mr.rc, "prepare", lambda x, sr: x)
    monkeypatch.setattr(mr, "rank1_fraction", lambda sigs: (0.5, np.ones(3)))
    monkeypatch.setattr(mr, "spearman", lambda v: 0.0)
    n = {"i": 0, "at": 2}
    def measure_all(y, sr, plan):
        n["i"] += 1
        return {"m": NAN if (n["i"] - 1) % len(mr.TONES) == n["at"] - 1 else 1.0 + 0.1 * n["i"]}
    monkeypatch.setattr(mr, "measure_all", measure_all)
    with quiet():
        _is, ev = mr.audit(report=lambda *a, **k: None)
    m = ev["groups"][0]["metrics"]["m"]
    assert math.isnan(m["values"][1]) and m["span"] == pytest.approx(max(v for v in m["values"] if not math.isnan(v))
                                                                      - min(v for v in m["values"] if not math.isnan(v)))
    n["i"], n["at"] = 0, 1
    with quiet():
        _is, ev = mr.audit(report=lambda *a, **k: None)
    assert math.isnan(ev["groups"][0]["metrics"]["m"]["span"])


def test_a_nan_property_in_one_pulse_pair_is_left_out_of_every_tally(tmp_path):
    """mono_artifact_probe.summarize: the four `min(v)` / `max(v)` of `tally`. A NaN
    difference in the pair is dropped from the min, the max AND the
    improved / regressed counts; a NaN dropout depth is not counted as a new
    dropout. With one pair the min and max read nan."""
    import mono_artifact_probe as p
    saw = dict(waves=("saw",) * 3)
    rows = [p.measure_point("r1", 24, p.held_patch(**saw), inject=""),
            p.measure_point("pulse2x", 24, p.held_patch(**saw), inject="")]

    def run(rs):
        path = tmp_path / "s.json"
        path.write_text(json.dumps({"rows": rs}, default=float))
        return p.summarize([path])["confirmation"]["untouched"]
    base = run(copy.deepcopy(rows))
    assert base["points"] == 1 and base["d_unwanted_rel_db"]["max"] == 0.0
    r = copy.deepcopy(rows)
    r[1]["stages"]["output"]["unwanted_rel_db"] = NAN
    r[1]["stages"]["output"]["intended_dbfs"] = NAN
    r[1]["dropout_depth_db"] = NAN
    got = run(r)
    assert got["points"] == 1
    assert math.isnan(got["d_unwanted_rel_db"]["min"]) and math.isnan(got["d_unwanted_rel_db"]["max"])
    assert got["d_unwanted_rel_db"]["improved_gt_1db"] == 0 == got["d_unwanted_rel_db"]["regressed_gt_1db"]
    assert math.isnan(got["d_intended_db"]["min"]) and math.isnan(got["d_intended_db"]["max"])
    assert got["new_dropouts"] == 0


def test_a_nan_f0_or_partial_error_is_dropped_by_the_harmonic_summary(monkeypatch):
    """mono_m5a_score.harmonic_summary: `max(f0_model, f0_reference)` sets the Nyquist
    test, and `max(measured)` is `max_abs_error`. A NaN in the second f0 is
    dropped and every partial the first f0 allows is admitted; a NaN error in
    one partial leaves `max_abs_error` the largest of the others."""
    import mono_m5a_score as m5
    sig = {"h2": -20.0, "h3": -30.0, "h4": -40.0, "h5": -50.0, "h6": -60.0,
           **{f"floor{k}": -90.0 for k in range(2, 7)}}
    base = m5.harmonic_summary(sig, sig, 110.0, 110.0, 48000)
    assert base.max_abs_error == 0.0
    got = m5.harmonic_summary(sig, sig, 110.0, NAN, 48000)
    assert got.max_abs_error == 0.0 and set(got.errors) == set(base.errors)
    with pytest.raises(m5.Refused):
        m5.harmonic_summary(sig, sig, NAN, 110.0, 48000)     # first: returned, the test admits nothing
    real = m5._harmonic_error
    monkeypatch.setattr(m5, "_harmonic_error", lambda m_, r_, k: (NAN, "measured") if k == 3 else real(m_, r_, k))
    got = m5.harmonic_summary({**sig, "h3": -25.0}, sig, 110.0, 110.0, 48000)
    assert math.isnan(got.errors["h3"]) and got.max_abs_error == 0.0


def test_a_nan_stage_centroid_leaves_the_noise_attribution_prediction_holding():
    """noise_stage_attribution.prediction_check: `max(centroid, centroid)`. A NaN
    `gate_level` centroid is dropped, `nl_or_level` reads the other stage's, and
    `holds` is True with that stage's distance gone from the comparison."""
    import noise_stage_attribution as nsa
    res = {"sound": "MA", "stages": {"gate_nonlinearity": {"centroid": 120.0},
                                     "gate_level": {"centroid": 90.0}, "envelope": {"centroid": 40.0}}}
    assert nsa.prediction_check(res)["holds"]
    r = copy.deepcopy(res)
    r["stages"]["gate_level"]["centroid"] = NAN
    got = nsa.prediction_check(r)
    assert got["nl_or_level"] == 120.0 and got["holds"]
    r = copy.deepcopy(res)
    r["stages"]["envelope"]["centroid"] = NAN
    got = nsa.prediction_check(r)
    assert math.isnan(got["envelope"]) and not got["holds"]


def test_a_nan_pole_in_one_fold_leaves_the_coloration_probe_stable(monkeypatch):
    """pekonen_coloration_probe.verdict: `max(ps) - min(ps)` over the folds. A NaN
    fitted pole in any fold but the first is dropped and `C_stable` reads True on
    the spread of the others; first, the spread is nan and C fails."""
    import pekonen_coloration_probe as pk
    rows = [(n, k, f0, -30.0) for n in range(3) for k, f0 in enumerate((220.0, 440.0, 880.0))]
    monkeypatch.setattr(pk, "rms", lambda r, p=None: 10.0)
    monkeypatch.setattr(pk, "fit_pole", lambda r, grid=None: 1000.0)
    def lopo(nan_at=None):
        folds = [{"p": 1000.0 + i * 1e-4, "rms": 1.0} for i in range(5)]
        if nan_at is not None:
            folds[nan_at]["p"] = NAN
        return folds, 10.0, 5.0
    monkeypatch.setattr(pk, "lopo", lambda r: lopo())
    v = pk.verdict(rows)
    assert v["C_stable"] and v["A_gain"] and v["B_audible"]
    monkeypatch.setattr(pk, "lopo", lambda r: lopo(1))
    assert pk.verdict(rows)["C_stable"]
    monkeypatch.setattr(pk, "lopo", lambda r: lopo(0))
    assert not pk.verdict(rows)["C_stable"]


def test_a_nan_worst_ratio_keeps_its_candidate_from_being_named_best(monkeypatch, tmp_path):
    """perceptual_gate.crosscheck: `min(res, key=worst_ratio)`. The better of two
    candidates with a NaN `worst_ratio` is skipped and the other is named `best`."""
    import perceptual_gate as pg
    refs, other = tmp_path / "refs", tmp_path / "other"
    refs.mkdir()
    other.mkdir()
    for s in pg.SOUNDS16:
        (refs / pg.target_rel(s)).parent.mkdir(parents=True, exist_ok=True)
        (refs / pg.target_rel(s)).write_bytes(b"")
        for i in (1, 2):
            (other / f"x_{pg.FAMILY[s][0]}{i}.wav").write_bytes(b"")
    ratios = {}
    monkeypatch.setattr(pg, "load_wav", lambda path: (path.name, 48000))
    monkeypatch.setattr(pg, "Target", lambda *a, **k: types.SimpleNamespace(distance=lambda y, sr, name: name))
    monkeypatch.setattr(pg, "bar_for", lambda s, refs, T=None: {"bar": {}})
    monkeypatch.setattr(pg, "verdict", lambda d, bar: {"verdict": "PASS", "worst_ratio": ratios.get(d, 1.0), "failing": []})
    s0 = pg.SOUNDS16[0]
    def run():
        with quiet():
            return pg.crosscheck(refs, other)[s0]["best"]
    ratios.clear()
    ratios.update({f"x_{pg.FAMILY[s0][0]}1.wav": 1.0, f"x_{pg.FAMILY[s0][0]}2.wav": 0.5})
    best = run()
    assert best.endswith("2.wav")                        # the better candidate is named
    ratios[f"x_{pg.FAMILY[s0][0]}2.wav"] = NAN
    assert run().endswith("1.wav")                       # with a NaN it is passed over, silently


# ---------------------------------------------------------------------------
# values read off a file without a cast: r0_capture's plan rows
# ---------------------------------------------------------------------------
def _plan(applies, dues):
    return {"rows": [{"kind": "write", "expect": {"flag": "w", "sec": 0, "addr": 16 + i, "data": 1},
                      "apply_frame": a} for i, a in enumerate(applies)]
            + [{"kind": "event", "expect": {"flag": "e", "sec": 0, "addr": 0, "data": 1}, "due": d} for d in dues]}


def test_a_nan_in_the_first_apply_frame_disables_the_setup_event_order_check():
    """r0_capture.command_identity: `max(live_apply)` (both occurrences). `apply_frame`
    is read off the plan's JSON rows without a cast and is not part of the compared
    write key, so a NaN in it reaches only this max. First, the max is nan, `due <= nan`
    is False, and a real ordering violation -- a write that applies after the first
    event's due frame, the #299 B2 case -- returns `[]`."""
    import r0_capture as r0
    ref = _plan([150, 200], [100, 300])
    bad = _plan([150, 200], [100, 300])
    assert r0.command_identity(ref, bad) != []          # the finite violation is flagged
    assert r0.command_identity(ref, _plan([NAN, 200], [100, 300])) == []
    assert r0.command_identity(ref, _plan([150, NAN], [100, 300])) != []   # second: dropped, still flagged


def test_a_nan_due_frame_is_reported_as_a_differing_event_not_swallowed():
    """r0_capture.command_identity: `min(ev_due)` (both occurrences). UNREACHABLE: a
    NaN `due` is in the compared scheduled-event key, so the same row is reported
    as `scheduled event N differs` whatever the max/min here read."""
    import r0_capture as r0
    ref = _plan([10, 20], [100, 200])
    for i in (0, 1):
        out = r0.command_identity(ref, _plan([10, 20], [NAN if j == i else d for j, d in enumerate((100, 200))]))
        assert out and all("scheduled event" in l for l in out), out
        assert all("nan" not in l or "differs" in l for l in out)     # never a bare `frame nan` line


def test_a_nan_objective_not_in_first_position_is_admitted_as_measurable():
    """sensitivity.refuse_unmeasurable_objective: `min(objectives)`. Dropped, the
    `> 0` test passes and the NaN objective evaluates; first, `min` is nan, no
    `o <= 0` is found, and `next()` raises StopIteration -- loud, not clean."""
    import sensitivity as sen
    assert sen.refuse_unmeasurable_objective("i", "c", [(1, 1.0), (2, NAN), (3, 3.0)]) is None
    with pytest.raises(sen.Refused):
        sen.refuse_unmeasurable_objective("i", "c", [(1, 1.0), (2, NAN), (3, -2.0)])
    with pytest.raises(StopIteration):                       # an uncaught one: loud, not clean
        sen.refuse_unmeasurable_objective("i", "c", [(1, NAN), (2, 2.0), (3, 3.0)])


# ---------------------------------------------------------------------------
# values off the evidence file: werner_fig9.check
# ---------------------------------------------------------------------------
def _evidence():
    import werner_fig9 as w9
    try:
        data, meta, _blob = w9.from_artifact()
    except w9.Refused as exc:
        pytest.skip(str(exc))
    return copy.deepcopy(data), copy.deepcopy(meta)


def _check(d, m):
    import werner_fig9 as w9
    ok, lines = w9.check(d, m)
    tag = {l.split()[1]: l.split()[0] for l in lines if l.startswith(("PASS", "FAIL"))}
    return ok, tag


def test_a_nan_in_a_curve_that_is_not_the_first_passes_the_passivity_gate():
    """werner_fig9.check L588: `max(float(np.max(d)) for ...)`. The evidence file is a
    `json.loads`. A NaN in Ht3's first curve -- the generator's first value -- is
    returned and `passive` FAILs; in Ht2's it is dropped, `passive` reads the
    loudest finite point, and the whole gate passes."""
    ok, tag = _check(*_evidence())
    assert ok and tag["passive"] == "PASS"
    for name, expect_ok in (("Ht3", False), ("Ht2", True), ("Ht1", True)):
        d, m = _evidence()
        hz, db = d[name]["curves"][0]
        db[len(db) // 2] = NAN
        ok, tag = _check(d, m)
        assert (tag["passive"] == "PASS") is expect_ok, (name, tag)
        assert ok is expect_ok


def test_a_nan_axis_edge_in_a_band_that_is_not_the_first_passes_the_one_x_gate():
    """werner_fig9.check L599 / L603: the six `max` / `min` over the three sub-plots'
    axis edges. A NaN edge in Ht3 -- first in `data.values()` -- is returned and
    `one-x` FAILs; in Ht2 it is dropped and the two remaining axes agree."""
    d, m = _evidence()
    for name, i, expect in (("Ht3", 0, "FAIL"), ("Ht2", 1, "PASS"), ("Ht2", 0, "PASS"), ("Ht1", 1, "PASS")):
        d, m = _evidence()
        d[name]["axes_hz"][i] = NAN
        ok, tag = _check(d, m)
        assert tag["one-x"] == expect, (name, i, tag)
        if expect == "PASS":
            assert ok


def test_a_nan_peak_spread_in_ht2_passes_the_prose_gate():
    """werner_fig9.check L624: `max(sp["Ht1"], sp["Ht2"])`. A NaN Ht2 spread is
    dropped and `prose` passes on Ht1's alone."""
    d, m = _evidence()
    d["Ht2"]["peak_spread_db"] = NAN
    ok, tag = _check(d, m)
    assert tag["prose"] == "PASS" and ok


def test_a_nan_point_error_cannot_reach_the_extrapolation_details_max(monkeypatch):
    """werner_fig9.check L639: `max(tc['points'], key=...)`. UNREACHABLE through its only
    producer: `truncation_control` refuses or raises on every non-finite entrance
    (tools/test_werner_fig9.py). Forced past that producer the call only changes
    which point the detail text names; the verdict is `worst_error_db`, which the
    same producer computed over finite rows."""
    import werner_fig9 as w9
    d, m = _evidence()
    real = w9.truncation_control
    def tc(hz, db, **k):
        r = real(hz, db, **k)
        r["points"][1]["error_db"] = NAN
        return r
    monkeypatch.setattr(w9, "truncation_control", tc)
    with quiet():
        ok, lines = w9.check(d, m)
    assert ok and any("extrap" in l and l.startswith("PASS") for l in lines)
