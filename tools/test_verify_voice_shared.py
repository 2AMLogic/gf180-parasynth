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


OSC, FILTER, PULSE = "-DVOICE_OSC_2X", "-DVOICE_FILTER_2X", "-DVOICE_PULSE_2X"


def _config(impl, defines="", voice_only=1):
    return subprocess.run(
        ["make", "-s", "--no-print-directory", "-f", "pnr/orfs/synth_top/config.mk", "-f", "-",
         "show", f"VOICE_ONLY={voice_only}", f"VOICE_IMPL={impl}", f"VERILOG_DEFINES={defines}"],
        input='show:\n\t@echo "$$DESIGN_NAME"\n\t@echo "$$VERILOG_DEFINES"\n\t@echo "$$VERILOG_FILES"\n',
        cwd=ROOT, capture_output=True, text=True)


@pytest.mark.parametrize("impl,given,expected", [
    ("direct", "", []), ("shared", "", [OSC, FILTER]),
    ("shared", OSC + " -DOTHER", [OSC, FILTER, "-DOTHER"]),
    ("shared", OSC + " " + FILTER, [OSC, FILTER]),
])
def test_the_flow_synthesises_what_the_bench_simulates(impl, given, expected):
    result = _config(impl, given)
    assert result.returncode == 0, result.stderr
    top, defines, files = result.stdout.splitlines()
    assert top == "synth_top_voice"
    assert sorted(defines.split()) == sorted(expected)
    bench = vs.direct(vt.VOICE_ONLY_SRCS) if impl == "direct" else vs.swap(vt.VOICE_ONLY_SRCS, ("osc", "filter"))
    assert sorted(str(pathlib.Path(f).relative_to(vs.RTL)) for f in files.split()) == sorted(bench)


@pytest.mark.parametrize("impl,defines,voice_only,reason", [
    ("shared", PULSE, 1, "VOICE_PULSE_2X"),
    ("shared", f"{OSC} {FILTER} {PULSE}=1", 1, "VOICE_PULSE_2X"),
    ("shared", "", 0, "VOICE_ONLY=1"), ("direct", "", 0, "VOICE_ONLY=1"),
    ("typo", "", 1, "VOICE_IMPL"),
])
def test_flow_refuses_unsupported_selection(impl, defines, voice_only, reason):
    result = _config(impl, defines, voice_only)
    assert result.returncode != 0 and reason in result.stderr


@pytest.fixture
def compiles(monkeypatch):
    """Let the real bench construct its compiler argv. Stop before running any RTL."""
    calls = []

    def compiler(cmd, **kwargs):
        assert cmd[0] == "iverilog"
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 1, "", "stop at compiler")

    monkeypatch.setattr(vv, "generate", lambda *a, **kw: ([], [], [], []))
    for bench in (vv, vt):
        monkeypatch.setattr(bench, "tool", lambda name: name)
    monkeypatch.setattr(subprocess, "run", compiler)
    return calls


@pytest.mark.parametrize("options,blocks,defines", [
    (["voice"], ("osc", "filter"), [OSC, FILTER]),
    (["voice", "--osc2x"], ("osc", "filter"), [OSC, FILTER]),
    (["--blocks", "osc", "voice"], ("osc",), [OSC]),
    (["--blocks", "filter", "voice"], ("filter",), [OSC, FILTER]),
    (["--blocks", "filter", "voice", "--pulse2x"], ("filter",), [OSC, FILTER, PULSE]),
    (["voice", "--inject", "OSC2X_BANK_LASTPAIR"], ("osc", "filter"),
     [OSC, FILTER, "-DINJECT_BUG_OSC2X_BANK_LASTPAIR"]),
    (["top", "--voice-only", "--m5a-smoke"], ("osc", "filter"), [OSC, FILTER, "-DVOICE_ONLY"]),
])
def test_shared_compiler_receives_selected_blocks_and_defines(compiles, tmp_path, options, blocks, defines):
    assert vs.main([*options, "--outdir", str(tmp_path)]) == 2
    cmd, = compiles
    assert sorted(x for x in cmd if x.startswith("-D")) == sorted(defines)
    files = [str(pathlib.Path(x).relative_to(vs.RTL)) if pathlib.Path(x).is_absolute() else x
             for x in cmd if x.endswith(".v")]
    bench = [*vt.VOICE_ONLY_SRCS, "tb_top_bx.v", "uart_bridge.v"] if "top" in options else vv.RTL_FILES
    assert sorted(files) == sorted(vs.swap(bench, blocks))


def test_direct_override_reaches_the_compiler(compiles, tmp_path):
    stub = vs.RTL / "stubs/voice_dp_stub.v"
    assert vs.main(["--direct", "voice", "--rtl", str(stub), "--outdir", str(tmp_path)]) == 2
    cmd, = compiles
    assert "stubs/voice_dp_stub.v" in cmd and "decim_out_2x.v" in cmd
    assert "voice_dp_direct.v" not in cmd and "voice_dp.v" not in cmd


@pytest.mark.parametrize("copies", [0, 2])
def test_missing_or_duplicate_override_target_refuses_before_compile(compiles, monkeypatch, tmp_path, copies, capsys):
    files = [f for f in vv.RTL_FILES if f != vv.VOICE_RTL] + [vv.VOICE_RTL] * copies
    monkeypatch.setattr(vv, "RTL_FILES", files)
    assert vv.simulate(str(tmp_path), [], rtl="stubs/voice_dp_stub.v") is None
    assert not compiles and "REFUSED" in capsys.readouterr().out


def test_direct_then_shared_does_not_leak_sources_or_model(compiles, tmp_path):
    original = vv.RTL_FILES, vv.VOICE_RTL, vv.vf.VoiceFx, vv.scenarios
    args = ["--stress", "voice", "--outdir", str(tmp_path)]
    assert vs.main(["--direct", *args]) == 2
    assert (vv.RTL_FILES, vv.VOICE_RTL, vv.vf.VoiceFx, vv.scenarios) == original
    assert vs.main(args) == 2
    direct, shared = compiles
    assert "voice_dp_direct.v" in direct and "voice_dp.v" not in direct and OSC not in direct
    assert "voice_dp.v" in shared and "voice_dp_direct.v" not in shared and OSC in shared


@pytest.mark.parametrize("args", [
    ["voice", "--pulse2x"], ["top", "--pulse2x"], ["voice", "--define", "VOICE_PULSE_2X"],
    ["voice", "--define=VOICE_PULSE_2X=1"], ["--blocks", "", "voice"],
    ["--direct", "voice", "--filter2x"], ["--blocks", "osc,osc", "voice"], ["--direct", "top"],
    ["--blocks", "osc", "--direct", "voice"], ["voice", "--define", "VOICE_FILTER_2X"],
])
def test_invalid_voice_selection_is_refused_before_compile(compiles, tmp_path, args):
    with pytest.raises(SystemExit) as exc:
        vs.main([*args, "--outdir", str(tmp_path)])
    assert exc.value.code == 2 and not compiles


def test_none_of_these_files_is_an_arty_source():
    assert not any("voice_shared" in f or f in ("voice_dp_direct.v", "decim_out_2x.v") for f in vt.SRCS)


def test_bank3_reaches_both_substeps_from_reset(tmp_path, monkeypatch):
    monkeypatch.setattr(vv, "scenarios", vs.stress)
    rows, _, writes, report = vv.generate(str(tmp_path), "quick", {"bank3"}, oversample_2x=True, filter_2x=True)
    assert len(rows) == 47 and report[0]["f0"] == 0
    # Inspect the words delivered to tb_voice, including the silent second ladder.
    image = {a: d for f, _, a, d in writes if f == 0}
    assert [image[a] for a in (0x04, 0x05, 0x06, 0x1F, 0x2D, 0x0C, 0x0F)] == [0, 0, 0, 5, 1, 256, 1]
    assert [w for w in writes if w[0] > 0] == [
        (1, 1, 0, 0xF00000), (17, 1, 1, 0xF00000), (33, 1, 2, 0xF00000),
        (37, 0, 0, 0xF80000), (41, 0, 1, 0xF80000), (45, 0, 2, 0xF80000)]
    for k in range(3):
        inc = vv.FIELDS.index(f"inc{k}")
        assert rows[46][inc] != rows[45][inc]  # the divider must run three times
        step = rows[46][inc] >> 1
        phase = rows[45][vv.FIELDS.index(f"phase2x{k}")]  # tap is post-advance
        for sub in (phase, phase + step):
            for edge in (0, 1 << 23):  # wrap, and the extra edge of the square control
                p = (sub - edge) % (1 << 24)
                assert min(p, (1 << 24) - p) < step


def test_shared_bank_deadline(tmp_path, monkeypatch):
    """The same glide, changing only ROUTE or the bank. Compare at production GO."""
    if not (vv.tool("iverilog") and vv.tool("vvp")):
        pytest.skip("iverilog/vvp unavailable")
    args = ["voice", "--outdir", str(tmp_path)]
    assert vs.main(["--stress", *args, "--only", "bank3"]) == 0
    routed = vv.DEADLINE["worst_strobe"]
    # The last column is latency from go to the producing edge. The chip
    # sees the registered sample in the following cycle.
    frame = (tmp_path / "voice_rtl_out.txt").read_text().splitlines()[46].split()
    assert int(frame[0]) == 46 and int(frame[-1]) + vv.DEADLINE["go"] + 1 == routed
    assert routed <= 254

    monkeypatch.setattr(vv, "scenarios", lambda *_: [vs.bank_stress(route=0)])
    assert vs.main(args) == 0
    bypass = vv.DEADLINE["worst_strobe"]
    assert routed - bypass == 22  # omitting the 0x0F write must be observable

    # Establish a clean square baseline with the parallel bank. Only this
    # negative control deliberately bypasses the shared selector's pulse refusal.
    monkeypatch.setattr(vv, "scenarios", lambda *_: [vs.bank_stress(wave="square")])
    assert vs.main(["--blocks", "filter", *args, "--pulse2x"]) == 0
    monkeypatch.setattr(vv, "RTL_FILES", vs.swap(vv.RTL_FILES, ("osc", "filter")))
    # Reuse the clean square run's exact vectors. A failed process cannot
    # stand in for tb_voice's successful exit on the expected overrun.
    assert vv.simulate(str(tmp_path), ["VOICE_OSC_2X", "VOICE_FILTER_2X", "VOICE_PULSE_2X"]) is not None
    assert vv.DEADLINE == {"overrun_frame": 46}
    print(f"shared bank saw strobe at frame 46: ROUTE=1 {routed}, ROUTE=0 {bypass}. "
          "Excluded square configuration overran frame 46.")


def test_bank3_cannot_follow_a_continuing_scenario(compiles, tmp_path, capsys):
    with pytest.raises(SystemExit) as exc:
        vs.main(["--stress", "voice", "--only", "saw3,bank3", "--outdir", str(tmp_path)])
    assert exc.value.code == 2 and "bank3" in capsys.readouterr().err and not compiles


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
