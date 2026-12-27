#!/usr/bin/env python3
"""One table row per hosted run, every cell parsed from that run's record.

Issue #1947 measured ``pytest tools/`` on 1, 2, auto and 8 pytest-xdist
workers, three runs each, on GitHub-hosted ``ubuntu-24.04`` runners (the
workflow is reproduced in ``docs/ci-tools-xdist-measurement-2026-11-28.md``).
Each run uploaded four files, and this reads exactly those:

``env.txt``      the runner: cpus, memory, package versions, the commit
``pytest.log``   pytest's own output, inside ``tools/run_with_rss.py`` inside
                 ``tools/mem_peak.py`` -- their ``[rss]`` / ``[mem]`` lines
                 bracket pytest's summary line
``mem.json``     ``tools/mem_peak.py``'s record: the peak of the SUM of VmRSS
                 over the whole process tree
``union.json``   ``tools/check_collection_union.py --json``: did every test
                 run exactly once, with the baseline's outcomes

Why a tool and not a hand. The table is the document's numbers, and a number
typed from a log is a claim: #1816's measurement recorded seven figures that
were wrong before they were right, each by hand. So each cell is parsed here,
each parser is pinned by ``tools/test_xdist_run_table.py`` to a line of the
exact shape its producer writes, and a record missing a load-bearing line is
REFUSED (exit 2) -- never shown as a blank, because a blank reads as zero and
zero is a number. So is a record of the wrong shape (#2163): a ``mem.json`` or
``union.json`` that is not a JSON object, a count that is not an integer, a
verdict the check never writes. That refusal names the run, the file and the
field, and it is raised in ``read_run_dir`` -- ``main()`` does not catch
``TypeError``/``ValueError``, because past the record those are a bug of this
tool and must stay a traceback.

Two wall times appear per run on purpose. ``job wall`` is the Actions API's
``started_at`` to ``completed_at`` for the whole job (checkout, pip, apt, the
run, the collection, the upload), the same measure the #1816 table used, so
the two documents compare like with like. ``pytest's own`` is the ``in <t>s``
of pytest's summary line. The difference between them is overhead that no
worker count can remove.

Usage::

    python tools/xdist_run_table.py jobs.json run-dir [run-dir ...]
    python tools/xdist_run_table.py run-dir [run-dir ...]        # no job wall

``jobs.json`` is ``gh api repos/<owner>/<repo>/actions/runs/<id>/jobs``. A
run directory is one ``actions/download-artifact`` directory, named
``xdist-<candidate>-r<repeat>``.
"""
from __future__ import annotations

import datetime as dt
import json
import pathlib
import re
import statistics
import sys
from dataclasses import dataclass, field

import refusal

PASS, REFUSED = "PASS", "REFUSED"
CANDIDATES = ("n1", "n2", "nauto", "n8")
#: the three verdicts ``check_collection_union.py`` writes to a ``union.json``
VERDICTS = ("PASS", "FAIL", "REFUSED")
SUMMARY = re.compile(r"^((?:\d+ (?:passed|failed|skipped|xfailed|xpassed|errors?|warnings?),? ?)+)"
                     r" in ([\d.]+)s")
RSS = re.compile(r"^\[rss\] peak RSS (\d+) MB\s+user ([\d.]+)s\s+sys ([\d.]+)s\s+wall ([\d.]+)s")
MEM = re.compile(r"^\[mem\] peak tree RSS (\d+) MB at ([\d.]+)s\s+samples (\d+)\s+"
                 r"max processes (\d+)\s+wall ([\d.]+)s")
COUNT = re.compile(r"(\d+) (passed|failed|skipped|xfailed|xpassed|errors?)")
API_TIME = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")
A_STAMP = "must be a timestamp as the Actions API writes it (2026-11-28T14:37:08Z)"
PYTEST_STEP = "every tools/ test"


class Refusal(refusal.Refused, Exception):
    pass


def read_env(text: str) -> dict:
    """The workflow's ``key value`` lines, each value up to the end of its
    line; ``meminfo`` and ``cpu_count`` lines are split into numeric fields."""
    env = {}
    for line in text.splitlines():
        key, _, value = line.partition(" ")
        env[key] = value.strip()
        for name, n in re.findall(r"(MemTotal|MemAvailable):\s+(\d+) kB", line):
            env[f"{name}_mb"] = int(n) // 1024
        for name, n in re.findall(r"\b(cpu_count|affinity) (\d+)", line):
            env[name] = int(n)
    return env


def _number(token: str, line: str, producer: str) -> float:
    """A seconds value off a load-bearing line. The parsers' number group is
    ``[\\d.]+``, which also takes '.', '..' and '1.2.3': float() raised there,
    a traceback where a MISSING line of the same kind was already REFUSED
    (#2163)."""
    try:
        return float(token)
    except ValueError:
        raise Refusal(f"the log's {line.strip()[:100]!r} is not a line {producer} writes: "
                      f"{token!r} is not a number of seconds") from None


def read_pytest_log(text: str) -> dict:
    """pytest's summary line and the two wrappers' final lines."""
    out = {}
    for line in text.splitlines():
        m = SUMMARY.match(line.strip())
        if m:
            out.update({w: int(n) for n, w in COUNT.findall(m.group(1))})
            out["pytest_s"] = _number(m.group(2), line, "pytest")
            out["summary_line"] = line.strip()
        m = RSS.match(line.strip())
        if m:
            out["max_single_rss_mb"] = int(m.group(1))
            out["user_s"] = _number(m.group(2), line, "run_with_rss.py")
            out["sys_s"] = _number(m.group(3), line, "run_with_rss.py")
            out["step_wall_s"] = _number(m.group(4), line, "run_with_rss.py")
        m = MEM.match(line.strip())
        if m:
            out["mem_peak_mb"] = int(m.group(1))
        m = re.match(r"^\[(mem|rss)\] exit (\d+)", line)
        if m:
            out[f"{m.group(1)}_exit"] = int(m.group(2))
        m = re.match(r"^\[(mem|rss)\] TERMINATED BY (\w+)", line)
        if m:
            out[f"{m.group(1)}_signal"] = m.group(2)
    if "pytest_s" not in out:
        raise Refusal(f"no pytest summary line ('<n> passed ... in <t>s') in the log")
    if "step_wall_s" not in out:
        raise Refusal("no '[rss] peak RSS' line in the log: run_with_rss.py did not finish")
    if "mem_peak_mb" not in out:
        raise Refusal("no '[mem] peak tree RSS' line in the log: mem_peak.py did not finish")
    out["cpu_s"] = out["user_s"] + out["sys_s"]
    out.setdefault("passed", 0)
    for k in ("failed", "skipped", "xfailed", "xpassed", "error", "errors"):
        out.setdefault(k, 0)
    out["error"] = out["error"] + out["errors"]
    return out


@dataclass
class Run:
    label: str = ""
    repeat: int = 0
    dir: str = ""
    head: str = ""
    cpus: int | None = None
    mem_total_mb: int | None = None
    runner: str = ""
    conclusion: str = ""
    job_wall_min: float | None = None
    step_wall_api_min: float | None = None
    step_wall_s: float = 0.0
    pytest_s: float = 0.0
    cpu_s: float = 0.0
    peak_tree_rss_mb: int = 0
    max_processes: int = 0
    counts: dict = field(default_factory=dict)          # the union check's tally
    summary_counts: dict = field(default_factory=dict)   # pytest's own line
    summary_line: str = ""
    verdict: str = ""                                   # the check's overall verdict
    expected: int = 0                                   # what the collection lists
    outcome_diffs: int = 0
    union_holes: int = 0
    exits: dict = field(default_factory=dict)

    @property
    def cpu_over_wall(self) -> float:
        return self.cpu_s / self.step_wall_s if self.step_wall_s else 0.0

    @property
    def key(self) -> tuple:
        return (CANDIDATES.index(self.label) if self.label in CANDIDATES else 99,
                self.label, self.repeat)


def _t(s: str) -> dt.datetime:
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))


def _text(path: pathlib.Path, errors: str = "strict") -> str:
    """One record of a run as text, or a Refusal naming the run and the file.
    Only the log is read with ``errors="replace"``: it is pytest's output."""
    try:
        return path.read_text(errors=errors)
    except OSError as exc:
        raise Refusal(f"{path.parent.name}: {path.name}: {exc.strerror}") from exc
    except UnicodeDecodeError:
        raise Refusal(f"{path.parent.name}: {path.name} is not UTF-8 text") from None


def _json(path: pathlib.Path):
    text = _text(path)
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise Refusal(f"{path.parent.name}: {path.name} is not JSON: {exc}") from exc


def _shown(v) -> str:
    """A JSON value as JSON spells it, for a refusal's message."""
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "true" if v else "false"
    return repr(v)


def _is_count(v) -> bool:
    """A count as its producer wrote it. ``int(v)`` alone takes ``true`` (1),
    ``"3091"`` and ``3091.9`` (cut to 3091) without a word."""
    return type(v) is int and v >= 0


def _is_verdict(v) -> bool:
    return v in VERDICTS


def _is_object(v) -> bool:
    return isinstance(v, dict)


def _is_array(v) -> bool:
    return isinstance(v, list)


_ABSENT = object()
A_COUNT = "a non-negative integer"


def _field(doc, name: str, ok, want: str, where: str, default=_ABSENT):
    """``doc[name]`` of the shape its producer writes, or a Refusal naming the
    run, the file and the field (#2163). With ``default`` the field is
    optional: absent is ``default``; present and of another shape is REFUSED.
    What this table does not read is not checked."""
    if not isinstance(doc, dict):
        raise Refusal(f"{where}: not a JSON object but {_shown(doc)}, "
                      f"so {name} cannot be read")
    if name not in doc:
        if default is not _ABSENT:
            return default
        raise Refusal(f"{where}: {name} is missing")
    v = doc[name]
    if not ok(v):
        raise Refusal(f"{where}: {name} must be {want}, not {_shown(v)}")
    return v


def read_run_dir(path) -> Run:
    path = pathlib.Path(path)
    m = re.fullmatch(r"xdist-(.+)-r(\d+)", path.name)
    if not m:
        raise Refusal(f"{path.name}: not named xdist-<candidate>-r<repeat>")
    run = Run(label=m.group(1), repeat=int(m.group(2)), dir=path.name)
    env = read_env(_text(path / "env.txt"))
    log_text = _text(path / "pytest.log", errors="replace")
    try:
        log = read_pytest_log(log_text)
    except Refusal as exc:               # the parser speaks of the log, not of the run
        raise Refusal(f"{path.name}: {exc}") from exc
    mem = _json(path / "mem.json")
    run.head, run.cpus, run.mem_total_mb = env.get("head"), env.get("cpu_count"), env.get("MemTotal_mb")
    for k in ("step_wall_s", "pytest_s", "cpu_s", "summary_line", "user_s", "sys_s",
              "max_single_rss_mb", "passed", "failed", "skipped", "xfailed", "xpassed",
              "error", "mem_exit", "rss_exit"):
        if k in log:
            setattr(run, k, log[k])
    run.summary_counts = {k: log[k] for k in ("passed", "failed", "skipped", "xfailed", "xpassed", "error")}
    where = f"{path.name}: mem.json"
    run.peak_tree_rss_mb = _field(mem, "peak_tree_rss_mb", _is_count, A_COUNT, where)
    run.max_processes = _field(mem, "max_processes", _is_count, A_COUNT, where)
    if run.peak_tree_rss_mb != log["mem_peak_mb"]:
        raise Refusal(f"{path.name}: mem.json says peak {run.peak_tree_rss_mb} MB and the "
                      f"log's [mem] line says {log['mem_peak_mb']}: two records, one run")
    union = path / "union.json"
    if union.exists():
        where = f"{path.name}: union.json"
        u = _json(union)
        run.verdict = _field(u, "verdict", _is_verdict, "PASS, FAIL or REFUSED", where)
        run.expected = _field(u, "expected", _is_count, A_COUNT, where, 0)
        run.counts = _field(u, "counts", _is_object, "an object", where, {})
        run.outcome_diffs = len(_field(u, "outcome_diffs", _is_array, "an array", where, []))
        run.union_holes = sum(len(_field(u, k, _is_array, "an array", where, []))
                              for k in ("missing", "extra", "duplicate"))
    else:
        run.verdict = "(not checked)"
    return run


def read_jobs(path, into: dict | None = None) -> dict:
    """``{'tools-n2-r1': job}`` from the Actions API's jobs document.

    A name the document holds twice is REFUSED (#2209). Keyed blind, the
    later job replaced the earlier and nothing said so: a re-run's record --
    ``?filter=all`` returns every attempt, and a re-run keeps its name --
    printed its wall where the measured one belonged, exit 0. A lookup by
    name cannot say which of the two is meant, so neither is read. With
    ``into``, the jobs read before are keyed the same way, and a name among
    them is REFUSED too: two documents merged by name collapse as one does.
    That dict is left as it was."""
    p = pathlib.Path(path)
    try:
        doc = json.loads(p.read_text())
    except ValueError as exc:  # JSONDecodeError, UnicodeDecodeError, and the
        # int-digit-limit ValueError the decoder raises before it sees a brace
        raise Refusal(f"{p.name}: jobs file is not usable JSON: {exc}") from exc
    if not isinstance(doc, dict) or not isinstance(doc.get("jobs"), list):
        raise Refusal(f"{p.name}: jobs file must be an object whose 'jobs' is a list")
    for j in doc["jobs"]:
        if not isinstance(j, dict) or not isinstance(j.get("name"), str):
            raise Refusal(f"{p.name}: every entry in 'jobs' must be an object "
                          f"with a string 'name', got {j!r:.80}")
    jobs = {} if into is None else dict(into)
    for j in doc["jobs"]:
        name = j["name"]
        if name in jobs:
            n = sum(1 for other in doc["jobs"] if other["name"] == name)
            where = (f"appears {n} times" if n > 1
                     else "is also among the jobs read before this file")
            raise Refusal(f"{p.name}: job name {name!r} {where}, and a lookup "
                          f"by name cannot say which of them is meant")
        jobs[name] = j
    return jobs


def _attach_jobs(run: Run, jobs: dict | None) -> None:
    """The job's wall and its pytest step's wall, off the job's record.

    Every field read here is checked against the shape the Actions API
    writes, and one of another shape is REFUSED naming the job and the field
    (#2177). Until then ``_t()`` raised ValueError and AttributeError here and
    a ``steps`` of another type TypeError: a traceback with exit 1, FAIL's
    code, where the truth is "could not run". ``main()``'s handler is
    deliberately not widened to those, because past the record such an
    exception is a bug of this tool (tools/refusal.py), never a refusal.

    Absent or null is the API's own "not recorded", a job or a step still
    running: the cell says ``(no jobs record)`` or ``(no step record)``, as
    for a job the document does not hold. That is not a refusal, because the
    cell claims no number. What no cell reads is not checked: a job that no
    run directory names, or anything of a job past a wall it has not
    recorded."""
    if jobs is None:
        return
    name = f"tools-{run.label}-r{run.repeat}"
    job = jobs.get(name)
    if job is None:
        return
    if not isinstance(job, dict):
        raise Refusal(f"{name}: not a JSON object but {_spelt(job)}")
    done = _api_time(name, "completed_at", job.get("completed_at"))
    if done is None:
        return
    begun = _api_time(name, "started_at", job.get("started_at"))
    if begun is None:
        return
    run.job_wall_min = _minutes(name, begun, done)
    run.runner = _api_text(name, "runner_name", job.get("runner_name"))
    run.conclusion = _api_text(name, "conclusion", job.get("conclusion"))
    run.step_wall_api_min = _step_minutes(name, job.get("steps"))


def _spelt(v) -> str:
    """A JSON value as JSON spells it, for a refusal's message."""
    if v is None:
        return "null"
    if v is True:
        return "true"
    if v is False:
        return "false"
    return repr(v)


def _api_time(where: str, field: str, value) -> dt.datetime | None:
    """``started_at`` / ``completed_at`` of a job or a step as the Actions API
    writes it (``2026-11-28T14:37:08Z``; all 540 in the two jobs documents of
    docs/ci-tools-xdist-measurement-2026-11-28 are), or None when the API has
    not recorded it. The shape is pinned, not the parse: fromisoformat() alone
    also takes a bare date, a zoneless time and an offset for the zone. It is
    still parsed under guard, because the shape admits
    ``2026-13-45T25:61:61Z``, which is not a date."""
    if value is None:
        return None
    want = f"{where}: {field} {A_STAMP}"
    if not isinstance(value, str) or not API_TIME.fullmatch(value):
        raise Refusal(f"{want}, not {_spelt(value)}")
    try:
        return _t(value)
    except ValueError:
        raise Refusal(f"{want}, not {_spelt(value)}") from None


def _api_text(where: str, field: str, value) -> str:
    """A string field, ``""`` when the API has not recorded it."""
    if value is None:
        return ""
    if not isinstance(value, str):
        raise Refusal(f"{where}: {field} must be a string, not {_spelt(value)}")
    return value


def _api_stamp(t: dt.datetime) -> str:
    """A parsed API timestamp as the API spelt it."""
    return t.isoformat(timespec="seconds").replace("+00:00", "Z")


def _minutes(where: str, begun: dt.datetime, done: dt.datetime) -> float:
    """Minutes from ``started_at`` to ``completed_at``. A span that runs
    backwards is REFUSED: the input that defeats a guard on shape alone,
    well-shaped and a number nobody measured."""
    if done < begun:
        raise Refusal(f"{where}: completed_at {_api_stamp(done)} is before "
                      f"started_at {_api_stamp(begun)}")
    return (done - begun).total_seconds() / 60


def _step_minutes(name: str, steps) -> float | None:
    """The pytest step's wall, off the first step named ``every tools/ test
    ...`` with both its times recorded; None when there is none. Of the other
    steps only the name is read, to find that one, so only it is checked."""
    if steps is None:
        return None
    if not isinstance(steps, list):
        raise Refusal(f"{name}: steps must be an array, not {_spelt(steps)}")
    for i, step in enumerate(steps):
        where = f"{name}: steps[{i}]"
        if not isinstance(step, dict):
            raise Refusal(f"{where} must be an object, not {_spelt(step)}")
        if not _api_text(where, "name", step.get("name")).startswith(PYTEST_STEP):
            continue
        done = _api_time(where, "completed_at", step.get("completed_at"))
        if done is None:
            continue
        begun = _api_time(where, "started_at", step.get("started_at"))
        if begun is None:
            continue
        return _minutes(where, begun, done)
    return None


@dataclass
class Table:
    runs: list[Run] = field(default_factory=list)

    def render(self) -> str:
        return render(self.runs)

    def render_summary(self) -> str:
        return render_summary(self.runs)


def build_table(run_dirs, jobs=None) -> Table:
    if jobs is not None and not isinstance(jobs, dict):
        jobs = read_jobs(jobs)
    runs = []
    for d in run_dirs:
        runs.append(read_run_dir(d))     # its refusals name the run
    runs.sort(key=lambda r: r.key)
    for r in runs:
        _attach_jobs(r, jobs)
    return Table(runs)


def _f(v, spec=".1f", blank="") -> str:
    return blank if v is None else format(v, spec)


HEAD = ("| candidate | repeat | runner | job wall (min) | pytest step (min, API) | "
        "pytest's own (s) | CPU user+sys (s) | CPU / wall | peak tree RSS (MB) | "
        "max processes | pytest's summary line | collection union |")


def render(runs: list[Run]) -> str:
    lines = [HEAD, "|" + "---|" * 12]
    for r in runs:
        step = _f(r.step_wall_api_min, ".1f", "(no step record)")
        if r.union_holes:
            union = f"UNION BROKEN: {r.union_holes} not run exactly once"
        else:
            union = f"{r.expected} ran once; " + (
                f"{r.outcome_diffs} outcome differences vs baseline"
                if r.outcome_diffs else "outcomes identical to baseline")
        lines.append(
            f"| {r.label} | {r.repeat} | {r.runner} | {_f(r.job_wall_min, '.1f', '(no jobs record)')} | "
            f"{step} | {r.pytest_s:.2f} | {r.cpu_s:.0f} | {r.cpu_over_wall:.2f} | "
            f"{r.peak_tree_rss_mb} | {r.max_processes} | {r.summary_line} | {union} |")
    return "\n".join(lines)


def render_summary(runs: list[Run]) -> str:
    """Per candidate: n, and min / median / max of the whole-job wall time."""
    lines = ["| candidate | runs | job wall min | job wall median | job wall max | "
             "pytest's own median (s) | CPU / wall median | peak tree RSS max (MB) |",
             "|---|---|---|---|---|---|---|---|"]
    for label in CANDIDATES:
        group = [r for r in runs if r.label == label]
        if not group:
            continue
        walls = [r.job_wall_min for r in group if r.job_wall_min is not None]
        if walls:
            wall = f"{min(walls):.1f} | {statistics.median(walls):.1f} | {max(walls):.1f}"
        else:
            wall = "(no jobs record) |  | "
        lines.append(f"| {label} | {len(group)} | {wall} | "
                     f"{statistics.median(r.pytest_s for r in group):.0f} | "
                     f"{statistics.median(r.cpu_over_wall for r in group):.2f} | "
                     f"{max(r.peak_tree_rss_mb for r in group)} |")
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    jobs = None
    dirs = list(argv)
    try:
        if argv and argv[0].endswith(".json"):
            jobs = read_jobs(argv[0])
            dirs = argv[1:]
    except (Refusal, OSError, KeyError, json.JSONDecodeError, UnicodeDecodeError,
            TypeError) as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2
    if not dirs:
        print(__doc__, file=sys.stderr)
        print("REFUSED: no run directories given", file=sys.stderr)
        return 2
    try:
        table = build_table(dirs, jobs)
    except (Refusal, OSError, KeyError, json.JSONDecodeError) as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2
    print(table.render())
    print()
    print(table.render_summary())
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
