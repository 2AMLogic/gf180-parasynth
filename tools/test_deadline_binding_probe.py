"""The simulator-free parts of tools/deadline_binding_probe.py: its perturbations
land where they say, its verdict table has no false green (#443), and a `--only`
subset cannot reach an exit status without its control (#2336)."""
import json
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import deadline_binding_probe as p  # noqa: E402
import exit_contract  # noqa: E402

vd = p.vd


def _cmds():
    return vd.SPI_SCENARIOS["stress-saw"](False)[0]


def test_each_probe_changes_what_it_claims_and_the_binding_predicts_it():
    cur = _cmds()
    rows = p.base_rows()
    rec = json.load(open(os.path.join(p.ROOT, "docs", "deadline", "runs", p.RECORD + ".json")))
    want = {"drum-426": "drum-values", "drum-all-params": "drum-values", "drum-env-ctl": "drum-values",
            "voice-inc": "refused"}
    assert set(want) == set(p.PROBES)
    for name in p.PROBES:
        pert, expect = p.perturb(cur, name)
        changed = [(a, b) for a, b in zip(cur, pert) if a != b]
        assert changed and len(pert) == len(cur), name
        drum_only = all(a[2] == vd.SEC_D and a[3] != vd.dx.A_STOPS for a, _ in changed)
        assert drum_only == (name != "voice-inc") and expect == (name == "voice-inc"), name
        assert vd.stimulus_binding(cur, pert, sched_rows=rows, record=rec)[0] == want[name], name
    assert len([1 for a, b in zip(cur, p.perturb(cur, "drum-426")[0]) if a != b]) == 2


def test_the_verdict_table_has_no_false_green():
    base = [{"frame": 0, "strobe": 200}]
    moved = [{"frame": 0, "strobe": 201}]
    assert p.classify("drum-values", base, base, False)[0] == 0
    assert p.classify("drum-values", base, moved, False)[0] == 1          # false admission
    assert p.classify("identical", base, moved, False)[0] == 1
    assert p.classify("refused", base, moved, True)[0] == 0
    assert p.classify("refused", base, base, False)[0] == 0               # conservative
    assert p.classify("refused", base, base, True)[0] == 2                # a control that did not bite
    assert p.classify("drum-values", base, [], False)[0] == 2             # no trace, no verdict


def _only(names):
    return [a for n in names for a in ("--only", n)]


def _touch(*_a, **_k):
    raise AssertionError("the pool or the simulator was touched")


class _InlinePool:
    """Stands in for the ProcessPoolExecutor and runs `run_one` in-process."""

    def __init__(self, max_workers=None):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def map(self, fn, names):
        return [fn(n) for n in names]


def _stub_pool(monkeypatch, seen):
    def run_one(name):
        seen.append(name)
        return dict(probe=name, binding="stub", expect_moves=name == "voice-inc", status=0, verdict="stub",
                    frames=0, frames_differing=0, worst_sample_slack=None, missed=None, strobe_range=None)
    monkeypatch.setattr(p, "run_one", run_one)
    monkeypatch.setattr(p, "ProcessPoolExecutor", _InlinePool)


@pytest.mark.parametrize("names", [
    ["drum-426"],
    ["drum-env-ctl"],
    ["drum-426", "drum-all-params", "drum-env-ctl"],      # every probe but the control
])
def test_a_subset_without_the_control_is_refused_before_anything_runs(names, monkeypatch, capsys):
    """#2336. `voice-inc` is the perturbation that must move the schedule; without
    it, "admitted, schedule identical" on the other rows is not evidence, so the
    run must say so rather than exit 0 with a verdict printed. Red on the code as
    merged: `--only drum-426` reached the pool."""
    monkeypatch.setattr(p, "run_one", _touch)
    monkeypatch.setattr(p, "ProcessPoolExecutor", _touch)
    rc = p.main(_only(names))
    out = capsys.readouterr().out
    assert rc == exit_contract.REFUSED
    assert "REFUSED" in out and "voice-inc" in out


@pytest.mark.parametrize("names", [
    ["voice-inc"],                                        # the documented control-only run
    ["voice-inc", "voice-inc"],                           # repeated
    ["drum-426", "voice-inc"],                            # the control beside others
    ["voice-inc", "drum-426", "voice-inc"],               # repeated, and not last
    list(p.PROBES),                                       # what no --only selects
])
def test_the_control_check_passes_whenever_voice_inc_is_among_the_names(names):
    assert p.missing_control(names) is None


def test_missing_control_names_the_control_and_how_to_add_it():
    why = p.missing_control(["drum-426", "drum-all-params"])
    assert why and "voice-inc" in why


@pytest.mark.parametrize("argv, want", [
    (_only(["drum-426", "voice-inc"]), ["drum-426", "voice-inc"]),
    (_only(["voice-inc"]), ["voice-inc"]),
    ([], list(p.PROBES)),
])
def test_a_subset_with_the_control_and_the_default_run_are_not_refused(argv, want, monkeypatch, capsys, tmp_path):
    """Rule 8: the guard must not refuse a legal run, and must not keep it from
    the pool. Nothing is simulated: the pool runs `run_one` in-process."""
    seen = []
    _stub_pool(monkeypatch, seen)
    out = tmp_path / "probe.json"
    rc = p.main([*argv, "--json", str(out)])
    assert rc == exit_contract.PASS and seen == want
    assert [r["probe"] for r in json.load(open(out))] == want
    assert "REFUSED" not in capsys.readouterr().out


def test_history_mode_is_not_subject_to_the_control_rule(monkeypatch, capsys):
    monkeypatch.setattr(p, "history", lambda a, b: {"stub": [a, b]})
    monkeypatch.setattr(p, "run_one", _touch)
    monkeypatch.setattr(p, "ProcessPoolExecutor", _touch)
    rc = p.main(["--history", "A", "B", *_only(["drum-426"])])
    assert rc == exit_contract.PASS
    assert json.loads(capsys.readouterr().out) == {"stub": ["A", "B"]}
