"""Known-answer tests for tools/mono_artifact_probe.py.

Every signal here has an answer known independently of the voice model:
additive band-limited waveforms, planted tones at chosen levels, and the
closed-form alias energy of a naive sawtooth. The render tests at the bottom
exercise the voice only to show the controls turn the probe red.
"""
from __future__ import annotations

import gzip
import json
import math
import pathlib
import sys

import numpy as np
import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import exit_contract  # noqa: E402
import mono_artifact_probe as p  # noqa: E402

SR = 48_000
N = 36_000
F0 = 1046.502261           # MIDI 84; not bin-coherent at N
T = np.arange(N) / SR


def bl_saw(f0, amp=0.5, sr=SR, n=N, top=None):
    t = np.arange(n) / sr
    top = sr / 2 if top is None else top
    x = np.zeros(n)
    k = 1
    while k * f0 < top:
        x += (2 * amp / (math.pi * k)) * (-1) ** (k + 1) * np.sin(2 * math.pi * k * f0 * t)
        k += 1
    return x


def analytic_saw_power(f0, amp=0.5, top=SR / 2):
    k = np.arange(1, int(math.ceil(top / f0)))
    k = k[k * f0 < top]
    return float(np.sum((2 * amp / (math.pi * k)) ** 2 / 2))


def db(pw):
    return 10 * math.log10(pw)


def test_bandlimited_saw_intended_is_exact_and_unwanted_is_floor():
    r = p.split_spectrum(bl_saw(F0), SR, F0)
    assert r["intended_dbfs"] == pytest.approx(db(analytic_saw_power(F0)), abs=0.02)
    assert r["unwanted_rel_db"] < -80.0          # window leakage floor, not a signal


def test_planted_image_tone_is_recovered_as_image():
    fa = p.fold(30 * F0, SR)
    tone = math.sqrt(2) * 10 ** (-60 / 20) * np.sin(2 * math.pi * fa * T)
    r = p.split_spectrum(bl_saw(F0) + tone, SR, F0)
    assert r["image_dbfs"] == pytest.approx(-60.0, abs=0.3)
    assert r["residual_dbfs"] < -85.0


def test_planted_spur_is_residual_not_image():
    clean = p.split_spectrum(bl_saw(F0), SR, F0)
    hz = 0.5 * F0 + 3131.0                          # the SPUR_M70 placement rule
    kn = int(SR / 2 / F0)
    busy = [k * F0 for k in range(1, kn + 2)] + [p.fold(k * F0, SR) for k in range(kn + 1, 16 * kn + 1)]
    while min(abs(hz - b) for b in busy) < 40:
        hz += 7.0
    spur = math.sqrt(2) * 10 ** (-80 / 20) * np.sin(2 * math.pi * hz * T)
    r = p.split_spectrum(bl_saw(F0) + spur, SR, F0)
    assert r["residual_dbfs"] == pytest.approx(-80.0, abs=0.5)
    assert r["image_dbfs"] == pytest.approx(clean["image_dbfs"], abs=0.5)


def test_scale_moves_absolute_not_relative():
    a = p.split_spectrum(bl_saw(F0) + 1e-3 * np.sin(2 * math.pi * 5000.3 * T), SR, F0)
    b = p.split_spectrum(0.5 * (bl_saw(F0) + 1e-3 * np.sin(2 * math.pi * 5000.3 * T)), SR, F0)
    for key in ("intended_dbfs", "unwanted_dbfs", "residual_dbfs"):
        assert b[key] - a[key] == pytest.approx(-6.0206, abs=0.01)
    for key in ("unwanted_rel_db", "residual_rel_db", "upper_wanted_rel_db"):
        assert b[key] == pytest.approx(a[key], abs=0.01)


def test_naive_saw_alias_energy_matches_closed_form():
    """A naive saw's aliased energy is the power of its harmonics above
    Nyquist, sum_{k>kn} (2A/(pi k))^2 / 2 -- independent of this probe."""
    amp = 0.5
    ph = (F0 * T) % 1.0
    x = amp * (2 * ph - 1)
    r = p.split_spectrum(x, SR, F0)
    kn = int(SR / 2 / F0)
    k = np.arange(kn + 1, 200_000)
    alias = float(np.sum((2 * amp / (math.pi * k)) ** 2 / 2))
    # the few images that land on a harmonic's guard are attributed to it
    assert r["unwanted_dbfs"] == pytest.approx(db(alias), abs=1.0)


def test_upper_band_power_sees_a_lowpass():
    x = bl_saw(F0)
    from scipy.signal import butter, sosfilt
    y = sosfilt(butter(2, 4000, fs=SR, output="sos"), x)
    a, b = p.split_spectrum(x, SR, F0), p.split_spectrum(y[4000:], SR, F0)
    assert b["upper_wanted_rel_db"] < a["upper_wanted_rel_db"] - 6.0


def test_oversampled_stage_counts_supra_band_separately():
    x = bl_saw(F0, sr=2 * SR, n=2 * N, top=SR)       # harmonics to 48 kHz at 96 kHz
    r = p.split_spectrum(x, 2 * SR, F0, band_hz=SR / 2)
    assert r["intended_dbfs"] == pytest.approx(db(analytic_saw_power(F0, top=SR / 2)), abs=0.02)
    supra = analytic_saw_power(F0, top=SR) - analytic_saw_power(F0, top=SR / 2)
    assert r["supra_dbfs"] == pytest.approx(db(supra), abs=0.05)
    assert r["unwanted_rel_db"] < -80.0


def test_silence_is_refused_not_scored():
    with pytest.raises(p.Refused, match="silent"):
        p.split_spectrum(np.zeros(N), SR, F0)


def test_unresolvable_low_note_is_refused():
    with pytest.raises(p.Refused, match="bins"):
        p.split_spectrum(bl_saw(20.0), SR, 20.0)


def test_dropout_detector():
    x = bl_saw(F0)
    assert p.dropout_depth_db(x) > -1.0
    y = x.copy()
    y[10_000:10_480] = 0
    assert p.dropout_depth_db(y) < -40.0


# ---- the voice: start red, then controls ---------------------------------------
def test_pulse2x_engine_is_bit_identical_for_saw():
    patch = p.held_patch()
    a = p.render_held("r1", 84, patch)["stages"]["output"][0]
    b = p.render_held("pulse2x", 84, patch)["stages"]["output"][0]
    assert np.array_equal(a, b)


def test_pulse2x_engine_changes_pulse():
    patch = p.held_patch(waves=("pulse29",) * 3)
    a = p.render_held("r1", 96, patch)["stages"]["output"][0]
    b = p.render_held("pulse2x", 96, patch)["stages"]["output"][0]
    assert not np.array_equal(a, b)


def test_every_control_moves_its_property():
    res = p.controls("r1", 84, "saw")
    assert res["all_caught"], res["caught"]


def test_out_of_domain_stimuli_refuse():
    with pytest.raises(p.Refused):
        p.render_held("r1", 84, p.held_patch(q=1.0))
    with pytest.raises(p.Refused):
        p.render_held("r1", 84, p.held_patch(noise=0.5))


def test_oversampled_stage_splits_unwanted_by_band():
    x = bl_saw(F0, sr=2 * SR, n=2 * N, top=SR / 2)
    t = np.arange(2 * N) / (2 * SR)
    lo = math.sqrt(2) * 10 ** (-70 / 20) * np.sin(2 * math.pi * 13_333.0 * t)   # in band
    hi = math.sqrt(2) * 10 ** (-60 / 20) * np.sin(2 * math.pi * 36_111.0 * t)   # above 24 kHz
    r = p.split_spectrum(x + lo + hi, 2 * SR, F0, band_hz=SR / 2)
    assert r["unwanted_inband_dbfs"] == pytest.approx(-70.0, abs=0.5)
    assert r["unwanted_outband_dbfs"] == pytest.approx(-60.0, abs=0.5)


def test_a_control_moved_the_wrong_way_is_not_caught():
    assert p._moved_way("image_dbfs", -60.0, -50.0, +1)
    assert not p._moved_way("image_dbfs", -60.0, -70.0, +1)        # moved, but the wrong way
    assert not p._moved_way("image_dbfs", -60.0, -60.5, +1)        # inside MOVE_DB
    assert p._moved_way("output_rail_samples", 0, 5, +1)
    assert not p._moved_way("output_rail_samples", 5, 0, +1)


# ---- exit status: a row that holds no output number is no verdict (#1770) ----
LOW_NOTE = 12                # 16.35 Hz is 12.3 bins of the window: under MIN_BINS_PER_F0, every stage refuses
FIRST_RESOLVED_NOTE = 17     # 16.4 bins: the first note whose stages measure
SAW = dict(waves=("saw",) * 3)
ARCHIVED_SWEEPS = ("probe/sweep2", "probe-rect074/sweep", "pulse-level-repair/fresh",
                   "pulse-level-repair/sdrv", "r2-compare/s074")


def _record(tmp_path, name, *points):
    """A sweep-shaped record built by the real measure_point: (engine, note[, inject[, patch overrides]])."""
    rows = []
    for point in points:
        engine, note = point[:2]
        inject = point[2] if len(point) > 2 else ""
        over = point[3] if len(point) > 3 else {}
        rows.append(p.measure_point(engine, note, p.held_patch(**{**SAW, **over}), inject=inject))
    path = tmp_path / name
    path.write_text(json.dumps({"rows": rows}, default=float))
    return path, rows


def _stdout(capsys):
    """(the printed tally, the REFUSED lines, the last line) of a main() run."""
    lines = capsys.readouterr().out.splitlines()
    first = next(i for i, line in enumerate(lines) if line.startswith(("REFUSED:", "wrote ")))
    return (json.loads("\n".join(lines[:first])), [line for line in lines if line.startswith("REFUSED:")],
            lines[-1])


def test_summarize_over_a_refused_row_exits_refused_and_keeps_the_measured_tally(tmp_path, capsys):
    record, rows = _record(tmp_path, "mixed.json", ("r1", LOW_NOTE), ("r1", 24), ("pulse2x", 24))
    low, = (r for r in rows if r["note"] == LOW_NOTE)
    assert low["verdict"] == "MEASURED" and all("refused" in s for s in low["stages"].values())
    out = tmp_path / "summary.json"
    assert p.main(["summarize", str(record), "--out", str(out)]) == exit_contract.REFUSED
    tally, refused, last = _stdout(capsys)
    written = json.loads(out.read_text())
    assert tally == written["confirmation"]
    assert tally["untouched"]["points"] == 1                 # the pair that measured is still tallied
    assert [(e["engine"], e["note"]) for e in written["refused"]] == [("r1", LOW_NOTE)]
    assert refused == [f"REFUSED: 1 run holds no output number, so this summary is NO-VERDICT, not a pass: "
                       f"r1 note 12: output REFUSED: {low['stages']['output']['refused']}"]
    assert last == f"wrote {out} (exit {exit_contract.REFUSED})"


WITHHELD = (" no verdict although every run measured (duplicate runs that disagree, or no R1 row), "
            "so this summary is NO-VERDICT, not a pass: ")


def test_summarize_over_disagreeing_duplicate_runs_exits_refused(tmp_path, capsys):
    """Each run measured, so `refused` is empty; the pair and its preset point are withheld all the same."""
    record, rows = _record(tmp_path, "dup.json", ("r1", 84), ("pulse2x", 84), ("r1", 84, "SPUR_M70"))
    assert all(p._output_status(r) == "MEASURED" for r in rows)
    out = tmp_path / "summary.json"
    assert p.main(["summarize", str(record), "--out", str(out)]) == exit_contract.REFUSED
    written = json.loads(out.read_text())
    assert written["refused"] == []
    pair, = written["confirmation"]["unavailable_pairs"]
    point, = (entry for entry in written["localization"] if "refused" in entry)
    assert "conflicting duplicate" in pair["verdict"] and "conflicting duplicate" in point["refused"]
    assert _stdout(capsys)[1] == [
        f"REFUSED: 2 results hold{WITHHELD}"
        f"saw note 84 c20000 q0.0 d0.75: {pair['verdict']}; "
        f"r1 saw note 84: {point['refused']}"]


def test_summarize_over_a_candidate_without_its_r1_row_exits_refused(tmp_path, capsys):
    record, rows = _record(tmp_path, "nor1.json", ("r1", 84), ("pulse2x", 84), ("pulse2x", 84, "", dict(drive=1.6)))
    assert all(p._output_status(r) == "MEASURED" for r in rows)
    out = tmp_path / "summary.json"
    assert p.main(["summarize", str(record), "--out", str(out)]) == exit_contract.REFUSED
    written = json.loads(out.read_text())
    assert written["refused"] == []
    assert [x["verdict"] for x in written["confirmation"]["unavailable_pairs"]] == [p.NO_R1_ROW]
    assert _stdout(capsys)[1] == [f"REFUSED: 1 result holds{WITHHELD}"
                                  f"saw note 84 c20000 q0.0 d1.6: {p.NO_R1_ROW}"]


def test_summarize_over_a_clean_record_exits_zero_and_prints_no_refusal(tmp_path, capsys):
    record, rows = _record(tmp_path, "clean.json", ("r1", FIRST_RESOLVED_NOTE), ("r1", 24), ("pulse2x", 24))
    assert not any("refused" in s for r in rows for s in r["stages"].values())
    out = tmp_path / "summary.json"
    assert p.main(["summarize", str(record), "--out", str(out)]) == exit_contract.PASS
    tally, refused, last = _stdout(capsys)
    assert not refused and last == f"wrote {out} (exit 0)"
    assert tally["untouched"]["points"] == 1
    assert json.loads(out.read_text())["refused"] == []


@pytest.mark.parametrize("rel", ARCHIVED_SWEEPS)
def test_summarize_over_the_real_sweeps_exits_zero(tmp_path, capsys, rel):
    """The gate is satisfiable: no archived sweep record holds a refused row."""
    archive = p.ROOT / "docs/scorecard/m5-artifacts-333"
    paths = []
    for part in (0, 1):
        plain = tmp_path / f"{part}.json"
        plain.write_bytes(gzip.decompress((archive / f"{rel}-{part}.json.gz").read_bytes()))
        paths.append(str(plain))
    out = tmp_path / "summary.json"
    assert p.main(["summarize", *paths, "--out", str(out)]) == exit_contract.PASS
    assert json.loads(out.read_text())["refused"] == []
    assert not _stdout(capsys)[1]


def test_point_on_an_unresolvable_note_exits_refused_and_writes_the_row(tmp_path, capsys):
    out = tmp_path / "point.json"
    assert p.main(["point", "--note", str(LOW_NOTE), "--out", str(out)]) == exit_contract.REFUSED
    lines = capsys.readouterr().out.splitlines()
    row = json.loads(out.read_text())
    assert row["verdict"] == "MEASURED" and all("refused" in s for s in row["stages"].values())
    assert [line for line in lines if line.startswith("REFUSED:")] == [
        f"REFUSED: r1 note {LOW_NOTE}: output stage refused: {row['stages']['output']['refused']}"]
    assert lines[-1] == f"wrote {out} (exit {exit_contract.REFUSED})"


def test_point_on_a_resolved_note_and_on_silence_keep_their_exit_status(tmp_path, capsys):
    out = tmp_path / "point.json"
    assert p.main(["point", "--note", str(FIRST_RESOLVED_NOTE), "--out", str(out)]) == exit_contract.PASS
    assert not [line for line in capsys.readouterr().out.splitlines() if line.startswith("REFUSED:")]
    # A silent output stays FAIL-ACTIVITY, exit 1: #1691 left that mapping unassessed and #1770 does not move it.
    assert p.main(["point", "--note", "84", "--inject", "SILENCE", "--out", str(out)]) == exit_contract.FAIL
    assert json.loads(out.read_text())["verdict"] == "FAIL-ACTIVITY"


# ---- a stage refused although the output measured (#2185) -----------------------
# The witness is a real measure_point row, injection off. At this patch the ladder's
# output is a sparse quantisation pattern below the activity floor -- the note is
# filtered down to the ladder's own floor -- and the 16-bit volume register, which
# admits ~2.0 (the operating-level tools calibrate there: measure_m5_operating_level
# .calibrate), lifts only the output over the floor. With vol 1.0 the same drive is
# FAIL-ACTIVITY, which every report already refuses.
PARTIAL_NOTE = 120
PARTIAL = dict(cutoff=(1500, 1500), q=0.6, drive=6.16e-05, vol=2.0)
PARTIAL_REFUSED = ("ladder_out_96k", "ladder_out")
PARTIAL_INJECT = ("r1", PARTIAL_NOTE, "CLIP_2XFS", dict(cutoff=PARTIAL["cutoff"], q=PARTIAL["q"], drive=PARTIAL["drive"]))


def _refused_stages(row):
    return {n: s["refused"] for n, s in row["stages"].items() if "refused" in s}


def _partial_row():
    row = p.measure_point("r1", PARTIAL_NOTE, p.held_patch(**{**SAW, **PARTIAL}))
    assert row["verdict"] == "MEASURED" and row["activity"]["ok"]
    out = row["stages"]["output"]
    assert math.isfinite(out["unwanted_dbfs"]) and math.isfinite(out["unwanted_rel_db"])   # a real output number
    refused = _refused_stages(row)
    assert tuple(refused) == PARTIAL_REFUSED                     # the specific intermediate refusals
    assert all(reason.startswith("silent") for reason in refused.values())
    assert len(set(refused.values())) == 1                      # one floor, one text, for the lines below
    return row


def test_a_partial_row_is_reachable_through_the_real_voice():
    """Reachability (#2185): not a fabricated row, a forced exception or an all-stage low note."""
    row = _partial_row()
    assert p._output_status(row) == "MEASURED"                  # the output-only evidence is valid
    quiet = p.measure_point("r1", PARTIAL_NOTE, p.held_patch(**{**SAW, **PARTIAL, "vol": 1.0}))
    assert quiet["verdict"] == "FAIL-ACTIVITY"                  # and with vol <= 1 the output refuses with the ladder


def test_point_over_a_partial_row_exits_refused_and_writes_the_numbers(tmp_path, capsys):
    """The control injection reaches the same row from the real CLI: CLIP_2XFS lifts a
    sub-floor ladder output to full scale, and the ladder stages stay refused."""
    out = tmp_path / "point.json"
    assert p.main(["point", "--note", str(PARTIAL_NOTE), "--cutoff", "1500", "--q", "0.6", "--drive", "6.16e-05",
                   "--inject", "CLIP_2XFS", "--out", str(out)]) == exit_contract.REFUSED
    lines = capsys.readouterr().out.splitlines()
    row = json.loads(out.read_text())
    refused = _refused_stages(row)
    assert row["verdict"] == "MEASURED" and tuple(refused) == PARTIAL_REFUSED
    assert math.isfinite(row["stages"]["output"]["unwanted_dbfs"])   # the available measurements are written
    assert [line for line in lines if line.startswith("REFUSED:")] == [
        f"REFUSED: r1 note {PARTIAL_NOTE}: ladder_out_96k, ladder_out REFUSED: {refused['ladder_out_96k']}"
        f" although the output measured"]
    assert lines[-1] == f"wrote {out} (exit {exit_contract.REFUSED})"


def test_summarize_over_a_partial_row_identifies_it_once_and_keeps_the_output_evidence(tmp_path, capsys):
    """Paired with a fully measured point. The partial row is counted once although two
    stages refused; the good measurements stay; and the pulse2x-versus-R1 comparison at
    the partial point is still made, because both outputs measured."""
    record, rows = _record(tmp_path, "partial.json", ("r1", 84), ("pulse2x", 84),
                           ("r1", PARTIAL_NOTE, "", PARTIAL), ("pulse2x", PARTIAL_NOTE, "", PARTIAL))
    partial = [r for r in rows if r["note"] == PARTIAL_NOTE]
    assert all(tuple(_refused_stages(r)) == PARTIAL_REFUSED for r in partial)
    out = tmp_path / "summary.json"
    assert p.main(["summarize", str(record), "--out", str(out)]) == exit_contract.REFUSED
    tally, refused, last = _stdout(capsys)
    written = json.loads(out.read_text())
    reason = f"ladder_out_96k, ladder_out REFUSED: {partial[0]['stages']['ladder_out_96k']['refused']}"
    assert [(e["engine"], e["note"], e["reason"]) for e in written["refused"]] == [
        ("r1", PARTIAL_NOTE, reason), ("pulse2x", PARTIAL_NOTE, reason)]
    assert refused == [f"REFUSED: 2 runs hold a refused stage although the output measured, "
                       f"so this summary is NO-VERDICT, not a pass: r1 note {PARTIAL_NOTE}: {reason}; "
                       f"pulse2x note {PARTIAL_NOTE}: {reason}"]
    assert last == f"wrote {out} (exit {exit_contract.REFUSED})"
    assert tally == written["confirmation"]
    # the output-only comparison survives: saw is bit-identical across the engines, so the pair is 0 dB
    pairs = {(x["note"], x["cutoff"]): x for x in written["pulse2x_vs_r1"]}
    assert set(pairs) == {(84, 20000), (PARTIAL_NOTE, 1500)} and not written["confirmation"]["unavailable_pairs"]
    assert pairs[(PARTIAL_NOTE, 1500)]["d_unwanted_dbfs"] == 0.0
    assert tally["untouched"]["points"] == 2 and tally["development"]["points"] == 0
    good = [e for e in written["localization"] if e["note"] == 84]
    assert {e["engine"] for e in good} == {"r1", "pulse2x"} and len(written["localization"]) == 2
    for entry in good:                                       # the measured point keeps every number
        assert all(v is not None and v > -90 for v in entry["unwanted_inband_dbfs"].values()) and "refused" not in entry


def test_refusal_lines_name_both_kinds_of_run():
    """A record can hold a row with no output number and a partial row: one line each."""
    summary = {"refused": [
        {"engine": "r1", "note": 12, "reason": "output REFUSED: 12.3 bins"},
        {"engine": "r1", "note": 120, "reason": "ladder_out_96k, ladder_out REFUSED: silent: -90.5 dBFS",
         "partial": True}],
        "confirmation": {"unavailable_pairs": []}, "localization": []}
    assert p._refusal_lines(summary) == [
        "REFUSED: 1 run holds no output number, so this summary is NO-VERDICT, not a pass: r1 note 12: output REFUSED: 12.3 bins",
        "REFUSED: 1 run holds a refused stage although the output measured, so this summary is NO-VERDICT, not a pass: "
        "r1 note 120: ladder_out_96k, ladder_out REFUSED: silent: -90.5 dBFS"]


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
