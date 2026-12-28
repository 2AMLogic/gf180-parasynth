#!/usr/bin/env python3
"""Bit-exact verification of the WHOLE CHIP, at its pins, against
model/synth_top_model.py.

    .venv/bin/python rtl-sketch/verify_synth_top.py

What it does:

  1. builds a write stream -- the voice's patch image (model/voice_fx.py's own
     conversion), the reference drum kit (model/drums_fx.py's kit_808, contract
     Appendix G), then notes, drum hits, a retune while a body rings, ROUTE
     switched to the drum filter mid-run, and a volume change;
  2. runs tb_top_bx.v, which sends every one of those over the SPI PINS as
     48-bit DR 0007 revision 2 frames, reports which frame each write landed
     in, and decodes the I2S wire the way a DAC does -- from BCLK, LRCLK and
     SDATA only, never from inside the DUT;
  3. runs the model on the writes at the frames PREDICTED FROM THE PIN, after
     checking each one arrived with its payload intact, in order, and in the
     frame the prediction named;
  4. compares THE DECODED I2S WORDS against the MODEL, with no tolerance.

The model is driven by the frames PREDICTED FROM THE CS_N PIN (the acceptance
cycle is the pin edge plus DR 0007 section 5's three synchroniser cycles, and
a write received during frame f applies at the start of f+1), and the chip is
separately required to agree with that prediction. Driving the model with the
frame the CHIP reported would have been self-referential: a link that delayed
every write by a frame would move the model with it and no comparison could
see it. `LAST` records what any failure actually was, so a caller can check
that a negative control failed for the reason it was recorded to fail for and
not for some other one.

Point 4 is the whole point. rtl-sketch/tb_synth_top.v compares the I2S stream
against `dut.sample` -- the DUT's own output -- which is circular and cannot
detect a bit shift, a channel swap or a wrong D. The comparison here is
against a number the chip had no part in producing.

Exit status, as verify_ladder.py: 0 identical, 1 differed, 2 did not run.

WHAT THE STIMULUS COVERS, and why each case is here. These are the joins, not
the blocks; every one of them can be wrong while `verify_voice`, `verify_drums`
and `verify_modal` are all green, because none of those three can see the join.

  1. every sound through its REGISTER INTERFACE -- all eleven circuits struck
     one at a time from the STOPS register, and all five shared circuits
     switched to their second sound with `drums_fx.preset_writes`. Sixteen
     sounds, not eight, and not one of them poked into internal state;
  2. repeated triggers and the exclusive pairs -- a circuit re-struck on
     consecutive frames, and a paired circuit retuned WHILE it rings and struck
     again, which is the case where one circuit cannot sound twice at once;
  3. simultaneous loud hits -- every accent at full scale, both drum gains at
     65535 and every stop in one frame, which is the only thing the master
     clamp exists for. The run REFUSES unless the model actually reached the
     rail, because a headroom case that never clipped is not a headroom case;
  4. reset during activity -- the drum page's RESET (0xFF) with the kit ringing
     and the voice page's RESET (0x23) under a held note, each followed
     immediately by more writes, which must still arrive: the datapath resets
     must not touch the link (DR 0007 section 4);
  5. the handshake -- `drum_done` must name THIS frame's buses. Two negative
     controls in synth_top.v cover it: DRUM_BUS_STALE (the mix takes the
     previous frame's buses) and DRUM_DONE_NOWAIT (the handshake removed). A
     mix that is one frame stale produces entirely plausible audio;
  6. the deadline and the format -- both datapaths must be idle at the tick,
     `overrun` and the link's `overflow` must never set, a sample must be
     strobed in every frame, and every I2S slot must be 32 BCLK. These are
     ASSERTED here from the bench's own report, not merely printed.

Exit status, as verify_ladder.py: 0 identical, 1 differed, 2 did not run --
which includes REFUSED: a stimulus that did not reach a case it claims to cover
is a broken instrument, and is reported as one rather than as a pass.

  --inject NAME   compile with -DINJECT_BUG_<NAME>. Controls that must turn
                  this red: VOICE_MASTER_PRESHIFT (each product floored before
                  the sum instead of contract 12's single shift),
                  VOICE_DRUM_CLAMP16 (the drum buses clipped to 16 bits before
                  their gains), VOICE_OUT_SAT (no rail), I2S_SHIFT (the wire
                  one bit late), I2S_SWAP (channels swapped), I2S_DELAY (the
                  sample sent a period late, D = 2), SPI_ADDR7, SPI_DATA24,
                  SPI_NOSEC, SPI_DRAIN_LATE, VOICE_MIX_SAT, MODAL_NUM_HOLD,
                  DRUM_ENV_FLOOR, DRUM_LFSR_TAP,
                  DRUM_RESET_ALIAS (revision 8's address collision),
                  DRUM_STOPS8 (revision 8's eight-bit stop field: the three
                  circuits revision 10 added go silent), DRUM_BUS_STALE and
                  DRUM_DONE_NOWAIT (the handshake, case 5 above)
  --rtl DIR       take any of this chip's sources that DIR holds from there
                  instead of from rtl-sketch/. This is the START-RED path of
                  docs/verification-rules.md 1: point it at a PRE-INTEGRATION
                  drum section and watch this bench fail. Files DIR does not
                  hold still come from rtl-sketch/, so a directory holding
                  synth_top.v, drum_regs.v, drum_kit.v and drum_dp.v swaps
                  exactly the drum section and nothing else.
  --expect-fail   exit 0 only if the comparison gave 1
  --short         a third of the stimulus
  --voice-only    build the voice alone: rtl-sketch/synth_top_voice.v, generated
                  from synth_top.v by tools/gen_synth_top_voice.py with the drum
                  section removed (issue #1049) -- the top the ORFS flow
                  synthesises with VOICE_ONLY=1. No drum source is compiled; the
                  two drum buses are zero and the drum input is always ready.
                  Outputs go to their own files (*_voice_only.txt). A stimulus
                  that writes the drum page is REFUSED, because the voice alone
                  cannot play it. The negative control for "the kit is gone" is
                  --inject DRUMS_ABSENT: it selects this top under a stimulus the
                  joined chip passes, and so sits behind that clean run. Two further
                  controls live in synth_top_voice.v: DRUM_READY_STALL (the drum
                  input never ready: the master mix waits for a section that is
                  not there -- must fail the frame budget) and VOICE_SILENT (a
                  note is driven and the wire carries silence -- must fail the
                  comparison)
  --frames N      override the run length
  --ensemble CASE a scorecard Ensemble case (E1A, E1B, E2A): the case's bass
                  line on the voice AND its 808 groove on the drum section for
                  the whole phrase, which is the only stimulus here where both
                  datapaths carry signal at once through the master mix.
                  --ensemble-part selects which part of run_case's own
                  decomposition this run is (mix / voice / drum-mix / body /
                  stop:<NAME>) and --schedule-out records the pin-predicted
                  register schedule its onsets are measured against.
                  tools/score_ensemble_i2s.py drives every part and scores it.
"""
from __future__ import annotations
import argparse, json, math, os, re, subprocess, sys
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "model"))
sys.path.insert(0, os.path.join(ROOT, "audition"))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import hashlib
import shutil
import numpy as np
import i2s_artifact
import voice_fx as vf
import drums_fx as dx
import synth_top_model as stm
import tb_top_bx_timing as link
from verify_ladder import tool

SEC_V, SEC_D = 0, 1
A = stm
WAVE_CODE = dict(saw=0, square=1, pulse25=2, tri=3, sine=4,
                 shark=5, revsaw=6, pulse29=7, pulse15=8)
SRCS = ("synth_top.v", "voice_dp.v", "spi_ctl.v", "drum_regs.v", "drum_kit.v",
        "drum_dp.v", "modal_dp.v", "i2s_tx.v", "ladder_dp_n.v", "recip_div.v",
        "osc_2x_saw_bank.v", "osc_2x_saw_path.v", "polyblep_saw_pair.v",
        "osc_substep_pair.v", "decimate_2x_tm_sym.v", "rate_conv_2x.v")
# The voice alone (issue #1049, --voice-only): the same files pnr/orfs/synth_top/
# config.mk lists under VOICE_ONLY=1, and NOT a member of SRCS -- SRCS is what
# fpga/build_arty.py compiles and binds, and synth_top_voice.v is not in the Arty
# image. test_voice_only_fit.py holds the two lists equal.
VOICE_ONLY_SRCS = ("synth_top_voice.v", "spi_ctl.v", "voice_dp.v", "recip_div.v", "ladder_dp_n.v",
                   "i2s_tx.v", "osc_2x_saw_bank.v", "osc_2x_saw_path.v", "polyblep_saw_pair.v",
                   "osc_substep_pair.v", "decimate_2x_tm_sym.v", "rate_conv_2x.v")


def _voice_image(put, regs):
    """The voice's patch image and the reference drum gains, back to back --
    the MCU's boot-time load, shared by every stimulus that plays the voice."""
    for k, s_ in enumerate(regs["waves"]):  put(0, 0, SEC_V, A.A_WAVE + k, WAVE_CODE[s_])
    for base, key in ((A.A_AMP, "amp"), (A.A_FILT, "fenv")):
        for j, v in enumerate(regs[key]):   put(0, 0, SEC_V, base + j, v)
    for nm, key in (("A_CUT_LO", "cut_lo"), ("A_CUT_HI", "cut_hi"), ("A_K", "k"),
                    ("A_GAIN", "gain"), ("A_OGAIN", "ogain"), ("A_GLIDE", "glide")):
        put(0, 0, SEC_V, getattr(A, nm), regs[key])
    put(0, 0, SEC_V, A.A_VOL,  regs["vol"])
    put(0, 0, SEC_V, A.A_DVOL, dx.accent_reg(0.45))          # DR 0005's reference drum gains
    put(0, 0, SEC_V, A.A_BVOL, dx.accent_reg(0.45))
    put(0, 0, SEC_V, A.A_DCUT, 1800)
    put(0, 0, SEC_V, A.A_DK,     regs["k"])
    put(0, 0, SEC_V, A.A_DGAIN,  regs["gain"])
    put(0, 0, SEC_V, A.A_DOGAIN, regs["ogain"])
    for k, v in enumerate(vf.VoiceFx.note_incs(45, regs["detune"])):
        put(0, 1, SEC_V, A.A_INC + k, v)                     # flag = jump
    put(0, 0, SEC_V, A.A_TRACK, vf.VoiceFx.note_track(45, regs["track"]))
    for k, g in enumerate(regs["weights"]): put(0, 0, SEC_V, A.A_W + k, g)


def script(short: bool = False):
    """(wait_frames, flag, sec, addr, data) in send order, the frames to run
    after the last write, and a COVERAGE claim -- what this stimulus says it
    reaches, checked in main() against the model rather than assumed.
    `wait_frames` is how many frame ticks the bench waits before starting that
    transaction; the frame a write LANDS in is the link's business and comes
    back from the bench."""
    S = 0.35 if short else 1.0
    regs = vf.VoiceFx.patch_regs()
    w = []
    def put(wait, flag, sec, addr, data): w.append((wait, flag, sec, addr, data))

    # ---- 1. the voice image, back to back (the MCU's boot-time patch load) ----
    _voice_image(put, regs)

    # ---- 2. the drum image: the reference kit, plus an accent of 1.0 per stop ----
    for a, v in dx.kit_808():               put(0, 0, SEC_D, a, v)
    for st in range(dx.N_STOPS):            put(0, 0, SEC_D, dx.A_ACCENT + st, dx.accent_reg(1.0))
    ALL_STOPS = (1 << dx.N_STOPS) - 1       # ELEVEN circuits. 0xFF reaches eight of them,
                                            # which is what this bench used to send.
    fired = set()                           # every stop this stimulus actually strikes
    def strike(wait, mask, hold=2):
        put(wait, 0, SEC_D, dx.A_STOPS, mask); put(hold, 0, SEC_D, dx.A_STOPS, 0)
        fired.update(i for i in range(dx.N_STOPS) if mask >> i & 1)

    # ---- 3. play. The voice first alone, then with drums, then through the filter ----
    gap = max(2, int(14 * S))
    put(8, 0, SEC_V, A.A_GATE_ON, 0)                          # a note, drums silent
    strike(gap * 2, 1 << dx.BD)                               # bass drum
    strike(gap, (1 << dx.CH) | (1 << dx.SD))
    strike(gap, 1 << dx.OH)                                   # the OH -> CH choke
    put(gap, 0, SEC_V, A.A_TRIG, 0)                           # re-trigger the voice under the ring
    strike(gap, ALL_STOPS)                                    # every stop in one frame

    # ---- 3b. CASE 1: each of the eleven circuits struck ALONE ------------------
    # Struck one at a time so a wrong one is attributable, and through the STOPS
    # register like a host, never by poking state. MT, CL and CY are stops 8, 9
    # and 10: the mask this bench used to send could not reach them and the run
    # would have been green with all three silent, which is the defect
    # INJECT_BUG_DRUM_STOPS8 reproduces.
    for st in range(dx.N_STOPS):
        strike(max(2, gap // 2), 1 << st)

    # ---- 3c. CASE 1 continued: sixteen sounds on eleven circuits --------------
    # Five circuits carry two sounds each (drums_fx.PAIRS) and `kit_808()` loads
    # the first of each. Selecting the other is a burst of MODE, PATH and ENV
    # writes -- the three register blocks revision 10 moved or grew -- so this is
    # also the register map with audio behind it: leave PATH decoding at 0x80 or
    # MODE at 0xC0 and the swapped sound is silent or unchanged, not merely
    # mis-addressed.
    # ---- CASE 2 with it: the EXCLUSIVE PAIR. The circuit is retuned WHILE it
    # rings from the sound it is already playing, then struck again. One circuit
    # cannot sound twice at once, and the second strike must restart it.
    swapped = []
    for alt in ("LC", "MC", "HC", "CL", "MA"):
        st = dx.SOUND_STOP[alt]
        strike(gap, 1 << st)                                  # the first sound of the pair, ringing
        for a, v in dx.preset_writes(alt):  put(0, 0, SEC_D, a, v)   # retuned mid-ring
        swapped.append(alt)
        strike(max(2, gap // 2), 1 << st)                     # and struck again as the second sound
        strike(2, 1 << st)                                    # CASE 2: re-struck on the next frames

    # retune the bass drum WHILE it rings -- a coefficient write mid-decay, which
    # is the write-atomicity case: a1 lands one frame, a2 the next (DR 0008)
    for a, v in dx.mode_writes(dx.M_BD, dx.BD_HZ_CHART, dx.bd_decay_q(1.0), 0.0)[:2]:
        put(gap // 2, 0, SEC_D, a, v)
    strike(gap, 1 << dx.BD)
    # ---- the drum filter engaged mid-run (ROUTE.DFILT), then a louder master ----
    put(gap, 0, SEC_V, A.A_ROUTE, 1)
    strike(gap, (1 << dx.BD) | (1 << dx.CH))
    put(gap, 0, SEC_V, A.A_DCUT, 400)                         # sweep the drum filter down
    strike(gap, (1 << dx.OH) | (1 << dx.SD))

    # ---- 3d. CASE 3: simultaneous loud hits, which is what the clamp is for ----
    # Every accent at full scale, both drum gains at their top, every circuit in
    # one frame, under a held note at the voice's own volume. main() REFUSES if
    # the model did not actually reach the rail here.
    put(gap, 0, SEC_V, A.A_DVOL, 65535)
    put(0, 0, SEC_V, A.A_BVOL, 65535)
    for st in range(dx.N_STOPS):            put(0, 0, SEC_D, dx.A_ACCENT + st, 65535)
    strike(gap, ALL_STOPS)
    strike(2, ALL_STOPS)                                      # CASE 2: and again immediately
    put(gap, 0, SEC_V, A.A_GATE_OFF, 0)                       # release: the note ends, drums ring on
    put(gap, 0, SEC_V, A.A_ROUTE, 0)                          # back to bypass, mid-ring
    strike(gap, 1 << dx.CB)

    # ---- 3e. CASE 4: a RESET in each page, during activity ---------------------
    # The drum page's RESET while the whole kit rings, then the kit reloaded and
    # struck: if 0xFF had touched the link or the queue those writes would not
    # arrive, and the write-integrity check above counts every one of them. The
    # voice page's RESET under a held note does the same on the other page. This
    # is also the RESET_ALIAS control's target -- under it a MODE coefficient
    # write reaches 0xFF's decode and silences the kit.
    strike(gap, ALL_STOPS)
    put(max(2, gap // 3), 0, SEC_D, dx.A_RESET, 0)            # drums reset mid-ring
    for a, v in dx.kit_808():               put(0, 0, SEC_D, a, v)   # ... and the link still carries
    for st in range(dx.N_STOPS):            put(0, 0, SEC_D, dx.A_ACCENT + st, dx.accent_reg(1.0))
    strike(gap, ALL_STOPS)
    put(gap, 0, SEC_V, A.A_GATE_ON, 0)                        # a note, then reset the voice under it
    put(gap, 0, SEC_V, A.A_RESET, 0)
    for k, v in enumerate(vf.VoiceFx.note_incs(45, regs["detune"])):
        put(0, 1, SEC_V, A.A_INC + k, v)                      # the link carried these too
    put(0, 0, SEC_V, A.A_VOL, regs["vol"])
    put(0, 0, SEC_V, A.A_DVOL, dx.accent_reg(0.45))
    put(0, 0, SEC_V, A.A_BVOL, dx.accent_reg(0.45))
    strike(gap, (1 << dx.SD) | (1 << dx.CY))

    # ---- the envelope DEAD ZONE (15.3 / 8.3), reached on purpose -------------
    # Below 2^16/rate the exponential step is zero; without the max(1, .) the
    # level FREEZES there instead of running out at one LSB per frame. From a
    # full-scale strike the open hat takes ~57 000 frames to descend that far,
    # which no run of this length reaches -- so the rule is exercised by
    # striking it from a peak just above its freeze level instead. Without this
    # write INJECT_BUG_DRUM_ENV_FLOOR goes uncaught here, and it did.
    kit = dict(dx.kit_808())
    e = dx.E_OH
    rate = kit[dx.A_ENV + e * 4 + 2]
    freeze = 65535 // rate                       # largest level whose step is zero
    put(gap, 0, SEC_D, dx.A_ENV + e * 4 + 1, freeze + 64)
    strike(gap, 1 << dx.OH)
    # The tail must outlast the SLOWEST envelope's linear floor, or the dead-zone
    # rule of 15.3 / 8.3 is never exercised and INJECT_BUG_DRUM_ENV_FLOOR goes
    # uncaught: below 2^16/rate the exponential step is zero and the tail runs at
    # one LSB per frame, which is hundreds of frames for the open hat.
    tail = int(1500 * S) if not short else int(260 * S)
    cover = dict(stops=sorted(fired), swapped=swapped,
                 sounds=len(fired) + len(swapped),
                 drum_reset=sum(1 for c in w if c[2] == SEC_D and c[3] == dx.A_RESET),
                 voice_reset=sum(1 for c in w if c[2] == SEC_V and c[3] == A.A_RESET))
    return w, tail, cover


def clap_script():
    """plan084's production-path clap phrase (contract revision 14, the L2 final
    strike), through the SPI pins with the voice sounding at its reference
    gains: CP at three accents, re-struck around its final-strike boundary; CP
    -> MA and MA -> CP switched while the other is still sounding; a drum RESET
    in the middle of a strike train and the kit reloaded; and every stop at
    accent 2.0 together with CP under the held note, at the INTENDED gains
    (DVOL = BVOL = 0.45), which is the combined-headroom case. Coverage is
    checked in main() against the model's own envelope state, not assumed."""
    regs = vf.VoiceFx.patch_regs()
    w = []
    def put(wait, flag, sec, addr, data): w.append((wait, flag, sec, addr, data))
    _voice_image(put, regs)
    for a, v in dx.kit_808():               put(0, 0, SEC_D, a, v)
    for st in range(dx.N_STOPS):            put(0, 0, SEC_D, dx.A_ACCENT + st, dx.accent_reg(1.0))
    def hit(wait, sound, acc=1.0, hold=2):
        st = dx.SOUND_STOP[sound]
        put(wait, 0, SEC_D, dx.A_ACCENT + st, dx.accent_reg(acc))
        put(0, 0, SEC_D, dx.A_STOPS, 1 << st); put(hold, 0, SEC_D, dx.A_STOPS, 0)
    LASTF = dx.CP_BURSTS * dx.CP_PERIOD                       # 1533 frames, 31.9 ms
    put(8, 0, SEC_V, A.A_GATE_ON, 0)                          # the mono voice, held throughout
    hit(40, "CP", 1.0)
    hit(LASTF - 8, "CP", 0.5)                                 # re-struck close to its final strike
    hit(LASTF - 4, "CP", 2.0)
    hit(LASTF + 6, "CP", 1.0)                                 # ... and just after one
    hit(3 * LASTF, "CP", 1.0)
    for a, v in dx.preset_writes("MA"):     put(0, 0, SEC_D, a, v)   # CP -> MA while CP sounds
    hit(40, "MA", 1.0)
    for i, (a, v) in enumerate(dx.preset_writes("CP")):   # MA -> CP 200 frames into the MA
        put(200 if i == 0 else 0, 0, SEC_D, a, v)
    hit(30, "CP", 1.0)                                        # MA -> CP while MA sounds
    hit(2 * dx.CP_PERIOD, "CP", 1.0)
    put(dx.CP_PERIOD + 100, 0, SEC_D, dx.A_RESET, 0)          # RESET in the middle of a strike train
    for a, v in dx.kit_808():               put(0, 0, SEC_D, a, v)
    for st in range(dx.N_STOPS):            put(0, 0, SEC_D, dx.A_ACCENT + st, dx.accent_reg(1.0))
    hit(3 * LASTF, "CP", 1.0)
    # combined headroom: every stop at accent 2.0 in one frame, CP among them, under the note
    for st in range(dx.N_STOPS):            put(0, 0, SEC_D, dx.A_ACCENT + st, 65535)
    put(3 * LASTF, 0, SEC_D, dx.A_STOPS, (1 << dx.N_STOPS) - 1); put(2, 0, SEC_D, dx.A_STOPS, 0)
    tail = 6 * LASTF
    return w, tail, dict(cp_hits=7, ma_hits=1, drum_reset=1)


def pre_l2_clap_writes(model_writes) -> list:
    """The same write list with the clap image it had before contract revision
    13 (the clap settings of revision 10, unchanged through 12): ENV_CTL[8] back
    to 3 bursts at period 480, ENV_FRATE[8] = 0, the tail back to tau 47 ms.
    Every other write is untouched. Shared by clap_report and
    tools/headroom_demo_mix.py so both counterfactuals are the same one."""
    fa = dx.A_ENV + dx.E_CPBURST * dx.ENV_STRIDE + 3
    out = []
    for f, fl, sec, ad, v in model_writes:
        if sec == SEC_D and ad == dx.A_ENV + dx.E_CPBURST * dx.ENV_STRIDE and (v & 15) == dx.CP \
                and ((v >> 16) & 3) == dx.CP_BURSTS:
            v = dx.env_ctl(dx.CP, 15, 0, 2, 480)
        elif sec == SEC_D and ad == fa:
            v = 0
        elif sec == SEC_D and ad == dx.A_ENV + dx.E_CPTAIL * dx.ENV_STRIDE + 2 and v == dx.rate_reg(dx.CP_TAIL_TAU):
            v = dx.rate_reg(47e-3)
        out.append((f, fl, sec, ad, v))
    return out


def clap_report(model_writes, n, exp_s, a) -> dict:
    """What the clap phrase actually reached, from the MODEL's own envelope
    state (a drums-only replay of the drum writes at the pin-predicted frames),
    and the headroom split plan084 asks for: OUTPUT-rail samples in the final
    stream, against the same fixture with the revision-10 clap image; and
    INTERNAL envelope saturation (an envelope whose fire level reached the
    24-bit rail), counted separately -- a saturated envelope is not a clipped
    output, and a clean output does not mean no envelope saturated."""
    LASTF = dx.CP_BURSTS * dx.CP_PERIOD
    dw = [(f, ad, v) for f, fl, sec, ad, v in model_writes if sec == SEC_D]
    d = dx.DrumsFx()
    d.play(dw, n)
    fire = d.trace["fire"]; env = d.trace["env"]
    cpf = [f for f in range(n) if (int(fire[f]) >> dx.CP) & 1]
    burst = env[dx.E_CPBURST]
    # which CP fires were CP and which MA: MA's image writes FRATE = 0 before its strike
    frate_at = {}
    fr = 0
    wi = sorted(dw)
    k = 0
    fa = dx.A_ENV + dx.E_CPBURST * dx.ENV_STRIDE + 3
    for f in range(n):
        while k < len(wi) and wi[k][0] <= f:
            if wi[k][1] == fa: fr = wi[k][2]
            if wi[k][1] == dx.A_RESET: fr = 0
            k += 1
        if f in cpf: frate_at[f] = fr
    cp_only = [f for f in cpf if frate_at[f]]
    ma = [f for f in cpf if not frate_at[f]]
    spacing = [b - a_ for a_, b in zip(cp_only, cp_only[1:])]
    # INTERNAL saturation: a strike whose accent-scaled level hit the 24-bit
    # envelope rail (ENV = 32767), per envelope and per frame. Not an output clip.
    env_sat, env_sat_where = 0, []
    for e in range(dx.N_ENV):
        for f in range(n):
            if env[e][f] == 32767 and (f == 0 or env[e][f - 1] != 32767) and int(fire[f]):
                env_sat += 1
                env_sat_where.append({"env": e, "frame": f, "stops": [dx.STOP_NAMES[s] for s in range(dx.N_STOPS)
                                                                       if (int(fire[f]) >> s) & 1]})
    # OUTPUT rail samples, located: which of them fall within 50 ms of the all-stops hit
    all_hit = next((f for f in range(n) if int(fire[f]) == (1 << dx.N_STOPS) - 1), None)
    refused = []
    if not any(LASTF - 64 <= g < LASTF for g in spacing): refused.append("a re-strike just BEFORE the final strike")
    if not any(LASTF < g <= LASTF + 64 for g in spacing): refused.append("a re-strike just AFTER the final strike")
    if d.envs[dx.E_CPBURST].n_final < 3: refused.append("three completed final strikes")
    if not ma: refused.append("an MA strike on the shared circuit")
    # the same fixture with the revision-10 clap image, for the output-rail split
    rev10 = pre_l2_clap_writes(model_writes)
    m10 = stm.SynthTopModel(oversample_2x=a.osc2x, filter_2x=a.filter2x, pulse_2x=a.pulse2x).run(rev10, n)
    s10 = m10["sample"]
    rail = lambda x: int(np.sum(np.abs(x) == 32767) + np.sum(np.asarray(x) == -32768))
    def rail_frames(x):
        x = np.asarray(x)
        return [int(i) for i in np.where((np.abs(x) == 32767) | (x == -32768))[0]]
    r_new, r_old = rail_frames(exp_s), rail_frames(s10)
    near = lambda fr: (sum(1 for f in fr if all_hit is not None and all_hit <= f < all_hit + 2400))
    return dict(cp_fires=len(cp_only), ma_fires=len(ma), ma_frate_zero=all(frate_at[f] == 0 for f in ma),
                final_strikes=d.envs[dx.E_CPBURST].n_final, final_frame=LASTF,
                restrike_spacings=spacing, env_saturated_fires=env_sat, env_saturated_where=env_sat_where,
                all_stops_hit_frame=all_hit,
                rail_in_all_stops_hit_50ms=near(r_new), rail_in_all_stops_hit_50ms_rev10=near(r_old),
                rail_elsewhere=[f for f in r_new if not (all_hit is not None and all_hit <= f < all_hit + 2400)],
                rail_elsewhere_rev10=[f for f in r_old if not (all_hit is not None and all_hit <= f < all_hit + 2400)],
                rail_samples=rail(exp_s), rail_samples_rev10=rail(s10),
                peak=int(np.abs(exp_s).max()), peak_rev10=int(np.abs(s10).max()),
                refused=refused)


# ---- the drum scorecard stimulus (one sound, solo, at the scorecard's gains) ----
# tools/run_case.py's `render_drum_solo` is the fixed-model engine every Drums
# row on the board was measured with: one hit of one sound from the kit that
# ships, struck at frame int(0.01 * SR), both drum buses at 0.45, the voice
# silent, for SOLO_SECONDS. These two constants are ITS constants; the scoring
# script re-derives them from run_case and refuses if they have moved, so this
# copy cannot drift into a different render that still looks like the same case.
DRUM_SOLO_LEAD_FRAMES = 480                     # run_case: int(0.01 * dx.SR)
DRUM_SOLO_SECONDS = {"CY": 3.6, "OH": 3.6}      # run_case.SOLO_SECONDS
DRUM_SOLO_DEFAULT_SECONDS = 2.2
# The strike must land at least DRUM_SOLO_LEAD_FRAMES into the decoded stream,
# because the scored window starts that far BEFORE it (run_case windows the lead
# silence in). The kit image is ~150 writes and takes a few hundred frames to
# clock through the link, so the gap is measured from the last image write.
DRUM_SOLO_SETTLE_FRAMES = DRUM_SOLO_LEAD_FRAMES + 64


def drum_solo_script(sound: str, accent: float = 1.0, seconds: float | None = None):
    """run_case.render_drum_solo's stimulus, sent over the SPI PINS instead of
    written into the model's register file.

    The voice is silent -- VOL is 0 out of reset and no gate is ever sent -- so
    the only thing on the wire is the drum mix and body buses under the
    scorecard's DVOL = BVOL = 0.45, with ROUTE = 0 (the raw buses, no drum
    filter), exactly as `output_fx(zeros, 0, dmix, g, body, g)` does.

    The kit image is sent first and the strike follows after a settling gap, so
    the frame the hit LANDS in is the link's business (it is read back from the
    pin and reported) rather than something this script asserts. Alignment is
    done afterwards against the realised strike, which is why the gap does not
    have to be exact.

    THIS IS A SCORING STIMULUS, NOT A COVERAGE BENCH, and the difference is
    measured rather than asserted. One solo hit reaches only the corners that
    one sound reaches: of the controls run against it (see
    docs/scorecard/drum-d02a-i2s/controls-run_all.log) `DRUM_LFSR_TAP` and
    `I2S_SHIFT` are both CAUGHT, and `DRUM_ENV_FLOOR` is NOT -- the snare solo
    never drives an envelope to the `dec = 0, level > 0` corner that defect
    lives in. The coverage bench is `verify_synth_top` with no `--drum-solo`,
    whose stimulus strikes all eleven circuits, resets both pages while they
    sound and REFUSES if it did not; nothing here replaces it."""
    if sound not in dx.SOUND_NAMES:
        raise ValueError(f"{sound} is not one of the sixteen sounds the kit implements "
                         f"({', '.join(dx.SOUND_NAMES)})")
    stop = dx.SOUND_STOP[sound]
    kit = dx.kit_with_sounds(sound)
    gain = dx.accent_reg(0.45)
    hit_frame = DRUM_SOLO_LEAD_FRAMES
    model_writes = dx.hit_writes([(hit_frame, stop, accent)], kit)
    image = [(a, v) for f, a, v in model_writes if f < hit_frame]
    timed = [(f, a, v) for f, a, v in model_writes if f >= hit_frame]

    w = []
    def put(wait, flag, sec, addr, data): w.append((wait, flag, sec, addr, data))
    put(0, 0, SEC_V, A.A_DVOL, gain)          # the scorecard's drum-bus gains
    put(0, 0, SEC_V, A.A_BVOL, gain)
    put(0, 0, SEC_V, A.A_ROUTE, 0)            # raw buses: render_drum_solo has no drum filter
    for a_, v in image:
        put(0, 0, SEC_D, a_, v)
    prev = None
    for f, a_, v in timed:
        put(DRUM_SOLO_SETTLE_FRAMES if prev is None else f - prev, 0, SEC_D, a_, v)
        prev = f
    if seconds is None:
        seconds = DRUM_SOLO_SECONDS.get(sound, DRUM_SOLO_DEFAULT_SECONDS)
    n_render = int(seconds * dx.SR)
    # enough frames after the last write for the aligned window plus its lead
    tail = n_render + DRUM_SOLO_LEAD_FRAMES + DRUM_SOLO_SETTLE_FRAMES
    # The trigger pair (STOPS and this stop's ACCENT) is deliberately NOT part of
    # the schedule that has to be reproduced: the circuit fires on the 0->1 edge
    # of its stop bit, so an extra frame of hold or an accent that arrives a
    # frame early changes nothing. What must keep its offset from the strike is
    # the COEFFICIENT SEQUENCE -- the BD's attack window and the toms' pitch drop
    # -- which is a change over time and would be a different sound if it slipped.
    trigger = {dx.A_STOPS, dx.A_ACCENT + stop}
    return w, tail, dict(sound=sound, stop=stop, accent=accent, seconds=seconds,
                         n_render=n_render, lead_frames=DRUM_SOLO_LEAD_FRAMES,
                         requested_coef_offsets=sorted({f - hit_frame for f, a_, _ in timed
                                                        if a_ not in trigger}),
                         bus_gain_reg=gain)


def i2s_lag(exp_i2s, exp_s, max_lag: int = 4):
    """How many LRCLK periods the wire runs behind the core's sample stream, from
    the MODEL's two streams -- not assumed. i2s_tx holds a frame's word and sends
    it in the next period (D = 1 in the contract), so a strike in sample frame F
    is on the wire in period F + 1. The drum window is cut from the wire and the
    strike frame is found in the core's timeline, so getting this wrong shifts
    every scored window by a frame; it is measured here and REFUSED if the two
    streams are not a pure delay of each other."""
    a = np.asarray(exp_i2s, dtype=np.int64)
    b = np.asarray(exp_s, dtype=np.int64)
    m = min(len(a), len(b))
    for k in range(max_lag + 1):
        if m - k > 0 and np.array_equal(a[k:m], b[:m - k]):
            return k
    return None


def drum_solo_report(model_writes, n, wire, spec, lag: int) -> dict:
    """What the solo actually was, from the MODEL's own drum trace at the
    pin-predicted frames -- which stop fired, in which frame, at what accent --
    plus the aligned window and a sample-for-sample comparison of that window
    against run_case.render_drum_solo, the engine every other Drums row used.

    The bit-exactness comparison is REPORTED, never required: a difference
    between the chip and the fixed model is the finding this case exists to
    surface, not a reason to refuse."""
    import numpy as _np
    dw = [(f, ad, v) for f, fl, sec, ad, v in model_writes if sec == SEC_D]
    d = dx.DrumsFx()
    d.play(dw, n)
    fire = d.trace["fire"]
    stop = spec["stop"]
    fired = [f for f in range(n) if (int(fire[f]) >> stop) & 1]
    others = sorted({s for f in range(n) for s in range(dx.N_STOPS)
                     if s != stop and (int(fire[f]) >> s) & 1})
    refused = []
    if len(fired) != 1:
        refused.append(f"exactly one strike of {spec['sound']} (saw {len(fired)})")
    if others:
        refused.append(f"no other circuit struck (saw {[dx.STOP_NAMES[s] for s in others]})")
    strike = fired[0] if fired else None
    # the coefficient sequence, if this sound has one, must have kept its offset
    # from the strike: a sequence that slipped is a different sound
    trigger = {dx.A_STOPS, dx.A_ACCENT + stop}
    realised = (sorted({f - strike for f, ad, _ in dw if f >= strike and ad not in trigger})
                if strike is not None else [])
    wanted = [o for o in spec["requested_coef_offsets"] if o >= 0]
    # the accent write is scheduled in the strike's own frame and is allowed to
    # land earlier (the link sends it first); what matters is the value at the fire
    accent_at_fire = None
    if strike is not None:
        acc = 0
        for f, ad, v in sorted(dw):
            if f > strike: break
            if ad == dx.A_ACCENT + stop: acc = v
            if ad == dx.A_RESET: acc = 0
        accent_at_fire = acc
        if acc != dx.accent_reg(spec["accent"]):
            refused.append(f"accent {dx.accent_reg(spec['accent'])} in force at the strike (saw {acc})")
    lead, n_render = spec["lead_frames"], spec["n_render"]
    # the strike frame is in the CORE's timeline; the window is cut from the WIRE,
    # which runs `lag` periods behind it
    start = None if strike is None else strike + lag - lead
    if start is None or start < 0 or start + n_render > len(wire):
        refused.append(f"{n_render + lead} frames of decoded I2S around the strike "
                       f"(strike {strike}, wire lag {lag}, {len(wire)} periods)")
    window = (_np.asarray(wire[start:start + n_render], dtype=_np.int64)
              if not refused else _np.zeros(0, dtype=_np.int64))
    rep = dict(sound=spec["sound"], stop=stop, accent=spec["accent"],
               seconds=spec["seconds"], strike_frame=strike, wire_lag_periods=lag,
               accent_reg_at_strike=accent_at_fire,
               window_start=start, window_frames=n_render,
               requested_coef_offsets=wanted, realised_coef_offsets=realised,
               other_circuits_struck=[dx.STOP_NAMES[s] for s in others],
               refused=refused)
    if realised != wanted:
        rep["refused"].append(f"the coefficient schedule {wanted} (realised {realised})")
    if not rep["refused"]:
        if os.path.join(ROOT, "tools") not in sys.path:
            sys.path.insert(0, os.path.join(ROOT, "tools"))
        import run_case as rc

        def _render(**kw):
            x, sr = rc.render_drum_solo(spec["sound"], accent=spec["accent"], **kw)
            if sr != 48000:
                raise rc.Refused(f"a 48 kHz fixed-model render (saw {sr})")
            return _np.round(_np.asarray(x, dtype=_np.float64) * 32768.0).astype(_np.int64)

        def _delta(a_, b_):
            d_ = a_ - b_
            nz = _np.nonzero(d_)[0]
            return dict(differing_samples=int(nz.size),
                        first_difference_frame=(int(nz[0]) if nz.size else None),
                        max_abs_difference=int(_np.abs(d_).max()) if d_.size else 0,
                        identical=bool(nz.size == 0))
        try:
            # (a) THE CONTROLLED COMPARISON. The same render with the strike in
            # the frame the link actually put it in: the only thing left that
            # can differ is the chip. This is the one that must be identical.
            # The render is in the CORE's timeline, the window is in the WIRE's,
            # so the slice is taken `lag` periods earlier.
            core_start = start - lag
            at_strike = _render(hit_frame=strike,
                                frames=core_start + n_render)[core_start:core_start + n_render]
            # (b) the scorecard's own render, strike at frame 480. The drum
            # noise LFSR free-runs, so this differs from (a) whenever the link
            # did not land the strike in frame 480 -- a phase difference, not a
            # defect, and it is reported as its own number rather than folded
            # into (a).
            scorecard = _render()[:n_render]
        except rc.Refused as exc:
            rep["refused"].append(str(exc))
        else:
            rep.update(fixed_model_at_realised_strike=_delta(window, at_strike),
                       scorecard_render_strike_frame=rc.DRUM_SOLO_HIT_FRAME,
                       fixed_model_scorecard_render=_delta(window, scorecard),
                       bit_exact_against_fixed_model=_delta(window, at_strike)["identical"],
                       window_sha256=hashlib.sha256(window.tobytes()).hexdigest(),
                       fixed_model_at_realised_strike_sha256=hashlib.sha256(at_strike.tobytes()).hexdigest(),
                       fixed_model_scorecard_render_sha256=hashlib.sha256(scorecard.tobytes()).hexdigest())
    return rep, window


#: Contract 13 (D = 1): i2s_tx sends core frame f's sample in LRCLK period
#: f + 1, so a gate that must be HEARD at decoded-WAV sample s is applied in
#: core frame s - 1. Stated here, at the point of use, for the M5 schedule.
M5_WIRE_D = 1
M5_SCHEDULES = ("absolute", "legacy-relative")


def _m5_burst_waits(bursts):
    """wait_frames for every write, so that each burst's LAST write lands in
    the burst's target frame on tb_top_bx (#372).

    A burst is (target_frame or None, n_writes). A wait > 0 resumes the bench
    on a frame tick, so the landing frame of a burst's last write moves one
    for one with its wait: try a wait of 1, read the landing frame off the
    bench's own timing (`tb_top_bx_timing`, validated against the stored bench
    traces), and correct by the difference. A zero wait starts the burst
    back-to-back at the previous write's return rather than at a tick.
    Check the actual landing frame for either choice."""
    waits = []
    for target, n in bursts:
        if target is None:
            waits += [0] * n
            continue
        rest = [0] * (n - 1)
        one_tick_frame = link.landing_frames(waits + [1] + rest)[-1]
        waits += [max(0, 1 + target - one_tick_frame)] + rest
        landed = link.landing_frames(waits)[-1]
        if landed != target:
            raise ValueError(f"infeasible M5 schedule: frame {target} requested, "
                             f"the link lands it in {landed}")
    return waits


def m5a_script(manifest_path: str, *, smoke: bool = False,
               pulse_shape: str = "pulse29", saw_cutoff_hz: int | None = None,
               saw_volume_correction_db: float = 0.0, saw_drive: float | None = None,
               schedule: str = "absolute", legacy_margin: int | None = None):
    """Build the frozen two-wave M5A phrase as register writes over SPI.

    `saw_drive` (#333, the saw-only operating point): the ladder's k/gain/ogain
    for saw segments come from the host conversion at this drive; pulse
    segments restore the preset's 0.75. None keeps every published byte.

    `schedule` (#372). "absolute": every GATE_ON and GATE_OFF is placed in the
    core frame the manifest's timing map names (segment `offset_samples` plus
    round(on_s * 48000), less M5_WIRE_D), independently of what came before.
    "legacy-relative" reinstates the scheduler the published M5 phrases used --
    relative waits with a fixed 10/16-frame reserve (`legacy_margin` overrides
    it) and gate waits shortened by 3 -- which lands later notes up to 27
    frames early, a short gate, a ~55-frame lead-in and the pulse segment 44
    frames off the scorer's map. On the SPI M5 case it is kept only as the
    control that tools/check_phrase_schedule.py must reject. The FPGA UART
    callers (fpga/uart_host.py --fixture m5a, fpga/verify_uart_bridge.py
    phrase_items) pass it EXPLICITLY: there the waits are UART frame counts,
    the phrase is a smoke fixture with no map claim, and its bytes are R1's
    frozen `run-m5a` (tools/test_r1_capture.py). The "absolute" waits are
    solved for SPI landing only. The register order and data are identical in
    both; only the waits differ."""
    if schedule not in M5_SCHEDULES:
        raise ValueError(f"unknown M5 schedule {schedule!r}")
    if legacy_margin is not None and schedule != "legacy-relative":
        raise ValueError("legacy_margin applies only to the legacy-relative schedule")
    manifest_file = os.path.abspath(manifest_path)
    with open(manifest_file, "rb") as fh:
        manifest_bytes = fh.read()
    manifest = json.loads(manifest_bytes)
    audio = manifest.get("audio", {})
    if audio.get("sample_rate_hz") != 48000 or audio.get("channels") != 1:
        raise ValueError("M5A reference must be mono at 48 kHz")
    ref_audio = os.path.join(os.path.dirname(manifest_file), audio.get("file", ""))
    if not os.path.isfile(ref_audio):
        raise ValueError(f"M5A reference audio is missing: {ref_audio}")
    if hashlib.sha256(open(ref_audio, "rb").read()).hexdigest() != audio.get("sha256"):
        raise ValueError("M5A reference WAV hash does not match its manifest")
    # Smoke and full phrases both use the reference envelope. Only the full
    # phrase schedules the reference events.
    sys.path.insert(0, os.path.join(ROOT, "tools"))
    import check_phrase_schedule as cps
    try:
        timeline = cps._object(manifest.get("timeline"), "manifest timeline")
        segments = cps._list(timeline, "segments", "manifest timeline")
        first_segment = cps._object(segments[0], "segment 0")
        measurements = cps._list(first_segment, "measurements", "segment 0")
        first = cps._object(measurements[0], "segment 0 measurement 0")
        env = cps._object(first.get("envelope"), "segment 0 measurement 0 envelope")
        phrase_s = cps._seconds(timeline, "phrase_s", "manifest timeline")
        if not smoke:
            cps.targets(manifest)
            for k, segment in enumerate(segments):
                cps._seconds(segment, "duration_s", f"segment {k}")
            cps._seconds(timeline, "audio_duration_s", "manifest timeline")
    except cps.Refused as exc:
        raise ValueError(f"M5A manifest timing map refused: {exc}") from exc
    if not 4.0 <= phrase_s <= 8.0:
        raise ValueError("M5A phrase is outside its declared 4–8 s interval")

    cutoff_measurement = manifest["patch"]["cutoff_measurement"]
    if (int(cutoff_measurement["block_size_samples"]) != int(manifest["host"]["block_size_samples"])
            or int(cutoff_measurement["repeat_count"]) < 3
            or float(cutoff_measurement["repeat_range_hz"]) > 10.0):
        raise ValueError("M5A cutoff calibration lacks the pinned block size or three repeatable measurements")
    cutoff_hz = int(round(float(cutoff_measurement["f0_hz"])))
    if not 1000 <= cutoff_hz < 15000:
        raise ValueError(f"measured M5A max cutoff is outside the qualified range: {cutoff_hz} Hz")
    attack_s = float(env["attack_10_90_ms"]) / 1000.0 / 0.8
    release_s = float(env["release_t20_ms"]) / 1000.0 * 4.0 / np.log(10.0)
    if saw_cutoff_hz is not None and not vf.CUT_MIN <= saw_cutoff_hz <= vf.CUT_MAX:
        raise ValueError(f"saw cutoff outside [{vf.CUT_MIN}, {vf.CUT_MAX}]")
    if (isinstance(saw_volume_correction_db, bool)
            or not isinstance(saw_volume_correction_db, (int, float))
            or not math.isfinite(saw_volume_correction_db)
            or not -12.0 <= saw_volume_correction_db <= 12.0):
        raise ValueError("saw volume correction must be finite and within [-12, 12] dB")
    base_volume = 0.45
    saw_volume = base_volume * 10.0 ** (saw_volume_correction_db / 20.0)
    if not 0.0 <= saw_volume <= 1.0:
        raise ValueError("saw volume correction would leave the supported 0..1 range")
    patch = dict(
        waves=("saw", "saw", "saw"), detune=(0.0, 0.0, 0.0), mix=(1.0, 0.0, 0.0),
        noise=0.0, cutoff=(cutoff_hz, cutoff_hz), q=0.0, drive=0.75,
        amp=(attack_s, 0.25, 1.0, release_s),
        fenv=(0.004, 0.30, 1.0, 0.10), track=0.0, vol=0.45,
        mod_mix=0.0, mod_wheel=0.0, osc_mod=False, filt_mod=False)
    regs = vf.VoiceFx.patch_regs(**patch)
    effective_saw_cutoff = cutoff_hz if saw_cutoff_hz is None else saw_cutoff_hz
    if saw_drive is not None and not (math.isfinite(saw_drive) and 0.0 < saw_drive <= 6.15):
        raise ValueError(f"saw drive {saw_drive} outside (0, 6.15]")
    saw_regs = vf.VoiceFx.patch_regs(
        **{**patch, "cutoff": (effective_saw_cutoff, effective_saw_cutoff),
           "vol": saw_volume, "drive": patch["drive"] if saw_drive is None else saw_drive})
    segment_controls = (saw_cutoff_hz is not None or saw_volume_correction_db != 0.0
                        or saw_drive is not None)
    if pulse_shape not in vf.WAVE_CODE or pulse_shape not in vf.DUTY:
        raise ValueError(f"M5A pulse shape must be a supported rectangular shape: {pulse_shape}")
    w = []

    def put(wait, flag, addr, data):
        w.append((int(wait), int(flag), SEC_V, int(addr), int(data)))

    for k, wave in enumerate(regs["waves"]):
        put(0, 0, A.A_WAVE + k, WAVE_CODE[wave])
    for k, weight in enumerate(regs["weights"]):
        put(0, 0, A.A_W + k, weight)
    for base, key in ((A.A_AMP, "amp"), (A.A_FILT, "fenv")):
        for k, value in enumerate(regs[key]):
            put(0, 0, base + k, value)
    for name, value in (("A_CUT_LO", "cut_lo"), ("A_CUT_HI", "cut_hi"),
                        ("A_K", "k"), ("A_GAIN", "gain"), ("A_OGAIN", "ogain"),
                        ("A_GLIDE", "glide"), ("A_VOL", "vol"),
                        ("A_ROUTE", "route"), ("A_NSEL", "nsel"),
                        ("A_MROUTE", "mroute"), ("A_MMIX", "mmix"),
                        ("A_MWHEEL", "mwheel"), ("A_MPD", "mpd"), ("A_MFD", "mfd")):
        put(0, 0, getattr(A, name), regs.get(value, 0))
    put(0, 0, A.A_DVOL, 0); put(0, 0, A.A_BVOL, 0)
    put(0, 0, A.A_DCUT, cutoff_hz); put(0, 0, A.A_DK, regs["k"])
    put(0, 0, A.A_DGAIN, regs["gain"]); put(0, 0, A.A_DOGAIN, regs["ogain"])

    if smoke:
        # This compact integration case exercises the same M5A pitches and
        # both oscillator selections, but makes no claim about envelope
        # completeness. The full phrase remains the sound-quality stimulus.
        timeline_segments = [
            {"wave": "saw", "duration_s": 0.045,
             "midi_events": [{"note": 84, "on_s": 0.005, "gate_s": 0.010},
                             {"note": 96, "on_s": 0.020, "gate_s": 0.010}]},
            {"wave": "pulse", "duration_s": 0.045,
             "midi_events": [{"note": 84, "on_s": 0.005, "gate_s": 0.010},
                             {"note": 96, "on_s": 0.020, "gate_s": 0.010}]},
        ]
        segment_silence_s = 0.005
        final_audio_s = 0.100
        # no reference recording, so no host-latency trim: the map is the cursor
        offsets, cursor = [], 0
        for segment in timeline_segments:
            offsets.append(cursor)
            cursor += round((float(segment["duration_s"]) + segment_silence_s) * 48000)
    else:
        timeline_segments = segments
        segment_silence_s = float(timeline["segment_silence_s"])
        final_audio_s = float(timeline["audio_duration_s"])
        # THE SCORER'S timing map (tools/mono_m5a_score.py cuts its windows
        # here), not duration + silence: the reference was trimmed by its host
        # latency, so each segment is 44 samples shorter than its duration.
        offsets = [int(segment["offset_samples"]) for segment in timeline_segments]
    bursts = [(None, len(w))]          # the image, sent back to back
    legacy_waits = [0] * len(w)
    cursor_s = 0.0
    previous_off_s = 0.0
    events = []
    for segment_index, segment in enumerate(timeline_segments):
        wave = segment["wave"]
        if wave not in ("saw", "pulse"):
            raise ValueError(f"unsupported M5A waveform segment {wave!r}")
        absolute_segment_s = cursor_s
        for event_index, event in enumerate(segment["midi_events"]):
            on_s = absolute_segment_s + float(event["on_s"])
            off_s = on_s + float(event["gate_s"])
            on_frame = (offsets[segment_index] + round(float(event["on_s"]) * 48000)
                        - M5_WIRE_D)
            off_frame = (offsets[segment_index]
                         + round((float(event["on_s"]) + float(event["gate_s"])) * 48000)
                         - M5_WIRE_D)
            # legacy-relative (the published scheduler, kept as a control): a
            # write serializes for about 1.55 frames; a fixed reserve of ten
            # frames (sixteen with segment overrides) was subtracted from the
            # wait measured from the previous GATE_OFF, and three from the gate.
            margin = (legacy_margin if legacy_margin is not None
                      else 16 if segment_controls else 10)
            start = len(w)
            if event_index == 0:
                if segment_controls:
                    target_regs = saw_regs if wave == "saw" else regs
                    put(0, 0, A.A_CUT_LO, target_regs["cut_lo"])
                    put(0, 0, A.A_CUT_HI, target_regs["cut_hi"])
                    put(0, 0, A.A_VOL, target_regs["vol"])
                    if saw_drive is not None:
                        put(0, 0, A.A_K, target_regs["k"])
                        put(0, 0, A.A_GAIN, target_regs["gain"])
                        put(0, 0, A.A_OGAIN, target_regs["ogain"])
                wave_code = 0 if wave == "saw" else vf.WAVE_CODE[pulse_shape]
                put(0, 0, A.A_WAVE, wave_code)
            incs = vf.VoiceFx.note_incs(int(event["note"]), regs["detune"])
            put(0, 1, A.A_INC, incs[0])
            put(0, 1, A.A_INC + 1, incs[1]); put(0, 1, A.A_INC + 2, incs[2])
            put(0, 0, A.A_TRACK, vf.VoiceFx.note_track(int(event["note"]), regs["track"]))
            put(0, 0, A.A_GATE_ON, 0)
            bursts.append((on_frame, len(w) - start))
            legacy_waits += ([max(0, round((on_s - previous_off_s) * 48000) - margin)]
                             + [0] * (len(w) - start - 1))
            events.append({"wave": wave, "note": int(event["note"]),
                           "on_s": on_s, "off_s": off_s,
                           "on_frame": on_frame, "off_frame": off_frame})
            put(0, 0, A.A_GATE_OFF, 0)
            bursts.append((off_frame, 1))
            legacy_waits.append(max(0, round(float(event["gate_s"]) * 48000) - 3))
            previous_off_s = off_s
        cursor_s += float(segment["duration_s"]) + segment_silence_s
    if schedule == "legacy-relative":
        waits = legacy_waits
        tail = max(1, round((final_audio_s - previous_off_s) * 48000) - 3)
    else:
        waits = _m5_burst_waits(bursts)
        # main() models last + tail + 1 frames; the scorer needs the decoded
        # WAV to hold round(audio_duration_s * 48000) samples.
        tail = round(final_audio_s * 48000) - events[-1]["off_frame"]
        if tail < 1:
            raise ValueError("infeasible M5 schedule: the last release is past the audio's end")
    w = [(int(wait),) + tuple(cmd[1:]) for wait, cmd in zip(waits, w)]
    return w, tail, {"events": events, "manifest": manifest, "reference_audio": ref_audio,
                    "manifest_sha256": hashlib.sha256(manifest_bytes).hexdigest(),
                    "filter_drive": 0.75, "pulse_shape": pulse_shape,
                    "saw_drive": 0.75 if saw_drive is None else float(saw_drive),
                    "saw_cutoff_hz": effective_saw_cutoff,
                    "saw_cutoff_override": saw_cutoff_hz is not None,
                    "saw_volume_correction_db": float(saw_volume_correction_db),
                    "schedule": schedule, "wire_delay_periods": M5_WIRE_D,
                     "smoke": smoke, "audio_duration_s": final_audio_s}


# ===========================================================================
# The ENSEMBLE stimulus (scorecard family Ensemble: E1A, E1B, E2A).
#
# This is the one stimulus on this bench where BOTH datapaths carry signal at
# once for a whole musical phrase: the mono voice playing the case's bass line
# while the 808 kit plays the case's groove, summed by the master mix, out of
# the I2S pins. Every other stimulus here either plays the voice alone (M5A,
# F1) or strikes drums under a held note for a few thousand frames.
#
# THE STIMULUS IS IMPORTED, NOT RE-DERIVED. `tools/run_case.py` already owns
# the ensemble render -- which patch, which groove, the tempo, the bar count,
# the bus gains -- and the whole point of an `integrated-rtl` anchor is that it
# is the SAME case the `fixed-model` twin scored. A second copy of the
# schedule here would be a bench measuring something adjacent to what ships,
# which is exactly the failure docs/failure-modes.md names. So
# `ensemble_script` imports ENSEMBLE_CASES, PATTERN_DENSE_EXTRA and
# `_bass_line` from run_case and reads `patches.MONO` for the patch itself.
#
# PARTS. `run_case.render_ensemble` answers three questions from ONE render by
# zeroing buses: the final mix, the three per-bus stems (voice / drum-mix /
# body), and each drum stop's row alone. A chip cannot zero a bus, so each of
# those is a SEPARATE RUN here, differing only in the three Q0.15 gain words
# (A_VOL, A_DVOL, A_BVOL) and, for a per-stop part, in which hits are sent.
# The mix and the three stems send a BYTE-IDENTICAL write stream apart from
# those three words, so their writes land in the same frames and "is the
# output the sum of the stems" is a question about the master mix's one rail
# and nothing else -- the same claim run_case makes about `output_fx`.
#
# THE SCHEDULE THE ONSETS ARE MEASURED AGAINST is the frame each stop's
# A_STOPS raise LANDED IN, as predicted from the CS_N pin (the same prediction
# main() independently requires the chip to agree with), not the frame the
# groove asked for. A host write takes about 1.45 frames on this link, so a
# dense cluster of writes delivers a few hundred microseconds late; measuring
# against the pin schedule asks "did the sound appear where the register write
# landed", which is the same question the fixed-model twin asks, while the
# host-to-sound latency is reported separately as a diagnostic rather than
# folded into the metric. Neither number comes from inside the DUT.
ENSEMBLE_BPM = 124.0                 # cases.csv: "Two bars at 124 BPM"
ENSEMBLE_BARS = 2
ENSEMBLE_SECONDS = 6.0               # run_case.render_ensemble's own default
ENSEMBLE_START_S = 0.05
ENSEMBLE_BUS_GAIN = 0.45             # DR 0005's reference drum gains
ENSEMBLE_STEMS = ("mix", "voice", "drum-mix", "body")

#: Frames one 48-bit SPI transaction occupies on this bench, MEASURED rather
#: than assumed: over the 504 writes of `script()` the landing frame advances
#: by 1 frame 277 times and by 2 frames 226 times (mean 1.449), 2026-09-26 on
#: f464bff. Used ONLY to choose `wait_frames` so the groove is delivered near
#: the frame it asks for. Nothing is measured against it: if this constant
#: drifts the run reports a larger host-to-sound latency and, past
#: ENSEMBLE_MAX_LATENCY_FRAMES, REFUSES.
ENSEMBLE_WRITE_FRAMES = 1.449
#: A stop raise delivered more than 5 ms from the frame the groove asked for
#: is no longer this case's stimulus. 5 ms is half the case's own 10 ms event
#: timing tolerance, so a stimulus that passes this check cannot on its own
#: consume the tolerance the measurement needs.
ENSEMBLE_MAX_LATENCY_FRAMES = 240


def ensemble_part_gains(part: str) -> tuple[int, int, int]:
    """(vol, dvol, bvol) for one part, as `run_case.render_ensemble` zeroes the
    buses it is not asking about. `vol` is VOL_REF and not the patch's own
    volume word because render_ensemble takes the voice's VCA output through
    `output_fx(vca, vf.VOL_REF, ...)`."""
    g = dx.accent_reg(ENSEMBLE_BUS_GAIN)
    if part == "mix" or part.startswith("stop:"):
        return (0 if part.startswith("stop:") else vf.VOL_REF, g, g)
    if part == "voice":
        return (vf.VOL_REF, 0, 0)
    if part == "drum-mix":
        return (0, g, 0)
    if part == "body":
        return (0, 0, g)
    raise ValueError(f"unknown ensemble part {part!r}")


def _ensemble_image(put, regs, vol: int, dvol: int, bvol: int):
    """The voice page's boot-time image for an ensemble part. Every register
    `SynthTopModel._regs` reads out of the image is written, so the chip and
    the model start from the same picture and the three bus gains are the only
    thing that distinguishes one part from another."""
    for k, wave in enumerate(regs["waves"]):
        put(0, 0, SEC_V, A.A_WAVE + k, WAVE_CODE[wave])
    for k, weight in enumerate(regs["weights"]):          # 3 oscillators + the noise source
        put(0, 0, SEC_V, A.A_W + k, weight)
    for base, key in ((A.A_AMP, "amp"), (A.A_FILT, "fenv")):
        for j, value in enumerate(regs[key]):
            put(0, 0, SEC_V, base + j, value)
    for name, key in (("A_CUT_LO", "cut_lo"), ("A_CUT_HI", "cut_hi"), ("A_K", "k"),
                      ("A_GAIN", "gain"), ("A_OGAIN", "ogain"), ("A_GLIDE", "glide"),
                      ("A_ROUTE", "route"), ("A_NSEL", "nsel"), ("A_MROUTE", "mroute"),
                      ("A_MMIX", "mmix"), ("A_MWHEEL", "mwheel"), ("A_MPD", "mpd"),
                      ("A_MFD", "mfd"), ("A_DRIFT", "drift")):
        put(0, 0, SEC_V, getattr(A, name), regs.get(key, 0))
    put(0, 0, SEC_V, A.A_VOL, vol)
    put(0, 0, SEC_V, A.A_DVOL, dvol)
    put(0, 0, SEC_V, A.A_BVOL, bvol)
    # ROUTE is 0 for every ensemble part, so the drum filter's own registers
    # never reach the audio. Written anyway, so the image is complete and a
    # future part that engages DFILT does not inherit an undefined context.
    put(0, 0, SEC_V, A.A_DCUT, 1800)
    put(0, 0, SEC_V, A.A_DK, regs["k"])
    put(0, 0, SEC_V, A.A_DGAIN, regs["gain"])
    put(0, 0, SEC_V, A.A_DOGAIN, regs["ogain"])


def ensemble_script(case_id: str, part: str):
    """(sent, tail, info) for one ensemble part: the case's bass line and its
    808 groove over the SPI pins, with the bus gains of `part`.

    `sent` is (wait_frames, flag, sec, addr, data) in send order.  `info`
    carries the intended schedule and, per hit, the INDEX of the A_STOPS write
    that raises it, so main() can turn the bench's pin-predicted landing
    frames into the register schedule the onsets are measured against."""
    sys.path.insert(0, os.path.join(ROOT, "tools"))
    import run_case as rc                       # the ONE definition of this case
    import patches

    if case_id not in rc.ENSEMBLE_CASES:
        raise ValueError(f"{case_id} is not an ensemble case run_case knows")
    if part not in ENSEMBLE_STEMS and not part.startswith("stop:"):
        raise ValueError(f"unknown ensemble part {part!r}")
    patch_name, dense = rc.ENSEMBLE_CASES[case_id]
    name, seq, _ = next(p for p in patches.MONO if p[0].endswith(patch_name))
    n = int(ENSEMBLE_SECONDS * dx.SR)

    # ---- the voice: run_case's bass line, voice_fx's own reference host ------
    kw = dict(seq[0][3])
    notes = [ev[1] for ev in seq]
    line = rc._bass_line(notes, ENSEMBLE_BPM, kw, start_s=ENSEMBLE_START_S)
    kw0 = dict(line[0][3])
    kw0.pop("blep", None)
    glide_on = bool(kw0.pop("glide", False))
    kw0.pop("gate", None)
    regs = vf.VoiceFx.patch_regs(**kw0)
    host = vf.KeyHost(glide="always" if glide_on else "off")
    key_events = []
    for start, note, dur, kwn in line:
        gate = kwn.get("gate", None)
        gate = dur * 0.8 if gate is None else gate
        on = int(start * dx.SR)
        off = min(n - 1, on + max(1, int(gate * dx.SR)))
        if on < n:
            key_events += [(on, "on", note), (off, "off", note)]
    voice_ops = host.writes(key_events, regs)

    # ---- the drums: the case's groove, run_case's own pattern ---------------
    pattern = dict(dx.PATTERN_808)
    if dense:
        for k, row in rc.PATTERN_DENSE_EXTRA.items():
            pattern[k] = row
    hits = [h for h in dx.pattern_hits(pattern, bpm=ENSEMBLE_BPM, bars=ENSEMBLE_BARS,
                                       start_s=ENSEMBLE_START_S) if h[0] < n - 2]
    stop_filter = None
    if part.startswith("stop:"):
        stop_name = part.split(":", 1)[1]
        if stop_name not in dx.STOP_NAMES:
            raise ValueError(f"{stop_name} is not a stop of this chip")
        stop_filter = dx.STOP_NAMES.index(stop_name)
        hits = [h for h in hits if h[1] == stop_filter]
        if not hits:
            raise ValueError(f"{case_id}'s groove never strikes {stop_name}")
    drum_writes = dx.hit_writes(hits, dx.kit_808())

    # ---- one absolute-frame stream, voice image first ------------------------
    vol, dvol, bvol = ensemble_part_gains(part)
    image: list = []
    _ensemble_image(lambda wait, flag, sec, addr, data: image.append((0, flag, sec, addr, data)),
                    regs, vol, dvol, bvol)
    absolute = list(image)
    absolute += [(int(f), 0, SEC_D, int(addr), int(value)) for f, addr, value in drum_writes]
    for op in voice_ops:
        f, kind = int(op[0]), op[1]
        if kind == "INC":
            absolute.append((f, int(bool(op[4])), SEC_V, A.A_INC + int(op[2]), int(op[3])))
        elif kind == "TRACK":
            absolute.append((f, 0, SEC_V, A.A_TRACK, int(op[2])))
        elif kind == "GATE":
            absolute.append((f, 0, SEC_V, A.A_GATE_ON if op[2] else A.A_GATE_OFF, 0))
        elif kind == "TRIG":
            absolute.append((f, 0, SEC_V, A.A_TRIG, 0))
        else:
            raise ValueError(f"the reference host emitted an op this bench cannot send: {op!r}")
    absolute.sort(key=lambda c: c[0])            # stable: accents stay ahead of their raise

    # ---- which sent write raises which hit ----------------------------------
    raises: dict[str, list[dict]] = {}
    for frame, stop, accent in sorted(hits):
        name_of = dx.STOP_NAMES[stop]
        idx = next((i for i, c in enumerate(absolute)
                    if c[0] == frame and c[2] == SEC_D and c[3] == dx.A_STOPS
                    and (c[4] >> stop) & 1), None)
        if idx is None:
            raise ValueError(f"no A_STOPS raise was built for {name_of} at frame {frame}")
        raises.setdefault(name_of, []).append(
            {"intended_frame": frame, "accent": accent, "write_index": idx})

    # ---- absolute frames -> wait_frames, tracking the link's own cost -------
    sent, est = [], 0.0
    for frame, flag, sec, addr, data in absolute:
        wait = max(0, int(round(frame - est - ENSEMBLE_WRITE_FRAMES)))
        sent.append((wait, flag, sec, addr, data))
        est += ENSEMBLE_WRITE_FRAMES + wait
    # Run to exactly ENSEMBLE_SECONDS, plus a small margin so the run cannot be
    # SHORT of the case's length when the link's cost differs from the constant
    # above by a frame or two. The scorer truncates to the case's own length.
    tail = max(1, n - int(round(est)) + 8)
    info = {"case_id": case_id, "part": part, "patch": name, "dense": bool(dense),
            "bpm": ENSEMBLE_BPM, "bars": ENSEMBLE_BARS, "seconds": ENSEMBLE_SECONDS,
            "case_frames": n, "bus_gain": ENSEMBLE_BUS_GAIN, "limiter": False,
            "gains": {"vol": vol, "dvol": dvol, "bvol": bvol},
            "stop_filter": stop_filter, "raises": raises,
            "scheduled_hits": len(hits), "voice_notes": len(line),
            "writes": len(sent)}
    return sent, tail, info


def ensemble_schedule(info: dict, wr) -> dict:
    """The register schedule the onsets are measured against: for every hit,
    the frame its A_STOPS raise LANDED in according to the CS_N pin, and the
    period of the I2S stream that carries the first sample of that frame.

    Contract 13 (D = 1): the sample strobed in frame f leaves in LRCLK period
    f + 1, and the decoded WAV is indexed by period -- so a stop that fires in
    the frame its raise landed in first appears in the WAV one period later.
    That single frame (20.8 us) is put in here, at the point of use, rather
    than left for a scorer to forget."""
    out: dict[str, list[dict]] = {}
    worst, worst_stop, worst_at = 0, "", -1
    for stop, events in sorted(info["raises"].items()):
        rows = []
        for event in events:
            row = wr[event["write_index"]]
            landed = int(row[5])
            latency = landed - event["intended_frame"]
            if abs(latency) > abs(worst):
                worst, worst_stop, worst_at = latency, stop, event["intended_frame"]
            rows.append({"intended_frame": event["intended_frame"], "landed_frame": landed,
                         "latency_frames": latency, "accent": event["accent"],
                         "i2s_period": landed + 1})
        out[stop] = rows
    return {"case_id": info["case_id"], "part": info["part"], "patch": info["patch"],
            "dense": info["dense"], "bpm": info["bpm"], "bars": info["bars"],
            "seconds": info["seconds"], "case_frames": info["case_frames"],
            "bus_gain": info["bus_gain"], "gains": info["gains"],
            "scheduled_hits": info["scheduled_hits"], "voice_notes": info["voice_notes"],
            "i2s_delay_periods": 1, "sample_rate_hz": 48000,
            "worst_latency_frames": worst, "worst_latency_stop": worst_stop,
            "worst_latency_intended_frame": worst_at, "stops": out}


#: plan074 D. The F1 calibrated operating point through the SPI pins.
F1CAL_CUTOFFS = (250, 1000, 4000)          # the F1A/F1B/F1C commanded cutoffs
F1CAL_SEGMENT_S = 0.025
F1CAL_FAULTS = ("LEGACY_WORDS",)
_F1CAL_WORD_ADDRS = ("A_GAIN", "A_OGAIN", "A_DGAIN", "A_DOGAIN")


def f1cal_script(calibration: str, fault: str | None = None):
    """A saw (note 45) held through the ladder under `calibration` at res 0,
    drive 1.0 (the F1 settings), the cutoff knob stepped through 250 / 1000 /
    4000 Hz, then the resonance knob to 0.5 at 1 kHz -- the second host path
    through the gain/ogain conversion. Returns (sent, requested, tail, info).

    `requested` is what the host image asks for. `sent` is what goes on the
    pins: identical, unless `fault` is LEGACY_WORDS, in which case every
    gain/ogain word is the LEGACY conversion's while the image still names the
    calibration -- the #231 constructor-only trap moved onto the wire."""
    if fault not in (None, *F1CAL_FAULTS):
        raise ValueError(f"unknown f1cal fault {fault!r}")
    patch = dict(waves=("saw", "saw", "saw"), detune=(0.0, 0.0, 0.0), mix=(1.0, 0.0, 0.0),
                 noise=0.0, cutoff=(F1CAL_CUTOFFS[0],) * 2, q=0.0, drive=1.0,
                 amp=(0.001, 0.25, 1.0, 0.05), fenv=(0.004, 0.30, 1.0, 0.10), track=0.0,
                 vol=0.45, mod_mix=0.0, mod_wheel=0.0, osc_mod=False, filt_mod=False,
                 filter_calibration=calibration)
    regs = vf.VoiceFx.patch_regs(**patch)
    if regs.get("filter_calibration") != calibration:
        raise ValueError(f"host image does not record calibration {calibration!r}")
    legacy = vf.ladder_regs(regs["res"], regs["drive"])
    req, sent = [], []

    def put(wait, flag, addr_name, data, legacy_data=None):
        addr = getattr(A, addr_name)
        req.append((int(wait), int(flag), SEC_V, int(addr), int(data)))
        bad = (fault == "LEGACY_WORDS" and legacy_data is not None)
        sent.append((int(wait), int(flag), SEC_V, int(addr),
                     int(legacy_data if bad else data)))

    def put_raw(wait, flag, addr, data):
        req.append((int(wait), int(flag), SEC_V, int(addr), int(data)))
        sent.append(req[-1])

    for k, wave in enumerate(regs["waves"]):
        put_raw(0, 0, A.A_WAVE + k, WAVE_CODE[wave])
    for k, weight in enumerate(regs["weights"]):
        put_raw(0, 0, A.A_W + k, weight)
    for base, key in ((A.A_AMP, "amp"), (A.A_FILT, "fenv")):
        for k, value in enumerate(regs[key]):
            put_raw(0, 0, base + k, value)
    for name, key in (("A_CUT_LO", "cut_lo"), ("A_CUT_HI", "cut_hi"), ("A_K", "k"),
                      ("A_GLIDE", "glide"), ("A_VOL", "vol"), ("A_ROUTE", "route"),
                      ("A_NSEL", "nsel"), ("A_MROUTE", "mroute"), ("A_MMIX", "mmix"),
                      ("A_MWHEEL", "mwheel"), ("A_MPD", "mpd"), ("A_MFD", "mfd")):
        put(0, 0, name, regs.get(key, 0))
    put(0, 0, "A_GAIN", regs["gain"], legacy[1])
    put(0, 0, "A_OGAIN", regs["ogain"], legacy[2])
    put(0, 0, "A_DVOL", 0); put(0, 0, "A_BVOL", 0)
    put(0, 0, "A_DCUT", F1CAL_CUTOFFS[0]); put(0, 0, "A_DK", regs["k"])
    put(0, 0, "A_DGAIN", regs["gain"], legacy[1]); put(0, 0, "A_DOGAIN", regs["ogain"], legacy[2])
    incs = vf.VoiceFx.note_incs(45, regs["detune"])
    put_raw(4, 1, A.A_INC, incs[0])
    put_raw(0, 1, A.A_INC + 1, incs[1])
    put_raw(0, 1, A.A_INC + 2, incs[2])
    put(0, 0, "A_TRACK", vf.VoiceFx.note_track(45, regs["track"]))
    put(0, 0, "A_GATE_ON", 0)
    seg = round(F1CAL_SEGMENT_S * 48000)
    points = [{"cutoff_hz": F1CAL_CUTOFFS[0], "res": 0.0, "gain": regs["gain"],
               "ogain": regs["ogain"]}]
    for cut in F1CAL_CUTOFFS[1:]:
        put(seg, 0, "A_CUT_LO", cut); put(0, 0, "A_CUT_HI", cut)
        points.append({"cutoff_hz": cut, "res": 0.0, "gain": regs["gain"],
                       "ogain": regs["ogain"]})
    # the resonance knob, through the SAME common conversion the SPI host uses
    k5, g5, og5 = vf.ladder_regs(0.5, regs["drive"], calibration)
    _, lg5, log5 = vf.ladder_regs(0.5, regs["drive"])
    put(seg, 0, "A_CUT_LO", 1000); put(0, 0, "A_CUT_HI", 1000)
    put(0, 0, "A_K", k5); put(0, 0, "A_GAIN", g5, lg5); put(0, 0, "A_OGAIN", og5, log5)
    points.append({"cutoff_hz": 1000, "res": 0.5, "gain": g5, "ogain": og5})
    put(seg, 0, "A_GATE_OFF", 0)
    tail = round(0.020 * 48000)
    return sent, req, tail, {"calibration": calibration, "fault": fault, "points": points,
                             "legacy_words_res0": list(legacy[1:]),
                             "legacy_words_res05": [lg5, log5],
                             "image": {k: regs[k] for k in ("k", "gain", "ogain", "res",
                                                            "drive", "filter_calibration")}}


def write_cmds(path: str, w) -> None:
    with open(path, "w") as fh:
        for wait, flag, sec, addr, data in w:
            fh.write(f"{wait} {flag} {sec} {addr} {data}\n")


def resolve_sources(rtl_dir: str | None, voice_only: bool = False):
    """Which file each source name is actually taken from. A `--rtl DIR` that
    holds some of them swaps exactly those; everything else stays rtl-sketch's.
    Returned so that the run can SAY which top level it built rather than
    leaving it to be inferred -- this project has published area figures for a
    chip whose drum section was a placeholder.

    This resolved list is the SINGLE AUTHORITATIVE source set: the compile
    reads it, the provenance record hashes it, and fpga/build_arty.py's gate
    checks its hashes. uart_bridge.v belongs here (synth_top elaborates it
    under WITH_UART=1 and the Arty wrapper instantiates it) -- it was once
    appended out of band by one caller, which is how a build's required
    source went missing from the verification hashes and CI went red.

    voice_only swaps SRCS for VOICE_ONLY_SRCS: the voice alone compiles no drum
    source and a different top, so the bench cannot elaborate the joined chip
    and call it the voice."""
    names = list(VOICE_ONLY_SRCS if voice_only else SRCS) + ["tb_top_bx.v"]
    out = []
    for n in names:
        alt = os.path.join(rtl_dir, n) if rtl_dir else None
        out.append((n, alt if alt and os.path.exists(alt) else os.path.join(HERE, n)))
    bridge = os.path.join(rtl_dir, "uart_bridge.v") if rtl_dir \
        else os.path.join(HERE, "uart_bridge.v")
    if os.path.exists(bridge):
        out.append(("uart_bridge.v", bridge))
    return out


def provenance(srcs) -> dict:
    """The exact build, recorded: the source commit, every source file's SHA-256
    and where it came from, and the generated ROM images the design reads."""
    def sha(path):
        with open(path, "rb") as fh: return hashlib.sha256(fh.read()).hexdigest()[:12]
    try:
        commit = subprocess.run(["git", "-C", ROOT, "rev-parse", "--short", "HEAD"],
                                capture_output=True, text=True).stdout.strip() or "?"
        dirty = bool(subprocess.run(["git", "-C", ROOT, "status", "--porcelain"],
                                    capture_output=True, text=True).stdout.strip())
    except Exception:
        commit, dirty = "?", False
    gen = {}
    for n in ("tanh16.hex", "tanh256.hex"):                 # generated inputs the RTL $readmemh's
        f = os.path.join(HERE, n)
        if os.path.exists(f): gen[n] = sha(f)
    files = {n: (sha(f), "rtl-sketch" if os.path.dirname(f) == HERE else os.path.dirname(f))
             for n, f in srcs}
    return dict(commit=commit + ("-dirty" if dirty else ""), files=files, generated=gen)


# the bench's own report lines, which are preconditions of the comparison and
# not decoration: a run where a datapath was still busy at the tick, or a frame
# had no sample, is not a run whose audio means anything.
RE_BUSY = re.compile(r"datapath busy at a tick: (\d+).*overrun (\d+); overflow (\d+)")
RE_STRB = re.compile(r"sample strobed in (\d+) frames, MISSING in (\d+), worst strobe cycle (\d+)")
# Which top the bench elaborated, from its own report line: never inferred from
# the command, because a launcher that dropped the selection would otherwise
# simulate the joined chip and call it the voice alone.
RE_TOPSEL = re.compile(r"tb_top_bx: top selection (synth_top_voice|synth_top) ")
TOPS = {True: "synth_top_voice", False: "synth_top"}
KIT_ABSENT = "DRUMS_ABSENT"   # --inject name: the voice-only top under a drum stimulus


def simulate(defines, outdir, frames, timeout_s=5400.0, rtl_dir=None,
             simulator="iverilog", envtrace_path=None, voice_only=False):
    tag = "_".join(d.replace("INJECT_BUG_", "") for d in defines) or "base"
    if voice_only:
        tag += "_voice_only"                 # each top selection keeps its own outputs
    out = {k: os.path.join(outdir, f"top_{k}_{tag}.txt") for k in ("i2s", "samp", "wrs")}
    if envtrace_path:
        out["envtrace"] = envtrace_path
    for f in out.values():
        if os.path.exists(f): os.remove(f)
    resolved = resolve_sources(rtl_dir, voice_only)
    srcs = [f for _, f in resolved]
    # The top selection reaches the bench as a compile define (tb_top_bx.v), kept
    # apart from `defines`, which name the voice the model must select.
    compile_defs = list(defines) + (["VOICE_ONLY"] if voice_only else [])
    if simulator == "iverilog":
        iverilog, vvp = tool("iverilog"), tool("vvp")
        if not iverilog or not vvp:
            print("verify_synth_top: iverilog/vvp not on PATH (or set OSS_CAD_SUITE)"); return None
        executable = os.path.join(outdir, f"tb_top_bx_{tag}.vvp")
        compile_cmd = [iverilog, "-g2012", "-o", executable] + [f"-D{d}" for d in compile_defs] + srcs
    elif simulator == "verilator":
        verilator = shutil.which("verilator")
        if not verilator:
            print("verify_synth_top: Verilator not on PATH"); return None
        mdir = os.path.join(outdir, f"obj_top_bx_{tag}")
        os.makedirs(mdir, exist_ok=True)
        executable = os.path.join(mdir, "tb_top_bx")
        compile_cmd = [verilator, "--binary", "--timing", "-Wno-fatal",
                       "--top-module", "tb_top_bx", "--Mdir", mdir, "-o", executable]
        compile_cmd += [f"-D{d}" for d in compile_defs] + srcs
    else:
        raise ValueError(f"unknown simulator {simulator!r}")
    r = subprocess.run(compile_cmd, cwd=HERE, capture_output=True, text=True)
    if r.returncode != 0:
        print(f"verify_synth_top: {simulator} compile failed:\n" + r.stdout + r.stderr); return None
    try:
        run_cmd = ([tool("vvp"), "-n", executable] if simulator == "iverilog" else [executable])
        r = subprocess.run(run_cmd + [f"+cmd={os.path.join(outdir, 'top_bx_cmds.txt')}",
                            f"+i2s={out['i2s']}", f"+samp={out['samp']}", f"+wrs={out['wrs']}",
                            f"+frames={frames}"] +
                           ([f"+env={envtrace_path}"] if envtrace_path else []),
                           cwd=HERE, capture_output=True, text=True, timeout=timeout_s)
    except subprocess.TimeoutExpired:
        print("verify_synth_top: simulation timed out"); return None
    report = [l for l in r.stdout.splitlines() if l.startswith("tb_top_bx")]
    sys.stdout.write("".join("  sim: " + l + "\n" for l in report))
    if r.returncode != 0 or not os.path.exists(out["i2s"]):
        print("verify_synth_top: vvp failed:\n" + r.stdout + r.stderr); return None
    out["report"] = report
    out["sources"] = resolved
    m = RE_TOPSEL.search("\n".join(report))
    out["top_selection"] = m.group(1) if m else None
    return out


def rows(path):
    return [ln.split() for ln in open(path).read().splitlines() if ln.strip()]


# What the last run actually found. A negative control must be checked against
# the failure it was RECORDED to cause, not merely against a non-zero status:
# an expectation satisfied by the wrong failure is not evidence.
LAST: dict = {}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--inject", default=None); ap.add_argument("--expect-fail", action="store_true")
    ap.add_argument("--short", action="store_true"); ap.add_argument("--frames", type=int, default=None)
    ap.add_argument("--voice-only", action="store_true",
                    help="build the voice alone (rtl-sketch/synth_top_voice.v, no drum source) and keep its outputs apart")
    ap.add_argument("--osc2x", action="store_true",
                    help="select the measured 2x saw chain in RTL and Python model")
    ap.add_argument("--pulse2x", action="store_true", help="select 2x rectangular oscillators in model and RTL")
    ap.add_argument("--filter2x", action="store_true",
                    help="select causal reconstructed 2x filter and pulse-duty challenger")
    ap.add_argument("--m5a", action="store_true",
                    help="play the frozen Mono M5A reference phrase through SPI and I2S")
    ap.add_argument("--m5a-smoke", action="store_true",
                    help="short SPI-to-I2S M5A pitch/waveform integration check; no envelope claim")
    ap.add_argument("--m5a-pulse-shape", choices=("square", "pulse15", "pulse25", "pulse29"),
                    default="pulse29", help="supported rectangular shape for M5A pulse segments")
    ap.add_argument("--m5a-saw-cutoff-hz", type=int, default=None,
                    help="saw-only cutoff override sent through SPI on each saw segment")
    ap.add_argument("--m5a-saw-volume-correction-db", type=float, default=0.0,
                    help="saw-only final-volume correction sent through SPI")
    ap.add_argument("--m5a-saw-drive", type=float, default=None,
                    help="saw-only ladder drive (the #333 operating point); pulse keeps 0.75")
    ap.add_argument("--m5a-manifest", default=os.path.join(ROOT, "docs/scorecard/mono-m5a-miniv3/manifest.json"))
    ap.add_argument("--m5a-schedule", choices=M5_SCHEDULES, default="absolute",
                    help="M5 write schedule (#372); legacy-relative is the control "
                         "the schedule check must REFUSE")
    ap.add_argument("--wav-out", default=None,
                    help="write decoded left-channel I2S samples to an int16 WAV")
    ap.add_argument("--simulator", choices=("iverilog", "verilator"), default="iverilog",
                    help="RTL event engine (Verilator is substantially faster for complete phrases)")
    ap.add_argument("--rtl", default=None,
                    help="take sources this directory holds from there (the start-red path)")
    ap.add_argument("--outdir", default=os.path.join(HERE, "build"))
    ap.add_argument("--f1cal-smoke", default=None, metavar="CALIBRATION",
                    help="plan074 D: the F1 calibrated operating point through the SPI pins; "
                         "asserts the calibration's gain/ogain words arrive and the I2S "
                         "wire equals the model driven by the REQUESTED image")
    ap.add_argument("--f1cal-fault", default=None, choices=F1CAL_FAULTS,
                    help="negative control: the image names the calibration, the pins "
                         "carry the legacy gain/ogain words; must fail (exit 1)")
    ap.add_argument("--ensemble", default=None, metavar="CASE",
                    help="play a scorecard Ensemble case (E1A, E1B, E2A) through SPI and I2S: "
                         "the case's bass line on the voice AND its 808 groove on the drum "
                         "section, summed by the master mix")
    ap.add_argument("--ensemble-part", default="mix",
                    help="which part of the ensemble render this run is: mix, voice, drum-mix, "
                         "body, or stop:<NAME> for one drum row alone (run_case.render_ensemble's "
                         "own decomposition, one run per part because a chip cannot zero a bus)")
    ap.add_argument("--schedule-out", default=None,
                    help="write the pin-predicted register schedule of an --ensemble run to JSON")
    ap.add_argument("--clap-phrase", action="store_true",
                    help="plan084: the L2 clap phrase (re-strikes around the final strike, CP<->MA "
                         "while sounding, RESET mid-train, every stop at accent 2 under the note) "
                         "through SPI and I2S; writes clap-phrase.json with coverage and headroom")
    ap.add_argument("--envtrace", action="store_true",
                    help="write diagnostic voice gate/envelope registers per frame")
    ap.add_argument("--drum-solo", default=None, metavar="SOUND",
                    help="one hit of SOUND from the shipped kit, solo, at the scorecard's "
                         "DVOL = BVOL = 0.45 with the voice silent, through SPI and I2S; "
                         "writes drum-solo.json and, with --wav-out, the aligned window "
                         "run_case.render_drum_solo measures")
    ap.add_argument("--drum-accent", type=float, default=1.0,
                    help="accent of the solo strike (run_case uses 1.0)")
    ap.add_argument("--drum-seconds", type=float, default=None,
                    help="shorten the solo for a smoke run; the scoring script refuses a "
                         "window that is not the case's full SOLO_SECONDS, so a short run "
                         "cannot be scored as the case")
    a = ap.parse_args(argv)
    # The "kit is gone" control. It is spelled as an injection, not as
    # --voice-only, so that its clean baseline is the SAME command without it:
    # the joined chip passing the same drum-bearing stimulus (tools/run_controls.py).
    if a.inject == KIT_ABSENT:
        a.voice_only = True
    if a.drum_solo and (a.m5a or a.m5a_smoke or a.f1cal_smoke or a.clap_phrase or a.ensemble):
        ap.error("--drum-solo is its own stimulus")
    if a.f1cal_fault and not a.f1cal_smoke:
        ap.error("--f1cal-fault requires --f1cal-smoke")
    if a.schedule_out and not a.ensemble:
        ap.error("--schedule-out requires --ensemble")
    if a.ensemble and (a.m5a or a.m5a_smoke or a.f1cal_smoke or a.clap_phrase or a.drum_solo):
        ap.error("--ensemble is a separate stimulus from --m5a, --f1cal-smoke, --clap-phrase "
                 "and --drum-solo")
    if a.f1cal_smoke:
        if a.m5a or a.m5a_smoke:
            ap.error("--f1cal-smoke and --m5a are separate stimuli")
        a.filter2x = True                     # the selected filter path only
    if a.filter2x or a.pulse2x:
        a.osc2x = True
    a.outdir = os.path.abspath(a.outdir); os.makedirs(a.outdir, exist_ok=True)
    if a.rtl:
        a.rtl = os.path.abspath(a.rtl)
        if not os.path.isdir(a.rtl):
            print(f"verify_synth_top: REFUSED -- --rtl {a.rtl} is not a directory"); return 2

    m5a = None
    case_id = "M5A"
    if a.m5a or a.m5a_smoke:
        a.m5a = True
        if not a.osc2x:
            print("verify_synth_top: REFUSED -- M5A requires the selected 2x saw candidate")
            return 2
        try:
            cmds, tail, m5a = m5a_script(a.m5a_manifest, smoke=a.m5a_smoke,
                                         pulse_shape=a.m5a_pulse_shape,
                                         saw_cutoff_hz=a.m5a_saw_cutoff_hz,
                                         saw_volume_correction_db=a.m5a_saw_volume_correction_db,
                                         saw_drive=a.m5a_saw_drive,
                                         schedule=a.m5a_schedule)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            print(f"verify_synth_top: REFUSED -- M5A stimulus: {exc}")
            return 2
        case_id = m5a["manifest"].get("case_id")
        if case_id not in ("M5A", "M5B"):
            print("verify_synth_top: REFUSED -- unsupported Mono manifest case"); return 2
        cover = {}
    elif a.f1cal_smoke:
        try:
            cmds, f1cal_req, tail, f1cal = f1cal_script(a.f1cal_smoke, a.f1cal_fault)
        except (ValueError, vf.CalibrationError) as exc:
            print(f"verify_synth_top: REFUSED -- F1 calibration stimulus: {exc}")
            return 2
        cover = {}
        print(f"verify_synth_top: F1 calibration {f1cal['calibration']}: requested image "
              f"{f1cal['image']}; points {f1cal['points']}"
              + (f"; FAULT {a.f1cal_fault}: the pins carry legacy words "
                 f"{f1cal['legacy_words_res0']} / {f1cal['legacy_words_res05']}"
                 if a.f1cal_fault else ""))
    elif a.clap_phrase:
        cmds, tail, clap = clap_script()
        cover = {}
    elif a.drum_solo:
        try:
            cmds, tail, drum_spec = drum_solo_script(a.drum_solo, accent=a.drum_accent,
                                                     seconds=a.drum_seconds)
        except (ValueError, KeyError) as exc:
            print(f"verify_synth_top: REFUSED -- drum solo stimulus: {exc}")
            return 2
        cover = {}
    elif a.ensemble:
        try:
            cmds, tail, ens = ensemble_script(a.ensemble, a.ensemble_part)
        except (OSError, ValueError, KeyError, StopIteration) as exc:
            print(f"verify_synth_top: REFUSED -- ensemble stimulus: {exc}")
            return 2
        cover = {}
    else:
        cmds, tail, cover = script(a.short)
    # The stimulus must reach the cases this bench claims, or it is not the
    # bench it says it is. Checked BEFORE the simulation, so a stimulus edit
    # that quietly drops a circuit refuses instead of passing.
    focused = (a.m5a or bool(a.f1cal_smoke) or a.clap_phrase
               or bool(a.drum_solo) or bool(a.ensemble))
    if not focused:
        missing = [dx.STOP_NAMES[i] for i in range(dx.N_STOPS) if i not in cover["stops"]]
        pairs = {b for _, b in dx.PAIRS}
        if missing:
            print(f"verify_synth_top: REFUSED -- the stimulus never strikes {', '.join(missing)}: "
                  f"{len(cover['stops'])} of {dx.N_STOPS} circuits"); return 2
        if not pairs.issubset(set(cover["swapped"])):
            print(f"verify_synth_top: REFUSED -- the stimulus never selects "
                  f"{', '.join(sorted(pairs - set(cover['swapped'])))}: "
                  f"{cover['sounds']} of {len(dx.SOUND_NAMES)} sounds"); return 2
        if not (cover["drum_reset"] and cover["voice_reset"]):
            print("verify_synth_top: REFUSED -- the stimulus does not reset both pages during activity")
            return 2
    if a.voice_only:
        # The voice alone has no drum page. A stimulus that writes one cannot
        # pass, so it is refused rather than run as a verification -- unless the
        # caller asked for a negative control, in which case it must go red.
        drum_writes = sum(1 for c in cmds if c[2] == SEC_D)
        if drum_writes and a.inject != KIT_ABSENT:
            print(f"verify_synth_top: REFUSED -- --voice-only has no drum page and this stimulus "
                  f"writes {drum_writes} drum register(s); the control for a chip that cannot play "
                  f"the kit is --inject {KIT_ABSENT} --expect-fail"); return 2
    write_cmds(os.path.join(a.outdir, "top_bx_cmds.txt"), cmds)
    print(f"verify_synth_top: {len(cmds)} writes over the pins "
          f"({sum(1 for c in cmds if c[2] == SEC_V)} voice, {sum(1 for c in cmds if c[2] == SEC_D)} drum), "
          f"{tail} frames after the last")
    if a.m5a:
        detail = ("smoke: envelope completion not claimed" if m5a["smoke"] else
                  f"{m5a['manifest']['timeline']['phrase_s']:.3f} s phrase and complete release")
        effective_pulse = ("pulse479" if a.filter2x and m5a["pulse_shape"] == "pulse29"
                           else m5a["pulse_shape"])
        effective_duty = vf.DUTY[effective_pulse] / vf.CYCLE
        print(f"verify_synth_top: {case_id} controls: pulse={m5a['pulse_shape']}; "
              f"effective pulse={effective_pulse} ({100.0 * effective_duty:.2f}% duty); "
              f"saw cutoff={m5a['saw_cutoff_hz']} Hz; "
              f"saw volume correction={m5a['saw_volume_correction_db']:+.5f} dB")
        print(f"verify_synth_top: {case_id} stimulus has {len(m5a['events'])} note events, "
              f"{detail}; "
              f"selected filter drive {m5a['filter_drive']:.2f}; "
              f"pulse {m5a['pulse_shape']}; saw cutoff {m5a['saw_cutoff_hz']} Hz; "
              f"saw volume correction {m5a['saw_volume_correction_db']:+.5f} dB; "
              + (f"saw drive {m5a['saw_drive']:.2f}; " if m5a['saw_drive'] != 0.75 else "")
              + f"reference sha256 {m5a['manifest']['audio']['sha256']}")
    elif a.f1cal_smoke:
        print(f"verify_synth_top: F1 calibration stimulus: saw note 45, drive 1.0, cutoff "
              f"{' / '.join(str(c) for c in F1CAL_CUTOFFS)} Hz at res 0 then res 0.5 at 1 kHz, "
              f"{F1CAL_SEGMENT_S * 1000:.0f} ms each; no drum section")
    elif a.drum_solo:
        print(f"verify_synth_top: drum solo {drum_spec['sound']} "
              f"(circuit {drum_spec['stop']} of {dx.N_STOPS}) at accent {drum_spec['accent']:.2f}, "
              f"{drum_spec['seconds']:.2f} s / {drum_spec['n_render']} frames, both drum buses 0.45, "
              f"the voice silent; ROUTE = 0")
    elif a.ensemble:
        print(f"verify_synth_top: ENSEMBLE {ens['case_id']} part {ens['part']}: patch "
              f"{ens['patch']}, {'dense' if ens['dense'] else 'sparse'} groove, "
              f"{ens['bpm']:.0f} BPM, {ens['bars']} bars, {ens['seconds']:.3f} s "
              f"({ens['case_frames']} frames), no limiter")
        print(f"verify_synth_top: {ens['case_id']} ensemble gains: vol={ens['gains']['vol']}, "
              f"dvol={ens['gains']['dvol']}, bvol={ens['gains']['bvol']}; "
              f"{ens['voice_notes']} voice notes and {ens['scheduled_hits']} drum hits over "
              f"{len(ens['raises'])} stop(s): {', '.join(sorted(ens['raises']))}")
    elif a.clap_phrase:
        print(f"verify_synth_top: clap phrase: {clap['cp_hits']} CP strikes around the final-strike "
              f"boundary, CP<->MA while sounding, a drum RESET mid-train, every stop at accent 2 "
              f"under the held note at DVOL = BVOL = 0.45")
    else:
        print(f"verify_synth_top: stimulus covers {len(cover['stops'])} of {dx.N_STOPS} circuits and "
              f"{cover['sounds']} of {len(dx.SOUND_NAMES)} sounds "
              f"({', '.join(dx.STOP_NAMES[i] for i in cover['stops'])}; swapped to "
              f"{', '.join(cover['swapped'])}), both pages reset while sounding")
    defines = (["VOICE_OSC_2X"] if a.osc2x else [])
    if a.filter2x:
        defines.append("VOICE_FILTER_2X")
    if a.pulse2x:
        defines.append("VOICE_PULSE_2X")
    if a.inject:
        defines.append(f"INJECT_BUG_{a.inject}")
    config = ("2x saw + causal 2x filter candidate" if a.filter2x else
              "2x saw candidate" if a.osc2x else "legacy single-rate waveform")
    print(f"verify_synth_top: selected {config}; compile defines: {', '.join(defines) or '(none)'}"
          + (", VOICE_ONLY" if a.voice_only else ""))
    # Two lines: tools/i2s_transcript.py reads the backend declaration as a whole line.
    print(f"verify_synth_top: simulator backend {a.simulator}")
    print(f"verify_synth_top: top selection asked for {TOPS[a.voice_only]} "
          f"({'the voice alone' if a.voice_only else 'the joined chip'})")
    # The bench closes I2S at the final sample boundary and drops the three
    # serializer periods still in flight.  Give the M5A transport check three
    # drain frames so its *modelled* phrase length remains unchanged while the
    # wire has time to emit its complete final periods.
    sim_frames = tail + (3 if focused else 0)
    envtrace_path = os.path.join(a.outdir, "top_envtrace.txt") if a.envtrace else None
    out = simulate(defines, a.outdir, sim_frames, rtl_dir=a.rtl, simulator=a.simulator,
                   envtrace_path=envtrace_path, voice_only=a.voice_only)
    if out is None:
        return 2
    # ---- WHICH top was built: reported by the bench, checked here -----------------
    # The selection reaches the bench as a compile define and a different source
    # list. A launcher that dropped it would simulate the joined chip and call
    # it the voice alone, so the bench names what it elaborated.
    want_sel = TOPS[a.voice_only]
    if out["top_selection"] is None:
        print("verify_synth_top: REFUSED -- the bench did not report which top it "
              "elaborated; it cannot be checked and will not be assumed"); return 2
    if out["top_selection"] != want_sel:
        print(f"verify_synth_top: REFUSED -- the bench elaborated {out['top_selection']} "
              f"and {want_sel} was asked for"); return 2
    LAST.update(top_selection=out["top_selection"])

    # ---- WHICH top level was built, recorded, not inferred -------------------
    pv = provenance(out["sources"])
    swapped_in = sorted(n for n, (_, where) in pv["files"].items() if where != "rtl-sketch")
    top_file = TOPS[a.voice_only] + ".v"
    drums = ("" if a.voice_only else
             f", drum_kit.v {pv['files']['drum_kit.v'][0]}, drum_regs.v {pv['files']['drum_regs.v'][0]}")
    print(f"verify_synth_top: built from {pv['commit']}, outdir {a.outdir}; "
          f"{top_file} {pv['files'][top_file][0]}{drums}"
          + (f"; ROMs " + ", ".join(f"{k} {v}" for k, v in sorted(pv["generated"].items())) if pv["generated"] else "")
          + (f"; {len(swapped_in)} source(s) taken from {a.rtl}: {', '.join(swapped_in)}" if swapped_in
             else "; every source from rtl-sketch/"))
    LAST.update(provenance=pv, cover=cover, rtl_dir=a.rtl,
                oscillator_config=config, compile_defines=defines, top_selection=out["top_selection"])

    # ---- the deadline, the overrun and the strobe: preconditions, asserted ----
    rep = "\n".join(out["report"])
    mb, ms = RE_BUSY.search(rep), RE_STRB.search(rep)
    if not mb or not ms:
        print("verify_synth_top: REFUSED -- the bench did not report the frame budget; "
              "it cannot be checked and will not be assumed"); return 2
    busy, overrun, overflow = (int(x) for x in mb.groups())
    strobed, missing_s, worst = (int(x) for x in ms.groups())
    LAST.update(busy_at_tick=busy, overrun=overrun, overflow=overflow,
                frames_no_sample=missing_s, worst_strobe_cycle=worst)
    if busy or overrun or overflow or missing_s or worst >= 256:
        print(f"verify_synth_top: FAIL -- the frame budget was not met: a datapath was busy at "
              f"{busy} tick(s), overrun {overrun}, link overflow {overflow}, {missing_s} frame(s) "
              f"with no sample, worst strobe cycle {worst} of 256")
        return 1
    # An apparatus precondition, reported where it is used. The LRCLK transition
    # is cycle 128 (cyc[7]). i2s_tx latches the period's word from `held` at
    # cycle 255 and the right slot re-reads at cycle 127; if the core has not
    # strobed a NEW sample by then, `held` still equals `cur` and a right-channel
    # defect emits a stream bit-identical to the correct one. Revision 10's drum
    # section pushed the strobe from cycle 124 to 156, so that is now the case
    # and INJECT_BUG_I2S_SWAP no longer discriminates here. The audio is correct
    # either way -- what is lost is a negative control, and it is said out loud
    # rather than left in a list of controls that no longer fire.
    if worst >= 128:
        print(f"verify_synth_top: NOTE -- the core strobes its sample as late as cycle {worst} of 256, "
              f"past the LRCLK transition at 128 ({100 * (256 - worst) / 256:.0f} % of the frame still "
              f"spare, no overrun). A right-channel-only defect is INVISIBLE at the pins in this "
              f"configuration: see the I2S_SWAP entry in the Makefile's controls target")

    # ---- what the chip says it received, and when --------------------------
    wr = rows(out["wrs"])
    if len(wr) != len(cmds):
        print(f"verify_synth_top: FAIL -- {len(wr)} writes reached the register port, {len(cmds)} were sent")
        if not wr: return 2
    bad = 0
    for (want, got) in zip(cmds, wr):
        if (int(got[1]), int(got[2]), int(got[3]), int(got[4])) != (want[1], want[2], want[3], want[4] & 0xFFFFFFFF):
            bad += 1
    LAST.update(writes_bad=bad, writes_seen=len(wr), writes_sent=len(cmds))
    if bad:
        print(f"verify_synth_top: FAIL -- {bad} of {len(cmds)} writes arrived corrupted "
              f"(run verify_ctl.py: that is the link, not the datapath)")
        return 1
    # the landing frame the PIN predicts, and whether the chip agreed
    pred_bad = sum(1 for g in wr if len(g) > 5 and int(g[5]) >= 0 and int(g[5]) != int(g[0]))
    no_pred = sum(1 for g in wr if len(g) <= 5 or int(g[5]) < 0)
    LAST.update(frame_pred_bad=pred_bad, frame_no_pred=no_pred)
    if pred_bad or no_pred:
        print(f"verify_synth_top: FAIL -- {pred_bad} write(s) landed in a frame the CS_N pin did not "
              f"predict, {no_pred} with no prediction at all: the link's timing is not DR 0007 section 5's")
        return 1
    # drive the model from the PREDICTION, not from what the chip reported
    model_writes = [(int(g[5]), int(g[1]), int(g[2]), int(g[3]), int(g[4])) for g in wr]
    if a.m5a:
        # #372: every gate where the case's timing map puts it, read from the
        # pins' own write log against the manifest -- not against the stimulus
        # that was built from it. A misplaced phrase is not this case's
        # stimulus, whatever the audio comparison says: REFUSED.
        import check_phrase_schedule as cps
        try:
            tgt = (cps.targets(m5a["manifest"]) if not m5a["smoke"] else
                   [{"segment": 0, "event": i, "on_frame": e["on_frame"], "off_frame": e["off_frame"]}
                    for i, e in enumerate(m5a["events"])])
            sched = cps.judge(tgt, [[int(x) for x in g] for g in wr])
        except (cps.Refused, ValueError) as exc:
            print(f"verify_synth_top: REFUSED -- {case_id} schedule check: {exc}")
            return 2
        sched["targets_from"] = ("the stimulus's own smoke map (no reference)" if m5a["smoke"]
                                 else "the manifest's timing map")
        sched["schedule"] = m5a["schedule"]
        LAST.update(m5_schedule=sched)
        with open(os.path.join(a.outdir, "m5-schedule.json"), "w") as fh:
            json.dump(sched, fh, indent=1)
        print(f"verify_synth_top: {case_id} schedule ({m5a['schedule']}) against "
              f"{sched['targets_from']}: {sched['verdict']} -- GATE_ON offsets "
              f"{sched['gate_on_offset_frames']}, GATE_OFF offsets {sched['gate_off_offset_frames']} "
              f"frames (permitted {sched['tolerance_frames']})")
        if sched["verdict"] != "PASS":
            for v in sched["violations"]:
                print(f"  {v}")
            print(f"verify_synth_top: REFUSED -- the phrase did not land on {case_id}'s timing map")
            return 2
    ens_schedule = None
    if a.ensemble:
        ens_schedule = ensemble_schedule(ens, wr)
        LAST.update(ensemble=ens_schedule)
        print(f"verify_synth_top: {ens['case_id']} ensemble part {ens['part']}: register schedule "
              f"from the CS_N pin, {sum(len(v) for v in ens_schedule['stops'].values())} raises; "
              f"worst host-to-register latency {ens_schedule['worst_latency_frames']:+d} frame(s) "
              f"({1000.0 * ens_schedule['worst_latency_frames'] / 48000.0:+.3f} ms) on "
              f"{ens_schedule['worst_latency_stop'] or '-'} at intended frame "
              f"{ens_schedule['worst_latency_intended_frame']}")
        if abs(ens_schedule["worst_latency_frames"]) > ENSEMBLE_MAX_LATENCY_FRAMES:
            print(f"verify_synth_top: REFUSED -- the link delivered a stop raise "
                  f"{ens_schedule['worst_latency_frames']} frame(s) from the frame the groove "
                  f"asked for, past this bench's {ENSEMBLE_MAX_LATENCY_FRAMES}-frame budget: "
                  f"that is no longer {ens['case_id']}'s stimulus")
            return 2
        if a.schedule_out:
            schedule_bytes = json.dumps(ens_schedule, indent=1, sort_keys=True, default=int).encode()
            try:
                sched_sha = i2s_artifact.publish_bytes(a.schedule_out, schedule_bytes)
            except OSError as exc:
                print(f"verify_synth_top: REFUSED -- cannot publish ensemble schedule: {exc}")
                return 2
            print(f"verify_synth_top: ensemble schedule written to {a.schedule_out}")
            print(f"verify_synth_top: ensemble schedule sha256 {sched_sha}")
    f1cal_bad_words = 0
    if a.f1cal_smoke:
        # (1) the words that ARRIVED at the register port against the words the
        # calibrated image requested -- the transport claim itself;
        # (2) the model is driven by the REQUESTED data at the pin-predicted
        # frames, so a link that delivers other words than the image names
        # cannot move the model with it.
        word_addrs = {getattr(A, nm) for nm in _F1CAL_WORD_ADDRS}
        arrived = []
        for want, got in zip(f1cal_req, wr):
            if int(got[3]) in word_addrs:
                arrived.append({"addr": int(got[3]), "requested": int(want[4]),
                                "arrived": int(got[4]), "frame": int(got[5])})
                if int(got[4]) != int(want[4]):
                    f1cal_bad_words += 1
        model_writes = [(f, fl, sec, ad, int(want[4])) for (f, fl, sec, ad, _), want
                        in zip(model_writes, f1cal_req)]
        LAST.update(f1cal=f1cal, f1cal_words=arrived, f1cal_bad_words=f1cal_bad_words)
        print(f"verify_synth_top: F1 calibration words at the register port: "
              + "; ".join(f"addr {r['addr']:#04x} frame {r['frame']} requested {r['requested']} "
                          f"arrived {r['arrived']}" for r in arrived))
        if f1cal_bad_words:
            print(f"verify_synth_top: FAIL -- {f1cal_bad_words} of {len(arrived)} gain/ogain "
                  f"writes arrived with words other than calibration {a.f1cal_smoke}'s")
    last = max(f for f, *_ in model_writes)
    n = a.frames or (last + tail + 1)
    print(f"verify_synth_top: writes landed in frames {model_writes[0][0]}..{last}; modelling {n} frames")

    # ---- the model, on those frames ----------------------------------------
    m = stm.SynthTopModel(oversample_2x=a.osc2x, filter_2x=a.filter2x, pulse_2x=a.pulse2x).run(model_writes, n)
    exp_i2s, exp_s = m["i2s"], m["sample"]

    # ---- the comparison: the WIRE against the MODEL -------------------------
    i2s = rows(out["i2s"])
    if not i2s:
        print("verify_synth_top: FAIL -- no I2S periods decoded from the wire"); return 2
    nper = min(len(i2s), n)
    if focused and nper != n:
        print(f"verify_synth_top: REFUSED -- M5A I2S path yielded {nper} periods for {n} frames")
        return 2
    if focused and [int(r[0]) for r in i2s[:n]] != list(range(n)):
        print("verify_synth_top: REFUSED -- M5A I2S periods are not a complete, ordered 0..N-1 timeline")
        return 2
    mism = swap = width = xs = 0
    first = None
    for r in i2s[:nper]:
        p, left, right, nbl, nbr = (int(r[0]), int(r[1]), int(r[2]), int(r[3]), int(r[4]))
        if p >= n: break
        if nbl != 32 or nbr != 32:
            width += 1
        e = int(exp_i2s[p])
        if left != e:
            mism += 1
            if first is None: first = (p, e, left)
        if right != left:
            swap += 1
    wav_samples = np.asarray([int(r[1]) for r in i2s[:nper]], dtype=np.int64)
    LAST.update(wire_peak=int(np.abs(wav_samples).max()),
                expected_peak=int(np.abs(np.asarray(exp_i2s[:nper], dtype=np.int64)).max()))
    if a.expect_fail and a.inject == KIT_ABSENT:
        # The kit control's own question: is the wire exactly the model WITHOUT
        # the drum section's writes? Any other difference is a different failure.
        alone = stm.SynthTopModel(oversample_2x=a.osc2x, filter_2x=a.filter2x,
                                  pulse_2x=a.pulse2x).run(
            [w for w in model_writes if w[2] != SEC_D], n)["i2s"]
        LAST.update(wire_vs_voice_model=int(np.sum(
            wav_samples != np.asarray(alone[:nper], dtype=np.int64))))
    if a.drum_solo:
        lag = i2s_lag(exp_i2s[:nper], exp_s[:nper])
        if lag is None:
            print("verify_synth_top: REFUSED -- the wire is not a pure delay of the core's sample "
                  "stream, so the drum window cannot be aligned to the strike")
            return 2
        rep_d, window = drum_solo_report(model_writes, n, wav_samples.tolist(), drum_spec, lag)
        LAST.update(drum_solo=rep_d)
        rep_d.update(periods=nper, wire_mismatch=mism, writes_sent=len(cmds),
                     provenance=pv, compile_defines=defines)
        with open(os.path.join(a.outdir, "drum-solo.json"), "w") as fh:
            json.dump(rep_d, fh, indent=1, default=int)
        if rep_d["refused"]:
            print(f"verify_synth_top: REFUSED -- the drum solo did not reach: {rep_d['refused']}")
            return 2
        print(f"verify_synth_top: drum solo {rep_d['sound']} struck in frame {rep_d['strike_frame']} at "
              f"accent register {rep_d['accent_reg_at_strike']}; wire lag {rep_d['wire_lag_periods']} "
              f"period(s) behind the core; scored window "
              f"[{rep_d['window_start']}, {rep_d['window_start'] + rep_d['window_frames']}) "
              f"of {nper} decoded periods")
        ctl, sc = rep_d["fixed_model_at_realised_strike"], rep_d["fixed_model_scorecard_render"]
        print(f"verify_synth_top: drum solo {rep_d['sound']} decoded window against the fixed model "
              f"struck in the SAME frame ({rep_d['strike_frame']}): "
              f"{ctl['differing_samples']} of {rep_d['window_frames']} samples differ, "
              f"max |difference| {ctl['max_abs_difference']} LSB; bit-exact "
              f"{rep_d['bit_exact_against_fixed_model']}")
        print(f"verify_synth_top: drum solo {rep_d['sound']} decoded window against "
              f"run_case.render_drum_solo (strike in frame {rep_d['scorecard_render_strike_frame']}, "
              f"the free-running noise LFSR at a different phase): "
              f"{sc['differing_samples']} of {rep_d['window_frames']} samples differ, "
              f"max |difference| {sc['max_abs_difference']} LSB")
        print(f"verify_synth_top: drum solo window sha256 {rep_d['window_sha256']}")
        wav_samples = window
    if a.wav_out:
        if not (a.m5a or a.drum_solo or a.ensemble):
            print("verify_synth_top: REFUSED -- --wav-out requires --m5a, --drum-solo or --ensemble")
            return 2
        try:
            wav_sha256 = i2s_artifact.publish_wav(a.wav_out, 48000, wav_samples.astype(np.int16))
        except OSError as exc:
            print(f"verify_synth_top: REFUSED -- cannot publish decoded I2S WAV: {exc}")
            return 2
        print(f"verify_synth_top: decoded I2S WAV written to {a.wav_out}")
        print(f"verify_synth_top: decoded I2S WAV sha256 {wav_sha256}")
    # the DUT's own stream, as a DIAGNOSTIC only
    sm = rows(out["samp"])
    core_bad = sum(1 for r in sm if int(r[0]) < n and int(r[1]) != int(exp_s[int(r[0])]))
    core_first = next(((int(r[0]), int(exp_s[int(r[0])]), int(r[1])) for r in sm
                       if int(r[0]) < n and int(r[1]) != int(exp_s[int(r[0])])), None)
    peak = int(np.abs(exp_s).max())
    clipped = int(np.sum(np.abs(exp_s) == 32767) + np.sum(exp_s == -32768))
    print(f"verify_synth_top: model peak |sample| {peak} of 32768 ({clipped} frames at the rail); "
          f"drums |dmix| max {int(np.abs(m['dmix']).max())}, |body| max {int(np.abs(m['body']).max())}, "
          f"DFILT engaged in {int(m['route'].sum())} frames")
    # CASE 3's precondition. The simultaneous-hit section exists to drive the
    # master clamp; if the model never reached the rail the clamp was never
    # exercised and a pass here would be silent about the one thing that
    # section is for. The model is the same whatever is injected, so this
    # refuses for a stimulus that stopped covering the case, never for a defect.
    LAST.update(model_peak=peak, model_clipped=clipped)
    if a.clap_phrase:
        rep_c = clap_report(model_writes, n, exp_s, a)
        LAST.update(clap=rep_c)
        wire = np.asarray([int(r[1]) for r in i2s[:nper]], dtype=np.int64)
        rep_c.update(wire_sha256=hashlib.sha256(wire.tobytes()).hexdigest(),
                     model_sha256=hashlib.sha256(np.asarray(exp_i2s[:nper], dtype=np.int64).tobytes()).hexdigest(),
                     periods=nper, wire_mismatch=mism, writes_sent=len(cmds),
                     provenance=pv, compile_defines=defines)
        with open(os.path.join(a.outdir, "clap-phrase.json"), "w") as fh:
            json.dump(rep_c, fh, indent=1, default=int)
        print(f"verify_synth_top: clap phrase: {rep_c['cp_fires']} CP fires, {rep_c['final_strikes']} final "
              f"strikes, re-strike spacings {rep_c['restrike_spacings']} (final at {rep_c['final_frame']}); "
              f"MA fires {rep_c['ma_fires']} with FRATE 0: {rep_c['ma_frate_zero']}; internal envelope "
              f"saturation at fire: {rep_c['env_saturated_fires']}; output rail samples L2 "
              f"{rep_c['rail_samples']} vs revision-10 clap in the same fixture {rep_c['rail_samples_rev10']}; "
              f"peak {rep_c['peak']} vs {rep_c['peak_rev10']}")
        if rep_c["refused"]:
            print(f"verify_synth_top: REFUSED -- the clap phrase did not reach: {rep_c['refused']}")
            return 2
    if clipped == 0 and not focused:
        print(f"verify_synth_top: REFUSED -- the simultaneous-hit section never reached the rail "
              f"(model peak {peak} of 32768): the master clamp is not exercised by this stimulus")
        return 2
    LAST.update(wire_mismatch=mism, swap=swap, width=width, core_bad=core_bad, periods=nper)
    if a.f1cal_smoke:
        wire = np.asarray([int(r[1]) for r in i2s[:nper]], dtype=np.int64)
        LAST.update(f1cal_wire_sha256=hashlib.sha256(wire.tobytes()).hexdigest(),
                    f1cal_model_sha256=hashlib.sha256(
                        np.asarray(exp_i2s[:nper], dtype=np.int64).tobytes()).hexdigest(),
                    f1cal_wire_peak=int(np.abs(wire).max()))
        print(f"verify_synth_top: F1 calibration wire sha256 {LAST['f1cal_wire_sha256'][:16]}, "
              f"model sha256 {LAST['f1cal_model_sha256'][:16]}, wire peak {LAST['f1cal_wire_peak']}, "
              f"{nper} periods")
    if f1cal_bad_words:
        print(f"verify_synth_top: FAIL -- calibration words did not arrive; of {nper} I2S periods "
              f"{mism} differ from the model of the requested image")
        return 1
    if mism == 0 and swap == 0 and width == 0 and core_bad == 0:
        print(f"verify_synth_top: PASS -- {nper} I2S periods decoded from the wire, every one identical "
              f"to the model; both channels agree; every slot 32 BCLK; the core's own stream matches too")
        if a.voice_only:
            print(f"verify_synth_top: top selection {out['top_selection']}, the voice alone, strobe cycle "
                  f"{worst} of 256, {missing_s} frame(s) without a sample, busy at {busy} tick(s)")
        if a.m5a:
            print(f"verify_synth_top: {case_id} path verified from SPI pins through the production voice and I2S pins")
            if a.wav_out and not m5a["smoke"] and m5a["schedule"] == "absolute":
                print(f"verify_synth_top: {case_id} absolute schedule verified for manifest sha256 "
                      f"{m5a['manifest_sha256']} and WAV sha256 {wav_sha256}")
        if a.drum_solo:
            print(f"verify_synth_top: {a.drum_solo} drum path verified from SPI pins through the "
                  f"production drum engine and I2S pins")
        if a.ensemble:
            print(f"verify_synth_top: {ens['case_id']} ensemble part {ens['part']} verified from "
                  f"SPI pins through the COMBINED voice and drum paths to the I2S pins")
        if a.f1cal_smoke:
            print(f"verify_synth_top: F1 calibration {a.f1cal_smoke} words verified at the register "
                  f"port and its output verified from SPI pins to I2S pins")
        return 0
    print(f"verify_synth_top: FAIL -- of {nper} decoded I2S periods: {mism} differ from the model, "
          f"{swap} have L != R, {width} have a slot that is not 32 BCLK")
    if first:
        p, e, g = first
        print(f"  first wire mismatch at period {p}: model {e}, wire {g}, error {g - e:+d} LSB")
    print(f"  the core's own sample stream: {core_bad} of {len(sm)} frames differ from the model"
          + (f"; first at frame {core_first[0]}: model {core_first[1]}, core {core_first[2]}" if core_first else ""))
    if core_bad == 0 and mism:
        print("  the core is right and the wire is wrong: the defect is in i2s_tx or its timing")
    elif core_bad and mism:
        print("  the core is already wrong: the defect is upstream of the serialiser")
    return 1


def voice_only_control_reason(inject: str | None, last: dict) -> str | None:
    """Why a failed --voice-only negative control did NOT fail for its own reason,
    or None if it did. `last` is what the comparison recorded in LAST."""
    budget = ("busy_at_tick", "overrun", "overflow", "frames_no_sample", "worst_strobe_cycle")
    if any(k not in last for k in budget):
        return "the frame budget was never read"
    stalled = any(last[k] for k in budget[:-1]) or last["worst_strobe_cycle"] >= 256
    if inject == "DRUM_READY_STALL":
        return None if stalled else "the frame budget was met: the drum handshake did not stall"
    if stalled:
        return "the frame budget was not met, which is not this control's defect"
    if any(k not in last for k in ("wire_mismatch", "swap", "width", "wire_peak", "expected_peak")):
        return "the wire was never compared with the model"
    if last["width"] or last["swap"]:
        return "the I2S framing or channel agreement is broken"
    if not last["wire_mismatch"]:
        return "the wire agrees with the model"
    if inject == "VOICE_SILENT":
        if last["wire_peak"] or not last["expected_peak"]:
            return (f"not a silent wire against a sounding model (wire peak {last['wire_peak']}, "
                    f"model peak {last['expected_peak']})")
        return None
    if inject == KIT_ABSENT:
        if last.get("wire_vs_voice_model") != 0:
            return (f"the wire is not the model minus the drum writes "
                    f"({last.get('wire_vs_voice_model')} periods differ)")
        return None
    return f"no expected failure is declared for {inject} with --voice-only"


if __name__ == "__main__":
    st = main()
    ap_fail = "--expect-fail" in sys.argv
    if ap_fail:
        inj = sys.argv[sys.argv.index("--inject") + 1] if "--inject" in sys.argv else "?"
        if st == 1 and ("--voice-only" in sys.argv or inj == KIT_ABSENT):
            why = voice_only_control_reason(inj, LAST)
            if why:
                print(f"verify_synth_top: NEGATIVE CONTROL NOT CAUGHT ({why})"); sys.exit(1)
        if st == 1:
            print(f"verify_synth_top: negative control {inj} CAUGHT (comparison failed as required)"); sys.exit(0)
        print(f"verify_synth_top: NEGATIVE CONTROL NOT CAUGHT (status {st})"); sys.exit(1 if st == 0 else 2)
    sys.exit(st)
