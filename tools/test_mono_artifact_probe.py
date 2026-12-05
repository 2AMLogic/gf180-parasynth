"""Known-answer tests for tools/mono_artifact_probe.py.

Every signal here has an answer known independently of the voice model:
additive band-limited waveforms, planted tones at chosen levels, and the
closed-form alias energy of a naive sawtooth. The render tests at the bottom
exercise the voice only to show the controls turn the probe red.
"""
from __future__ import annotations

import functools
import gzip
import json
import math
import pathlib
import re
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


def test_constant_offset_is_refused_not_scored():
    """The stuck-DC ladder output (#2202): -12 LSB at every sample, AC rms 0.
    Its level, -68.7 dBFS, is pure offset and cleared the silence gate, and the
    mean-removed spectrum behind it was empty: every band on the -300 dBFS
    floor, unwanted relative to intended 0.00 dB -- a note with no unwanted
    energy at all."""
    x = np.full(N, -12.0 / 32768.0)
    with pytest.raises(p.Refused, match="no AC energy"):
        p.split_spectrum(x, SR, F0)


def test_offset_plus_sub_floor_ac_is_refused():
    """An above-floor offset carrying AC under the floor: still nothing to score."""
    x = np.full(N, 0.5) + 1e-6 * np.sin(2 * math.pi * 1000.0 * T)      # AC -93 dBFS
    with pytest.raises(p.Refused, match="no AC energy"):
        p.split_spectrum(x, SR, F0)


def test_offset_plus_note_measures_as_the_note():
    """Injected-bug control: the guard is not 'any DC refuses'. A large offset
    on the saw leaves every split where the saw's was -- mean removal takes the
    offset out before the FFT -- while level_dbfs, which includes the offset,
    rises to it."""
    clean = p.split_spectrum(bl_saw(F0), SR, F0)
    r = p.split_spectrum(bl_saw(F0) + 0.5, SR, F0)
    for key in ("intended_dbfs", "unwanted_dbfs", "unwanted_rel_db"):
        assert r[key] == pytest.approx(clean[key], abs=0.02)
    assert r["level_dbfs"] == pytest.approx(db(0.25 + analytic_saw_power(F0)), abs=0.02)
    assert r["level_dbfs"] > clean["level_dbfs"] + 3.0            # the offset is IN level_dbfs


def test_ac_with_no_harmonic_energy_is_refused():
    """The input that gets past the AC gate: wobble over the floor with none of
    it at the harmonics (the archived n120/c400 rows at q 0.9, drive 1.6 held
    intended -112 dBFS beside unwanted -80 dBFS). With no note to measure
    against, the relative numbers have no meaning."""
    tone = math.sqrt(2) * 10 ** (-80 / 20) * np.sin(2 * math.pi * 0.5 * F0 * T)   # between harmonics
    with pytest.raises(p.Refused, match="no harmonic energy"):
        p.split_spectrum(0.5 + tone, SR, F0)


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


# ---- controls: a clean baseline whose output stage refused is REFUSED, never BLIND
# measure_point marks a row MEASURED while its stages refuse, so a reader that
# indexes stages["output"] through .get() reads None and calls the control BLIND.
OUTPUT_KEYS = ("unwanted_dbfs", "image_dbfs", "residual_dbfs", "upper_wanted_rel_db")
STAGE_TEXT = "f0 16.35 Hz is 12.3 bins; need >= 16"


def _measured_row(output) -> dict:
    """A row measure_point marks MEASURED whatever its output stage holds."""
    return {"verdict": "MEASURED", "stages": {"output": output},
            "clip": {"output_rail_samples": 0}, "dropout_depth_db": -0.1}


def test_controls_refuse_when_the_clean_output_stage_refused(monkeypatch):
    monkeypatch.setattr(p, "measure_point",
                        lambda engine, note, patch, inject="": _measured_row({"refused": STAGE_TEXT}))
    with pytest.raises(p.Refused) as e:
        p.controls("r1", 12, "saw")
    assert str(e.value) == f"clean control baseline output stage refused: {STAGE_TEXT}"


@pytest.mark.parametrize("how", ["absent", "none"])
@pytest.mark.parametrize("field", OUTPUT_KEYS)
def test_controls_refuse_when_the_clean_output_stage_lacks_a_field(monkeypatch, field, how):
    stage = {k: -60.0 for k in OUTPUT_KEYS}
    if how == "absent":
        del stage[field]
    else:
        stage[field] = None
    monkeypatch.setattr(p, "measure_point", lambda engine, note, patch, inject="": _measured_row(stage))
    with pytest.raises(p.Refused, match=f"output stage refused: output stage lacks {field}$"):
        p.controls("r1", 84, "saw")


def test_controls_refuse_when_the_clean_output_stage_is_not_a_measurement(monkeypatch):
    monkeypatch.setattr(p, "measure_point", lambda engine, note, patch, inject="": _measured_row(None))
    with pytest.raises(p.Refused, match="output stage refused: output stage is NoneType"):
        p.controls("r1", 84, "saw")


def test_output_fields_are_the_output_stage_fields_the_matrix_reads():
    read = set()

    class Recording(dict):
        def get(self, key, default=None):
            read.add(key)
            return None

    row = {"stages": {"output": Recording()}, "clip": {"output_rail_samples": 0},
           "dropout_depth_db": -0.1}
    for get in p.PROPERTIES.values():
        get(row)
    assert read == set(p.OUTPUT_FIELDS) == set(OUTPUT_KEYS)


def test_controls_cli_refuses_a_low_note_and_writes_no_report(tmp_path, capsys):
    out = tmp_path / "controls-12.json"
    rc = p.main(["controls", "--note", "12", "--out", str(out)])
    assert rc == 2
    assert re.fullmatch(r"REFUSED: clean control baseline output stage refused: "
                        r"f0 \d+\.\d\d Hz is \d+\.\d bins; need >= 16", capsys.readouterr().out.strip())
    assert not out.exists()


def test_controls_cli_at_the_default_note_is_unchanged(tmp_path, capsys):
    out = tmp_path / "controls-84.json"
    rc = p.main(["controls", "--out", str(out)])
    lines = capsys.readouterr().out.splitlines()
    assert rc == 0
    assert lines[:6] == [f"{inj:14s} CAUGHT  expected {p.EXPECTED[inj]}" for inj in p.INJECTIONS]
    assert json.loads(out.read_text())["caught"] == {inj: True for inj in p.INJECTIONS}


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


# ---- the voice: a stuck-DC ladder output (#2202) --------------------------------
STUCK_DC = dict(cutoff=(40, 40), drive=0.75)      # note 84: ladder_out_96k is -12 LSB throughout


@functools.cache
def stuck_dc_row() -> dict:
    """The issue's one-liner: measure_point("r1", 84, held_patch(cutoff=(40, 40), drive=0.75))."""
    return p.measure_point("r1", 84, p.held_patch(**STUCK_DC))


def test_stuck_dc_ladder_output_fails_activity_not_measures():
    """Before the fix this row was MEASURED with every spectral number of the
    ladder, decimated-ladder and output stages on the -300 dBFS floor."""
    row = stuck_dc_row()
    assert row["verdict"] == "FAIL-ACTIVITY" and row["stages"] == {}
    a = row["activity"]
    assert a["ok"] is False
    assert a["output_level_dbfs"] == pytest.approx(-74.746, abs=0.01)       # -6 LSB: offset
    assert a["output_ac_dbfs"] < p.SILENT_DBFS
    assert "no AC energy" in row["reason"]


def test_stuck_dc_refuses_at_the_ladder_and_nowhere_upstream():
    """Where the AC disappears. The stage arrays are the render's own, so this
    is split_spectrum's gate on what the voice really produced."""
    r = p.render_held("r1", 84, p.held_patch(**STUCK_DC))
    for name in ("ladder_out_96k", "ladder_out", "output"):
        x, sr, band = r["stages"][name]
        with pytest.raises(p.Refused, match="no AC energy"):
            p.split_spectrum(x, sr, r["f0"], band_hz=band)
    for name in ("oscillator", "mixer", "ladder_in_96k"):
        x, sr, band = r["stages"][name]
        p.split_spectrum(x, sr, r["f0"], band_hz=band)


def test_stuck_dc_row_is_no_measurement_to_its_readers():
    """#1628: the readers that index a row must refuse it, not read a number."""
    row = stuck_dc_row()
    assert p._output_status(row) == "FAIL-ACTIVITY"
    with pytest.raises(p.Refused, match="no AC energy"):
        p.require_measured(row, "output", ("unwanted_dbfs",), "where")
    line = p._sweep_refusal_line([row])
    assert line.startswith("REFUSED: 1 of 1 rows holds no output number") and "no AC energy" in line


def test_non_finite_output_is_refused_at_the_activity_gate(monkeypatch):
    """#134 class: `nan < floor` is False, so a NaN output level used to pass
    the activity gate (ok=True) and write junk before a later stage refused."""
    monkeypatch.setattr(p, "_apply_output_injection",
                        lambda inject, x, f0: np.full_like(x, np.nan))
    row = p.measure_point("r1", 84, p.held_patch(**STUCK_DC))
    assert row["verdict"] == "FAIL-ACTIVITY"
    assert row["activity"]["ok"] is False and row["stages"] == {}
    assert p._activity_reason(float("nan"), 0.0) is not None
    assert p._activity_reason(0.0, float("nan")) is not None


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
