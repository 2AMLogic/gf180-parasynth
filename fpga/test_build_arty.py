import hashlib
import json
from pathlib import Path

import pytest

import build_arty as build


def test_freezes_selected_baseline_and_full_core_sources():
    assert build.CONFIG == {"OSC2X": 1, "FILTER2X": 1, "PULSE2X": 0}
    paths = build.sources()
    assert paths[0].name == "arty_a7_top.v"
    assert {p.name for p in paths} >= {"drum_kit.v", "drum_dp.v", "modal_dp.v",
                                      "rate_conv_2x.v", "spi_ctl.v", "i2s_tx.v"}
    text = build.tcl_script(Path("/tmp/arty test"), paths)
    assert "xc7a100tcsg324-1" in text
    assert "VOICE_FILTER_2X" in text and "VOICE_OSC_2X" in text
    assert "VOICE_PULSE_2X" not in text
    assert "route_design" in text and "write_bitstream" in text
    assert "SIM_NO_MMCM=1" not in text
    assert "SIM_NO_MMCM=0" in text
    # UG904: non-project defines belong to synth_design. read_verilog -define
    # requires compile-unit mode and refused our first real Vivado build.
    assert "read_verilog -define" not in text
    assert "-verilog_define VOICE_OSC_2X -verilog_define VOICE_FILTER_2X" in text


def test_verification_cannot_be_missing_stale_or_mutated(tmp_path):
    source = tmp_path / "core.v"
    source.write_text("module core; endmodule")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    result = tmp_path / "verification.json"
    with pytest.raises(ValueError, match="verification"):
        build.validate_verification(result, [source])
    result.write_text(json.dumps({"state": "PASS", "exit_code": 0, "inject": None,
        "configuration": build.CONFIG, "source_sha256": {str(source): digest},
        "transcript_sha256": hashlib.sha256(b"numerical pass").hexdigest(),
        "comparison": {"wire_mismatch": 0, "swap": 0, "width": 0, "core_bad": 0,
            "writes_bad": 0, "frame_pred_bad": 0, "frame_no_pred": 0,
            "busy_at_tick": 0, "overrun": 0, "overflow": 0, "frames_no_sample": 0,
            "periods": 20, "writes_seen": 3, "writes_sent": 3, "worst_strobe_cycle": 175}}))
    result.with_name("verification.txt").write_text("numerical pass")
    build.validate_verification(result, [source])
    source.write_text("module wrong; endmodule")
    with pytest.raises(ValueError, match="source"):
        build.validate_verification(result, [source])
    source.write_text("module core; endmodule")
    record = json.loads(result.read_text())
    record["inject"] = "ARTY_SDATA_ZERO"
    result.write_text(json.dumps(record))
    with pytest.raises(ValueError, match="clean"):
        build.validate_verification(result, [source])
    record["inject"] = None
    for field, value in [("periods", 0), ("writes_seen", 0), ("writes_sent", 4),
                         ("wire_mismatch", 1), ("worst_strobe_cycle", 256)]:
        changed = {**record, "comparison": {**record["comparison"], field: value}}
        result.write_text(json.dumps(changed))
        with pytest.raises(ValueError, match="numerical comparison"):
            build.validate_verification(result, [source])
    result.write_text(json.dumps(record))
    result.with_name("verification.txt").write_text("different run")
    with pytest.raises(ValueError, match="transcript"):
        build.validate_verification(result, [source])


# ---- #2213: ONE comparison contract for the gate and verify_uart_bridge.analyze ----
# The gate read 11 of the 15 zero-error counters the bench counts and none of
# #300's completeness keys, so a UART proof with X-corrupted writes, missing
# ACKs or an incomplete I2S capture built a bitstream -- and because bool is an
# int, a JSON true in a counter's place passed too.
UART_PROOF = build.ROOT / "fpga/reports/arty/r2-clean/verification.json"
PASSING_RECORDS = [p for p in sorted((build.ROOT / "fpga/reports/arty").glob("*/verification.json"))
                   if json.loads(p.read_text())["state"] == "PASS"]


def _bound(tmp_path, record):
    """`record` bound to a tmp source and transcript, so the gate reads the
    comparison and not a hash of the tree it was recorded on."""
    source = tmp_path / "core.v"
    source.write_text("module core; endmodule")
    path = tmp_path / "verification.json"
    path.with_name("verification.txt").write_text("numerical pass")
    record = {**record, "configuration": build.CONFIG,
              "source_sha256": {str(source): build.sha(source)},
              "transcript_sha256": build.sha(path.with_name("verification.txt"))}
    return path, source, record


def _gate(tmp_path, record, **mutation):
    path, source, record = _bound(tmp_path, record)
    path.write_text(json.dumps({**record, "comparison": {**record["comparison"], **mutation}}))
    return build.validate_verification(path, [source])


def test_the_shipped_r2_uart_proof_passes_and_names_its_own_contract(tmp_path):
    record = json.loads(UART_PROOF.read_text())
    assert record["scenario"] == "phrase" and "periods_required" in record["comparison"]
    assert _gate(tmp_path, record)["periods"] == record["comparison"]["periods"]
    assert build.comparison_problems(record["comparison"]) == []


@pytest.mark.parametrize("mutation", [
    {"x_bad": 5}, {"collisions": 3}, {"ack_missing": 10}, {"status_bad": 2},
    {"i2s_incomplete": True},
    {"periods": 100},                                           # periods_required stays
    {"periods": True, "writes_seen": True, "writes_sent": 1},   # bool is an int
    {"wire_mismatch": False}, {"worst_strobe_cycle": True},
])
def test_the_gate_rejects_every_uart_defect_the_bench_counts(tmp_path, mutation):
    with pytest.raises(ValueError, match="numerical comparison") as e:
        _gate(tmp_path, json.loads(UART_PROOF.read_text()), **mutation)
    assert next(iter(mutation)) in str(e.value)


@pytest.mark.parametrize("record_edit", [
    # the scenario stripped at both levels, a UART counter left non-zero
    lambda r: {**r, "scenario": None, "comparison": {**r["comparison"], "scenario": None, "x_bad": 5}},
    # the scenario kept, three of the four counters dropped
    lambda r: {**r, "comparison": {k: v for k, v in r["comparison"].items()
                                   if k not in ("x_bad", "ack_missing", "status_bad")}},
    # half of #300: one completeness key without the other
    lambda r: {**r, "comparison": {k: v for k, v in r["comparison"].items() if k != "periods_required"}},
    lambda r: {**r, "comparison": {k: v for k, v in r["comparison"].items() if k != "i2s_incomplete"}},
])
def test_the_gate_cannot_be_talked_out_of_the_uart_contract(tmp_path, record_edit):
    with pytest.raises(ValueError, match="numerical comparison"):
        _gate(tmp_path, record_edit(json.loads(UART_PROOF.read_text())))


@pytest.mark.parametrize("path", PASSING_RECORDS, ids=lambda p: p.parent.name)
def test_every_committed_passing_record_meets_the_shared_contract(path):
    """The SPI-only R0 records (no scenario, no bridge counters), the pre-#300
    UART proofs (counters, no completeness keys) and r2-clean (both) all pass
    the one contract -- none of them is re-judged by a key it never had."""
    record = json.loads(path.read_text())
    assert build.comparison_problems(record["comparison"],
                                     require_uart=bool(record.get("scenario"))) == []


def test_the_contract_demands_uart_counters_only_when_asked_or_present():
    record = json.loads(UART_PROOF.read_text())
    spi_only = {k: v for k, v in record["comparison"].items()
                if k not in ("x_bad", "collisions", "ack_missing", "status_bad", "scenario",
                             "i2s_incomplete", "periods_required")}
    assert build.comparison_problems(spi_only) == []
    assert build.comparison_problems(spi_only, require_uart=True)      # the bench's own verdict
    assert {p.split(" is ")[0] for p in build.comparison_problems(spi_only, require_uart=True)} \
        == {"x_bad", "collisions", "ack_missing", "status_bad"}
    assert "x_bad" in build.comparison_problems({**spi_only, "x_bad": 5})[0]   # no scenario needed
    for field, value in (("wire_mismatch", False), ("periods", True), ("writes_seen", True),
                         ("worst_strobe_cycle", True), ("periods", 20.0)):
        problems = build.comparison_problems({**spi_only, field: value})
        assert problems[0].startswith(f"{field} is {value!r}"), (field, problems)


def test_clock_parameters_have_exact_nominal_sample_rate():
    from fractions import Fraction
    # Independently calculate the MMCM clock from parameters in the RTL.
    import re
    text = (build.ROOT / "fpga/rtl/arty_a7_top.v").read_text()
    values = {name: Fraction(re.search(r"\." + name + r"\(([0-9.]+)\)", text)[1])
              for name in ("CLKFBOUT_MULT_F", "DIVCLK_DIVIDE", "CLKOUT0_DIVIDE_F")}
    vco = 100 * values["CLKFBOUT_MULT_F"] / values["DIVCLK_DIVIDE"]
    assert 600 <= vco <= 1200
    assert vco / values["CLKOUT0_DIVIDE_F"] * 1000000 / 256 == 48000


def test_control_rejects_refusal_and_unrelated_failure():
    from verify_arty_controls import caught
    assert not caught({"state": "REFUSED", "exit_code": 2}, "ARTY_MOSI_ZERO")
    assert not caught({"state": "FAIL", "exit_code": 1, "comparison": {}}, "ARTY_MOSI_ZERO")
    assert not caught({"state": "FAIL", "exit_code": 1, "comparison": {
        "periods": 100, "wire_mismatch": 100, "core_bad": 100}}, "ARTY_SDATA_ZERO")


def test_tcl_paths_cannot_execute_substitutions():
    import shutil
    import subprocess
    if not shutil.which("tclsh"):
        pytest.skip("Tcl interpreter unavailable")
    value = "/tmp/spaces [error bad] $env(HOME)"
    result = subprocess.run(["tclsh"], input="puts " + build.tcl_word(value),
                            text=True, capture_output=True, check=True)
    assert result.stdout.strip() == value
    with pytest.raises(ValueError):
        build.tcl_word("/tmp/}; error bad")


def test_real_reset_reasserts_and_waits_for_clock_lock(tmp_path):
    import shutil
    import subprocess
    if not shutil.which("iverilog"):
        pytest.skip("iverilog unavailable")
    bench = tmp_path / "reset.v"
    bench.write_text('''`timescale 1ns/1ps
module synth_top #(parameter WITH_UART = 0, parameter UART_BAUD = 115200,
                   parameter UART_EVQ_DEPTH = 64, parameter UART_WRQ_DEPTH = 8)
                  (input clk, rst_n_pad, sck, mosi, cs_n, uart_rxd,
                   output miso, uart_txd, bclk, lrclk, sdata);
assign {miso,uart_txd,bclk,lrclk,sdata} = 5'b00001;
endmodule
module reset_test;
reg clk=0, button=1;
always #5 clk=~clk;
arty_a7_top #(.SIM_NO_MMCM(1), .POR_BITS(3)) dut (
 .clk_100mhz(clk), .btn_reset(button), .spi_sck(1'b0),
 .spi_mosi(1'b0), .spi_cs_n(1'b1));
initial begin
 #22; if (dut.core_rst_n !== 0) $fatal(1,"reset initially asserted");
 button=0;
 #10; if (dut.core_rst_n !== 0) $fatal(1,"released too early");
 #140; if (dut.core_rst_n !== 1) $fatal(1,"did not release");
 button=1;
 #1; if (dut.core_rst_n !== 0) $fatal(1,"button did not reset");
 button=0;
 force dut.clock_locked=0;
 #150; if (dut.core_rst_n !== 0) $fatal(1,"released without lock");
 release dut.clock_locked;
 #150; if (dut.core_rst_n !== 1) $fatal(1,"did not recover lock");
 $display("RESET PASS"); $finish;
end
endmodule
''')
    executable = tmp_path / "reset.vvp"
    subprocess.run(["iverilog", "-g2012", "-s", "reset_test", "-o", str(executable),
                    str(bench), str(build.ROOT / "fpga/rtl/arty_a7_top.v")], check=True)
    result = subprocess.run(["vvp", str(executable)], text=True, capture_output=True, check=True)
    assert "RESET PASS" in result.stdout


def test_prepared_build_resolves_the_actual_hdl_rom_filenames(tmp_path):
    import re
    import publish_arty as publish
    # this test prepares a build of the LIVE tree, so it consumes whichever
    # UART-bench run (fpga/verify_uart_bridge.py) covers that tree -- the one
    # publish_arty binds. Superseded runs stay where they are: reports/arty/
    # clean is the pre-uart SPI evidence, reports/arty/uart-clean the pre-drift
    # UART evidence the published baseline bitstream cites by hash.
    proof = publish.VERIFICATION_BY_WRAPPER["arty_a7_top"]
    assert build.main(["--prepare-only", "--out", str(tmp_path),
                       "--verification", str(proof)]) == 0
    voice = (build.ROOT / "rtl-sketch/voice_dp.v").read_text()
    filenames = re.findall(r'parameter \w+\s*=\s*"([^"]+\.hex)"', voice)
    assert len(filenames) == 5
    run_directory = tmp_path / "inputs/rtl-sketch"
    for name in filenames:
        expected = build.ROOT / "rtl-sketch" / name
        actual = run_directory / name
        assert actual.is_file(), f"Vivado cannot resolve {name} from its snapshot"
        assert actual.read_bytes() == expected.read_bytes()
