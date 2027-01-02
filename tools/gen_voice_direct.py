#!/usr/bin/env python3
"""Generate rtl-sketch/voice_dp_direct.v, the direct 2x voice, from voice_dp.v.

    python3 tools/gen_voice_direct.py            # write it
    python3 tools/gen_voice_direct.py --check    # 0 current, 1 stale, 2 REFUSED

voice_dp.v is a compiled source of the published Arty image and must not change,
and a hand copy of a thousand lines would drift from it. So the variant is this
list of edits, as tools/gen_synth_top_voice.py does for the voice-only top. Each
anchor must occur exactly once, or nothing is written.

What the edits do (the specification is model/voice_direct2x.py; issue #1048):
  sub-steps  the oscillator and mixer states run twice a frame, the second time
             at phase + inc/2, both on the voice's own multiplier. Sub-step 0
             goes on to the cutoff and starts the ladder's first update; sub-step
             1 is computed while that runs, then starts the second
  divider    the three reciprocals are computed while the oscillators run, each
             oscillator waiting only for its own, which pays for the second pass
  decimator  decim_out_2x is the only rate converter; no oscillator bank, no
             interpolator, no second phase accumulator
  no drums   the drum buses are constant zero in the voice-only top, so the drum
             gains, the ladder's second context and its seven registers can only
             add zero and are left out. The ports stay; drum_done is still waited
             for. This file is therefore NOT a voice for the joined chip.
Negative controls added: INJECT_BUG_VOICE_DIRECT_SUBPHASE (sub-step 1 repeats
sub-step 0), INJECT_BUG_VOICE_DIRECT_STEP (the edge windows keep the full
increment), INJECT_BUG_VOICE_DIRECT_STALE (the second update filters sub-step 0's
word again), INJECT_BUG_VOICE_DIRECT_NOWAIT (an oscillator does not
wait for its reciprocal). Those already in voice_dp.v stay, except the drum path's.
"""
from __future__ import annotations

import argparse
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import refusal  # noqa: E402
SOURCE = ROOT / "rtl-sketch/voice_dp.v"
TARGET = ROOT / "rtl-sketch/voice_dp_direct.v"
#: 2x options of voice_dp.v, resolved as undefined: this voice replaces them
OPTIONS = ("VOICE_OSC_2X", "VOICE_FILTER_2X", "VOICE_PULSE_2X")

HEADER = """\
// voice_dp_direct.v -- the DIRECT 2x voice (issue #1048): oscillators, mixer
// and ladder at 96 kHz, one decimator after the filter. For the voice-only chip.
//
// GENERATED FILE -- do not edit. tools/gen_voice_direct.py derives it from
// voice_dp.v and says what it changes; the specification is
// model/voice_direct2x.py. voice_dp.v's own header follows, and still describes
// everything except the oscillator sub-steps, the filter's rate and the drum path.
//
"""


class Refused(refusal.Refused):
    pass


def undef(text: str, names) -> str:
    """`text` with every `ifdef/`ifndef block on `names` resolved as undefined."""
    out, stack = [], []                                   # stack: None = not ours, else "emit this branch?"
    for line in text.splitlines(keepends=True):
        m = re.match(r"\s*`(ifdef|ifndef|else|endif)\b\s*(\w*)", line)
        ours = False
        if m:
            word, name = m.groups()
            if word in ("ifdef", "ifndef"):
                ours = name in names
                stack.append((word == "ifndef") if ours else None)
            elif not stack:
                raise Refused(f"unbalanced `{word}")
            elif stack[-1] is not None:
                ours = True
                if word == "else":
                    stack[-1] = not stack[-1]
            if word == "endif":
                stack.pop()
        if not ours and all(s is not False for s in stack):
            out.append(line)
    if stack:
        raise Refused("unterminated `ifdef")
    return "".join(out)


def positions(text: str, *anchors: str) -> list[int]:
    """Locate each anchor once in the whole input, in the order the edit needs."""
    result = []
    end = 0
    for anchor in anchors:
        count = text.count(anchor)
        if count != 1:
            raise Refused(f"anchor occurs {count} times, not once: {anchor.strip()[:90]!r}")
        start = text.index(anchor)
        if start < end:
            raise Refused(f"anchor out of order: {anchor.strip()[:90]!r}")
        result.append(start)
        end = start + len(anchor)
    return result


def one(text: str, old: str, new: str) -> str:
    positions(text, old)
    return text.replace(old, new)


def span(text: str, first: str, last: str, new: str) -> str:
    """Replace from the start of `first` up to, not including, `last`."""
    i, j = positions(text, first, last)
    return text[:i] + new + text[j:]


def generate(src: str) -> str:
    t = undef(src, OPTIONS)
    # the duty the 2x filter goes with (pulse479)
    t = one(t, "DUTY_WIDE = 24'd4865393", "DUTY_WIDE = 24'd8036286")

    # ---- storage -----------------------------------------------------------------------
    t = one(t, "    reg [23:0] phase_os2 [0:2];\n",
            "    wire [23:0] phase_os2 [0:2];           // no second accumulator; the bench's tap reads zero\n"
            "    assign phase_os2[0] = 24'd0, phase_os2[1] = 24'd0, phase_os2[2] = 24'd0;\n")
    t = one(t, "phase_os2[i] <= 0; ", "")
    t = one(t, "    reg [1:0]  kk;  ",
            "    reg        sub;                    // which 96 kHz sub-step the oscillators are on\n"
            "    reg [1:0]  dq;                     // which reciprocal the divider is on\n"
            "    reg        drun, dwait;\n"
            "    reg [1:0]  kk;  ")
    t = one(t, "state <= S_IDLE; kk <= 0; win <= 0;",
            "state <= S_IDLE; sub <= 0; drun <= 0; dwait <= 0; dq <= 0; fphase <= 0; y_even <= 0; kk <= 0; win <= 0;")

    # ---- the oscillators, twice a frame --------------------------------------------------
    t = one(t, "    wire [23:0] ph   = phase[kk];\n",
            "    wire [23:0] stp  = {1'b0, inc_mod[kk][23:1]};      // the sub-step\n"
            "`ifdef INJECT_BUG_VOICE_DIRECT_SUBPHASE\n"
            "    wire [23:0] ph   = phase[kk];                      // NEGATIVE CONTROL: sub-step 1 repeats 0\n"
            "`else\n"
            "    wire [23:0] ph   = sub ? phase[kk] + stp : phase[kk];\n"
            "`endif\n"
            "`ifdef INJECT_BUG_VOICE_DIRECT_STEP\n"
            "    wire [23:0] wstp = inc_mod[kk];                    // NEGATIVE CONTROL: full-increment windows\n"
            "`else\n"
            "    wire [23:0] wstp = stp;\n"
            "`endif\n")
    t = one(t, "second_active = q < {1'b0, inc};", "second_active = q < {1'b0, wstp};")
    t = one(t, "win[0] ? second_active : (P < inc &&", "win[0] ? second_active : (P < wstp &&")
    # (e, r) describe inc; half of it has the same mantissa and one less in e
    t = one(t, "    wire [38:0] xs  = {x, 15'b0} >> sh[kk];\n",
            "    wire [39:0] xs  = {x, 16'b0} >> sh[kk];           // (e, r) are inc's; the sub-step's e is one less\n")
    t = one(t, "ma <= {1'b0, inc}; mb <= BLAMP_THIRD;", "ma <= {1'b0, stp}; mb <= BLAMP_THIRD;")
    t = one(t, "kk <= 2'd0; mixacc <= 0; state <= S_NZ0;", "kk <= 2'd0; sub <= 1'b0; mixacc <= 0; state <= S_NZ0;")
    t = one(t, "                        phase[kk] <= ph + inc;\n"
               "                        if (kk == 2'd2) begin naive3 <= tap3; naive3_l <= ph[7]; end\n"
               "                        state <= S_ACC;\n                    end\n                end\n                S_OSCWAIT",
            "                        if (sub) phase[kk] <= phase[kk] + inc;\n"
            "                        if (kk == 2'd2 && !sub) begin naive3 <= tap3; naive3_l <= ph[7]; end\n"
            "                        state <= S_ACC;\n                    end\n                end\n                S_OSCWAIT")
    # the divider runs beside the oscillators
    t = span(t, "                S_RCHK: begin\n", "                // ---- 2. oscillators ----\n",
             "                S_RCHK: begin\n"
             "                    drun <= 1'b1; dq <= 2'd0;\n"
             "                    state <= S_WIN; kk <= 2'd0; win <= 2'd0; c_pp <= 0; c_ps <= 0;\n"
             "                    b_pp <= 0; b_ps <= 0; m3_valid <= 1'b0;\n"
             "                end\n")
    t = one(t, "            case (state)\n                // ---- 0. the noise board",
            "            // the reciprocals, in order, beside the oscillators that will need them\n"
            "            if (drun) begin\n"
            "                if (dwait ? div_done : (inc_mod[dq] == inc_er[dq])) begin\n"
            "                    if (dwait) begin sh[dq] <= div_sh; r[dq] <= div_r; inc_er[dq] <= inc_mod[dq]; end\n"
            "                    dwait <= 1'b0; dq <= dq + 2'd1;\n"
            "                    if (dq == 2'd2) drun <= 1'b0;\n"
            "                end else if (!dwait) begin\n"
            "                    div_start <= 1'b1; div_inc <= inc_mod[dq]; dwait <= 1'b1;\n"
            "                end\n"
            "            end\n"
            "            case (state)\n                // ---- 0. the noise board")
    t = one(t, "                    if (!blep || (use_osc2x && shape_osc2x)) state <= S_MIX;\n",
            "`ifdef INJECT_BUG_VOICE_DIRECT_NOWAIT\n"
            "                    if (!blep) state <= S_MIX;            // NEGATIVE CONTROL: a stale reciprocal\n"
            "`else\n"
            "                    if (drun && kk >= dq) ;               // this oscillator's reciprocal is not in yet\n"
            "                    else if (!blep) state <= S_MIX;\n"
            "`endif\n")
    t = span(t, "                S_OSCWAIT: begin\n", "                S_ACC: begin\n", "")
    t = one(t, "                    state <= S_ENV;\n                end\n",
            "                    state <= sub ? S_LGO : S_ENV;\n                end\n")

    # ---- the ladder: one update per sub-step, then the decimator ------------------------
    t = one(t, "    reg         lad_sv, lad_ch;\n    reg  [15:0] g, g2;\n    reg  [16:0] k_eff2;\n",
            "    reg         lad_sv;\n    reg  [15:0] g;\n"
            "    reg         fphase;                // the ladder has done sub-step 0\n"
            "    reg signed [18:0] y_even;\n")
    t = span(t, "    reg  signed [15:0] dx;  ", "    wire signed [18:0] lad_y;\n", "")
    t = span(t, "    wire        lad_ych;\n", "    ladder_dp_n #(",
             "    wire signed [18:0] y_dec;\n"
             "    decim_out_2x u_decim (.clk(clk), .rst_n(rst_n), .decim_valid(lad_yv && fphase),\n"
             "                          .y_even(y_even), .y_odd(lad_y), .y_out(y_dec));\n")
    t = span(t, "    ladder_dp_n #(", "    // ---- sequencer state",
             "    ladder_dp_n #(.NCH(1), .ROM_FILE(TANH_FILE), .OW(19)) u_ladder (\n"
             "        .clk(clk), .rst_n(rst_n), .sample_valid(lad_sv), .os2x(1'b0), .ch(1'b0),\n"
             "        .x_in({mixed[15], mixed}), .g(g), .k(k_eff), .gain(gain), .ogain(ogain),\n"
             "        .y_out(lad_y), .y_valid(lad_yv), .y_ch());\n\n")
    t = one(t, "            if (lad_yv && !lad_ych) begin y19 <= lad_y; y_seen <= 1'b1; end\n",
            "            if (lad_yv) begin\n"
            "                fphase <= !fphase;\n"
            "                if (!fphase) y_even <= lad_y;\n"
            "                else begin y19 <= y_dec; y_seen <= 1'b1; end\n"
            "            end\n")
    t = one(t, "            if (lad_yv &&  lad_ych) begin d19 <= lad_y; d_seen <= 1'b1; end\n", "")
    # the launch, once per sub-step: 0 then goes round for 1; 1 waits for 0 to be out of the ladder
    launch = "                S_LGO: begin\n"
    clear = "                    lad_ch <= 1'b0; y_seen <= 1'b0; d_seen <= 1'b0;\n"
    advance = "                    state <= S_EA1;\n"
    i, j, k = positions(t, launch, clear, advance)
    if not t.startswith("                end\n", k + len(advance)):
        raise Refused("missing end after S_LGO launch")
    t = (t[:i] + "                S_LGO: if (!sub || fphase) begin\n"
                 "`ifdef INJECT_BUG_VOICE_DIRECT_STALE\n"
                 "                    if (!sub)                             // NEGATIVE CONTROL: sub-step 0 again\n"
                 "`endif\n"
         + t[i + len(launch):j] + "                    y_seen <= 1'b0;\n" + t[j + len(clear):k]
         + "                    if (sub) state <= S_EA1;\n"
           "                    else begin\n"
           "                        sub <= 1'b1; mixacc <= 0; kk <= 2'd0; win <= 2'd0; c_pp <= 0; c_ps <= 0;\n"
           "                        b_pp <= 0; b_ps <= 0; m3_valid <= 1'b0; state <= S_WIN;\n"
           "                    end\n"
         + t[k + len(advance):])

    # ---- the drum path -------------------------------------------------------------------
    t = one(t, "    reg [15:0] vol, dvol, bvol;\n", "    reg [15:0] vol;\n")
    t = span(t, "    reg        dfilt;  ", "    reg [15:0] cut_lo,", "")
    t = span(t, "    reg [15:0] dcut;  ", "    // ---- state (contract 5.1", "")
    t = one(t, "    reg        y_seen, d_seen;\n", "    reg        y_seen;\n")
    t = span(t, "    reg signed [38:0] dacc;  ", "    reg signed [35:0] macc;  ", "")
    t = span(t, "    reg signed [18:0] d19;  ", "    assign busy", "")
    t = span(t, "    wire [14:0] dcut_c ", "    wire [6:0]  gi ",
             "    wire [14:0] rc  = cut;\n")
    t = one(t, "(state == S_ROM1) || (state == S_DC1)", "(state == S_ROM1)")
    t = span(t, "    function signed [15:0] sat16q(", "    function signed [15:0] sat16t(", "")
    t = span(t, "    wire signed [23:0] dq = dacc >>> 15;", "    wire signed [24:0] tsh", "")
    t = span(t, "    // the two buses as they enter the gains.", "    integer i;\n", "")
    t = one(t, "vol <= 0; dvol <= 0; bvol <= 0; dfilt <= 0; cut_lo", "vol <= 0; cut_lo")
    t = one(t, "k <= 0; gain <= 0; ogain <= 0; dcut <= 0; dk <= 0; dgain <= 0; dogain <= 0;",
            "k <= 0; gain <= 0; ogain <= 0;")
    t = one(t, "y_seen <= 0; d_seen <= 0;", "y_seen <= 0;")
    t = one(t, "dacc <= 0; macc <= 0; tacc <= 0; d19 <= 0;", "macc <= 0; tacc <= 0;")
    t = one(t, "lad_sv <= 0; lad_ch <= 0; g <= 0; g2 <= 0; k_eff2 <= 0; dx <= 0;", "lad_sv <= 0; g <= 0;")
    t = one(t, "S_PN1: begin mod_sig <= naive3; state <= S_DC0; end", "S_PN1: begin mod_sig <= naive3; state <= S_YWAIT; end")
    t = one(t, "S_PN1: begin mod_sig <= mpan_n; state <= S_DC0; end", "S_PN1: begin mod_sig <= mpan_n; state <= S_YWAIT; end")
    t = span(t, "                // ---- the drum filter's coefficients (same ROMs", "                S_VCA1: begin",
             "                // ---- 6. the voice done: the VCA (the drum input's handshake is still honoured) ----\n"
             "                S_YWAIT: if (y_seen && drum_done) begin\n"
             "                    ma <= {{6{y19[18]}}, y19}; mb <= {6'b0, ae};\n"
             "                    state <= S_VCA1;\n"
             "                end\n")
    t = span(t, "                S_DWAIT: begin\n", "                S_OUT2: begin\n",
             "                S_DWAIT: begin tacc <= macc; state <= S_OUT2; end\n")
    t = one(t, "                8'h0E: dvol <= wr_data[15:0];\n                8'h0F: dfilt <= wr_data[0];\n", "")
    t = span(t, "                8'h28: dcut <= wr_data[15:0];", "                default: ;  ", "")

    code = "\n".join(line.split("//")[0] for line in t.splitlines())
    left = re.search(r"\b(dcut|dk|dgain|dogain|dvol|bvol|dfilt|d_seen|d19|dacc|lad_ch|lad_ych|k_eff2)\b", code)
    if left:
        raise Refused(f"{left.group(1)} survives the edits")
    return HEADER + t


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args(argv)
    try:
        want = generate(SOURCE.read_text())
    except (Refused, OSError) as e:
        print(f"gen_voice_direct: REFUSED -- {e}; nothing was written"); return 2
    if a.check:
        if not TARGET.exists() or TARGET.read_text() != want:
            print(f"gen_voice_direct: STALE -- {TARGET.relative_to(ROOT)} is not what voice_dp.v yields; rerun without --check")
            return 1
        print("gen_voice_direct: current"); return 0
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    TARGET.write_text(want)
    print(f"gen_voice_direct: wrote {TARGET.relative_to(ROOT)} ({want.count(chr(10))} lines)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
