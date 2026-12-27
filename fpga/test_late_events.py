#!/usr/bin/env python3
"""fpga/test_late_events.py -- the late-event policy and the device model (#329).

The RTL half (iverilog, tb_uart_late.v) runs on the box through
`fpga/verify_late_events.py`; these are the parts that need no simulator."""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import json                                              # noqa: E402
import subprocess                                          # noqa: E402
from pathlib import Path                                    # noqa: E402

import pytest                                              # noqa: E402

import late_event_policy as pol                            # noqa: E402
import uart_host as uh                                      # noqa: E402
import verify_late_events as vle                           # noqa: E402


def test_policy_classification_at_the_window_edges():
    assert not pol.is_late(100, 101) and not pol.is_late(100, 100 + 32767)
    assert pol.is_late(100, 100) and pol.is_late(100, 100 + 32768) and pol.is_late(100, 99)
    assert not pol.is_late(65535, 0) and pol.is_late(0, 65535)          # across the wrap


def test_policy_late_is_next_frame_and_queue_order_holds():
    r = pol.expected([(100, 100), (100, 90), (100, 200), (101, 150)])
    assert [(o.verdict, o.executes) for o in r] == [
        ("late", 101), ("drop-order", None), ("ack", 200), ("drop-order", None)]
    # a late event behind a queued event due later is dropped (P3, #339)
    r = pol.expected([(100, 101), (100, 100)])
    assert [o.verdict for o in r] == ["ack", "drop-order"]


def test_policy_p3_judges_the_sent_due_against_the_tail():
    """#339: a late event whose sent due is before a draining tail's due is
    dropped (ERR 3), not re-dated behind the tail; one after it is accepted."""
    burst = [(10 + i, 100) for i in range(10)]                 # 10 due in frame 100
    r = pol.expected(burst + [(102, 95), (102, 101)])
    assert (r[10].verdict, r[10].error, r[10].executes) == ("drop-order", 3, None)
    assert (r[11].verdict, r[11].executes) == ("late", 105)


def test_policy_overflow_drops_and_recovers():
    ev = [(10 + i, 1000) for i in range(66)] + [(2000, 2005)]
    r = pol.expected(ev)
    assert [o.verdict for o in r[64:66]] == ["drop-full", "drop-full"]
    assert r[63].executes == 1031 and r[66].verdict == "ack" and r[66].executes == 2005


def test_the_repaired_model_meets_the_policy_on_every_scenario(tmp_path):
    assert vle.main(["--model-only", "--json", str(tmp_path / "v.json")]) == 0


@pytest.mark.parametrize("names", [[], ["boundry"]], ids=["empty", "unknown"])
def test_invalid_scenario_selection_preserves_previous_result(tmp_path, names):
    record = tmp_path / "v.json"
    cli = [sys.executable, str(vle.ROOT / "fpga/verify_late_events.py"),
           "--model-only", "--workdir", str(tmp_path), "--json", str(record), "--scenario"]
    subprocess.run([*cli, "boundary"], check=True)
    previous = record.read_bytes()
    result = subprocess.run([*cli, *names], capture_output=True, text=True)
    assert result.returncode == 2, (result.stdout, result.stderr)
    assert "--scenario" in result.stderr
    assert record.read_bytes() == previous


def test_the_model_as_shipped_before_329_is_caught(tmp_path):
    """The control: the exact pre-#329 model, from git, executes accepted
    events in the wrong frame (or a revolution late, beyond the run)."""
    have = subprocess.run(["git", "-C", str(vle.ROOT), "cat-file", "-e",
                           vle.PRE_329_MODEL_COMMIT + "^{commit}"], capture_output=True)
    if have.returncode:
        pytest.skip("the pre-#329 model commit is not in this clone (shallow checkout)")
    assert vle.main(["--model-only", "--control", "model-revolution",
                     "--json", str(tmp_path / "c.json")]) == 0


# -------------------------------- a simulation that never finishes (#1690) ----
class _NoSimulator:
    """subprocess.run replacement for the RTL half: git and iverilog answer, and
    the child named by `hangs` never finishes, which is TimeoutExpired with
    nothing captured; a child named by `fails` answers 128 (not installed, or
    an object git cannot find). Every call is recorded with its deadline."""

    def __init__(self, hangs, fails=lambda cmd: False):
        self.hangs, self.fails, self.calls = hangs, fails, []

    def __call__(self, cmd, **kwargs):
        self.calls.append((list(cmd), kwargs.get("timeout")))
        if self.hangs(cmd):
            raise subprocess.TimeoutExpired(cmd, kwargs.get("timeout"))
        if self.fails(cmd):
            return subprocess.CompletedProcess(cmd, 128, stdout="",
                                               stderr="fatal: not available")
        out = "deadbeef\n" if cmd[0] == "git" else ""
        return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")


def test_a_hung_vvp_is_refused_and_replaces_the_earlier_record(tmp_path, monkeypatch, capsys):
    """The vvp run has a 3600 s deadline. A simulation that failed was already
    NO VERDICT; one that hung left main() as a TimeoutExpired traceback, so the
    record on disk stayed the earlier run's. A hang measured no more than a
    failure did: NO VERDICT (REFUSED, exit 2) and the record replaced."""
    record = tmp_path / "v.json"
    assert vle.main(["--model-only", "--json", str(record)]) == 0
    assert json.loads(record.read_text())["verdict"] == "PASS"
    child = _NoSimulator(hangs=lambda cmd: cmd[0] == "vvp")
    monkeypatch.setattr(vle.subprocess, "run", child)
    assert vle.main(["--json", str(record), "--scenario", "boundary"]) == 2
    assert [deadline for cmd, deadline in child.calls if cmd[0] == "vvp"] == [3600]
    after = json.loads(record.read_text())
    assert after["verdict"] == "NO VERDICT"
    assert after["rtl"]["boundary"]["verdict"] == "NO VERDICT"
    why = after["rtl"]["boundary"]["why"]
    assert "vvp" in why and "3600" in why
    out = capsys.readouterr().out
    assert f"late-events RTL[boundary]: NO VERDICT -- {why}" in out
    assert out.rstrip().endswith("late-events: NO VERDICT")


def test_a_timeout_outside_the_vvp_call_is_not_refused(tmp_path, monkeypatch):
    """The handler sits on the vvp call, which is the row. A TimeoutExpired from
    anywhere else -- iverilog, which runs with no deadline -- must leave main()
    as it arrived, so the hang test is green because of that handler and not a
    wider catch."""
    child = _NoSimulator(hangs=lambda cmd: cmd[0] == "iverilog")
    monkeypatch.setattr(vle.subprocess, "run", child)
    with pytest.raises(subprocess.TimeoutExpired):
        vle.main(["--json", str(tmp_path / "v.json"), "--scenario", "boundary"])
    assert not (tmp_path / "v.json").exists()


# -------------------------------- a control that could not run has no verdict ----
@pytest.mark.parametrize("hangs, fails", [
    (lambda cmd: cmd[0] == "vvp", lambda cmd: False),        # the simulation hangs
    (lambda cmd: False, lambda cmd: cmd[0] == "iverilog"),   # no simulator, a compile error
], ids=["vvp-hangs", "iverilog-fails"])
def test_an_rtl_control_that_could_not_run_is_no_verdict_not_missed(
        tmp_path, monkeypatch, hangs, fails):
    """`--control rtl-frame-lag` summarises CAUGHT or MISSED. A control that
    did not run is neither: NO VERDICT, exit 2 -- the precedence
    tools/exit_contract.py declares and fpga/test_verifier_summary_exit.py
    pins for the sibling runners. MISSED (exit 1) reports a missed defect
    where the apparatus refused. The exit status is written as the integer."""
    child = _NoSimulator(hangs, fails)
    monkeypatch.setattr(vle.subprocess, "run", child)
    record = tmp_path / "v.json"
    rc = vle.main(["--control", "rtl-frame-lag", "--scenario", "boundary",
                   "--json", str(record), "--workdir", str(tmp_path / "w")])
    assert rc == 2
    after = json.loads(record.read_text())
    assert after["verdict"] == "NO VERDICT"
    assert after["rtl"]["boundary"]["verdict"] == "NO VERDICT"
    assert "control_wrong_execution_frames" not in after       # nothing was counted


def test_a_model_control_whose_bug_cannot_be_read_is_no_verdict(tmp_path, monkeypatch):
    """A shallow clone has HEAD but not PRE_329_MODEL_COMMIT: `git show` fails
    and the control has nothing to load. It did not miss the defect."""
    child = _NoSimulator(lambda cmd: False, lambda cmd: "show" in cmd)
    monkeypatch.setattr(vle.subprocess, "run", child)
    record = tmp_path / "v.json"
    rc = vle.main(["--model-only", "--control", "model-revolution", "--scenario", "boundary",
                   "--json", str(record)])
    assert rc == 2
    after = json.loads(record.read_text())
    assert after["verdict"] == "NO VERDICT"
    assert after["model"]["boundary"]["verdict"] == "NO VERDICT"
    assert "pre-#329 model" in after["model"]["boundary"]["why"]


# -------------------------------- nothing is left behind in the temp dir ----
def test_the_default_workdir_does_not_outlive_the_run(tmp_path, monkeypatch):
    monkeypatch.setattr(vle.tempfile, "tempdir", str(tmp_path))
    assert vle.main(["--model-only", "--json", str(tmp_path / "v.json")]) == 0
    assert list(tmp_path.glob("late-events-*")) == []


def test_the_pre_329_control_loads_its_model_without_a_scratch_dir(tmp_path, monkeypatch):
    have = subprocess.run(["git", "-C", str(vle.ROOT), "cat-file", "-e",
                           vle.PRE_329_MODEL_COMMIT + "^{commit}"], capture_output=True)
    if have.returncode:
        pytest.skip("the pre-#329 model commit is not in this clone (shallow checkout)")
    monkeypatch.setattr(vle.tempfile, "tempdir", str(tmp_path))
    record = tmp_path / "c.json"
    rc = vle.main(["--model-only", "--control", "model-revolution", "--scenario", "boundary",
                   "--json", str(record)])
    assert rc == 0
    assert json.loads(record.read_text())["verdict"] == "CAUGHT"
    assert list(tmp_path.glob("pre329-*")) == []


# -------------------------------- the bench log is this run's, and whole ----
class _Vvp:
    """subprocess.run replacement for a bench that compiles: vvp exits 0 with
    "done at cycle" and writes `rows` to the +log= file -- or nothing at all
    when rows is None, which is what a bench whose $fopen failed looks like."""

    def __init__(self, rows=None):
        self.rows, self.calls = rows, []

    def __call__(self, cmd, **kwargs):
        self.calls.append(list(cmd))
        if cmd[0] == "vvp" and self.rows is not None:
            log = next(a[len("+log="):] for a in cmd if a.startswith("+log="))
            Path(log).write_text("".join(" ".join(r) + "\n" for r in self.rows))
        out = "done at cycle 5\n" if cmd[0] == "vvp" else ""
        return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")


STALE = [["ACC", "2000", "0", "128"], ["T", "2001", "06"], ["T", "2002", "07"]]


@pytest.mark.parametrize("stale", [True, False], ids=["earlier-log-on-disk", "fresh-dir"])
def test_a_vvp_that_writes_no_log_is_refused(tmp_path, monkeypatch, stale):
    """A reused --workdir still holds the earlier run's log.txt. It is unlinked
    before vvp runs, and a vvp that finishes without writing one has measured
    nothing: REFUSED -- never the earlier run's rows, never a traceback."""
    d = tmp_path / "boundary"
    if stale:
        d.mkdir()
        (d / "log.txt").write_text("".join(" ".join(r) + "\n" for r in STALE))
    child = _Vvp()
    monkeypatch.setattr(vle.subprocess, "run", child)
    with pytest.raises(vle.Refused, match="log.txt"):
        vle._sim(d, ["S 2000 45"], 0, 100)
    assert [c[0] for c in child.calls] == ["iverilog", "vvp"]


def test_sim_returns_the_rows_this_vvp_wrote_not_the_earlier_ones(tmp_path, monkeypatch):
    """The guard above is satisfiable: a vvp that does write its log is read."""
    d = tmp_path / "boundary"
    d.mkdir()
    (d / "log.txt").write_text("".join(" ".join(r) + "\n" for r in STALE))
    now = [["ACC", "2000", "0", "128"], ["T", "2001", "a5"], ["END", "25000", "97"]]
    monkeypatch.setattr(vle.subprocess, "run", _Vvp(now))
    assert vle._sim(d, ["S 2000 45"], 0, 100) == now


@pytest.mark.parametrize("rows", [
    [["ACC", "x", "5", "128"]],       # an acceptance cycle the bench never settled
    [["W", "1", "5"]],                # a write row short of its data field
    [[]],                             # a blank line
], ids=["x-field", "short-row", "blank-line"])
def test_run_rtl_refuses_a_malformed_bench_row(tmp_path, monkeypatch, rows):
    """The bench log is apparatus output. A row that is not the integers the
    bench format says it is has measured nothing: REFUSED, not a traceback."""
    calib = [["ACC", "2010", "0", "128"]]
    monkeypatch.setattr(vle, "_sim", lambda d, lines, frame0, total, defines=():
                        calib if d.name == "calibrate" else rows)
    monkeypatch.setattr(vle, "_LAT", {})
    with pytest.raises(vle.Refused):
        vle.run_rtl("boundary", tmp_path)


@pytest.mark.parametrize("row", [[["ACC", "x"]], [["ACC"]]], ids=["x-field", "no-field"])
def test_calibrate_refuses_a_malformed_acceptance_row(monkeypatch, row):
    monkeypatch.setattr(vle, "_sim", lambda d, lines, frame0, total, defines=(): row)
    monkeypatch.setattr(vle, "_LAT", {})
    with pytest.raises(vle.Refused):
        vle._calibrate(Path("."))


# -------------------------------- the TX reply parser is uart_host's ----
def test_the_link_constants_are_uart_hosts_and_are_unchanged():
    """The wire timing is the device contract uart_host declares, not this
    file's copy of it. The integers are the ones the bench aimed packets with
    before the copy was removed: DIV 107 at 115200 baud, ten bits a byte."""
    assert (vle.CYC, vle.SR, vle.BAUD) == (256, 48_000, 115_200) == (
        uh.CYC_PER_FRAME, uh.SR, uh.DEFAULT_BAUD)
    assert uh.byte_cycles(vle.BAUD) == 1_070
    assert (vle.EVENT_CYCLES, vle.STATUS_CYCLES, vle.GAP) == (10_700, 2_140, 3_210)


def test_parse_replies_reads_every_packet_kind_through_uart_host():
    pkts = vle.parse_replies([0xA5, 0x06, 7, 0x1C, uh.ERR_DUE, 8, 0,
                              0x55, 0x12, 0x34, 5, 6, 3, 2, 1])
    assert all(isinstance(p, uh.DevicePacket) for p in pkts)
    assert [(p.kind, p.seq, p.code, p.info) for p in pkts[:3]] == [
        ("boot", -1, -1, -1), ("ack", 7, -1, -1), ("err", 8, uh.ERR_DUE, 0)]
    st = pkts[3]
    assert (st.kind, st.frame, st.evq, st.wrq, st.drops, st.errs, st.flags) == (
        "status", 0x1234, 5, 6, 3, 2, 1)
    assert vle.parse_replies([]) == []


def test_parse_replies_keeps_a_header_valued_payload_byte_in_its_packet():
    """0x06 as an ERR's code is ERR 6 (bad opcode), not an ACK header: the
    scanner takes a packet whole before it looks at the next byte."""
    pkts = vle.parse_replies([0x1C, uh.ERR_OPCODE, 1, 0, 0x06, 0x55])
    assert [(p.kind, p.code, p.seq, p.info) for p in pkts] == [
        ("err", uh.ERR_OPCODE, 1, 0), ("ack", -1, 0x55, -1)]


@pytest.mark.parametrize("bs", [
    [0xA5, 0x06],             # an ACK header without its seq byte
    [0x1C, 2, 0],             # ERR, three of its four bytes
    [0x55, 0, 1, 2],          # STATUS, four of its eight
    [0xA5, 0xFF, 0x06, 1],    # rule 8: a byte no packet owns, between two whole
                              # packets -- consumed == 4, so coverage alone is blind
    [300], [-1],              # not a byte
    ["06"],                   # not an integer
], ids=["ack-no-seq", "err-truncated", "status-truncated", "interior-garbage",
        "300", "negative", "string"])
def test_parse_replies_refuses_a_stream_that_is_not_whole_packets(bs):
    """TX bytes that are not exactly whole packets have measured nothing. The
    hand-copied parser raised IndexError on the first three and ValueError on
    the last; uh.scan_packets alone accepts the fourth."""
    with pytest.raises(vle.Refused):
        vle.parse_replies(bs)


def test_what_the_coverage_guard_cannot_see():
    """Rule 8, the adversary of the coverage guard, stated rather than fixed:
    a STATUS whose first byte was lost and whose payload reads [0x06, f, 0xA5
    x5] covers exactly, as an ACK and five BOOTs. The bench prints every TX
    byte (tb_uart_late.v, the T line has no condition), so a lost head is not
    a failure this log has had."""
    pkts = vle.parse_replies([0x06, 0x34, 0xA5, 0xA5, 0xA5, 0xA5, 0xA5])
    assert [p.kind for p in pkts] == ["ack"] + ["boot"] * 5
