#!/usr/bin/env python3
"""Generate rtl-sketch/synth_top_voice.v -- THE VOICE ALONE as a top -- from synth_top.v.

    python3 tools/gen_synth_top_voice.py            # write it
    python3 tools/gen_synth_top_voice.py --check    # 0 current, 1 stale, 2 REFUSED

Why a generated file. rtl-sketch/synth_top.v is a compiled source of the Arty
image (fpga/build_arty.py sources(), through SRCS in verify_synth_top.py) and the
published verification binds to its exact bytes. The prior candidate put a
WITH_DRUMS parameter into it (31d01fc0); that changes the bytes and needs a
Vivado release re-bind before it can land (docs/pnr-voice-only.md). So the voice
alone is a SECOND top, and this script is the only way it is written: every line
outside the drum section IS synth_top.v's, and the drum section becomes the
tie-offs its handshake needs. `--check`, which `make verify` runs, refuses a copy
that is not what synth_top.v yields today, so the two cannot drift apart without
someone regenerating on purpose -- and regenerating is where a change to the
joined chip is seen to reach the voice alone, or not.

The transform, every anchor required exactly once or REFUSED (exit 2):

  header        replaced: the file is generated and says so
  module name   synth_top -> synth_top_voice; parameters and ports unchanged
                (ENVS, PATHS, MODES, NUMS and STOPS size the drum section only and
                are unused here; keeping them is what makes the parameter list
                synth_top's, byte for byte, rather than a hand-kept subset)
  drum section  `// ---- the drum section` up to `// ---- the two integration defects` ->
                no drum_regs, no drum_kit, drum_busy 0, both drum buses zero and
                the drum input ready in EVERY cycle -- what WITH_DRUMS = 0 did
  sample        the voice's sample reaches i2s_tx through the VOICE_SILENT control

Everything else -- reset synchroniser, frame counter and overrun flag, spi_ctl,
the WITH_UART option, the write mux, voice_dp, i2s_tx, and the DRUM_BUS_STALE and
DRUM_DONE_NOWAIT controls -- is copied byte for byte. Those two controls register
or gate a bus that is constant zero here, so they are inert in this top; they stay
so that the shared text IS synth_top.v's, not a hand-edited copy of it.

The two negative controls of docs/pnr-voice-only.md section 2 live in the
generated text: INJECT_BUG_DRUM_READY_STALL (the drum input never ready: the
master mix waits for a section that is not there, no sample is strobed) and
INJECT_BUG_VOICE_SILENT (a note is driven over SPI and the pins carry silence).
"""
from __future__ import annotations

import argparse
import sys

HERE = __import__("pathlib").Path(__file__).resolve().parent
ROOT = HERE.parent
SOURCE = ROOT / "rtl-sketch/synth_top.v"
TARGET = ROOT / "rtl-sketch/synth_top_voice.v"

HEADER = """\
// synth_top_voice.v -- THE VOICE ALONE as a top (issue #1049): what a voice-only
// chip is, measured against one wafer.space quarter slot.
//
// GENERATED FILE -- do not edit. tools/gen_synth_top_voice.py derives this file
// from synth_top.v; `make verify` runs its --check and refuses a stale copy.
// Every line outside the drum section is synth_top.v's, byte for byte.
//
// What is here: the SPI link (spi_ctl), the voice (voice_dp: three oscillators,
// mixer, envelopes, the ladder, VCA, volume, the master mix) and i2s_tx, under
// the same frame schedule, resets and write port as the joined chip.
// What is not: drum_regs and drum_kit. The master mix is told the drum input is
// ready in every cycle and its two drum buses are zero, so it never waits for a
// section that is not there. A SEC = 1 write still crosses the link and is dropped.
//
// synth_top.v itself is untouched: it is a compiled source of the Arty image and
// its published verification binds to those bytes (docs/pnr-voice-only.md).
//
// Negative controls, as `ifdef defines:
//   INJECT_BUG_DRUM_READY_STALL  the drum input is never ready: the master mix
//                                waits forever, no sample is strobed
//   INJECT_BUG_VOICE_SILENT      a note is driven over SPI and the pins carry silence
// The DRUM_BUS_STALE and DRUM_DONE_NOWAIT controls below are synth_top.v's and
// are inert here (their bus is constant zero); they are kept so the shared text
// is the joined chip's and not a hand-edited copy of it.
"""

DRUMS_BEGIN = "    // ---- the drum section"
CONTROLS_BEGIN = "    // ---- the two integration defects"
VOICE_BEGIN = "    // ---- the voice, the ladder, the master mix"
NO_DRUMS = """\
    // ---- no drum section: THE VOICE ALONE (issue #1049) ---------------------------
    // tools/gen_synth_top_voice.py puts this block where synth_top.v has drum_regs,
    // drum_kit and their done/busy handshake. Nothing is ever reset, busy or valid;
    // both drum buses are zero; and the drum input is ready in EVERY cycle, so the
    // master mix never waits for a section that is not there and finishes each frame
    // on the voice's own cue. A SEC = 1 write still crosses the link and is dropped:
    // `wr_drum` has no reader here.
    wire                  d_soft_rst = 1'b0;
    wire                  rst_n_drum = rst_n & ~d_soft_rst;
    wire signed [21:0]    dmix = 22'sd0;              // the mix bus (15.5)
    wire signed [18:0]    body = 19'sd0;              // the body bus (15.6), Q4.15
    wire                  mix_valid = 1'b0;
    wire                  body_valid = 1'b0;
    wire                  drum_done;                  // the master mix's cue; set in every cycle
    assign drum_busy = 1'b0;
`ifdef INJECT_BUG_DRUM_READY_STALL
    // Negative control: the voice alone with its drum input never reported ready.
    // The master mix waits for a drum section that is not there: the voice is busy
    // at every tick and no sample is strobed.
    assign drum_done = 1'b0;
`else
    assign drum_done = 1'b1;
`endif

"""

SAMPLE_DECL = "    wire signed [15:0] sample;\n"
SAMPLE_CORE_DECL = "    wire signed [15:0] sample_core;\n"
SAMPLE_PORT = ".sample(sample), .sample_valid(sample_valid), .busy(voice_busy),"
SAMPLE_CORE_PORT = ".sample(sample_core), .sample_valid(sample_valid), .busy(voice_busy),"
I2S_BEGIN = "    // ---- I2S "
SAMPLE_CONTROL = """\
`ifdef INJECT_BUG_VOICE_SILENT
    // Negative control: a note is driven over SPI and the chip emits silence.
    wire signed [15:0] sample = 16'sd0;
`else
    wire signed [15:0] sample = sample_core;
`endif

"""


def _once(text: str, anchor: str, what: str) -> int:
    n = text.count(anchor)
    if n != 1:
        raise ValueError(f"{what}: expected exactly one {anchor!r} in synth_top.v, found {n}")
    return text.index(anchor)


def generate(source: str) -> str:
    """The voice-alone top, from synth_top.v's text. ValueError if an anchor moved."""
    nettype = "`default_nettype none\n"
    cut = _once(source, nettype, "header") + len(nettype)
    body = source[cut:]
    for anchor, what in ((DRUMS_BEGIN, "drum section start"), (CONTROLS_BEGIN, "controls section start"),
                         (VOICE_BEGIN, "voice section start"), (SAMPLE_DECL, "sample declaration"),
                         (SAMPLE_PORT, "voice sample port"), (I2S_BEGIN, "I2S section start"),
                         ("module synth_top #(\n", "module name")):
        _once(body, anchor, what)
    begin, controls, voice = (body.index(a) for a in (DRUMS_BEGIN, CONTROLS_BEGIN, VOICE_BEGIN))
    if not begin < controls < voice:
        raise ValueError("the drum section, the controls and the voice are not in that order in synth_top.v")
    body = body[:begin] + NO_DRUMS + body[controls:]
    body = body.replace("module synth_top #(\n", "module synth_top_voice #(\n")
    body = body.replace(SAMPLE_DECL, SAMPLE_CORE_DECL)
    body = body.replace(SAMPLE_PORT, SAMPLE_CORE_PORT)
    i2s = body.index(I2S_BEGIN)
    body = body[:i2s] + SAMPLE_CONTROL + body[i2s:]
    return HEADER + nettype + body


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="exit 1 if the committed file is stale")
    a = ap.parse_args(argv)
    try:
        text = generate(SOURCE.read_text())
    except (OSError, ValueError) as exc:
        print(f"gen_synth_top_voice: REFUSED -- {exc}")
        return 2
    if a.check:
        try:
            current = TARGET.read_text()
        except OSError as exc:
            print(f"gen_synth_top_voice: REFUSED -- {exc}")
            return 2
        if current != text:
            print(f"gen_synth_top_voice: STALE -- {TARGET.name} is not what {SOURCE.name} yields; "
                  "run tools/gen_synth_top_voice.py and read the diff")
            return 1
        print(f"gen_synth_top_voice: {TARGET.name} is what {SOURCE.name} yields "
              f"({text.count(chr(10))} lines)")
        return 0
    TARGET.write_text(text)
    print(f"gen_synth_top_voice: wrote {TARGET.relative_to(ROOT)} from {SOURCE.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
