"""Known-answer logs, refusals and early-landing controls for the M5 phrase
schedule check (#372).

Every expected frame here is written out by hand from the frozen manifests'
own numbers (`offset_samples`, `on_s`, `gate_s`) and the I2S contract's one
period of wire delay -- never from the repaired scheduler -- so the scheduler
cannot pass by agreeing with itself.

The historical defect is reinstated twice: as the exact offsets the published
M5 phrases landed at (`docs/scorecard/m5-artifacts-333/saw-drive/confirm/
schedule-M5A.json`: GATE_ON 0, -11, -16, -27 frames, first event aligned), and
through the scheduler's own `legacy-relative` mode, which must be rejected
when its writes are placed at the frames the bench's link puts them in.
"""
from __future__ import annotations

import copy
import json
import os
import pathlib
import shutil
import sys

import pytest

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import check_phrase_schedule as cps                                   # noqa: E402
import refusal

M5A = ROOT / "docs/scorecard/mono-m5a-miniv3/manifest.json"
M5B = ROOT / "docs/scorecard/mono-m5b-miniv3/manifest.json"

# Hand-derived from M5A's manifest: segment offsets 0 and 657556 samples
# (647956 + 9600 of silence), events at 0.1 s and 5.7 s for 0.6 s, minus the
# single period i2s_tx delays every sample (contract 13, D = 1).
M5A_ON = [4_799, 273_599, 662_355, 931_155]
M5A_OFF = [33_599, 302_399, 691_155, 959_955]
# M5B: offsets 0 and 369556, events at 0.1 s and 4.1 s for 0.6 s.
M5B_ON = [4_799, 196_799, 374_355, 566_355]
M5B_OFF = [33_599, 225_599, 403_155, 595_155]

A_ON, A_OFF, A_INC = 0x20, 0x21, 0x30


def _rows(on, off, *, image=40):
    """A bench write log: an image, then per event the three increments, a
    track write and the gate, then the gate-off. Applied == predicted."""
    rows = [[1 + k, 0, 0, 0x01, 0, 1 + k] for k in range(image)]
    for f_on, f_off in zip(on, off):
        for k in range(4):
            f = f_on - 4 + k
            rows.append([f, 1, 0, A_INC, 7, f])
        rows.append([f_on, 0, 0, A_ON, 0, f_on])
        rows.append([f_off, 0, 0, A_OFF, 0, f_off])
    return rows


def _write(tmp_path, rows, name="run"):
    d = tmp_path / name
    d.mkdir()
    (d / "top_wrs_VOICE_OSC_2X.txt").write_text(
        "".join(" ".join(str(x) for x in r) + "\n" for r in rows))
    return d


def _run(tmp_path, rows, manifest=M5A, *extra):
    d = _write(tmp_path, rows)
    return cps.main(["--manifest", str(manifest), f"run={d}", *extra])


# ---- the targets, by hand -------------------------------------------------

def test_targets_come_from_the_scorers_timing_map_not_the_cursor():
    t = cps.targets(json.loads(M5A.read_text()))
    assert [e["on_frame"] for e in t] == M5A_ON
    assert [e["off_frame"] for e in t] == M5A_OFF
    t = cps.targets(json.loads(M5B.read_text()))
    assert [e["on_frame"] for e in t] == M5B_ON
    assert [e["off_frame"] for e in t] == M5B_OFF


def test_rounding_boundary_is_round_to_nearest_frame():
    m = json.loads(M5A.read_text())
    m["timeline"]["segments"][0]["midi_events"][0]["on_s"] = 0.1 + 0.49 / 48_000
    assert cps.targets(m)[0]["on_frame"] == 4_799
    m["timeline"]["segments"][0]["midi_events"][0]["on_s"] = 0.1 + 0.51 / 48_000
    assert cps.targets(m)[0]["on_frame"] == 4_800


@pytest.mark.parametrize("mutate", [
    lambda m: m["timeline"]["segments"][1].__setitem__("offset_samples", 657_600),
    lambda m: m["timeline"]["segments"][0].__setitem__("offset_samples", 5),
    lambda m: m["timeline"]["segments"][0]["midi_events"][1].__setitem__("on_s", 0.5),
    lambda m: m["timeline"]["segments"][0]["midi_events"][1].__setitem__("gate_s", 20.0),
    lambda m: m["timeline"]["segments"][0]["midi_events"][0].__setitem__("on_s", float("nan")),
    lambda m: m["timeline"].__setitem__("segments", []),
])
def test_an_inconsistent_timing_map_is_refused(mutate):
    m = json.loads(M5A.read_text())
    mutate(m)
    with pytest.raises(cps.Refused):
        cps.targets(m)


# ---- the clean known answer ----------------------------------------------

def test_a_log_on_the_manifest_schedule_passes(tmp_path):
    assert _run(tmp_path, _rows(M5A_ON, M5A_OFF)) == 0


def test_m5b_known_answer_passes(tmp_path):
    assert _run(tmp_path, _rows(M5B_ON, M5B_OFF), M5B) == 0


def test_real_log_with_gates_routed_to_drums_is_refused(tmp_path, capsys):
    receipt = ROOT / "docs/scorecard/m5-schedule-372/m5a-absolute"
    rows = cps.read_log(receipt)
    assert cps.main(["--manifest", str(M5A), f"real={receipt}"]) == 0
    gates = [r for r in rows if r[3] in (A_ON, A_OFF)]
    assert len(gates) == 8 and all(r[2] == 0 for r in gates)
    for r in gates:
        r[2] = 1
    assert _run(tmp_path, rows) == 2
    assert "(0 GATE_ON, 0 GATE_OFF)" in capsys.readouterr().out


# ---- early landings: the defect this check exists for ---------------------

def test_the_historical_early_landing_is_rejected(tmp_path, capsys):
    """#372's own shape: the first event on time, later ones 11, 16 and 27
    frames early, every applied frame equal to its pin prediction."""
    on = [f + d for f, d in zip(M5A_ON, (0, -11, -16, -27))]
    off = [f + d for f, d in zip(M5A_OFF, (-2, -13, -18, -29))]
    assert _run(tmp_path, _rows(on, off)) == 1
    out = capsys.readouterr().out
    assert "FAIL" in out and "early" in out and "-27" in out


def test_one_frame_early_on_the_LAST_event_only_is_rejected(tmp_path):
    """Defeats a check that only looks at the first event."""
    on = list(M5A_ON); on[-1] -= 1
    assert _run(tmp_path, _rows(on, M5A_OFF)) == 1


def test_a_constant_lead_in_is_not_aligned_away(tmp_path):
    """The previous checker subtracted the first event's offset, so a phrase
    54 frames late everywhere -- what the scorer's absolute windows see --
    printed all zeros."""
    assert _run(tmp_path, _rows([f + 54 for f in M5A_ON], [f + 54 for f in M5A_OFF])) == 1


def test_a_short_gate_is_rejected_even_when_every_gate_on_is_exact(tmp_path):
    assert _run(tmp_path, _rows(M5A_ON, [f - 2 for f in M5A_OFF])) == 1


def test_the_report_separates_lead_in_drift_and_gate_error(tmp_path):
    on = [f + 3 + d for f, d in zip(M5A_ON, (0, -5, -8, -13))]
    off = [f - 2 for f in on]
    off = [o + (M5A_OFF[i] - M5A_ON[i]) for i, o in enumerate(off)]
    d = _write(tmp_path, _rows(on, off))
    res = cps.judge(cps.targets(json.loads(M5A.read_text())), cps.read_log(d))
    assert res["verdict"] == "FAIL"
    assert res["lead_in_frames"] == 3
    assert res["gate_on_drift_frames"] == [0, -5, -8, -13]
    assert res["gate_length_error_frames"] == [-2, -2, -2, -2]
    assert res["worst_early_frames"] == -12


# ---- refusals: no verdict on a log that cannot carry one -------------------

def test_a_missing_gate_is_refused(tmp_path):
    rows = _rows(M5A_ON, M5A_OFF)
    rows = [r for r in rows if not (r[3] == A_OFF and r[0] == M5A_OFF[-1])]
    assert _run(tmp_path, rows) == 2


def test_an_extra_gate_is_refused(tmp_path):
    rows = _rows(M5A_ON, M5A_OFF)
    rows.append([M5A_OFF[-1] + 10, 0, 0, A_ON, 0, M5A_OFF[-1] + 10])
    assert _run(tmp_path, rows) == 2


def test_gate_off_before_gate_on_is_refused(tmp_path):
    rows = _rows(M5A_ON, M5A_OFF)
    i = next(k for k, r in enumerate(rows) if r[3] == A_ON)
    rows[i][3] = A_OFF
    rows[i + 1][3] = A_ON
    assert _run(tmp_path, rows) == 2


def test_an_incomplete_row_is_refused(tmp_path):
    rows = _rows(M5A_ON, M5A_OFF)
    rows[10] = rows[10][:5]
    assert _run(tmp_path, rows) == 2


def test_a_non_integer_row_is_refused(tmp_path):
    rows = _rows(M5A_ON, M5A_OFF)
    rows[10][4] = "x"
    assert _run(tmp_path, rows) == 2


def test_unordered_frames_are_refused(tmp_path):
    rows = _rows(M5A_ON, M5A_OFF)
    rows[5][0] = rows[5][5] = 10_000
    assert _run(tmp_path, rows) == 2


def test_a_frame_that_disagrees_with_its_pin_prediction_is_refused(tmp_path):
    rows = _rows(M5A_ON, M5A_OFF)
    i = next(k for k, r in enumerate(rows) if r[3] == A_ON)
    rows[i][5] += 1
    assert _run(tmp_path, rows) == 2


def test_a_write_with_no_pin_prediction_is_refused(tmp_path):
    rows = _rows(M5A_ON, M5A_OFF)
    rows[3][5] = -1
    assert _run(tmp_path, rows) == 2


def test_no_log_or_two_logs_is_refused(tmp_path):
    d = tmp_path / "empty"
    d.mkdir()
    assert cps.main(["--manifest", str(M5A), f"run={d}"]) == 2
    d = _write(tmp_path, _rows(M5A_ON, M5A_OFF), "two")
    (d / "top_wrs_OTHER.txt").write_text("")
    assert cps.main(["--manifest", str(M5A), f"run={d}"]) == 2


# ---- a malformed timing map: REFUSED (exit 2), never a verdict --------------
#
# PR #647 Judge finding: `int(seg["offset_samples"])` truncated 657556.9 to
# 657556 and PASSED a corrupted map, and `ev["gate_s"]` / `ev["on_s"]` were read
# outside any guard, so a missing or non-numeric field raised out of main() --
# Python's exit status 1, which is the status FAIL uses. Each case below goes
# through main() with the CLEAN log, so the only thing wrong is the map; the
# clean manifest beside them PASSes with the very same log.

def _seg(m, k=1):
    return m["timeline"]["segments"][k]


def _ev(m, k=0, i=0):
    return m["timeline"]["segments"][k]["midi_events"][i]


# name -> (mutation, text the refusal must name so a reader can find the field)
MALFORMED_MAPS = {
    # the Judge's reproduced defeats
    "fractional offset_samples": (lambda m: _seg(m).__setitem__("offset_samples", 657_556.9),
                                  "segment 1 offset_samples"),
    "missing gate_s": (lambda m: _ev(m).pop("gate_s"), "segment 0 event 0 gate_s"),
    "non-numeric on_s": (lambda m: _ev(m).__setitem__("on_s", "0.1"), "segment 0 event 0 on_s"),
    "empty midi_events": (lambda m: _seg(m).__setitem__("midi_events", []),
                          "segment 1 midi_events"),
    "bool samples": (lambda m: _seg(m, 0).__setitem__("samples", True), "segment 0 samples"),
    "nan on_s": (lambda m: _ev(m).__setitem__("on_s", float("nan")), "segment 0 event 0 on_s"),
    "inf gate_s": (lambda m: _ev(m).__setitem__("gate_s", float("inf")),
                   "segment 0 event 0 gate_s"),
    "-inf on_s": (lambda m: _ev(m, 1, 1).__setitem__("on_s", float("-inf")),
                  "segment 1 event 1 on_s"),
    "nan segment_silence_s": (lambda m: m["timeline"].__setitem__("segment_silence_s",
                                                                    float("nan")),
                              "segment_silence_s"),
    # the same class, one step over
    "integral float offset_samples": (lambda m: _seg(m).__setitem__("offset_samples", 657_556.0),
                                      "segment 1 offset_samples"),
    "string samples": (lambda m: _seg(m, 0).__setitem__("samples", "647956"),
                       "segment 0 samples"),
    "bool offset_samples": (lambda m: _seg(m, 0).__setitem__("offset_samples", False),
                            "segment 0 offset_samples"),
    "missing on_s": (lambda m: _ev(m, 1, 1).pop("on_s"), "segment 1 event 1 on_s"),
    "missing offset_samples": (lambda m: _seg(m).pop("offset_samples"),
                               "segment 1 offset_samples"),
    "missing midi_events": (lambda m: _seg(m).pop("midi_events"), "segment 1 midi_events"),
    "null gate_s": (lambda m: _ev(m).__setitem__("gate_s", None), "segment 0 event 0 gate_s"),
    "bool gate_s": (lambda m: _ev(m).__setitem__("gate_s", True), "segment 0 event 0 gate_s"),
    # finite, but times 48000 overflows to inf and round() raises OverflowError
    "huge on_s": (lambda m: _ev(m).__setitem__("on_s", 1e308), "segment 0 event 0 on_s"),
    "event is not an object": (lambda m: _seg(m)["midi_events"].__setitem__(0, [0.1, 0.6]),
                               "segment 1 event 0"),
    "midi_events is not a list": (lambda m: _seg(m).__setitem__("midi_events", {"on_s": 13.6}),
                                  "segment 1 midi_events"),
    "segment is not an object": (lambda m: m["timeline"]["segments"].__setitem__(1, 657_556),
                                 "segment 1"),
    "segments is not a list": (lambda m: m["timeline"].__setitem__("segments",
                                                                   {"0": _seg(m, 0)}),
                               "segments"),
    "timeline is not an object": (lambda m: m.__setitem__("timeline", []), "timeline"),
    "missing segment_silence_s": (lambda m: m["timeline"].pop("segment_silence_s"),
                                  "segment_silence_s"),
}


def _run_map(tmp_path, m):
    p = tmp_path / "manifest.json"
    p.write_text(json.dumps(m))            # json.dumps writes NaN/Infinity literals
    d = _write(tmp_path, _rows(M5A_ON, M5A_OFF))
    return cps.main(["--manifest", str(p), f"run={d}"])


def test_the_clean_map_passes_beside_the_malformed_ones(tmp_path):
    """The control beside the controls: the same rewritten-manifest path and
    the same log PASS when nothing is wrong with the map."""
    assert _run_map(tmp_path, json.loads(M5A.read_text())) == 0


@pytest.mark.parametrize("name", sorted(MALFORMED_MAPS))
def test_a_malformed_timing_map_is_refused_not_judged(tmp_path, capsys, name):
    m = json.loads(M5A.read_text())
    MALFORMED_MAPS[name][0](m)
    assert _run_map(tmp_path, m) == 2
    out = capsys.readouterr().out
    assert out.startswith("REFUSED: ") and "PASS" not in out and "FAIL" not in out


@pytest.mark.parametrize("name", sorted(MALFORMED_MAPS))
def test_the_refusal_is_raised_by_the_map_and_names_the_field(name):
    """Not refused by accident further down: an empty `midi_events` used to be
    caught only because the log then held too many gates, and a bool `samples`
    only because 1 sample cannot hold an event. The map check itself must
    refuse, and say which field."""
    m = json.loads(M5A.read_text())
    mutate, where = MALFORMED_MAPS[name]
    mutate(m)
    with pytest.raises(cps.Refused) as exc:
        cps.targets(m)
    assert where in str(exc.value), str(exc.value)


def test_an_unforeseen_checker_exception_is_refused_not_failed(tmp_path, monkeypatch, capsys):
    """The backstop behind the schema checks: an exception nobody anticipated
    must not leave main() as Python's exit 1, the status FAIL uses."""
    def boom(*_a, **_k):
        raise IndexError("synthetic")
    monkeypatch.setattr(cps, "judge", boom)
    assert _run(tmp_path, _rows(M5A_ON, M5A_OFF)) == 2
    assert "REFUSED: checker error, not a verdict: IndexError: synthetic" in capsys.readouterr().out


def test_a_manifest_that_is_not_an_object_is_refused(tmp_path):
    p = tmp_path / "manifest.json"
    p.write_text("[1, 2, 3]\n")
    d = _write(tmp_path, _rows(M5A_ON, M5A_OFF))
    assert cps.main(["--manifest", str(p), f"run={d}"]) == 2


# ---- the scheduler, end to end through the bench's link timing ------------

def _log_from_script(writes):
    sys.path.insert(0, str(ROOT / "rtl-sketch"))
    import tb_top_bx_timing as link
    frames = link.landing_frames([w[0] for w in writes])
    return [[f, w[1], w[2], w[3], w[4], f] for f, w in zip(frames, writes)]


@pytest.mark.parametrize("manifest", [M5A, M5B])
@pytest.mark.parametrize("kwargs", [
    {}, {"saw_drive": 0.35},
    {"saw_cutoff_hz": 20_000, "saw_volume_correction_db": 5.22576},
])
def test_the_scheduled_phrase_lands_on_the_manifest(tmp_path, manifest, kwargs):
    sys.path.insert(0, str(ROOT / "rtl-sketch"))
    import verify_synth_top as top
    writes, _tail, _rep = top.m5a_script(str(manifest), **kwargs)
    assert _run(tmp_path, _log_from_script(writes), manifest) == 0


@pytest.mark.parametrize("kwargs,expected_on", [
    # The three rows the published receipts recorded, first event aligned.
    ({"saw_cutoff_hz": 20_000, "saw_volume_correction_db": 5.22576}, [0, -11, -16, -27]),
    ({"saw_drive": 0.35}, [0, -11, -11, -22]),
    ({"saw_drive": 0.35, "legacy_margin": 22}, [0, -17, -23, -40]),
])
def test_the_legacy_relative_schedule_reproduces_the_receipts_and_is_rejected(
        tmp_path, kwargs, expected_on):
    sys.path.insert(0, str(ROOT / "rtl-sketch"))
    import verify_synth_top as top
    writes, _tail, _rep = top.m5a_script(str(M5A), schedule="legacy-relative", **kwargs)
    rows = _log_from_script(writes)
    # The receipts were taken by the previous checker: first event aligned,
    # against the duration + silence cursor (0.1, 5.7, 13.8 and 19.4 s).
    on = [r[0] for r in rows if r[3] == A_ON]
    cursor = [4_800, 273_600, 662_400, 931_200]
    assert [a - c - (on[0] - cursor[0]) for a, c in zip(on, cursor)] == expected_on
    d = _write(tmp_path, rows)
    res = cps.judge(cps.targets(json.loads(M5A.read_text())), cps.read_log(d))
    assert res["verdict"] == "FAIL"
    assert res["worst_early_frames"] < 0 or res["lead_in_frames"] != 0
    assert cps.main(["--manifest", str(M5A), f"run={d}"]) == 1


# ---- the committed real-RTL receipts ---------------------------------------
#
# docs/scorecard/m5-schedule-372/ holds the bench's own write logs from the
# full M5A and M5B phrases on real RTL, SPI pins to I2S pins: the absolute
# schedule with and without the saw overrides, and the legacy-relative
# control. The pins are a referent the scheduler cannot agree with by
# construction. Every frame is checked against the hand-derived constants at
# the top of this file, never against anything the scheduler computed.
#
# What defeats this (rule 8): a write log written by hand at the same frames
# would pass. The test cannot tell a real bench log from a synthetic one; it
# binds the checker to the receipts, and the receipts to the hand arithmetic.

RECEIPTS = ROOT / "docs/scorecard/m5-schedule-372"


@pytest.mark.parametrize("name,manifest,on,off,n_writes", [
    ("m5a-absolute", M5A, M5A_ON, M5A_OFF, 61),
    ("m5a-saw-drive-0.35", M5A, M5A_ON, M5A_OFF, 73),
    ("m5a-saw-cutoff-20khz", M5A, M5A_ON, M5A_OFF, 67),
    ("m5b-absolute", M5B, M5B_ON, M5B_OFF, 61),
    ("m5b-saw-cutoff-20khz", M5B, M5B_ON, M5B_OFF, 67),
])
def test_the_real_rtl_receipts_land_every_gate_on_the_hand_derived_frames(
        name, manifest, on, off, n_writes):
    d = RECEIPTS / name
    rows = cps.read_log(d)                   # refuses if applied != predicted
    assert len(rows) == n_writes
    assert [r[0] for r in rows if r[3] == A_ON] == on
    assert [r[0] for r in rows if r[3] == A_OFF] == off
    recorded = json.loads((d / "m5-schedule.json").read_text())
    assert recorded["applied_on_frames"] == on and recorded["applied_off_frames"] == off
    assert cps.main(["--manifest", str(manifest), f"run={d}"]) == 0


def test_the_real_rtl_legacy_control_is_rejected_at_the_predicted_offsets():
    d = RECEIPTS / "m5a-legacy-relative"
    rows = cps.read_log(d)                   # the link itself was exact: 61 of 61
    assert len(rows) == 61
    res = cps.judge(cps.targets(json.loads(M5A.read_text())), rows)
    assert res["verdict"] == "FAIL"
    # the no-override row of docs/scorecard/mono-m5a-policy.md, written from
    # the link timing model before this run was taken
    assert res["gate_on_offset_frames"] == [55, 50, 91, 86]
    assert res["gate_off_offset_frames"] == [53, 48, 89, 84]
    assert res["lead_in_frames"] == 55
    assert res["gate_length_error_frames"] == [-2, -2, -2, -2]
    assert cps.main(["--manifest", str(M5A), f"run={d}"]) == 1


def test_run_directory_is_literal_even_when_a_passing_sibling_matches(tmp_path):
    legacy = tmp_path / "take[1]"
    absolute = tmp_path / "take1"
    for dest, source in [(legacy, "m5a-legacy-relative"), (absolute, "m5a-absolute")]:
        dest.mkdir()
        shutil.copy(next((RECEIPTS / source).glob("top_wrs_*.txt")), dest)

    out = tmp_path / "receipt.json"
    assert cps.main(["--manifest", str(M5A), f"legacy={legacy}", "--out", str(out)]) == 1
    result = json.loads(out.read_text())["legacy"]
    assert result["gate_on_offset_frames"] == [55, 50, 91, 86]
    assert result["gate_off_offset_frames"] == [53, 48, 89, 84]


def test_unwritable_receipt_refuses_without_announcing_a_verdict(tmp_path, capsys):
    args = ["--manifest", str(M5A), f"absolute={RECEIPTS / 'm5a-absolute'}"]
    assert cps.main([*args, "--out", str(tmp_path)]) == 2  # a directory cannot be written as a file
    diagnostic = capsys.readouterr().out
    assert "REFUSED" in diagnostic and str(tmp_path) in diagnostic
    assert "PASS" not in diagnostic


def test_duplicate_run_labels_cannot_hide_a_failed_run_in_the_receipt(tmp_path, capsys):
    legacy = RECEIPTS / "m5a-legacy-relative"
    absolute = RECEIPTS / "m5a-absolute"
    receipt = tmp_path / "receipt.json"
    args = ["--manifest", str(M5A), "--out", str(receipt)]

    assert cps.main([*args, f"legacy={legacy}", f"absolute={absolute}"]) == 1
    previous = receipt.read_bytes()
    assert {label: result["verdict"] for label, result in json.loads(previous).items()} == {
        "legacy": "FAIL", "absolute": "PASS",
    }
    capsys.readouterr()

    assert cps.main([*args, f"same={legacy}", f"same={absolute}"]) == 2
    assert capsys.readouterr().out == "REFUSED: duplicate run label 'same'\n"
    assert receipt.read_bytes() == previous


def test_timing_map_refusal_reaches_the_shared_handler():
    with pytest.raises(refusal.Refused, match="timeline"):
        cps.targets({})


def test_the_two_simulators_wrote_the_same_smoke_log():
    a = cps.read_log(RECEIPTS / "smoke-absolute")
    assert a == cps.read_log(RECEIPTS / "smoke-absolute-verilator")
    assert len(a) == 61
