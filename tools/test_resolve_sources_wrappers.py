"""Benches that replace `verify_synth_top.resolve_sources` must keep its signature.

`simulate` calls the replaced name with every argument the real function takes.
When `voice_only` was added (#1049) two wrappers still took one argument, so the
Arty wrapper check REFUSED with a TypeError before it simulated anything. Each
wrapper is driven here through the call `simulate` makes, without a simulator.
"""
from __future__ import annotations

import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
for _d in ("rtl-sketch", "fpga", "model"):
    sys.path.insert(0, str(ROOT / _d))

import verify_arty  # noqa: E402
import verify_deadline  # noqa: E402
import verify_synth_top as top  # noqa: E402


@pytest.mark.parametrize("voice_only", [False, True])
def test_deadline_monitor_wrapper_forwards_the_top_selection(tmp_path, voice_only):
    want = [n for n, _ in top.resolve_sources(None, voice_only)]
    monitor = str(tmp_path / "monitor.v")
    with verify_deadline.monitor_attached(top, monitor):
        got = [n for n, _ in top.resolve_sources(None, voice_only)]
    assert got == want + ["monitor.v"]


@pytest.mark.parametrize("voice_only", [False, True])
def test_arty_wrapper_forwards_the_top_selection(tmp_path, monkeypatch, voice_only):
    want = [n for n, _ in top.resolve_sources(None, voice_only)]
    seen = []

    def fake_main(command):
        seen.extend(n for n, _ in top.resolve_sources(None, voice_only))
        return 2

    monkeypatch.setattr(top, "main", fake_main)
    monkeypatch.setattr(verify_arty, "ROOT", ROOT)
    assert verify_arty.main(["--outdir", str(tmp_path)]) == 2
    assert seen == want + ["arty_a7_top.v"]
