#!/usr/bin/env python3
"""The existing voice benches, run on the area-reduced 2x voices (issue #1048).

rtl-sketch/voice_shared/ holds drop-in replacements for two blocks of the 2x
voice: the oscillator bank and the filter's rate converter. They keep the module
names, ports and arithmetic of the originals, so the check is the originals'
own: the same model, stimulus, taps and zero tolerance. Each selected replacement
enables its 2x path in both model and RTL. The shared bank excludes --pulse2x
because three rectangles with ROUTE enabled can overrun a frame. Nothing here
changes any file the Arty image compiles.

  tools/verify_voice_shared.py voice [verify_voice arguments]
  tools/verify_voice_shared.py top   [verify_synth_top arguments]
  tools/verify_voice_shared.py conv [--frames N] [--inject NAME] [--expect-fail]
  tools/verify_voice_shared.py [--direct] [--stress] voice|top ...

  voice   component bench: every sample, every contract 16.4 tap, final state
  top     through the SPI and I2S pins
  conv    the rate converter alone against model/filter_rate_chain.py, strobed
          once a frame at the spacing its contract allows. (The original's bench
          strobes every cycle, which the serial form refuses by design.)

  --direct    the other candidate instead: rtl-sketch/voice_dp_direct.v against
              model/voice_direct2x.py. A different specification, so a PASS says
              the RTL is that model, not that it sounds like the 2x voice.
  --stress    (voice) test modulation, glide, high increments and short frames
              on a continuing voice with the drum filter off. Separately run
              --stress voice --only bank3 for three gliding saws from reset
              with both sub-steps active and the drum filter on.
  --blocks osc,filter   which replacements to use (default both), given first
  --inject NAME         after the mode: a defect of the bench's own, or one of these files':
                        OSC2X_BANK_CROSSTALK, OSC2X_BANK_LASTPAIR,
                        RATE_CONV_2X_SIGN, RATE_CONV_2X_NEWEST, RATE_CONV_2X_CLAMP,
                        VOICE_DIRECT_SUBPHASE, VOICE_DIRECT_STEP, VOICE_DIRECT_STALE,
                        VOICE_DIRECT_NOWAIT, DECIM_OUT_SIGN

Every run first asserts that the file it means to test is the one it compiles.
Exit status is the bench's own: 0 identical, 1 differed, 2 did not run.
"""
from __future__ import annotations

import argparse
import pathlib
import re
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
CONV_CONTROLS = ("RATE_CONV_2X_SIGN", "RATE_CONV_2X_NEWEST", "RATE_CONV_2X_CLAMP")
CONTROLS = ("OSC2X_BANK_CROSSTALK", "OSC2X_BANK_LASTPAIR", *CONV_CONTROLS,
            "VOICE_DIRECT_SUBPHASE", "VOICE_DIRECT_STEP", "VOICE_DIRECT_STALE", "VOICE_DIRECT_NOWAIT",
            "DECIM_OUT_SIGN")
TWO_X = ("osc_2x_saw_bank.v", "osc_2x_saw_path.v", "polyblep_saw_pair.v", "osc_substep_pair.v",
         "decimate_2x_tm_sym.v", "rate_conv_2x.v")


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


def direct(files) -> list[str]:
    """`files` with the direct voice in place of voice_dp.v and its 2x blocks."""
    out = [f for f in map(str, files) if f not in TWO_X]
    if "voice_dp.v" not in out or len(out) == len(files):
        raise ValueError("the bench's file list has no 2x voice to replace")
    out[out.index("voice_dp.v")] = "voice_dp_direct.v"
    return out + ["decim_out_2x.v"]


def spec_as_direct(*modules) -> None:
    """Make VoiceDirect2x what every later VoiceFx(...) call in `modules` builds.
    Each module that imported the name needs it: one left out compares this RTL
    with the other voice's model, which fails."""
    from voice_direct2x import VoiceDirect2x

    class Spec(VoiceDirect2x):
        def __init__(self, **options):                    # the benches pass VoiceFx's 2x switches
            super().__init__()
    for m in modules:
        m.VoiceFx = Spec


def bank_stress(*, wave="saw", route=1):
    """At frame 46 all three increments change and both sub-steps open a window.
    Start at reset so the jumps land at the intended phases."""
    import voice_fx as vf
    regs = vf.VoiceFx.patch_regs(waves=(wave,) * 3)
    regs.update(mroute=5, drift=1, glide=256, route=route)
    writes = [(0, "GATE", 1)]
    writes += [(f, "INC", k, 0xF00000, True) for k, f in enumerate((1, 17, 33))]
    writes += [(f, "INC", k, 0xF80000, False) for k, f in enumerate((37, 41, 45))]
    return "bank3", f"three gliding {wave}s, ROUTE={route}", regs, writes, 47


def stress(which, only=None):
    """The original continuing stress set, or the isolated bank deadline case."""
    import voice_fx as vf
    if only == {"bank3"}:
        return [bank_stress()]
    out = []
    for key, waves, mod, notes in (
            ("shark3", ("shark",) * 3, True, (60, 100, 36, 108, 72)),
            ("rect3", ("pulse15", "pulse29", "square"), True, (60, 100, 36, 108, 72)),
            ("mixed3", ("shark", "shark", "pulse15"), True, (84, 108, 48, 96, 60)),
            ("saw3", ("saw",) * 3, True, (60, 100, 36, 108, 72)),
            ("short3", ("sine", "tri", "sine"), True, (60, 100, 36, 108, 72))):
        regs = vf.VoiceFx.patch_regs(waves=waves, detune=(0.0, 0.1, 7.0), mix=(1.0, 0.8, 0.7), noise=0.3, nsel=1,
                                     cutoff=(200, 12000), q=0.9, drive=1.6, amp=(0.002, 0.2, 0.8, 0.1),
                                     fenv=(0.001, 0.2, 0.5, 0.1), track=0.5, glide_s=0.2, mod_mix=0.5, mod_wheel=1.0,
                                     osc_mod=mod, filt_mod=mod, osc3_ctl=mod, drift_cents=2.0)
        w = [(0, "INC", k, x, True) for k, x in enumerate(vf.VoiceFx.note_incs(48, regs["detune"]))] + [(0, "GATE", 1)]
        for j, n in enumerate(notes):
            w += [(10 + 800 * j, "INC", k, x, False) for k, x in enumerate(vf.VoiceFx.note_incs(n, regs["detune"]))]
        if only is None or key in only:
            out.append((key, f"deadline stress, {'/'.join(waves)}", regs, w, 4000))
    if only is None or "legal3" in only:
        regs = vf.VoiceFx.patch_regs(waves=("shark",) * 3, cutoff=(200, 12000), q=0.9, noise=0.3, nsel=1, glide_s=2.0,
                                     mod_mix=0.5, mod_wheel=1.0, mod_pitch=0.05, osc_mod=True, filt_mod=True,
                                     osc3_ctl=True, drift_cents=2.0)
        lo, hi = (0xC00000, 0xC80000, 0xD00000), (0xFF0000, 0xF80000, 0xF00000)
        w = [(0, "INC", k, x, True) for k, x in enumerate(lo)] + [(0, "GATE", 1)]
        for j in range(3):
            w += [(10 + 700 * j, "INC", k, x, False) for k, x in enumerate((hi, lo, hi)[j])]
        out.append(("legal3", "deadline stress, three shark-tooths above 24 kHz", regs, w, 2800))
    return out


def conv(frames: int, inject: str | None, expect_fail: bool) -> int:
    import filter_rate_chain as frc
    if frames <= 0 or (expect_fail and not inject) or (inject is not None and inject not in CONV_CONTROLS):
        print("verify_voice_shared conv: NO-VERDICT -- need positive frames and a converter injection for a control")
        return 2
    iverilog, vvp = shutil.which("iverilog"), shutil.which("vvp")
    if not iverilog or not vvp:
        print("verify_voice_shared conv: NO-VERDICT -- iverilog/vvp unavailable"); return 2
    rng = np.random.default_rng(0x1048)
    x = rng.integers(-32768, 32768, frames, dtype=np.int16)
    x[:60] = np.where(np.arange(min(frames, 60)) % 4 < 2, 32767, -32768)  # the overshoot corner
    yh = rng.integers(-262144, 262144, 2 * frames, dtype=np.int32)
    yh[:120] = np.where(np.arange(min(2 * frames, 120)) % 6 < 3, 262143, -262144)  # the 19-bit rail
    c = frc.CausalRateConverter(2)
    hi = c.reconstruct(x)
    want = np.column_stack((x, np.clip(hi[::2], -65536, 65535), np.clip(hi[1::2], -65536, 65535),
                            yh[::2], yh[1::2], c.decimate(yh, output_bits=19)))
    with tempfile.TemporaryDirectory(prefix="rate-conv-shared-") as tmp:
        t = pathlib.Path(tmp)
        (t / "v.txt").write_text("".join(" ".join(map(str, r)) + "\n" for r in want.tolist()))
        compile_cmd = [iverilog, "-g2012", "-o", str(t / "s"), *([f"-DINJECT_BUG_{inject}"] if inject else []),
                       str(SHARED / "rate_conv_2x.v"), str(SHARED / "tb_rate_conv_2x_framed.v")]
        try:
            built = subprocess.run(compile_cmd, capture_output=True, text=True, timeout=300)
            if built.returncode:
                print("verify_voice_shared conv: NO-VERDICT -- " + built.stderr[-1500:]); return 2
            run = subprocess.run([vvp, "-n", str(t / "s"), f"+vectors={t / 'v.txt'}"],
                                 capture_output=True, text=True, timeout=300)
        except (OSError, subprocess.TimeoutExpired) as exc:
            print(f"verify_voice_shared conv: NO-VERDICT -- {exc}")
            return 2
    print(run.stdout, end="")
    markers = [line for line in run.stdout.splitlines() if "FRAMED_" in line]
    passed = markers == [f"FRAMED_PASS frames={frames}"]
    failed = len(markers) == 1 and re.fullmatch(rf"FRAMED_FAIL frames={frames} mismatches=[1-9][0-9]*", markers[0])
    if run.returncode or not (passed or failed):
        print(f"verify_voice_shared conv: NO-VERDICT -- expected one result for {frames} frames "
              f"(vvp exit {run.returncode}) {run.stderr[-1500:]}")
        return 2
    if expect_fail:
        print(f"verify_voice_shared conv: {'PASS -- caught' if failed else 'NOT CAUGHT'} ({inject})")
        return 0 if failed else 1
    print(f"verify_voice_shared conv: {'PASS' if passed else 'FAIL'}")
    return 0 if passed else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    choice = ap.add_mutually_exclusive_group()
    choice.add_argument("--blocks", default="osc,filter")
    choice.add_argument("--direct", action="store_true")
    ap.add_argument("--stress", action="store_true")
    ap.add_argument("bench", choices=("voice", "top", "conv"))
    a, rest = ap.parse_known_args(argv)
    blocks = a.blocks.split(",")
    if a.bench == "conv":
        p = argparse.ArgumentParser(prog="verify_voice_shared conv")
        p.add_argument("--frames", type=int, default=4000)
        p.add_argument("--inject", choices=CONV_CONTROLS)
        p.add_argument("--expect-fail", action="store_true")
        b = p.parse_args(rest)
        return conv(b.frames, b.inject, b.expect_fail)
    if not set(blocks) <= BLOCKS.keys() or len(set(blocks)) != len(blocks):
        ap.error(f"select each block at most once from {sorted(BLOCKS)}")
    # Parse both --flag=value and --flag value before forwarding to the
    # benches. Raw rate defines would change the RTL without its model.
    selection = argparse.ArgumentParser(add_help=False)
    selection.add_argument("--osc2x", action="store_true")
    selection.add_argument("--filter2x", action="store_true")
    selection.add_argument("--pulse2x", action="store_true")
    selection.add_argument("--define", action="append", default=[])
    selection.add_argument("--inject")
    selection.add_argument("--only")
    selection.add_argument("--rtl")
    flags, rest = selection.parse_known_args(rest)
    if flags.rtl is not None:
        rest.extend(["--rtl", flags.rtl])
    if flags.only is not None:
        if "bank3" in flags.only.split(",") and (not a.stress or flags.only != "bank3"):
            ap.error("run bank3 alone from reset with --stress voice --only bank3")
        rest.extend(["--only", flags.only])
    for define in flags.define:
        if define.partition("=")[0] in {"VOICE_OSC_2X", "VOICE_FILTER_2X", "VOICE_PULSE_2X"}:
            ap.error("use the 2x options to select both model and RTL, not --define")
        rest.extend(["--define", define])
    if flags.pulse2x:
        if a.direct or "osc" in blocks:
            ap.error("--pulse2x is unsupported on the reduced voices (shared bank can overrun with ROUTE)")
        rest.append("--pulse2x")
    if a.direct and a.bench == "voice" and (flags.osc2x or flags.filter2x):
        ap.error("the direct voice has its own 2x datapath; the component bench needs no 2x switches")
    if flags.osc2x or (not a.direct and "osc" in blocks):
        rest.append("--osc2x")
    if flags.filter2x or (not a.direct and "filter" in blocks):
        rest.append("--filter2x")
    if flags.inject:
        if a.bench == "voice" and flags.inject in CONTROLS:
            rest.extend(["--define", f"INJECT_BUG_{flags.inject}"])
        else:
            rest.extend(["--inject", flags.inject])

    swapped = direct if a.direct else lambda files: swap(files, blocks)
    if a.bench == "voice":
        import verify_voice as vv
        original = vv.RTL_FILES, vv.patch_to_writes, vv.vf.VoiceFx, vv.scenarios
        try:
            vv.RTL_FILES = swapped(vv.RTL_FILES)
            if a.direct:
                # Use the attested bench's own override slot for either source.
                vv.RTL_FILES[vv.RTL_FILES.index("voice_dp_direct.v")] = "voice_dp.v"
                if flags.rtl is None:
                    rest.extend(["--rtl", str(RTL / "voice_dp_direct.v")])
                spec_as_direct(vv.vf)
            if a.stress:
                vv.scenarios = stress
                patch = vv.patch_to_writes

                def patch_with_route(regs, f0):
                    writes = patch(regs, f0)
                    if "route" in regs:
                        writes.append((f0, 0, 0x0F, regs["route"]))
                    return writes

                vv.patch_to_writes = patch_with_route
            return vv.main(rest)
        finally:
            vv.RTL_FILES, vv.patch_to_writes, vv.vf.VoiceFx, vv.scenarios = original
    import verify_synth_top as vt
    if a.direct and "--voice-only" not in rest:
        ap.error("the direct voice has no drum path: top needs --voice-only")
    original = vt.SRCS, vt.VOICE_ONLY_SRCS, vt.vf.VoiceFx, vt.stm.VoiceFx
    try:
        vt.SRCS = tuple(swapped(vt.SRCS))
        vt.VOICE_ONLY_SRCS = tuple(swapped(vt.VOICE_ONLY_SRCS))
        if a.direct:
            spec_as_direct(vt.vf, vt.stm)
        print(f"verify_voice_shared: compiling {' '.join(vt.VOICE_ONLY_SRCS if '--voice-only' in rest else vt.SRCS)}")
        status = vt.main(rest)
    finally:
        vt.SRCS, vt.VOICE_ONLY_SRCS, vt.vf.VoiceFx, vt.stm.VoiceFx = original
    if "--expect-fail" not in rest:
        return status
    # as verify_synth_top.py's own __main__ judges a control
    inject = flags.inject
    why = vt.voice_only_control_reason(inject, vt.LAST) if status == 1 and inject not in CONTROLS else None
    caught = status == 1 and not why
    print(f"verify_voice_shared: negative control {inject} {'CAUGHT' if caught else f'NOT CAUGHT ({why or status})'}")
    return 0 if caught else 1


if __name__ == "__main__":
    raise SystemExit(main())
