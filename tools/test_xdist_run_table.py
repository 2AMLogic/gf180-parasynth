#!/usr/bin/env python3
"""Controls for tools/xdist_run_table.py (issue #1947).

The table is the doc's numbers. A number typed by hand from a log is a claim
(#1816's measurement recorded seven that were wrong before they were right),
so every cell is parsed from a file and each parser is checked against a
line of the exact shape the producer writes. The producers are real:
``tools/run_with_rss.py``, ``tools/mem_peak.py``, pytest's summary line, the
workflow's env record and the GitHub jobs API. A parser that cannot find its
line must say so (REFUSED), never print a blank cell that reads as zero.
"""
from __future__ import annotations
import json
import pathlib
import subprocess
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import xdist_run_table as xt  # noqa: E402

ENV = """date_utc 2026-11-28T14:38:01Z
head 7a3455a6d2c6fe082cdaa07ca2b69800849cba84
tools_tree d81276131e0bd255ef6b81bb6e16080049d8787c
python 3.12.16
cpu_count 4 affinity 4
cpu_max (exit 1, no output)
lscpu CPU(s): 4 | Model name: Intel(R) Xeon(R) Platinum 8488C | Thread(s) per core: 2 | Core(s) per socket: 2 | Socket(s): 1
meminfo MemTotal: 15963940 kB | MemAvailable: 13330192 kB
packages pytest 9.2.0 pytest-xdist 3.8.0 execnet 2.1.2 numpy 2.5.5 scipy 1.18.1 soundfile 0.14.0 PyYAML 6.0.4
iverilog Icarus Verilog version 12.0 (stable) ()
"""
LOG = """....
[rss] ulimit -s unlimited (hard unlimited)  cpus 4/4  MemTotal 15592 MB  MemAvailable 13018 MB  Swap 0 MB
[rss] thread limits {'OPENBLAS_NUM_THREADS': '1'}
[mem] sampling every 0.5s  MemTotal 15592 MB
============================= slowest durations =============================
12.34s call     tools/test_x.py::test_a
6550 passed, 27 skipped, 2 xfailed, 3 warnings in 4366.77s (1:12:46)
[rss] peak RSS 1822 MB  user 6012.3s  sys 401.7s  wall 4380.1s  minflt 1  majflt 0  MemAvailable now 12000 MB
[mem] peak tree RSS 3091 MB at 2000.5s  samples 8760  max processes 12  wall 4381.0s
[mem] exit 0
[rss] exit 0
"""
MEM = {"peak_tree_rss_mb": 3091, "peak_at_s": 2000.5, "samples": 8760,
       "interval_s": 0.5, "max_processes": 12, "wall_s": 4381.0, "exit": 0}
UNION = {"verdict": "PASS", "expected": 6678, "missing": [], "extra": [],
         "duplicate": [], "outcome_diffs": [],
         "counts": {"PASSED": 6649, "SKIPPED": 27, "XFAILED": 2}}
JOBS = {"jobs": [
    {"name": "tools-n2-r1", "conclusion": "success", "runner_name": "GitHub Actions 1000679031",
     "started_at": "2026-11-28T14:37:08Z", "completed_at": "2026-11-28T15:02:19Z",
     "steps": [{"name": "every tools/ test, by directory, on n2 workers (repeat 1)",
                "started_at": "2026-11-28T14:37:40Z", "completed_at": "2026-11-28T15:02:05Z"}]},
    {"name": "tools-n1-r1", "conclusion": "success", "runner_name": "GitHub Actions 1000679035",
     "started_at": "2026-11-28T14:37:08Z", "completed_at": "2026-11-28T15:50:40Z",
     "steps": []},
]}


def write_run(root: pathlib.Path, label: str, repeat: int, env=ENV, log=LOG,
              mem=MEM, union=UNION) -> pathlib.Path:
    d = root / f"xdist-{label}-r{repeat}"
    d.mkdir(parents=True)
    (d / "env.txt").write_text(env)
    (d / "pytest.log").write_text(log)
    (d / "mem.json").write_text(json.dumps(mem))
    (d / "union.json").write_text(json.dumps(union))
    return d


# ---- the parsers, against the producers' exact line shapes --------------------
def test_env_record_is_key_value_and_keeps_what_it_cannot_read():
    env = xt.read_env(ENV)
    assert env["cpu_count"] == 4 and env["affinity"] == 4
    assert env["head"] == "7a3455a6d2c6fe082cdaa07ca2b69800849cba84"
    assert env["MemTotal_mb"] == 15589 and env["python"] == "3.12.16"
    assert "pytest-xdist 3.8.0" in env["packages"]
    assert env["cpu_max"] == "(exit 1, no output)"   # said, not hidden


def test_pytest_log_yields_the_summary_counts_and_pytest_s_own_seconds():
    got = xt.read_pytest_log(LOG)
    assert got["passed"] == 6550 and got["skipped"] == 27 and got["xfailed"] == 2
    assert got["pytest_s"] == pytest.approx(4366.77)
    assert got["cpu_s"] == pytest.approx(6012.3 + 401.7)
    assert got["step_wall_s"] == pytest.approx(4380.1)
    assert got["max_single_rss_mb"] == 1822


@pytest.mark.parametrize("drop, named", [("6550 passed", "summary line"),
                                         ("[rss] peak RSS", "[rss] peak RSS")])
def test_a_log_missing_a_load_bearing_line_is_refused_not_zeroed(drop, named):
    with pytest.raises(xt.Refusal) as e:
        xt.read_pytest_log(LOG.replace(drop, "XXXX"))
    assert named in str(e.value), "the refusal must name the line it could not find"


def test_a_summary_line_under_xdist_is_read_the_same_way():
    got = xt.read_pytest_log(LOG.replace(" in 4366.77s (1:12:46)", " in 2512.40s (0:41:52)"))
    assert got["pytest_s"] == pytest.approx(2512.40)


def test_a_failing_summary_line_is_read_not_refused():
    """A red candidate is a finding the table must show, with its counts."""
    got = xt.read_pytest_log(LOG.replace("6550 passed", "6549 passed, 1 failed"))
    assert got["passed"] == 6549 and got["failed"] == 1


# ---- the table ------------------------------------------------------------------
def test_one_run_dir_becomes_one_row_with_every_cell_from_a_file(tmp_path):
    d = write_run(tmp_path, "n2", 1)
    run = xt.read_run_dir(d)
    assert (run.label, run.repeat) == ("n2", 1)
    assert run.job_wall_min is None            # no jobs record yet
    assert run.peak_tree_rss_mb == 3091 and run.max_processes == 12
    assert run.verdict == "PASS" and run.counts == UNION["counts"]


def test_the_jobs_api_record_supplies_whole_job_minutes_per_name(tmp_path):
    d = write_run(tmp_path, "n2", 1)
    write_run(tmp_path, "n1", 1)
    jobs = tmp_path / "jobs.json"
    jobs.write_text(json.dumps(JOBS))
    t = xt.build_table([d, tmp_path / "xdist-n1-r1"], jobs)
    by = {r.label: r for r in t.runs}
    assert by["n2"].job_wall_min == pytest.approx(25 + 11 / 60)      # 14:37:08 -> 15:02:19
    assert by["n2"].runner == "GitHub Actions 1000679031"
    assert by["n2"].step_wall_api_min == pytest.approx(24 + 25 / 60)  # 14:37:40 -> 15:02:05
    assert by["n1"].job_wall_min == pytest.approx(73 + 32 / 60)
    assert by["n1"].step_wall_api_min is None                   # no step record: said so


DROPPED = object()
N2 = "tools-n2-r1"
A_STAMP = "must be a timestamp as the Actions API writes it (2026-11-28T14:37:08Z)"
NOT_A_STRING = ((5, "5"), (True, "true"), (["x"], "['x']"))


def not_a_stamp(true: str) -> tuple:
    """(a value, how a refusal spells it) for values that are not a timestamp
    as the Actions API writes ``true``: not a string; falsy; or a string
    fromisoformat() takes that the API never wrote -- the bare date, the
    zoneless time, the basic format, an offset for the zone, a fraction --
    and one of the right shape that is not a date."""
    date, clock = true[:10], true[11:19]
    zoneless = f"{date}T{clock}"
    other = (date, zoneless, f"{date.replace('-', '')}T{clock.replace(':', '')}",
             f"{zoneless}+00:00", f"{zoneless}.0Z")
    return (("soon", "'soon'"), ("yesterday", "'yesterday'"), (5, "5"), ("", "''"), (0, "0"),
            (False, "false"), (True, "true"), ([], "[]"), ({}, "{}"),
            *((v, repr(v)) for v in other), ("2026-13-45T25:61:61Z", "'2026-13-45T25:61:61Z'"))


def n2_jobs(**fields) -> dict:
    """JOBS with the n2 job's fields replaced; ``DROPPED`` drops a field."""
    doc = json.loads(json.dumps(JOBS))
    for k, v in fields.items():
        if v is DROPPED:
            del doc["jobs"][0][k]
        else:
            doc["jobs"][0][k] = v
    return doc


def pytest_step(**fields) -> list:
    """The n2 job's ``steps``: its one step, the pytest step, with the fields
    replaced; ``DROPPED`` drops a field."""
    step = dict(JOBS["jobs"][0]["steps"][0])
    for k, v in fields.items():
        if v is DROPPED:
            del step[k]
        else:
            step[k] = v
    return [step]


def refused_jobs() -> list:
    """(label, jobs document, the refusal after ``tools-n2-r1: ``) for every
    field ``_attach_jobs`` reads, each with values the Actions API does not
    write. This list is the issue's same-shape search, one entry per shape.

    Through the CLI on ``a6f8dd74``: a stamp raised ValueError ('soon'),
    AttributeError (5, True, a list, a dict) or TypeError (a naive value
    against the zoned other end); ``""``, ``0`` and ``False`` passed
    ``not job.get('completed_at')`` as "no record", and a bare date at both
    ends read as a wall of 0.0; a stamp in another spelling read as the
    right number. A ``steps`` that is not a list raised TypeError, one
    holding something that is not an object AttributeError; a step name that
    is not a string became "(no step record)". ``runner_name`` and
    ``conclusion`` of another type, and a span that runs backwards, were read
    without a word (the runner column printed ``5``, the wall was negative).
    ``null`` is not in this list: it is the API's own "not recorded", pinned
    below."""
    n2, step = JOBS["jobs"][0], JOBS["jobs"][0]["steps"][0]
    m = [(f"{f}={v!r}", n2_jobs(**{f: v}), f"{f} {A_STAMP}, not {s}")
         for f in ("completed_at", "started_at") for v, s in not_a_stamp(n2[f])]
    m += [("both ends a bare date", n2_jobs(completed_at="2026-11-28", started_at="2026-11-28"),
           f"completed_at {A_STAMP}, not '2026-11-28'")]
    m += [(f"steps={v!r}", n2_jobs(steps=v), f"steps must be an array, not {s}")
          for v, s in ((5, "5"), ("abc", "'abc'"), ({"a": 1}, "{'a': 1}"), (True, "true"))]
    m += [(f"steps[0]={v!r}", n2_jobs(steps=[v]), f"steps[0] must be an object, not {s}")
          for v, s in ((5, "5"), ("Set up job", "'Set up job'"), (["x"], "['x']"))]
    m += [(f"steps[0].name={v!r}", n2_jobs(steps=pytest_step(name=v)),
           f"steps[0]: name must be a string, not {s}") for v, s in NOT_A_STRING]
    m += [(f"steps[0].{f}={v!r}", n2_jobs(steps=pytest_step(**{f: v})),
           f"steps[0]: {f} {A_STAMP}, not {s}")
          for f in ("completed_at", "started_at") for v, s in not_a_stamp(step[f])]
    m += [(f"{f}={v!r}", n2_jobs(**{f: v}), f"{f} must be a string, not {s}")
          for f in ("runner_name", "conclusion") for v, s in NOT_A_STRING]
    m += [("completed_at before started_at", n2_jobs(completed_at="2026-11-28T14:37:07Z"),
           "completed_at 2026-11-28T14:37:07Z is before started_at 2026-11-28T14:37:08Z"),
          ("step completed_at before started_at",
           n2_jobs(steps=pytest_step(completed_at="2026-11-28T14:37:39Z")),
           "steps[0]: completed_at 2026-11-28T14:37:39Z is before started_at 2026-11-28T14:37:40Z")]
    return m


REFUSED_JOBS = refused_jobs()


@pytest.mark.parametrize("label, doc, named", REFUSED_JOBS, ids=[r[0] for r in REFUSED_JOBS])
def test_a_jobs_record_of_the_wrong_shape_is_refused_naming_the_job_and_the_field(
        tmp_path, capsys, label, doc, named):
    """Through main(), as a shell calls it: REFUSED (2) with the job and the
    field named, never another exception (exit 1), never a table holding a
    cell the mutation made up. The exact message is the proof that the refusal
    came from reading the mutated field, not from somewhere else on the way."""
    d = write_run(tmp_path, "n2", 1)
    jobs = tmp_path / "jobs.json"
    jobs.write_text(json.dumps(doc))
    assert xt.main([str(jobs), str(d)]) == 2, label
    out, err = capsys.readouterr()
    assert err == f"REFUSED: {N2}: {named}\n", label
    assert out == "", label


ISSUE_ROWS = [
    ("completed_at='soon'", n2_jobs(completed_at="soon"), "ValueError",
     f"completed_at {A_STAMP}, not 'soon'"),
    ("completed_at=5", n2_jobs(completed_at=5), "AttributeError",
     f"completed_at {A_STAMP}, not 5"),
    ("started_at='yesterday'", n2_jobs(started_at="yesterday"), "ValueError",
     f"started_at {A_STAMP}, not 'yesterday'"),
    ("steps=5", n2_jobs(steps=5), "TypeError", "steps must be an array, not 5"),
    ("steps[0].started_at='soon'", n2_jobs(steps=pytest_step(started_at="soon")), "ValueError",
     f"steps[0]: started_at {A_STAMP}, not 'soon'"),
    ("steps[0].completed_at=5", n2_jobs(steps=pytest_step(completed_at=5)), "AttributeError",
     f"steps[0]: completed_at {A_STAMP}, not 5"),
    ("runner_name=5", n2_jobs(runner_name=5), "read silently: the runner column printed 5",
     "runner_name must be a string, not 5"),
    ("completed_at=''", n2_jobs(completed_at=""),
     "read silently: '(no jobs record)'", f"completed_at {A_STAMP}, not ''"),
]


@pytest.mark.parametrize("label, doc, was, named", ISSUE_ROWS,
                         ids=[f"{r[0]} ({r[2]})" for r in ISSUE_ROWS])
def test_the_shipped_cli_exits_2_without_a_traceback_for_each_row_of_the_issue(
        tmp_path, label, doc, was, named):
    """What a shell sees for the rows of #2177, each with what it left on
    ``a6f8dd74``: an exception on a traceback, or a table that answered. The
    test above drives main(); this drives ``python tools/xdist_run_table.py
    jobs.json run-dir`` and reads the exit status and stderr, which is where
    the traceback was."""
    d = write_run(tmp_path, "n2", 1)
    jobs = tmp_path / "jobs.json"
    jobs.write_text(json.dumps(doc))
    r = subprocess.run([sys.executable, str(pathlib.Path(xt.__file__)), str(jobs), str(d)],
                       capture_output=True, text=True)
    assert r.returncode == 2, f"on a6f8dd74: {was}\n" + r.stdout + r.stderr
    assert "Traceback" not in r.stderr, r.stderr
    assert f"REFUSED: {N2}: {named}" in r.stderr, r.stderr
    assert r.stdout == "", r.stdout


def test_a_job_that_is_not_an_object_is_refused(tmp_path):
    """Not reachable through a file, where read_jobs() keys the jobs by name,
    but build_table() also takes a dict a caller built, as derive.py merges
    two files into one."""
    d = write_run(tmp_path, "n2", 1)
    with pytest.raises(xt.Refusal) as e:
        xt.build_table([d], {N2: 5})
    assert str(e.value) == f"{N2}: not a JSON object but 5"


@pytest.mark.parametrize("fields", [{"completed_at": DROPPED}, {"completed_at": None},
                                    {"started_at": DROPPED}, {"started_at": None}],
    ids=["completed-absent", "completed-null", "started-absent", "started-null"])
def test_a_wall_the_api_has_not_recorded_is_no_jobs_record(tmp_path, capsys, fields):
    """Pinned: the decision #2177 left open. An absent or null started_at /
    completed_at is the API's own spelling of "not recorded" -- a job still
    running -- and prints ``(no jobs record)`` exactly as a job the document
    does not hold: exit 0, no number, the cell saying so in words, the other
    rows kept. It is not a refusal, because the row claims nothing."""
    d = write_run(tmp_path, "n2", 1)
    jobs = tmp_path / "jobs.json"
    jobs.write_text(json.dumps(n2_jobs(**fields)))
    run = xt.build_table([d], jobs).runs[0]
    assert run.job_wall_min is None and run.runner == "" and run.conclusion == ""
    assert xt.main([str(jobs), str(d)]) == 0
    assert "(no jobs record)" in capsys.readouterr().out


@pytest.mark.parametrize("steps", [[], None, DROPPED, pytest_step(completed_at=None),
                                   pytest_step(started_at=None), pytest_step(completed_at=DROPPED)],
    ids=["empty", "null", "absent", "step-completed-null", "step-started-null",
         "step-completed-absent"])
def test_a_pytest_step_wall_the_api_has_not_recorded_is_no_step_record(tmp_path, steps):
    """The same decision one level down: the job's wall is still read, and the
    step's cell says ``(no step record)``."""
    d = write_run(tmp_path, "n2", 1)
    jobs = tmp_path / "jobs.json"
    jobs.write_text(json.dumps(n2_jobs(steps=steps)))
    run = xt.build_table([d], jobs).runs[0]
    assert run.job_wall_min == pytest.approx(25 + 11 / 60)
    assert run.step_wall_api_min is None and "(no step record)" in xt.Table([run]).render()


def test_a_runner_or_conclusion_the_api_has_not_recorded_is_blank_not_the_word_none(tmp_path):
    """``job.get("runner_name", "")`` gave None for an explicit null, and the
    runner column printed ``None`` as if it were a runner's name."""
    d = write_run(tmp_path, "n2", 1)
    jobs = tmp_path / "jobs.json"
    jobs.write_text(json.dumps(n2_jobs(runner_name=None, conclusion=None)))
    run = xt.build_table([d], jobs).runs[0]
    assert run.runner == "" and run.conclusion == ""
    assert run.job_wall_min == pytest.approx(25 + 11 / 60)
    assert "| n2 | 1 |  | 25.2 |" in xt.Table([run]).render()


def test_what_no_cell_reads_is_not_checked(tmp_path, capsys):
    """Checked where it is read, not where it is parsed. Of a step that is not
    the pytest step only the name is read; of a job whose wall the API has not
    recorded nothing more is read; of a job no run directory names nothing at
    all. None of them reaches a cell, so none of them is checked -- and the
    refusal names the job that was read."""
    d, d1 = write_run(tmp_path, "n2", 1), write_run(tmp_path, "n1", 1)
    jobs = tmp_path / "jobs.json"
    jobs.write_text(json.dumps(n2_jobs(steps=[{"name": "Set up job", "started_at": "soon",
                                                "completed_at": 5}] + pytest_step())))
    assert xt.build_table([d], jobs).runs[0].step_wall_api_min == pytest.approx(24 + 25 / 60)
    jobs.write_text(json.dumps(n2_jobs(completed_at=None, started_at="yesterday", runner_name=5)))
    assert xt.build_table([d], jobs).runs[0].job_wall_min is None
    doc = json.loads(json.dumps(JOBS))
    doc["jobs"][1]["completed_at"] = "soon"
    jobs.write_text(json.dumps(doc))
    assert xt.main([str(jobs), str(d)]) == 0
    assert "| n2 | 1 |" in capsys.readouterr().out
    assert xt.main([str(jobs), str(d), str(d1)]) == 2
    assert f"REFUSED: tools-n1-r1: completed_at {A_STAMP}, not 'soon'" in capsys.readouterr().err


def test_the_shipped_cli_still_renders_a_well_formed_jobs_record(tmp_path):
    """The control for the guard: the document the API's shape was written
    from, one of its jobs a failure -- a finding, well-formed -- still reaches
    the table with exit 0 and the minutes from before the guard."""
    d, d1 = write_run(tmp_path, "n2", 1), write_run(tmp_path, "n1", 1)
    jobs = tmp_path / "jobs.json"
    doc = json.loads(json.dumps(JOBS))
    doc["jobs"][1]["conclusion"] = "failure"
    jobs.write_text(json.dumps(doc))
    r = subprocess.run([sys.executable, str(pathlib.Path(xt.__file__)), str(jobs), str(d), str(d1)],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "| n2 | 1 | GitHub Actions 1000679031 | 25.2 | 24.4 |" in r.stdout, r.stdout
    assert "| n1 | 1 | GitHub Actions 1000679035 | 73.5 | (no step record) |" in r.stdout, r.stdout
    assert "REFUSED" not in r.stderr, r.stderr


def test_every_job_the_actions_api_wrote_on_the_hosted_runs_passes_the_shape_guard(tmp_path):
    """The guard's external referent: not this file's idea of a jobs document
    but the two the Actions API wrote for the hosted runs of #1947
    (docs/ci-tools-xdist-measurement-2026-11-28.md), read the way derive.py
    reads them: two files merged into one dict. Every one of their 540
    timestamps parses with the API's own format string, which is the shape the
    guard pins, and every wall is what that parse gives, so the guard is
    neither too strict for the only real records there are nor reading them
    its own way. Too strict, and it would refuse the table the document
    quotes."""
    import datetime as dt

    def minutes(started: str, completed: str) -> float:
        def parse(s: str) -> dt.datetime:
            return dt.datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ")
        return (parse(completed) - parse(started)).total_seconds() / 60

    hosted = (pathlib.Path(__file__).resolve().parent.parent / "docs"
              / "ci-tools-xdist-measurement-2026-11-28")
    jobs, dirs, stamps, walls, step_walls = {}, [], [], {}, {}
    for f in ("jobs-xdist.json", "jobs-shards.json"):
        (tmp_path / f).write_bytes((hosted / f).read_bytes())
        jobs.update(xt.read_jobs(tmp_path / f))
        for job in json.loads((hosted / f).read_text())["jobs"]:
            label, repeat = job["name"][6:].rsplit("-r", 1)
            dirs.append(write_run(tmp_path, label, int(repeat)))
            walls[job["name"]] = minutes(job["started_at"], job["completed_at"])
            step = next(s for s in job["steps"] if s["name"].startswith("every tools/ test"))
            step_walls[job["name"]] = minutes(step["started_at"], step["completed_at"])
            stamps += [s[k] for s in job["steps"] for k in ("started_at", "completed_at")]
    stamps += [j[k] for j in jobs.values() for k in ("started_at", "completed_at")]
    assert len(jobs) == 18 and len(stamps) == 540 and all(len(s) == 20 for s in stamps)
    runs = xt.build_table(dirs, jobs).runs
    assert len(runs) == 18
    for r in runs:
        name = f"tools-{r.label}-r{r.repeat}"
        assert r.job_wall_min == pytest.approx(walls[name]), name
        assert r.step_wall_api_min == pytest.approx(step_walls[name]), name
        assert r.runner == jobs[name]["runner_name"] and r.conclusion == jobs[name]["conclusion"]


def test_a_run_with_no_jobs_record_keeps_a_blank_that_says_blank(tmp_path):
    t = xt.build_table([write_run(tmp_path, "n8", 3)])
    text = t.render()
    assert "n8" in text and "3" in text and "(no jobs record)" in text


def test_the_rendered_table_has_a_row_per_run_and_a_header(tmp_path):
    dirs = [write_run(tmp_path, "n1", 1), write_run(tmp_path, "n2", 1)]
    jobs = tmp_path / "jobs.json"
    jobs.write_text(json.dumps(JOBS))
    text = xt.build_table(dirs, jobs).render()
    lines = text.splitlines()
    assert lines[0].startswith("| candidate | repeat |")
    assert len(lines) == 4                       # header, rule, two rows
    assert "6550" in text and "3091" in text and "4366.77" in text
    assert text.count("6678 ran once; outcomes identical to baseline") == 2
    assert "UNION BROKEN" not in text


def test_the_union_cell_separates_what_ran_from_how_it_came_out(tmp_path):
    """Every hosted run of #1947 passed the union; what differed was outcomes.
    A cell that said only FAIL would hide that, and one that said only PASS
    would hide the rest."""
    d = write_run(tmp_path, "n8", 1, union=dict(UNION, verdict="FAIL", outcome_diffs=[
        {"nodeid": "a::b", "baseline": "PASSED", "candidate": "FAILED"}]))
    text = xt.build_table([d]).render()
    assert "6678 ran once; 1 outcome differences vs baseline" in text
    d = write_run(tmp_path, "n8", 2, union=dict(UNION, verdict="FAIL", missing=["a::b"]))
    text = xt.build_table([d]).render()
    assert "UNION BROKEN: 1 not run exactly once" in text


def test_a_broken_record_refuses_the_whole_table_rather_than_a_row(tmp_path):
    good = write_run(tmp_path, "n1", 1)
    bad = write_run(tmp_path, "n2", 1, log=LOG.replace("[mem] peak tree RSS", "X"))
    with pytest.raises(xt.Refusal) as e:
        xt.build_table([good, bad])
    assert "n2" in str(e.value) and "xdist-n2-r1" in str(e.value)


# ---- a record of the wrong SHAPE is REFUSED (2) naming the run, the file and
# the field (#2163). read_run_dir did int(mem["peak_tree_rss_mb"]) and
# u["verdict"] bare, so a malformed union.json or mem.json left main() as a
# TypeError or ValueError: "Traceback ... exit 1" for a record that could not be
# read. The guard is on the TYPE, not the conversion. int() takes true (1),
# "3091" and 3091.9 (cut to 3091) without a word, and len() takes the length of
# any string, so "missing": "abc" rendered as "UNION BROKEN: 3 not run exactly
# once" -- a number nobody measured. main()'s handler is deliberately not widened
# to TypeError/ValueError: build_table holds logic, and there such an exception
# is a bug of ours, never a refusal (tools/refusal.py).
DELETE, DIR = "delete", "dir"
#: the cells of the clean record, each from a file
CLEAN = dict(verdict="PASS", expected=6678, counts=UNION["counts"], outcome_diffs=0, union_holes=0,
             peak_tree_rss_mb=3091, max_processes=12, cpus=4, mem_total_mb=15589,
             head=ENV.splitlines()[1].split()[1])
NOT_CHECKED = dict(CLEAN, verdict="(not checked)", expected=0, counts={})


def _set(k, v):
    return lambda doc: dict(doc, **{k: v})


def _drop(k):
    return lambda doc: {x: w for x, w in doc.items() if x != k}


def mutations() -> list[tuple]:
    """(file, label, content, cells) for every mutation of one record below.
    ``content`` is bytes, ``DELETE``, ``DIR`` or a function of the JSON
    document. ``cells`` is None where the record must be REFUSED, else the
    cells of the Run a lenient reading may still return."""
    m = []
    for f in ("env.txt", "pytest.log", "mem.json", "union.json"):
        m += [(f, "file is a directory", DIR, None),
              (f, "file is not utf-8", b"\xff\xfe\x00\xfa", None)]
    m += [("env.txt", "file is missing", DELETE, None),
          ("pytest.log", "file is missing", DELETE, None),
          ("mem.json", "file is missing", DELETE, None),
          ("env.txt", "file is empty: no cell reads env.txt", b"",
           dict(CLEAN, cpus=None, mem_total_mb=None, head=None)),
          ("pytest.log", "file is empty", b"", None), ("mem.json", "file is empty", b"", None),
          ("union.json", "file is empty", b"", None),
          ("union.json", "file is missing: the optional fourth file", DELETE, NOT_CHECKED)]
    for f in ("mem.json", "union.json"):
        m.append((f, "file is not json", b"not json", None))
        for doc in (None, [], 5, "x", {}):
            m.append((f, f"whole record is {json.dumps(doc)}", json.dumps(doc).encode(), None))
    for k in ("peak_tree_rss_mb", "max_processes"):
        m.append(("mem.json", f"field {k} missing", _drop(k), None))
        m += [("mem.json", f"field {k} = {v!r}", _set(k, v), None)
              for v in (True, False, None, "3091", 3091.9, 3091.0, -1, [], {})]
    m.append(("mem.json", "field samples = 'many': no cell reads it",
              _set("samples", "many"), CLEAN))
    m += [("union.json", "field verdict missing", _drop("verdict"), None),
          ("union.json", "field verdict = 5", _set("verdict", 5), None),
          ("union.json", "field verdict = None", _set("verdict", None), None),
          ("union.json", "field verdict = True", _set("verdict", True), None),
          ("union.json", "field verdict = ''", _set("verdict", ""), None),
          ("union.json", "field verdict = 'PAS'", _set("verdict", "PAS"), None),
          ("union.json", "field verdict = 'pass'", _set("verdict", "pass"), None),
          ("union.json", "field verdict = []", _set("verdict", []), None),
          ("union.json", "field verdict = {}", _set("verdict", {}), None),
          ("union.json", "field verdict = FAIL: a finding, well-formed", _set("verdict", "FAIL"),
           dict(CLEAN, verdict="FAIL")),
          ("union.json", "field summary = 5: no cell reads it", _set("summary", 5), CLEAN),
          ("union.json", "field expected missing", _drop("expected"), dict(CLEAN, expected=0)),
          ("union.json", "field expected = 5: an integer is the record's claim",
           _set("expected", 5), dict(CLEAN, expected=5)),
          ("union.json", "field counts missing", _drop("counts"), dict(CLEAN, counts={})),
          ("union.json", "field counts = {}", _set("counts", {}), dict(CLEAN, counts={}))]
    not_a_count = ("6678", "abc", True, None, -1, 6678.5, [], {})
    not_an_object = ("6678", "abc", True, None, 5, -1, 6678.5, [])
    not_an_array = ("6678", "abc", True, None, 5, -1, 6678.5, {})
    arrays = ("outcome_diffs", "missing", "extra", "duplicate")
    for k, bad in (("expected", not_a_count), ("counts", not_an_object),
                   *[(k, not_an_array) for k in arrays]):
        m += [("union.json", f"field {k} = {v!r}", _set(k, v), None) for v in bad]
    for k in ("outcome_diffs", "missing", "extra", "duplicate"):
        m.append(("union.json", f"field {k} missing", _drop(k), CLEAN))
        m.append(("union.json", f"field {k} = []", _set(k, []), CLEAN))
    for old, new in ((" in 4366.77s", " in .s"), (" in 4366.77s", " in 1.2.3s"),
                     ("user 6012.3s", "user .s"), ("wall 4380.1s", "wall ..s")):
        m.append(("pytest.log", f"{old!r} read as {new!r}", LOG.replace(old, new).encode(), None))
    m += [("pytest.log", "'at 2000.5s' read as 'at .s': no cell reads it",
           LOG.replace("at 2000.5s", "at .s").encode(), CLEAN),
          ("pytest.log", "'6550 passed' read as '99999999999999999999999 passed': "
           "the record's claim",
           LOG.replace("6550 passed", "99999999999999999999999 passed").encode(), CLEAN),
          ("pytest.log", "'max processes 12' read as 'max processes 999': mem.json's is the cell",
           LOG.replace("max processes 12", "max processes 999").encode(), CLEAN)]
    return m


MUTATIONS = mutations()


def cells_of(run) -> dict:
    return {k: getattr(run, k) for k in CLEAN}


IDS = [f"{f}: {label}" for f, label, _, _ in MUTATIONS]


@pytest.mark.parametrize("i", range(len(MUTATIONS)), ids=IDS)
def test_a_mutated_record_is_refused_naming_the_run_or_returns_what_is_stated(tmp_path, i):
    """Through build_table, as main() calls it: either REFUSED with the run
    named, or exactly the cells stated for that record -- never another
    exception (a traceback, exit 1), never a cell the mutation made up."""
    f, _, content, cells = MUTATIONS[i]
    d = write_run(tmp_path, "n2", 1)
    p = d / f
    if content is DELETE:
        p.unlink()
    elif content is DIR:
        p.unlink()
        p.mkdir()
    elif callable(content):
        p.write_text(json.dumps(content(json.loads(p.read_text()))))
    else:
        p.write_bytes(content)
    try:
        run = xt.build_table([d]).runs[0]
    except xt.Refusal as exc:
        assert cells is None, f"REFUSED, but this record is read leniently by design: {exc}"
        assert "xdist-n2-r1" in str(exc), "the refusal must name the run: " + str(exc)
        return
    assert cells is not None, "read silently: " + repr(cells_of(run))
    assert cells_of(run) == cells, cells_of(run)


@pytest.mark.parametrize("mem, named", [
    (dict(MEM, peak_tree_rss_mb="many"),
     "mem.json: peak_tree_rss_mb must be a non-negative integer, not 'many'"),
    (dict(MEM, peak_tree_rss_mb=True),
     "mem.json: peak_tree_rss_mb must be a non-negative integer, not true"),
    (dict(MEM, peak_tree_rss_mb=3091.9),
     "mem.json: peak_tree_rss_mb must be a non-negative integer, not 3091.9"),
    (dict(MEM, max_processes=True),
     "mem.json: max_processes must be a non-negative integer, not true"),
    (dict(MEM, max_processes=-1), "mem.json: max_processes must be a non-negative integer, not -1"),
    ({k: v for k, v in MEM.items() if k != "max_processes"}, "mem.json: max_processes is missing"),
    ([], "mem.json: not a JSON object but [], so peak_tree_rss_mb cannot be read"),
    (None, "mem.json: not a JSON object but null, so peak_tree_rss_mb cannot be read"),
], ids=["row-4-many", "peak-true", "peak-float", "processes-true", "processes-negative",
        "processes-missing", "row-4-list", "row-4-null"])
def test_a_mem_json_of_the_wrong_shape_is_refused_naming_the_field(tmp_path, mem, named):
    with pytest.raises(xt.Refusal) as e:
        xt.build_table([write_run(tmp_path, "n2", 1, mem=mem)])
    assert f"xdist-n2-r1: {named}" == str(e.value), str(e.value)


@pytest.mark.parametrize("union, named", [
    ([], "union.json: not a JSON object but [], so verdict cannot be read"),
    (None, "union.json: not a JSON object but null, so verdict cannot be read"),
    ({}, "union.json: verdict is missing"),
    (dict(UNION, verdict=5), "union.json: verdict must be PASS, FAIL or REFUSED, not 5"),
    (dict(UNION, verdict="PAS"), "union.json: verdict must be PASS, FAIL or REFUSED, not 'PAS'"),
    (dict(UNION, expected="6678"),
     "union.json: expected must be a non-negative integer, not '6678'"),
    (dict(UNION, expected=True), "union.json: expected must be a non-negative integer, not true"),
    (dict(UNION, counts=5), "union.json: counts must be an object, not 5"),
    (dict(UNION, outcome_diffs="abc"), "union.json: outcome_diffs must be an array, not 'abc'"),
    (dict(UNION, missing="abc"), "union.json: missing must be an array, not 'abc'"),
], ids=["row-3-list", "row-3-null", "verdict-missing", "verdict-number", "verdict-typo",
        "expected-string", "expected-true", "counts-number", "diffs-string", "missing-string"])
def test_a_union_json_of_the_wrong_shape_is_refused_naming_the_field(tmp_path, union, named):
    with pytest.raises(xt.Refusal) as e:
        xt.build_table([write_run(tmp_path, "n2", 1, union=union)])
    assert f"xdist-n2-r1: {named}" == str(e.value), str(e.value)


@pytest.mark.parametrize("f, content, named", [
    ("env.txt", b"\xff\xfe\x00\xfa", "env.txt is not UTF-8 text"),
    ("mem.json", b"\xff\xfe\x00\xfa", "mem.json is not UTF-8 text"),
    ("union.json", b"\xff\xfe\x00\xfa", "union.json is not UTF-8 text"),
    ("union.json", b"not json", "union.json is not JSON: "),
    ("union.json", b"", "union.json is not JSON: "),
], ids=["env-not-utf8", "mem-not-utf8", "union-not-utf8", "union-not-json", "union-empty"])
def test_a_record_that_is_not_text_or_not_json_is_refused_naming_it(tmp_path, f, content, named):
    """These left as UnicodeDecodeError (a traceback) or, for union.json, as a
    bare JSONDecodeError that main() turned into 'REFUSED: Expecting value...'
    -- the right exit code naming no run and no file."""
    d = write_run(tmp_path, "n2", 1)
    (d / f).write_bytes(content)
    with pytest.raises(xt.Refusal) as e:
        xt.build_table([d])
    assert f"xdist-n2-r1: {named}" in str(e.value), str(e.value)


def test_a_log_line_whose_number_is_not_a_number_is_refused_naming_the_line():
    """'in .s', 'in 1.2.3s', 'user .s': the parsers' [\\d.]+ matched them and
    float() raised ValueError -- a traceback for a line that is not of the
    producer's shape, where a MISSING line of the same kind was already
    REFUSED."""
    for (old, new), producer, token in (((" in 4366.77s", " in .s"), "pytest", "'.'"),
                                         ((" in 4366.77s", " in 1.2.3s"), "pytest", "'1.2.3'"),
                                         (("user 6012.3s", "user .s"), "run_with_rss.py", "'.'"),
                                         (("wall 4380.1s", "wall ..s"), "run_with_rss.py", "'..'")):
        with pytest.raises(xt.Refusal) as e:
            xt.read_pytest_log(LOG.replace(old, new))
        want = f"is not a line {producer} writes: {token} is not a number of seconds"
        assert want in str(e.value), (new, str(e.value))


@pytest.mark.parametrize("kw, named", [
    (dict(union=[]), "union.json: not a JSON object but [], so verdict cannot be read"),
    (dict(mem=dict(MEM, peak_tree_rss_mb="many")),
     "mem.json: peak_tree_rss_mb must be a non-negative integer, not 'many'"),
], ids=["row-3-union-list", "row-4-peak-many"])
def test_the_shipped_cli_exits_2_without_a_traceback_for_a_malformed_record(tmp_path, kw, named):
    """What a shell sees for the issue's rows 3 and 4. The tests above drive
    build_table(); this drives ``python tools/xdist_run_table.py``."""
    d = write_run(tmp_path, "n1", 1, **kw)
    r = subprocess.run([sys.executable, str(pathlib.Path(xt.__file__)), str(d)],
                       capture_output=True, text=True)
    assert r.returncode == 2, r.stdout + r.stderr
    assert "Traceback" not in r.stderr, r.stderr
    assert f"REFUSED: xdist-n1-r1: {named}" in r.stderr, r.stderr
    assert "| candidate |" not in r.stdout, r.stdout      # no half-rendered table


def test_the_shipped_cli_still_renders_a_fail_union_record(tmp_path):
    """The control for the guard: a union.json that says FAIL is a finding,
    well-formed, and must still reach the table with exit 0."""
    d = write_run(tmp_path, "n8", 1, union=dict(UNION, verdict="FAIL", outcome_diffs=[
        {"nodeid": "a::b", "baseline": "PASSED", "candidate": "FAILED"}]))
    r = subprocess.run([sys.executable, str(pathlib.Path(xt.__file__)), str(d)],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "6678 ran once; 1 outcome differences vs baseline" in r.stdout, r.stdout
    assert "REFUSED" not in r.stderr, r.stderr


def test_every_record_the_producers_wrote_on_the_hosted_runs_passes_the_shape_guard(tmp_path):
    """The guard's external referent: not this file's idea of a record, but
    the 18 that tools/mem_peak.py and check_collection_union.py wrote on the
    hosted runs of #1947 (docs/ci-tools-xdist-measurement-2026-11-28.md), six
    of them FAIL with 7 to 13 outcome differences. A guard too strict for any
    of them would refuse the table the document's numbers come from."""
    records = (pathlib.Path(__file__).resolve().parent.parent / "docs"
               / "ci-tools-xdist-measurement-2026-11-28")
    dirs = sorted(records.glob("xdist-*-r*"))
    assert len(dirs) >= 18, [d.name for d in dirs]
    runs = []
    for src in dirs:
        d = tmp_path / src.name
        d.mkdir()
        for f in ("env.txt", "mem.json", "union.json"):
            (d / f).write_bytes((src / f).read_bytes())
        # the committed tail starts at the summary line and holds every line read
        (d / "pytest.log").write_bytes((src / "pytest-tail.txt").read_bytes())
        runs.append(xt.read_run_dir(d))
    assert {r.verdict for r in runs} == {"PASS", "FAIL"}
    assert all(r.expected == 6678 and r.peak_tree_rss_mb > 0 and r.max_processes > 0 for r in runs)
    text = xt.Table(sorted(runs, key=lambda r: r.key)).render()
    assert text.count(" ran once; ") == len(runs) and "UNION BROKEN" not in text


def test_the_cli_writes_markdown(tmp_path, capsys):
    d = write_run(tmp_path, "n1", 1)
    assert xt.main([str(d)]) == 0
    assert "| candidate |" in capsys.readouterr().out
    assert xt.main([]) == 2
    assert xt.main([str(tmp_path / "nope")]) == 2


# ---- a jobs file that cannot be used is REFUSED (2), never a traceback (#2152).
# read_jobs() ran before main()'s guard, so a missing or malformed jobs.json
# reached a shell as "Traceback ... exit 1" -- the code that means FAIL. The
# last five documents are rule 8's adversary for the issue's own tuple: valid
# JSON of the wrong shape raises TypeError, and bytes that are not text raise
# UnicodeDecodeError, so each still escaped with exit 1 until the guard named
# them. read_jobs() only parses, so neither can be a bug of ours in disguise.
@pytest.mark.parametrize("doc", [
    None,
    b"not json",
    b"{}",
    json.dumps({"jobs": [{"conclusion": "success"}]}).encode(),
    b"\xff\xfe",
    b"[]",
    b"null",
    b'{"jobs": 5}',
    b'{"jobs": [[1]]}',
], ids=["missing", "not-json", "no-jobs-key", "no-name-key", "not-utf8",
        "top-level-list", "top-level-null", "jobs-not-a-list", "job-not-an-object"])
def test_a_jobs_file_that_cannot_be_used_is_refused_not_a_traceback(tmp_path, capsys, doc):
    d = write_run(tmp_path, "n1", 1)
    jobs = tmp_path / "jobs.json"
    if doc is not None:
        jobs.write_bytes(doc)
    assert xt.main([str(jobs), str(d)]) == 2
    err = capsys.readouterr().err
    assert err.startswith("REFUSED:"), err


def test_a_jobs_path_that_is_a_directory_is_refused(tmp_path, capsys):
    """Unreadable: read_text() on a directory. Chosen over chmod because a
    test running as root can read anything."""
    d = write_run(tmp_path, "n1", 1)
    (tmp_path / "dir.json").mkdir()
    assert xt.main([str(tmp_path / "dir.json"), str(d)]) == 2
    assert capsys.readouterr().err.startswith("REFUSED:")


@pytest.mark.parametrize("doc", [
    None,
    b"[]",
    b'{"jobs":{}}',
    b'{"jobs":""}',
    b'{"jobs":[{"name":null}]}',
    b'{"jobs":[{"name":5}]}',
    b'{"jobs":' + b"9" * 4301,
], ids=["missing", "top-level-list", "jobs-empty-dict", "jobs-empty-string",
        "name-null", "name-int", "int-digit-limit"])
def test_the_shipped_cli_exits_2_without_a_traceback(tmp_path, doc):
    """What a shell sees. The tests above drive main(); this drives
    ``python tools/xdist_run_table.py`` and reads the exit status and stderr,
    which is where the traceback was."""
    d = write_run(tmp_path, "n1", 1)
    jobs = tmp_path / "jobs.json"
    if doc is not None:
        jobs.write_bytes(doc)
    r = subprocess.run([sys.executable, str(pathlib.Path(xt.__file__)),
                        str(jobs), str(d)],
                       capture_output=True, text=True)
    assert r.returncode == 2, r.stderr
    assert "Traceback" not in r.stderr, r.stderr
    assert "REFUSED:" in r.stderr, r.stderr


def test_the_shipped_cli_still_accepts_an_empty_jobs_list(tmp_path):
    """Control: ``{"jobs":[]}`` is a valid document with no matching job, so
    the table prints with blank job columns and exits 0."""
    d = write_run(tmp_path, "n1", 1)
    jobs = tmp_path / "jobs.json"
    jobs.write_text('{"jobs": []}')
    r = subprocess.run([sys.executable, str(pathlib.Path(xt.__file__)),
                        str(jobs), str(d)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert "(no jobs record)" in r.stdout


def test_a_refused_jobs_file_emits_no_table(tmp_path):
    d = write_run(tmp_path, "n1", 1)
    jobs = tmp_path / "jobs.json"
    jobs.write_text('{"jobs":{}}')
    r = subprocess.run([sys.executable, str(pathlib.Path(xt.__file__)),
                        str(jobs), str(d)], capture_output=True, text=True)
    assert r.returncode == 2 and r.stdout == "", (r.returncode, r.stdout)


# ---- two jobs of one name are REFUSED, never the last one's wall (#2209).
# read_jobs() keyed the document blind, ``{j["name"]: j ...}``, so a re-run's
# record -- ``?filter=all`` returns every attempt, and a re-run keeps its name
# -- replaced the measured job, and the table printed its wall, exit 0: 1.0
# where 73.5 belonged, carried into the summary's min/median/max. A lookup by
# name cannot say which of the two is meant, so neither is read.
MEASURED = ("2026-11-28T14:37:08Z", "2026-11-28T15:50:40Z")  # 73.5 min
RERUN = ("2026-11-28T14:37:08Z", "2026-11-28T14:38:08Z")  # 1.0 min


def _job(name, span, runner_name="GitHub Actions 1000679035"):
    return {"name": name, "conclusion": "success", "runner_name": runner_name,
            "started_at": span[0], "completed_at": span[1], "steps": []}


def _cli(tmp_path, *jobs):
    """The shipped CLI on one run directory and a jobs document of ``jobs``."""
    d = write_run(tmp_path, "n1", 1)
    jobs_json = tmp_path / "jobs.json"
    jobs_json.write_text(json.dumps({"jobs": list(jobs)}))
    return subprocess.run([sys.executable, str(pathlib.Path(xt.__file__)),
                           str(jobs_json), str(d)], capture_output=True, text=True)


def test_the_shipped_cli_refuses_two_jobs_of_one_name(tmp_path):
    """The issue's own row: the measured job, then a re-run also named
    ``tools-n1-r1``. Before the fix: ``| 1.0 |`` in the cell, exit 0."""
    r = _cli(tmp_path, _job("tools-n1-r1", MEASURED), _job("tools-n1-r1", RERUN))
    assert r.returncode == 2, (r.returncode, r.stdout, r.stderr)
    assert r.stdout == "", r.stdout
    assert r.stderr.startswith("REFUSED:"), r.stderr
    assert "Traceback" not in r.stderr, r.stderr
    assert "'tools-n1-r1'" in r.stderr and "2 times" in r.stderr, r.stderr


def test_the_shipped_cli_still_reads_the_one_job_document(tmp_path):
    """Control: the same document without the re-run prints the measured wall."""
    r = _cli(tmp_path, _job("tools-n1-r1", MEASURED))
    assert r.returncode == 0, r.stderr
    assert "| GitHub Actions 1000679035 | 73.5 |" in r.stdout, r.stdout
    assert "1.0 |" not in r.stdout.split("pytest's own")[0], r.stdout


def test_a_re_run_listed_first_is_refused_too(tmp_path):
    """Which of the two came last is the defect's own accident; the order
    of the document is not a choice of the reader's."""
    r = _cli(tmp_path, _job("tools-n1-r1", RERUN), _job("tools-n1-r1", MEASURED))
    assert r.returncode == 2 and r.stdout == "", (r.returncode, r.stdout)
    assert "'tools-n1-r1'" in r.stderr and "2 times" in r.stderr, r.stderr


def test_read_jobs_names_the_count_of_a_threefold_name(tmp_path):
    p = tmp_path / "jobs.json"
    p.write_text(json.dumps({"jobs": [_job("tools-n2-r1", MEASURED), _job("tools-n1-r1", MEASURED),
                                      _job("tools-n1-r1", RERUN), _job("tools-n1-r1", RERUN)]}))
    with pytest.raises(xt.Refusal) as e:
        xt.read_jobs(p)
    assert "'tools-n1-r1'" in str(e.value) and "3 times" in str(e.value), str(e.value)


def test_read_jobs_keeps_names_that_differ_only_in_case(tmp_path):
    """Not a duplicate: another string is another key, to this lookup as to
    the API's."""
    p = tmp_path / "jobs.json"
    p.write_text(json.dumps({"jobs": [_job("tools-n1-r1", MEASURED), _job("tools-N1-R1", RERUN)]}))
    assert set(xt.read_jobs(p)) == {"tools-n1-r1", "tools-N1-R1"}


def test_read_jobs_refuses_a_name_two_documents_share(tmp_path):
    """derive.py's shape (``jobs.update(read_jobs(f))``): two documents keyed
    into one dict collapsed across files exactly as one document did within
    itself."""
    a, b = tmp_path / "jobs-xdist.json", tmp_path / "jobs-shards.json"
    a.write_text(json.dumps({"jobs": [_job("tools-n1-r1", MEASURED)]}))
    b.write_text(json.dumps({"jobs": [_job("tools-n1-r1", RERUN), _job("tools-s0-r1", MEASURED)]}))
    jobs = xt.read_jobs(a)
    with pytest.raises(xt.Refusal) as e:
        xt.read_jobs(b, into=jobs)
    assert "jobs-shards.json" in str(e.value) and "'tools-n1-r1'" in str(e.value), str(e.value)
    assert set(jobs) == {"tools-n1-r1"}, "the dict read before is left as it was"


def test_read_jobs_merges_two_documents_that_share_no_name(tmp_path):
    """Control: the xdist and the shards document, as derive.py reads them."""
    a, b = tmp_path / "jobs-xdist.json", tmp_path / "jobs-shards.json"
    a.write_text(json.dumps({"jobs": [_job("tools-n1-r1", MEASURED), _job("tools-n2-r1", RERUN)]}))
    b.write_text(json.dumps({"jobs": [_job("tools-s0-r1", MEASURED)]}))
    jobs = xt.read_jobs(a)
    merged = xt.read_jobs(b, into=jobs)
    assert set(merged) == {"tools-n1-r1", "tools-n2-r1", "tools-s0-r1"}
    assert merged["tools-n1-r1"] is jobs["tools-n1-r1"] and set(jobs) == {"tools-n1-r1", "tools-n2-r1"}
