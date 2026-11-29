#!/usr/bin/env python3
"""Apparatus controls for tools/probes/pulse2x_headroom_insufficient_evidence_trace.py (#2065).

    .venv/bin/python -m pytest tools/probes/test_pulse2x_headroom_insufficient_evidence_trace.py -q

The probe's own docstring: the injected rows are the control, and if
`inject: InsufficientEvidence at score.measure` did NOT exit 1, "the probe
could not see the defect it exists to find, and every accepted row would be
meaningless". Until #2065 that contract lived only in prose. `--group accepted`
or a `--filter` that dropped the injected rows left the control lookup empty,
the control line was silently omitted, and the run returned 0 with its tally;
a control that ran and did not escape printed PROBE IS BLIND and also
returned 0. Both are the mono probe's #2065 item 3 in a second file.

Each test stubs `run_case`, so nothing runs in a child interpreter and the
file takes milliseconds: what is under test is the exit status the tally is
reported with, which is all a batch runner sees.

  control dropped    a subset that drops the control REFUSES (exit 2), says so,
                     and still writes --json. Red on the code as merged:
                     exit 0 and no line about the control at all.
  control blind      the control present and not escaping REFUSES. Red on the
                     code as merged: exit 0 beside the words PROBE IS BLIND.
  control escapes    the run returns 0, for `--group all` and for the controls
                     on their own. A `main()` that REFUSED everything would
                     pass the two above and defeat this one's intent.
"""
from __future__ import annotations

import json
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "probes"))
sys.path.insert(0, str(ROOT / "tools"))

import exit_contract                                        # noqa: E402
import pulse2x_headroom_insufficient_evidence_trace as P    # noqa: E402

CONTROL = "inject: InsufficientEvidence at score.measure"
ESCAPED = "ESCAPED: InsufficientEvidence (1)"


def _row(kind, label, outcome):
    return {"kind": kind, "label": label, "argv": [], "exit": 0, "elapsed_s": 0.0,
            "outcome": outcome, "refused": [], "traceback_last": None, "raising_site": [],
            "traceback": False, "out_written": False, "baseline_scored": False,
            "stdout_tail": "", "stderr_tail": ""}


def _stub_cases(monkeypatch, control_outcome=ESCAPED):
    """Every accepted row REFUSED (2); every injected row escapes except the
    control, which reports `control_outcome`. Nothing is run."""
    def run_case(kind, label, payload, timeout):
        if kind == "accepted":
            return _row(kind, label, "REFUSED (2)")
        return _row(kind, label, control_outcome if label == CONTROL else "ESCAPED: NonFiniteAudio (1)")
    monkeypatch.setattr(P, "run_case", run_case)
    monkeypatch.setattr(P, "_git", lambda *a: "stub")


@pytest.mark.parametrize("argv", [["--group", "accepted"], ["--filter", "gain 0.0"]],
                         ids=["--group accepted", "--filter"])
def test_subset_that_drops_the_control_refuses(monkeypatch, capsys, tmp_path, argv):
    _stub_cases(monkeypatch)
    out = tmp_path / "rows.json"
    assert P.main([*argv, "--json", str(out)]) == exit_contract.REFUSED
    text = capsys.readouterr().out
    assert "injected control at score.measure -> NOT RUN" in text and CONTROL in text, text
    control_lines = [ln for ln in text.splitlines() if ln.startswith("injected control at score.measure -> ")]
    assert len(control_lines) == 1 and control_lines[0].endswith("not evidence"), control_lines
    written = json.loads(out.read_text())
    assert written["rows"] and all(r["kind"] == "accepted" for r in written["rows"])


def test_control_present_and_blind_refuses(monkeypatch, capsys):
    _stub_cases(monkeypatch, control_outcome="REFUSED (2)")
    assert P.main(["--group", "all"]) == exit_contract.REFUSED
    text = capsys.readouterr().out
    assert "PROBE IS BLIND" in text, text
    assert "NOT RUN" not in text, text


@pytest.mark.parametrize("group", ["all", "injected"])
def test_control_that_escapes_returns_0(monkeypatch, capsys, group):
    _stub_cases(monkeypatch)
    assert P.main(["--group", group]) == exit_contract.PASS
    assert "the probe can see the defect" in capsys.readouterr().out
