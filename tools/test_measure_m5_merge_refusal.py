#!/usr/bin/env python3
"""Exit-status controls for the `--merge` fence of the two M5 operating-level
tools (#2215): a drive key held by more than one merge file must leave the
process as REFUSED (2), never as a report read off whichever file came last.

THE DEFECT, as measured on origin/main @ 5751d27a (2026-11-29): both
`--merge` paths merged per-drive records with
`rows.update(json.loads(p.read_text())["rows"])`, so a drive measured in two
files kept the later file's row and nothing said so, and `select()` judged
the sweep on that row. Red-first on that tree: every refusal control below
passed the fence -- the in-process ones handed `select()` the later file's
row, the exit-status one wrote a report and exited 0 -- and the disjoint
controls were green, as they must be on any tree.

A key held twice inside ONE file is the same defect one layer down, and it
is the input that defeats an across-files check (verification-rules rule 8):
`json.loads` collapses a repeated object key before any check on the parsed
dict could see it, so a file made by concatenating two jobs' rows reads as
one row per drive with no trace of the other.

THE KNOWN ANSWER, independent of anything this repository models: a sweep
split across jobs measures each drive once, so two rows for one drive cannot
both be it, and nothing may be selected. The refusal names the drive key and
every file holding it.

WHAT THE TOOLS OWE, and what these controls assert:

  across files   exit 2, exactly one `REFUSED: <reason>` line on stdout naming
                 the drive key and both files; no traceback; no --out report
  within a file  REFUSED naming the key and the file, wherever the repeat
                 sits: the rows table (a drive measured twice in one job's
                 file), a row (a metric named twice), or the document (two
                 `rows` tables)
  disjoint       every row of every file reaches `select()` under the key it
                 was written with, and the report is written -- green on the
                 pre-fix tree, and it must stay green

The exit-status control runs the real file in a real interpreter (the process
a batch runner sees) through the real `select()`; the rest run the real
`main()` / `_run()` in this process with `select()` replaced by a recorder.
Nothing is measured or rendered here: the baseline row carries the error
dict the real selection reads, and every candidate row is a refused one.
"""
from __future__ import annotations

import importlib
import json
import pathlib
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import exit_contract                                     # noqa: E402

BASE_DRIVE = "0.75"      # the frozen baseline drive, a literal
ERRORS = {"Gain": -17.0, "Foldback energy": 0.0, "Clipping": 0,
          "Envelope attack": 1.0, "Harmonic shape": 0.5}
MODULES = ["measure_m5_operating_level", "measure_m5_saw_drive"]


def _row(drive: str, origin: str) -> dict:
    """A per-drive record in the shape the tools write for a refused drive;
    `origin` says which file (or which copy) the row came from."""
    return {"drive": float(drive), "vol_factor": 1.0, "refused": f"synthetic row from {origin}"}


def _rows() -> dict:
    """The baseline, carrying the error dict both selections read, plus one
    refused candidate -- enough for the real `select()` of either tool."""
    return {BASE_DRIVE: {"drive": float(BASE_DRIVE), "vol_factor": 1.0, "M5A": {"errors": ERRORS}},
            "0.5": _row("0.5", "a")}


def _write(path: pathlib.Path, rows: dict) -> pathlib.Path:
    path.write_text(json.dumps({"engine": "pulse2x", "rows": rows,
                                "commit": "0" * 40, "sources_dirty": False}, indent=1))
    return path


def _split(tmp_path: pathlib.Path, shared=()) -> tuple[pathlib.Path, pathlib.Path]:
    """Two merge files as a sweep split across two jobs writes them: the
    baseline and one candidate in the first, the other candidates in the
    second, plus every key in `shared` measured in BOTH."""
    a = _rows()
    b = {"0.35": _row("0.35", "b"), "0.25": _row("0.25", "b")}
    for k in shared:
        b[k] = _row(k, "b")
    return _write(tmp_path / "a.json", a), _write(tmp_path / "b.json", b)


def _held_twice(tmp_path: pathlib.Path, where: str) -> tuple[pathlib.Path, str]:
    """One merge file holding one key twice, as text -- no Python dict can
    represent it, and a dict literal written with the key twice is collapsed
    by PYTHON before there is any text to test (the same defect, in the
    probe). `where` is the object that holds the repeat: the rows table (the
    drive-key case, the decoder keeping the LATER copy), a row (a metric
    named twice), or the document itself (two `rows` tables). Returns the
    file and the repeated key."""
    path = tmp_path / "a.json"
    text = _write(path, {**_rows(), "0.5": _row("0.5", "later")}).read_text()
    if where == "rows":
        head, marker, tail = text.partition('"rows": {')
        assert marker, text
        text = (head + marker + '\n  "0.5": ' + json.dumps(_row("0.5", "earlier")) + ","
                + tail)
        key = "0.5"
    elif where == "row":
        head, marker, tail = text.partition('"M5A": {')
        assert marker, text
        text = head + marker + '"errors": {}}, "M5A": {' + tail
        key = "M5A"
    elif where == "document":
        head, marker, tail = text.partition('"rows": {')
        assert marker, text
        text = (head + marker + '"0.75": ' + json.dumps(_row("0.75", "earlier"))
                + '}, "rows": {' + tail)
        key = "rows"
    else:
        raise AssertionError(where)
    path.write_text(text)
    assert text.count(json.dumps(key)) >= 2, text
    return path, key


@pytest.fixture
def selected(monkeypatch):
    """Replace each tool's `select()` with a recorder of the rows it is
    handed, so a control that passes the fence shows WHICH row was selected
    on -- and nothing is measured."""
    seen = {}

    def install(module: str) -> dict:
        tool = importlib.import_module(module)
        monkeypatch.setattr(tool, "select", lambda rows: seen.update(rows) or {"chosen": None})
        return seen

    return install


# ---------------------------------------------------------------------------
# across files: the refusal, its reason, nothing selected, nothing written
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("module", MODULES)
def test_merge_refuses_a_drive_key_two_files_hold(module, tmp_path, selected):
    tool = importlib.import_module(module)
    seen = selected(module)
    a, b = _split(tmp_path, shared=["0.5"])
    out = tmp_path / "out.json"
    with pytest.raises(tool.Refused) as e:
        tool._run(["--merge", str(a), str(b), "--out", str(out)])
    reason = str(e.value)
    for needle in ("'0.5'", a.name, b.name):
        assert needle in reason, reason
    assert not seen, "a refused merge must not reach the selection"
    assert not out.exists(), "a refused merge must leave no --out report behind"


@pytest.mark.parametrize("module", MODULES)
def test_merge_refusal_exits_refused_2_naming_the_key_and_both_files(tmp_path, module):
    a, b = _split(tmp_path, shared=["0.5"])
    out = tmp_path / "out.json"
    p = subprocess.run([sys.executable, str(ROOT / "tools" / f"{module}.py"),
                        "--merge", str(a), str(b), "--out", str(out)],
                       capture_output=True, text=True, timeout=600, cwd=str(ROOT))
    assert p.returncode == exit_contract.REFUSED, (p.returncode, p.stdout[-300:], p.stderr[-400:])
    refused = [line for line in p.stdout.splitlines() if line.startswith("REFUSED")]
    assert len(refused) == 1 and refused[0].startswith("REFUSED: "), p.stdout[-400:]
    for needle in ("'0.5'", a.name, b.name):
        assert needle in refused[0], refused[0]
    assert "Traceback" not in p.stderr and "REFUSED" not in p.stderr, p.stderr[-400:]
    assert not out.exists()


# ---------------------------------------------------------------------------
# within one file: the input that defeats an across-files check
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("where", ["rows", "row", "document"])
@pytest.mark.parametrize("module", MODULES)
def test_merge_refuses_a_key_held_twice_inside_one_file(module, tmp_path, selected, where):
    tool = importlib.import_module(module)
    seen = selected(module)
    a, key = _held_twice(tmp_path, where)
    if where == "rows":
        # the premise of the drive-key control, asserted: the decoder has
        # already collapsed the key, so a check on the PARSED rows cannot
        # see two -- this file read as one row per drive on the pre-fix tree
        assert json.loads(a.read_text())["rows"][key]["refused"].endswith("later")
    out = tmp_path / "out.json"
    with pytest.raises(tool.Refused) as e:
        tool._run(["--merge", str(a), "--out", str(out)])
    reason = str(e.value)
    assert repr(key) in reason and a.name in reason, reason
    assert not seen, "a refused merge must not reach the selection"
    assert not out.exists()


# ---------------------------------------------------------------------------
# disjoint: the merge admits exactly what it admitted before
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("module", MODULES)
def test_merge_of_disjoint_files_hands_every_row_to_the_selection(tmp_path, selected, module):
    a, b = _split(tmp_path)
    seen = selected(module)
    tool = importlib.import_module(module)
    out = tmp_path / "out.json"
    assert tool.main(["--merge", str(a), str(b), "--out", str(out)]) == exit_contract.PASS
    assert sorted(seen) == ["0.25", "0.35", "0.5", BASE_DRIVE]
    assert set(json.loads(out.read_text())["rows"]) == set(seen)
