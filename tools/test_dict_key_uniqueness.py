"""tools/test_dict_key_uniqueness.py -- #2237, the census after #2222's fourteen.

A dict built keyed by ONE record field -- `{r["id"]: r for r in rows}` -- keeps
the LAST of a repeated key and never the other, with no message. #2222 guards
its fourteen sites; this file covers the fourteen the wider census found beside
them, and the constant producers those builds read.

Per site exactly one of two things is true, and this file says which:

  * the build now REFUSES a repeated key, and carries here the injected input
    (one key twice) that was silent before the fix and is a refusal now, beside
    the disjoint control that nothing is refused on distinct keys; or
  * the build is annotated instead -- last-wins is harmless or intended, or the
    key is unique by construction -- and what the annotation rests on is PINNED
    here, so editing the producer breaks the annotation's premise visibly.

Not here: `tools/r1_harvest.py`'s guard, whose control lives in
tools/test_r1_harvest.py, because tools/r1_harvest_controls.py (`make
controls`) can only prove a test in that file red.
"""
from __future__ import annotations

import copy
import json
import pathlib
import re
import subprocess
import sys
from types import SimpleNamespace

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
for _ in ("tools", "tools/probes", "model", "fpga"):
    sys.path.insert(0, str(ROOT / _))

import ladder_headroom as lh                                     # noqa: E402
import measure_repeatability as mr                               # noqa: E402
import run_controls                                              # noqa: E402
import r1_release_trials as r1t                                  # noqa: E402
import discrimination_run as dr                                  # noqa: E402
import measure_mac_midi_latency as mml                           # noqa: E402
import performance_suite as ps                                   # noqa: E402


# ---------------------------------------------------------------------------
# the pin's instrument
# ---------------------------------------------------------------------------
def repeated(keys):
    """(key, count) for every key that occurs more than once, in order of first
    occurrence. Keys compare as dict keys do: 1, 1.0 and True are one key."""
    count, first = {}, {}
    for k in keys:
        count[k] = count.get(k, 0) + 1
        first.setdefault(k, len(first))
    return sorted(((k, n) for k, n in count.items() if n > 1), key=lambda kn: first[kn[0]])


@pytest.mark.parametrize("keys,want", [
    ([], []),
    (["a"], []),
    (["a", "b", "a", "a"], [("a", 3)]),          # the count is in the answer
    ([36, 43, 36], [(36, 2)]),                   # non-string keys
    ([1, 1.0, True], [(1, 3)]),                 # equal across types is one dict key
])
def test_repeated_names_each_repeated_key_with_its_count(keys, want):
    assert repeated(keys) == want


# ---------------------------------------------------------------------------
# constant / spec producers: pinned unique (the builds reading them are annotated)
# ---------------------------------------------------------------------------
def _permitted_difference_case_ids():
    import permitted_differences as pd
    return [c.cid for c in pd.CASES]


PRODUCERS = [
    ("permitted_differences.CASES cids (five builds read them)", _permitted_difference_case_ids),
    ("performance_suite.phrases() names (seven fixed phrases)", lambda: list(ps.phrases())),
]


@pytest.mark.parametrize("name,producer", PRODUCERS, ids=[n for n, _ in PRODUCERS])
def test_pinned_producer_holds_each_key_once(name, producer):
    """The annotated builds (`permitted_differences.py` CASE_BY_ID / pair_margins /
    false-alarm tables, `noise_fixture_duration.py` by_id and rows,
    `performance_suite.py` phrases) key by these. Distinct today, so nothing
    is collapsed today; this fails the day a duplicate is added."""
    assert repeated(producer()) == [], f"{name}: {repeated(producer())}"


@pytest.mark.parametrize("name,producer", PRODUCERS, ids=[n for n, _ in PRODUCERS])
def test_control_the_pin_goes_red_on_a_duplicate_appended_to_a_copy(name, producer):
    """The pin's own control (#2237): a copy of the constant with one id
    appended again is reported, naming the id and its count. A pin that could
    not go red would be decoration."""
    keys = producer()
    assert keys, name
    assert repeated(keys + [keys[0]]) == [(keys[0], 2)]
    assert repeated(producer()) == [], "the copy leaked into the module's constant"


def test_the_bass_reference_phrase_holds_note_36_at_events_0_and_2():
    """What the two `diagnose_m1a_harmonic_phase.py` annotations rest on, pinned
    because the Curator's proposed pin ("EVENTS notes are distinct") is false on
    today's data: the phrase is (36, 43, 36). With note 36 twice, `incs` is
    harmless (a function of the note alone) and `drift` keeps event 2's reading
    of note 36 for both -- last-wins, by the per-note model's design. A change
    to this sequence re-opens both annotations."""
    import diagnose_m1a_harmonic_phase as d
    assert [e["note"] for e in d.EVENTS] == [36, 43, 36]


# ---------------------------------------------------------------------------
# model/ladder_headroom.py -- frozen_reference_tracking
# ---------------------------------------------------------------------------
def _profile(tmp_path, rows):
    p = tmp_path / "profile.json"
    p.write_text(json.dumps({"tracking-x": rows}))
    return str(p)


ROW = {"f_osc": 99.0, "rms": -20.0, "res": 1.0}


def test_frozen_reference_tracking_refuses_a_want_hz_the_rows_hold_twice(tmp_path):
    """`ratio` keyed the frozen tracking rows by want_hz blind, so of two rows at
    one want_hz only the later's f_osc/want_hz was read and the earlier never
    mentioned -- in a profile that is never re-rendered, so nothing downstream
    would ever see the dropped row. The refusal names the key and its count."""
    rows = [dict(ROW, want_hz=100.0), dict(ROW, want_hz=200.0), dict(ROW, want_hz=100.0, f_osc=50.0)]
    with pytest.raises(lh.Refused, match=r"100\.0.*\b2\b"):
        lh.frozen_reference_tracking("x", _profile(tmp_path, rows))


def test_frozen_reference_tracking_counts_three_and_reads_an_int_and_a_float_as_one_key(tmp_path):
    """The count is the row count, not "2"; and 100 and 100.0 are ONE dict key,
    so a build keyed blind would have collapsed them -- the guard does too."""
    rows = [dict(ROW, want_hz=100), dict(ROW, want_hz=100.0), dict(ROW, want_hz=100)]
    with pytest.raises(lh.Refused, match=r"\b100\b.*\b3\b"):
        lh.frozen_reference_tracking("x", _profile(tmp_path, rows))


def test_frozen_reference_tracking_refuses_nothing_on_distinct_rows_and_on_the_committed_profile(tmp_path):
    """Disjoint control: distinct rows build the three-way profile, and the
    committed profile both audits read builds for both devices with one ratio
    per cut."""
    rows = [dict(ROW, want_hz=100.0), dict(ROW, want_hz=200.0), dict(ROW, want_hz=400.0)]
    got = lh.frozen_reference_tracking("x", _profile(tmp_path, rows))
    assert got["cuts"] == [100.0, 200.0, 400.0] and sorted(got["ratio"]) == got["cuts"]
    for device in ("surge-huov", "ours"):
        got = lh.frozen_reference_tracking(device)
        assert len(got["ratio"]) == len(got["cuts"]) > 0, device


# ---------------------------------------------------------------------------
# tools/measure_repeatability.py -- loop_compare
# ---------------------------------------------------------------------------
def _take_for(metric):
    return {"metrics": {metric: {"units": "x", "loops": 1, "strikes_refused": 0,
                                 "pairwise_abs_diff_median_of_loops": 0.0014}}}


def _committed_results():
    return json.loads((ROOT / "docs" / "bd-repeatability-results.json").read_text(encoding="utf-8"))


def test_loop_compare_refuses_a_metric_the_verdict_rows_hold_twice(tmp_path):
    """`tols` keyed the verdict rows by metric blind, so of two rows for one
    metric only the later's tolerance was read: the comparison against the
    published tolerance would silently be against a number nobody published."""
    res = _committed_results()
    first = res["verdicts"]["rows"][0]
    twin = copy.deepcopy(first)
    twin["tolerance"] = (twin["tolerance"] or 0.0) + 123.0          # later, and wrong
    res["verdicts"]["rows"] = res["verdicts"]["rows"] + [twin]
    path = tmp_path / "results.json"
    path.write_text(json.dumps(res))
    with pytest.raises(mr.Refused, match=rf"{re.escape(first['metric'])}.*\b2\b"):
        mr.loop_compare(_take_for(first["metric"]), path)


def test_loop_compare_reads_the_committed_verdict_rows_unchanged(tmp_path):
    """Disjoint control: the committed results build the tolerance table with
    one row per metric, and nothing is refused on them."""
    res = _committed_results()
    assert repeated([r["metric"] for r in res["verdicts"]["rows"]]) == []
    metric = res["verdicts"]["rows"][0]["metric"]
    out = mr.loop_compare(_take_for(metric), ROOT / "docs" / "bd-repeatability-results.json")
    by = {r["metric"]: r["tolerance"] for r in res["verdicts"]["rows"]}
    assert out[metric]["tolerance"] == by[metric]


# ---------------------------------------------------------------------------
# tools/run_controls.py -- run_specs
# ---------------------------------------------------------------------------
def _passes(cmd, timeout=None):
    return {"state": run_controls.PASS, "rc": 0, "out": "", "secs": 0.0}


def test_run_specs_refuses_a_baseline_id_declared_twice():
    """`base_index` keyed the baselines by group blind, so of two baselines of
    one group a mutant that had to be skipped named the LATER one's result as
    its clean baseline. `validate()` refuses the duplicate, but only `main()`
    runs it: `run_specs` is public, with an injectable runner, and reached the
    build without it."""
    specs = run_controls.parse(["@baseline=g true 0", "@baseline=g true 0", "@after=g true 1"])
    with pytest.raises(run_controls.Refused, match=r"'g'.*\b2\b"):
        run_controls.run_specs(specs, runner=_passes, serial=True)


def test_run_specs_runs_distinct_groups(tmp_path):
    """Disjoint control: one baseline per group runs every spec and refuses
    nothing."""
    specs = run_controls.parse(["@baseline=g true 0", "@baseline=h true 1", "@after=g true 2"])
    out = run_controls.run_specs(specs, runner=_passes, serial=True)
    assert [r["state"] for r in out] == ["PASS"] * 3


# ---------------------------------------------------------------------------
# tools/r1_release_trials.py -- check
# ---------------------------------------------------------------------------
def _receipt(controls):
    return {"trial": {"id": "T-DEADLINE", "mode": "sim", "candidate": "baseline"},
            "identities": {"source": {"head": "0123456789"}, "integration": {"origin_main": "abc"}},
            "verdict": "PASS", "verdict_reasons": [], "execution": {"status": "ran"},
            "children": [], "controls": controls}


def _checked(tmp_path, monkeypatch, controls):
    receipt = tmp_path / "receipt.json"
    receipt.write_text(json.dumps(_receipt(controls)))
    # the judged tree's checker says VALID -- it may predate #283's multiplicity
    # comparison -- so the refusal below is the guard's own, not the checker's
    monkeypatch.setattr(r1t.subprocess, "run",
                        lambda *a, **k: subprocess.CompletedProcess(a[0], 0, "ok", ""))
    return r1t.check(tmp_path, "python", str(receipt))


def test_check_reports_a_control_id_the_receipt_lists_twice(tmp_path, monkeypatch):
    """`controls` keyed the receipt's controls by id blind, so a forged receipt
    listing one control id twice -- not caught, then caught -- summarised as a
    valid PASS with ONE control, CAUGHT (measured on origin/main @ 7314c2c9:
    `{'late160': True}`). `main()` reports this through the `problems` it
    already reads for a receipt it cannot check."""
    out = _checked(tmp_path, monkeypatch, [{"id": "late160", "caught": False},
                                           {"id": "late160", "caught": True}])
    assert out["valid"] is False and out["verdict"] is None, out
    assert any(re.search(r"late160.*\b2\b", p) for p in out["problems"]), out
    assert "controls" not in out, "a table that cannot be read was summarised anyway"


def test_check_reads_distinct_control_ids(tmp_path, monkeypatch):
    """Disjoint control: distinct ids are summarised, each by its own caught."""
    out = _checked(tmp_path, monkeypatch, [{"id": "late160", "caught": True},
                                           {"id": "stale", "caught": False}])
    assert out["valid"] is True and out["verdict"] == "PASS"
    assert out["controls"] == {"late160": True, "stale": False}


# ---------------------------------------------------------------------------
# fpga/measure_mac_midi_latency.py -- Probe.analyse
# ---------------------------------------------------------------------------
def _group(gid, kind="note"):
    return SimpleNamespace(gid=gid, kind=kind, receipt=None, t=0.0)


def _probe(groups):
    """A Probe over a session that already holds `groups`, without running one:
    `analyse()` reads only these attributes before the group table."""
    p = mml.Probe.__new__(mml.Probe)
    p.s = SimpleNamespace(groups=groups, stats={"superseded": 0, "refused": {}, "deadline_misses": 0,
                                                "reanchors": 0, "pushed_events": 0})
    p.sim = SimpleNamespace(writes=[], errors=[])
    p.sent, p.value_t, p.outcomes, p.receipts, p.map_err, p.stalled = [], {}, [], [], [], []
    return p


def test_analyse_refuses_a_gid_the_session_assigned_to_two_groups():
    """`groups` keyed the session's groups by gid blind, so were two groups to
    share a gid every packet of either would be attributed to the later one:
    a latency read against the wrong group's receipt time. `midi_session`
    assigns gid from a counter, so this is an invariant of the session asserted
    where its consumer is -- a bug if it ever fires, so a crash, not REFUSED."""
    with pytest.raises(RuntimeError, match=r"gid 0\b.*\b2\b"):
        _probe([_group(0), _group(0, "cc")]).analyse()


def test_analyse_reads_groups_with_distinct_gids():
    """Disjoint control: distinct gids build the table and the analysis returns."""
    out = _probe([_group(0), _group(1, "cc")]).analyse()
    assert out["offered"] == 0 and out["accounting"] == {}


# ---------------------------------------------------------------------------
# model/discrimination_run.py -- _law_measurements
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("laws,want", [
    ({"_meas.ab": 1, "_measXab": 2}, {"ab": 1}),
    ({"_meas_ab": 1, "_measXab": 2}, {}),
    ({"BD.decay_tau": 9, "_meas.BD.decay_tau": [1]}, {"BD.decay_tau": [1]}),
    ({}, {}),
])
def test_law_measurements_keys_each_measurement_once(laws, want):
    """`{k[6:]: v for k in laws if k.startswith("_meas")}` filtered on five
    characters and stripped six, so `_meas.ab` and `_measXab` both passed and
    both keyed "ab": the later measurement replaced the earlier in the record.
    `fit_laws` writes every measurement as `_meas.<name>` (a dot), so the
    prefix is the whole six characters and the strip is injective on what it
    admits -- `laws` is a dict, so its keys are distinct. The issue's literal
    pair (underscore) is admitted by neither form and keys nothing."""
    assert dr._law_measurements(laws) == want
