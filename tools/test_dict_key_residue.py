"""tools/test_dict_key_residue.py -- #2332, the sites the #2243 census left
data-driven, each with the one thing that is true of it.

#2243 (closing #2237) disposed of fourteen single-key dict builds -- `{r["id"]:
r for r in rows}`, which keeps the LAST of a repeated key and never the other,
with no message -- and named the residue it did not touch. This file is that
residue's record: per site, either the control that was red before the build
refused (each lives beside its module, in its module's own test file, where the
module's fixtures are) or, for a site annotated because last-wins is harmless
or the key is unique by construction, the pin on what the annotation rests on,
with the control that the pin can go red.

The annotated sites, and what each rests on:

  r0_capture.py (3 builds)        check_session refuses a repeated take id, and
                                  analyse runs it before any result exists
  tom_distortion.py PROPERTIES    a literal tuple of distinct defs, every name
                                  starting `prop_` -- the strip is the whole prefix
  reference_movement.py           _INJECTED_TAGS: a literal pair, distinct first words
  gate_calibrate.py               GROUP_NAMES: a literal triple, distinct
  refusal_candidate_trace.py      _brief is lossy by design; the wrap plan's
                                  one bucket per module is filled by the loop after
  refusal_candidate_traces_noexcept.py   TRACES ids, unique by an import-time assert
                                  (refusal_candidate_traces.py, the plural module)
  estimator_refusal_census.py    _by_info: one ModInfo per indexed path (pin in
                                  tools/test_estimator_refusal_census.py)

tools/dict_build_census.py --check carries the census itself: a site nobody has
disposed of fails `make verify`.
"""
from __future__ import annotations

import json
import pathlib
import shutil
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
for _ in ("tools", "tools/probes", "model"):
    sys.path.insert(0, str(ROOT / _))

import dict_build_census as dbc                               # noqa: E402
import gate_calibrate as gc                                   # noqa: E402
import r0_capture as rc                                       # noqa: E402
import reference_movement as rm                               # noqa: E402
import refusal_candidate_trace as rct                         # noqa: E402  (the engine: _brief, run_child)
import refusal_candidate_traces as plan                       # noqa: E402  (the #1576 plan: TRACES)
import refusal_candidate_traces_noexcept as nox               # noqa: E402
import tom_distortion as td                                   # noqa: E402

repeated = dbc.repeated


# ---------------------------------------------------------------------------
# tools/probes/tom_distortion.py -- PROPERTIES: the strip is injective
# ---------------------------------------------------------------------------
def _property_fns():
    return list(td.PROPERTIES.values())


def test_properties_keys_are_each_functions_name_minus_prop_():
    """`{f.__name__[5:]: f}` over a literal tuple: every key is its own
    function's name with `prop_` gone, and the table holds one entry per
    function -- nothing folded."""
    fns = _property_fns()
    assert [f.__name__[5:] for f in fns] == list(td.PROPERTIES)
    assert len(td.PROPERTIES) == len(fns) == 20, len(fns)


def test_every_property_name_starts_with_the_whole_stripped_prefix():
    """The `_meas.ab` / `_measXab` shape #2237 fixed: a fixed-width strip is
    injective only while every name agrees on the stripped characters. Every
    property is named `prop_<key>`, so `[5:]` removes exactly `prop_`."""
    names = [f.__name__ for f in _property_fns()]
    assert names and all(n.startswith("prop_") for n in names), names
    assert repeated(names) == [], repeated(names)


def test_control_a_name_without_the_underscore_would_fold_onto_its_twin():
    """What the prefix pin is worth: `prop_K1_x` and `propXK1_x` are two
    distinct functions whose names agree from the sixth character, so the
    blind build keys both `K1_x` and keeps the later. That is the shape, and
    the pin above is what rules it out on this tuple."""
    pair = ["prop_K1_x", "propXK1_x"]
    assert {n[5:] for n in pair} == {"K1_x"}
    assert repeated(pair) == [] and repeated([n[5:] for n in pair]) == [("K1_x", 2)]


def test_control_a_property_listed_twice_would_be_reported():
    """The instrument's own control: a copy of the tuple with one function
    appended again is named, with its count -- and the module's table is
    untouched by the copy."""
    fns = _property_fns()
    assert repeated([f.__name__ for f in fns + [fns[0]]]) == [(fns[0].__name__, 2)]
    assert len(td.PROPERTIES) == 20


# ---------------------------------------------------------------------------
# model/reference_movement.py -- the tag whose first word is the key
# ---------------------------------------------------------------------------
def test_the_two_injected_tags_begin_with_different_words():
    """`{k.split()[0]: v}` over `res`, whose keys are _INJECTED_TAGS' tags:
    a literal pair, and their first words differ, so the strip cannot fold
    one onto the other."""
    words = [tag.split()[0] for tag, _ in rm._INJECTED_TAGS]
    assert words == ["shipping", "injected"]
    assert repeated(words) == []


def test_control_two_tags_of_one_first_word_would_be_reported():
    tags = [tag for tag, _ in rm._INJECTED_TAGS]
    assert repeated([t.split()[0] for t in tags + ["shipping (4 Hz)"]]) == [("shipping", 2)]
    assert len(rm._INJECTED_TAGS) == 2


def test_stage_injected_files_each_result_under_its_tags_first_word(monkeypatch):
    """Through stage_injected itself, with rendering stubbed: the row it
    returns carries `shipping` and `injected`, the two words, and nothing
    else beyond the band edges."""
    def fake_process(self, x, cut_f, *a, **k):
        return [0.0] * len(x)
    monkeypatch.setattr(rm.LadderFx, "process", fake_process)
    rows = rm.stage_injected()
    assert rows and all(set(r) == {"lo", "hi", "shipping", "injected"} for r in rows)


# ---------------------------------------------------------------------------
# tools/gate_calibrate.py -- GROUP_NAMES over range(3)
# ---------------------------------------------------------------------------
def test_group_names_is_a_triple_of_distinct_names_one_per_group_index():
    """`{GROUP_NAMES[g]: ... for g in range(3)}`: unique while GROUP_NAMES
    holds three distinct names -- which is the literal it is. group_of()
    yields 0, 1 or 2, so each index names its own group."""
    assert gc.GROUP_NAMES == ("development", "calibration", "validation")
    assert repeated(gc.GROUP_NAMES) == []
    assert {gc.group_of(f"k{i}") for i in range(200)} <= {0, 1, 2}


def test_control_a_repeated_group_name_would_be_reported():
    assert repeated(gc.GROUP_NAMES + ("validation",)) == [("validation", 2)]


# ---------------------------------------------------------------------------
# tools/refusal_candidate_trace.py -- two builds, lossy by design
# ---------------------------------------------------------------------------
def test_brief_folds_two_keys_sharing_their_first_40_characters_and_keeps_nothing_else_either():
    """`_brief` keys a dict by `str(k)[:40]`: a brief to recognise a call by,
    never a record. Two keys agreeing on those characters read as one, the
    same as a 13th item is dropped and a nested dict is one line -- the brief
    claims nothing about what it folds, and this pins that it is lossy in
    exactly the way its comment says."""
    twin_a, twin_b = "x" * 40 + "a", "x" * 40 + "b"
    assert _brief_keys({twin_a: 1, twin_b: 2}) == ["x" * 40]
    assert _brief_keys({"a": 1, "b": 2}) == ["a", "b"]
    assert len(_brief_keys({f"k{i}": i for i in range(20)})) == 12
    assert rct._brief({"d": {"a": 1, "b": 2}})["d"] == "dict(2)"


def _brief_keys(value):
    return list(rct._brief(value))


class _FakeProc:
    pid, returncode = 0, 0

    def communicate(self, timeout=None):
        return "", ""


def test_two_wraps_of_one_module_both_reach_the_plan(tmp_path, monkeypatch):
    """`{"wrap": {w.split(".")[0]: [] for w in wrap}}` keys by module, so two
    wraps of one module make one bucket -- and the loop after the literal
    files every wrap entry under its module, so both functions reach the
    child's plan. Through run_child as it ships, with the child stubbed: the
    plan file is read back before the child would."""
    plans = []

    def popen(cmd, **kw):
        plans.append(json.loads(pathlib.Path(cmd[3]).read_text()))   # [python, HERE, follow, plan, ...]
        return _FakeProc()

    monkeypatch.setattr(rct.subprocess, "Popen", popen)
    run = {"entry": str(tmp_path / "x.py"), "argv": [], "root": str(tmp_path), "cwd": str(tmp_path)}
    (tmp_path / "x.py").write_text("")
    rec = rct.run_child(run, tmp_path / "work", ["m.f", "m.g", "n.h"])
    assert rec["verdict"] == "UNRESOLVED", rec        # the stub wrote no log: not a verdict
    assert plans[0]["wrap"] == {"m": ["f", "g"], "n": ["h"]}


# ---------------------------------------------------------------------------
# tools/refusal_candidate_traces_noexcept.py -- _by_id over TRACES
# ---------------------------------------------------------------------------
def test_traces_ids_are_distinct_and_by_id_holds_every_trace():
    """`_by_id` keys `base.TRACES` by id. Unique by construction: the producer
    asserts it on import (refusal_candidate_trace.py, `len({ids}) ==
    len(TRACES) == 37`), so a duplicate cannot be imported for this table to
    collapse. Read here independently of that assert."""
    assert nox.base is plan, "the plan noexcept reads is refusal_candidate_traces, not the engine"
    ids = [t["id"] for t in plan.TRACES]
    assert repeated(ids) == [] and len(nox._by_id) == len(ids) == 37
    assert len(nox.TRACES) == 7 and repeated([t["id"] for t in nox.TRACES]) == []


def test_control_a_trace_id_listed_twice_would_be_reported():
    ids = [t["id"] for t in plan.TRACES]
    assert repeated(ids + [ids[0]]) == [(ids[0], 2)]
    assert repeated(ids) == [], "the copy leaked into the module's constant"


# ---------------------------------------------------------------------------
# tools/r0_capture.py -- three tables keyed by take id
# ---------------------------------------------------------------------------
def _session_with_a_repeated_take_id(tmp_path):
    """A clean synthetic session, with `demo-2`'s row under `held-2`'s id too:
    two takes, one id."""
    clean = rc.synth_session(tmp_path / "clean")
    d = tmp_path / "twin"
    shutil.copytree(clean, d)
    s = json.loads((d / "session.json").read_text())
    ids = [tk["id"] for tk in s["takes"]]
    assert ids.count("held-2") == 1 and ids.count("held-1") == 1, ids
    for tk in s["takes"]:
        if tk["id"] == "held-2":
            tk["id"] = "held-1"
    (d / "session.json").write_text(json.dumps(s))
    return clean, d


def test_check_session_names_a_repeated_take_id(tmp_path):
    """What the annotation rests on, at its source: check_session refuses a
    repeated take id, naming it; and on the clean session it names none."""
    clean, twin = _session_with_a_repeated_take_id(tmp_path)
    manifest = rc.resolve_image(None, None, None)[0]
    s = json.loads((twin / "session.json").read_text())
    probs = rc.check_session(twin, s, manifest, synthetic_ok=True)
    assert probs == ["take id 'held-1' repeated"], probs
    s = json.loads((clean / "session.json").read_text())
    assert not [p for p in rc.check_session(clean, s, manifest, synthetic_ok=True) if "repeated" in p]


def test_analyse_refuses_a_repeated_take_id_before_any_coverage_table_exists(tmp_path):
    """Through analyse as it ships: the three coverage tables key `results`
    by take id, blind, and would fold two takes under one id -- the second
    take's release comparison read as the first's. check_session runs
    unconditionally inside analyse, before any result exists, so the record
    comes back REFUSED naming the id and carries no coverage table at all."""
    _, twin = _session_with_a_repeated_take_id(tmp_path)
    rec = rc.analyse(twin, allow_synthetic=True)
    assert rec["verdict"] == "REFUSED", rec["verdict"]
    assert any("take id 'held-1' repeated" in r for r in rec["reasons"]), rec["reasons"]
    assert "coverage" not in rec and rec["takes"] == []
