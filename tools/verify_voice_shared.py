#!/usr/bin/env python3
"""The existing voice benches, run on the area-shared 2x blocks (issue #1048).

rtl-sketch/voice_shared/ holds drop-in replacements for two blocks of the 2x
voice: the oscillator bank and the filter's rate converter. They keep the module
names, ports and arithmetic of the originals, so the check is the originals'
own: the same model, stimulus, taps and zero tolerance, with only the file list
changed. Nothing here modifies verify_voice.py, verify_synth_top.py or any file
the Arty image compiles.

  tools/verify_voice_shared.py voice [verify_voice arguments]
  tools/verify_voice_shared.py top   [verify_synth_top arguments]
  tools/verify_voice_shared.py conv [--frames N] [--inject NAME] [--expect-fail]

  voice   component bench: every sample, every contract 16.4 tap, final state
  top     through the SPI and I2S pins
  conv    the rate converter alone against model/filter_rate_chain.py, strobed
          once a frame at the spacing its contract allows. (The original's bench
          strobes every cycle, which the serial form refuses by design.)

  --blocks osc,filter   which replacements to use (default both), given first
  --bank-inject NAME    compile an INJECT_BUG_<NAME> of the shared blocks:
                        OSC2X_BANK_CROSSTALK, OSC2X_BANK_LASTPAIR,
                        RATE_CONV_2X_SIGN, RATE_CONV_2X_NEWEST, RATE_CONV_2X_CLAMP

Every run first asserts that the file it means to test is the one it compiles.
Exit status is the bench's own: 0 identical, 1 differed, 2 did not run.
"""
from __future__ import annotations

import argparse
import pathlib
import shutil
import subprocess
import sys
import tempfile

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parents[1]
RTL = ROOT / "rtl-sketch"
SHARED = RTL / "voice_shared"
sys.path[:0] = [str(RTL), str(ROOT / "model")]

#: block -> (replacement file, original files it makes unnecessary)
BLOCKS = {
    "osc": ("osc_2x_saw_bank.v", ("osc_2x_saw_bank.v", "osc_2x_saw_path.v", "polyblep_saw_pair.v",
                                  "osc_substep_pair.v", "decimate_2x_tm_sym.v")),
    "filter": ("rate_conv_2x.v", ("rate_conv_2x.v",)),
}
CONTROLS = ("OSC2X_BANK_CROSSTALK", "OSC2X_BANK_LASTPAIR",
            "RATE_CONV_2X_SIGN", "RATE_CONV_2X_NEWEST", "RATE_CONV_2X_CLAMP")


def swap(files, blocks) -> list[str]:
    """`files` with each block's originals removed and its replacement added.
    ValueError if an original was not there: the swap would then test nothing."""
    out = [str(f) for f in files]
    for block in blocks:
        new, old = BLOCKS[block]
        for name in old:
            if name not in out:
                raise ValueError(f"{name} is not in the bench's file list; block {block!r} cannot be swapped")
            out.remove(name)
        out.append(f"voice_shared/{new}")
    return out


def conv(frames: int, inject: str | None, expect_fail: bool) -> int:
    import filter_rate_chain as frc
    iverilog, vvp = shutil.which("iverilog"), shutil.which("vvp")
    if not iverilog or not vvp:
        print("verify_voice_shared conv: NO-VERDICT -- iverilog/vvp unavailable"); return 2
    rng = np.random.default_rng(0x1048)
    x = rng.integers(-32768, 32768, frames, dtype=np.int16)
    x[:60] = np.where(np.arange(60) % 4 < 2, 32767, -32768)            # the overshoot corner
    yh = rng.integers(-262144, 262144, 2 * frames, dtype=np.int32)
    yh[:120] = np.where(np.arange(120) % 6 < 3, 262143, -262144)       # the 19-bit rail
    c = frc.CausalRateConverter(2)
    hi = c.reconstruct(x)
    want = np.column_stack((x, np.clip(hi[::2], -65536, 65535), np.clip(hi[1::2], -65536, 65535),
                            yh[::2], yh[1::2], c.decimate(yh, output_bits=19)))
    with tempfile.TemporaryDirectory(prefix="rate-conv-shared-") as tmp:
        t = pathlib.Path(tmp)
        (t / "v.txt").write_text("".join(" ".join(map(str, r)) + "\n" for r in want.tolist()))
        built = subprocess.run([iverilog, "-g2012", "-o", str(t / "s"), *([f"-DINJECT_BUG_{inject}"] if inject else []),
                                str(SHARED / "rate_conv_2x.v"), str(SHARED / "tb_rate_conv_2x_framed.v")],
                               capture_output=True, text=True)
        if built.returncode:
            print("verify_voice_shared conv: NO-VERDICT -- " + built.stderr[-1500:]); return 2
        run = subprocess.run([vvp, "-n", str(t / "s"), f"+vectors={t / 'v.txt'}"], capture_output=True, text=True)
    print(run.stdout, end="")
    status = 0 if f"FRAMED_PASS frames={frames}" in run.stdout else 1 if "FRAMED_FAIL" in run.stdout else 2
    if expect_fail:
        print(f"verify_voice_shared conv: {'PASS -- caught' if status == 1 else 'NOT CAUGHT'} ({inject})")
        return 0 if status == 1 else 1
    print(f"verify_voice_shared conv: {('PASS', 'FAIL', 'NO-VERDICT')[status]}")
    return status


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--blocks", default="osc,filter")
    ap.add_argument("--bank-inject", default=None, choices=CONTROLS)
    ap.add_argument("bench", choices=("voice", "top", "conv"))
    a, rest = ap.parse_known_args(argv)
    blocks = [b for b in a.blocks.split(",") if b]
    if a.bench == "conv":
        p = argparse.ArgumentParser(prog="verify_voice_shared conv")
        p.add_argument("--frames", type=int, default=4000)
        p.add_argument("--inject", choices=CONTROLS, default=a.bank_inject)
        p.add_argument("--expect-fail", action="store_true")
        b = p.parse_args(rest)
        return conv(b.frames, b.inject, b.expect_fail)
    unknown = [b for b in blocks if b not in BLOCKS]
    if unknown:
        ap.error(f"unknown block(s) {unknown}; choose from {sorted(BLOCKS)}")
    if a.bench == "voice":
        import verify_voice as vv
        vv.RTL_FILES = swap(vv.RTL_FILES, blocks)
        print(f"verify_voice_shared: compiling {' '.join(vv.RTL_FILES)}")
        if a.bank_inject:
            rest += ["--define", f"INJECT_BUG_{a.bank_inject}"]
        return vv.main(rest)
    import verify_synth_top as vt
    vt.SRCS = tuple(swap(vt.SRCS, blocks))
    vt.VOICE_ONLY_SRCS = tuple(swap(vt.VOICE_ONLY_SRCS, blocks))
    print(f"verify_voice_shared: compiling {' '.join(vt.VOICE_ONLY_SRCS if '--voice-only' in rest else vt.SRCS)}")
    if a.bank_inject:
        rest += ["--inject", a.bank_inject]
    return vt.main(rest)


if __name__ == "__main__":
    raise SystemExit(main())
