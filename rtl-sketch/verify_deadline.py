#!/usr/bin/env python3
"""The PRODUCTION frame deadline, measured per frame through the chip's pins
(plan075 T1; the report is docs/deadline/README.md).

    .venv/bin/python rtl-sketch/verify_deadline.py --scenario threesaw-f1cal
    .venv/bin/python rtl-sketch/verify_deadline.py --scenario stress-saw
    .venv/bin/python rtl-sketch/verify_deadline.py --scenario stress-pulse --pulse2x
    .venv/bin/python rtl-sketch/verify_deadline.py --scenario arty-uart
    .venv/bin/python rtl-sketch/verify_deadline.py --scenario threesaw-f1cal \\
        --mutant late:160 --expect-fail                          # the overrun control

WHY THIS EXISTS. The component bench (tb_voice.v) used to launch the voice at
cycle 48 of the 256-cycle frame; synth_top launches at cycle 8. PR #235 found
three 2x saws plus the 2x filter "still busy at the end of frame 0" on the
component bench, which says nothing about the chip in either direction. This
driver runs a configuration through synth_top -- the SPI pin bench
(tb_top_bx.v) or the Arty wrapper's UART bench (tb_uart_bx.v) -- with
deadline_mon.vh attached as an extra simulation root, and records for EVERY
frame: go, voice start and last busy cycle, the sample strobe, drum start and
last busy cycle, the register writes and where they landed. Nothing in either
bench is edited; the monitor reads the synth_top instance hierarchically.

DEADLINES, from the RTL (deadline_mon.vh says why):
  sample slack = 254 - strobe cycle    (i2s_tx loads the next period at 255)
  busy slack   = 255 - last busy cycle (synth_top's overrun is busy at the tick)
A frame MISSES if it has no strobe, a negative slack, or busy at its tick.

VERDICT, from checked facts only:
  PASS (0)   every frame met both deadlines, zero missed frames, sticky
             `overrun` and link `overflow` both 0, every write landed before
             `go` of its frame and never while a datapath was busy, and every
             decoded I2S period equals model/synth_top_model.py's
  FAIL (1)   any of those failed -- a RESULT
  NO VERDICT (2) the evidence is incomplete: an I2S period the bench contract
             requires (0 .. n_model - I2S_DRAIN - 1) is absent, duplicated or out
             of order, or the schedule trace has a malformed or missing frame.
             Checked BEFORE any deadline or model judgement (analysis v2)
  REFUSED (2) the apparatus could not establish the result: the simulation did
             not run, the monitor file is missing or short, the scenario did
             not reach what it claims to cover (e.g. three active 2x saws with
             the gate on), or `go` was not at synth_top's GO_CYCLE

  --expect-fail  exit 0 only if the verdict is FAIL *for a deadline reason*
                 (a miss / overrun), never for an I2S mismatch alone
  --json FILE    the full per-configuration record (slack histogram, worst
                 frames with their cycle attribution, provenance)
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import os
import re
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for _p in (HERE, os.path.join(ROOT, "model"), os.path.join(ROOT, "audition"),
           os.path.join(ROOT, "fpga")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import numpy as np                                  # noqa: E402
import voice_fx as vf                               # noqa: E402
import drums_fx as dx                               # noqa: E402
import synth_top_model as stm                       # noqa: E402
import verify_synth_top as vst                      # noqa: E402

SEC_V, SEC_D = 0, 1
MON_TOP = os.path.join(HERE, "deadline_mon_top.v")
MON_ARTY = os.path.join(HERE, "deadline_mon_arty.v")
SAMPLE_DEADLINE, BUSY_DEADLINE = 254, 255
TWO_X_SHAPES = {"saw"}                               # always through the 2x bank with OSC2X
RECT_SHAPES = {"square", "pulse25", "pulse29", "pulse15"}  # through it only with PULSE2X
#: surge-type2-clean-v1's words as PR #235 recorded them: res -> (gain, ogain).
#: The scenario takes them from model/voice_fx.py's calibration and asserts
#: they are these, so a changed calibration cannot silently change the case.
F1CAL = "surge-type2-clean-v1"
F1CAL_WORDS = {0.0: (42598, 100825), 1.0: (42598, 302474), 1.1: (42598, 322639)}


# ---- build-time mutants of voice_dp.v (never committed RTL) ------------------------
# voice_dp.v is bound by hash to the published Arty image (fpga/publish_arty.py);
# a control compiled into it by `ifdef would unbind that image. So each mutant
# is generated from the CURRENT voice_dp.v at run time, from anchors that must
# each occur exactly once, and REFUSES if one does not.
MUTANTS = {
    # late completion: the master mix held N extra cycles before the sample, so
    # the strobe and busy both finish N cycles late with every value unchanged
    # (the stall sits in S_OUT2, after every wait: a stall placed in S_DWAIT
    # overlapped the drum filter's own wait there and was absorbed -- a 15-cycle
    # "late" mutant moved no DFILT frame at all, which the boundary control caught)
    "late": [("    reg signed [18:0] d19;",
              "    reg [8:0] late_cnt;                // MUTANT late: the stall counter\n"),
             ("                S_IDLE: if (go) begin\n",
              "                    late_cnt <= 9'd0;                                  // MUTANT late\n"),
             ("                S_OUT2: begin\n", None)],
    # #2418: restore the redundant first-side products when both sides
    # are active. The pitch feedback vector then overruns at frame 40.
    "fullsharkwin": [(" && !(is_shark && second_active)", None)],
    # R2 (#333): the skip2xwin correction is now IN voice_dp.v. `full2xwin`
    # reinstates R1's behaviour (every oscillator runs the window loop), the
    # reference the saving is measured against
    "full2xwin": [("                    if (!blep || (use_osc2x && shape_osc2x)) state <= S_MIX;",
                   None)],
    # NEGATIVE CONTROL (#333), re-anchored on the R2 line: skip the window loop
    # for EVERY oscillator. A base-rate PolyBLEP oscillator then loses its edge
    # correction, so the I2S comparison must fail; if it did not, the skip's
    # equivalence result could not have seen a needed computation
    "skipallwin": [("                    if (!blep || (use_osc2x && shape_osc2x)) state <= S_MIX;",
                    None)],
}


def make_mutant(spec: str, outdir: str) -> str:
    kind, _, arg = spec.partition(":")
    if kind not in MUTANTS:
        raise SystemExit(f"verify_deadline: REFUSED -- unknown mutant {kind!r}")
    src = open(os.path.join(HERE, "voice_dp.v")).read()
    for anchor, insert in MUTANTS[kind]:
        if src.count(anchor) != 1:
            raise SystemExit(f"verify_deadline: REFUSED -- mutant {kind} anchor occurs "
                             f"{src.count(anchor)} times in voice_dp.v: {anchor.strip()!r}")
        if kind == "late" and anchor.strip() == "S_OUT2: begin":
            src = src.replace(anchor, f"                S_OUT2: if (late_cnt != 9'd{int(arg)}) "
                                      f"late_cnt <= late_cnt + 9'd1; else begin   // MUTANT late\n")
        elif kind == "fullsharkwin":
            src = src.replace(anchor, "")
        elif kind == "full2xwin":
            src = src.replace(anchor, "                    if (!blep) state <= S_MIX;   // MUTANT full2xwin")
        elif kind == "skipallwin":
            src = src.replace(anchor, "                    if (1'b1) state <= S_MIX;   // MUTANT skipallwin")
        elif anchor.endswith("\n"):
            src = src.replace(anchor, anchor + insert.replace("{N}", str(int(arg))))
        else:
            i = src.index(anchor)
            src = src[:i] + insert + src[i:]
    d = os.path.join(outdir, f"mutant-{kind}{arg}")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "voice_dp.v"), "w") as fh:
        fh.write(src)
    return d


def chip_go_cycle() -> int:
    m = re.search(r"parameter\s+GO_CYCLE\s*=\s*(\d+)", open(os.path.join(HERE, "synth_top.v")).read())
    if not m:
        raise RuntimeError("synth_top.v GO_CYCLE not found")
    return int(m.group(1))


# ---- stimulus ------------------------------------------------------------------
def image_writes(regs: dict, *, dvol=0, bvol=0, route=0, dcut=1800):
    """EVERY voice-page register of the patch, as (flag, sec, addr, data): the
    legal preload. Nothing is left at its reset value by omission."""
    w = [(0, SEC_V, stm.A_WAVE + k, vf.WAVE_CODE[s]) for k, s in enumerate(regs["waves"])]
    w += [(0, SEC_V, stm.A_W + k, int(regs["weights"][k])) for k in range(3)]
    w.append((0, SEC_V, stm.A_WN, int(regs["weights"][3])))
    for base, key in ((stm.A_AMP, "amp"), (stm.A_FILT, "fenv")):
        w += [(0, SEC_V, base + j, int(v)) for j, v in enumerate(regs[key])]
    for addr, key in ((stm.A_CUT_LO, "cut_lo"), (stm.A_CUT_HI, "cut_hi"), (stm.A_K, "k"),
                      (stm.A_GAIN, "gain"), (stm.A_OGAIN, "ogain"), (stm.A_GLIDE, "glide"),
                      (stm.A_VOL, "vol"), (stm.A_NSEL, "nsel"), (stm.A_MROUTE, "mroute"),
                      (stm.A_MMIX, "mmix"), (stm.A_MWHEEL, "mwheel"), (stm.A_MPD, "mpd"),
                      (stm.A_MFD, "mfd")):
        w.append((0, SEC_V, addr, int(regs[key])))
    w += [(0, SEC_V, stm.A_DVOL, dvol), (0, SEC_V, stm.A_BVOL, bvol),
          (0, SEC_V, stm.A_ROUTE, route), (0, SEC_V, stm.A_DCUT, dcut),
          (0, SEC_V, stm.A_DK, int(regs["k"])), (0, SEC_V, stm.A_DGAIN, int(regs["gain"])),
          (0, SEC_V, stm.A_DOGAIN, int(regs["ogain"]))]
    return w


def drum_image_writes():
    w = [(0, SEC_D, a, v) for a, v in dx.kit_808()]
    w += [(0, SEC_D, dx.A_ACCENT + st, dx.accent_reg(1.0)) for st in range(dx.N_STOPS)]
    return w


def note_writes(note, regs, *, jump, gate):
    """INC x 3 (flag = jump), TRACK, then GATE_ON / TRIG / nothing."""
    w = [(1 if jump else 0, SEC_V, stm.A_INC + k, v)
         for k, v in enumerate(vf.VoiceFx.note_incs(note, regs["detune"]))]
    w.append((0, SEC_V, stm.A_TRACK, vf.VoiceFx.note_track(note, regs["track"])))
    if gate == "on":
        w.append((0, SEC_V, stm.A_GATE_ON, 0))
    elif gate == "trig":
        w.append((0, SEC_V, stm.A_TRIG, 0))
    return w


class Script:
    """(wait, flag, sec, addr, data) in send order, tb_top_bx's +cmd format."""
    def __init__(self):
        self.cmds = []

    def put(self, wait, writes):
        for i, (fl, sec, a, d) in enumerate(writes):
            self.cmds.append((wait if i == 0 else 0, fl, sec, a, d))


def sc_threesaw_f1cal(short=False):
    """PR #235's refused configuration, on the production schedule: three 2x
    SAW oscillators (mix 1/0/0 as in that scenario), the 2x filter, the
    calibrated words at the five F1 points. Preloaded completely before the
    note; the F1 points are control writes during playback."""
    seg = 300 if short else 720
    pts = ((250, 0.0), (1000, 0.0), (4000, 0.0), (1000, 1.0), (1000, 1.1))
    s = Script()
    regs = None
    for i, (cut, res) in enumerate(pts):
        r = vf.VoiceFx.patch_regs(waves=("saw", "saw", "saw"), detune=(0.0, 0.0, 0.0),
                                  mix=(1.0, 0.0, 0.0), cutoff=(cut, cut), q=res, drive=1.0,
                                  track=0.0, amp=(0.001, 0.25, 1.0, 0.05),
                                  filter_calibration=F1CAL)
        assert (r["gain"], r["ogain"]) == F1CAL_WORDS[res], (res, r["gain"], r["ogain"])
        if i == 0:
            regs = r
            s.put(0, image_writes(r))                     # the legal preload, gate still off
            s.put(4, note_writes(45, r, jump=True, gate="on"))
        else:
            s.put(seg, [(0, SEC_V, stm.A_CUT_LO, r["cut_lo"]), (0, SEC_V, stm.A_CUT_HI, r["cut_hi"]),
                        (0, SEC_V, stm.A_K, r["k"]), (0, SEC_V, stm.A_GAIN, r["gain"]),
                        (0, SEC_V, stm.A_OGAIN, r["ogain"])])
    return s.cmds, seg, dict(regs=regs, claim="three_2x_saws", drums=False)


def _stress(waves, short, *, alt_waves=None):
    """Everything that makes a frame long, together: three audible oscillators
    in the 2x bank at high pitch (PolyBLEP windows open often), glide AND
    oscillator modulation so every increment changes every frame (a reciprocal
    division per oscillator per frame), filter modulation, noise, the drum kit
    struck repeatedly under the note, the drum filter engaged, and control
    writes (cutoff, resonance, volume, wheel, waveform) during playback."""
    S = 0.4 if short else 1.0
    regs = vf.VoiceFx.patch_regs(waves=waves, detune=(0.0, 0.1, 7.0), mix=(1.0, 0.8, 0.7),
                                 noise=0.3, nsel=1, cutoff=(200, 12000), q=0.9, drive=1.6,
                                 amp=(0.002, 0.2, 0.8, 0.1), fenv=(0.001, 0.2, 0.5, 0.1),
                                 track=0.5, vol=0.45, glide_s=0.2, mod_mix=0.5, mod_wheel=1.0,
                                 osc_mod=True, filt_mod=True, osc3_ctl=True)
    s = Script()
    s.put(0, image_writes(regs, dvol=dx.accent_reg(0.3), bvol=dx.accent_reg(0.3)))
    s.put(0, drum_image_writes())
    all_stops = (1 << dx.N_STOPS) - 1
    gap = max(8, int(24 * S))

    def strike(wait, mask=all_stops):
        s.put(wait, [(0, SEC_D, dx.A_STOPS, mask)])
        s.put(2, [(0, SEC_D, dx.A_STOPS, 0)])

    s.put(4, note_writes(84, regs, jump=True, gate="on"))
    strike(2)
    s.put(gap, note_writes(96, regs, jump=False, gate=None))          # legato, glides up
    strike(gap)
    s.put(gap, [(0, SEC_V, stm.A_CUT_HI, 6000), (0, SEC_V, stm.A_K, 60000)])
    strike(gap, (1 << dx.BD) | (1 << dx.SD) | (1 << dx.CH))
    s.put(gap, note_writes(72, regs, jump=False, gate="trig"))        # retrigger, glides down
    strike(gap)
    s.put(gap, [(0, SEC_V, stm.A_ROUTE, 1), (0, SEC_V, stm.A_DCUT, 600)])   # the drum filter on
    strike(gap)
    s.put(gap, [(0, SEC_V, stm.A_MWHEEL, 20000), (0, SEC_V, stm.A_VOL, 20000)])
    strike(gap)
    if alt_waves:                                                    # waveform switched mid-note
        s.put(gap, [(0, SEC_V, stm.A_WAVE + k, vf.WAVE_CODE[w]) for k, w in enumerate(alt_waves)])
        strike(gap)
    s.put(gap, note_writes(108, regs, jump=False, gate=None))
    strike(gap)
    s.put(gap, [(0, SEC_V, stm.A_GATE_OFF, 0)])
    strike(gap)
    s.put(gap, note_writes(100, regs, jump=True, gate="on"))         # a jump, all three at once
    strike(2)
    if alt_waves:
        s.put(gap, [(0, SEC_V, stm.A_WAVE + k, vf.WAVE_CODE[w]) for k, w in enumerate(waves)])
    for _ in range(int(6 * S) + 2):
        strike(gap)
    s.put(gap, [(0, SEC_V, stm.A_ROUTE, 0), (0, SEC_V, stm.A_K, regs["k"])])
    strike(gap)
    # then the keyboard: legato runs across the whole MIDI range (glides between
    # far notes keep every increment moving), the drum filter toggled, the
    # cutoff swept -- more frames, more PolyBLEP-window phases, more overlaps
    rounds = (range(24, 128, 13), range(127, 20, -17), range(36, 128, 7)) if not short \
        else (range(60, 128, 17),)
    for ri, notes in enumerate(rounds):
        s.put(gap, [(0, SEC_V, stm.A_ROUTE, (ri + 1) & 1), (0, SEC_V, stm.A_CUT_HI, 3000 + 4000 * ri)])
        for j, nt in enumerate(notes):
            s.put(gap // 2, note_writes(nt, regs, jump=False, gate="trig" if j % 3 == 0 else None))
            strike(2, all_stops if j % 2 == 0 else (1 << dx.BD) | (1 << dx.OH))
    return s.cmds, int(200 * S) + 60, dict(regs=regs, claim="three_2x_audible", drums=True)


def _extreme(waves, short, osc_mod=False):
    """The REGISTER-LEGAL worst case, beyond the musical range: every
    increment >= 2^23 (half the phase circle), so both PolyBLEP windows of
    every edge open in almost every frame; a slow glide between two such
    values plus oscillator modulation, so all three reciprocals are recomputed
    every frame; noise, filter modulation, the drum filter engaged and the kit
    struck under it. Reached by INC writes (the register accepts any 24-bit
    increment; note 127 is 0x42xxxx), not by a note."""
    S = 0.4 if short else 1.0
    regs = vf.VoiceFx.patch_regs(waves=waves, detune=(0.0, 0.0, 0.0), mix=(1.0, 0.8, 0.7),
                                 noise=0.3, nsel=1, cutoff=(200, 12000), q=0.9, drive=1.6,
                                 amp=(0.002, 0.2, 0.8, 0.1), fenv=(0.001, 0.2, 0.5, 0.1),
                                 track=0.0, vol=0.45, glide_s=2.0, mod_mix=0.5, mod_wheel=1.0,
                                 mod_pitch=0.05, osc_mod=osc_mod, filt_mod=True, osc3_ctl=True)
    s = Script()
    s.put(0, image_writes(regs, dvol=dx.accent_reg(0.3), bvol=dx.accent_reg(0.3), route=1, dcut=600))
    s.put(0, drum_image_writes())
    all_stops = (1 << dx.N_STOPS) - 1
    lo, hi = (0xC00000, 0xC80000, 0xD00000), (0xFF0000, 0xF80000, 0xF00000)
    s.put(4, [(1, SEC_V, stm.A_INC + k, lo[k]) for k in range(3)] + [(0, SEC_V, stm.A_GATE_ON, 0)])
    gap = max(16, int(40 * S))
    for i in range(int(30 * S) + 2):
        tgt = hi if i % 2 == 0 else lo
        s.put(gap, [(0, SEC_V, stm.A_INC + k, tgt[k]) for k in range(3)])     # glide, flag 0
        s.put(2, [(0, SEC_D, dx.A_STOPS, all_stops)])
        s.put(2, [(0, SEC_D, dx.A_STOPS, 0)])
    return s.cmds, int(200 * S) + 60, dict(regs=regs, claim="three_2x_audible", drums=True)


def sc_extreme_saw(short=False):
    return _extreme(("saw", "saw", "saw"), short)


def sc_extreme_pulse(short=False):
    return _extreme(("square", "pulse29", "pulse15"), short)


def sc_extreme_saw_mod(short=False):
    """extreme-saw with oscillator modulation on: +1 cycle per oscillator
    (S_IM1). Also the reproduction of a MODEL/RTL divergence found here, not a
    deadline question: see docs/deadline/README.md."""
    return _extreme(("saw", "saw", "saw"), short, osc_mod=True)


def sc_extreme_pulse_mod(short=False):
    return _extreme(("square", "pulse29", "pulse15"), short, osc_mod=True)


def sc_stress_saw(short=False):
    return _stress(("saw", "saw", "saw"), short, alt_waves=("saw", "pulse29", "saw"))


def sc_stress_pulse(short=False):
    return _stress(("pulse29", "square", "pulse15"), short, alt_waves=("saw", "saw", "saw"))


SPI_SCENARIOS = {"threesaw-f1cal": sc_threesaw_f1cal, "stress-saw": sc_stress_saw,
                 "stress-pulse": sc_stress_pulse, "extreme-saw": sc_extreme_saw,
                 "extreme-pulse": sc_extreme_pulse, "extreme-saw-mod": sc_extreme_saw_mod,
                 "extreme-pulse-mod": sc_extreme_pulse_mod}


# ---- what a retained capture is bound to (#443) -----------------------------------
# A committed capture is judged against the stimulus that DROVE it (its own
# top_bx_cmds.txt), and is admitted as THIS tree's evidence only if that
# stimulus and the one the scenario builds now agree on everything that can
# move the schedule. That used to be every byte, which went stale twice in 24 h
# on changes the verdict could not see (#426: two drum register values, and the
# re-capture's schedule trace was byte-identical to the stale one's).
#
# WHAT IS RELAXED -- exactly one thing: the DATA of a drum-page write whose
# address is not STOPS. The argument, in the RTL (drum_dp.v / modal_dp.v /
# drum_kit.v / drum_regs.v):
#   * drum_dp's sequencer advances on the counters e (0..ENVS) and p
#     (0..PATHS-1) only: 1 + ENVS + 1 + 2*PATHS + 2 clocks every frame, then
#     bank_start; modal_dp runs 3*MODES + 2 from there. No branch reads a
#     register value; values only choose WHICH operand a fixed-slot multiply
#     uses and WHERE its product goes (mix bus or a mode's exc register).
#   * drum_regs acts on ADDRESSES (soft_rst is address 0xFF), never on data.
#   * the voice waits on drum_done (dwait) and consumes the drum buses as data;
#     so a drum parameter value can change what the chip sounds like, never when
#     it finishes.
# Corroboration, not the argument: d_start/d_last are 9/125 in every one of the
# 2159 frames of both -l2 captures, through 30+ strikes of every stop.
#
# WHAT IS STILL REFUSED -- everything else, byte-exact: the write count and
# order, every wait (so every landing frame), every flag, section and address,
# EVERY voice-page value (an INC moves how often a PolyBLEP window opens, a WAVE
# whether the 2x bank or the window loop runs, ROUTE the drum filter's wait,
# GLIDE/MOD the reciprocal divisions -- the voice is where the schedule lives,
# so none of it is classified, all of it is bound), and the STOPS value (it
# does not move the drum section's latency, but it decides which frames count
# as `three_2x_audible_with_strike`, a coverage fact the verdict REFUSES on).
#
# PRECONDITIONS, asserted at the point of use: the relaxation applies only if
# the drum RTL is the RTL the argument was made on (DRUM_LATENCY_ARGUED_AT) --
# in the current tree AND in the capture's own run record -- and the capture's
# schedule shows one drum busy window in every frame. If any of these fails,
# the binding falls back to byte-exact: a changed drum section must be argued
# again, not inherited.
#
# They are not equally strong. The busy-window check reads the capture's
# schedule, which ran on the capture's OLD drum values, so it can corroborate
# the argument but cannot speak for the new values. The RTL-hash pin is what
# actually protects the argument's precondition: the argument is about the
# drum RTL's control flow, and the pin is what notices when that RTL changes.
# The cost is deliberate: tools/test_verify_deadline.py pins these hashes, so
# ANY edit to these four files turns the deadline suite red, even with a
# byte-identical stimulus, until someone re-reads them and updates the pin.
#
# RTL BINDING (#452): the capture is ALSO bound to the RTL that ran it, for the
# files in SCHEDULE_RTL (below): their hashes in the capture's run record
# (provenance.files) must equal the current tree's. This is an INTERNAL-
# CONSISTENCY check -- it notices that schedule-relevant RTL CHANGED, not that
# the schedule MOVED; whether a class of edit moves it is the simulator's
# question (#453, tools/deadline_binding_probe.py). Files outside the set do not
# turn it red. The cost is deliberate and unnormalised: a comment-only edit to a
# named file also refuses, and the message says to re-run the monitor.
#: sha256[:12] of the drum-section RTL at which the latency argument above was
#: made (provenance() format). Update only after re-reading those files.
DRUM_LATENCY_ARGUED_AT = {"drum_dp.v": "2ad7e5cec5b3", "drum_kit.v": "23e97ff6e0e4",
                          "modal_dp.v": "dd4906617919", "drum_regs.v": "1282ebc944ee"}


def read_cmds(path):
    """A top_bx_cmds.txt back as (wait, flag, sec, addr, data) tuples: the
    inverse of verify_synth_top.write_cmds. A malformed line raises."""
    out = []
    with open(path) as fh:
        for i, ln in enumerate(fh, 1):
            if not ln.strip():
                continue
            p = ln.split()
            if len(p) != 5:
                raise ValueError(f"{path}:{i}: not a (wait flag sec addr data) line: {ln.strip()[:60]!r}")
            out.append(tuple(int(x) for x in p))
    return out


def schedule_projection(cmds):
    """The part of a stimulus the frame schedule can depend on: every field of
    every write, except the data of a drum-page write that is not STOPS
    (replaced by None). See the argument above."""
    return [(w, fl, sec, a, None if (sec == SEC_D and a != dx.A_STOPS) else d)
            for w, fl, sec, a, d in cmds]


#: The RTL that can move the frame schedule, sha256[:12] compared against the
#: capture's provenance.files. One line of reason per file. Chosen from the
#: modules whose clocks the frame sequence waits on (voice_dp's wait states and
#: synth_top's arbitration); it must contain DRUM_LATENCY_ARGUED_AT's files
#: (asserted in the tests). NOT in the set: i2s_tx.v (serialises the finished
#: sample; the voice never waits on it), testbenches, the deadline monitors
#: (they observe), hex tables, fpga/ wrappers.
SCHEDULE_RTL = {
    "voice_dp.v": "the frame sequencer itself: every wait state and the PolyBLEP window loop",
    "synth_top.v": "arbitration between voice and drum sections; frame start and drum_done wiring",
    "spi_ctl.v": "decides in which frame each write lands, which sets the work of later frames",
    "drum_regs.v": "drum register file; its address decode is part of the drum latency argument",
    "drum_kit.v": "drum section top; part of the drum latency argument",
    "drum_dp.v": "drum sequencer; its fixed busy window is the drum latency argument",
    "modal_dp.v": "modal bank sequencer; 3*MODES+2 clocks of the drum busy window",
    "recip_div.v": "reciprocal divider the voice waits on (GLIDE/MOD divisions)",
    "ladder_dp_n.v": "filter datapath the voice waits on (rwait/oscwait cost terms)",
    "rate_conv_2x.v": "2x rate converter in the voice's output path",
    "osc_2x_saw_bank.v": "2x oscillator bank the voice waits on",
    "osc_2x_saw_path.v": "per-path 2x oscillator datapath inside the bank",
    "polyblep_saw_pair.v": "PolyBLEP window datapath (window loop cost)",
    "osc_substep_pair.v": "oscillator sub-step datapath (its latency sets the window cost)",
    "decimate_2x_tm_sym.v": "2x decimator on the 2x path",
}


#: DRIFT THAT EXISTED WHEN THE BINDING WAS ADDED (#452), recorded rather than
#: hidden: file -> (hash in the committed -l2 record, hash in the tree). Found by
#: running the gate against the current state: three SCHEDULE_RTL files had
#: already changed since the capture's RTL (commit c50e36a):
#:   voice_dp.v           78c9df19  S_WIN skips the PolyBLEP window loop for 2x
#:                        oscillators (#333/R2). The capture's defines include
#:                        VOICE_OSC_2X, so THIS ONE PLAUSIBLY MOVES THE SCHEDULE
#:                        (the monitor has not been re-run on it).
#:                        Then #2418: the shark-tooth's modulation tap. It adds no
#:                        state: its two products use multiplier slots the red noise
#:                        leaves idle. The monitor at 085c928d and 05ff6a92
#:                        gave byte-identical command, I2S, write and .sched files
#:                        for stress-saw, stress-pulse --pulse2x and arty-uart.
#:                        The subsequent skip of overwritten shark windows changes
#:                        scheduling only for that shape, which none of those
#:                        scenarios selects. tools/test_voice_shark_deadline.py
#:                        drives the overlapping windows. 78c9df19 remains open.
#:   ladder_dp_n.v        2f11792a  xg 25 -> 26 bits (#354); width only
#:   polyblep_saw_pair.v  c6c9440b  per-shape gain under VOICE_PULSE_2X; data only
#: An exact (record, tree) pair is waived so the suite is satisfiable today; ANY
#: further edit to those files, or a different capture, is refused. Delete an
#: entry by re-capturing (tools/deadline_recapture_l2.py), which makes the
#: record hash equal the tree's. This waiver is NOT evidence the schedule is
#: unmoved; it is an open finding (see the PR for #452).
KNOWN_RTL_DRIFT = {
    "voice_dp.v": ("67d59af7e249", "06230963a0dd"),
    "ladder_dp_n.v": ("22e2be19863b", "2276e89d112b"),
    "polyblep_saw_pair.v": ("1576461daa91", "cac599b32b23"),
}


def schedule_rtl_hashes(rtl_dir=None):
    """sha256[:12] of every SCHEDULE_RTL file in `rtl_dir` (default: rtl-sketch,
    read at call time). A missing file raises: no answer, not an empty one."""
    rtl_dir = HERE if rtl_dir is None else rtl_dir
    return {n: hashlib.sha256(open(os.path.join(rtl_dir, n), "rb").read()).hexdigest()[:12]
            for n in SCHEDULE_RTL}


def rtl_binding(record, tree_rtl=None):
    """Reasons a capture's run record does NOT match this tree's schedule-
    relevant RTL ([] = it matches). REFUSES (non-empty) when the set is empty,
    the record has no provenance.files, or a named file is absent from it --
    a check with nothing to compare must not pass."""
    if not SCHEDULE_RTL:
        return ["SCHEDULE_RTL is empty: nothing to compare, so the RTL binding cannot be asserted"]
    files = ((record or {}).get("provenance") or {}).get("files")
    if not isinstance(files, dict) or not files:
        return ["the capture's run record has no provenance.files: cannot show which RTL ran it"]
    tree = tree_rtl if tree_rtl is not None else schedule_rtl_hashes()
    bad = [f"{n}: record {files.get(n)} vs tree {tree.get(n)}" for n in SCHEDULE_RTL
           if files.get(n) is None or (files.get(n) != tree.get(n)
                                       and KNOWN_RTL_DRIFT.get(n) != (files.get(n), tree.get(n)))]
    if bad:
        return ["schedule-relevant RTL differs from the RTL that ran the capture (" + "; ".join(bad) +
                "). Re-run the monitor (tools/deadline_recapture_l2.py) to re-capture, or re-argue that "
                "the edit cannot move the schedule; a comment-only edit also lands here by design"]
    return []


def drum_rtl_hashes(rtl_dir=HERE):
    return {n: hashlib.sha256(open(os.path.join(rtl_dir, n), "rb").read()).hexdigest()[:12]
            for n in DRUM_LATENCY_ARGUED_AT}


def stimulus_binding(captured, current, *, sched_rows=None, record=None, tree_drum_rtl=None,
                     tree_rtl=None):
    """Is a capture driven by `captured` admissible evidence for a tree whose
    scenario builds `current`? Returns (kind, reasons):

      "identical"    every byte agrees
      "drum-values"  only drum parameter values differ, and every precondition
                     of the relaxation holds -- admitted
      "refused"      anything else; `reasons` says what differs or which
                     precondition failed

    `sched_rows` is the capture's schedule, `record` its run record (the
    provenance of the RTL that ran it), `tree_drum_rtl` the current tree's
    drum RTL hashes (default: read from rtl-sketch). The RTL binding
    (rtl_binding) is applied first, to every outcome including "identical"."""
    rtl_why = rtl_binding(record, tree_rtl)
    if rtl_why:
        return "refused", rtl_why
    if list(captured) == list(current):
        return "identical", []
    pa, pb = schedule_projection(captured), schedule_projection(current)
    if len(pa) != len(pb):
        return "refused", [f"write count {len(pa)} captured vs {len(pb)} now"]
    diff = [(i, x, y) for i, (x, y) in enumerate(zip(pa, pb)) if x != y]
    if diff:
        i, x, y = diff[0]
        return "refused", [f"{len(diff)} write(s) differ in a schedule-relevant field; first at "
                           f"line {i + 1}: {x} captured vs {y} now"]
    why = []
    tree = tree_drum_rtl if tree_drum_rtl is not None else drum_rtl_hashes()
    if tree != DRUM_LATENCY_ARGUED_AT:
        why.append(f"the tree's drum RTL {tree} is not the RTL the latency argument was made on "
                   f"{DRUM_LATENCY_ARGUED_AT}")
    ran = {n: (record or {}).get("provenance", {}).get("files", {}).get(n) for n in DRUM_LATENCY_ARGUED_AT}
    if ran != DRUM_LATENCY_ARGUED_AT:
        why.append(f"the capture's run record names drum RTL {ran}, not {DRUM_LATENCY_ARGUED_AT}")
    windows = {(r["d_start"], r["d_last"]) for r in (sched_rows or [])}
    if len(windows) != 1:
        why.append(f"the capture's schedule shows {len(windows)} drum busy windows "
                   f"({sorted(windows)[:4]}), not one fixed window")
    n = sum(1 for x, y in zip(captured, current) if x != y)
    if why:
        return "refused", [f"{n} drum parameter value(s) differ and the relaxation's precondition "
                           "failed: " + "; ".join(why)]
    return "drum-values", [f"{n} drum parameter value(s) differ; the schedule cannot see them"]


# ---- coverage: what the landed writes say the chip was doing, frame by frame --------
def image_timeline(model_writes, n):
    """Per frame, from the writes AT THE FRAMES THEY LANDED: waves, weights, gate,
    route, and whether a drum strike fired. Used to REFUSE a run that does not
    reach the configuration it claims."""
    waves = [0, 0, 0]; w = [0, 0, 0]; gate = 0; route = 0
    by_f = {}
    for f, fl, sec, a, d in model_writes:
        by_f.setdefault(f, []).append((fl, sec, a, d))
    rows = []
    for f in range(n):
        struck = 0
        for fl, sec, a, d in by_f.get(f, []):
            if sec == SEC_V:
                if stm.A_WAVE <= a < stm.A_WAVE + 3: waves[a - stm.A_WAVE] = d
                elif stm.A_W <= a < stm.A_W + 3: w[a - stm.A_W] = d
                elif a == stm.A_GATE_ON: gate = 1
                elif a == stm.A_GATE_OFF: gate = 0
                elif a == stm.A_ROUTE: route = d & 1
                elif a == stm.A_RESET: waves = [0, 0, 0]; w = [0, 0, 0]; gate = 0; route = 0
            elif a == dx.A_STOPS and d:
                struck = 1
        rows.append((tuple(waves), tuple(w), gate, route, struck))
    return rows


def coverage(tl, pulse2x):
    code2x = {vf.WAVE_CODE[s] for s in TWO_X_SHAPES}
    if pulse2x:
        code2x |= {vf.WAVE_CODE[s] for s in RECT_SHAPES}
    saw = vf.WAVE_CODE["saw"]
    c = Counter()
    for waves, w, gate, route, struck in tl:
        all2x = all(x in code2x for x in waves)
        if all(x == saw for x in waves) and gate:
            c["three_saws_gate_on"] += 1
        if all2x and gate:
            c["three_2x_gate_on"] += 1
            if all(x > 0 for x in w):
                c["three_2x_audible_gate_on"] += 1
                if struck:
                    c["three_2x_audible_with_strike"] += 1
                if route:
                    c["three_2x_audible_dfilt"] += 1
        if pulse2x and gate and sum(x in {vf.WAVE_CODE[s] for s in RECT_SHAPES} for x in waves) == 3:
            c["three_rect_2x_gate_on"] += 1
    return dict(c)


# ---- the schedule rows ----------------------------------------------------------
FIELDS = ("frame", "go", "v_start", "v_last", "strobe", "d_start", "d_last",
          "wr_n", "wr_first", "wr_last", "wr_in_compute", "busy_at_tick", "rwait", "oscwait", "dwait",
          "win", "w1", "im1", "sk", "ywait")


#: The analysis's own version, recorded apart from the simulator run's identity:
#: a re-analysis of a retained capture changes this, never the run it analyses.
#:   1  (4433cf8) cost model subtracted ywait: contradicted by paired frames
#:   2  cost model without ywait + overlap condition; evidence completeness
ANALYSIS_VERSION = 2
#: I2S periods the SPI bench leaves undecoded at the end of a run, by its
#: contract: tb_top_bx stops `tail` ticks after its last SPI transaction and
#: the serializer (D = 1) still holds the last periods -- verify_synth_top.py
#: gives M5A three drain frames for exactly this. Every period before
#: n_model - I2S_DRAIN must be decoded and compared; none of them may be absent.
I2S_DRAIN = 3


def read_sched(path):
    """Rows of a schedule record, STRICT: returns (rows, problems). A line that
    is not a complete `F` row, or frames that are not exactly 0, 1, 2, ... in
    order, is a problem -- never silently skipped."""
    rows, problems = [], []
    with open(path) as fh:
        for i, ln in enumerate(fh, 1):
            if not ln.strip():
                continue
            p = ln.split()
            try:
                if len(p) != len(FIELDS) + 1 or p[0] != "F":
                    raise ValueError
                rows.append(dict(zip(FIELDS, (int(x) for x in p[1:]))))
            except ValueError:
                problems.append(f"malformed schedule line {i}: {ln.strip()[:60]!r}")
    frames = [r["frame"] for r in rows]
    if frames != list(range(len(frames))):
        bad = next((k for k, f in enumerate(frames) if f != k), None)
        problems.append(f"schedule frames are not 0..{len(frames) - 1} in order "
                        f"(first break at row {bad}: frame {frames[bad] if bad is not None else '?'})")
    return rows, problems


def i2s_completeness(indices, required):
    """Problems with a decoded I2S period list against a required count. The
    periods must be exactly 0, 1, ..., P-1 -- in order, no duplicate, no gap --
    and P >= required. Empty, truncated, gapped, duplicated or reordered
    evidence is incomplete, whatever it would have compared equal to."""
    problems = []
    if not indices:
        return [f"no I2S periods decoded ({required} required)"]
    if indices != list(range(len(indices))):
        seen, dup, gap, order = set(), None, None, None
        for k, p in enumerate(indices):
            if p in seen and dup is None: dup = p
            if k and p < indices[k - 1] and order is None: order = k
            if k and p > indices[k - 1] + 1 and gap is None: gap = indices[k - 1] + 1
            seen.add(p)
        problems.append(f"I2S periods are not 0..{len(indices) - 1} in order "
                        f"(duplicate {dup}, first gap at {gap}, out of order at row {order}, "
                        f"first index {indices[0]})")
    if len(indices) < required:
        problems.append(f"I2S capture truncated: {len(indices)} periods, {required} required")
    return problems


def cost_model(use):
    """The voice's strobe as a sum of its SERIAL data-dependent parts:

        strobe = C + R + O + D + W + 2A + I + 3K
        R rwait, O oscwait, D dwait, W win, A w1, I im1, K sk

    ywait is NOT a term. S_YWAIT is where the sequencer waits for the voice
    ladder, which runs in parallel from S_LGO while the envelope updates,
    glide slews (two extra states per gliding oscillator), red noise, the mod
    pan and the drum-filter coefficients run in its shadow. ywait is what is
    left of the ladder's latency after that shadow work, so it trades one for
    one with the shadow work and completion does not move -- provided the
    ladder, not the shadow work, ends the wait: the OVERLAP CONDITION, checked
    here as ywait >= 2 in every frame (1 is the state's own cycle: no wait).
    Paired frames 538 and 840 of stress-saw (ywait 5 and 11, every serial term
    equal, strobe 240 in both) are the observation; version 1 subtracted ywait
    and reported 82 / 76 for them.

    `explained` only if ONE value of C and no frame breaks the overlap
    condition. Otherwise the exceptions are counted, never forced."""
    if not use:
        return None
    strobed = [r for r in use if r["strobe"] >= 0]
    resid = Counter()
    exc = []
    for r in strobed:
        c = r["strobe"] - (r["rwait"] + r["oscwait"] + r["dwait"] + r["win"]
                           + 2 * r["w1"] + r["im1"] + 3 * r["sk"])
        resid[c] += 1
        r["_c"] = c
    mode = resid.most_common(1)[0][0] if resid else None
    for r in strobed:
        if r["_c"] != mode or r["ywait"] < 2:
            exc.append(dict(frame=r["frame"], residual=r["_c"], ywait=r["ywait"]))
        del r["_c"]
    return dict(analysis_version=ANALYSIS_VERSION,
                formula="strobe = C + rwait + oscwait + dwait + win + 2*w1 + im1 + 3*sk; "
                        "overlap condition ywait >= 2",
                checked_frames=len(strobed), frames_without_strobe=len(use) - len(strobed),
                constant=mode, residuals=dict(resid.most_common(8)),
                ywait_range=[min(r["ywait"] for r in strobed), max(r["ywait"] for r in strobed)] if strobed else None,
                exceptions=len(exc), first_exceptions=exc[:5],
                explained=bool(strobed) and len(resid) == 1 and not exc)


def analyse_sched(rows, go_cycle, skip=2):
    """Slack per frame and the verdict facts. The first `skip` frames straddle
    reset (the voice has had no `go` yet in frame 0's first cycles)."""
    use = [r for r in rows if r["frame"] >= skip]
    miss, bad_go, wr_bad, late_wr = [], 0, 0, 0
    ss, bs, ds = [], [], []
    for r in use:
        if r["go"] != go_cycle:
            bad_go += 1
        s_sl = SAMPLE_DEADLINE - r["strobe"] if r["strobe"] >= 0 else None
        b_sl = BUSY_DEADLINE - r["v_last"] if r["v_last"] >= 0 else None
        d_sl = BUSY_DEADLINE - r["d_last"] if r["d_last"] >= 0 else None
        r["sample_slack"], r["busy_slack"], r["drum_slack"] = s_sl, b_sl, d_sl
        if s_sl is None or s_sl < 0 or r["busy_at_tick"] or (b_sl is not None and b_sl < 0):
            miss.append(r["frame"])
        if s_sl is not None: ss.append(s_sl)
        if b_sl is not None: bs.append(b_sl)
        if d_sl is not None: ds.append(d_sl)
        wr_bad += r["wr_in_compute"]
        if r["wr_n"] and r["wr_last"] >= go_cycle:
            late_wr += 1
    worst = sorted((r for r in use if r["sample_slack"] is not None),
                   key=lambda r: r["sample_slack"])[:5]
    hist = Counter((x // 8) * 8 for x in ss)
    return dict(frames=len(use), missed=len(miss), missed_frames=miss[:20], bad_go=bad_go,
                writes_in_compute=wr_bad, frames_with_write_after_go=late_wr,
                worst_sample_slack=min(ss) if ss else None,
                worst_busy_slack=min(bs) if bs else None,
                worst_drum_slack=min(ds) if ds else None,
                strobe_range=[min(r["strobe"] for r in use), max(r["strobe"] for r in use)] if use else None,
                voice_start=sorted({r["v_start"] for r in use}),
                drum_start=sorted({r["d_start"] for r in use}),
                max_rwait=max((r["rwait"] for r in use), default=0),
                max_oscwait=max((r["oscwait"] for r in use), default=0),
                max_dwait=max((r["dwait"] for r in use), default=0),
                max_active_windows=max((r["w1"] for r in use), default=0),
                cost_model=cost_model(use),
                write_cycles=[min((r["wr_first"] for r in use if r["wr_n"]), default=-1),
                              max((r["wr_last"] for r in use if r["wr_n"]), default=-1)],
                max_writes_per_frame=max((r["wr_n"] for r in use), default=0),
                slack_histogram_8=dict(sorted(hist.items())),
                worst_frames=worst)


# ---- the SPI path: tb_top_bx + monitor -------------------------------------------
@contextlib.contextmanager
def monitor_attached(mod, path, rtl_dir=None):
    """Append the monitor root to the source list a bench driver resolves (and,
    for a mutant, take voice_dp.v from `rtl_dir`). Restored on exit; the driver
    itself is not edited."""
    orig = mod.resolve_sources

    def with_monitor(_rtl_dir=None, voice_only=False):
        return list(orig(rtl_dir or _rtl_dir, voice_only)) + [(os.path.basename(path), path)]
    mod.resolve_sources = with_monitor
    try:
        yield
    finally:
        mod.resolve_sources = orig


def run_spi(scenario, *, osc2x, filter2x, pulse2x, inject, outdir, short, rtl_dir=None):
    cmds, tail, meta = SPI_SCENARIOS[scenario](short)
    os.makedirs(outdir, exist_ok=True)
    vst.write_cmds(os.path.join(outdir, "top_bx_cmds.txt"), cmds)
    defines = (["VOICE_OSC_2X"] if osc2x else []) + (["VOICE_FILTER_2X"] if filter2x else []) \
        + (["VOICE_PULSE_2X"] if pulse2x else [])
    if inject:
        defines.append(f"INJECT_BUG_{inject}")
    print(f"verify_deadline: {scenario}: {len(cmds)} writes over the SPI pins "
          f"({sum(1 for c in cmds if c[2] == SEC_V)} voice, {sum(1 for c in cmds if c[2] == SEC_D)} drum), "
          f"{tail} frames after the last; defines {', '.join(defines) or '(none)'}")
    with monitor_attached(vst, MON_TOP, rtl_dir):
        out = vst.simulate(defines, outdir, tail, rtl_dir=rtl_dir)
    if out is None:
        return None
    files = dict(i2s=out["i2s"], wrs=out["wrs"], sched=out["wrs"] + ".sched")
    res = evaluate_spi(files, cmds, tail, meta, osc2x=osc2x, filter2x=filter2x, pulse2x=pulse2x,
                       bench_report=out["report"])
    res.update(defines=defines, sources=out["sources"])
    return res


def trace_facts(rows):
    """The facts the bench prints, re-derived from the schedule trace (so a
    retained capture can be re-judged without the simulator's stdout)."""
    use = [r for r in rows if r["frame"] >= 1]
    return dict(busy_at_tick=sum(r["busy_at_tick"] for r in use),
                overrun=int(any(r["busy_at_tick"] for r in use)),
                frames_no_sample=sum(1 for r in use if r["strobe"] < 0),
                worst_strobe_cycle=max((r["strobe"] for r in use), default=-1))


def evaluate_spi(files, cmds, tail, meta, *, osc2x, filter2x, pulse2x, bench_report=None,
                 recorded_overflow=None):
    """Judge one SPI capture from its FILES: the pin-side write log, the decoded
    I2S periods and the schedule trace. Used live (bench_report = the bench's
    stdout) and on a retained capture (bench_report None: the bench-only fact,
    link overflow, is taken from the run's own record and labelled so)."""
    res = dict(bench="tb_top_bx (SPI pins)", report=list(bench_report or []), sched=files["sched"],
               meta=meta, cmds=len(cmds), evidence=[])
    rows, sched_problems = read_sched(files["sched"]) if os.path.exists(files["sched"]) \
        else ([], [f"no schedule record at {files['sched']}"])
    res["sched_rows"], res["evidence"] = rows, list(sched_problems)
    tf = trace_facts(rows)
    if bench_report is not None:
        rep = "\n".join(bench_report)
        mb, ms = vst.RE_BUSY.search(rep), vst.RE_STRB.search(rep)
        if not mb or not ms:
            res["refused"] = "the bench did not report its frame budget"
            return res
        res["busy_at_tick"], res["overrun"], res["overflow"] = (int(x) for x in mb.groups())
        res["strobed"], res["frames_no_sample"], res["worst_strobe_cycle"] = (int(x) for x in ms.groups())
        if (res["overrun"] != 0) != (tf["overrun"] != 0):
            res["evidence"].append(f"bench overrun {res['overrun']} disagrees with the trace ({tf['overrun']})")
    else:
        res.update(tf)
        res["overflow"] = recorded_overflow
        res["facts_source"] = "schedule trace; overflow from the run record"
    wr = vst.rows(files["wrs"])
    bad = sum(1 for want, got in zip(cmds, wr)
              if (int(got[1]), int(got[2]), int(got[3]), int(got[4])) != (want[1], want[2], want[3], want[4] & 0xFFFFFFFF))
    pred_bad = sum(1 for g in wr if len(g) <= 5 or int(g[5]) < 0 or int(g[5]) != int(g[0]))
    res.update(writes_sent=len(cmds), writes_seen=len(wr), writes_bad=bad, frame_pred_bad=pred_bad)
    if not wr:
        res["evidence"].append("no writes reached the register port")
        return res
    model_writes = [(int(g[5]), int(g[1]), int(g[2]), int(g[3]), int(g[4])) for g in wr]
    n = max(f for f, *_ in model_writes) + tail + 1
    required = n - I2S_DRAIN                      # periods 0 .. required-1, every one compared
    i2s = vst.rows(files["i2s"]) if os.path.exists(files["i2s"]) else []
    try:
        idx = [int(r[0]) for r in i2s]
    except (ValueError, IndexError):
        idx = []
        res["evidence"].append("an I2S row is malformed or undefined")
    res["evidence"] += i2s_completeness(idx, required)
    if len(rows) < len(idx):
        res["evidence"].append(f"schedule trace has {len(rows)} frames for {len(idx)} decoded periods")
    res.update(periods_required=required, periods_decoded=len(idx), n_model=n)
    if res["evidence"]:
        return res                                # no verdict: nothing is compared
    m = stm.SynthTopModel(oversample_2x=osc2x, filter_2x=filter2x, pulse_2x=pulse2x).run(model_writes, n)
    mism = swap = width = compared = 0
    first = None
    for r in i2s:
        try:
            p, left, right, nbl, nbr = (int(x) for x in r[:5])
        except ValueError:
            mism += 1; continue
        if p >= required:
            continue
        compared += 1
        if nbl != 32 or nbr != 32: width += 1
        if left != int(m["i2s"][p]):
            mism += 1
            if first is None: first = (p, int(m["i2s"][p]), left)
        if right != left: swap += 1
    if compared != required and not any("I2S" in e for e in res["evidence"]):
        res["evidence"].append(f"{compared} periods compared, {required} required")
    res.update(periods=compared, periods_required=required, periods_decoded=len(idx),
               wire_mismatch=mism, swap=swap, width=width,
               first_mismatch=first, model_peak=int(np.abs(m["sample"]).max()),
               model_writes=model_writes, n_model=n)
    res["coverage"] = coverage(image_timeline(model_writes, n), pulse2x)
    return res


# ---- the Arty wrapper path: tb_uart_bx + monitor ------------------------------------
def arty_items():
    """UART-only control of the Arty wrapper: the stress patch as a live boot
    image, then due-scheduled note changes, drum strikes and control writes
    fired BY THE DEVICE during playback, plus live writes interleaved."""
    regs = vf.VoiceFx.patch_regs(waves=("saw", "saw", "saw"), detune=(0.0, 0.1, 7.0),
                                 mix=(1.0, 0.8, 0.7), noise=0.3, nsel=1, cutoff=(200, 12000),
                                 q=0.9, drive=1.6, amp=(0.002, 0.2, 0.8, 0.1),
                                 fenv=(0.001, 0.2, 0.5, 0.1), track=0.5, vol=0.45, glide_s=0.2,
                                 mod_mix=0.5, mod_wheel=1.0, osc_mod=True, filt_mod=True,
                                 osc3_ctl=True)
    items = [("write", *w) for w in image_writes(regs, dvol=dx.accent_reg(0.3), bvol=dx.accent_reg(0.3))]
    ev = []
    f = 0
    def at(df, writes):
        nonlocal f
        f += df
        for i, w in enumerate(writes):
            ev.append(("event", f + i, *w))      # one per frame: two UART slots, dues ordered
        f += len(writes)
    at(0, note_writes(84, regs, jump=True, gate="on"))
    at(3, [(0, SEC_D, dx.A_STOPS, (1 << dx.N_STOPS) - 1), (0, SEC_D, dx.A_STOPS, 0)])
    at(40, note_writes(96, regs, jump=False, gate=None))
    at(40, [(0, SEC_V, stm.A_ROUTE, 1), (0, SEC_V, stm.A_DCUT, 600), (0, SEC_V, stm.A_K, 60000)])
    at(20, [(0, SEC_D, dx.A_STOPS, (1 << dx.N_STOPS) - 1), (0, SEC_D, dx.A_STOPS, 0)])
    at(40, note_writes(72, regs, jump=False, gate="trig"))
    at(40, [(0, SEC_V, stm.A_WAVE + 1, vf.WAVE_CODE["pulse29"]), (0, SEC_V, stm.A_MWHEEL, 20000)])
    at(40, note_writes(108, regs, jump=True, gate=None))
    at(40, [(0, SEC_V, stm.A_WAVE + 1, vf.WAVE_CODE["saw"]), (0, SEC_V, stm.A_GATE_OFF, 0)])
    at(40, note_writes(100, regs, jump=True, gate="on"))
    items += ev
    items += [("write", 0, SEC_V, stm.A_CUT_HI, 8000), ("write", 0, SEC_V, stm.A_VOL, 18000)]  # live
    items.append(("wait", 400))
    return items, regs


def run_arty(*, inject, outdir, rtl_dir=None, pulse2x=False):
    import verify_uart_bridge as vub
    if pulse2x:
        # R2 (#333): the Arty wrapper in the PULSE2X=1 configuration -- the
        # bench's defines and its model both follow vub.CONFIG
        with vub.with_config(PULSE2X=1):
            return run_arty(inject=inject, outdir=outdir, rtl_dir=rtl_dir)
    items, regs = arty_items()
    vub.SCENARIOS["deadline-arty"] = lambda: (items, {"tail": 200})
    print(f"verify_deadline: arty-uart: {sum(1 for i in items if i[0] == 'write')} live writes, "
          f"{sum(1 for i in items if i[0] == 'event')} device-scheduled events over the UART pin; "
          f"wrapper fpga/rtl/arty_a7_top.v, configuration {vub.CONFIG}")
    cwd = os.getcwd()
    os.chdir(HERE)                    # the monitor's `include resolves from rtl-sketch
    try:
        with monitor_attached(vub.top, MON_ARTY, rtl_dir):
            run = vub.simulate("deadline-arty", inject, outdir)
    finally:
        os.chdir(cwd)
    if run is None:
        return None
    return evaluate_arty(run, regs)


def evaluate_arty(run, regs):
    """Judge one Arty-wrapper capture: fpga/verify_uart_bridge.py's own contract
    and model comparison, plus the completeness it does not check -- every
    period of the model interval it compares must have been decoded, once, in
    order."""
    import verify_uart_bridge as vub
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        ok, comp, detail = vub.analyze(run)
    res = dict(bench="tb_uart_bx (Arty wrapper, UART pins)", report=run["report"],
               defines=run["defines"], sched=run["files"]["wrs"] + ".sched",
               meta=dict(regs=regs, claim="three_2x_audible", drums=True), uart_ok=ok,
               uart_detail=detail, evidence=[])
    for k in ("busy_at_tick", "overrun", "overflow", "frames_no_sample", "worst_strobe_cycle",
              "wire_mismatch", "swap", "width", "writes_bad", "frame_pred_bad", "frame_no_pred",
              "collisions", "periods", "writes_seen", "writes_sent", "core_bad"):
        res[k] = comp.get(k)
    rows, problems = read_sched(res["sched"]) if os.path.exists(res["sched"]) \
        else ([], [f"no schedule record at {res['sched']}"])
    res["sched_rows"], res["evidence"] = rows, list(problems)
    # the interval analyze() compares, re-derived from the same contract it uses
    segs = [(int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4)))
            for m in vub.RE_SEG.finditer("\n".join(run["report"]))]
    if len(segs) != 1 or run["reset_frames"]:
        res["evidence"].append(f"expected one segment and no reset, got {len(segs)} / {run['reset_frames']}")
        return res
    items = [it for body in run["bodies"] for it in body]
    rows_flat = [r for rows_ in run["planned"] for r in rows_]
    expected = vub.expected_execution(items, rows_flat)
    origin = segs[0][1] >> 8
    n = max(e[0] - origin for e in expected) + run.get("model_tail", 600)
    p0 = segs[0][2]
    i2s = vub._rows(run["files"]["i2s"]) if os.path.exists(run["files"]["i2s"]) else []
    try:
        idx = [int(r[0]) for r in i2s]
    except (ValueError, IndexError):
        idx = []
        res["evidence"].append("an I2S row is malformed or undefined")
    res["evidence"] += i2s_completeness(idx, p0 + n)
    if comp.get("periods") != n:
        res["evidence"].append(f"{comp.get('periods')} periods compared, {n} required")
    if len(rows) < len(idx):
        res["evidence"].append(f"schedule trace has {len(rows)} frames for {len(idx)} decoded periods")
    res.update(periods_required=n, periods_decoded=len(idx), coverage=None)
    return res


def arty_run_from_capture(outdir, inject=None):
    """Rebuild verify_uart_bridge's run dict for a RETAINED capture: the plan is
    re-derived from the same items and must reproduce the capture's own
    uart_cmds.txt byte for byte, or the capture is not this scenario's."""
    import verify_uart_bridge as vub
    items, regs = arty_items()
    bodies, planned, reset_frames = vub._lay_out(items)
    probe = os.path.join(outdir, ".uart_cmds.reanalysis")
    vub.build_cmd_file(planned, reset_frames, probe)
    same = open(probe, "rb").read() == open(os.path.join(outdir, "uart_cmds.txt"), "rb").read()
    os.remove(probe)
    if not same:
        return None, regs
    last_due = max([r.due for rows in planned for r in rows if r.due >= 0] + [0])
    report = [ln for ln in open(os.path.join(outdir, "transcript.txt")).read().splitlines() if ln]
    files = {k: os.path.join(outdir, f"uart_{k}.txt") for k in ("i2s", "wrs", "txd", "samp")}
    return dict(outdir=outdir, items=items, bodies=bodies, planned=planned,
                reset_frames=reset_frames, report=report, files=files,
                scenario="deadline-arty", inject=inject,
                defines=["VOICE_OSC_2X", "VOICE_FILTER_2X"]), regs


# ---- verdict ---------------------------------------------------------------------
def verdict(res, sched, go_cycle, claim_min=100):
    """(status, reasons, deadline_failed)."""
    reasons, deadline = [], []
    if res.get("evidence"):
        return 2, ["NO VERDICT -- evidence incomplete: " + "; ".join(res["evidence"][:4])], False
    if sched["frames"] < 10:
        return 2, [f"REFUSED -- only {sched['frames']} frames in the schedule record"], False
    if sched["bad_go"]:
        return 2, [f"REFUSED -- go not at cycle {go_cycle} in {sched['bad_go']} frame(s)"], False
    cov = res.get("coverage")
    if cov is not None:
        need = {"three_2x_saws": "three_saws_gate_on",
                "three_2x_audible": "three_2x_audible_gate_on"}[res["meta"]["claim"]]
        if cov.get(need, 0) < claim_min:
            return 2, [f"REFUSED -- the stimulus reached '{need}' in {cov.get(need, 0)} frames "
                       f"(< {claim_min}): it does not cover the configuration it claims"], False
        if res["meta"]["drums"] and cov.get("three_2x_audible_with_strike", 0) < 3:
            return 2, ["REFUSED -- drums were never struck while three 2x oscillators sounded"], False
    if sched["missed"]:
        deadline.append(f"{sched['missed']} missed frame(s), first {sched['missed_frames'][:5]}")
    if res.get("busy_at_tick"):
        deadline.append(f"datapath busy at {res['busy_at_tick']} tick(s)")
    if res.get("overrun"):
        deadline.append("sticky overrun flag set")
    if res.get("frames_no_sample"):
        deadline.append(f"{res['frames_no_sample']} frame(s) with no sample")
    if sched["writes_in_compute"] or sched["frames_with_write_after_go"]:
        reasons.append(f"{sched['writes_in_compute']} write(s) during computation, "
                       f"{sched['frames_with_write_after_go']} frame(s) with a write at/after go")
    for k in ("overflow", "wire_mismatch", "swap", "width", "writes_bad", "frame_pred_bad",
              "frame_no_pred", "collisions", "core_bad"):
        if res.get(k):
            reasons.append(f"{k} {res[k]}")
    if res.get("writes_seen") is not None and res.get("writes_sent") is not None \
            and res["writes_seen"] != res["writes_sent"]:
        reasons.append(f"{res['writes_seen']} of {res['writes_sent']} writes reached the port")
    if "uart_ok" in res and not res["uart_ok"] and not deadline:
        reasons.append("UART contract check failed: " + "; ".join(res["uart_detail"][:3]))
    if deadline or reasons:
        return 1, deadline + reasons, bool(deadline)
    return 0, [], False


def provenance(defines):
    files = {n: hashlib.sha256(open(os.path.join(HERE, n), "rb").read()).hexdigest()[:12]
             for n in list(vst.SRCS) + ["tb_top_bx.v", "tb_uart_bx.v", "uart_bridge.v",
                                        "deadline_mon.vh", "deadline_mon_top.v", "deadline_mon_arty.v"]}
    files["fpga/rtl/arty_a7_top.v"] = hashlib.sha256(
        open(os.path.join(ROOT, "fpga/rtl/arty_a7_top.v"), "rb").read()).hexdigest()[:12]
    pv = vst.provenance([])
    return dict(commit=pv["commit"], files=files, generated=pv["generated"], defines=defines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scenario", choices=sorted(SPI_SCENARIOS) + ["arty-uart"])
    ap.add_argument("--no-osc2x", action="store_true", help="legacy single-rate oscillators")
    ap.add_argument("--no-filter2x", action="store_true")
    ap.add_argument("--pulse2x", action="store_true")
    ap.add_argument("--inject", default=None, help="compile with -DINJECT_BUG_<NAME>")
    ap.add_argument("--mutant", default=None,
                    help="late:N (the late-completion control: N stall cycles), full2xwin "
                         "(R1's window loop for 2x oscillators, the pre-#333 reference), "
                         "fullsharkwin (both sides of overlapping shark windows) or "
                         "skipallwin (the negative control); generated from voice_dp.v at "
                         "run time")
    ap.add_argument("--write-mutant", default=None, metavar="SPEC",
                    help="only write the mutant voice_dp.v under --outdir and print its path")
    ap.add_argument("--analyse-capture", default=None, metavar="DIR",
                    help="re-judge a RETAINED capture (no simulation); needs --record, the run's "
                         "own JSON, from which scenario, flags and controls are taken")
    ap.add_argument("--record", default=None, metavar="JSON")
    ap.add_argument("--expect-fail", action="store_true")
    ap.add_argument("--short", action="store_true")
    ap.add_argument("--outdir", default=None)
    ap.add_argument("--json", default=None)
    a = ap.parse_args(argv)
    capture = None
    if a.analyse_capture:
        if not a.record:
            ap.error("--analyse-capture needs --record")
        capture = json.load(open(a.record))
        a.scenario, a.inject, a.mutant = capture["scenario"], capture.get("inject"), capture.get("mutant")
        a.pulse2x = bool(capture["configuration"]["PULSE2X"])
        a.no_osc2x = not capture["configuration"]["OSC2X"]
        a.no_filter2x = not capture["configuration"]["FILTER2X"]
    osc2x, filter2x = not a.no_osc2x, not a.no_filter2x
    if not a.scenario and not a.write_mutant:
        ap.error("--scenario is required")
    go = chip_go_cycle()
    if a.write_mutant:
        d = make_mutant(a.write_mutant, os.path.abspath(a.outdir or os.path.join(HERE, "build", "deadline")))
        print(os.path.join(d, "voice_dp.v"))
        return 0
    tag = a.scenario + ("-p2x" if a.pulse2x else "") + (f"-{a.inject}" if a.inject else "") \
        + (f"-{a.mutant.replace(':', '')}" if a.mutant else "")
    outdir = os.path.abspath(a.outdir or os.path.join(HERE, "build", "deadline", tag))
    if capture is not None:
        res = analyse_capture(os.path.abspath(a.analyse_capture), capture, a)
        if res is None:
            return _exit(2, a)
    elif a.scenario == "arty-uart":
        if a.no_osc2x or a.no_filter2x:
            print("verify_deadline: REFUSED -- arty-uart runs OSC2X=1 FILTER2X=1 (the Arty "
                  "images), with PULSE2X=0 (R1) or --pulse2x (the R2 candidate)"); return 2
        rtl_dir = make_mutant(a.mutant, outdir) if a.mutant else None
        res = run_arty(inject=a.inject, outdir=outdir, rtl_dir=rtl_dir, pulse2x=a.pulse2x)
    else:
        rtl_dir = make_mutant(a.mutant, outdir) if a.mutant else None
        res = run_spi(a.scenario, osc2x=osc2x, filter2x=filter2x, pulse2x=a.pulse2x,
                      inject=a.inject, outdir=outdir, short=a.short, rtl_dir=rtl_dir)
    if res is None:
        print("verify_deadline: REFUSED -- the simulation did not run"); return _exit(2, a)
    for ln in res["report"]:
        print("  sim: " + ln)
    if "refused" in res:
        print(f"verify_deadline: REFUSED -- {res['refused']}"); return _exit(2, a)
    rows = res.get("sched_rows", [])
    sched = analyse_sched(rows, go)
    status, reasons, deadline_failed = verdict(res, sched, go)
    cfg = dict(OSC2X=int(osc2x), FILTER2X=int(filter2x), PULSE2X=int(a.pulse2x))
    print(f"verify_deadline: configuration {cfg}; bench {res['bench']}; go at cycle {go} (synth_top GO_CYCLE)")
    print(f"verify_deadline: {sched['frames']} frames scheduled; missed {sched['missed']}; "
          f"sticky overrun {res.get('overrun')}; busy at tick {res.get('busy_at_tick')}; "
          f"link overflow {res.get('overflow')}")
    print(f"verify_deadline: WORST SLACK sample {sched['worst_sample_slack']} cycles "
          f"(strobe cycles {sched['strobe_range']}, deadline 254); voice busy {sched['worst_busy_slack']} "
          f"(deadline 255); drum busy {sched['worst_drum_slack']}")
    print(f"verify_deadline: voice starts at cycle(s) {sched['voice_start'][:4]}, drum at "
          f"{sched['drum_start'][:4]}; writes in cycles {sched['write_cycles']} (max "
          f"{sched['max_writes_per_frame']} per frame), {sched['writes_in_compute']} during computation")
    print(f"verify_deadline: max per-frame waits: reciprocal {sched['max_rwait']}, 2x bank "
          f"{sched['max_oscwait']}, drum handshake {sched['max_dwait']} cycles; max active PolyBLEP "
          f"windows {sched['max_active_windows']}; cost model {sched['cost_model']}")
    for r in sched["worst_frames"][:3]:
        print(f"  worst frame {r['frame']}: strobe {r['strobe']} (slack {r['sample_slack']}), voice "
              f"{r['v_start']}..{r['v_last']}, drum {r['d_start']}..{r['d_last']}, waits r/osc/d/y "
              f"{r['rwait']}/{r['oscwait']}/{r['dwait']}/{r['ywait']}, windows {r['w1']}/{r['win']}, "
              f"im1 {r['im1']}, sk {r['sk']}")
    if res.get("coverage") is not None:
        print(f"verify_deadline: coverage (frames): {res['coverage']}")
    print(f"verify_deadline: I2S: {res.get('periods')} of {res.get('periods_required')} required periods "
          f"compared ({res.get('periods_decoded')} decoded), {res.get('wire_mismatch')} differ from "
          f"the model; L!=R {res.get('swap')}; bad width {res.get('width')}; writes "
          f"{res.get('writes_seen')}/{res.get('writes_sent')}, corrupted {res.get('writes_bad')}, "
          f"off-prediction {res.get('frame_pred_bad')}")
    word = {0: "PASS", 1: "FAIL", 2: "REFUSED"}[status]
    print(f"verify_deadline: {word}" + (" -- " + "; ".join(reasons) if reasons else
                                        f" -- zero missed frames, worst sample slack "
                                        f"{sched['worst_sample_slack']} cycles, I2S identical to the model"))
    if a.json:
        rec = dict(scenario=a.scenario, configuration=cfg, bench=res["bench"], go_cycle=go,
                   inject=a.inject, mutant=a.mutant, status=word, reasons=reasons,
                   deadline_failed=deadline_failed,
                   schedule={k: v for k, v in sched.items()},
                   analysis_version=ANALYSIS_VERSION, evidence_problems=res.get("evidence"),
                   facts={k: res.get(k) for k in ("busy_at_tick", "overrun", "overflow",
                                                  "frames_no_sample", "worst_strobe_cycle",
                                                  "periods", "periods_required", "periods_decoded",
                                                  "wire_mismatch", "swap", "width",
                                                  "writes_sent", "writes_seen", "writes_bad",
                                                  "frame_pred_bad", "collisions", "model_peak")},
                   coverage=res.get("coverage"),
                   provenance=(capture or {}).get("provenance") if capture else provenance(res["defines"]))
        if capture is not None:
            rec["reanalysis"] = dict(analysis_version=ANALYSIS_VERSION, capture_dir=a.analyse_capture,
                                     capture_sha256=res.get("capture_sha256"),
                                     original_record=a.record, original_status=capture.get("status"),
                                     original_analysis_version=capture.get("analysis_version", 1),
                                     facts_source=res.get("facts_source"),
                                     note="re-judged from retained files; no simulation. provenance is "
                                          "the ORIGINAL run's identity")
        os.makedirs(os.path.dirname(os.path.abspath(a.json)), exist_ok=True)
        with open(a.json, "w") as fh:
            json.dump(rec, fh, indent=1, default=str)
    if a.expect_fail:
        if status == 1 and deadline_failed:
            print(f"verify_deadline: negative control {a.inject or a.mutant} CAUGHT by the deadline check")
            return 0
        print(f"verify_deadline: NEGATIVE CONTROL NOT CAUGHT FOR ITS REASON (status {word}, "
              f"deadline failed {deadline_failed})")
        return 1 if status == 0 else 2 if status == 2 else 1
    return status


def analyse_capture(d, record, a):
    """Re-judge a retained capture directory from its files alone."""
    import glob
    def sha(f):
        return hashlib.sha256(open(f, "rb").read()).hexdigest()
    if a.scenario == "arty-uart":
        import verify_uart_bridge as vub
        run, regs = arty_run_from_capture(d, a.inject)
        if run is None:
            print(f"verify_deadline: REFUSED -- {d}/uart_cmds.txt is not this scenario's plan"); return None
        with vub.with_config(PULSE2X=int(a.pulse2x)):     # the capture's own configuration
            res = evaluate_arty(run, regs)
        names = ["uart_cmds.txt", "transcript.txt", "uart_i2s.txt", "uart_wrs.txt", "uart_wrs.txt.sched",
                 "uart_txd.txt", "uart_samp.txt"]
    else:
        cmds, tail, meta = SPI_SCENARIOS[a.scenario](a.short)
        probe = os.path.join(d, ".cmds.reanalysis")
        vst.write_cmds(probe, cmds)
        same = open(probe, "rb").read() == open(os.path.join(d, "top_bx_cmds.txt"), "rb").read()
        os.remove(probe)
        if not same:
            print(f"verify_deadline: REFUSED -- {d}/top_bx_cmds.txt is not this scenario's stimulus"); return None
        pick = lambda pat: (sorted(glob.glob(os.path.join(d, pat))) or [os.path.join(d, pat)])[0]
        wrs = [f for f in glob.glob(os.path.join(d, "top_wrs_*.txt"))]
        if len(wrs) != 1:
            print(f"verify_deadline: REFUSED -- {len(wrs)} write logs in {d}"); return None
        files = dict(i2s=pick("top_i2s_*.txt"), wrs=wrs[0], sched=wrs[0] + ".sched")
        res = evaluate_spi(files, cmds, tail, meta, osc2x=not a.no_osc2x, filter2x=not a.no_filter2x,
                           pulse2x=a.pulse2x, bench_report=None,
                           recorded_overflow=record.get("facts", {}).get("overflow"))
        names = ["top_bx_cmds.txt"] + [os.path.basename(files[k]) for k in ("i2s", "wrs", "sched")]
    res["capture_sha256"] = {n: sha(os.path.join(d, n)) for n in names if os.path.exists(os.path.join(d, n))}
    res["defines"] = record.get("provenance", {}).get("defines", [])
    return res


def _exit(st, a):
    if a.expect_fail:
        print(f"verify_deadline: NEGATIVE CONTROL NOT CAUGHT (status {st})")
    return st


if __name__ == "__main__":
    sys.exit(main())
