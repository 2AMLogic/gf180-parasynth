#!/usr/bin/env python3
"""Tests for collect-evidence.py -- the two refusals, driven as the script ships.

A collector's only failure mode that matters is a FALSE GREEN, so this drives
the real script in a subprocess (not an import with HERE patched) and reads the
exit status the way tools/run_all.py does:

  * a run with step directories but no metrics is a PRECONDITION failure --
    nothing was measured -- and must leave with the contract's REFUSED (2),
    not 1.  Until #2341 it was `sys.exit("REFUSED: ...")`: the string prints
    on stderr and the interpreter exits 1, which run_all.py renders as a
    RESULT against whatever claim the run was pointed at.
  * a refused run must not leave an empty pnr/shuttle/evidence/<name>/ behind.
    The directory used to be created before either precondition was read.
  * the success path is the CONTROL for that fix: a repair that never creates
    the directory passes both refusal tests and breaks the tool.

Run: python3 -m pytest pnr/shuttle/test_collect_evidence.py -q
"""

import json
import os
import pathlib
import shutil
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "pnr" / "shuttle" / "collect-evidence.py"
EVIDENCE = ROOT / "pnr" / "shuttle" / "evidence"


def drive(run_dir, name, *extra, script=SCRIPT):
    return subprocess.run([sys.executable, str(script), str(run_dir), name, *extra],
                          capture_output=True, text=True)


@pytest.fixture
def evidence_name():
    """A per-process name under pnr/shuttle/evidence/, absent before and after.

    The script writes under its own directory, so a refusal test must assert
    on that path.  A red run on the unfixed script leaves it behind; the
    teardown removes it so a red test does not pollute the tree."""
    name = f"test-refused-{os.getpid()}"
    assert not (EVIDENCE / name).exists(), f"stale {EVIDENCE / name} from an earlier run"
    yield name
    if (EVIDENCE / name).is_dir():
        shutil.rmtree(EVIDENCE / name)


def test_a_run_with_steps_but_no_metrics_refuses_with_2(tmp_path, evidence_name):
    run = tmp_path / "run"
    (run / "01-synth").mkdir(parents=True)             # 2-digit prefix: what the script calls a step
    (run / "01-synth" / "openroad.log").write_text("no metrics here\n")
    p = drive(run, evidence_name)
    assert p.returncode == 2, p.stderr
    assert p.stderr.startswith(f"REFUSED: no step under {run} yielded metrics")
    assert p.stdout == ""
    assert not (EVIDENCE / evidence_name).exists()


def test_a_run_with_no_step_directories_refuses_with_2(tmp_path, evidence_name):
    run = tmp_path / "run"
    run.mkdir()
    (run / "notes.txt").write_text("not a step\n")
    p = drive(run, evidence_name)
    assert p.returncode == 2, p.stderr
    assert p.stderr.startswith(f"REFUSED: no step directories under {run}")
    assert p.stdout == ""
    assert not (EVIDENCE / evidence_name).exists()


def test_a_run_with_metrics_is_still_collected(tmp_path):
    """Green before and after #2341 by design: it is what makes a wrong repair
    -- one that stops creating evidence/<name>/ at all -- fail."""
    home = tmp_path / "pnr" / "shuttle"
    home.mkdir(parents=True)
    shutil.copy2(SCRIPT, home / "collect-evidence.py")
    (tmp_path / "tools").mkdir()
    shutil.copy2(ROOT / "tools" / "exit_contract.py", tmp_path / "tools" / "exit_contract.py")
    run = tmp_path / "run"
    (run / "01-synth").mkdir(parents=True)
    metrics = {"design__instance__count__stdcell": 12275, "timing__setup__ws": -0.5}
    (run / "01-synth" / "state_out.json").write_text(json.dumps({"metrics": metrics}))
    p = drive(run, "ok", "--rtl-sha", "deadbeef", script=home / "collect-evidence.py")
    assert p.returncode == 0, p.stderr
    out = home / "evidence" / "ok"
    assert (out / "SUMMARY.md").is_file() and "12,275" in (out / "SUMMARY.md").read_text()
    assert json.loads((out / "metrics_by_step.json").read_text()) == {"01-synth": metrics}
