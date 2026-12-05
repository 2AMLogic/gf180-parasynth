"""fpga/build_arty_pads.py's gates, without Vivado (#449).

What these can and cannot show: that the build REFUSES on a tampered kit ROM, a
missing/stale/injected bench record, a non-routed or failing timing report and
an undispositioned input -- and that the Tcl it emits is well-formed. They
cannot show that Vivado accepts the Tcl or that the image closes timing; that
is the build box's run."""
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
for _p in ("fpga", "model", "rtl-sketch"):
    sys.path.insert(0, str(ROOT / _p))

import build_arty                # noqa: E402
import build_arty_pads as bp    # noqa: E402
import pads_rom as pr           # noqa: E402
import verify_pads_top as vp    # noqa: E402
import xdc_bindings as xb       # noqa: E402


def test_sources_are_the_pads_wrapper_not_the_release_one():
    names = [p.name for p in bp.sources()]
    assert names[:3] == ["arty_a7_pads_top.v", "pads_seq.v", "pads_rom.v"]
    assert "arty_a7_top.v" not in names
    assert {"synth_top.v", "drum_kit.v", "drum_dp.v", "uart_bridge.v"} <= set(names)
    text = bp.tcl_script(Path("/tmp/pads test"), bp.sources())
    assert "-top arty_a7_pads_top " in text and "-top arty_a7_top " not in text
    assert "SIM_NO_MMCM=0" in text and "SIM_NO_MMCM=1" not in text
    assert "-verilog_define VOICE_OSC_2X -verilog_define VOICE_FILTER_2X" in text
    assert "arty-a7-100-pads.xdc" in text
    for step in ("route_design", "write_bitstream", "CONSTRAINT_MATCH_REFUSED",
                 "CONSTRAINT_EFFECT_REFUSED", "PADS_INPUT_REFUSED"):
        assert step in text


@pytest.mark.parametrize("config, present", [
    ({"OSC2X": 1, "FILTER2X": 1, "PULSE2X": 1}, ["VOICE_OSC_2X", "VOICE_FILTER_2X", "VOICE_PULSE_2X"]),
    ({"OSC2X": 0, "FILTER2X": 0, "PULSE2X": 0}, []),
])
def test_tcl_defines_follow_the_configuration(tmp_path, monkeypatch, config, present):
    monkeypatch.setattr(bp, "CONFIG", config)
    text = bp.tcl_script(tmp_path, bp.sources())
    every = ("VOICE_OSC_2X", "VOICE_FILTER_2X", "VOICE_PULSE_2X")
    assert [d for d in every if f"-verilog_define {d}" in text] == present


def test_tcl_is_well_formed():
    if not shutil.which("tclsh"):
        pytest.skip("Tcl interpreter unavailable")
    text = bp.tcl_script(Path("/tmp/pads test"), bp.sources())
    r = subprocess.run(["tclsh"], input="puts [info complete " + "{" + text + "}]",
                       capture_output=True, text=True)
    assert r.stdout.strip() == "1", r.stderr


def test_xdc_pins_and_queries():
    xdc = bp.XDC.read_text()
    # every object query has a stated match count (#315), or this raises; and
    # they are the release XDC's queries, no more and no fewer
    release = (ROOT / "fpga/boards/arty-a7-100.xdc").read_text()
    assert [q[1:] for q in xb.object_queries(xdc)] == [q[1:] for q in xb.object_queries(release)]
    want = {"{btn[0]}": "D9", "{btn[1]}": "C9", "{btn[2]}": "B9", "{btn[3]}": "B8",
            "sw_pads": "A8", "sw_reset": "A10"}
    for port, pin in want.items():
        assert f"set_property PACKAGE_PIN {pin} [get_ports {port}]" in xdc
        assert f"set_false_path -from [get_ports {port}]" in xdc
    assert "get_ports btn_reset" not in xdc
    # the release XDC is not this file and still has its reset on D9
    assert "set_property PACKAGE_PIN D9 [get_ports btn_reset]" in \
        (ROOT / "fpga/boards/arty-a7-100.xdc").read_text()


def _sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def _records(tmp_path, paths):
    """Three clean records in the full shape verify_pads_top.analyze() writes."""
    for sc in bp.SCENARIOS:
        d = tmp_path / sc
        d.mkdir()
        (d / "transcript.txt").write_text(f"{sc} pass")
        comp = {k: 0 for k in ("writes_bad", "extra_writes", "missing_writes",
                               "hit_frame_bad", "boot_frame_bad", "host_writes_missing",
                               "wire_mismatch", "swap", "width", "errs", "collisions",
                               "frames_no_sample", "busy_at_tick", "overrun", "x_bad")}
        comp.update(writes_expected=10, writes_seen=10, acks=10, presses=2,
                    boots=2 if sc == "reset" else 1, worst_strobe_cycle=155,
                    periods=100, periods_required=100, model_peak=10000,
                    i2s_incomplete=False, precondition=[])
        rec = {"state": "PASS", "exit_code": 0, "inject": None, "scenario": sc,
               "configuration": bp.CONFIG, "comparison": comp,
               "source_sha256": {str(p): _sha(p) for p in paths},
               "transcript_sha256": _sha(d / "transcript.txt")}
        (d / "verification.json").write_text(json.dumps(rec))


def test_verification_gate(tmp_path):
    src = tmp_path / "core.v"
    src.write_text("module core; endmodule")
    with pytest.raises(ValueError, match="missing"):
        bp.validate_verification(tmp_path, [src])
    _records(tmp_path, [src])
    assert set(bp.validate_verification(tmp_path, [src])) == set(bp.SCENARIOS)
    src.write_text("module other; endmodule")
    with pytest.raises(ValueError, match="source differs"):
        bp.validate_verification(tmp_path, [src])
    src.write_text("module core; endmodule")
    path = tmp_path / "reset/verification.json"
    good = json.loads(path.read_text())
    for mutate, match in [({"inject": "PADS_TRIG_STUCK"}, "clean PASS"),
                          ({"state": "REFUSED"}, "clean PASS"),
                          ({"scenario": "phases"}, "clean PASS")]:
        path.write_text(json.dumps({**good, **mutate}))
        with pytest.raises(ValueError, match=match):
            bp.validate_verification(tmp_path, [src])
    for field, value in [("frames_no_sample", 1), ("hit_frame_bad", 1), ("periods", 99),
                         ("presses", 0)]:
        path.write_text(json.dumps({**good, "comparison": {**good["comparison"], field: value}}))
        with pytest.raises(ValueError, match="passing comparison"):
            bp.validate_verification(tmp_path, [src])
    path.write_text(json.dumps(good))
    (tmp_path / "reset/transcript.txt").write_text("another run")
    with pytest.raises(ValueError, match="transcript"):
        bp.validate_verification(tmp_path, [src])


ABSENT = object()

INCOMPLETE_COMPARISONS = [
    pytest.param({"i2s_incomplete": True}, id="i2s-incomplete"),
    pytest.param({"worst_strobe_cycle": 0}, id="strobe-0"),
    pytest.param({"worst_strobe_cycle": 256}, id="strobe-256"),
    pytest.param({"worst_strobe_cycle": 999}, id="strobe-999"),
    pytest.param({"boots": 0}, id="no-boot"),
    pytest.param({"boots": 1}, id="one-boot-for-two-segments"),
    pytest.param({"boots": ABSENT}, id="boots-absent"),
    pytest.param({"acks": 0}, id="no-acks"),
    pytest.param({"writes_seen": 1}, id="one-of-ten-writes-seen"),
    pytest.param({"writes_expected": 0}, id="nothing-expected-but-ten-seen"),
    pytest.param({"host_writes_missing": 3}, id="host-writes-missing"),
    pytest.param({"precondition": ["the model's loudest sample is 0 LSB"]}, id="precondition"),
    pytest.param({"model_peak": 0}, id="silent-model"),
    pytest.param({"periods": True, "periods_required": True}, id="bool-periods"),
    pytest.param({"writes_seen": True, "presses": True, "wire_mismatch": False}, id="bool-counters"),
    pytest.param({"periods": 100.0, "periods_required": 100.0, "wire_mismatch": 0.0}, id="float-counters"),
]


def _reset_record_with(tmp_path, comparison_change):
    path = tmp_path / "reset/verification.json"
    good = json.loads(path.read_text())
    comp = {k: v for k, v in {**good["comparison"], **comparison_change}.items() if v is not ABSENT}
    path.write_text(json.dumps({**good, "comparison": comp}))


@pytest.mark.parametrize("change", INCOMPLETE_COMPARISONS)
def test_verification_gate_rejects_an_incomplete_or_defeating_comparison(tmp_path, change):
    src = tmp_path / "core.v"
    src.write_text("module core; endmodule")
    _records(tmp_path, [src])
    assert set(bp.validate_verification(tmp_path, [src])) == set(bp.SCENARIOS)
    _reset_record_with(tmp_path, change)
    with pytest.raises(ValueError, match="passing comparison"):
        bp.validate_verification(tmp_path, [src])


@pytest.mark.parametrize("change, match", [
    pytest.param({"exit_code": False}, "clean PASS", id="exit-code-false"),
    pytest.param({"exit_code": 0.0}, "clean PASS", id="exit-code-float"),
    pytest.param({"comparison": None}, "passing comparison", id="comparison-null"),
    pytest.param({"comparison": []}, "passing comparison", id="comparison-list"),
])
def test_verification_gate_rejects_a_malformed_record(tmp_path, change, match):
    src = tmp_path / "core.v"
    src.write_text("module core; endmodule")
    _records(tmp_path, [src])
    path = tmp_path / "reset/verification.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), **change}))
    with pytest.raises(ValueError, match=match):
        bp.validate_verification(tmp_path, [src])


COMMITTED_BOOTS = {"phases": 1, "switch": 1, "reset": 2}


@pytest.mark.parametrize("sc", bp.SCENARIOS)
def test_the_committed_clean_runs_satisfy_the_one_contract(sc):
    """The real producer's records, not a fixture built from the guard's own
    field list: each must pass the shared contract with the BOOT count its
    script implies."""
    rec = json.loads((ROOT / "fpga/reports/arty/pads-bench" / sc / "verification.json").read_text())
    assert len(vp.SCENARIOS[sc]().segs) == COMMITTED_BOOTS[sc] == rec["comparison"]["boots"]
    assert vp.comparison_problems(rec["comparison"], expected_boots=COMMITTED_BOOTS[sc],
                                  require_presses=True) == []


def _fake_simulator(monkeypatch, outdir, written):
    """iverilog and vvp that exit 0; vvp writes only the `written` output
    files. Returns the commands run."""
    import verify_synth_top as top
    calls = []

    def run(cmd, **_kwargs):
        calls.append(cmd)
        if cmd[0].endswith("vvp"):
            for k in written:
                (outdir / f"pads_{k}.txt").write_text("fresh\n")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(top, "tool", lambda name: f"/fake/{name}")
    monkeypatch.setattr(vp.subprocess, "run", run)
    return calls


def test_simulate_does_not_read_a_stale_output_vvp_did_not_rewrite(tmp_path, monkeypatch):
    outdir = tmp_path / "run"
    stale = [outdir / f"pads_{k}.txt" for k in ("wrs", "i2s", "txd")]
    for p in stale:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("stale\n")
    _fake_simulator(monkeypatch, outdir, written=())
    assert vp.simulate("phases", None, outdir) is None
    assert not any(p.exists() for p in stale)


def test_simulate_requires_every_output_after_a_zero_exit(tmp_path, monkeypatch):
    outdir = tmp_path / "run"
    _fake_simulator(monkeypatch, outdir, written=("wrs", "i2s"))
    assert vp.simulate("phases", None, outdir) is None


def test_simulate_returns_the_run_when_every_output_was_written(tmp_path, monkeypatch):
    outdir = tmp_path / "run"
    calls = _fake_simulator(monkeypatch, outdir, written=("wrs", "i2s", "txd"))
    run = vp.simulate("phases", None, outdir)
    assert run is not None and set(run["files"]) == {"wrs", "i2s", "txd"}
    defines = build_arty.config_defines(bp.CONFIG) + ["PADS_HIER"]
    assert [a for a in calls[0] if a.startswith("-D")] == [f"-D{d}" for d in defines]


def test_analyze_verdict_is_the_shared_contract_and_nothing_else(tmp_path, monkeypatch):
    """Through the real analyze(), without a simulator: on a run with nothing
    in it the verdict is the one comparison_problems gives on the comparison
    it produced, and with that answered `clean` analyze() adds nothing."""
    script = vp.Script()
    script.end(3 * vp.CPF)
    files = {}
    for k in ("wrs", "i2s", "txd"):
        files[k] = tmp_path / f"pads_{k}.txt"
        files[k].write_text("")
    report = ["tb_pads_top: SEG 0 periods 0",
              "tb_pads_top: writes drained 0, spi+uart slot collisions 0 (must be 0)",
              "tb_pads_top: sample strobed in 1 frames, MISSING in 0, worst strobe cycle 155 of 256",
              "tb_pads_top: datapath busy at a tick: 0; core overrun 0"]
    run = {"outdir": tmp_path, "script": script, "report": report,
           "files": {k: str(p) for k, p in files.items()},
           "scenario": "phases", "inject": None, "hier": False}
    ok, comp, _detail = vp.analyze(run)
    assert not ok
    assert vp.comparison_problems(comp, expected_boots=len(script.segs))
    monkeypatch.setattr(vp, "comparison_problems", lambda comp, **_kwargs: [])
    assert vp.analyze(run)[0]


def test_timing_summary_reads_a_real_routed_report():
    """The release image's committed UART-bridge build: the parser must read
    its numbers and refuse it as the pads design."""
    text = (ROOT / "fpga/reports/arty/uart-bridge-2025.1/timing.rpt").read_text()
    with pytest.raises(ValueError, match="not for arty_a7_pads_top"):
        bp.timing_summary(text)
    m = bp.timing_summary(text, design="arty_a7_top")
    assert m["wns_ns"] == 46.102 and m["setup_failing"] == 0 and m["setup_endpoints"] == 40510
    assert bp.timing_verdict(m) == (True, [])
    bad = {**m, "wns_ns": -0.01, "hold_failing": 2.0}
    ok, why = bp.timing_verdict(bad)
    assert not ok and any("WNS" in w for w in why) and any("hold" in w for w in why)
    assert not bp.timing_verdict({**m, "setup_endpoints": 0.0})[0]
    with pytest.raises(ValueError, match="routed"):
        bp.timing_summary(text.replace("Routed", "Placed"), design="arty_a7_top")


def test_pads_inputs_report():
    good = "".join(f"INPUT\t{p}\t1\tstage1 a; stage2 b\n" for p in bp.INPUTS) + "END\t0\n"
    assert bp.pads_inputs_report(good) == []
    assert bp.pads_inputs_report(good.replace("INPUT\tsw_reset\t1", "INPUT\tsw_reset\t0"))
    assert bp.pads_inputs_report(good.replace("END\t0\n", ""))
    assert bp.pads_inputs_report("\n".join(good.splitlines()[1:]))      # btn[0] absent


def test_tampered_kit_rom_refuses_the_build_before_vivado(tmp_path, monkeypatch):
    text = pr.ROM_V.read_text()
    bad = tmp_path / "pads_rom.v"
    bad.write_text(text.replace("8'd2: word = {1'b0, 1'b1, 8'h20, 32'h0001184E};",
                                "8'd2: word = {1'b0, 1'b1, 8'h20, 32'h0001184F};"))
    assert bad.read_text() != text
    monkeypatch.setattr(pr, "ROM_V", bad)
    out = tmp_path / "out"
    rc = bp.main(["--out", str(out), "--verification", str(tmp_path / "none"),
                  "--prepare-only", "--vivado", "/nonexistent/vivado"])
    rep = json.loads((out / "report.json").read_text())
    assert rc == 2 and rep["state"] == "REFUSED" and "kit-hash" in rep["reason"]
    assert not (out / "build.tcl").exists()
