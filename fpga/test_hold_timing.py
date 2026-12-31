#!/usr/bin/env python3
"""fpga/test_hold_timing.py -- the held-note hold, asserted on the DEVICE (#306).

The acceptance assertion is the device's: gate-on to gate-off, read from the
scripted device's executed-write log by register identity on its unwrapped
timeline (fpga/hold_timing.py), through the shipped CLI
(`uart_host.main(..., bridge_factory=Harness.factory)`). Never the planner's
numbers, never the host's own timing record.
"""
import json
import os
import sys
from pathlib import Path

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import hold_timing as ht                          # noqa: E402
import uart_host as uh
import verify_rolling_playback as vrp                            # noqa: E402


# ---- the acceptance assertion: start red on the historical host --------------
@pytest.mark.parametrize("key", sorted(ht.HELD_COMMANDS))
def test_the_cli_delivers_the_requested_hold_on_the_device(key):
    """Requested 1920 frames; the device must hold 1920 within the host's
    own per-run bound, and that bound within the declared maximum. On the
    tree before #306 this FAILED on all three pinned commands: the device
    held 3155 frames (error +1235) and the host claimed no bound."""
    m = ht.run_condition(dict(key=key))
    assert m["verdict"] == ht.PASS, (m["reason"], m.get("host_record"))


# ---- conditions NOT used to select the approach -------------------------------
@pytest.mark.parametrize("cond", ht.untouched(),
                         ids=lambda c: "-".join(f"{k}={v}" for k, v in c.items()))
def test_untouched_conditions(cond):
    """Delays both ways and asymmetric, counter wraps during the upload and
    inside the hold, the shortest supported hold, a long hold, holds that must
    be REFUSED, and a supported hold a slow link cannot meet (refused by the
    device's own late ERR, note released)."""
    m = ht.run_condition(cond)
    assert m["ok"], (m["verdict"], m["expected"], m["reason"])


def test_a_refused_deadline_still_releases_the_note():
    """The device log, not the exit code: after a missed-deadline refusal the
    gate-off EXECUTED -- a refusal that leaves a note sounding is a FAIL."""
    hmin = uh.hold_min_frames()
    m = ht.measure(ht.HELD_COMMANDS["held-default"], hold_frames=hmin,
                   reply_delay_s=0.004, tx_delay_s=0.004)
    assert m["rc"] == 2 and "deadline was missed" in m["stderr_tail"], m["stderr_tail"]
    assert m["device"]["off"] is not None


# ---- the controls: each must fail THE HOLD assertion --------------------------
@pytest.mark.parametrize("name", sorted(ht.CONTROLS))
def test_controls_fail_the_hold_assertion_for_their_reason(name):
    r = ht.run_control(name)
    assert r["caught"] is True, r
    assert r["matrix"]["hold"] == "MOVED", r["matrix"]


def test_the_historical_control_reproduces_the_recorded_baseline():
    """HOLD_ACK_DRAIN is the pre-#306 path verbatim: it must reproduce the
    recorded numbers (fpga/reports/hold-timing-306-baseline.json), or the
    control is not the bug it claims to be."""
    m = ht.run_condition(dict(key="held-default"), inject="HOLD_ACK_DRAIN")
    assert (m["planned_hold"], m["actual_hold"], m["hold_error"]) == (3121, 3155, 1235)


def test_the_forged_log_is_invisible_to_everything_but_the_device():
    """The deceptive-log control: the host's record and plan claim 1920 while
    the device applies 2520. Every host-side property is BLIND; only the
    device-read hold moves -- which is why the assertion reads the device."""
    r = ht.run_control("HOLD_FORGED_LOG")
    assert r["host_record_hold"] == 1920 and r["device_hold"] == 2520
    assert [k for k, v in r["matrix"].items() if v == "MOVED"] == ["hold"]


def test_a_mutant_that_does_not_move_the_device_is_no_verdict(monkeypatch):
    """Condition 2: a control whose mutant never activates (here: a name the
    host does not know) must not read as caught."""
    monkeypatch.setitem(ht.CONTROLS, "NOT_A_REAL_BUG", "held-default")
    r = ht.run_control("NOT_A_REAL_BUG")
    assert r["caught"] is not True, r


def test_a_crash_is_no_verdict_not_a_fail(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("apparatus broke")
    monkeypatch.setattr(uh, "gate_bracket", boom)
    m = ht.run_condition(dict(key="held-default"))
    assert m["verdict"] == ht.NO_VERDICT, m["reason"]


# ---- the durable record -------------------------------------------------------
def test_the_report_names_the_tree_it_ran_on(tmp_path):
    """`hold_timing.py report` is the command behind
    fpga/reports/hold-timing-306-after.json: selection, untouched conditions
    and controls in one file, with HEAD and every path that differs from it.
    A record made on a dirty tree describes that tree, so the dirty paths are
    part of the record, not a reason to skip it."""
    import json
    import subprocess
    out = tmp_path / "after.json"
    assert ht.report(out) == 0
    rec = json.loads(out.read_text())
    git = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ht.ROOT,
                         capture_output=True, text=True, check=True).stdout.strip()
    assert rec["tree"] == git
    status = subprocess.run(["git", "status", "--porcelain"], cwd=ht.ROOT,
                            capture_output=True, text=True, check=True).stdout
    assert rec["dirty_paths"] == status.strip().splitlines()
    assert [m["ok"] for m in rec["selection"] + rec["untouched"]] == [True] * (
        len(ht.SELECTION) + len(ht.untouched()))
    assert all(r["caught"] for r in rec["controls"])
    assert "_harness" not in out.read_text()


# ---- the bracket: the derivation, and the inputs that defeat its guards -------
def test_gate_bracket_contains_the_gate_on_a_gapless_wire():
    """Known answer, independent of the host: Q accepted at t_p, the gate's 8
    bytes and the second Q's 2 bytes behind it at the nominal byte time."""
    b = uh.BITS_PER_BYTE * uh.SR / uh.DEFAULT_BAUD
    for k in range(40):
        t_p = 1000 + k / 40                      # every phase within a frame
        t_g, t_q = t_p + 8 * b, t_p + 10 * b
        pre, post = int(t_p) + 1, int(t_q) + 1   # the frame REGISTER: audio + 1
        br = uh.gate_bracket(pre, post)
        g = int(t_g) + 1                         # live write: accept + 1
        assert br["apply_lo"] <= g <= br["apply_hi"], (k, br, g)
        assert abs(g - br["estimate"]) <= br["bound"] <= uh.HOLD_BOUND_MAX_FRAMES


def test_gate_bracket_widens_with_a_stall_and_never_excludes_the_gate():
    """A stall between the gate and the second query only moves t_q later:
    the bracket widens, still contains the gate, and past the declared
    maximum the host must refuse (checked through the CLI below)."""
    b = uh.BITS_PER_BYTE * uh.SR / uh.DEFAULT_BAUD
    t_p = 500.3
    t_g = t_p + 8 * b
    g = int(t_g) + 1
    for stall in (0, 3, 10, 40):
        t_q = t_g + 2 * b + stall
        br = uh.gate_bracket(int(t_p) + 1, int(t_q) + 1)
        assert br["apply_lo"] <= g <= br["apply_hi"]
    assert uh.gate_bracket(int(t_p) + 1, int(t_g + 2 * b + 40) + 1)["bound"] \
        > uh.HOLD_BOUND_MAX_FRAMES


@pytest.mark.parametrize("pre,post,why", [
    (1000, 1000, "did not advance"),        # a frozen counter: the defeating input
    (1000, 1020, "did not advance"),        # faster than the wire can carry 10 bytes
    (1000, 1000 - 5, "runs backwards"),     # a counter that stepped back
])
def test_gate_bracket_refuses_what_the_protocol_cannot_produce(pre, post, why):
    with pytest.raises(uh.Refused, match=why):
        uh.gate_bracket(pre, post)


def test_gate_bracket_is_wrap_safe():
    a = uh.gate_bracket(65530, (65530 + 42) & 0xFFFF)
    b = uh.gate_bracket(100, 142)
    assert a["bound"] == b["bound"]
    assert a["estimate"] - 65530 == b["estimate"] - 100


def test_a_stalled_burst_is_refused_and_the_note_released():
    """Through the CLI: the burst is split after the first STATUS query and
    the rest of the bytes reach the device's RX 1 ms after the first part has
    finished (a USB split). The bracket widens past the declared maximum; the
    host must REFUSE the hold and release the note, never report it."""
    q = uh.pkt_status()
    gate = uh.pkt_write(0, 0, 0x20, 0)

    def stall(h):
        ser, orig = h.ser, h.ser.write

        def write(data):
            i = data.find(q + gate)                 # the bracket's first query
            if i >= 0:
                head = data[:i + len(q)]
                orig(head)
                done = ser.clock.t + len(head) * ser.sim._byte_time
                ser._in_flight.append((done + 0.001, data[i + len(q):]))
                return len(data)
            return orig(data)
        ser.write = write
    m = ht.measure(ht.HELD_COMMANDS["held-default"], harness_hook=stall)
    v, why = ht.hold_verdict(m, expect_refusal=True)
    assert m["rc"] == 2 and "wider than the declared" in m["stderr_tail"], m["stderr_tail"]
    assert v == ht.REFUSED and m["device"]["off"] is not None, why


# ---- the declared domain's upper edge, and #458's probe inside it -------------
@pytest.mark.parametrize("hold, runs", [(uh.HOLD_MAX_FRAMES, True),
                                        (uh.HOLD_MAX_FRAMES + 1, False)])
def test_the_domains_upper_edge(hold, runs):
    """HOLD_MAX_FRAMES is declared, not estimated: the hold at exactly that
    many frames is delivered, one frame more REFUSES before a byte leaves."""
    m = ht.measure(ht.HELD_COMMANDS["held-default"], hold_frames=hold)
    if runs:
        v, why = ht.hold_verdict(m)
        assert v == ht.PASS and m["actual_hold"] == hold, (why, m.get("host_record"))
    else:
        v, why = ht.hold_verdict(m, expect_refusal=True)
        assert v == ht.REFUSED and "exceeds" in m["stderr_tail"], why
        assert m["_harness"].sim.writes == [], "a refused hold left a write on the device"


@pytest.mark.parametrize("rtt_ms", [0, 1, 5, 20, 50, 100])
def test_the_wrap_guard_probe_never_narrows_the_declared_domain(rtt_ms):
    """#458's probe runs before the domain's upper bound so an unreachable
    hold is refused in the guard's own words. It must then refuse NOTHING the
    domain admits -- a hold at HOLD_MAX_FRAMES passes the probe at every
    anchor and round trip -- and must still refuse the historical 48000. Its
    defeating input, stated: a probe lead wider than the 2048-frame margin
    HOLD_MAX_FRAMES keeps below WRAP_HALF."""
    for anchor in range(0, 1 << 16, 4093):
        for hold in (uh.hold_min_frames(), 24_000, uh.HOLD_MAX_FRAMES):
            uh.Bridge._refuse_unreachable_hold(
                hold, rtt_frames=round(rtt_ms * uh.SR / 1000), lead=uh.MIN_LEAD_FRAMES + 1,
                baud=uh.DEFAULT_BAUD, anchor_frame=anchor)
        with pytest.raises(uh.Refused, match="use a shorter hold"):
            uh.Bridge._refuse_unreachable_hold(
                48_000, rtt_frames=round(rtt_ms * uh.SR / 1000), lead=uh.MIN_LEAD_FRAMES + 1,
                baud=uh.DEFAULT_BAUD, anchor_frame=anchor)


def test_an_unreachable_hold_is_refused_in_the_guards_words_before_any_write():
    """Through the CLI (#1075's bringup contract): the 48000-frame hold is
    REFUSED with the wrap guard's reason and the operator's instruction, and
    the device's log holds no write at all."""
    m = ht.measure(ht.HELD_COMMANDS["held-default"], hold_frames=48_000)
    assert m["rc"] == 2, (m["rc"], m["stderr_tail"])
    assert "inside the wrap guard" in m["stderr_tail"], m["stderr_tail"]
    assert "use a shorter hold" in m["stderr_tail"], m["stderr_tail"]
    assert m["_harness"].sim.writes == []


# ---- the rolling verifier now enforces the hold it reports --------------------
def test_the_rolling_verifier_enforces_the_requested_hold():
    """verify_rolling_playback's held branch used to record a number it called
    `hold_frames_observed` -- the gate-off's distance from the host-chosen
    performance origin -- and assert nothing about the hold. It now checks
    the device's gate-on -> gate-off against the request; the historical host
    path must turn it red for that reason."""
    import verify_rolling_playback as vrp
    clean = vrp.check(vrp.run_cli("bar808", note=45))
    assert clean["ok"] and clean["hold_delivered"] is not None, clean["reasons"]
    assert abs(clean["hold_delivered"] - 1920) <= clean["hold_bound"]
    bad = vrp.check(vrp.run_cli("bar808", note=45, inject="HOLD_ACK_DRAIN"))
    assert any(r.startswith("held note: the device held") for r in bad["reasons"]), \
        bad["reasons"]


# ---- the RTL replay tooling (the replay itself runs on the build box) ---------
def test_the_held_rtl_capture_replays_the_hosts_actual_bytes(tmp_path):
    """No RTL here: the capture must be exactly the host's transmit log, carry
    the bracket's two STATUS queries, parse in the bench's own reader, and --
    on the bench's wire model, not the sim's -- put the gate-off at the
    requested hold from the gate's predicted apply frame, within the bound."""
    import verify_uart_bridge as vub
    m = ht.measure(ht.HELD_COMMANDS["held-default"])
    cap = ht.write_held_rtl_capture(m["_harness"], tmp_path / "held-default")
    sent = b"".join(d for _t, d in m["_harness"].ser.tx_log)
    lines = (tmp_path / "held-default.cmds").read_text().splitlines()
    replayed = b"".join(bytes.fromhex("".join(ln.split()[2:])) for ln in lines)
    assert replayed == sent
    assert cap["writes"] == 35 and cap["events"] == 1 and cap["status"] >= 3
    items, rows, _origin, _baud = vub.rows_from_capture(str(tmp_path / "held-default"))
    on = next(r for r in rows[0] if r.kind == "write"
              and uh.decode_reg_frame(r.packet[1:7])[2] == 0x20)
    off = next(r for r in rows[0] if r.kind == "event")
    assert abs((off.due - on.apply_frame) - 1920) <= m["host_record"]["hold_bound_frames"] + 1


@pytest.mark.parametrize("rows,verdict", [
    ([["100", "0", "0", "32", "0"], ["2020", "0", "0", "33", "0"]], ht.PASS),
    ([["100", "0", "0", "32", "0"], ["2030", "0", "0", "33", "0"]], ht.FAIL),
    # the defeating inputs of a "first gate-off minus first gate-on" reader:
    ([["100", "0", "0", "32", "0"], ["2020", "0", "0", "33", "0"],
      ["2500", "0", "0", "33", "0"]], ht.REFUSED),           # two gate-offs
    ([["100", "0", "1", "32", "0"], ["2020", "0", "0", "33", "0"]], ht.REFUSED),  # drum page
    ([["100", "0", "0", "32", "0"], ["x", "0", "0", "33", "0"]], ht.REFUSED),     # X
])
def test_rtl_hold_verdict_reads_gates_by_identity(rows, verdict):
    assert ht.rtl_hold_verdict(rows, 1920, 2)["verdict"] == verdict


# ---- review at 6798e5be: exits, wrapped deadlines and resets ------------------
_REVOLUTION_S = 65536 / uh.SR


def _released(m) -> bool:
    d = m["device"]
    return d is not None and d["off"] is not None


def _is_event(data: bytes) -> bool:
    return len(data) == 10 and data[0] == uh.pkt_event(0, 0, 0, 0, 0)[0]


def test_an_ack_one_revolution_late_is_not_certified():
    """Every reply one counter revolution late: the 16-bit due reads as ahead
    again, the device ACKs, and only the host clock can tell."""
    m = ht.measure(ht.HELD_COMMANDS["held-default"], reply_delay_s=_REVOLUTION_S)
    assert m["rc"] == 2 and "next revolution" in m["stderr_tail"], m["stderr_tail"]
    assert m["host_timeline"] and _released(m), m.get("ambiguous")


def test_a_one_revolution_pause_at_the_gate_off_send_is_not_certified():
    def stall(h):
        orig = h.ser.write

        def write(data):
            if _is_event(data):
                h.ser.clock.sleep(_REVOLUTION_S)
            return orig(data)
        h.ser.write = write
    m = ht.measure(ht.HELD_COMMANDS["held-default"], harness_hook=stall)
    assert m["rc"] == 2 and "next revolution" in m["stderr_tail"], m["stderr_tail"]
    assert _released(m), m.get("ambiguous")


def test_a_refusal_inside_the_phrase_roller_releases_the_note():
    m = ht.measure(["run", "--note", "45", "--fixture", "demo"],
                   hold_frames=uh.hold_min_frames())
    assert m["rc"] == 2, (m["rc"], m["stderr_tail"])
    assert _released(m), m.get("ambiguous")


def test_a_gate_off_dropped_as_out_of_order_releases_the_note():
    def queued(h):
        orig, done = h.ser.write, []

        def write(data):
            # behind the anchor STATUS, so the queue precondition cannot see it
            if not done and len(data) > 10:
                done.append(True)
                orig(uh.pkt_event(20_000, 0, 1, 0, 0))
            return orig(data)
        h.ser.write = write
    m = ht.measure(ht.HELD_COMMANDS["held-default"], harness_hook=queued)
    assert m["rc"] == 2 and "ERR" in m["stderr_tail"], m["stderr_tail"]
    assert _released(m), m.get("ambiguous")


def test_a_reset_after_the_gate_off_ack_is_not_a_success(tmp_path):
    seen = {"event": False, "reset": False}

    def reset_after_ack(h):
        orig = h.ser.write

        def write(data):
            if seen["event"] and not seen["reset"] and data == uh.pkt_status():
                seen["reset"] = True
                h.ser.reset()
            seen["event"] = seen["event"] or _is_event(data)
            return orig(data)
        h.ser.write = write
    m = ht.measure(ht.HELD_COMMANDS["held-default"], harness_hook=reset_after_ack,
                   workdir=tmp_path)
    assert seen["reset"] and m["rc"] == 1, (m["rc"], m["stderr_tail"])
    assert m["host_record"]["verdict"] == "REFUSED", m["host_record"]
    assert "reset" in m["host_record"]["reason"]
    off = ht._gate_addrs()[1]
    assert [w for w in m["_harness"].sim.writes if w[2] == ht.SEC_VOICE and w[3] == off], \
        "no gate-off was executed after the reset"


@pytest.mark.parametrize("due", [1800, 20_000])
def test_a_queued_event_refuses_the_held_note_before_its_gate(due):
    """A previous note's queued off would cut this hold short (and exit 0)."""
    def queued(h):
        h.ser.write(uh.pkt_event(due, 0, 0, ht._gate_addrs()[1], 0))
    m = ht.measure(ht.HELD_COMMANDS["held-default"], harness_hook=queued)
    assert m["rc"] == 2 and "scheduled event" in m["stderr_tail"], m["stderr_tail"]
    on = ht._gate_addrs()[0]
    assert not [w for w in m["_harness"].sim.writes
                if w[2] == ht.SEC_VOICE and w[3] == on]


def test_a_revolution_before_the_rollers_anchor_is_not_certified():
    """The first STATUS written alone after the live burst is the roller's."""
    def stall(h):
        orig, seen = h.ser.write, {"burst": False, "done": False}

        def write(data):
            if seen["burst"] and not seen["done"] and data == uh.pkt_status():
                seen["done"] = True
                h.ser.clock.sleep(_REVOLUTION_S)
            seen["burst"] = seen["burst"] or len(data) > 10
            return orig(data)
        h.ser.write = write
    m = ht.measure(["run", "--note", "45", "--fixture", "demo"], harness_hook=stall)
    assert m["rc"] == 2 and "next revolution" in m["stderr_tail"], m["stderr_tail"]


def test_a_refused_retry_does_not_leave_the_earlier_takes_record(tmp_path):
    first = ht.measure(ht.HELD_COMMANDS["held-default"], workdir=tmp_path)
    assert first["rc"] == 0 and first["host_record"]["verdict"] == "WITHIN_BOUND"

    def stall(h):
        orig = h.ser.write

        def write(data):
            if _is_event(data):
                h.ser.clock.sleep(0.05)
            return orig(data)
        h.ser.write = write
    again = ht.measure(ht.HELD_COMMANDS["held-default"], workdir=tmp_path,
                       harness_hook=stall)
    assert again["rc"] == 2, (again["rc"], again["stderr_tail"])
    assert again["host_record"]["verdict"] == "REFUSED", again["host_record"]
    assert (tmp_path / "hold.cmds").read_text() == ""


def test_a_widened_record_does_not_widen_the_rolling_verifiers_tolerance():
    run = vrp.run_cli("bar808", note=45, inject="HOLD_ACK_DRAIN")
    run["h"].bridge.hold_timing = {"hold_bound_frames": 65535}
    assert not vrp.check(run)["ok"]


# ---- #306: the order, queue and release verdicts of the RTL replay ------------
def _sent_and_executed():
    on, off = ht._gate_addrs()
    sent = [(0, 0, 5, 7), (0, 0, on, 1), (0, 0, off, 0)]
    rows = [{"kind": k, "expect": dict(zip(("flag", "sec", "addr", "data"), w))}
            for k, w in zip(("write", "write", "event"), sent)]
    rows.insert(1, {"kind": "status", "expect": None})
    wrs = [[str(100 + i), *map(str, w), "0"] for i, w in enumerate(sent)]
    return rows, wrs


def test_rtl_order_verdict_catches_a_reordered_or_lost_write():
    rows, wrs = _sent_and_executed()
    assert ht.rtl_order_verdict(rows, wrs)["verdict"] == ht.PASS
    assert ht.rtl_order_verdict(rows, [wrs[1], wrs[0], wrs[2]])["verdict"] == ht.FAIL
    assert ht.rtl_order_verdict(rows, wrs[:2])["verdict"] == ht.FAIL
    assert ht.rtl_order_verdict(rows, wrs + [wrs[-1]])["verdict"] == ht.FAIL
    assert ht.rtl_order_verdict(rows, [["x"] * 6])["verdict"] == ht.REFUSED


def test_rtl_queue_verdict_refuses_a_missing_counter():
    clean = dict.fromkeys(ht.QUEUE_COUNTERS + ht.STATUS_COUNTS, 0)
    clean.update(status_expected=2, status_seen=2)
    assert ht.rtl_queue_verdict(clean)["verdict"] == ht.PASS
    for k in ht.QUEUE_COUNTERS:
        assert ht.rtl_queue_verdict({**clean, k: 1})["verdict"] == ht.FAIL, k
        partial = {j: v for j, v in clean.items() if j != k}
        assert ht.rtl_queue_verdict(partial)["verdict"] == ht.REFUSED, k
    assert ht.rtl_queue_verdict({**clean, "status_expected": 0,
                                 "status_seen": 0})["verdict"] == ht.REFUSED
    assert ht.rtl_queue_verdict({**clean, "status_seen": 0})["verdict"] == ht.FAIL


def test_rtl_release_identity_reads_the_executed_gate_off():
    _, wrs = _sent_and_executed()
    assert ht.rtl_release_identity(wrs)["verdict"] == ht.PASS
    wrong = wrs[:2] + [[*wrs[2][:4], "1", "0"]]
    assert ht.rtl_release_identity(wrong)["verdict"] == ht.FAIL
    assert ht.rtl_release_identity(wrs[:2])["verdict"] == ht.FAIL


@pytest.mark.parametrize("defect", ["missing", "extra", "reordered", "drops",
                                    "errors", "flags", "overflow", "duplicate-ack",
                                    "extra-ack", "wire-mismatch", "partial-i2s",
                                    "anchor-queued", "second-boot"])
def test_held_queue_checks_uart_tx_and_link_budget(tmp_path, monkeypatch, defect):
    """Use serialized TX replies and the real replay verdict, as on the bench."""
    import r0_reference as rr
    import verify_uart_bridge as vub

    on, off = ht._gate_addrs()
    items = [("status",), ("write", 0, 0, on, 1), ("status",), ("wait", 50),
             ("write", 0, 0, off, 0), ("status",)]
    rows = uh.plan(items, start_frame=14)
    writes = [(r.apply_frame, *items[r.index][1:]) for r in rows if r.kind == "write"]
    requested = writes[-1][0] - writes[0][0]
    statuses = [
        [uh.RSP_STATUS, frame >> 8, frame & 255, 0, 0, 0, 0, 0]
        for frame in (r.accept_frame + 1 for r in rows if r.kind == "status")
    ]
    run = {"planned": [rows], "reset_frames": [], "bodies": [items],
           "scenario": "replay", "inject": None, "model_tail": 2}
    run["files"] = {n: tmp_path / n for n in ("wrs", "txd", "i2s", "samp")}
    run["files"]["wrs"].write_text("".join(f"{' '.join(map(str, w))} 0\n" for w in writes))
    run["files"]["i2s"].write_text("".join(
        f"{n} 0 0 32 32\n" for n in range(writes[-1][0] + 2)))
    run["files"]["samp"].write_text("")

    host_record = {"hold_bound_frames": 2}
    monkeypatch.setattr(ht, "measure", lambda _: {"_harness": None, "host_record": host_record,
                                                "requested_hold": requested})
    monkeypatch.setattr(ht, "hold_verdict", lambda _: (ht.PASS, "scripted capture"))

    def capture(_, prefix):
        vub.build_cmd_file([rows], [], Path(f"{prefix}.cmds"))
        plan = [{"kind": "write", "expect": dict(zip(("flag", "sec", "addr", "data"), w[1:]))}
                for w in writes]
        Path(f"{prefix}.plan.json").write_text(json.dumps({"rows": plan}))
        return {}

    def replay(prefix, *_args, **_kwargs):
        return {**run, "identity": {"stimulus": rr.sha256_file(f"{prefix}.cmds")}}

    monkeypatch.setattr(ht, "write_held_rtl_capture", capture)
    monkeypatch.setattr(vub, "simulate_replay", replay)
    monkeypatch.setattr(rr, "identity_problems", lambda *_: [])

    def report(overflow, tx_bytes):
        return ["SEG 0 origin_tcc 0 periods 0 strobes 0",
                "writes drained 2, spi+uart slot collisions 0",
                f"sample strobed in {writes[-1][0] + 2} frames, MISSING in 0, "
                "worst strobe cycle 8 of 256",
                f"busy at a tick: 0; core overrun 0; link overflow {overflow}",
                f"TX bytes captured {tx_bytes}"]

    def compare(packets, acks=(1, 2), overflow=0, reboot=False):
        stream = [0xA5]              # power-up: expected
        stream.extend(byte for seq in acks for byte in (uh.RSP_ACK, seq))
        stream.extend([0xA5] if reboot else [])
        stream.extend(byte for packet in packets for byte in packet)
        run["report"] = report(overflow, len(stream))
        run["files"]["txd"].write_text("".join(
            f"{100 + n} {byte}\n" for n, byte in enumerate(stream)))
        ok, _, _ = vub.analyze(run)
        rc = ht.main(["rtl", "--key", "held-default", "--outdir", str(tmp_path)])
        result = json.loads((tmp_path / "held-default.hold-rtl.json").read_text())
        return ok, rc, result

    clean, rc, result = compare(statuses)
    assert clean and rc == 0, result
    assert result["model"]["verdict"] == result["queue_and_errors"]["verdict"] == ht.PASS

    acks = (1, 2)
    if defect == "missing":
        statuses.pop()
    elif defect == "extra":
        statuses.append(statuses[-1][:])
    elif defect == "reordered":
        statuses.reverse()
    elif defect in ("drops", "errors", "flags"):
        statuses[0][{"drops": 5, "errors": 6, "flags": 7}[defect]] = 1
    elif defect == "anchor-queued":
        statuses[0][3] = 1
    elif defect == "duplicate-ack":
        acks = (1, 1)
    elif defect == "extra-ack":
        acks = (1, 2, 3)
    elif defect in ("wire-mismatch", "partial-i2s"):
        wire = run["files"]["i2s"]
        wire_rows = wire.read_text().splitlines()
        if defect == "wire-mismatch":
            wire_rows[1] = "1 1 1 32 32"
        else:
            wire_rows.pop()
        wire.write_text("\n".join(wire_rows) + "\n")

    ok, rc, result = compare(statuses, acks, overflow=int(defect == "overflow"),
                             reboot=defect == "second-boot")
    assert not ok
    model, queue = result["model"], result["queue_and_errors"]
    if defect in ("wire-mismatch", "partial-i2s"):
        assert queue["verdict"] == ht.PASS, queue
        assert (rc, model["verdict"]) == ((1, ht.FAIL) if defect == "wire-mismatch"
                                          else (2, ht.REFUSED)), model
        return
    assert rc == 1
    assert queue["verdict"] == ht.FAIL, queue
    counter = {"overflow": "overflow", "duplicate-ack": "ack_bad",
               "extra-ack": "ack_bad", "anchor-queued": "anchor_evq",
               "second-boot": "boots_late"}.get(defect, "status_bad")
    assert queue["counters"][counter] > 0, queue
    assert model["verdict"] == ht.PASS, model


def test_ack_sequence_counts_cancelled_events_and_restarts_at_reset(tmp_path):
    import verify_uart_bridge as vub

    write = ("write", 0, 0, 5, 0)
    pending = ("event", 30_000, 0, 0, 5, 0)
    items = [write] * 256 + [pending, ("wait", 20), ("reset",), write, write]
    bodies, planned, resets = vub._lay_out(items)
    (reset,) = resets
    origin = reset + 2
    writes = [[r.apply_frame for r in segment if r.kind == "write"] for segment in planned]
    assert planned[0][-1].due > reset
    files = {n: tmp_path / n for n in ("wrs", "txd", "i2s", "samp")}
    files["wrs"].write_text("".join(f"{f} 0 0 5 0 0\n" for segment in writes for f in segment))
    periods = [*range(writes[0][-1] + 2), *range(origin, writes[1][-1] + 2)]
    files["i2s"].write_text("".join(f"{f} 0 0 32 32\n" for f in periods))
    files["samp"].write_text("")
    run = {"planned": planned, "reset_frames": resets, "bodies": bodies,
           "scenario": "reset-mid", "inject": None, "model_tail": 2, "files": files}

    def analyze(before, after):
        stream = [[0xA5] + [b for s in seq for b in (uh.RSP_ACK, s)]  # BOOT, then ACKs
                  for seq in (before, after)]
        files["txd"].write_text("".join(f"{f} {byte}\n" for f, data in zip((0, origin), stream)
                                       for byte in data))
        run["report"] = ["SEG 0 origin_tcc 0 periods 0 strobes 0",
                         f"SEG 1 origin_tcc {origin << 8} periods {origin} strobes 0",
                         "writes drained 258, spi+uart slot collisions 0",
                         f"sample strobed in {len(periods)} frames, MISSING in 0, "
                         "worst strobe cycle 8 of 256",
                         "busy at a tick: 0; core overrun 0; link overflow 0",
                         f"TX bytes captured {sum(map(len, stream))}"]
        return vub.analyze(run)

    first = [*range(1, 256), 0, 1]
    ok, comp, detail = analyze(first, [1, 2])
    assert ok, detail
    assert comp["acks_seen"] == 259 and comp["ack_bad"] == 0
    for before, after in ((first[:-2] + [255, 1], [1, 2]), (first, [2, 3])):
        ok, comp, detail = analyze(before, after)
        assert not ok and comp["ack_bad"] > 0, detail
        assert comp["ack_missing"] == 0
