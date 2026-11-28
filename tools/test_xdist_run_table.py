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
