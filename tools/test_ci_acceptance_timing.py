"""Offline tests for `tools/ci_acceptance_timing.py`.

The script's one failure mode that matters is a false clean: reporting "no
cancellations" for a window it could not actually measure. So the injected
cases below are the point of the file -- a snapshot with a cancellation in it
must come back red, and a window that cannot be filled must come back REFUSED
rather than green.

Payload shapes are trimmed copies of real `gh api
repos/.../actions/runs/<id>/jobs` responses from the #264 investigation.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import pathlib
import subprocess
import sys
from dataclasses import asdict

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from ci_acceptance_timing import (                                # noqa: E402
    JobRecord, Refusal, _parse_ts, _span_seconds, main, parse_jobs, runner_class,
    summarise, timeout_cancellations,
)


def _run(run_id: int, event: str = "push", branch: str = "main") -> dict:
    return {"databaseId": run_id, "event": event, "headBranch": branch,
            "headSha": "0123456789abcdef", "createdAt": "2026-09-26T08:39:45Z",
            "status": "completed"}


_T0 = dt.datetime(2026, 9, 26, 8, 39, 45, tzinfo=dt.timezone.utc)


def _iso(offset_s: float) -> str:
    return (_T0 + dt.timedelta(seconds=offset_s)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _jobs(conclusion: str, runner: str, *, rest_s: int, props_s: int = 120,
          name: str = "acceptance") -> dict:
    """One `/jobs` payload with the two steps the #264 argument turned on.

    Offsets are computed from a single epoch rather than written out by hand:
    the first version of this helper formatted them with `//`/`%` arithmetic
    and produced 44s where it meant 440s, which is exactly the class of
    fixture bug that makes a timing test assert the wrong thing quietly.
    """
    return {"jobs": [{
        "name": name,
        "run_id": 1,
        "conclusion": conclusion,
        "runner_name": runner,
        "created_at": _iso(0),
        "started_at": _iso(3),
        "completed_at": _iso(3 + 1220),
        "steps": [
            {"name": "Set up job", "conclusion": "success",
             "started_at": _iso(3), "completed_at": _iso(4)},
            {"name": "acceptance properties", "conclusion": "success",
             "started_at": _iso(15), "completed_at": _iso(15 + props_s)},
            {"name": "the rest of the model suite", "conclusion": conclusion,
             "started_at": _iso(600), "completed_at": _iso(600 + rest_s)},
        ],
    }]}


# -- runner_class -----------------------------------------------------------

@pytest.mark.parametrize("name,expected", [
    ("blacksmith-01m3fes43q9sbc86127gwgrtdr-4vcpu", "blacksmith"),
    ("GitHub Actions 1000052299", "github-hosted"),
    ("", "unknown"),
    (None, "unknown"),
])
def test_runner_class_buckets_the_two_classes_seen_in_264(name, expected):
    assert runner_class(name) == expected


def test_an_unrecognised_runner_is_reported_verbatim_not_guessed():
    """A third class must surface as itself. Folding it into one of the two
    known buckets is how a real difference disappears into a median."""
    assert runner_class("self-hosted-m4-mini") == "self-hosted-m4-mini"


# -- parse_jobs -------------------------------------------------------------

def test_parse_jobs_extracts_step_durations_and_queue_time():
    (rec,) = parse_jobs(_run(36230444886), _jobs("success", "GitHub Actions 1", rest_s=300),
                        "acceptance")
    assert rec.run_id == 36230444886
    assert rec.runner == "github-hosted"
    assert rec.queue_s == 3.0
    assert rec.steps["Set up job"] == 1.0
    assert rec.job_minutes == pytest.approx(1220 / 60, abs=0.01)   # past the 20m cap


def test_parse_jobs_ignores_other_jobs_in_the_same_run():
    payload = _jobs("success", "GitHub Actions 1", rest_s=300, name="lint")
    assert parse_jobs(_run(1), payload, "acceptance") == []


def test_a_step_with_no_end_timestamp_is_omitted_not_recorded_as_zero():
    """A still-running step has no `completed_at`. Recording it as 0s would
    read as 'instant' in every median downstream -- a fast number where the
    truthful answer is 'no measurement'."""
    payload = _jobs("cancelled", "GitHub Actions 1", rest_s=300)
    payload["jobs"][0]["steps"].append(
        {"name": "never started", "conclusion": None,
         "started_at": None, "completed_at": None})
    (rec,) = parse_jobs(_run(1), payload, "acceptance")
    assert "never started" not in rec.steps


# -- summarise --------------------------------------------------------------

def _records(spec: list[tuple[str, str, int]]) -> list[JobRecord]:
    out = []
    for i, (concl, runner, rest_s) in enumerate(spec):
        out.extend(parse_jobs(_run(1000 + i), _jobs(concl, runner, rest_s=rest_s),
                              "acceptance"))
    return out


def test_summarise_splits_cancellation_rate_by_runner_class():
    """The #264 shape: cancellations on one runner class and none on the other."""
    recs = _records([("cancelled", "GitHub Actions 1", 550),
                     ("success", "GitHub Actions 2", 440),
                     ("success", "blacksmith-a-4vcpu", 360),
                     ("success", "blacksmith-b-4vcpu", 370)])
    s = summarise(recs)
    assert s["total"] == 4
    assert s["by_runner"]["github-hosted"]["cancelled"] == 1
    assert s["by_runner"]["github-hosted"]["cancelled_pct"] == 50.0
    assert s["by_runner"]["blacksmith"]["cancelled"] == 0
    assert s["by_runner"]["blacksmith"]["cancelled_pct"] == 0.0


def test_cancelled_jobs_are_excluded_from_step_timing():
    """A cancelled job's last step was truncated by the cap. Folding it into
    the median biases the very number used to argue about the cap."""
    recs = _records([("cancelled", "GitHub Actions 1", 550),
                     ("success", "GitHub Actions 2", 440)])
    step = summarise(recs)["by_runner"]["github-hosted"]["steps"]["the rest of the model suite"]
    assert step["n"] == 1
    assert step["median"] == 440.0


# -- the window gate --------------------------------------------------------

def test_timeout_cancellations_only_looks_inside_the_window():
    recs = _records([("success", "blacksmith-a-4vcpu", 360)] * 3
                    + [("cancelled", "GitHub Actions 1", 550)])
    assert timeout_cancellations(recs, window=3) == []
    assert len(timeout_cancellations(recs, window=4)) == 1


def _snapshot(tmp_path, recs, name="snap.json"):
    p = tmp_path / name
    p.write_text(json.dumps([asdict(r) for r in recs]))
    return p


def test_a_clean_window_exits_zero(tmp_path, capsys):
    snap = _snapshot(tmp_path, _records([("success", "blacksmith-a-4vcpu", 360)] * 4))
    assert main(["--offline", str(snap), "--require-clean", "--window", "4"]) == 0
    assert "PASS" in capsys.readouterr().out


def test_injected_cancellation_turns_the_gate_red(tmp_path):
    """Start red. One cancellation in the window must fail the gate -- if it
    does not, the green above proves nothing."""
    recs = _records([("cancelled", "GitHub Actions 1", 550)]
                    + [("success", "blacksmith-a-4vcpu", 360)] * 3)
    snap = _snapshot(tmp_path, recs)
    assert main(["--offline", str(snap), "--require-clean", "--window", "4"]) == 1


@pytest.mark.parametrize("window", ["0", "-1"])
def test_nonpositive_window_cannot_hide_a_cancellation(tmp_path, capsys, window):
    snap = _snapshot(tmp_path, _records([("cancelled", "GitHub Actions 1", 550)]))
    args = ["--offline", str(snap), "--require-clean", "--window"]
    assert main([*args, "1"]) == 1
    capsys.readouterr()
    assert main([*args, window]) == 2
    assert "positive" in capsys.readouterr().err


def test_a_window_too_short_to_fill_is_refused_not_passed(tmp_path, capsys):
    """The failure mode this file exists for: a short window must never read
    as a clean one. REFUSED (2) is distinct from both pass (0) and fail (1)."""
    snap = _snapshot(tmp_path, _records([("success", "blacksmith-a-4vcpu", 360)] * 3))
    assert main(["--offline", str(snap), "--require-clean", "--window", "40"]) == 2
    assert "REFUSED" in capsys.readouterr().err


def test_filtering_to_an_absent_runner_class_is_refused_not_passed(tmp_path):
    """`--runner-class blacksmith` over a window with no Blacksmith jobs is an
    empty claim, not a clean one."""
    snap = _snapshot(tmp_path, _records([("success", "GitHub Actions 1", 440)] * 4))
    assert main(["--offline", str(snap), "--require-clean", "--window", "4",
                 "--runner-class", "blacksmith"]) == 2


def test_refusal_is_raised_when_gh_is_missing(monkeypatch):
    import ci_acceptance_timing as mod

    def _boom(*a, **k):
        raise FileNotFoundError("gh")
    monkeypatch.setattr(mod.subprocess, "run", _boom)
    with pytest.raises(Refusal):
        mod._gh(["run", "list"], mod.pathlib.Path("."))


# -- timestamps: the shape the Actions API writes (#2191) ---------------------

RUN_ID = 36230444886
REFERENT = (pathlib.Path(__file__).resolve().parent.parent
            / "docs/ci-tools-xdist-measurement-2026-11-28")
A_STAMP = "must be a timestamp as the Actions API writes it (2026-11-28T14:37:08Z)"


@pytest.mark.parametrize("value", ["soon", 5, "2026-11-28", "", 0, False, True], ids=repr)
def test_parse_ts_refuses_a_stamp_of_the_wrong_shape_rather_than_answering(value):
    """The rows of #2191 at the function. On origin/main: ValueError ('soon'),
    AttributeError (5, True), None read as 'not recorded' ('', 0, False), and a
    naive datetime for the bare date, which then cannot be subtracted from a
    zoned other end."""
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
    """The API's own spelling of 'not recorded' (a step still running): absent
    and null both arrive as None, and that is not a refusal."""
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


def _jobs_with(step: int | None = None, **fields) -> dict:
    """`_jobs()` with the step `step`'s fields replaced, or the job's when None."""
    doc = _jobs("success", "GitHub Actions 1", rest_s=300)
    target = doc["jobs"][0] if step is None else doc["jobs"][0]["steps"][step]
    target.update(fields)
    return doc


def _main_with_gh_stubbed(monkeypatch, jobs: dict) -> int:
    import ci_acceptance_timing as mod

    def fake_gh(args, cwd):
        if args[0] == "run":
            return json.dumps([_run(RUN_ID)])
        assert args == ["api", f"repos/2AMLogic/gf180-parasynth/actions/runs/{RUN_ID}/jobs"], args
        return json.dumps(jobs)
    monkeypatch.setattr(mod, "_gh", fake_gh)
    return main(["--limit", "1"])


ISSUE_STAMPS = [
    ("steps[1].started_at='soon'", _jobs_with(step=1, started_at="soon"),
     f"steps[1].started_at {A_STAMP}, not 'soon'"),
    ("steps[1].completed_at=5", _jobs_with(step=1, completed_at=5),
     f"steps[1].completed_at {A_STAMP}, not 5"),
    ("job started_at is a bare date", _jobs_with(started_at="2026-11-28"),
     f"started_at {A_STAMP}, not '2026-11-28'"),
    ("job completed_at=''", _jobs_with(completed_at=""), f"completed_at {A_STAMP}, not ''"),
    ("job created_at=0", _jobs_with(created_at=0), f"created_at {A_STAMP}, not 0"),
    ("steps[0] runs backwards", _jobs_with(step=0, completed_at=_iso(2)),
     "steps[0].completed_at 2026-09-26T08:39:47Z is before steps[0].started_at 2026-09-26T08:39:48Z"),
    ("job runs backwards", _jobs_with(completed_at=_iso(2)),
     "completed_at 2026-09-26T08:39:47Z is before started_at 2026-09-26T08:39:48Z"),
    ("queue runs backwards", _jobs_with(created_at=_iso(10)),
     "started_at 2026-09-26T08:39:48Z is before created_at 2026-09-26T08:39:55Z"),
]


@pytest.mark.parametrize("label,doc,named", ISSUE_STAMPS, ids=[r[0] for r in ISSUE_STAMPS])
def test_main_refuses_a_bad_stamp_naming_the_run_the_job_and_the_field(
        monkeypatch, capsys, label, doc, named):
    """Through main(), as a shell calls it, with the `gh` fetch stubbed. On
    origin/main the first three left as a traceback (exit 1, FAIL's code) and
    the rest answered with a report. The message is the proof that the refusal
    came from reading the mutated field, not from somewhere else on the way."""
    assert _main_with_gh_stubbed(monkeypatch, doc) == 2, label
    out, err = capsys.readouterr()
    assert err.startswith(f"REFUSED: run {RUN_ID} job `acceptance`: "), (label, err)
    assert named in err, (label, err)
    assert out == "" and "Traceback" not in err, label


def test_main_still_measures_a_well_formed_payload_through_the_same_stub(monkeypatch, capsys):
    """The control for every refusal above: the guard did not make the tool
    refuse everything."""
    assert _main_with_gh_stubbed(monkeypatch, _jobs("success", "GitHub Actions 1", rest_s=300)) == 0
    out, err = capsys.readouterr()
    assert err == "" and "1 `acceptance` job(s) measured" in out


def test_main_reads_an_unrecorded_stamp_as_no_measurement_not_a_refusal(monkeypatch, capsys):
    """A step still running has no `completed_at`: it is omitted from `steps`,
    and that is not a wrong shape."""
    assert _main_with_gh_stubbed(monkeypatch, _jobs_with(step=2, completed_at=None)) == 0
    assert "REFUSED" not in capsys.readouterr().err


def _gh_first_on_path(tmp_path, monkeypatch, answers: dict) -> None:
    """A `gh` first on PATH that answers each call with `answers[argv[1]]`."""
    d = tmp_path / "bin"
    d.mkdir()
    for name, text in answers.items():
        (tmp_path / f"{name}.json").write_text(text)
    gh = d / "gh"
    gh.write_text(f"#!{sys.executable}\nimport sys\n"
                  f"print(open({str(tmp_path) + '/'!r} + sys.argv[1] + '.json').read())\n")
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{d}{os.pathsep}{os.environ['PATH']}")


def test_the_shipped_cli_exits_2_without_a_traceback(tmp_path, monkeypatch):
    """The issue's first row as a shell meets it: the script itself, over a
    payload whose step says 'soon'. On origin/main: `Traceback (most recent
    call last): ... ValueError: Invalid isoformat string: 'soon'`, exit 1."""
    import ci_acceptance_timing as mod
    _gh_first_on_path(tmp_path, monkeypatch, {
        "run": json.dumps([_run(RUN_ID)]),
        "api": json.dumps(_jobs_with(step=1, started_at="soon"))})
    r = subprocess.run([sys.executable, mod.__file__, "--limit", "1"],
                       capture_output=True, text=True)
    assert r.returncode == 2, r.stdout + r.stderr
    assert r.stderr.startswith(f"REFUSED: run {RUN_ID} job `acceptance`: steps[1].started_at "), r.stderr
    assert "Traceback" not in r.stderr and r.stdout == "", r.stderr


def _referent_stamps() -> list[tuple[str, str, str, str]]:
    """(document, job, field, value) for every timestamp in the two committed
    jobs documents of the #2177 investigation, which the pin was read off: an
    external referent the API wrote, not this file's own fixtures."""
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
    """Positive grounding for the pin. The regex was read off these documents,
    so this checks it against them rather than against this file's own
    examples; it counts them, so an empty referent cannot pass; and it expects
    each value from strptime(), a reader independent of the code under test.
    It also pins that no real span runs backwards, so that guard refuses
    nothing the API wrote."""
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
