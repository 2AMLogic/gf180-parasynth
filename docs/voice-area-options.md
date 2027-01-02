# Fitting a 2x voice into a quarter slot

**A voice that runs at 96 kHz from oscillator to filter fits one quarter slot.** It
takes the same area as the single-rate voice (67.4 % of the core against 67.7 %) and
it routes, at 69 % with its clock tree: 0 router DRC errors and 0 antenna violations. This is the *direct* voice
below. It has its own sound model and still needs listening acceptance.

The *shared* voice matched `VoiceFx` at `2cd5688a` with R1's switches
(`VOICE_OSC_2X` and `VOICE_FILTER_2X`, pulse oversampling off). It reached
a placeable size with clock gating and cells the flow normally avoids.

**Neither comparison establishes sample identity with a published Arty image.**
[Frozen R1](../fpga/release/R1.md) predates the shark-tooth modulation tap
repair and used a 25-bit ladder `xg` register. The `SHARK_MOD_TAP` and
`LADDER_XG25` controls in `make controls` reproduce the observable differences.
[R2](../fpga/release/R2.md) enables `VOICE_PULSE_2X`, which the shared bank
excludes for timing. The **baseline 2x** rows below use the original parallel
blocks at the tested revision with R1's switches.

This page is evidence for the configuration decision in
[#1048](https://github.com/2AMLogic/gf180-parasynth/issues/1048), which is the
operator's. Nothing here changes the Arty image or any file it compiles. The areas
come from synthesis, placement and routing tools. None of it is silicon, and none of
it is sign-off DRC or LVS.

## The options

The core of a quarter slot is 1,673,401 µm². Areas are from synthesis. "Aliasing" is
inharmonic energy of a bare saw through the whole voice, as the improvement over the
single-rate voice for MIDI 52 to 100.

| Voice | Area, µm² | Of the core | Layout result | Less saw aliasing | Work left |
|---|---:|---:|---|---|---|
| Single-rate | 1,132,890 | 67.7 % | placed at 66.9 % ([record](pnr-voice-only.md)) | baseline | route it; accept the sound |
| **Direct 2x** | **1,127,960** | **67.4 %** | **routed, 0 router DRC, 0 antenna** | **6 to 9 dB** | accept the sound; a contract revision for the new voice |
| Shared 2x | 1,657,260 | 99.0 % | not attempted: too full | 14 to 19 dB | does not fit as is |
| Shared 2x, clock gating and `*_1` cells | 1,193,640 | 71.3 % | placed at 72.3 %, 78.1 % with its clock tree; routing not finished | 14 to 19 dB | check the gated netlist; justify the `*_1` cells |
| Baseline 2x | 3,318,940 | 198.3 % | cannot be placed | 14 to 19 dB | does not fit |
| 2x oscillators only | 2,112,810 | 126.3 % | cannot be placed | 2 to 3 dB | does not fit |
| 2x filter only | 2,332,640 | 139.4 % | cannot be placed | not measured | does not fit |

The layout rows were measured at `2cd5688a` (`shipping-2x` names the baseline
in `arms.json`). Before merging the latest
`voice_dp.v` change ([#2418](https://github.com/2AMLogic/gf180-parasynth/issues/2418)),
the same commands reproduced the cell counts and areas in
[`pnr-voice-only.md`](pnr-voice-only.md) exactly on this different host, so these rows
are comparable with that record.

Part of the direct voice's saving is not about 2x. It also leaves out the drum
filter, which the voice-only top feeds with a constant zero. The single-rate voice
could drop that too. It was not measured separately.

## Recommendation

Take the direct 2x voice, subject to listening. It costs no area over the single-rate
voice, it aliases less on the saw, square, pulse and shark-tooth, and it is the only 2x option that
needs no special cells or clock gating.

Choose the shared voice if preserving the tested baseline model's samples is
essential. Allow for extra checks on the gated netlist and small cells. Matching
a particular bitstream would require a separate comparison with its frozen sources.

## Where the extra area goes

The 2x voice is 2.19 million µm² larger than the single-rate one. That is duplicated
arithmetic, not memory. A hierarchical synthesis of the baseline 2x voice gives:

| Block | Area, µm² | What is in it |
|---|---:|---|
| Filter rate converter | 1,266,119 | all 41 taps multiplied in parallel; flip-flops are 4.7 % of it |
| Oscillator bank | 1,226,660 | three identical paths of 408,204, one for each oscillator |
| `voice_dp`'s own logic | about 908,000 | 870,000 in the single-rate voice |
| Ladder filter | 194,730 | one, already shared |

Each oscillator path has its own edge-correction arithmetic (211,587 µm², no
flip-flops) and its own decimator (190,126 µm²). Both blocks produce a full set of
results every clock and are read once or twice in a 256-clock frame.

## The two prototypes

**Shared** (`rtl-sketch/voice_shared/`) replaces those two blocks with drop-ins of the
same name, ports and arithmetic. The oscillator bank becomes one window unit and one
multiplier used in turn. The rate converter becomes bit-serial. Hierarchical area
falls from 1,226,660 to 328,591 µm² and from 1,266,119 to 180,595 µm².

**Direct** (`rtl-sketch/voice_dp_direct.v`) removes the work instead. The baseline 2x
voice makes each saw at 96 kHz, reduces it to 48 kHz, mixes, and then interpolates
back to 96 kHz for the filter. The direct voice runs the oscillator and mixer states
twice a frame on the multiplier it already has, and feeds the filter at 96 kHz. One
decimator after the filter is left (110,247 µm²). The file is generated from
`voice_dp.v` by [`tools/gen_voice_direct.py`](../tools/gen_voice_direct.py), and its
specification is [`model/voice_direct2x.py`](../model/voice_direct2x.py).

### What was checked

| Check | Shared | Direct |
|---|---|---|
| Compared with | baseline 2x model | its own model |
| Full scenario set, every sample, tap and final state | identical, 447,796 frames | identical, 447,796 frames |
| Original stress set, drum filter off | identical, 22,800 frames | identical, 22,800 frames |
| Through the SPI and I2S pins | identical | identical |
| Latest strobe observed in that stress set, deadline 254 | 221 | 197 at the tested musical pitches, 221 at high increments |
| Injected defects caught | 5 of 5, plus both existing 2x-off controls | 5 of 5 |

The original high-increment case (`legal3`) plays shark-tooths, which bypass the
shared oscillator bank. **Cycle 221 is not a bound.** The separate `bank3` case
starts from reset with three saws, drift, glide and `ROUTE=1` (register `0x0F`).
The second ladder context still runs on silent drum buses. At frame 46 the
divider recomputes all three reciprocals and both sub-steps open a window on
each oscillator. Counting sequencer cycles predicts a strobe at 246 with
routing on and 224 with it off.

With three oversampled squares, both edges can open at both sub-steps.
Each shared-bank invocation then takes 24 cycles instead of 20. The extra
12 cycles predict a strobe at 258, past the 254 deadline. The verification
wrapper and ORFS configuration refuse pulse oversampling on the shared bank.
`test_shared_bank_deadline` in `make verify-fast` measures both saw strobes
and checks the excluded configuration against a passing parallel-bank run
on identical square vectors. The bench stops at overrun, so it cannot
measure a strobe beyond the frame.

The synthesised netlists still need simulation or equivalence checks, especially
after clock gating.

## What each one costs in sound

Inharmonic energy through the whole voice, in dB; lower is better. Filter open,
resonance 0. All numbers are from the integer models, read by the repository's
existing estimator, and are in [`sound.json`](voice-area-options/sound.json).
That record names `f8eb379d` (`ship` is the baseline 2x model). The model
implementations are unchanged between that revision and `2cd5688a`.

| Saw, MIDI note | 40 | 52 | 64 | 76 | 88 | 100 |
|---|---:|---:|---:|---:|---:|---:|
| Single-rate | -45.2 | -43.0 | -40.2 | -38.0 | -36.2 | -33.5 |
| Direct 2x | -61.3 | -51.7 | -48.6 | -45.7 | -42.7 | -39.2 |
| Baseline and shared 2x | -61.3 | -57.5 | -54.2 | -52.1 | -50.6 | -52.1 |

| Square, MIDI note | 40 | 52 | 64 | 76 | 88 | 100 |
|---|---:|---:|---:|---:|---:|---:|
| Single-rate | -47.4 | -44.2 | -40.9 | -37.5 | -33.8 | -31.4 |
| Direct 2x | -63.2 | -53.4 | -49.8 | -46.5 | -42.9 | -39.9 |
| Baseline and shared 2x | -56.7 | -53.6 | -50.0 | -46.6 | -43.1 | -40.2 |

- **Saw.** The direct voice closes about 60 % of the gap at note 52 and a third of it
  at note 100. The baseline 2x voice stays 6 to 13 dB ahead from note 52 up.
- **Square and pulse.** The direct and baseline 2x voices are within about 1 dB of each
  other from note 52 up.
- **Driven filter** (3 kHz cutoff, resonance 0.7, drive 3). From note 52 up on a saw,
  the direct voice is 5 to 6 dB better than single-rate and the baseline 2x voice 9 to 11.
- **Self-oscillation tuning is not a reason to choose.** All four models give the same
  pitch to 0.1 cent: within 7.5 cents of the commanded cutoff from 200 Hz to 6 kHz, and
  15.6 cents flat at 10 kHz. Every version already updates the ladder twice a sample.
- **Level.** The direct saw is 1.4 dB louder than the baseline 2x saw, which is turned
  down to protect its decimator. Patches balanced by ear on the Arty board would need
  rebalancing.

The comparison with other synthesizers in [`saw-alias-2x.md`](saw-alias-2x.md) was not
repeated for the direct voice.

## Area measures that apply to any of them

| Voice | As is | Clock gating | `*_1` cells allowed | Both |
|---|---:|---:|---:|---:|
| Single-rate | 1,132,890 | 1,097,740 | 853,498 | 834,064 |
| Direct 2x | 1,127,960 | 1,073,980 | 857,366 | 831,965 |
| Shared 2x | 1,657,260 | 1,521,280 | 1,283,540 | 1,193,640 |

The smallest cells (`*_1`) are excluded by the platform's defaults. Allowing them
saves about a quarter of the area. An earlier joined chip with them did not route at
about 90 % full, so a low area with these cells is not by itself a promise of a route.
Booth multipliers saved 1 % and are not worth using.

## Wrong, then right

1. The first direct voice passed every value comparison and would still have missed
   its deadline: with all options active at very high increments it overran the frame.
   Overlapping the divider and the filter with the oscillators fixed it.
2. The first run of that test reported a pass because a misspelled option left drift
   switched off. The rerun with drift on is the one that failed.
3. The pins bench first failed on the direct voice because it was comparing with the
   baseline 2x model.
4. A first comparison of failing tests against `main` reported "same" from two empty
   files. Rerun properly, it found one failure from this change, now fixed.
5. The original stress set missed the shared bank with the drum filter enabled.
   The `bank3` regression now checks that combination separately.

The stress test also found a fault in the baseline voice: with a shark-tooth on
oscillator 3 used for modulation, its RTL and model disagreed. That was #2418, and it
was fixed on `main` while this work was under way.

## Reproducing it

```sh
IMG=openroad/orfs:26Q3-296-gda37dce1c@sha256:ebc8142da6d65d1a1e9a528aa2cedcde356243465dd859af8d3ade51075f8cb2
arm() {  # NAME, then flags and steps
  n=$1; shift
  ORFS_IMAGE=$IMG ORFS_WORK=$(mktemp -d) pnr/orfs/run-orfs.sh synth_top FLOW_VARIANT=$n VOICE_ONLY=1 \
    'DIE_AREA=0 0 1314.88 1317.12' 'CORE_AREA=10.64 11.76 1304.24 1305.36' "$@"
}
arm direct VOICE_IMPL=direct PLACE_DENSITY=0.78 synth floorplan place cts route     # about 50 minutes
arm shared VOICE_IMPL=shared VERILOG_DEFINES='-DVOICE_OSC_2X -DVOICE_FILTER_2X' \
  SYNTH_SCRIPT=$PWD/pnr/orfs/gf180_7t/synth_clockgate.tcl DONT_USE_CELLS= PLACE_DENSITY=0.82 synth floorplan place cts route

python3 tools/verify_voice_shared.py voice --set full --osc2x --filter2x      # shared
python3 tools/verify_voice_shared.py --stress voice --only bank3              # shared, from reset
python3 -m pytest -q -s tools/test_verify_voice_shared.py::test_shared_bank_deadline
python3 tools/verify_voice_shared.py --direct voice --set full                # direct
python3 tools/measure_voice_configs.py                                        # the sound tables, 2 minutes
```

Every arm's flags, areas and layout metrics, with the hashes of the RTL, are in
[`arms.json`](voice-area-options/arms.json). `make verify` runs the short forms of
these checks and `make controls` runs the injected defects.
