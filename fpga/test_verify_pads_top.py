"""fpga/verify_pads_top.py's analysis when the bench wrote no log (no iverilog).

A simulator log that is ABSENT is REFUSED (exit 2, nothing was measured), never
read as a log with no rows -- which the counts would render as a FAIL about the
design (missing writes, incomplete I2S). An existing but EMPTY log is still no
rows: that is the guard's stated blind spot (docs/verification-rules.md rule
8), and the counts turn it into a FAIL, never a PASS."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
for _p in ("fpga", "model", "rtl-sketch"):
    sys.path.insert(0, str(ROOT / _p))

import verify_pads_top as vpt    # noqa: E402


def _run_with_no_logs(outdir):
    """What simulate() returns when vvp exited 0 and wrote none of its logs."""
    return {"outdir": outdir, "script": SimpleNamespace(segs=[]), "report": [],
            "files": {k: Path(outdir) / f"{k}.txt" for k in ("wrs", "txd", "i2s")},
            "srcs": [], "scenario": "phases", "inject": None, "defines": [], "hier": False}


def _simulate_no_logs(*args, **kwargs):
    outdir = Path(args[2])
    outdir.mkdir(parents=True, exist_ok=True)
    return _run_with_no_logs(outdir)


@pytest.fixture
def no_iverilog(monkeypatch):
    monkeypatch.setattr(vpt, "kit_hash_gate", lambda rom: (True, "bound"))
    monkeypatch.setattr(vpt, "simulate", _simulate_no_logs)


def test_control_an_absent_log_is_refused_not_empty(tmp_path):
    with pytest.raises(vpt.Refused, match="no log"):
        vpt._rows(tmp_path / "never-written.txt")
    (tmp_path / "a-directory").mkdir()
    with pytest.raises(vpt.Refused, match="no log"):
        vpt._rows(tmp_path / "a-directory")


def test_an_empty_log_is_no_rows_the_stated_blind_spot(tmp_path):
    empty = tmp_path / "empty.txt"
    empty.write_text("")
    blank = tmp_path / "blank.txt"
    blank.write_text("\n\n   \n")
    assert vpt._rows(empty) == [] and vpt._rows(blank) == []
    rows = tmp_path / "rows.txt"
    rows.write_text("a b\n\nc\n")
    assert vpt._rows(rows) == [["a", "b"], ["c"]]


@pytest.mark.parametrize("missing", ["wrs", "txd", "i2s"])
def test_analyze_refuses_when_a_log_is_absent(tmp_path, missing):
    run = _run_with_no_logs(tmp_path)
    for k, p in run["files"].items():
        if k != missing:
            p.write_text("")
    ok, comp, detail = vpt.analyze(run)
    assert ok is False
    assert len(comp["precondition"]) == 1, comp
    assert str(run["files"][missing]) in comp["precondition"][0]
    assert detail == comp["precondition"]


def test_run_one_records_refused_exit_2_for_an_absent_log(tmp_path, no_iverilog):
    outdir = tmp_path / "phases"
    rec, ok, comp = vpt.run_one("phases", None, outdir)
    assert ok is False and rec["state"] == "REFUSED" and rec["exit_code"] == 2
    assert json.loads((outdir / "verification.json").read_text())["state"] == "REFUSED"


def test_an_injected_control_whose_log_is_absent_exits_2(tmp_path, no_iverilog):
    assert vpt.main(["--inject", "PADS_TRIG_STUCK", "--outdir", str(tmp_path)]) == 2


def test_every_scenario_refuses_when_the_logs_are_absent(tmp_path, no_iverilog):
    assert vpt.main(["--scenario", "phases", "--outdir", str(tmp_path)]) == 2
    summary = json.loads((tmp_path / "controls.json").read_text())
    assert summary == {"state": "REFUSED", "runs": {"phases": "REFUSED"}}
