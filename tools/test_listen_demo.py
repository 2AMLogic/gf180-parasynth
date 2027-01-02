"""Controls for the listening demo (docs/listen/, tools/listen_demo.py).

The browser port has to give the Python fixed-point model's answer for every
sample, and the comparison has to be able to fail: tools/listen_parity.mjs
breaks the port thirteen ways and each must be caught. `tools/` is collected by
directory in CI, where a missing Node is a failure and not a skip.
"""
from __future__ import annotations

import json
import os
import pathlib
import re
import shutil
import subprocess

import pytest

import listen_demo as ld

PARITY = pathlib.Path(__file__).with_name("listen_parity.mjs")


def parity(*args: str) -> subprocess.CompletedProcess:
    node = shutil.which("node")
    if node is None:
        if os.environ.get("CI"):
            pytest.fail("node is not installed, so the browser port was NOT checked")
        pytest.skip("node is not installed: the browser port was NOT checked")
    return subprocess.run([node, str(PARITY), *args], capture_output=True, text=True, timeout=300)


def test_committed_files_are_what_the_model_yields(capsys):
    assert ld.check(clips=False, jobs=1) == 0, capsys.readouterr().out


def test_one_clip_still_renders_to_its_committed_wav():
    assert ld.render("growl-bass").astype("<i2").tobytes() == ld.read_wav(ld.OUT / "audio/growl-bass.wav")


def test_browser_port_matches_the_model():
    r = parity()
    assert r.returncode == 0, r.stdout + r.stderr
    assert re.search(r"PASS: 0 of \d{6} samples differ", r.stdout), r.stdout


def test_every_injected_bug_is_caught():
    r = parity("--controls")
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.count("CAUGHT ") == 13 and "MISSED" not in r.stdout, r.stdout


def test_an_injection_that_cannot_run_is_not_a_catch():
    assert parity("--inject", "NO_SUCH_BUG").returncode == 2
    assert parity("--inject", "KEFF").returncode == 1


def test_vectors_hold_the_rtl_bench_scenarios_and_every_preset():
    keys = [s[0] for s in json.loads((ld.OUT / "vectors/voice.json").read_text())["segments"]]
    import verify_voice as vv
    assert {k for k, *_ in vv.scenarios("quick")} <= set(keys)
    assert {f"preset-{p}" for p in ld.PRESETS} <= set(keys)


@pytest.mark.parametrize("damage", ["sample", "config", "level", "vector", "rom"])
def test_check_goes_red_on_a_damaged_file(tmp_path, monkeypatch, capsys, damage):
    shutil.copytree(ld.OUT, tmp_path / "listen")
    monkeypatch.setattr(ld, "OUT", tmp_path / "listen")
    clips, wav = ld.OUT / "audio/clips.json", ld.OUT / "audio/chords.wav"
    if damage == "sample":
        b = bytearray(wav.read_bytes())
        b[20000] ^= 1
        wav.write_bytes(b)
    elif damage == "vector":
        b = bytearray((ld.OUT / "vectors/voice.i16").read_bytes())
        b[2000] ^= 1
        (ld.OUT / "vectors/voice.i16").write_bytes(b)
    elif damage == "rom":
        p = ld.OUT / "data.mjs"
        p.write_text(p.read_text().replace("8025,", "8026,", 1))
    else:
        rows = json.loads(clips.read_text())
        rows[0]["config" if damage == "config" else "peak_dbfs"] = "2x voice" if damage == "config" else -6.0
        clips.write_text(json.dumps(rows))
    assert ld.check(clips=False, jobs=1) == 1
    assert capsys.readouterr().out.count("FAIL: ") == 1


def test_no_clip_touches_the_rail_and_every_clip_is_audible():
    rows = json.loads((ld.OUT / "audio/clips.json").read_text())
    for r in rows:
        assert r["samples_at_rail"] == 0 and -12 < r["peak_dbfs"] < 0 and r["rms_dbfs"] > -30, r


def test_page_loads_nothing_from_another_host():
    allowed = {"https://github.com/2AMLogic/gf180-parasynth/blob/main/docs/listen/README.md",  # a link, not a load
               "http://www.w3.org/2000/svg"}                                                  # an XML namespace
    for p in [*ld.OUT.glob("*.mjs"), *ld.OUT.glob("*.html"), *ld.OUT.glob("*.css"), *ld.OUT.glob("*.svg")]:
        assert set(re.findall(r"https?://[^\s\"'<>)]+", p.read_text())) <= allowed, p.name
    assert "default-src 'self'" in (ld.OUT / "index.html").read_text()
