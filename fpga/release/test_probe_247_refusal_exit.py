"""A root with no bench in it REFUSES (exit 2), never a result.

fpga/release/probe_247.py, `load_bench` (issue #2325).

THE DEFECT, AS MEASURED ON origin/main @ 32b75b7f (2026-11-29, red-first run
of the controls below): `load_bench(root)` imports #247's own bench,
rtl-sketch/verify_deadline.py, from under `root`. When the file is absent it
raised `SystemExit("probe_247: REFUSED -- no verify_deadline.py under <root>")`
-- and a SystemExit carrying a string exits 1, the status tools/exit_contract.py
reserves for a measurement that DISAGREED. No bench was imported and no run
started; nothing was measured.

WHAT IS DRIVEN.  `load_bench` itself, on an empty directory, in-process (the
message) and as a real process (the status). The CLI's only caller, `main`,
checks the file's sha256 first and already returned 2 on a missing file; that
path is pinned here too, so the two ways into `load_bench` are held to one
status. The control loads the bench from this tree in a subprocess of its own,
because `load_bench` puts its copy of verify_deadline into sys.modules.

Exit status is read from tools/exit_contract.py, never retyped.
"""
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
RELEASE = ROOT / "fpga" / "release"
for _p in (RELEASE, ROOT / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import exit_contract                                     # noqa: E402
import probe_247 as p247                                 # noqa: E402


def test_a_root_without_the_bench_refuses(tmp_path, capsys):
    empty = tmp_path / "empty"
    with pytest.raises(SystemExit) as e:
        p247.load_bench(str(empty))
    assert e.value.code == exit_contract.REFUSED
    assert capsys.readouterr().err.strip() == f"probe_247: REFUSED -- no verify_deadline.py under {empty}"
    assert not empty.exists(), "nothing was created under the refusing root"


def test_the_refusal_reaches_a_real_process_as_the_refused_status(tmp_path):
    empty = tmp_path / "empty"
    p = subprocess.run([sys.executable, "-c",
                        "import sys; sys.path.insert(0, sys.argv[1]); import probe_247 as p; "
                        "p.load_bench(sys.argv[2])", str(RELEASE), str(empty)],
                       capture_output=True, text=True, cwd=ROOT, timeout=600)
    assert p.returncode == exit_contract.REFUSED, (p.returncode, p.stdout[-300:], p.stderr[-500:])
    assert f"probe_247: REFUSED -- no verify_deadline.py under {empty}" in p.stderr


def test_the_cli_already_refused_a_root_without_the_bench(tmp_path, capsys):
    assert p247.main(["--deadline-root", str(tmp_path / "empty"), "--variant", "orig"]) \
        == exit_contract.REFUSED
    assert "probe_247: REFUSED -- " in capsys.readouterr().out


def test_a_root_with_the_bench_loads_it(tmp_path):
    """The control on the control: the same function, on this tree, returns
    the bench -- the refusal above is the missing file's, not the drive's."""
    p = subprocess.run([sys.executable, "-c",
                        "import sys; sys.path.insert(0, sys.argv[1]); import probe_247 as p; "
                        "vd = p.load_bench(sys.argv[2]); print(vd.__name__, callable(vd.main))",
                        str(RELEASE), str(ROOT)],
                       capture_output=True, text=True, cwd=ROOT, timeout=600)
    assert (p.returncode, p.stdout.strip()) == (0, "verify_deadline True"), p.stderr[-500:]
