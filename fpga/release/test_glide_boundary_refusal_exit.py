"""A wrapper case the wire cannot deliver REFUSES (exit 2), never a result.

fpga/release/glide_boundary.py, `wrapper_capture` (issue #2325).

THE DEFECT, AS MEASURED ON origin/main @ 32b75b7f (2026-11-29, red-first run
of the controls below): the case's writes are planned through uart_host and
`uh.preflight` says whether the device's event queue and the wire can deliver
them. When the verdict was not FEASIBLE the bench raised
`SystemExit("glide_boundary: REFUSED -- <case> is not deliverable: <reason>")`
-- and a SystemExit carrying a string exits 1, the status tools/exit_contract.py
reserves for a measurement that DISAGREED. Nothing had been captured, replayed
or compared; the bench had not run, and tools/run_all.py rendered it as a
RESULT.

WHAT IS DRIVEN.  The real planner and the real `uh.preflight`, on a case
registered into CASES for the test: #247's shape (RETARGETS, GAP below) with
dues one frame apart, 96 events against a 64-deep queue. The wire carries one
10-byte event packet per 41.8 frames at 115200 baud, so preflight REFUSES it
("event packet 50 cannot be delivered in time"). Every committed case is
FEASIBLE (the control below runs one), so the undeliverable one is synthetic.
`run_wrapper` calls verify_uart_bridge.main only after the capture is written,
so the refusal is reached with no simulator anywhere in the path; the
committed case's control stops before that call too.

Exit status is read from tools/exit_contract.py, never retyped.
"""
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
RELEASE = ROOT / "fpga" / "release"
for _p in (RELEASE, RELEASE.parent, ROOT / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import exit_contract                                     # noqa: E402
import glide_boundary as gb                              # noqa: E402

UNDELIVERABLE = "test-undeliverable"
RETARGETS, GAP = 32, 1
DELIVERABLE = "probe-247-fast"


def _undeliverable_writes():
    return gb.pattern_247(gb.LO_IN, gb.HI_IN, retargets=RETARGETS, gap=GAP)


@pytest.fixture
def undeliverable(monkeypatch):
    monkeypatch.setitem(gb.CASES, UNDELIVERABLE, (("saw", "saw", "saw"), _undeliverable_writes, None))
    return UNDELIVERABLE


def test_a_case_the_wire_cannot_deliver_refuses(undeliverable, tmp_path, capsys):
    prefix = tmp_path / "capture"
    with pytest.raises(SystemExit) as e:
        gb.wrapper_capture(undeliverable, str(prefix))
    assert e.value.code == exit_contract.REFUSED
    err = capsys.readouterr().err
    assert f"glide_boundary: REFUSED -- {undeliverable} is not deliverable: " in err
    assert "cannot be delivered in time" in err, "preflight's own reason is carried"
    assert list(tmp_path.iterdir()) == [], "no capture was written: nothing exists to replay"


def test_the_refusal_reaches_a_real_process_as_the_refused_status(tmp_path):
    driver = tmp_path / "drive.py"
    driver.write_text(textwrap.dedent(f"""
        import sys
        sys.path[:0] = [{str(RELEASE)!r}, {str(RELEASE.parent)!r}]
        import glide_boundary as gb
        gb.CASES["{UNDELIVERABLE}"] = (("saw", "saw", "saw"),
            lambda: gb.pattern_247(gb.LO_IN, gb.HI_IN, retargets={RETARGETS}, gap={GAP}), None)
        sys.exit(gb.main(["--level", "wrapper", "--case", "{UNDELIVERABLE}",
                          "--outdir", sys.argv[1]]))
    """))
    outdir = tmp_path / "out"
    p = subprocess.run([sys.executable, str(driver), str(outdir)], capture_output=True,
                       text=True, cwd=ROOT, timeout=600)
    assert p.returncode == exit_contract.REFUSED, (p.returncode, p.stdout[-300:], p.stderr[-500:])
    assert f"glide_boundary: REFUSED -- {UNDELIVERABLE} is not deliverable" in p.stderr
    assert list(outdir.iterdir()) == [], "run_wrapper made the directory; nothing else was written"


def test_a_deliverable_case_is_captured(tmp_path):
    """The control on the control: the same planner and preflight, on a
    committed case, write the capture instead of refusing -- the refusal above
    is the plan's, not the drive's."""
    prefix = tmp_path / "capture"
    assert gb.wrapper_capture(DELIVERABLE, str(prefix)) == str(prefix)
    assert (tmp_path / "capture.cmds").is_file() and (tmp_path / "capture.plan.json").is_file()
