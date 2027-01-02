#!/usr/bin/env python3
"""The guards around the smaller 2x voices (issue #1048, docs/voice-area-options.md).

What could go wrong without anything else noticing:
  the generated voice drifts from voice_dp.v, or an edit silently misses
  a bench "tests" the replacement while compiling the original
  the flow synthesises a file list the bench never simulated
  one of these files reaches the Arty image's compiled sources
  the direct model depends on how its frames are divided into calls
"""
from __future__ import annotations

import pathlib
import re
import subprocess
import sys

import numpy as np
import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "rtl-sketch"), str(ROOT / "model")]
import gen_voice_direct as gen  # noqa: E402
import verify_synth_top as vt  # noqa: E402
import verify_voice as vv  # noqa: E402
import verify_voice_shared as vs  # noqa: E402
import voice_fx as vf  # noqa: E402
from voice_direct2x import VoiceDirect2x  # noqa: E402

SOURCE = gen.SOURCE.read_text()


def test_the_generated_voice_is_current():
    assert gen.main(["--check"]) == 0


def test_check_reports_a_source_edit_the_copy_has_not_seen(monkeypatch, tmp_path):
    edited = tmp_path / "voice_dp.v"
    edited.write_text(SOURCE.replace("19'sd21600", "19'sd21599", 1))
    monkeypatch.setattr(gen, "SOURCE", edited)
    assert gen.main(["--check"]) == 1


@pytest.mark.parametrize("anchor", [
    "    wire [23:0] ph   = phase[kk];\n", "    reg         lad_sv, lad_ch;\n",
    "                S_DWAIT: begin\n", "                S_ACC: begin\n",
    "                S_LGO: begin\n",
    "                    lad_ch <= 1'b0; y_seen <= 1'b0; d_seen <= 1'b0;\n",
    "                    state <= S_EA1;\n",
])
@pytest.mark.parametrize("copies", [0, 2])
def test_a_missing_or_doubled_anchor_is_refused_and_writes_nothing(anchor, copies, monkeypatch, tmp_path, capsys):
    assert SOURCE.count(anchor) == 1
    src, out = tmp_path / "voice_dp.v", tmp_path / "out.v"
    src.write_text(SOURCE.replace(anchor, anchor * copies))
    out.write_bytes(b"last good generation\n")
    monkeypatch.setattr(gen, "SOURCE", src)
    monkeypatch.setattr(gen, "TARGET", out)
    monkeypatch.setattr(gen, "ROOT", tmp_path)
    for args in ([], ["--check"]):
        assert gen.main(args) == 2
        assert "REFUSED" in capsys.readouterr().out
        assert out.read_bytes() == b"last good generation\n"


def test_reversed_span_is_refused():
    with pytest.raises(gen.Refused):
        gen.span("end start", "start", "end", "")


def test_launch_must_end_at_the_advance():
    with pytest.raises(gen.Refused, match="missing end"):
        gen.generate(SOURCE.replace("state <= S_EA1;\n                end\n", "state <= S_EA1;\n"))


def test_undef_resolves_only_the_named_options():
    text = "a\n`ifdef X\nb\n`ifdef Y\nc\n`endif\n`else\nd\n`ifdef Y\ne\n`endif\n`endif\n`ifndef X\nf\n`endif\n"
    assert gen.undef(text, ("X",)) == "a\nd\n`ifdef Y\ne\n`endif\nf\n"
    with pytest.raises(gen.Refused):
        gen.undef("`ifdef X\n", ("X",))


@pytest.mark.parametrize("rc,output,clean,control", [
    (0, "FRAMED_PASS frames=4000", 0, 1),
    (0, "pass 0 frame 2: y 1 want 0\nFRAMED_FAIL frames=4000 mismatches=1", 1, 0),
    (1, "FRAMED_PASS frames=4000", 2, 2),
    (1, "FRAMED_FAIL frames=4000 mismatches=5", 2, 2),
    (0, "FRAMED_FAIL frames=12 mismatches=0", 2, 2),
    (0, "FRAMED_FAIL frames=12 mismatches=1", 2, 2),
    (0, "FRAMED_FAIL frames=4000 mismatches=0", 2, 2),
    (0, "FRAMED_FAIL frames=4000", 2, 2),
    (0, "FRAMED_PASS frames=40001", 2, 2),
    (0, "FRAMED_PASS frames=4000\nFRAMED_FAIL frames=4000 mismatches=1", 2, 2),
    (0, "FRAMED_PASS frames=4000\nFRAMED_PASS frames=4000", 2, 2),
    (0, "diagnostic: FRAMED_FAIL frames=4000 mismatches=1", 2, 2),
    (0, "", 2, 2),
])
def test_converter_requires_one_complete_verdict(monkeypatch, capsys, rc, output, clean, control):
    monkeypatch.setattr(vs.shutil, "which", lambda name: name)

    def simulator(cmd, **kwargs):
        if cmd[0] == "iverilog":
            return subprocess.CompletedProcess(cmd, 0, "", "")
        assert cmd[0] == "vvp"
        return subprocess.CompletedProcess(cmd, rc, output + "\n", "")

    monkeypatch.setattr(vs.subprocess, "run", simulator)
    for args, expected in (([], clean), (["--inject", "RATE_CONV_2X_SIGN", "--expect-fail"], control)):
        assert vs.main(["conv", *args]) == expected
        log = capsys.readouterr().out
        if expected == 2:
            assert "NO-VERDICT" in log and "caught" not in log


@pytest.mark.parametrize("frames,inject,expect", [
    (0, None, False), (-1, None, False), (4000, None, True), (4000, "DECIM_OUT_SIGN", True),
])
def test_converter_refuses_empty_runs_and_unrelated_controls(monkeypatch, frames, inject, expect):
    monkeypatch.setattr(vs.shutil, "which", lambda name: name)
    monkeypatch.setattr(vs.subprocess, "run", lambda *a, **kw: pytest.fail("unexpected simulator"))
    assert vs.conv(frames, inject, expect) == 2


def test_short_converter_run_timing_out_never_counts_as_a_catch(monkeypatch, capsys):
    monkeypatch.setattr(vs.shutil, "which", lambda name: name)

    def timeout(cmd, **kwargs):
        if cmd[0] == "iverilog":
            assert "-DINJECT_BUG_RATE_CONV_2X_SIGN" in cmd
            return subprocess.CompletedProcess(cmd, 0, "", "")
        assert len(pathlib.Path(cmd[-1].removeprefix("+vectors=")).read_text().splitlines()) == 12
        raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])

    monkeypatch.setattr(vs.subprocess, "run", timeout)
    assert vs.conv(12, "RATE_CONV_2X_SIGN", True) == 2
    assert "NO-VERDICT" in capsys.readouterr().out


def test_the_swaps_compile_the_replacements_and_not_the_originals():
    shared = vs.swap(vv.RTL_FILES, ("osc", "filter"))
    assert not {"osc_2x_saw_bank.v", "polyblep_saw_pair.v", "rate_conv_2x.v"} & set(shared)
    assert {"voice_shared/osc_2x_saw_bank.v", "voice_shared/rate_conv_2x.v", "voice_dp.v"} <= set(shared)
    direct = vs.direct(vt.VOICE_ONLY_SRCS)
    assert "voice_dp.v" not in direct and not set(vs.TWO_X) & set(direct)
    for swap in (lambda f: vs.swap(f, ("osc",)), vs.direct):        # nothing to replace: not a pass
        with pytest.raises(ValueError):
            swap(["tb_voice.v", "ladder_dp_n.v"])


def _config_files(impl: str) -> list[str]:
    config = (ROOT / "pnr/orfs/synth_top/config.mk").read_text()
    common = re.search(r"^VOICE_TOP_RTL = (.*)$", config, re.M).group(1)
    block = re.search(rf"ifeq \(\$\(VOICE_IMPL\),{impl}\)\nexport VERILOG_FILES\s*= (.*)\nendif", config).group(1)
    return sorted(f.replace("$(RTL)/", "") for f in block.replace("$(VOICE_TOP_RTL)", common).split())


def test_the_flow_synthesises_what_the_bench_simulates():
    assert _config_files("direct") == sorted(vs.direct(vt.VOICE_ONLY_SRCS))
    assert _config_files("shared") == sorted(vs.swap(vt.VOICE_ONLY_SRCS, ("osc", "filter")))


def test_none_of_these_files_is_an_arty_source():
    assert not any("voice_shared" in f or f in ("voice_dp_direct.v", "decim_out_2x.v") for f in vt.SRCS)


def _patch(waves):
    return VoiceDirect2x.patch_regs(waves=waves, detune=(0.0, 0.1, 7.0), cutoff=(300, 9000), q=0.8, drive=1.5)


def test_the_model_does_not_depend_on_how_frames_are_split():
    regs = _patch(("saw", "shark", "pulse15"))
    ops = [(0, "INC", k, x, True) for k, x in enumerate(vf.VoiceFx.note_incs(63, regs["detune"]))] + [(0, "GATE", 1)]
    whole = VoiceDirect2x().play(regs, ops, 600)
    v = VoiceDirect2x()
    parts = np.concatenate([v.play(regs, ops, 1), v.play(regs, [], 36), v.play(regs, [], 563)])
    assert np.any(whole) and np.array_equal(whole, parts)


@pytest.mark.parametrize("shape", ["saw", "revsaw", "square", "pulse15", "shark", "tri", "sine"])
def test_sub_step_0_of_half_the_rate_is_the_established_oscillator(shape):
    """At twice the increment the sub-steps ARE the base-rate oscillator's samples."""
    inc, n = 0x2A5F2 * 2, 400
    o = vf.OscFx(shape)
    want = o.render(2 * n, inc // 2)
    v = VoiceDirect2x()
    regs = _patch((shape,) * 3)
    v.play(regs, [(0, "INC", k, inc, True) for k in range(3)] + [(0, "GATE", 1)], n)
    got = v.trace["osc_2x"][0]
    # the reciprocal comes from `inc` and not from inc/2: same mantissa, so the same word
    assert vf.recip_of(inc)[1] == vf.recip_of(inc // 2)[1]
    assert np.array_equal(got, want)
