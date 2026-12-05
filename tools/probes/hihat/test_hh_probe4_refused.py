"""hh_probe4's one `.require()` site must REFUSE at the CLI (exit 2, named),
never leave as an exit-1 InsufficientEvidence traceback (#2298; #1914's class
in the sibling file, one row of the #1782 census).

THE DEFECT, AS MEASURED LIVE ON origin/main @ c4fd3043 (2026-11-29; Python
3.12.3, numpy 2.5.5, scipy 1.18.1; red first, NO injection). `hh_probe4.py`
has one site -- `t20.require(f"best-fit CY T20 on the block, E_CYL x{g}")`,
line 88 -- and #1965 gave it no handler. The shipped command, the real
`hh_probe.render`, the tree's own constants, exited 1 after 56 s:

    best on the block: M_CYHI 10750 Hz Q 4.0 BP, E_CYL x1.15
      ...
    audio_measure.InsufficientEvidence: best-fit CY T20 on the block, E_CYL
    x1.15: insufficient evidence -- the record ends before the decay does:
    only 1047.6 ms follow the -25 dB point and a T20 of 932.2 ms needs
    1864.5 ms after it ... 'tail_in_t20s': 1.1237..., 'trailing_silence_ms': 0.0

All 16 of its T20 rows refused: at the best fit a 2.0 s render leaves 1.12 T20
after the -25 dB point where MIN_TAIL_T20 needs 2.0 (#2048). So the refusal is
LIVE, not latent, and the issue's "a measured refutation is a complete
outcome" branch does not apply. The guard is right; the tail is #2048's to
repair. This file pins only how the refusal EXITS.

WHAT THE PROBE OWES, and what these controls assert:

  refusal               exit `exit_contract.REFUSED` (2); the last line of
                        stdout is `REFUSED  best-fit CY T20 on the block,
                        E_CYL x<g>: insufficient evidence -- <reason>`; no
                        traceback on either stream; no result file written;
                        and the rows that refused still print their own
                        `T20 REFUSED: <reason>` (#1965)
  plain AssertionError  still exit 1 with a traceback. InsufficientEvidence IS
                        an AssertionError, so `except AssertionError` is the
                        tempting wrong handler: this is the input that defeats
                        it (rule 8)
  ValueError            still exit 1: an execution error is never a refusal.
                        Defeats `except Exception`
  good render           runs to its end, exit 0, hh_part4.json written, and
                        every T20 it recorded is the closed form

THE KNOWN ANSWERS, independent of anything this repository models. The
fixtures are sums of exponentially decaying sinusoids, A e^(-t/tau), whose
Schroeder curve is exactly linear at -8.686 dB per tau: T20 is tau ln(10) --
461 ms at tau = 0.2 s -- and the -25 dB point sits at 2.878 tau. A full 2.0 s
record therefore ANSWERS at tau = 0.2 s (1424 ms follow the -25 dB point;
2 x 461 = 921 is needed) and is REFUSED for truncation at tau = 0.3 s (1136 ms
follow; 2 x 691 = 1381 is needed) -- the live refusal's own reason, from a
record that is still decaying when it ends. A 0.30 s cut of the 461 ms decay
is refused the same way (#139's worked example). Digital silence is silent.

WHAT ONLY THIS PROBE DOES: it requires ONE T20, the best-fit row's. Parts A
and B print a refused row and carry on (`t20_text`), and `best` is the lowest
five-band cost among the twelve part-B rows, so line 88 refuses exactly when
that row's T20 did. Both directions are controls below. The costs are the real
`fast_band_energy` on the fixtures: a single 6.5 kHz line sits wholly in
5-9 kHz (cost 87.4 against HW_CY) and the seven-line fixture puts 70 % in
2-5 kHz (cost 119.1), so whenever both are in part B the one-line row is the
best fit. `gate` prints and returns a bool; it raises nothing, so nothing
stands between the sweep and line 88.

HOW THE ENTRY POINT IS DRIVEN. The handler lives in the `__main__` block, so
calling `hh_probe4.main()` would never execute it
(`test_hh_probe3_runs.py` still expects main() itself to raise). Every control
runs the shipped file unmodified, in a fresh interpreter, through
`runpy.run_path(..., run_name="__main__")` and reads what the OS read. The one
substitution is the render's OUTPUT: hh_probe4 binds `render` with `from
hh_probe import render`, so patching the already-imported `hh_probe` module
before the file executes is the fixture. Seventeen renders are called -- the
base, four in part A, twelve in part B -- and the last recipe repeats.

THE OUTPUT PATH. The probe's last statement writes hh_part4.json to
`hh_probe.out_dir()` (build/hihat-probes under the repo root, #1965). The
child redirects that one function to tmp_path, so a run whose estimators
answer writes where the test can read it and nothing is left in build/.
"""

from __future__ import annotations

import json
import math
import pathlib
import subprocess
import sys

import pytest

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import exit_contract  # noqa: E402

SITE = "best-fit CY T20 on the block, E_CYL x1.0"
TAU = 0.20                          # answers on a full 2.0 s record
SLOW_TAU = 0.30                     # still decaying at 2.0 s: refused
GOOD = {
    "kind": "tone",
    "tau": TAU,
    "hz": (3150.0, 2600.0, 5200.0, 6100.0, 7300.0, 8200.0, 8800.0),
    "amp": (1.0, 0.2, 0.3, 0.3, 0.3, 0.3, 0.3),
}
SILENT = {"kind": "zeros"}
STILL_DECAYING = dict(GOOD, tau=SLOW_TAU)
CUT_SHORT = dict(GOOD, cut=0.30)
ONE_LINE_SLOW = {"kind": "tone", "tau": SLOW_TAU, "hz": (6500.0,), "amp": (1.0,)}
CUTS_OFF = "the record ends before the decay does"

_CHILD = r"""
import json, os, runpy, sys
spec = json.loads(sys.argv[1])
for rel in ("tools/probes/hihat", "model", "audition"):
    sys.path.insert(0, os.path.join(spec["root"], rel))
import numpy as np
import hh_probe
from dsp import SR
from hh_probe import PRE

import pathlib
hh_probe.out_dir = lambda: pathlib.Path(spec["out"])

def signal(recipe, seconds):
    pre = int(PRE * SR)
    n = pre + int(seconds * SR)
    if recipe["kind"] == "zeros":
        return np.zeros(n)
    t = np.arange(n - pre) / SR
    x = sum(a * np.sin(2 * np.pi * f * t) for f, a in zip(recipe["hz"], recipe["amp"]))
    return np.concatenate([np.zeros(pre), 16000.0 * x * np.exp(-t / recipe["tau"])])

calls, seen = spec["calls"], [0]
def fake(kit, seconds, *a, **k):
    recipe = calls[min(seen[0], len(calls) - 1)]
    seen[0] += 1
    if recipe["kind"] == "raise":
        raise {"AssertionError": AssertionError, "ValueError": ValueError}[recipe["exc"]](recipe["msg"])
    x = signal(recipe, seconds)
    if "cut" in recipe:
        x = x[:int(PRE * SR) + int(recipe["cut"] * SR)]
    return None, x
hh_probe.render = fake
runpy.run_path(os.path.join(spec["root"], "tools/probes/hihat/hh_probe4.py"), run_name="__main__")
"""


def _run(tmp_path: pathlib.Path, *calls: dict) -> subprocess.CompletedProcess:
    spec = {"root": str(ROOT), "out": str(tmp_path), "calls": list(calls)}
    return subprocess.run(
        [sys.executable, "-c", _CHILD, json.dumps(spec)],
        capture_output=True,
        text=True,
        timeout=120,
        cwd=str(tmp_path),
        check=False,
    )


def _last_line(text: str) -> str:
    return text.strip().splitlines()[-1] if text.strip() else ""


@pytest.mark.parametrize(
    "calls, reason, refused_rows",
    [
        ([SILENT], "silent", 16),
        ([STILL_DECAYING], CUTS_OFF, 16),
        ([CUT_SHORT], CUTS_OFF, 16),
        # the four part-A rows answer; all twelve part-B rows are the
        # one-line slow decay, and the best fit among them is one of those
        ([GOOD] * 5 + [ONE_LINE_SLOW], CUTS_OFF, 12),
    ],
    ids=["zeros", "still-decaying-at-2s", "cut-at-0.30s", "only-part-B-refuses"],
)
def test_require_site_refuses_with_exit_2_and_names_itself(
    tmp_path, calls, reason, refused_rows
):
    p = _run(tmp_path, *calls)
    tail = (p.returncode, p.stdout[-400:], p.stderr[-400:])
    assert p.returncode == exit_contract.REFUSED, tail
    last = _last_line(p.stdout)
    assert last.startswith("REFUSED  "), tail
    assert f"{SITE}: insufficient evidence -- {reason}" in last, tail
    assert "Traceback" not in p.stderr and "Traceback" not in p.stdout, tail
    assert p.stdout.count("T20 REFUSED: " + reason) == refused_rows, p.stdout
    assert not (tmp_path / "hh_part4.json").exists(), (
        "a refused run must not write a result"
    )


def test_control_plain_assertion_error_still_exits_1(tmp_path):
    p = _run(
        tmp_path,
        {
            "kind": "raise",
            "exc": "AssertionError",
            "msg": "a plain assertion, not a refusal",
        },
    )
    tail = (p.returncode, p.stdout[-300:], p.stderr[-400:])
    assert p.returncode == exit_contract.FAIL, tail
    assert "Traceback (most recent call last)" in p.stderr, tail
    assert "AssertionError: a plain assertion, not a refusal" in p.stderr, tail
    assert "REFUSED" not in p.stdout, tail


def test_control_unrelated_error_still_exits_1(tmp_path):
    p = _run(
        tmp_path,
        {
            "kind": "raise",
            "exc": "ValueError",
            "msg": "an execution error is never a refusal",
        },
    )
    tail = (p.returncode, p.stdout[-300:], p.stderr[-400:])
    assert p.returncode == exit_contract.FAIL, tail
    assert "Traceback (most recent call last)" in p.stderr, tail
    assert "ValueError: an execution error is never a refusal" in p.stderr, tail
    assert "REFUSED" not in p.stdout, tail


def test_good_render_still_completes_and_writes_its_result(tmp_path):
    p = _run(tmp_path, GOOD)
    tail = (p.returncode, p.stdout[-400:], p.stderr[-400:])
    assert p.returncode == exit_contract.PASS, tail
    assert "REFUSED" not in p.stdout and "Traceback" not in p.stderr, tail
    assert "(written hh_part4.json)" in p.stdout, tail
    out = json.loads((tmp_path / "hh_part4.json").read_text())
    assert sorted(out) == ["cy_block_fit", "cy_postfilter_only"], sorted(out)
    t20s = [out["cy_block_fit"]["t20"]] + [row[4] for row in out["cy_postfilter_only"]]
    assert t20s == pytest.approx([TAU * math.log(10)] * 5, rel=0.05), (
        t20s,
        "the fixtures' closed-form T20, 461 ms",
    )


def test_only_the_best_fit_t20_is_required(tmp_path):
    # The other direction: the base render and the four part-A rows are the
    # slow one-line decay and refuse; the twelve part-B rows are GOOD, so the
    # best fit answers and the probe completes, recording that row's T20.
    p = _run(tmp_path, *([ONE_LINE_SLOW] * 5), GOOD)
    tail = (p.returncode, p.stdout[-400:], p.stderr[-400:])
    assert p.returncode == exit_contract.PASS, tail
    assert "Traceback" not in p.stderr, tail
    assert p.stdout.count("T20 REFUSED: " + CUTS_OFF) == 4, p.stdout
    assert "(written hh_part4.json)" in p.stdout, tail
    out = json.loads((tmp_path / "hh_part4.json").read_text())
    assert out["cy_block_fit"]["t20"] == pytest.approx(TAU * math.log(10), rel=0.05)
