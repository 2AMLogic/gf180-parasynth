#!/usr/bin/env python3
"""fpga/verify_late_events.py -- late events through the REAL uart_bridge.v, and the model (#329).

    .venv/bin/python fpga/verify_late_events.py              # RTL + model (iverilog; the box)
    .venv/bin/python fpga/verify_late_events.py --model-only # the model alone (seconds)

WHAT IS UNDER TEST. rtl-sketch/uart_bridge.v, cycle-exact in
rtl-sketch/tb_uart_late.v (the bridge with synth_top.v's frame counter and
write grant), and fpga/uart_device_sim.py (the device model every host test
runs against). Each is driven with the same event packets, accepted at the
same (audio frame, cycle) instants, and each outcome is compared with the
LATE-EVENT POLICY (fpga/late_event_policy.py). That policy was committed
before any result, and neither implementation is consulted to build it.

For every event the comparison is:
  * verdict: ACK / ERR 3 and executed (late) / ERR 3 and not executed
    (order) / ERR 2 (full). The verdict is read from the TX bytes (RTL) or
    the reply outbox (model);
  * the audio frame it executed in, read from the write port.
STATUS replies are checked for the drop counter and the overflow flag
(P4/P5).

SCENARIOS (one simulation each). Acceptances sit mid-frame unless a test
names the frame boundary:
  boundary        P1/P2/P7: due A+1 accepted in the LAST cycle of audio frame A
                  (on time) and in the FIRST cycle of A+1 (late, d == 0);
                  due == A; due 100 behind; due 32768 ahead (late); ordinary
                  events after each; a late event behind a queued future one
                  (order); the future one still executes on time
  boundary-wrap   the same list, placed so that it crosses 65535 -> 0
  backlog         P2/P3/P6: 20 events due in one frame drain two a frame. A
                  late event arrives mid-drain with a raw due at or after the
                  tail's, and another with a raw due BEFORE the tail's (its
                  effective due is not)
  overflow        P4/P5: 64 queued, 3 more dropped with ERR 2 and counted;
                  STATUS; drain; recovery with on-time and late events;
                  STATUS again

CONTROLS (rule 2). Each implementation must be able to fail this bench:
  --control model-revolution   the model exactly as shipped before #329, read
                               from git at PRE_329_MODEL_COMMIT (a late event
                               queued at its acceptance frame; a head whose
                               frame midpoint is behind the cursor waits a
                               revolution): must FAIL on execution frames
  --control rtl-frame-lag      the bench shows the bridge a frame counter one
                               frame behind synth_top's (CTL_FRAME_LAG in
                               tb_uart_late.v; uart_bridge.v is untouched):
                               the RTL comparison must FAIL on execution frames
  The tb's replica of synth_top's frame/grant is asserted against
  synth_top.v's text; a drifted replica is REFUSED, not compared.

Exit 0 PASS, 1 FAIL (a disagreement with the policy, printed per event),
2 REFUSED / NO VERDICT (apparatus precondition).
"""
from __future__ import annotations

import argparse
import contextlib
import json
import re
import subprocess
import sys
import tempfile
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _p in ("fpga", "rtl-sketch", "model"):
    if str(ROOT / _p) not in sys.path:
        sys.path.insert(0, str(ROOT / _p))

import late_event_policy as pol                           # noqa: E402
import uart_host as uh                                    # noqa: E402
from build_arty import sha                                # noqa: E402
_REFUSAL_TOOLS = str(Path(__file__).resolve().parents[1] / "tools")
if _REFUSAL_TOOLS not in sys.path:
    sys.path.append(_REFUSAL_TOOLS)
import refusal  # noqa: E402
from exit_contract import FAIL, PASS, REFUSED  # noqa: E402

BENCH = ROOT / "rtl-sketch/tb_uart_late.v"
BRIDGE = ROOT / "rtl-sketch/uart_bridge.v"
SYNTH_TOP = ROOT / "rtl-sketch/synth_top.v"
CYC = uh.CYC_PER_FRAME
SR = uh.SR
BAUD = uh.DEFAULT_BAUD
BYTE = uh.byte_cycles(BAUD)                   # device cycles per byte on the wire
EVENT_CYCLES = 10 * BYTE                      # one event packet on the wire
STATUS_CYCLES = 2 * BYTE
GAP = 3 * BYTE                                # idle between packets
MID = 128                                     # a mid-frame cycle, clear of the slots


class Refused(refusal.Refused, RuntimeError):
    pass


# ---- the timeline: audio frame and cyc of an absolute bench cycle -------------------
# (synth_top: cyc increments every cycle from 0 at reset release; the frame
# register increments on the edge where cyc == 0, so it reads frame0 at cycle 0
# and frame0 + ceil(k/256) at cycle k; the AUDIO frame is register - 1.) These
# are used only to AIM acceptances; every frame used in a comparison is the
# one the bench printed at that cycle.
def audio_at(frame0: int, k: int) -> int:
    return frame0 + -(-k // CYC) - 1


def cycle_for(frame0: int, audio: int, cyc: int) -> int:
    """The bench cycle at which the audio frame is `audio` and cyc is `cyc`
    (cyc 1..255 then 0: cyc 0 is the LAST cycle of an audio frame)."""
    m = audio - frame0                       # audio frame frame0 + m spans k in [256m+1, 256(m+1)]
    k = CYC * m + (cyc if cyc else CYC)
    assert audio_at(frame0, k) == audio and k % CYC == cyc, (audio, cyc, k)
    return k


# ---- scenarios: [(kind, accept_audio_frame, cyc, due16 | None, tag)] ---------------
def _data(i: int) -> int:
    return 0x5A000000 | i


def sc_boundary(frame0: int) -> list:
    """A list of packets, each aimed at an acceptance instant, 60 frames apart."""
    a = frame0 + 60
    steps = []

    def ev(off, cyc, due_off, tag, *, abs_due=None):
        A = a + off
        due = (abs_due if abs_due is not None else A + due_off) % 65536
        steps.append(("event", A, cyc, due, tag))
    ev(0, 0, +1, "due A+1, accepted in the LAST cycle of A (on time)")
    ev(60, 1, 0, "due A, accepted in the FIRST cycle of A (late, d == 0)")
    ev(110, MID, +3, "ordinary, the next packet after a late event")
    ev(160, MID, 0, "due == A mid-frame (late)")
    ev(210, MID, -100, "due 100 behind (late)")
    ev(260, MID, +2, "ordinary, the next packet after a late event")
    ev(310, MID, +32768, "due 32768 ahead (late: outside the window)")
    ev(360, MID, +400, "a future event, due A+400")
    ev(410, MID, -3, "late behind a queued future event (order)")
    ev(460, MID, +400, "ordinary, after the future one")
    return steps


def sc_backlog(frame0: int) -> list:
    a = frame0 + 60
    steps = []
    D = a + 20 * 48 + 60                      # every burst event queued before D
    for i in range(20):
        steps.append(("event", a + 48 * i, MID, D % 65536, f"burst {i} due D"))
    steps.append(("event", D + 3, MID, (D + 1) % 65536,
                  "mid-drain late, raw due D+1 >= the tail's D"))
    steps.append(("event", D + 50, MID, (D + 60) % 65536, "ordinary after the backlog"))
    # a second burst, then a late event whose RAW due is BEFORE the tail's
    D2 = D + 100 + 10 * 48 + 60
    for i in range(10):
        steps.append(("event", D + 100 + 48 * i, MID, D2 % 65536, f"burst2 {i} due D2"))
    steps.append(("event", D2 + 2, MID, (D2 - 5) % 65536,
                  "mid-drain late, sent due D2-5 BEFORE the tail's D2: dropped (P3, #339)"))
    steps.append(("event", D2 + 60, MID, (D2 + 70) % 65536, "ordinary after it"))
    return steps


def sc_overflow(frame0: int) -> list:
    a = frame0 + 60
    steps = []
    D = a + 67 * 48 + 100
    for i in range(67):
        steps.append(("event", a + 48 * i, MID, D % 65536,
                      f"fill {i}" + (" (the queue is full: dropped)" if i >= 64 else "")))
    steps.append(("status", a + 67 * 48, MID, None, "STATUS: drops 3, overflow flag"))
    steps.append(("event", D + 40, MID, (D + 45) % 65536, "recovery: on time"))
    steps.append(("event", D + 90, MID, (D + 80) % 65536, "recovery: late"))
    steps.append(("event", D + 140, MID, (D + 150) % 65536, "recovery: on time"))
    steps.append(("status", D + 190, MID, None, "STATUS: flags cleared, drops still 3"))
    return steps


SCENARIOS = {
    "boundary": (sc_boundary, 1000),
    "boundary-wrap": (sc_boundary, 65536 - 200),
    "backlog": (sc_backlog, 3000),
    "overflow": (sc_overflow, 20000),
}


def packets(steps: list) -> list:
    out = []
    for i, (kind, _A, _c, due, _tag) in enumerate(steps):
        if kind == "event":
            out.append(uh.pkt_event(due, 0, 0, 0x40 + (i % 8), _data(i)))
        else:
            out.append(uh.pkt_status())
    return out


# ---- responses on the wire -------------------------------------------------------
# Bytes on the wire per reply kind. uart_host.scan_packets frames the replies
# but does not say how many bytes it stepped over, so coverage is asserted here.
_PKT_LEN = {"boot": 1, "ack": 2, "err": 4, "status": 8}


def parse_replies(bs: list) -> list:
    """TX bytes -> [uh.DevicePacket ...]: exactly the whole packets in them, or
    Refused. scan_packets resynchronises: it steps over a byte no packet owns
    and leaves an incomplete tail unconsumed, so a reply stream -- which must
    be whole packets back to back -- is held to every byte being accounted for
    (rule 8: [0xA5, 0xFF, 0x06, 1] passes scan_packets with consumed == 4)."""
    try:
        raw = bytes(bs)
    except (ValueError, TypeError) as exc:
        raise Refused(f"a TX byte that is not a byte: {exc}") from exc
    pkts, consumed = uh.scan_packets(raw)
    covered = sum(_PKT_LEN[p.kind] for p in pkts)
    if consumed != len(raw) or covered != len(raw):
        raise Refused(f"TX bytes are not whole packets: {len(pkts)} replies cover {covered} of "
                      f"{len(raw)} bytes, {len(raw) - consumed} unconsumed at the tail")
    return pkts


# ---- the RTL -------------------------------------------------------------------------
REPLICA = [r"wire tick = \(cyc == 8'd0\);",
           r"cyc <= cyc \+ 8'd1;",
           r"if \(tick\) frame <= frame \+ 16'd1;",
           r"localparam integer UART_WIN_LO = GO_CYCLE - 2;",
           r"wire uart_grant = \(cyc >= UART_WIN_LO\) && \(cyc < GO_CYCLE\);",
           r"parameter GO_CYCLE = 8,"]


def check_replica() -> None:
    top, tb = SYNTH_TOP.read_text(), BENCH.read_text()
    for rx in REPLICA:
        if not re.search(rx, top):
            raise Refused(f"synth_top.v no longer holds `{rx}`: the bench's replica of the "
                          "frame counter and UART grant is not the design's")
        if rx.startswith("parameter"):
            continue
        if not re.search(rx, tb):
            raise Refused(f"tb_uart_late.v does not copy `{rx}`")


def run_rtl(name: str, workdir: Path, *, control: str | None = None) -> dict:
    fn, frame0 = SCENARIOS[name]
    steps = fn(frame0)
    pk = packets(steps)
    check_replica()
    # calibrate the acceptance latency: one packet, measured
    lat = _calibrate(workdir)
    lines, starts = [], []
    prev_end = 0
    for (kind, A, cyc, _due, _tag), p in zip(steps, pk):
        start = cycle_for(frame0, A, cyc) - (lat if kind == "event" else 0)
        if start < prev_end + GAP // 3:
            raise Refused(f"{name}: packets overlap at step {len(starts)} (start {start}, "
                          f"previous ends {prev_end})")
        starts.append(start)
        prev_end = start + (EVENT_CYCLES if kind == "event" else STATUS_CYCLES)
        lines.append(f"S {start} " + " ".join(f"{b:02x}" for b in p))
    total = prev_end + CYC * 700
    log = _sim(workdir / (name + (f"-{control}" if control else "")), lines, frame0, total,
               defines=["CTL_FRAME_LAG"] if control == "rtl-frame-lag" else [])
    acc = _rows(log, "ACC", (1, 2, 3))
    wr = _rows(log, "W", (1, 2, 6))
    tx = [t[0] for t in _rows(log, "T", (2,))]
    if any(f[0] == "OVERLAP" for f in log):
        raise Refused(f"{name}: the bench reports an overlapping packet")
    ev_idx = [i for i, s in enumerate(steps) if s[0] == "event"]
    if len(acc) != len(ev_idx):
        raise Refused(f"{name}: {len(acc)} acceptances for {len(ev_idx)} event packets")
    accepted = {}
    for i, (cycle, freg, cyc) in zip(ev_idx, acc):
        A = frame0 + ((freg - 1 - frame0) % 65536)      # unwrapped audio frame
        aimed = steps[i][1:3]
        if (A, cyc) != aimed:
            raise Refused(f"{name}: step {i} was aimed at audio frame {aimed[0]} cyc "
                          f"{aimed[1]} and accepted at {A} cyc {cyc}")
        accepted[i] = A
    execd = {}
    for cycle, freg, data in wr:
        if data >> 24 == 0x5A:
            execd.setdefault(data & 0xFFFFFF, []).append(frame0 + ((freg - 1 - frame0) % 65536))
    return {"steps": steps, "accepted": accepted, "executed": execd,
            "replies": parse_replies(tx), "latency_cycles": lat}


def _rows(log: list, tag: str, cols: tuple) -> list:
    """The bench log's `tag` rows as tuples of ints from columns `cols`. A row
    that is not what the bench format says it is -- an 'x' the bench never
    settled, a short or blank line -- has measured nothing: REFUSED."""
    try:
        return [tuple(int(f[c]) for c in cols) for f in log if f[0] == tag]
    except (ValueError, IndexError) as exc:
        raise Refused(f"a bench log {tag} row is not well-formed ({exc!r}): nothing was "
                      "measured") from exc


def _sim(d: Path, lines: list, frame0: int, total: int, defines=()) -> list:
    d.mkdir(parents=True, exist_ok=True)
    (d / "cmds.txt").write_text("\n".join(lines) + "\n")
    log = d / "log.txt"
    log.unlink(missing_ok=True)             # an earlier run's log is not this run's
    exe = d / "tb.vvp"
    r = subprocess.run(["iverilog", "-g2012", "-o", str(exe), *[f"-D{x}" for x in defines],
                        str(BENCH), str(BRIDGE)],
                       capture_output=True, text=True)
    if r.returncode:
        raise Refused(f"iverilog failed: {r.stdout}{r.stderr}")
    try:
        r = subprocess.run(["vvp", "-n", str(exe), f"+cmds={d / 'cmds.txt'}",
                            f"+log={d / 'log.txt'}", f"+frame0={frame0}",
                            f"+cycles={total}"], capture_output=True, text=True, timeout=3600)
    except subprocess.TimeoutExpired as exc:
        raise Refused(f"{exc}; the simulation did not finish, so nothing was measured") from exc
    if r.returncode or "done at cycle" not in r.stdout:
        raise Refused(f"vvp failed: {r.stdout[-400:]}{r.stderr[-400:]}")
    if not log.is_file():
        raise Refused(f"vvp finished without writing {log.name}: nothing was measured")
    return [ln.split() for ln in log.read_text().splitlines()]


_LAT = {}


def _calibrate(workdir: Path) -> int:
    if "lat" not in _LAT:
        start = 2000
        log = _sim(workdir / "calibrate", [f"S {start} " + " ".join(
            f"{b:02x}" for b in uh.pkt_event(500, 0, 0, 0x40, 1))], 0, start + 20000)
        acc = [a[0] for a in _rows(log, "ACC", (1,))]
        if len(acc) != 1:
            raise Refused(f"calibration saw {len(acc)} acceptances")
        _LAT["lat"] = acc[0] - start
    return _LAT["lat"]


# ---- the model -----------------------------------------------------------------------
def run_model(name: str, *, control: str | None = None) -> dict:
    """The same packets, accepted by uart_device_sim at the same (audio frame,
    cyc) instants the RTL run was aimed at (and, on the box, confirmed)."""
    dev = _model_module(control)
    fn, frame0 = SCENARIOS[name]
    steps = fn(frame0)
    pk = packets(steps)
    clock = dev.SimClock()
    sim = dev.UartDeviceSim(epoch_frame=frame0 % 65536, clock=clock)
    ser = dev.SimSerial(sim, boot=True)             # t0 = 0; model frame = audio frame
    accepted = {}

    def t_of(A, cyc):
        frac = (((cyc - 1) % CYC) + 0.5) / CYC      # position inside the audio frame
        return (A - frame0 + frac) / SR
    for i, ((kind, A, cyc, _due, _tag), p) in enumerate(zip(steps, pk)):
        t = t_of(A, cyc)
        sim._advance(t)
        clock.t = t
        sim._accept(p[0], p, t)
        if kind == "event":
            accepted[i] = A
    t_end = t_of(steps[-1][1] + 700, MID)
    sim._advance(t_end)
    clock.t = t_end
    execd = {}
    for frame16, _flag, _sec, _addr, data, src in sim.writes:
        if src == "event" and data >> 24 == 0x5A:
            execd.setdefault(data & 0xFFFFFF, []).append(frame0 + ((frame16 - frame0) % 65536))
    bs = b"".join(b for _t, b in sim.outbox)
    return {"steps": steps, "accepted": accepted, "executed": execd,
            "replies": parse_replies(list(bs)), "latency_cycles": None}


PRE_329_MODEL_COMMIT = "f92918e09a5e1042e4e7aa942471bb14bc119788"


def _model_module(control: str | None):
    """The device model under test: this tree's, or -- the CONTROL -- the
    model exactly as it shipped before #329, read from git (rule 5: the bug
    as it shipped, not a re-imagining of it)."""
    import uart_device_sim as dev
    if control != "model-revolution":
        return dev
    src = subprocess.run(["git", "-C", str(ROOT), "show",
                          f"{PRE_329_MODEL_COMMIT}:fpga/uart_device_sim.py"],
                         capture_output=True, text=True)
    if src.returncode:
        raise Refused(f"cannot read the pre-#329 model from git: {src.stderr.strip()}")
    mod = types.ModuleType("uart_device_sim_pre329")
    exec(compile(src.stdout, f"<git {PRE_329_MODEL_COMMIT}:fpga/uart_device_sim.py>", "exec"),
         mod.__dict__)
    return mod


# ---- the comparison --------------------------------------------------------------------
# Disagreements with the policy that are RECORDED, each under the issue that
# decides it. A recorded divergence must occur exactly as recorded: if it
# disappears, or any other appears, the verdict is FAIL (the record is stale,
# or something new broke). Never a way to make a new disagreement green.
KNOWN_DIVERGENCES: dict = {
    # empty. #339 (a late event with a sent due before a draining tail's) was
    # recorded here until the operator amended policy P3 to the contract and
    # the RTL; the case is now an ordinary expectation (backlog step 32).
}


def compare(run: dict) -> dict:
    steps = run["steps"]
    ev = [(i, s) for i, s in enumerate(steps) if s[0] == "event"]
    want = pol.expected([(run["accepted"][i], s[3]) for i, s in ev])
    replies = [r for r in run["replies"] if r.kind != "boot"]
    if len(replies) != len(steps):
        return {"verdict": "NO VERDICT", "why": f"{len(replies)} replies for {len(steps)} packets",
                "rows": []}
    rows, bad = [], 0
    for (i, s), w in zip(ev, want):
        r = replies[i]
        got_exec = run["executed"].get(i, [])
        if r.kind == "ack":
            got = "ack"
        elif r.kind == "err" and r.code == uh.ERR_DUE:
            got = "late" if got_exec else "drop-order"
        elif r.kind == "err" and r.code == uh.ERR_EVQ_FULL:
            got = "drop-full"
        else:
            got = f"reply {r.describe()}"
        ok = got == w.verdict and (got_exec == ([w.executes] if w.executes is not None else []))
        bad += not ok
        rows.append({"step": i, "tag": s[4], "accept": run["accepted"][i],
                     "due16": s[3], "want": w.verdict, "got": got,
                     "want_exec": w.executes, "got_exec": got_exec, "ok": ok,
                     "beyond_effective_due": (got_exec[0] - w.effective_due)
                     if (got_exec and w.effective_due is not None) else None})
    status = [(i, {k: getattr(replies[i], k) for k in ("frame", "evq", "wrq", "drops", "errs",
                                                      "flags")})
              for i, s in enumerate(steps) if s[0] == "status"]
    for i, st in status:
        rows.append({"step": i, "tag": steps[i][4], "status": st})
    worst = max((r["beyond_effective_due"] for r in rows
                 if r.get("beyond_effective_due") is not None), default=0)
    return {"disagreements": bad, "rows": rows, "worst_frames_beyond_effective_due": worst}


def judge(name: str, cmp: dict) -> dict:
    """PASS iff the disagreements are exactly the recorded ones, as recorded."""
    if cmp.get("verdict") == "NO VERDICT":
        return cmp
    seen = {(name, r["step"]): r for r in cmp["rows"] if "status" not in r and not r["ok"]}
    known = {k: v for k, v in KNOWN_DIVERGENCES.items() if k[0] == name}
    unexpected = [r for k, r in seen.items() if k not in known]
    stale = [k for k in known if k not in seen or seen[k]["got"] != known[k][1]]
    for k, r in seen.items():
        if k in known:
            r["recorded"] = known[k][0]
    cmp["unexpected"] = len(unexpected)
    cmp["stale_records"] = [f"{k}: {known[k][0]}" for k in stale]
    cmp["verdict"] = "FAIL" if (unexpected or stale) else "PASS"
    return cmp


def same_behaviour(rtl: dict, model: dict) -> list:
    """RTL vs model, event by event and STATUS by STATUS: any difference."""
    out = []
    for a, b in zip(rtl["rows"], model["rows"]):
        if "status" in a:
            ka = {k: a["status"][k] for k in ("evq", "wrq", "drops", "flags")}
            kb = {k: b["status"][k] for k in ("evq", "wrq", "drops", "flags")}
            if ka != kb:
                out.append(f"step {a['step']} STATUS: RTL {ka}, model {kb}")
        elif (a["got"], a["got_exec"], a["accept"]) != (b["got"], b["got_exec"], b["accept"]):
            out.append(f"step {a['step']} {a['tag']}: RTL {a['got']} @ {a['got_exec']}, "
                       f"model {b['got']} @ {b['got_exec']}")
    if len(rtl["rows"]) != len(model["rows"]):
        out.append(f"{len(rtl['rows'])} RTL rows, {len(model['rows'])} model rows")
    return out


def status_checks(name: str, cmp: dict) -> list:
    if name != "overflow":
        return []
    sts = [r["status"] for r in cmp["rows"] if "status" in r]
    probs = []
    if len(sts) != 2:
        return [f"expected 2 STATUS replies, got {len(sts)}"]
    if sts[0]["drops"] != 3 or not sts[0]["flags"] & 0x1:
        probs.append(f"first STATUS {sts[0]}: want drops 3 and the overflow flag")
    if sts[1]["drops"] != 3 or sts[1]["flags"] & 0x1:
        probs.append(f"second STATUS {sts[1]}: want drops 3 (cumulative) and the overflow "
                     "flag cleared by the first STATUS")
    return probs


def report(label: str, name: str, cmp: dict, probs: list) -> str:
    lines = [f"{label}[{name}]: {cmp['verdict'] if not probs else 'FAIL'}"
             f" -- {cmp.get('disagreements', '?')} disagreements with the policy "
             f"({cmp.get('unexpected', '?')} unexpected); worst "
             f"{cmp.get('worst_frames_beyond_effective_due')} frames beyond the effective due"]
    for r in cmp["rows"]:
        if "status" in r:
            continue
        if not r["ok"]:
            lines.append(f"  step {r['step']:>2} {r['tag']}: accepted {r['accept']} due16 "
                         f"{r['due16']}: policy {r['want']} @ {r['want_exec']}, got {r['got']} "
                         f"@ {r['got_exec']}"
                         + (f"  [RECORDED DIVERGENCE {r['recorded']}]" if r.get("recorded")
                            else "  [UNEXPECTED]"))
    lines += [f"  STALE RECORD (the divergence no longer occurs as recorded): {x}"
              for x in cmp.get("stale_records", [])]
    lines += [f"  {p}" for p in probs]
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--model-only", action="store_true")
    ap.add_argument("--control", choices=("model-revolution", "rtl-frame-lag"))
    ap.add_argument("--scenario", nargs="+", choices=list(SCENARIOS), default=list(SCENARIOS))
    ap.add_argument("--json", type=Path, default=ROOT / "build/late-events/verification.json")
    ap.add_argument("--workdir", type=Path, default=None)
    a = ap.parse_args(argv)
    head = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True,
                          text=True).stdout.strip()
    ivl = subprocess.run(["iverilog", "-V"], capture_output=True, text=True) \
        if not a.model_only else None
    record = {"tool": "fpga/verify_late_events.py", "policy": "fpga/late_event_policy.py",
              "control": a.control, "git_head": head,
              "iverilog": ivl.stdout.splitlines()[0] if ivl and ivl.stdout else None,
              "sources_sha256": {str(p.relative_to(ROOT)): sha(p) for p in (
                  BENCH, BRIDGE, SYNTH_TOP, ROOT / "fpga/uart_device_sim.py",
                  ROOT / "fpga/late_event_policy.py", Path(__file__))},
              "rtl": {}, "model": {}}
    verdicts = []
    with contextlib.ExitStack() as cleanup:
        work = a.workdir or Path(cleanup.enter_context(
            tempfile.TemporaryDirectory(prefix="late-events-")))
        for name in a.scenario:
            if not a.model_only and a.control != "model-revolution":
                try:
                    rr = run_rtl(name, work, control=a.control)
                    c = judge(name, compare(rr))
                    p = status_checks(name, c)
                    c["latency_cycles"] = rr["latency_cycles"]
                except Refused as exc:
                    c, p = {"verdict": "NO VERDICT", "why": str(exc), "rows": []}, []
                    print(f"late-events RTL[{name}]: NO VERDICT -- {exc}")
                else:
                    print(report("late-events RTL", name, c, p))
                v = c["verdict"] if not p else "FAIL"
                record["rtl"][name] = dict(c, status_problems=p, verdict=v)
                verdicts.append(v)
            if a.control == "rtl-frame-lag":
                continue
            try:
                mm = run_model(name, control=a.control)
            except Refused as exc:
                print(f"late-events model[{name}]: NO VERDICT -- {exc}")
                record["model"][name] = {"verdict": "NO VERDICT", "why": str(exc), "rows": []}
                verdicts.append("NO VERDICT")
                continue
            c = judge(name, compare(mm))
            p = status_checks(name, c)
            if name in record["rtl"] and record["rtl"][name].get("rows"):
                diff = same_behaviour(record["rtl"][name], c)
                record.setdefault("rtl_vs_model", {})[name] = diff
                print(f"late-events RTL vs model[{name}]: "
                      + ("identical, event by event and STATUS by STATUS" if not diff else
                         f"{len(diff)} DIFFERENCES: " + "; ".join(diff[:5])))
                if diff:
                    p = p + [f"RTL and model differ: {d}" for d in diff]
            print(report("late-events model" + (f" (control {a.control})" if a.control else ""),
                         name, c, p))
            v = c["verdict"] if not p else "FAIL"
            record["model"][name] = dict(c, status_problems=p, verdict=v)
            verdicts.append(v)
    if "NO VERDICT" in verdicts:
        verdict = "NO VERDICT"
    else:
        verdict = "PASS" if all(v == "PASS" for v in verdicts) else "FAIL"
    if a.control and verdict != "NO VERDICT":
        # caught only for the intended reason: an event the policy and the
        # model agree to ACCEPT executes in the wrong frame, or never. A control
        # that could not run has no verdict to summarise and stays NO VERDICT:
        # MISSED is a result, and this is the apparatus refusing (exit_contract)
        side = record["rtl"] if a.control == "rtl-frame-lag" else record["model"]
        wrong_frame = sum(1 for v in side.values() for r in v["rows"]
                          if "status" not in r and not r["ok"] and r["got"] == r["want"]
                          and r["got_exec"] != ([r["want_exec"]] if r["want_exec"] is not None
                                                else []))
        record["control_wrong_execution_frames"] = wrong_frame
        verdict = "CAUGHT" if (verdict == "FAIL" and wrong_frame) else "MISSED"
        print(f"late-events control {a.control}: {wrong_frame} accepted events executed in "
              "the wrong frame or never")
    record["verdict"] = verdict
    a.json.parent.mkdir(parents=True, exist_ok=True)
    a.json.write_text(json.dumps(record, indent=1, default=str) + "\n")
    print(f"late-events: {verdict}")
    return {"PASS": PASS, "CAUGHT": PASS, "FAIL": FAIL, "MISSED": FAIL}.get(verdict, REFUSED)


if __name__ == "__main__":
    raise SystemExit(main())
