"""Offline tests for `tools/ci_verify_fast_timing.py`.

The script's one failure mode that matters is a false clean: reporting "no
timeouts, nothing to see" for a window it could not measure, or folding a
censored 600.0 s cap into a median as though the unit had finished in 600 s.
So the injected cases below are the point of the file. A NO-VERDICT in the
snapshot must come back red; an empty snapshot must come back REFUSED rather
than green; a censored unit must be excluded from every completed-only
statistic and counted separately.

Fixture lines are trimmed copies of real `gh run view <run> --attempt N --log`
output from PR #1683's runs 46112179003 (passed) and 46119792436 (attempt 1
NO-VERDICT, attempt 2 passed), with the `python` job's lines interleaved the
way the full-run log interleaves them.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import pathlib
import re
import subprocess
import sys
from dataclasses import asdict

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from ci_verify_fast_timing import (                                # noqa: E402
    BATCH, REFERENCE, REFUSED, JobTiming, Refusal, UnitTiming, _overlap, _parse_ts,
    _span_seconds, collect, main, n_files, parse_job_log, parse_summary_line,
    same_sha_groups, slug, spearman, summarise,
)

PASS_TABLE = [
    "m5a-fast\tfocused sound and selected-path gate\t2026-11-28T05:35:24.7860552Z PASS           275.7s  python3 -m pytest tools/test_run_case.py -q",
    "m5a-fast\tfocused sound and selected-path gate\t2026-11-28T05:35:24.7860552Z               400 passed in 275.60s",
    "m5a-fast\tfocused sound and selected-path gate\t2026-11-28T05:35:24.7868813Z PASS           450.0s  python3 -m pytest model/test_filter_rate_chain.py tools/test_rate_conv_2x.py tools/test_mono_m5a_score.py -q",
    "m5a-fast\tfocused sound and selected-path gate\t2026-11-28T05:35:24.7876622Z PASS            77.7s  python3 -m pytest fpga/test_selected_preset.py fpga/test_build_selected.py -q",
    "m5a-fast\tfocused sound and selected-path gate\t2026-11-28T05:35:24.7879987Z PASS             4.8s  python3 fpga/verify_live_midi.py --outdir build/live-midi-fast",
    "m5a-fast\tfocused sound and selected-path gate\t2026-11-28T05:35:24.7887600Z PASS            71.9s  python3 tools/verify_mono_case.py",
    "m5a-fast\tfocused sound and selected-path gate\t2026-11-28T05:35:24.7890041Z PASS             0.3s  python3 tools/check_workflows.py",
    "m5a-fast\tfocused sound and selected-path gate\t2026-11-28T05:35:24.7895936Z 12/12 passed",
]

TIMEOUT_TABLE = [
    "m5a-fast\tfocused sound and selected-path gate\t2026-11-28T07:18:53.7937909Z PASS           364.5s  python3 -m pytest tools/test_run_case.py -q",
    "m5a-fast\tfocused sound and selected-path gate\t2026-11-28T07:18:53.7952032Z NO-VERDICT     600.0s  python3 -m pytest model/test_filter_rate_chain.py tools/test_rate_conv_2x.py tools/test_mono_m5a_score.py -q",
    "m5a-fast\tfocused sound and selected-path gate\t2026-11-28T07:18:53.7960126Z               ........................................................................ [ 82%]",
    "m5a-fast\tfocused sound and selected-path gate\t2026-11-28T07:18:53.7961068Z               ........................................................................ [ 96%]",
    "m5a-fast\tfocused sound and selected-path gate\t2026-11-28T07:18:53.7964708Z PASS            98.4s  python3 -m pytest fpga/test_selected_preset.py fpga/test_build_selected.py -q",
    "m5a-fast\tfocused sound and selected-path gate\t2026-11-28T07:18:53.7981395Z PASS            95.2s  python3 tools/verify_mono_case.py",
    "m5a-fast\tfocused sound and selected-path gate\t2026-11-28T07:18:53.7996193Z 11/12 passed  --  NO-VERDICT python3 -m pytest model/test_filter_rate_cha",
]

FAIL_TABLE = [
    "m5a-fast\tfocused sound and selected-path gate\t2026-11-28T07:01:40.4000000Z PASS           441.2s  python3 -m pytest model/test_filter_rate_chain.py tools/test_rate_conv_2x.py -q",
    "m5a-fast\tfocused sound and selected-path gate\t2026-11-28T07:01:40.4000000Z FAIL(1)        364.5s  python3 -m pytest tools/test_run_case.py -q",
    "m5a-fast\tfocused sound and selected-path gate\t2026-11-28T07:01:40.4000000Z FAIL(1)          0.1s  python3 tools/check_attested_hashes.py",
    "m5a-fast\tfocused sound and selected-path gate\t2026-11-28T07:01:40.4000000Z 10/12 passed  --  FAIL python3 -m pytest tools/test_run_case.py; FAIL python3 tools/check_attested_hashes.py",
]

OTHER_JOB_LINES = [
    "python\tthe model suite\t2026-11-28T07:18:53.0000000Z PASS           999.9s  python3 -m pytest model/ spec/ -q",
    "changes\tSet up job\t2026-11-28T07:18:53.0000000Z PASS           999.9s  python3 -m pytest tools/test_run_case.py -q",
    "m5a-fast-x\tother\t2026-11-28T07:18:53.0000000Z PASS           999.9s  python3 -m pytest tools/test_run_case.py -q",
    "m5a-fast\tUNKNOWN STEP\t2026-11-28T07:18:53.4000000Z PASS             1.9s  python3 model/sound_report.py --check-locks",
]


# -- parse -------------------------------------------------------------------

@pytest.mark.parametrize("line,state,rc,secs,censored,n", [
    (PASS_TABLE[0], "PASS", None, 275.7, False, 1),
    (PASS_TABLE[2], "PASS", None, 450.0, False, 3),
    (PASS_TABLE[4], "PASS", None, 4.8, False, 1),
    (TIMEOUT_TABLE[1], "NO-VERDICT", None, 600.0, True, 3),
    (FAIL_TABLE[1], "FAIL", "1", 364.5, False, 1),
    (FAIL_TABLE[2], "FAIL", "1", 0.1, False, 1),
])
def test_each_state_tag_parses_with_its_status(line, state, rc, secs, censored, n):
    row = parse_summary_line(line.split("\t", 2)[2].split(" ", 1)[1])
    assert row is not None
    assert (row.state, row.rc, row.secs, row.censored, row.n_files) == (state, rc, secs, censored, n)


def test_tail_lines_and_the_passed_count_are_not_rows():
    for line in (PASS_TABLE[1], PASS_TABLE[7], TIMEOUT_TABLE[2], TIMEOUT_TABLE[6]):
        assert parse_summary_line(line.split("\t", 2)[2].split(" ", 1)[1]) is None


def test_ansi_escapes_do_not_hide_a_row():
    line = "\x1b[32m  PASS\x1b[0m           275.7s  python3 -m pytest tools/test_run_case.py -q"
    row = parse_summary_line(line)
    assert row is not None and row.state == "PASS" and row.slug == "test_run_case"


def test_parse_job_log_takes_only_the_named_job_in_order():
    rows = parse_job_log(OTHER_JOB_LINES[:2] + PASS_TABLE + OTHER_JOB_LINES[2:])
    assert [r.slug for r in rows] == ["test_run_case", BATCH, "test_selected_preset",
                                      "verify_live_midi", "verify_mono_case",
                                      "check_workflows", "sound_report"]


def test_a_summary_printed_twice_keeps_the_last_table():
    rows = parse_job_log(PASS_TABLE + PASS_TABLE)
    assert len(rows) == 6
    assert [r.slug for r in rows].count("test_run_case") == 1


def test_slug_and_file_count():
    assert slug("python3 -m pytest model/test_filter_rate_chain.py tools/test_rate_conv_2x.py -q") == BATCH
    assert slug("python3 tools/verify_mono_case.py") == "verify_mono_case"
    assert slug("python3 -m pytest model/test_audio_measure.py -q -k foldback") == "test_audio_measure"
    assert n_files("python3 -m pytest a/b.py c.py -q") == 2
    assert n_files("python3 tools/check_workflows.py") == 1


# -- summarise: the censoring discipline --------------------------------------

def _job(run_id, attempt, sha, rows, *, conclusion="success", branch="feature/x",
         started="2026-11-28T07:08:28Z", completed="2026-11-28T07:18:57Z",
         overlap=None, error=None):
    return JobTiming(run_id=run_id, attempt=attempt, event="pull_request", branch=branch,
                     sha=sha, created_at=started, conclusion=conclusion,
                     runner_name="GitHub Actions 1", started_at=started,
                     completed_at=completed, gate_secs=None, units=rows,
                     table=bool(rows), overlap_runs=overlap, error=error)


PASS_A = _job(1, 1, "aaaa1111", parse_job_log(PASS_TABLE))
TIMEOUT_B = _job(2, 1, "bbbb2222", parse_job_log(TIMEOUT_TABLE), conclusion="failure")
RERUN_B = _job(2, 2, "bbbb2222", parse_job_log(PASS_TABLE))
FAIL_C = _job(3, 1, "cccc3333", parse_job_log(FAIL_TABLE), conclusion="failure")
CANCELLED_D = _job(4, 1, "dddd4444", [], conclusion="cancelled")
ERRORED_E = _job(5, 1, "eeee5555", [], error="`gh run view` exited 1: boom")


def test_a_censored_unit_is_counted_apart_and_excluded_from_completed_stats():
    s = summarise([PASS_A, TIMEOUT_B, RERUN_B])
    u = s["units"][BATCH]
    assert u["n"] == 3 and u["n_censored"] == 1
    assert (u["min"], u["max"]) == (450.0, 450.0)       # the 600.0 cap is NOT a duration
    assert u["censored_at"] == [600.0]
    assert s["no_verdict_units"] == [(2, 1, BATCH, "bbbb2222", "feature/x")]


def test_a_fail_is_not_a_timeout():
    s = summarise([FAIL_C])
    assert s["no_verdict_units"] == []
    assert {(r[2], r[3]) for r in s["fail_units"]} == {("test_run_case", "1"), ("check_attested_hashes", "1")}


def test_ratio_is_a_lower_bound_when_the_focus_is_censored():
    s = summarise([TIMEOUT_B])
    r = s["ratio"]
    assert r["n"] == 0 and r["n_censored_lb"] == 1
    assert r["censored_lb"] == [pytest.approx(600.0 / 364.5)]


def test_ratio_is_absent_not_infinite_when_the_reference_is_missing():
    only_focus = _job(9, 1, "ffff9999", [UnitTiming(BATCH, "PASS", None, 450.0, False, 3)])
    s = summarise([only_focus])
    assert s["ratio"]["n"] == 0 and "median" not in s["ratio"]


def test_jobs_without_a_table_or_with_an_error_contribute_no_unit_seconds():
    skipped = _job(6, 1, "eeee6666", [], conclusion="skipped")
    s = summarise([PASS_A, CANCELLED_D, ERRORED_E, skipped])
    assert s["total"] == 4 and s["measured"] == 1
    assert s["no_table_cancelled"] == 1 and s["skipped"] == 1
    assert s["no_table_other"] == []
    assert s["errors"] == [(5, 1, "`gh run view` exited 1: boom")]
    assert s["units"]["test_run_case"]["n"] == 1


def test_empty_records_summarise_to_nothing_rather_than_to_zero_seconds():
    s = summarise([])
    assert s["units"] == {} and s["ratio"]["n"] == 0


# -- same-SHA pairs -----------------------------------------------------------

def test_same_sha_groups_pair_attempts_of_one_run_and_nothing_else():
    groups = same_sha_groups([PASS_A, TIMEOUT_B, RERUN_B, FAIL_C])
    assert len(groups) == 1
    g = groups[0]
    assert g["sha"] == "bbbb2222" and g["n"] == 2
    assert g["attempts"] == [1, 2]
    assert g["reference"]["values"] == [364.5, 275.7]
    assert g["reference"]["spread"] == pytest.approx(364.5 / 275.7)
    assert g["focus"]["n"] == 1 and g["focus"]["n_censored"] == 1   # 600.0 is not a value


def test_a_group_needs_two_completed_reference_values():
    """One record whose reference unit itself was censored leaves only one
    completed reference value: no pair, so no group."""
    half = _job(7, 1, "bbbb2222", [UnitTiming(REFERENCE, "NO-VERDICT", None, 600.0, True, 1),
                                   UnitTiming(BATCH, "PASS", None, 450.0, False, 3)],
                conclusion="failure")
    assert same_sha_groups([TIMEOUT_B, half, CANCELLED_D]) == []


# -- spearman -----------------------------------------------------------------

def test_spearman_on_a_known_example():
    assert spearman([1, 2, 3, 4], [10, 20, 30, 40]) == pytest.approx(1.0)
    assert spearman([1, 2, 3, 4], [40, 30, 20, 10]) == pytest.approx(-1.0)
    assert spearman([1, 1, 1], [1, 2, 3]) is None                 # no variance: refuse, not 0.0


# -- main: offline verdicts ----------------------------------------------------

def _snapshot(tmp_path, records):
    p = tmp_path / "snap.json"
    p.write_text(json.dumps([asdict(r) for r in records]))
    return p


def test_offline_clean_window_exits_zero(tmp_path, capsys):
    rc = main(["--offline", str(_snapshot(tmp_path, [PASS_A, RERUN_B])), "--require-clean", "--window", "2"])
    assert rc == 0
    assert "PASS:" in capsys.readouterr().out


def test_offline_no_verdict_in_window_exits_one(tmp_path, capsys):
    rc = main(["--offline", str(_snapshot(tmp_path, [TIMEOUT_B, RERUN_B])), "--require-clean", "--window", "2"])
    assert rc == 1
    assert "NO-VERDICT" in capsys.readouterr().err


def test_offline_cancelled_job_in_window_exits_one(tmp_path):
    rc = main(["--offline", str(_snapshot(tmp_path, [CANCELLED_D, RERUN_B])), "--require-clean", "--window", "2"])
    assert rc == 1


def test_offline_empty_snapshot_is_refused_not_clean(tmp_path, capsys):
    rc = main(["--offline", str(_snapshot(tmp_path, [])), "--require-clean", "--window", "1"])
    assert rc == REFUSED
    assert "REFUSED" in capsys.readouterr().err


def test_offline_window_larger_than_the_records_is_refused(tmp_path):
    rc = main(["--offline", str(_snapshot(tmp_path, [PASS_A])), "--require-clean", "--window", "5"])
    assert rc == REFUSED


def test_offline_garbage_is_refused(tmp_path, capsys):
    p = tmp_path / "bad.json"
    p.write_text("{not json")
    assert main(["--offline", str(p)]) == REFUSED
    assert "REFUSED" in capsys.readouterr().err


def test_unknown_focus_slug_is_refused_rather_than_silently_unmeasured(tmp_path):
    rc = main(["--offline", str(_snapshot(tmp_path, [PASS_A])), "--focus", "no_such_unit"])
    assert rc == REFUSED


# -- collect: the apparatus preconditions --------------------------------------

def _jobs_payload(job_id, attempt, conclusion, started, completed):
    return {"jobs": [{
        "id": job_id, "run_id": 1, "run_attempt": attempt, "name": "m5a-fast",
        "conclusion": conclusion, "runner_name": "GitHub Actions 42",
        "created_at": "2026-11-28T07:08:16Z", "started_at": started, "completed_at": completed,
        "steps": [{"name": "focused sound and selected-path gate", "conclusion": conclusion,
                   "started_at": started, "completed_at": completed}],
    }]}


RUNS = {"workflow_runs": [
    {"id": 1, "run_attempt": 2, "status": "completed", "conclusion": "success",
     "event": "pull_request", "head_sha": "bbbb2222bbbb", "head_branch": "feature/x",
     "created_at": "2026-11-28T07:08:12Z", "updated_at": "2026-11-28T08:05:17Z"},
    {"id": 2, "run_attempt": 1, "status": "in_progress", "conclusion": "",
     "event": "push", "head_sha": "zzzz0000zzzz", "head_branch": "main",
     "created_at": "2026-11-28T07:50:00Z", "updated_at": "2026-11-28T07:59:00Z"},
]}


def test_collect_fetches_each_attempt_by_number_and_never_by_job_id(monkeypatch):
    """The control for the defect met on #1730: `gh run view --job <id> --log`
    served attempt 2's log for attempt 1's job id, turning a red run green
    with no error. The collector must address the attempt explicitly."""
    import ci_verify_fast_timing as m
    seen = []

    def fake_gh(args, cwd):
        seen.append(args)
        if args[:2] == ["api", "repos/o/r/actions/workflows/rungs.yml/runs?per_page=100"]:
            return json.dumps(RUNS)
        if args[0] == "api" and args[1].endswith("/attempts/1/jobs"):
            return json.dumps(_jobs_payload(11, 1, "failure", "2026-11-28T07:08:28Z", "2026-11-28T07:18:57Z"))
        if args[0] == "api" and args[1].endswith("/attempts/2/jobs"):
            return json.dumps(_jobs_payload(22, 2, "success", "2026-11-28T07:57:21Z", "2026-11-28T08:05:17Z"))
        if args[:2] == ["run", "view"] and args[3:5] == ["--attempt", "1"]:
            return "\n".join(TIMEOUT_TABLE) + "\n"
        if args[:2] == ["run", "view"] and args[3:5] == ["--attempt", "2"]:
            return "\n".join(PASS_TABLE) + "\n"
        raise AssertionError(f"unexpected gh call {args}")

    monkeypatch.setattr(m, "_gh", fake_gh)
    records = collect("o/r", "rungs.yml", "m5a-fast", 100, pathlib.Path("."))
    assert [(r.run_id, r.attempt, r.conclusion, r.sha) for r in records] == [
        (1, 1, "failure", "bbbb2222"), (1, 2, "success", "bbbb2222")]     # in_progress run skipped
    assert records[0].units[1].censored is True                           # attempt 1 really is the red one
    assert records[1].units[1].censored is False
    assert records[0].job_id == 11 and records[1].job_id == 22
    assert records[0].gate_secs == pytest.approx(629.0)
    views = [c for c in seen if c[:2] == ["run", "view"]]
    assert [c[2:5] for c in views] == [["1", "--attempt", "1"], ["1", "--attempt", "2"]]
    for call in seen:
        assert "--job" not in call, call                                  # never the attempt-swapping path
    assert seen[1][1].endswith("/actions/runs/1/attempts/1/jobs")
    assert seen[3][1].endswith("/actions/runs/1/attempts/2/jobs")


def test_collect_records_a_job_cancelled_before_the_table_as_no_table(monkeypatch):
    import ci_verify_fast_timing as m
    cancelled = _jobs_payload(33, 1, "cancelled", "2026-11-28T07:08:28Z", "2026-11-28T07:23:28Z")
    cancelled["jobs"][0]["steps"][0]["completed_at"] = None

    def fake_gh(args, cwd):
        if args[0] == "api" and "runs?per_page" in args[1]:
            return json.dumps({"workflow_runs": [dict(RUNS["workflow_runs"][0], run_attempt=1)]})
        if args[0] == "api":
            return json.dumps(cancelled)
        return "m5a-fast\tfocused sound and selected-path gate\t2026-11-28T07:18:53Z [50%]\n"

    monkeypatch.setattr(m, "_gh", fake_gh)
    [rec] = collect("o/r", "rungs.yml", "m5a-fast", 5, pathlib.Path("."))
    assert rec.table is False and rec.units == [] and rec.conclusion == "cancelled"
    assert rec.gate_secs is None                         # never started its end: no zero-second step


def test_collect_refuses_when_the_window_is_empty(monkeypatch):
    import ci_verify_fast_timing as m
    monkeypatch.setattr(m, "_gh", lambda a, c: json.dumps({"workflow_runs": []}))
    with pytest.raises(Refusal):
        collect("o/r", "rungs.yml", "m5a-fast", 5, pathlib.Path("."))


def test_collect_keeps_going_past_one_broken_log_but_refuses_when_too_many_break(monkeypatch):
    import ci_verify_fast_timing as m

    def fake_gh(args, cwd):
        if args[0] == "api" and "runs?per_page" in args[1]:
            return json.dumps({"workflow_runs": [dict(RUNS["workflow_runs"][0], id=i, run_attempt=1) for i in range(5)]})
        if args[0] == "api":
            return json.dumps(_jobs_payload(1, 1, "success", "2026-11-28T07:08:28Z", "2026-11-28T07:18:57Z"))
        if args[2] == "2":
            raise m.Refusal("`gh run view` exited 1: HTTP 401: Bad credentials")
        return "\n".join(PASS_TABLE) + "\n"

    monkeypatch.setattr(m, "_gh", fake_gh)
    records = collect("o/r", "rungs.yml", "m5a-fast", 5, pathlib.Path("."), max_error_frac=0.5)
    assert [r.run_id for r in records if r.error] == [2]
    assert len([r for r in records if r.table]) == 4
    with pytest.raises(Refusal, match="1 of 5"):
        collect("o/r", "rungs.yml", "m5a-fast", 5, pathlib.Path("."), max_error_frac=0.1)


def test_the_real_gh_wrapper_reports_gh_absence_as_a_refusal(monkeypatch):
    """Exercise `_gh` itself: `subprocess.run` raising FileNotFoundError (no
    `gh` on PATH) must surface as Refusal, never as a traceback or a zero."""
    import ci_verify_fast_timing as m

    def boom(*a, **k):
        raise FileNotFoundError(2, "No such file or directory: 'gh'")

    monkeypatch.setattr(m.subprocess, "run", boom)
    with pytest.raises(Refusal, match="gh"):
        m._gh(["api", "x"], pathlib.Path("."))


# -- timestamps: the shape the Actions API writes (#2191) ---------------------

REFERENT = (pathlib.Path(__file__).resolve().parent.parent
            / "docs/ci-tools-xdist-measurement-2026-11-28")
A_STAMP = "must be a timestamp as the Actions API writes it (2026-11-28T14:37:08Z)"
JOB_WINDOW = {"started_at": "2026-11-28T07:08:28Z", "completed_at": "2026-11-28T07:18:57Z"}
OTHER_RUNS = [
    {"id": 1, "created_at": "2026-11-28T07:08:12Z", "updated_at": "2026-11-28T08:05:17Z"},
    {"id": 2, "created_at": "2026-11-28T07:00:00Z", "updated_at": "2026-11-28T09:00:00Z"},
    {"id": 3, "created_at": "2026-11-28T07:00:00Z", "updated_at": "2026-11-28T07:08:00Z"},
    {"id": 4, "created_at": "2026-11-28T08:00:00Z", "updated_at": "2026-11-28T09:00:00Z"},
]


@pytest.mark.parametrize("value", ["soon", 5, "2026-11-28", "", 0, False, True], ids=repr)
def test_parse_ts_refuses_a_stamp_of_the_wrong_shape_rather_than_answering(value):
    """The rows of #2191 at the function, for this module's own copy of the
    helper: on origin/main the same ValueError ('soon'), AttributeError (5,
    True), None read as 'not recorded' ('', 0, False) and naive datetime for
    the bare date that tools/test_ci_acceptance_timing.py records."""
    with pytest.raises(Refusal):
        _parse_ts(value)


def test_parse_ts_refuses_a_well_shaped_stamp_that_is_not_a_date():
    """The input that defeats a guard on shape alone: the regex is satisfied,
    fromisoformat() raises ValueError, and main() catches only Refusal."""
    with pytest.raises(Refusal):
        _parse_ts("2026-13-45T25:61:61Z")


@pytest.mark.parametrize("value", ["2026-11-28T14:37:08", "2026-11-28T14:37:08+00:00",
                                   "2026-11-28T14:37:08.5Z", "20261128T143708Z"], ids=repr)
def test_parse_ts_refuses_the_spellings_fromisoformat_accepts_and_the_api_never_wrote(value):
    """Pinned to what the API writes: all 540 started_at / completed_at in the
    committed jobs documents end in Z at whole seconds. `+00:00` is refused
    with the rest: nothing that writes this payload spells it that way, and a
    pin that admits two spellings is not pinned."""
    with pytest.raises(Refusal):
        _parse_ts(value)


def test_parse_ts_reads_null_as_not_recorded():
    """The API's own spelling of 'not recorded' (a job or a step still
    running): absent and null both arrive as None, and that is not a refusal."""
    assert _parse_ts(None) is None


def test_parse_ts_still_parses_the_api_shape():
    assert _parse_ts("2026-11-28T14:37:08Z") == dt.datetime(2026, 11, 28, 14, 37, 8,
                                                            tzinfo=dt.timezone.utc)


def test_a_span_that_runs_backwards_is_refused_not_a_negative_number():
    """On origin/main this answered -1511.0: a number nobody measured, in the
    place a measurement goes."""
    with pytest.raises(Refusal, match="completed_at 2026-11-28T14:37:08Z is before "
                                      "started_at 2026-11-28T15:02:19Z"):
        _span_seconds("2026-11-28T15:02:19Z", "2026-11-28T14:37:08Z")


def test_a_span_with_one_end_of_the_wrong_shape_is_refused_not_a_type_error():
    """On origin/main: TypeError, can't subtract offset-naive and offset-aware."""
    with pytest.raises(Refusal, match="started_at must be a timestamp"):
        _span_seconds("2026-11-28", "2026-11-28T15:02:19Z")


def test_a_forward_span_keeps_its_value_and_an_equal_one_is_zero():
    """The control for both guards. A well-formed span is unchanged; an equal
    pair is 0.0 and not backwards (121 of the 252 step spans in the committed
    jobs documents are exactly zero); an unrecorded end is still no measurement."""
    assert _span_seconds("2026-11-28T14:37:08Z", "2026-11-28T15:02:19Z") == 1511.0
    assert _span_seconds("2026-11-28T14:37:08Z", "2026-11-28T14:37:08Z") == 0.0
    assert _span_seconds(None, "2026-11-28T15:02:19Z") is None
    assert _span_seconds("2026-11-28T14:37:08Z", None) is None


def test_overlap_still_counts_only_the_runs_in_flight_and_skips_an_unrecorded_one():
    """The control for the guard below: run 2 overlaps the job window, run 3
    ended before it began and run 4 began after it ended. A run whose stamps
    the API has not recorded is skipped, as before, and is not a refusal."""
    assert _overlap(OTHER_RUNS[0], JOB_WINDOW, OTHER_RUNS) == 1
    unrecorded = [dict(r, created_at=None, updated_at=None) if r["id"] == 2 else r for r in OTHER_RUNS]
    assert _overlap(OTHER_RUNS[0], JOB_WINDOW, unrecorded) == 0


@pytest.mark.parametrize("field,value,spelt", [("created_at", "soon", "'soon'"),
                                               ("updated_at", 5, "5"),
                                               ("created_at", "2026-11-28", "'2026-11-28'")])
def test_overlap_refuses_one_bad_stamp_among_several_runs_naming_that_run(field, value, spelt):
    """One bad stamp among several runs. On origin/main 'soon' and 5 left as
    ValueError and AttributeError, and the bare date as TypeError when it
    reached the comparison with the job's zoned end."""
    runs = [dict(r, **{field: value}) if r["id"] == 2 else r for r in OTHER_RUNS]
    with pytest.raises(Refusal, match=re.escape(f"other run 2 {field} {A_STAMP}, not {spelt}")):
        _overlap(OTHER_RUNS[0], JOB_WINDOW, runs)


def _payload_with(step: bool = False, **fields) -> dict:
    """A `/jobs` document whose gate step's fields are replaced, or the job's
    when `step` is False. Both of its spans are 629 s."""
    doc = _jobs_payload(44, 1, "success", "2026-11-28T07:08:28Z", "2026-11-28T07:18:57Z")
    (doc["jobs"][0]["steps"][0] if step else doc["jobs"][0]).update(fields)
    return doc


def _two_completed_runs(**fields) -> dict:
    """RUNS with its in-progress run completed and `fields` replaced on it, so
    `_overlap` has another run to hold the job's window against."""
    second = dict(RUNS["workflow_runs"][1], status="completed", run_attempt=1, **fields)
    return {"workflow_runs": [dict(RUNS["workflow_runs"][0], run_attempt=1), second]}


def _main_with_gh_stubbed(monkeypatch, jobs: dict, runs: dict | None = None) -> int:
    import ci_verify_fast_timing as m

    def fake_gh(args, cwd):
        if args[0] == "api" and "runs?per_page" in args[1]:
            return json.dumps(runs or RUNS)
        if args[0] == "api":
            return json.dumps(jobs)
        return "\n".join(PASS_TABLE) + "\n"
    monkeypatch.setattr(m, "_gh", fake_gh)
    return main(["--limit", "5"])


ISSUE_STAMPS = [
    ("gate step started_at='soon'", _payload_with(step=True, started_at="soon"), None,
     f"steps[0].started_at {A_STAMP}, not 'soon'"),
    ("gate step completed_at=5", _payload_with(step=True, completed_at=5), None,
     f"steps[0].completed_at {A_STAMP}, not 5"),
    ("job started_at is a bare date", _payload_with(started_at="2026-11-28"),
     _two_completed_runs(), f"started_at {A_STAMP}, not '2026-11-28'"),
    ("job completed_at=''", _payload_with(completed_at=""), None,
     f"completed_at {A_STAMP}, not ''"),
    ("gate step runs backwards", _payload_with(step=True, completed_at="2026-11-28T07:08:27Z"), None,
     "steps[0].completed_at 2026-11-28T07:08:27Z is before steps[0].started_at 2026-11-28T07:08:28Z"),
    ("another run's created_at='soon'", _payload_with(), _two_completed_runs(created_at="soon"),
     f"other run 2 created_at {A_STAMP}, not 'soon'"),
    ("another run's updated_at=5", _payload_with(), _two_completed_runs(updated_at=5),
     f"other run 2 updated_at {A_STAMP}, not 5"),
]


@pytest.mark.parametrize("label,jobs,runs,named", ISSUE_STAMPS, ids=[r[0] for r in ISSUE_STAMPS])
def test_main_refuses_a_bad_stamp_naming_the_run_the_attempt_the_job_and_the_field(
        monkeypatch, capsys, label, jobs, runs, named):
    """Through main(), as a shell calls it, with the `gh` fetch stubbed. On
    origin/main the first two and the last two left as a traceback (exit 1,
    FAIL's code) and the rest answered with a report. The message is the proof
    that the refusal came from reading the mutated field, not from somewhere
    else on the way."""
    assert _main_with_gh_stubbed(monkeypatch, jobs, runs) == 2, label
    out, err = capsys.readouterr()
    assert err.startswith("REFUSED: run 1 attempt 1 job `m5a-fast`: "), (label, err)
    assert named in err, (label, err)
    assert out == "" and "Traceback" not in err, label


def test_main_still_measures_a_well_formed_payload_through_the_same_stub(monkeypatch, capsys):
    """The control for every refusal above: the guard did not make the tool
    refuse everything."""
    assert _main_with_gh_stubbed(monkeypatch, _payload_with()) == 0
    out, err = capsys.readouterr()
    assert err == "" and "2 `m5a-fast` execution(s)" in out


def test_main_reads_a_step_the_api_has_not_completed_as_no_gate_time(monkeypatch, capsys):
    """A job cancelled inside the gate step has no step `completed_at`: no
    gate time (collect's own test measures that), and not a refusal."""
    assert _main_with_gh_stubbed(monkeypatch, _payload_with(step=True, completed_at=None)) == 0
    assert "REFUSED" not in capsys.readouterr().err


def test_collect_still_reads_a_job_the_api_has_not_started_as_never_started(monkeypatch):
    """`started_at: null` is the API's own 'not recorded' for a job the scope
    filter skipped: the record comes back without a log being fetched, and is
    not a refusal."""
    import ci_verify_fast_timing as m
    seen = []

    def fake_gh(args, cwd):
        seen.append(args)
        if args[0] == "api" and "runs?per_page" in args[1]:
            return json.dumps({"workflow_runs": [dict(RUNS["workflow_runs"][0], run_attempt=1)]})
        return json.dumps(_payload_with(started_at=None, completed_at=None))
    monkeypatch.setattr(m, "_gh", fake_gh)
    [rec] = collect("o/r", "rungs.yml", "m5a-fast", 5, pathlib.Path("."))
    assert (rec.started_at, rec.table, rec.error, rec.overlap_runs) == (None, False, None, None)
    assert not [c for c in seen if c[0] == "run"]


def _gh_first_on_path(tmp_path, monkeypatch, answers: dict) -> None:
    """A `gh` first on PATH answering from `answers`: `runs` for the runs
    listing, `jobs` for a jobs document, `log` for `run view`."""
    d = tmp_path / "bin"
    d.mkdir()
    for name, text in answers.items():
        (tmp_path / f"{name}.txt").write_text(text)
    gh = d / "gh"
    gh.write_text(f"#!{sys.executable}\nimport sys\n"
                  "a = sys.argv[1:]\n"
                  "which = 'runs' if a[0] == 'api' and 'runs?' in a[1] else ('jobs' if a[0] == 'api' else 'log')\n"
                  f"print(open({str(tmp_path) + '/'!r} + which + '.txt').read())\n")
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{d}{os.pathsep}{os.environ['PATH']}")


def test_the_shipped_cli_exits_2_without_a_traceback(tmp_path, monkeypatch):
    """The issue's second row as a shell meets it: the script itself, over a
    payload whose gate step says 5. On origin/main: `Traceback (most recent
    call last): ... AttributeError: 'int' object has no attribute 'replace'`,
    exit 1."""
    import ci_verify_fast_timing as m
    _gh_first_on_path(tmp_path, monkeypatch, {
        "runs": json.dumps(RUNS), "jobs": json.dumps(_payload_with(step=True, completed_at=5)),
        "log": ""})
    r = subprocess.run([sys.executable, m.__file__, "--limit", "5"],
                       capture_output=True, text=True)
    assert r.returncode == 2, r.stdout + r.stderr
    assert r.stderr.startswith("REFUSED: run 1 attempt 1 job `m5a-fast`: steps[0].completed_at "), r.stderr
    assert "Traceback" not in r.stderr and r.stdout == "", r.stderr


def _referent_stamps() -> list[tuple[str, str, str, object]]:
    """(document, job, field, value) for every timestamp in the two committed
    jobs documents of the #2177 investigation, which the pin was read off: an
    external referent the API wrote, not this file's own fixtures. The rows
    whose field is `span` carry the pair (start, end) of a job, a queue or a
    step."""
    docs = sorted(REFERENT.glob("jobs-*.json"))
    assert [d.name for d in docs] == ["jobs-shards.json", "jobs-xdist.json"], docs
    out = []
    for d in docs:
        for job in json.loads(d.read_text())["jobs"]:
            out += [(d.name, job["name"], f, job[f]) for f in ("created_at", "started_at", "completed_at")]
            out += [(d.name, job["name"], f"steps[{i}].{f}", s[f])
                    for i, s in enumerate(job["steps"]) for f in ("started_at", "completed_at")]
            out += [(d.name, job["name"], "span", (a, b)) for a, b in
                    [(job["started_at"], job["completed_at"]), (job["created_at"], job["started_at"])]
                    + [(s["started_at"], s["completed_at"]) for s in job["steps"]]]
    return out


def _strptime(v: str) -> dt.datetime:
    return dt.datetime.strptime(v, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)


def test_every_stamp_in_the_committed_jobs_documents_parses_and_no_span_runs_backwards():
    """Positive grounding for the pin, through this module's own copy of the
    helpers. The regex was read off these documents, so this checks it against
    them rather than against this file's own examples; it counts them, so an
    empty referent cannot pass; and it expects each value from strptime(), a
    reader independent of the code under test. It also pins that no real span
    runs backwards, so that guard refuses nothing the API wrote."""
    stamps = _referent_stamps()
    values = [s for s in stamps if s[2] != "span"]
    created = [s for s in values if s[2] == "created_at"]
    assert len(values) == 558 and len(created) == 18       # 540 started_at / completed_at
    for doc, job, field, v in values:
        assert _parse_ts(v) == _strptime(v), (doc, job, field, v)
    spans = [s[3] for s in stamps if s[2] == "span"]
    assert len(spans) == 288                               # 18 jobs, 18 queues, 252 steps
    zeros = 0
    for a, b in spans:
        secs = _span_seconds(a, b)
        assert secs == (_strptime(b) - _strptime(a)).total_seconds(), (a, b)
        zeros += secs == 0
    assert zeros == 121
