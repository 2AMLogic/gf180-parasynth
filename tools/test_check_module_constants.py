"""Controls for `tools/check_module_constants.py` (issue #2241).

The guard exists because #2230 reached `main`: two branches each added a
module-level ``NOT_A_FINITE_NUMBER = ...`` to tools/test_check_m1a_selection.py,
about 130 lines apart. git merged both hunks with no textual conflict, each
branch's own ``tools`` check was green over a file holding only its binding, and
the union failed 23 tests on every open PR. The defect existed only in the union
and only at import, so no per-PR check that does not run the union could see it.

Every control drives the guard as it ships -- a subprocess -- so the exit code
and the printed verdict are both exercised (docs/verification-rules.md rules 1,
2, 5 and 8):

* start red on the defect that shipped, read straight out of history rather than
  reconstructed: ``git show 7314c2c9:tools/test_check_m1a_selection.py`` must
  exit 1 naming ``NOT_A_FINITE_NUMBER`` and lines 58 and 192, and the repaired
  file must exit 0. The acceptance criterion is also stated as the file's own
  text, so a guard bug cannot satisfy it;
* must NOT fire: ``TRACES += [...]`` accumulation (five benign sites on main),
  a ``NAME = ...`` line inside a string literal (a grep guard fires on that
  text), mutually exclusive ``if``/``else``, ``match`` and ``try`` branches, the
  same literal twice, and the scopes the issue rules out. Where the design says
  the guard should LIST the pair it declines to fail, the control asserts the
  listing, so "seen and not fired" cannot be confused with "never read";
* must fire, each an input that would defeat a lazier guard: two conditional
  bindings with no ``else``, a ``try``/``except`` fallback, ``X: T = "a"`` then
  ``X = "b"``, ``1`` then ``True`` (equal under ``==``, different constants), a
  chained target, and a nested binding followed by an outer one;
* must REFUSE (exit 2): zero files parsed, a directory with no Python file, a
  root that is not a directory, and a file it cannot parse -- each carries its
  file count, because ``0`` over nothing reads as clean;
* the root's own path components must not skip the tree: a root under
  ``.loom/`` (every Loom worktree) sees its defect, while the skip set still
  applies BELOW the root.

The shipped tree must exit 0 with a file count that clears the floor
tools/refusal_exit_census.py uses, so a skip set that ate the tree cannot read
as clean.

Outcomes are distinguished on purpose. A defect is exit 1 (``FAIL``: a result);
a precondition that was not met is exit 2 (``REFUSED``: nothing was measured),
per tools/exit_contract.py.
"""
from __future__ import annotations

import pathlib
import re
import subprocess
import sys

import pytest
import yaml

import check_workflows as cw

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tools" / "check_module_constants.py"
PRE_REPAIR_COMMIT = "7314c2c9"
PRE_REPAIR_PATH = "tools/test_check_m1a_selection.py"
VERDICT = re.compile(r"^(\w+): files parsed: (\d+)")
NOT_FIRED_RE = re.compile(r"same literal (\d+), not comparable (\d+), exclusive branches (\d+)")
MIN_FILES = 300


def _run(root: pathlib.Path) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPT), "--root", str(root)],
                          capture_output=True, text=True, check=False)


def _tree(root: pathlib.Path, name: str, text: str) -> pathlib.Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / name).write_text(text)
    return root


def _verdict(proc: subprocess.CompletedProcess) -> tuple[str, int]:
    first = proc.stdout.splitlines()[0] if proc.stdout else ""
    m = VERDICT.match(first)
    assert m, f"the verdict line does not carry the file count: {proc.stdout!r}"
    return m.group(1), int(m.group(2))


def _listed(proc: subprocess.CompletedProcess) -> tuple[int, int, int]:
    m = NOT_FIRED_RE.search(proc.stdout)
    assert m, f"no 'not fired, reported' line: {proc.stdout!r}"
    same, not_comparable, exclusive = (int(g) for g in m.groups())
    return same, not_comparable, exclusive


# ---------------------------------------------------------------------------
# the shipped tree
# ---------------------------------------------------------------------------

def test_the_shipped_tree_is_ok_and_says_how_many_files_it_read():
    proc = _run(ROOT)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert _verdict(proc)[0] == "OK", proc.stdout
    assert _verdict(proc)[1] >= MIN_FILES, proc.stdout
    assert "Traceback" not in proc.stderr


# ---------------------------------------------------------------------------
# start red: the file that shipped, read back from history
# ---------------------------------------------------------------------------

def _pre_repair() -> str:
    proc = subprocess.run(
        ["git", "-C", str(ROOT), "show", f"{PRE_REPAIR_COMMIT}:{PRE_REPAIR_PATH}"],
        capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        pytest.skip(f"REFUSED: {PRE_REPAIR_COMMIT} is not in this clone's history "
                    f"({proc.stderr.strip()}); the shipped defect cannot be read back")
    return proc.stdout


def test_start_red_the_file_that_shipped_is_failed_and_named(tmp_path):
    text = _pre_repair()
    assert len(re.findall(r"^NOT_A_FINITE_NUMBER = ", text, re.M)) == 2
    proc = _run(_tree(tmp_path, "test_check_m1a_selection.py", text))
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert _verdict(proc) == ("FAIL", 1), proc.stdout
    assert "NOT_A_FINITE_NUMBER" in proc.stdout
    assert re.search(r"line 58\b", proc.stdout), proc.stdout
    assert re.search(r"line 192\b", proc.stdout), proc.stdout


def test_the_repaired_file_passes(tmp_path):
    text = (ROOT / PRE_REPAIR_PATH).read_text()
    assert len(re.findall(r"^NOT_A_FINITE_NUMBER = ", text, re.M)) == 1
    proc = _run(_tree(tmp_path, "test_check_m1a_selection.py", text))
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert _verdict(proc) == ("OK", 1), proc.stdout


# ---------------------------------------------------------------------------
# must not fire -- (name, source, "not comparable" / "exclusive" / "same" counts)
# ---------------------------------------------------------------------------

NOT_FIRED = [
    ("augassign-accumulation",
     "TRACES: list = []\n\nTRACES += [dict(a=1)]\n\nTRACES += [dict(b=2)]\n", (0, 3, 0)),
    ("same-literal-twice", 'SEP = "/"\nSEP = "/"\n', (1, 0, 0)),
    ("if-else-branches",
     'import sys\n\nif sys.platform == "win32":\n    SEP = "a"\nelse:\n    SEP = "b"\n',
     (0, 0, 1)),
    ("match-cases",
     'import sys\n\nmatch sys.platform:\n    case "win32":\n        SEP = "a"\n'
     '    case _:\n        SEP = "b"\n', (0, 0, 1)),
    ("try-handler-versus-else",
     'try:\n    pass\nexcept OSError:\n    SEP = "a"\nelse:\n    SEP = "b"\n', (0, 0, 1)),
    ("tuple-unpack-rebind-is-listed-not-fired",
     'SEP = "a"\nSEP, OTHER = "b", 1\n', (0, 1, 0)),
    ("non-literal-rebind-is-listed-not-fired",
     'import os\n\nSEP = "a"\nSEP = os.sep\n', (0, 1, 0)),
    ("assignment-text-inside-a-string",
     'HELP = """\nSEP = "a"\nSEP = "b"\n"""\n', (0, 0, 0)),
    ("lower-case-name", 'sep = "a"\nsep = "b"\n', (0, 0, 0)),
    ("function-bodies",
     'def a():\n    SEP = "/"\n\n\ndef b():\n    SEP = "\\\\\"\n', (0, 0, 0)),
    ("class-bodies",
     'class A:\n    SEP = "/"\n\n\nclass B:\n    SEP = "\\\\\"\n', (0, 0, 0)),
    ("global-rebind-inside-a-function",
     'INJECT = None\n\n\ndef set_inject(v):\n    global INJECT\n    INJECT = v\n', (0, 0, 0)),
    ("annotated-without-value-then-plain",
     'SEP: str\nSEP = "b"\n', (0, 0, 0)),
]


@pytest.mark.parametrize("name,source,counts", NOT_FIRED, ids=[n for n, _, _ in NOT_FIRED])
def test_must_not_fire(tmp_path, name, source, counts):
    proc = _run(_tree(tmp_path, "m.py", source))
    assert proc.returncode == 0, f"{name}: {proc.stdout}{proc.stderr}"
    assert _verdict(proc) == ("OK", 1), proc.stdout
    assert _listed(proc) == counts, proc.stdout


# ---------------------------------------------------------------------------
# must fire -- each would defeat a lazier guard
# ---------------------------------------------------------------------------

FIRED = [
    ("two-conditional-bindings-without-else",
     'import a, b\n\nif a.ON:\n    SEP = "/"\nif b.ON:\n    SEP = "\\\\\"\n', "SEP", 4, 6),
    ("try-except-fallback",
     'try:\n    SEP = "/"\n    raise ValueError\nexcept ValueError:\n    SEP = "\\\\\"\n',
     "SEP", 2, 5),
    ("nested-binding-then-outer",
     'import a\n\nif a.ON:\n    SEP = "/"\nSEP = "\\\\\"\n', "SEP", 4, 5),
    ("annotated-with-value-then-plain", 'SEP: str = "/"\nSEP = "\\\\\"\n', "SEP", 1, 2),
    ("chained-target", "A = B = 1\nB = 2\n", "B", 1, 2),
    ("one-then-true", "LIMIT = 1\nLIMIT = True\n", "LIMIT", 1, 2),
    ("a-binding-inside-a-with-block-then-outer",
     'import a\n\nwith a.ctx():\n    SEP = "/"\nSEP = "\\\\\"\n', "SEP", 4, 5),
]


@pytest.mark.parametrize("name,source,constant,first,second", FIRED,
                         ids=[n for n, *_ in FIRED])
def test_must_fire(tmp_path, name, source, constant, first, second):
    proc = _run(_tree(tmp_path, "m.py", source))
    assert proc.returncode == 1, f"{name}: {proc.stdout}{proc.stderr}"
    assert _verdict(proc) == ("FAIL", 1), proc.stdout
    pair = [ln for ln in proc.stdout.splitlines() if f": {constant} at line " in ln]
    assert len(pair) == 1, proc.stdout
    assert f"at line {first} (" in pair[0] and f"then line {second} (" in pair[0], pair[0]


# ---------------------------------------------------------------------------
# must REFUSE -- nothing was measured
# ---------------------------------------------------------------------------

def _refused(root: pathlib.Path) -> subprocess.CompletedProcess:
    proc = _run(root)
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert "Traceback" not in proc.stderr, proc.stderr
    return proc


def test_zero_files_parsed_is_refused_not_ok(tmp_path):
    proc = _refused(tmp_path)
    assert _verdict(proc) == ("REFUSED", 0), proc.stdout
    assert "no-python-file" in proc.stdout


def test_a_directory_with_no_python_file_is_refused(tmp_path):
    (tmp_path / "notes.txt").write_text("not python")
    proc = _refused(tmp_path)
    assert _verdict(proc) == ("REFUSED", 0), proc.stdout


def test_a_root_that_is_not_a_directory_is_refused(tmp_path):
    proc = _refused(tmp_path / "absent")
    assert _verdict(proc) == ("REFUSED", 0), proc.stdout
    assert "not-a-directory" in proc.stdout


def test_a_file_it_cannot_parse_is_refused_and_named(tmp_path):
    _tree(tmp_path, "good.py", "A = 1\n")
    _tree(tmp_path, "broken.py", "def (\n")
    proc = _refused(tmp_path)
    assert _verdict(proc) == ("REFUSED", 1), proc.stdout
    assert "unparsable-file" in proc.stdout
    assert "broken.py" in proc.stdout


# ---------------------------------------------------------------------------
# the skip set applies BELOW the root, never to the root's own path
# ---------------------------------------------------------------------------

def test_a_root_under_a_loom_path_component_is_not_skipped(tmp_path):
    root = _tree(tmp_path / ".loom" / "worktrees" / "issue-1", "m.py", 'SEP = "a"\nSEP = "b"\n')
    proc = _run(root)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert _verdict(proc) == ("FAIL", 1), proc.stdout


def test_directories_below_the_root_are_still_skipped(tmp_path):
    _tree(tmp_path, "m.py", 'SEP = "a"\nSEP = "b"\n')
    _tree(tmp_path / ".venv" / "lib", "site.py", 'X = "a"\nX = "b"\n')
    _tree(tmp_path / ".loom", "installed.py", 'X = "a"\nX = "b"\n')
    _tree(tmp_path / "__pycache__", "c.py", 'X = "a"\nX = "b"\n')
    proc = _run(tmp_path)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert _verdict(proc) == ("FAIL", 1), proc.stdout
    assert proc.stdout.count(" m.py:") == 1, proc.stdout


# ---------------------------------------------------------------------------
# wiring -- a gate nothing invokes fails exactly the same way
# ---------------------------------------------------------------------------

def test_the_guard_is_a_job_in_make_verify():
    makefile = (ROOT / "Makefile").read_text()
    verify = makefile.split("\nverify:", 1)[1].split("\n\n", 1)[0]
    assert "tools/check_module_constants.py" in verify, (
        "`make verify` no longer runs the module-constant guard")


def test_the_guard_runs_on_the_pull_request_and_can_block_it():
    workflow = yaml.safe_load((ROOT / ".github/workflows/rungs.yml").read_text())
    blocks, reason = cw.step_would_block_pull_request(
        workflow, "tools", "tools/check_module_constants.py")
    assert blocks, (
        "rungs.yml's `tools` job no longer runs the module-constant guard in a "
        f"way that can block a pull request: {reason}")
