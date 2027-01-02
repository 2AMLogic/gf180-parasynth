"""Controls for the listening demo (docs/listen/, tools/listen_demo.py).

The browser port has to give the Python fixed-point model's answer for every
sample, and the comparison has to be able to fail: tools/listen_parity.mjs
breaks the port thirteen ways and each must be caught. `tools/` is collected by
directory in CI, where a missing Node is a failure and not a skip.
"""
from __future__ import annotations

import json
import math
import os
import pathlib
import re
import shutil
import subprocess

import numpy as np
import pytest

import listen_demo as ld

PARITY = pathlib.Path(__file__).with_name("listen_parity.mjs")
STARTUP = pathlib.Path(__file__).with_name("listen_startup.mjs")
BROWSER = pathlib.Path(__file__).with_name("listen_browser_check.mjs")


def parity(*args: str, script: pathlib.Path = PARITY) -> subprocess.CompletedProcess:
    node = shutil.which("node")
    if node is None:
        if os.environ.get("CI"):
            pytest.fail("node is not installed, so the browser port was NOT checked")
        pytest.skip("node is not installed: the browser port was NOT checked")
    return subprocess.run([node, str(script), *args], capture_output=True, text=True, timeout=300)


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
    r = parity("--inject", "KEFF")
    assert r.returncode == 1 and re.search(r"KEFF: [1-9]\d* of \d+ samples differ", r.stdout), r.stdout + r.stderr


@pytest.mark.parametrize("damage", ["truncated", "missing", "bad json", "one sample wrong"])
def test_damaged_vectors_are_not_a_catch(tmp_path, damage):
    """Each of these used to make `--inject` exit 1, the code for a catch."""
    shutil.copytree(ld.OUT, tmp_path / "docs/listen", ignore=shutil.ignore_patterns("audio"))
    (tmp_path / "tools").mkdir()
    script = shutil.copy(PARITY, tmp_path / "tools")
    i16, meta = (tmp_path / "docs/listen/vectors" / f for f in ("voice.i16", "voice.json"))
    b = bytearray(i16.read_bytes())
    if damage == "truncated":
        i16.write_bytes(b[:-2])
    elif damage == "missing":
        i16.unlink()
    elif damage == "bad json":
        meta.write_text(meta.read_text()[:-10])
    else:
        b[2000] ^= 1
        i16.write_bytes(b)
    r = parity("--inject", "KEFF", script=script)
    assert r.returncode == 2 and "DID NOT RUN: " in r.stderr, r.stdout + r.stderr


def test_keys_pressed_during_audio_startup_do_not_upset_the_first_note():
    r = parity(script=STARTUP)
    assert r.returncode == 0 and r.stdout.count("ok ") == 4, r.stdout + r.stderr


def test_the_startup_check_fails_without_the_guard():
    r = parity("--control", script=STARTUP)
    assert r.returncode == 1 and r.stdout.count("FAIL ") == 3, r.stdout + r.stderr


@pytest.mark.parametrize("seconds", ["NaN", "Infinity", "0", "0.1", "2147484"])
def test_browser_refuses_unmeasurable_intervals(seconds):
    r = parity("--seconds", seconds, script=BROWSER)
    assert r.returncode == 2 and "REFUSED: --seconds" in r.stdout, r.stdout + r.stderr


@pytest.fixture(scope="module")
def live_browser(tmp_path_factory):
    """Opt in with CHROME=/path/to/chrome. Require a clean pass before any mutant."""
    if not os.environ.get("CHROME"):
        pytest.skip("set CHROME to run the live playback controls")
    record = tmp_path_factory.mktemp("live") / "clean.json"
    r = parity("--seconds", "7", "--record", str(record), script=BROWSER)
    assert r.returncode == 0, r.stdout + r.stderr
    result = json.loads(record.read_text())
    assert result["pass"] is True
    return result


def test_live_playback_record(live_browser):
    assert live_browser["wallSeconds"] >= 7
    assert live_browser["freshFrames"] is True
    assert abs(live_browser["audioSeconds"] - live_browser["wallSeconds"]) <= 0.125
    assert live_browser["chordPeak"] > 1000 and live_browser["minChordPeak"] > 0
    assert live_browser["mouseReleasePeak"] == 0


@pytest.mark.parametrize("defect, symptom", [
    ("suspend", "FAIL live playback"),
    ("stale", "FAIL live playback"),
    ("mute", "FAIL held chord"),
    ("mute-late", "FAIL held chord"),
    ("stuck", "FAIL silent after mouse release"),
])
def test_live_playback_controls(live_browser, tmp_path, defect, symptom):
    """Drive the real checker against a broken copy of the page, including choose()'s releaseAll."""
    page = tmp_path / "docs/listen"
    shutil.copytree(ld.OUT, page, ignore=shutil.ignore_patterns("*.wav", "*.mp3"))
    (tmp_path / "tools").mkdir()
    script = shutil.copy(BROWSER, tmp_path / "tools")
    app = page / "app.mjs"
    src = app.read_text()
    if defect == "stuck":
        target = 'for (const t of ["pointerup", "pointercancel", "lostpointercapture"])'
        replacement = "for (const t of [])"
    else:
        target = "patch = clone(PRESETS[name]);"
        change = {
            "suspend": "setTimeout(() => ctx.suspend(), 2600);",
            "stale": "setTimeout(() => { node.port.onmessage = null; }, 2600);",
            "mute": "patch.vol = 0;",
            "mute-late": "setTimeout(() => { patch.vol = 0; sendPatch(); }, 2600);",
        }[defect]
        replacement = target + f'\n  if (name === "para") {change}'
    assert src.count(target) == 1
    app.write_text(src.replace(target, replacement))
    record = tmp_path / "result.json"
    r = parity("--seconds", "7", "--record", str(record), script=script)
    assert r.returncode == 1 and symptom in r.stdout, r.stdout + r.stderr
    result = json.loads(record.read_text())
    assert result["pass"] is False and result["wallSeconds"] >= 7
    if defect in ("suspend", "stale"):
        assert result["freshFrames"] is False
        assert 0 < result["audioSeconds"] < 3 and result["chordPeak"] > 1000
    elif defect in ("mute", "mute-late"):
        assert result["freshFrames"] is True and result["minChordPeak"] == 0
        assert result["chordPeak"] == 0 if defect == "mute" else result["chordPeak"] > 1000
    else:
        assert result["mouseReleasePeak"] > 0


def test_host_vectors_do_not_depend_on_the_last_bits_of_pow():
    want = ld.host_patches()
    for eps in (-4, -1, 1, 4):
        assert ld.host_patches(eps) == want
    assert ld.canon(1135.4721679340048) == ld.canon(1135.472167934005)   # the pair macOS and Linux gave
    assert ld.host_patches(10 ** 6) != want                             # control: a real change still shows


@pytest.mark.parametrize("already_broken", [True, False])
def test_rtl_keff_requires_a_clean_pass_on_the_same_clip(monkeypatch, capsys, already_broken):
    """Run the real generator and comparator on the first growl-bass frame.
    The KEFF defect puts raw k on k_eff. If both builds do that, refuse."""
    import verify_voice as vv
    regs, writes, _ = ld.score("growl-bass")[0]
    monkeypatch.setattr(ld, "score", lambda name: [(regs, [w for w in writes if w[0] == 0], 1)])
    original = vv.scenarios
    builds = []

    def simulate(outdir, defines, rtl, simulator, go):
        builds.append(defines)
        row, state = (pathlib.Path(outdir) / "voice_expected.txt").read_text().splitlines()
        fields = row.split()
        tap = vv.FIELDS.index("k_eff")
        assert int(fields[tap]) != regs["k"]
        if already_broken or "INJECT_BUG_VOICE_KEFF" in defines:
            fields[tap] = str(regs["k"])
        output = pathlib.Path(outdir) / "voice_rtl_out.txt"
        output.write_text(f"0 {' '.join(fields)} 200\n{state}\n")
        return output

    monkeypatch.setattr(vv, "simulate", simulate)
    status = ld.cmd_rtl("growl-bass", None, "KEFF")
    out = capsys.readouterr().out
    assert "first k_eff mismatch at frame 0 [growl-bass]" in out
    if already_broken:
        assert status == 2 and "REFUSED" in out and "KEFF CAUGHT" not in out, out
        assert builds == [[]]
    else:
        assert status == 0 and "KEFF CAUGHT" in out, out
        assert builds == [[], ["INJECT_BUG_VOICE_KEFF"]]
    assert vv.scenarios is original


@pytest.mark.parametrize("inject, status", [(None, 2), ("KEFF", 2), ("KEFF", 0)])
def test_rtl_restores_scenarios_on_an_incomplete_comparison(monkeypatch, inject, status):
    import verify_voice as vv
    original = vv.scenarios
    calls = []

    def incomplete(argv):
        calls.append(argv)
        assert {s[0] for s in vv.scenarios("full")} == {"growl-bass"}
        if status == 0:  # A pass on only part of the clip is insufficient.
            vv.LAST_COMPARE.update(n=1, status=0, mism=dict.fromkeys(vv.FIELDS, 0))
        return status

    monkeypatch.setattr(vv, "main", incomplete)
    assert ld.cmd_rtl("growl-bass", None, inject) == 2
    assert vv.scenarios is original
    assert len(calls) == 1 and "--inject" not in calls[0]


def rtl_result(monkeypatch, compared: dict, deadline: dict, status: int) -> int:
    """A clean pass, then the given result for `rtl growl-bass --inject KEFF`."""
    import verify_voice as vv

    def main(argv):
        assert not vv.LAST_COMPARE and not vv.DEADLINE
        if "--inject" not in argv:
            vv.LAST_COMPARE.update(n=206400, status=0, mism=dict.fromkeys(vv.FIELDS, 0))
            vv.DEADLINE.update(go=8)
            return 0
        vv.LAST_COMPARE.update(compared)
        vv.DEADLINE.update(deadline)
        return status
    monkeypatch.setattr(vv, "main", main)
    monkeypatch.setattr(vv, "LAST_COMPARE", {"n": 206400, "mism": {"k_eff": 9}})   # stale: must not count
    monkeypatch.setattr(vv, "DEADLINE", {"overrun_frame": 0})
    return ld.cmd_rtl("growl-bass", None, "KEFF")


def test_rtl_defect_needs_a_completed_comparison_that_shows_it(monkeypatch, capsys):
    import verify_voice as vv
    n = sum(s[2] for s in ld.score("growl-bass"))
    assert n == 206400

    def mism(**k):
        return {"n": n, "mism": {**dict.fromkeys(vv.FIELDS, 0), **k}}
    assert rtl_result(monkeypatch, mism(k_eff=5, y19=5, sample=5), {}, 1) == 0
    assert "KEFF CAUGHT" in capsys.readouterr().out
    for compared, deadline, status, want in [
            ({}, {"overrun_frame": 0}, 1, 2),                      # overrun at frame 0, nothing compared
            ({}, {}, 2, 2),                                        # did not build or run
            (mism(k_eff=5), {}, 2, 2),                             # a refusal invalidates even a matching symptom
            ({**mism(k_eff=5), "n": n - 1}, {}, 1, 2),             # short comparison
            (mism(k_eff=5), {"late_samples": 3}, 1, 2),
            (mism(), {}, 0, 1),                                    # defect not seen
            (mism(sample=5, y19=5), {}, 1, 1),                     # some other defect
            (mism(osc0=5, k_eff=5), {}, 1, 1)]:                    # wrong before the defect's own tap
        assert rtl_result(monkeypatch, compared, deadline, status) == want, (compared, deadline)
        assert "KEFF CAUGHT" not in capsys.readouterr().out
    assert ld.cmd_rtl("growl-bass", None, "MIX_SAT") == 2          # no expected tap recorded


def test_worst_dc_window_is_over_every_100_ms_not_aligned_blocks():
    y = np.zeros(4 * 4800, dtype=np.int16)
    y[2400:7200] = 3277                                            # one window, half in each of two blocks
    assert ld.levels(y)["worst_100ms_dc_dbfs"] == round(20 * math.log10(3277 / 32768), 2)


def test_vectors_hold_the_rtl_bench_scenarios_and_every_preset():
    keys = [s[0] for s in json.loads((ld.OUT / "vectors/voice.json").read_text())["segments"]]
    import verify_voice as vv
    assert {k for k, *_ in vv.scenarios("quick")} <= set(keys)
    assert {f"preset-{p}" for p in ld.PRESETS} <= set(keys)


@pytest.mark.parametrize("damage", ["sample", "config", "level", "vector", "vector json", "rom"])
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
    elif damage == "vector json":
        p = ld.OUT / "vectors/voice.json"
        p.write_text(p.read_text().replace('"frames":', '"frames": ', 1))
    elif damage == "rom":
        p = ld.OUT / "data.mjs"
        p.write_text(p.read_text().replace("8025,", "8026,", 1))
    else:
        rows = json.loads(clips.read_text())
        rows[0]["config" if damage == "config" else "peak_dbfs"] = "2x voice" if damage == "config" else -6.0
        clips.write_text(json.dumps(rows))
    assert ld.check(clips=False, jobs=1) == 1
    out = capsys.readouterr().out
    named = {"sample": "chords: audio file", "config": "demo: wrong configuration", "level": "demo: levels",
             "vector": "vectors/voice.i16", "vector json": "vectors/voice.json", "rom": "data.mjs"}[damage]
    assert out.count("FAIL: ") == 1 and f"FAIL: {named}" in out, out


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
