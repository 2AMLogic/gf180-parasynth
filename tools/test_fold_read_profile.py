"""Validation cases for tools/fold_read_profile.py (#2112).

The instrument answers one question -- what share of a run's wall time
`discrimination_features._read_at` accounts for -- and a wrong answer there
looks exactly like a right one: a share of 0 % reads as "negligible, close the
issue" whether the kernel is cheap or whether the wrapper was never the
function the fold called. So every control here is one of the two ways this
instrument can lie, fed to it on purpose:

  * it attributes time wrongly -- a deliberately slowed `_read_at` must come
    back DOMINANT, and the seconds it was slowed by must be seen where the
    wrapper says they are;
  * it answers about a run that is not the one asked about -- a suite that
    failed or collected nothing, a module whose `_read_at` was rebound under
    the wrapper, repeats that did not read the same things, a host too loaded
    to time on, a candidate table that no longer names every caller.

The two edge cases the issue names are here too: `taps <= 0` (the index-only
path, which reads but evaluates no kernel) and `taps = -1` (the legacy fold,
which never reaches `_read_at`) must each be counted for what they are and
refused as a stand-in for the kernel.

The live controls do not compare runs by elapsed time (#2392). Their first
version needed the slowed run's `_read_at` seconds to be 10x the clean run's,
and a hosted runner that stalled 0.5 s inside the first read of a CLEAN run
-- preemption, nothing more -- failed them at 8.2x, on a docs-only PR. Now a
spy under the wrapper counts every underlying read by its own walk of the
stack, and the wrapper's clock is the spy's counter: one second per read and
nothing else. What the wrapper booked is checked against what ran, exactly
and per caller, and each control runs once unstalled and once with that stall
put into its clean run by hand. Two defective wrappers -- one that repeats
nothing, one that books the first read only -- are fed to the same check to
show it refuses them.

The whole-suite timings are NOT measured here: this file runs the instrument
on workloads of about a second, on whatever host runs the suite. The
measurement #2112 is closed on is recorded in docs/fold-read-cost-2026-11-28/.
"""
from __future__ import annotations

import functools
import json
import os
import pathlib
import sys
import time
from unittest.mock import patch

import numpy as np
import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import fold_read_profile as P                                    # noqa: E402

FAMILY_FILE = "model/discrimination_features.py"
FOLD_TEST = P.Candidate("fold-test", "pytest",
                        ("model/discrimination_features.py", "-q", "-p", "no:cacheprovider",
                         "-k", "reduces_to_indexing"), FAMILY_FILE, True)


def _work(taps: int, repeats: int = 2):
    """A workload of the shipped `extra_features` at one tap width: `mpd`'s
    folds, `jitter`'s fold, and the CQT and multiscale columns beside them, so
    `_read_at` is a FRACTION of the run rather than the whole of it."""
    def run(reader):
        D = P.module()
        x = D._square(220.0, 44100)
        for _ in range(repeats):
            D.extra_features(x, 44100, taps)
    return run


def _call(cid: str, run) -> P.Candidate:
    return P.Candidate(cid, "call", run, FAMILY_FILE, True)


def _codes(problems: list) -> set[str]:
    return {code for code, _ in problems}


# ---- the controls: what ran is what was booked, on a clock the host cannot
# stretch ---------------------------------------------------------------------
READ_COST = 1.0        # the synthetic seconds one underlying read costs; nothing else costs any
STALL_S = 0.5          # #2392's baseline delay: one real stall inside a clean run's first read
ONE_TEST = dict(collected=1, passed=1, failed=0, errors=0, skipped=0)


class _Clock:
    """`time` as fold_read_profile sees it. `perf_counter` is a counter the
    spy advances by READ_COST per underlying read, so the seconds the wrapper
    books are the seconds of the reads it wrapped -- not what a busy host
    added around them. Everything else is the real `time` module."""

    def __init__(self):
        self.now, self.asked = 0.0, 0

    def perf_counter(self) -> float:
        self.asked += 1
        return self.now

    def __getattr__(self, name):
        return getattr(time, name)


def _caller(taps: int) -> str:
    """The row the wrapper books a read under -- `_fold_at`'s caller, at its
    tap width -- read from the stack by the function the wrapper called
    directly: the spy, or `_book` from a wrapper's `finally`. The wrapper is
    then two frames up, and its caller the one above that."""
    frame = sys._getframe(2).f_back
    caller = frame.f_code.co_name
    if caller == "_fold_at":
        back = frame.f_back
        caller = "_fold_at<-" + (back.f_code.co_name if back is not None else "?")
    return f"{caller}@{int(taps)}"


class _Spy:
    """Under the wrapper, over the real `_read_at`: counts every underlying
    read and its positions per caller, and advances the clock. It must be the
    function the wrapper calls directly, which `_caller` relies on: anything
    that would make a read slower still goes under it (the module's
    `_read_at`, which `Reader.install` wraps), never between the two. `stall`
    is slept once, on the first read: #2392's baseline delay, by hand."""

    def __init__(self, clock: _Clock, stall: float):
        self.clock, self.stall, self.stalled = clock, stall, False
        self.reads: dict[str, int] = {}
        self.positions: dict[str, int] = {}

    def under(self, real):
        @functools.wraps(real)
        def counted(x, pos, taps, _real=real):
            key = _caller(taps)
            self.reads[key] = self.reads.get(key, 0) + 1
            self.positions[key] = self.positions.get(key, 0) + int(np.size(pos))
            self.clock.now += READ_COST
            if self.stall and not self.stalled:
                self.stalled = True
                time.sleep(self.stall)                # the real `time`: the host's stall, by hand
            return _real(x, pos, taps)
        return counted


def _controlled(cand: P.Candidate, *, control: int = 0, stall: float = 0.0,
                timed=None) -> tuple[dict, _Spy]:
    """One run of `cand` through the real `profile`, the spy under every
    wrapper the run installs and the clock standing in for `time`. `timed`
    replaces `Reader._timed`: the negative controls' defective wrappers. The
    apparatus is asserted before anything is answered from it."""
    clock, build = _Clock(), timed or P.Reader._timed
    spy = _Spy(clock, stall)

    def under(reader, real):
        # the reader's own overhead probe goes through `_timed` too, with a
        # lambda: that is not a read, and must not be counted as one
        if getattr(real, "__name__", None) == "_read_at":
            real = spy.under(real)
        return build(reader, real)

    with patch.object(P, "time", clock), patch.object(P, "_OVERHEAD", []), \
            patch.object(P.Reader, "_timed", under):
        rec = P.profile(cand, control=control)
    assert spy.stalled == (stall > 0), (stall, spy.stalled)
    # the wrapper and the run both read this clock, and it advanced for the
    # reads and nothing else -- so a booked second is a read, not a preemption
    assert clock.asked >= 2 * rec["calls"] + 2, (clock.asked, rec["calls"])
    ran = sum(spy.reads.values()) * READ_COST
    assert rec["wall_s"] == clock.now == ran, (rec["wall_s"], clock.now, ran)
    return rec, spy


def _repeat_problems(rec: dict, spy: _Spy) -> list[tuple[str, str]]:
    """(code, detail) for every way what the wrapper booked and what the spy
    saw run disagree, per caller. An honest run books each logical call once,
    with its positions, and all of its `rec["control"] or 1` reads' seconds in
    that caller's row; and nothing runs under a caller it did not book."""
    repeats, problems = rec["control"] or 1, []
    for key, row in rec["by_caller"].items():
        reads, positions = spy.reads.get(key, 0), spy.positions.get(key, 0)
        if reads != repeats * row["calls"]:
            problems.append(("reads", f"{key}: {reads} reads ran for {row['calls']} logical "
                                      f"calls at {repeats}x"))
        if positions != repeats * row["positions"]:
            problems.append(("positions", f"{key}: {positions} positions were read for "
                                           f"{row['positions']} booked at {repeats}x"))
        if row["s"] != reads * READ_COST:
            problems.append(("booked", f"{key}: {row['s']:g} s booked for {reads} reads at "
                                       f"{READ_COST:g} s each"))
    stray = set(spy.reads) - set(rec["by_caller"])
    if stray:
        problems.append(("unbooked", f"reads ran under callers nothing booked: {sorted(stray)}"))
    return problems


def _shapes(by_caller: dict) -> dict:
    """Each caller's logical calls and positions: what a slowed run must book
    exactly as its clean run does, whatever it did with the repeats."""
    return {k: (r["calls"], r["positions"]) for k, r in by_caller.items()}


def _assert_same_run(clean: dict, slow: dict) -> None:
    """Both runs are the run asked about, and the same one: each succeeds
    with the wrapper still in place at the end, reads at the kernel, and
    they book the same logical calls and positions under the same callers."""
    for rec in (clean, slow):
        assert rec["rc"] == 0, rec
        assert rec["unwrapped"] == [], rec["unwrapped"]
    assert clean["calls"] > 0 and clean["kernel_pos"] > 0, clean
    assert (slow["calls"], slow["kernel_pos"], slow["index_pos"]) == (
        clean["calls"], clean["kernel_pos"], clean["index_pos"]), (clean, slow)
    assert _shapes(clean["by_caller"]) == _shapes(slow["by_caller"])


@pytest.mark.parametrize("stall", [0.0, STALL_S], ids=["unstalled", "clean-run-stalled"])
def test_a_slowed_read_at_is_reported_as_dominant(stall):
    """The shipped `extra_features`, timed clean -- with `stall` seconds of
    the host's time added inside its first read -- and timed with `_read_at`
    made to do its work CONTROL_REPEATS times over. The slowed read must be
    the DOMINANT cost of its run; every repeat must have run inside the
    wrapper, under the caller that asked for it, and all of them must be in
    that caller's seconds -- not left on the run's clock where no function
    owns them."""
    cand = _call("extra-features", _work(P.module().FOLD_SINC_TAPS))
    clean, clean_spy = _controlled(cand, stall=stall)
    slow, slow_spy = _controlled(cand, control=P.CONTROL_REPEATS)
    _assert_same_run(clean, slow)
    assert _repeat_problems(clean, clean_spy) == [], (clean, clean_spy.reads)
    assert _repeat_problems(slow, slow_spy) == [], (slow, slow_spy.reads)
    assert slow["share"] > P.DOMINANT, slow["share"]


@pytest.mark.parametrize("stall", [0.0, STALL_S], ids=["unstalled", "clean-run-stalled"])
def test_the_control_sees_a_slowed_read_inside_a_pytest_run_too(stall):
    """The same control through the pytest plugin -- the path every
    collected suite takes -- on the module's own whole-period fold test,
    which must be collected and passed exactly once in each run."""
    clean, clean_spy = _controlled(FOLD_TEST, stall=stall)
    slow, slow_spy = _controlled(FOLD_TEST, control=P.CONTROL_REPEATS)
    _assert_same_run(clean, slow)
    assert clean["tests"] == slow["tests"] == ONE_TEST, (clean["tests"], slow["tests"])
    assert _repeat_problems(clean, clean_spy) == [], (clean, clean_spy.reads)
    assert _repeat_problems(slow, slow_spy) == [], (slow, slow_spy.reads)
    assert slow["share"] > P.DOMINANT, slow["share"]


# ---- the same check, fed the two wrappers it exists to refuse -----------------
def _book(stats: dict, dt: float, pos, taps: int) -> None:
    """The wrapper's booking, by its own rule, so that each defective wrapper
    below differs from the real one in exactly one thing."""
    row = stats.setdefault(_caller(taps), [0, 0, 0, 0.0])
    row[0] += 1
    row[1 if taps > 0 else 2] += int(np.size(pos))
    row[3] += dt


def _timed_without_the_repeats(self, real):
    """`Reader._timed` with its repeat loop gone: `control` is still what was
    asked for and still on the record, and no read is repeated."""
    stats, perf = self.stats, P.time.perf_counter

    @functools.wraps(real)
    def read_at(x, pos, taps, _real=real):
        t0 = perf()
        try:
            return _real(x, pos, taps)
        finally:
            _book(stats, perf() - t0, pos, taps)
    return read_at


def _timed_booking_the_first_read_only(self, real):
    """`Reader._timed` with its clock stopped after the first read: every
    repeat still runs inside the wrapper, and none of them is booked."""
    stats, control, perf = self.stats, self.control, P.time.perf_counter

    @functools.wraps(real)
    def read_at(x, pos, taps, _real=real):
        t0 = perf()
        try:
            out = _real(x, pos, taps)
            dt = perf() - t0
            for _ in range(control - 1):
                _real(x, pos, taps)
            return out
        finally:
            _book(stats, dt, pos, taps)
    return read_at


def test_the_repeat_check_catches_a_control_that_repeats_nothing():
    """THE GUARD SHIPS WITH THE INPUT THAT DEFEATS IT (verification-rules
    rule 8). A wrapper that keeps the requested count on its record and
    repeats nothing passes any check that reads `control` off the record:
    the run completes and books every logical call honestly, and books the
    seconds of one read per call -- exactly what a CONTROL_REPEATS-fold
    cheaper kernel books. Caught by counting what ran."""
    cand = _call("extra-features", _work(P.module().FOLD_SINC_TAPS))
    rec, spy = _controlled(cand, control=P.CONTROL_REPEATS, timed=_timed_without_the_repeats)
    assert rec["rc"] == 0 and rec["unwrapped"] == [], rec
    assert rec["control"] == P.CONTROL_REPEATS and rec["calls"] > 0, rec
    honest, _ = _controlled(cand)
    assert _shapes(rec["by_caller"]) == _shapes(honest["by_caller"])
    codes = _codes(_repeat_problems(rec, spy))
    # every caller short CONTROL_REPEATS - 1 reads per call
    assert "reads" in codes, codes
    # what ran was booked honestly; the count is the lie
    assert "booked" not in codes, codes


def test_the_attribution_check_catches_a_wrapper_that_books_the_first_read_only():
    """The other lie: every repeat runs, so a count of what ran alone would
    pass, and the wrapper's seconds stop after the first read. That time is
    on the run's clock and in no caller's row, so the read is no longer
    dominant and every caller's row is short CONTROL_REPEATS - 1 reads."""
    cand = _call("extra-features", _work(P.module().FOLD_SINC_TAPS))
    rec, spy = _controlled(cand, control=P.CONTROL_REPEATS,
                           timed=_timed_booking_the_first_read_only)
    assert rec["rc"] == 0 and rec["unwrapped"] == [], rec
    codes = _codes(_repeat_problems(rec, spy))
    assert "reads" not in codes and "booked" in codes, codes
    assert rec["share"] <= P.DOMINANT, rec["share"]


# ---- refusal: a run that is not the one being asked about -------------------
def _record(cid: str = "a", **over) -> dict:
    """A child record with every field an honest, complete run has."""
    rec = {"id": cid, "file": FAMILY_FILE, "kind": "call", "control": 0, "bare": False,
           "rc": 0, "wall_s": 20.0, "read_at_s": 2.0, "share": 0.1,
           "calls": 40, "kernel_pos": 400_000, "index_pos": 0,
           "by_caller": {"_fold_at<-mpd_features@16": {"calls": 40, "positions": 400_000,
                                                        "s": 2.0}},
           "rebinds": 0, "unwrapped": [], "modules": ["discrimination_features"],
           "overhead_s": 1e-4, "tests": None, "pytest_s": None}
    rec.update(over)
    return rec


def _bare(cid: str = "a", wall: float = 20.0) -> dict:
    """A bare twin carries a wall time and nothing else: no wrapper ran."""
    return _record(cid, bare=True, rc=0, wall_s=wall, read_at_s=0.0, share=0.0,
                   calls=0, kernel_pos=0, index_pos=0, by_caller={}, overhead_s=0.0,
                   unwrapped=["never looked"])


def _tally(**over) -> dict:
    """A pytest tally: five tests collected, every one of them passed."""
    return {"collected": 5, "passed": 5, "failed": 0, "errors": 0, "skipped": 0, **over}


def _cands(*ids: str) -> list[P.Candidate]:
    return [_call(i, None) for i in ids]


def test_a_complete_run_verifies_clean():
    recs = [_record(wall_s=w, read_at_s=r, share=r / w) for w, r in
            ((20.0, 2.0), (21.0, 2.1), (19.5, 1.95))]
    cands, bare = _cands("a"), {"a": _bare()}
    assert P.verify({"a": recs}, bare, cands, headline="a", smoke=False) == []
    # the same call is green because the run is whole, not because it cannot see
    assert P.verify({"a": recs[:2] + [_record(wall_s=20.0, rc=1)]}, bare, cands, headline="a",
                    smoke=False), "a verify that never refuses passes over anything"


def test_the_cli_control_must_see_the_slowdown_and_call_it_dominant():
    """`--control`'s three conditions on the headline's slowed repeat: the
    read comes back dominant, the repeats were executed, and the time they
    added is where the wrapper books it."""
    clean = P.aggregate([_record(wall_s=10.0, read_at_s=2.0, share=0.2) for _ in range(3)],
                        _bare(wall=10.0))
    good = _record(control=20, wall_s=48.0, read_at_s=40.0, share=40.0 / 48.0)
    assert P.control_problems(clean, good) == []
    weak = dict(good, read_at_s=8.0, wall_s=16.0, share=0.6)
    assert {c for c, _ in P.control_problems(clean, weak)} == {"control_seen"}, weak
    scattered = dict(good, wall_s=30.0)
    assert {c for c, _ in P.control_problems(clean, scattered)} == {"control_wall"}
    assert {c for c, _ in P.control_problems(clean, dict(good, share=0.3))} == {"control_dominant"}


@pytest.mark.parametrize("over, code", [
    (dict(rc=1), "exit"),
    (dict(rc=2), "exit"),
    (dict(unwrapped=["model.discrimination_features"]), "unwrapped"),
    (dict(overhead_s=0.5), "overhead"),
    (dict(tests=_tally(passed=4, failed=1)), "incomplete"),
    (dict(tests=_tally(passed=4, errors=1)), "incomplete"),
    (dict(tests=_tally(passed=3, skipped=1)), "incomplete"),
    (dict(tests=_tally(collected=0)), "incomplete"),
    (dict(kernel_pos=0, index_pos=400_000), "index_only"),
    (dict(calls=0, kernel_pos=0, index_pos=0, read_at_s=0.0, share=0.0), "no_reads"),
])
def test_each_way_a_run_is_not_the_one_asked_about_is_refused(over, code):
    recs = [_record(**over) for _ in range(3)]
    problems = P.verify({"a": recs}, {"a": _bare()}, _cands("a"), headline="a", smoke=False)
    assert code in _codes(problems), (code, problems)


def test_repeats_that_did_not_read_the_same_things_are_refused():
    recs = [_record(), _record(kernel_pos=399_000, calls=39)]
    problems = P.verify({"a": recs}, {"a": _bare()}, _cands("a"), headline="a", smoke=False)
    assert "counts_differ" in _codes(problems), problems


def test_a_candidate_that_was_never_run_is_refused():
    problems = P.verify({"a": [_record()]}, {"a": _bare()}, _cands("a", "b"), headline="a",
                        smoke=False)
    assert "missing" in _codes(problems), problems
    problems = P.verify({"a": [_record()]}, None, _cands("a"), headline="a", smoke=False)
    assert "missing" in _codes(problems), problems


def test_a_share_the_repeats_disagree_on_is_refused_outside_smoke():
    recs = [_record(wall_s=20.0, read_at_s=1.0, share=0.05),
            _record(wall_s=20.0, read_at_s=3.0, share=0.15),
            _record(wall_s=20.0, read_at_s=2.0, share=0.10)]
    problems = P.verify({"a": recs}, {"a": _bare()}, _cands("a"), headline="a", smoke=False)
    assert "spread" in _codes(problems), problems
    assert P.verify({"a": recs}, None, _cands("a"), headline="a", smoke=True) == []


def test_a_run_the_wrapper_changed_is_refused_against_its_bare_twin():
    recs = [_record() for _ in range(3)]
    slow = P.verify({"a": recs}, {"a": _bare(wall=5.0)}, _cands("a"), headline="a", smoke=False)
    fast = P.verify({"a": recs}, {"a": _bare(wall=60.0)}, _cands("a"), headline="a", smoke=False)
    assert "bare" in _codes(slow) and "bare" in _codes(fast), (slow, fast)
    # ...and the bare twin is not held to the instrument's own completeness
    assert P.verify({"a": recs}, {"a": _bare(wall=25.0)}, _cands("a"), headline="a",
                    smoke=False) == []


def test_a_bare_twin_that_fails_is_refused():
    """The twin is the run as CI makes it. If it cannot pass with no wrapper
    at all, it is not the run being asked about either."""
    recs = [_record() for _ in range(3)]
    problems = P.verify({"a": recs}, {"a": dict(_bare(), rc=1)}, _cands("a"), headline="a",
                        smoke=False)
    assert "exit" in _codes(problems), problems


def test_a_saturated_host_is_refused_outside_smoke():
    recs = [_record() for _ in range(3)]
    assert "load" in _codes(P.verify({"a": recs}, {"a": _bare()}, _cands("a"), headline="a",
                                      smoke=False, load=(64.0, 2.0, 1.0), cpus=8))
    assert P.verify({"a": recs}, {"a": _bare()}, _cands("a"), headline="a", smoke=True,
                    load=(64.0, 2.0, 1.0), cpus=8) == []
    assert P.verify({"a": recs}, {"a": _bare()}, _cands("a"), headline="a", smoke=False,
                    load=(8.0, 2.0, 1.0), cpus=8) == []


def test_a_stale_candidate_table_is_refused():
    problems = P.verify({"a": [_record() for _ in range(3)]}, {"a": _bare()}, _cands("a"),
                        headline="a", smoke=False, stale=["tools/new_probe.py"])
    assert "stale_table" in _codes(problems), problems


def test_the_real_tree_names_every_direct_caller_of_the_fold_family():
    """The gate against the CURRENT tree, or it is not a gate: the candidate
    table covers every file that calls the family, and every exclusion
    still names a file that calls it (or a namesake of it) by name."""
    assert P.table_problems(P.ROOT) == []
    assert P.exclusion_problems(P.ROOT) == []


def test_an_exclusion_that_no_longer_calls_the_family_is_stale(tmp_path):
    (tmp_path / "tools").mkdir()
    gone, quiet = tmp_path / "tools" / "gone.py", tmp_path / "tools" / "quiet.py"
    quiet.write_text("x = 1\n")
    with pytest.MonkeyPatch.context() as m:
        m.setattr(P, "EXCLUDED", {"tools/gone.py": "why", "tools/quiet.py": "why"})
        assert P.exclusion_problems(tmp_path) == [
            "tools/gone.py is excluded and is not in the tree",
            "tools/quiet.py is excluded and no longer calls the family by name"]
        gone.write_text("import discrimination_features as D\nD.extra_features(None, 44100)\n")
        assert P.exclusion_problems(tmp_path) == [
            "tools/quiet.py is excluded and no longer calls the family by name"]
        m.setattr(P, "EXCLUDED", {"tools/gone.py": "why"})
        assert P.exclusion_problems(tmp_path) == []


def test_a_new_direct_caller_turns_the_table_red_and_a_mention_does_not(tmp_path):
    (tmp_path / "model").mkdir()
    (tmp_path / "model" / "discrimination_features.py").write_text(
        "def extra_features(x, sr, taps=None):\n    return x, sr, taps\n")
    (tmp_path / "model" / "quiet.py").write_text('"""Says extra_features(x) in prose."""\n')
    assert P.table_problems(tmp_path) == []
    (tmp_path / "model" / "probe.py").write_text(
        "import discrimination_features as D\n"
        "def go(x, sr):\n"
        "    D.jitter_features(x, sr)\n"
        "    D.dphase_row_state(x, sr)\n")
    assert P.table_problems(tmp_path) == ["model/probe.py"]


# ---- the edge cases the issue names ------------------------------------------
def test_the_index_only_path_is_counted_for_what_it_is():
    """`taps <= 0` is still `_read_at` -- it reads, by `rint` and a clip --
    but it evaluates no kernel. It must be booked as index positions, never
    as kernel positions, and must be REFUSED as the headline: a run that only
    ever indexed says nothing about the sinc."""
    rec = P.profile(_call("taps0", _work(0, repeats=20)))
    assert rec["calls"] > 0, rec
    assert rec["kernel_pos"] == 0 and rec["index_pos"] > 0, rec
    assert rec["by_caller"], rec["by_caller"]
    problems = P.verify({"taps0": [rec]}, None, _cands("taps0"), headline="taps0", smoke=True)
    assert _codes(problems) == {"index_only"}, problems


def test_the_legacy_arm_never_reaches_the_read():
    """`taps = -1` is `_fold_at`'s integer-lag return: `_fold`, not
    `_read_at`. A run of it must show no reads at all, and no reads is a
    REFUSAL as the headline -- the same reading a wrapper that was never
    called would produce, which is why both are refused and neither is
    ever reported as 0 %."""
    rec = P.profile(_call("legacy", _work(-1)))
    assert (rec["calls"], rec["kernel_pos"], rec["index_pos"], rec["read_at_s"]) == (
        0, 0, 0, 0.0), rec
    problems = P.verify({"legacy": [rec]}, None, _cands("legacy"), headline="legacy", smoke=True)
    assert _codes(problems) == {"no_reads"}, problems


def test_the_arm_comparison_books_both_arms_separately():
    """What `extra_features`'s `for taps in (-1, FOLD_SINC_TAPS)` arm
    comparison looks like: the legacy arm adds nothing to the read, and the
    kernel arm's positions are the whole of it."""
    legacy, kernel = P.profile(_call("legacy", _work(-1))), P.profile(_call("both", _work(16)))
    assert legacy["calls"] == 0
    assert kernel["kernel_pos"] > 0 and kernel["index_pos"] == 0
    assert set(kernel["by_caller"]) == {"_fold_at<-mpd_features@16", "_fold_at<-jitter_features@16"}


# ---- a run that rebinds the read under the wrapper ---------------------------
def test_a_run_that_rebinds_the_read_is_refused_rather_than_timed():
    """THE GUARD SHIPS WITH THE INPUT THAT DEFEATS IT (verification-rules rule
    8). pytest's assertion rewriting re-executes a collected module into the
    module object it finds; anything that does that to
    `discrimination_features` would put the un-timed `_read_at` back, and the
    run would report a smaller share that looks exactly like a cheaper
    kernel. This is that, done on purpose, mid-run."""
    D = P.module()
    original = D._read_at

    def run(reader):
        x = D._square(220.0, 44100)
        D.extra_features(x, 44100)
        D._read_at = original                 # the rebind, after one honest call
        for _ in range(3):
            D.extra_features(x, 44100)

    try:
        rec = P.profile(_call("rebound", run))
        assert rec["unwrapped"] == ["model.discrimination_features"], rec["unwrapped"]
        problems = P.verify({"rebound": [rec]}, None, _cands("rebound"), headline="rebound",
                            smoke=True)
        assert "unwrapped" in _codes(problems), problems
    finally:
        D._read_at = original


def test_a_run_that_crashes_is_refused_with_its_traceback():
    """A candidate that raises is a run that exited non-zero, not a lost
    record: refused, with the reason where a reader can see it."""

    def boom(reader):
        raise RuntimeError("the probe itself broke")

    rec = P.profile(_call("boom", boom))
    assert rec["rc"] == 1, rec
    assert any("RuntimeError: the probe itself broke" in ln for ln in rec["tail"]), rec["tail"]
    problems = P.verify({"boom": [rec]}, None, _cands("boom"), headline="boom", smoke=True)
    assert "exit" in _codes(problems) and "the probe itself broke" in problems[0][1], problems


def test_the_plugin_s_sweep_costs_far_less_than_a_test():
    """The sweep runs after collection and around every test, over every module
    in `sys.modules`. Its first version resolved each module's path on every
    sweep, and the instrument's own pytest runs came back 3.7x slower than
    their bare twins: REFUSED by the bare gate on the instrument's first
    hosted run, after forty minutes. A sweep must stay far below what a test
    costs, and this is the input that defeated it -- a process with hundreds
    of modules loaded, as every pytest run has."""
    with P.Reader() as reader:
        t0 = time.perf_counter()
        for _ in range(200):
            reader.sweep()
        per = (time.perf_counter() - t0) / 200
        n = len(sys.modules)
    assert n > 100, n
    assert per < 2e-3, f"{per * 1e3:.2f} ms per sweep over {n} modules"


def test_the_wrapper_is_what_the_shipped_fold_calls_while_it_is_installed():
    """Not by elimination: with the reader installed, the module's `_read_at`
    IS the wrapper and `_fold_at`'s globals ARE the module it is installed
    in, under both names the tree imports it by."""
    seen = []

    def run(reader):
        for name in ("discrimination_features", "model.discrimination_features"):
            seen.append((name, reader.holds(sys.modules[name]), reader.reaches(sys.modules[name])))
    P.profile(_call("names", run))
    names = ("discrimination_features", "model.discrimination_features")
    assert seen == [(n, True, True) for n in names]


# ---- the decision rule, fixed before the measurement -------------------------
@pytest.mark.parametrize("wall, read, material", [
    (100.0, 15.0, True),       # 15 % and 15 s: both bounds met
    (100.0, 5.0, False),       # 5 %: under the share bound however long
    (400.0, 30.0, False),      # 7.5 %: thirty seconds, but not a tenth of the run
    (50.0, 7.0, False),        # 14 %: a tenth of the run, but under ten seconds
])
def test_material_needs_both_a_tenth_of_the_run_and_ten_seconds(wall, read, material):
    agg = P.aggregate([_record(wall_s=wall, read_at_s=read, share=read / wall) for _ in range(3)],
                      _bare(wall=wall))
    assert agg["material"] is material, agg
    assert agg["share"] == pytest.approx(read / wall)
    assert agg["read_at_s"] == pytest.approx(read)


def test_the_headline_is_the_candidate_that_read_the_most():
    small = P.aggregate([_record("small", kernel_pos=1_000)], None)
    large = P.aggregate([_record("large", kernel_pos=9_000)], None)
    assert P.headline_of({"small": small, "large": large}) == "large"
    with pytest.raises(P.Refused):
        P.headline_of({})


# ---- the CLI, end to end, on the toy table -----------------------------------
def test_smoke_runs_the_toy_table_through_the_same_children_and_is_not_a_measurement(
        tmp_path, monkeypatch):
    """Smoke keeps the structural refusals and drops the timing-quality ones,
    so it runs on any host -- here with a load average that would refuse a
    full run -- and says so on every page."""
    monkeypatch.setattr(os, "getloadavg", lambda: (1e6, 1e6, 1e6))
    out = tmp_path / "smoke"
    assert P.main(["--smoke", "--out", str(out)]) == 0
    report = json.loads((out / "report.json").read_text())
    assert report["verdict"] == "SMOKE" and report["smoke"] is True
    assert report["headline"] == "smoke-kernel", report["headline"]
    assert report["candidates"]["smoke-kernel"]["kernel_pos"] > 0
    assert report["candidates"]["smoke-legacy"]["calls"] == 0
    text = (out / "summary.txt").read_text()
    assert "SMOKE" in text and "NOT A MEASUREMENT" in text


def test_a_saturated_host_refuses_the_full_run_before_any_child_is_launched(tmp_path, monkeypatch):
    out = tmp_path / "loaded"
    monkeypatch.setattr(os, "getloadavg", lambda: (1e6, 1.0, 1.0))
    assert P.main(["--out", str(out)]) == P.REFUSED
    report = json.loads((out / "report.json").read_text())
    assert report["verdict"] == "REFUSED"
    assert "load" in {code for code, _ in report["problems"]}
    assert not (out / "children").exists() or list((out / "children").iterdir()) == []


def test_the_cli_refuses_a_candidate_that_reads_nothing(tmp_path):
    out = tmp_path / "only"
    assert P.main(["--smoke", "--out", str(out), "--only", "smoke-legacy"]) == P.REFUSED
    report = json.loads((out / "report.json").read_text())
    assert report["verdict"] == "REFUSED"
    assert "no_reads" in {code for code, _ in report["problems"]}
