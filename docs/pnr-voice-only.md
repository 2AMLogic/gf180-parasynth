# Voice-only quarter-slot placement

**The archived synthesis control PASSED.** The replay of the archived synthesis, run
from the staged `2c7e3b53` archive on the pinned image, reproduces the archive's four
numbers exactly: 59,289 standard cells, 1,979,380 µm², 63,319 nets, 9 I/Os. With that
control in place, the two voices were measured at one candidate commit, `23287058`:

| Voice-only run | Quarter-slot verdict for #1049 |
|---|---|
| `voice-legacy-23287058` | **FITS AT PLACEMENT** |
| `voice-ship-23287058` | **DOES NOT FIT** |

**The voice the Arty image builds — `VOICE_OSC_2X` and `VOICE_FILTER_2X`, the R1
voice — does not fit one quarter slot.** Its 91,460 synthesised standard cells occupy
3,322,910 µm²; the slot's core is 1,673,401 µm². That is 198.6 % before a single
tapcell, and no placement can be legal on it: asked to place it anyway, OpenROAD's
global placer stops with `[ERROR GPL-0301] Utilization 217.363 % exceeds 100%.` The
single-rate voice alone does fit, at 66.9 % achieved utilisation with zero placement
violations, but that is not the shipping voice. #1051's documentation re-scope has its
answer: one quarter slot holds the legacy voice, not the 2× one.

## Wrong, then right, in producing this page

The previous revision of this page recorded six errors; the sixth was an archive
replay reported as passing. This revision re-measured everything. Its own errors,
each caught by a compile error or a tool refusal before any number was written down:

1. **A generated top that did not elaborate.** The first `synth_top_voice.v` declared
   neither `drum_done` nor, because the drum section's replacement range ran one
   marker too far, the `dmix_v`/`done_v` controls below it. iverilog refused both,
   before the ORFS image was started.
2. **A file list copied from the old recipe.** The first collection asked for
   `synth_stat.txt` and `config.mk`, which this image's ORFS does not write into the
   log directory. The collector refused the whole collection rather than drop them.
3. **Evidence directories named with the full commit.** Re-collected under the short
   form the tests and this page cite. No number moved.

None of these reached a measurement. The wrong-then-right rate on the numbers
themselves this time is 0 of 5 arms — which is what the passing control is for.

## 1. What was run

One host (`loom-crew-2`, x86-64, 16 cores, Docker 29.9.2), one image, one flow, seven
runs from two staged archives. The operator ruling of 2026-12-21 names an ORFS-capable
host as acceptable; this one had the pinned image by digest before anything ran.

| | |
|---|---|
| control source | `git archive 2c7e3b53` of `rtl-sketch`, `spec/reference/tables`, `pnr/orfs/synth_top`, `pnr/orfs/gf180_7t` — `git diff --exit-code d1e5068 2c7e3b53` on those paths is empty |
| candidate source | `23287058` on `feature/issue-1049`, staged the same way; every comparison arm lists the RTL and configuration hashes in `run.json`, and all five hold the same bytes |
| image | `openroad/orfs:26Q3-296-gda37dce1c@sha256:ebc8142da6d65d1a1e9a528aa2cedcde356243465dd859af8d3ade51075f8cb2`, pulled by digest; `docker image inspect` reports that same digest |
| tools | Yosys `0.68+post`, OpenROAD `26Q3-1260-g06a5a02279` (read from inside the image, in every `run.json`) |
| flow | `pnr/orfs/run-orfs.sh synth_top …`, `pnr/orfs/synth_top/config.mk`: `gf180`, `TRACK_OPTION=7t`, `CORNER=TC` (tt_025C_5v00), 81.38 ns SDC, stock `DONT_USE_CELLS = *_1`, `ABC_AREA=1`, `SYNTH_MEMORY_MAX_BITS=65536` |
| die, core | **inputs**, set on every command line: die `0 0 1314.88 1317.12` = 1,731,855 µm², core `10.64 11.76 1304.24 1305.36` = 1,673,401 µm². `CORE_UTILIZATION` is not set anywhere |
| selection | `VOICE_ONLY=1` on the make command line: the top is `synth_top_voice` and no drum source is listed. The joined chip is the default |

### The voice alone is a second top, not a parameter on `synth_top` (criterion 2, and §6 of the old page)

`rtl-sketch/synth_top_voice.v` is **generated** from `synth_top.v` by
`tools/gen_synth_top_voice.py`: the drum section becomes the tie-offs its handshake
needs — both drum buses zero, `drum_busy` 0, the drum input ready in every cycle — and
every other line is `synth_top.v`'s, byte for byte. `make verify` runs the generator's
`--check`, which refuses a copy that is not what today's `synth_top.v` yields, and
`tools/test_gen_synth_top_voice.py` holds the two lists (`config.mk`'s `VOICE_ONLY`
sources and the bench's `VOICE_ONLY_SRCS`) equal and the voice top out of `SRCS`.

Why this shape. `synth_top.v` is a compiled source of the Arty image and
`fpga/build_arty.py` binds the published verification to its exact bytes. The prior
candidate put `WITH_DRUMS` into it (`31d01fc0`); that needs a Vivado release re-bind
before it can land. With a second top, **no Arty compiled input changes**:
`tools/check_arty_evidence_binding.py` prints BOUND in both scopes at `23287058`.
`rtl-sketch/synth_top_voice.v` is not in `SRCS`, so the Arty build never sees it.

The voice-legacy arm's synthesis is **identical** to the previous candidate's
`WITH_DRUMS = 0` arm (37,187 cells, 1,132,960 µm², 40,003 nets), which is the expected
result of two logically equivalent tops and a check on the generator.

### Archived synthesis control (criterion 1)

| Synthesis metric | Archive at `d1e5068` | Rejected replay (previous page) | This replay |
|---|---:|---:|---:|
| Standard cells | 59,289 | 86,224 | **59,289** |
| Standard-cell area (µm²) | 1,979,380 | 2,858,170 | **1,979,380** |
| Nets | 63,319 | 91,003 | **63,319** |
| I/Os | 9 | 11 | **9** |

```sh
python3 pnr/orfs/voice_only_fit.py control \
    pnr/orfs/evidence/synth_top/quarterslot-does-not-fit/1_synth.json \
    pnr/orfs/evidence/voice_only/control-replay-d1e5068/1_synth.json
# voice_only_fit: control PASSED -- ... 59,289 standard cells, 1,979,380 um2, 63,319 nets, 9 IOs
```

The receipt, the Yosys log and the stage metrics agree about what ran: the command
names the staged launcher and `ORFS_WORK` under a fresh directory, the Yosys log reads
the clock period from that directory and the adder/latch maps from the staged
`gf180_7t`, and `collect_voice_only.py` checked all three before writing.
**The wrong-source replay is kept** as `control-replay-rejected-worktree/`: beside
a clean placement, `report` still refuses on it (`test_voice_only_fit.py`), and
`test_matching_metrics_cannot_certify_a_wrong_tree` shows that even archive-matching
metrics with its Yosys log are refused on the work directory and the tech-map paths.

[Archive metrics](../pnr/orfs/evidence/synth_top/quarterslot-does-not-fit/1_synth.json) ·
[This replay](../pnr/orfs/evidence/voice_only/control-replay-d1e5068/run.json) ·
[Rejected replay](../pnr/orfs/evidence/voice_only/control-replay-rejected-worktree/run.json)

### Comparison inputs (criterion 2)

Both pairs use the same revision and differ within the pair by the selection only;
both `ship` arms enable the 2× saw and filter paths the Arty build selects.

| arm | selection | std cells | cell area µm² | of the core |
|---|---|---:|---:|---:|
| `joined-legacy` | `synth_top`, no defines | 86,211 | 2,857,900 | 170.8 % |
| `joined-ship` | `synth_top`, both 2× defines | 142,418 | 5,054,250 | 302.0 % |
| `voice-legacy` | `VOICE_ONLY=1`, no defines | 37,187 | 1,132,960 | 67.7 % |
| `voice-ship` | `VOICE_ONLY=1`, both 2× defines | 91,460 | 3,322,910 | **198.6 %** |

The joined chip's own synthesis grew slightly against the previous candidate's
numbers (86,224 → 86,211, 141,816 → 142,418) because that candidate's `synth_top.v`
carried the `g_drums` generate scope; the voice alone is unchanged.

**Structure, read from the cells ORFS actually synthesised**, each on the run's own
`1_1_yosys_canonicalize.rtlil` with the image's Yosys (`evidence/voice_only/hierarchy.txt`):

| checkpoint | asked | result |
|---|---|---|
| `joined_ship`, `joined_legacy` | `--drums` (the negative control) | the absence assertion rejected exactly `synth_top/u_drums`, `synth_top/u_dregs`; voice_dp, ladder_dp_n, spi_ctl, i2s_tx each present once |
| `voice_ship`, `voice_legacy` | `--no-drums` | no drum_regs or drum_kit cell; the four voice blocks each present once |

The same two selectors were run on the sources under both define sets, and each
fails on the other top: `--no-drums` on `synth_top` names both drum instances,
`--drums` on `synth_top_voice` reports a design without them.

## 2. Through the pins: the voice alone plays, and the bench knows when it does not

Run at `23287058` from a clean tree. `verify_synth_top.py --voice-only` builds
`synth_top_voice` from `VOICE_ONLY_SRCS` — the same files `config.mk` lists under
`VOICE_ONLY=1`, and no drum source — by the `-DVOICE_ONLY` the bench reads, and
refuses a run whose bench report does not name the top it asked for. Stimulus: the
M5A smoke phrase over the SPI pins, decoded from BCLK/LRCLK/SDATA, compared sample
for sample with the model.

| run | result |
|---|---|
| `--m5a-smoke --filter2x --voice-only --inject DRUM_READY_STALL --expect-fail` | **CAUGHT for its reason**: `FAIL -- the frame budget was not met: a datapath was busy at 4837 tick(s), overrun 1, 4838 frame(s) with no sample` |
| `… --voice-only --inject VOICE_SILENT --expect-fail` | **CAUGHT for its reason**: 4,541 of 4,837 periods differ from the model (the wire carries silence) |
| `… --inject DRUMS_ABSENT --expect-fail` (voice-only top, the default drum-bearing stimulus) | **CAUGHT for its reason**: 2,245 of 2,851 periods differ — the kit is gone |
| `… --m5a-smoke --filter2x --voice-only` | **PASS**: 61 writes, 4,837 periods, every one identical to the model; sample strobed in every frame, worst cycle 171 of 256; busy at 0 ticks; overrun 0; overflow 0 |
| `… --m5a-smoke --filter2x` (default selection, the joined chip) | **PASS**, 4,837 periods identical — the default did not move |

Both start-red controls elaborate and run for their full length; neither is a compile
failure counted as a catch. The decoded-wire file of the voice-alone clean run and of
the joined-default run have the **same sha256** (`32b05fc4…`): through the pins, with
no drum stimulus, the voice alone is the joined chip. Transcript:
`evidence/voice_only/pin-bench.txt`. These runs are in `make verify` (the clean run)
and `make controls` (the three controls).

After `origin/main` (`06c53587`) was merged into the branch — it changed
`verify_synth_top.py`'s M5A stimulus (4,837 → 4,801 periods) and the `Makefile`, and
no RTL, ROM or ORFS input (`git diff 23287058 8572a489 -- rtl-sketch/*.v
spec/reference/tables pnr/orfs/synth_top pnr/orfs/gf180_7t` is empty, so the ORFS
evidence above describes the merged tree exactly) — the same five runs were repeated
from the clean merged tree (`8572a489`) with the same five outcomes, and again the
voice alone's decoded wire equals the joined default's (`a7352bbb…`). That transcript
follows the first in `pin-bench.txt`.

## 3. The verdicts (criteria 4 and 5)

### `voice-ship-23287058`: DOES NOT FIT

```sh
python3 pnr/orfs/voice_only_fit.py report pnr/orfs/evidence/voice_only/voice-ship-23287058
# voice_only_fit: DOES NOT FIT -- 91,460 synthesised standard cells of 3,322,910 um2 exceed the
#   1,673,401 um2 quarter-slot core (198.6 %); no legal placement exists and none was consulted;
#   the flow's own floorplan stage reports 198.6 %; the cells overrun the core by 1,649,509 um2
```

The limiting evidence is physical and reproducible: standard cells alone are 1.65 mm²
larger than the core. The arm's run (synthesis and floorplan) exited 0 with zero flow
errors, and its floorplan stage states the same utilisation independently
(`floorplan__design__instance__utilization = 1.98599`, `Design area 3323350 um^2 199%`).

Placement was asked for anyway, in its own work directory (`… VOICE_ONLY=1
PLACE_DENSITY=0.78 synth floorplan place`). Synthesis and floorplan passed; tapcells
(1,992) and endcaps (660) were inserted; the global placer stopped the flow:

```
[ERROR GPL-0301] Utilization 217.363 % exceeds 100%.
Error: global_place_skip_io.tcl, 19 GPL-0301
```

That run exited 2 and is **not** collected — the collector binds successful runs only
— so it corroborates the verdict and is not its basis. The verdict rests on the two
clean stages above, which `report` reads only after the control, the receipt, the
command's selection and the stage digests all agree. `report` returns 1 for this arm
and prints no placement number.

### `voice-legacy-23287058`: FITS AT PLACEMENT

| | synthesis | floorplan | detailed placement |
|---|---:|---:|---:|
| standard cells | 37,187 | 37,187 | 38,283 |
| standard-cell area (µm²) | 1,132,960 | 1,132,960 | 1,120,280 |
| of the 1,673,401 µm² core | 67.7 % | 67.7 % | **66.9 % achieved** |

Completed detailed placement, **zero** final placement violations;
`check_placement`'s final counts are all zero (wrong regions, row and site alignment,
overlaps, edge spacing, padding). 553,121 µm² of core remain. The placer was **asked**
for density 0.78 and ended on 0.7838 after its routability loop; those are inputs to
the placer and are not the utilisation. 1,992 tapcells, 660 endcaps. The placement
stage's setup slack is +46.93 ns against the 81.38 ns clock — a pre-route number, not a
timing claim. `report` returns 0.

[Ship synthesis and floorplan](../pnr/orfs/evidence/voice_only/voice-ship-23287058/) ·
[Legacy placement metrics](../pnr/orfs/evidence/voice_only/voice-legacy-23287058/3_5_place_dp.json)

### What `report` refuses

An arm whose cells fit at synthesis but has no completed detailed placement is
REFUSED (`lacks 3_5_place_dp.json`), as is one whose recorded command did not ask for
placement, whose stage file is not in its receipt, whose die is not the quarter slot,
whose log carries a tool error, or whose placement finished with violations. An arm
whose cells exceed the core is DOES NOT FIT only from a successful, bound run; a
degenerate area (0, negative, NaN, inf) is REFUSED, never "fits". The limit is the
core, not the die. All of these are `test_voice_only_fit.py`.

## 4. Per-block evidence

`voice-ship-hier-23287058` ran `SYNTH_HIERARCHICAL=1` with the shipping defines: 105,834
cells, 3,680,850 µm² — 11 % larger than the flat synthesis, as module boundaries
forbid cross-block optimisation. It is a different strategy, not a fit number, and it
does not fit either. This image's ORFS does not write the per-module `stat` text into
its Yosys log, so no per-block split is published here; the previous page's split was
uncontrolled and is withdrawn with its evidence. A block-level budget for cutting the
2× voice to a slot is #1051's question and needs its own run.

## 5. Reproducing the control and the arms

From the checkout containing this document. Each run has its own work directory;
the collector refuses a log directory more than one batch record could have written.

```sh
set -e
git diff --exit-code d1e5068 2c7e3b53 -- rtl-sketch spec/reference/tables
run=$(mktemp -d)
IMG=openroad/orfs:26Q3-296-gda37dce1c@sha256:ebc8142da6d65d1a1e9a528aa2cedcde356243465dd859af8d3ade51075f8cb2
die='DIE_AREA=0 0 1314.88 1317.12'; core='CORE_AREA=10.64 11.76 1304.24 1305.36'
ship="'VERILOG_DEFINES=-DVOICE_OSC_2X -DVOICE_FILTER_2X'"

# 1. the control: the staged archive, the staged launcher, a fresh work directory
mkdir "$run/staged"
git archive -o "$run/control.tar" 2c7e3b53 -- rtl-sketch spec/reference/tables \
    pnr/orfs/synth_top pnr/orfs/gf180_7t
tar -xf "$run/control.tar" -C "$run/staged"
cp pnr/orfs/run-orfs.sh "$run/staged/pnr/orfs/"
python3 tools/run_all.py --json "$run/replay.json" \
    "env ORFS_IMAGE=$IMG ORFS_WORK='$run/control-work' '$run/staged/pnr/orfs/run-orfs.sh' synth_top FLOW_VARIANT=archived '$die' '$core' synth"
logs="$run/control-work/logs/gf180/synth_top/archived"
python3 pnr/orfs/voice_only_fit.py control \
    pnr/orfs/evidence/synth_top/quarterslot-does-not-fit/1_synth.json "$logs/1_synth.json"

# 2. the arms at one candidate SHA, staged the same way
mkdir "$run/arms"
git archive -o "$run/arms.tar" 23287058 -- rtl-sketch spec/reference/tables \
    pnr/orfs/synth_top pnr/orfs/gf180_7t
tar -xf "$run/arms.tar" -C "$run/arms"
cp pnr/orfs/run-orfs.sh "$run/arms/pnr/orfs/"
arm() {  # WORK VARIANT [extra make words]
  echo "env ORFS_IMAGE=$IMG ORFS_WORK='$run/work-$1' '$run/arms/pnr/orfs/run-orfs.sh' synth_top FLOW_VARIANT=$2 '$die' '$core' $3 $4"
}
python3 tools/run_all.py --jobs 2 --timeout 3600 --json "$run/arms.json" \
    "$(arm joined-ship joined_ship "$ship" synth)" \
    "$(arm joined-legacy joined_legacy '' synth)" \
    "$(arm voice-legacy voice_legacy '' 'VOICE_ONLY=1 PLACE_DENSITY=0.78 synth floorplan place')"
python3 tools/run_all.py --timeout 3600 --json "$run/ship-fp.json" \
    "$(arm voice-ship-fp voice_ship "$ship" 'VOICE_ONLY=1 PLACE_DENSITY=0.78 synth floorplan')"
python3 tools/run_all.py --timeout 3600 --json "$run/ship-hier.json" \
    "$(arm voice-ship-hier voice_ship_hier "$ship" 'VOICE_ONLY=1 SYNTH_HIERARCHICAL=1 synth')"
# the placement attempt that the placer refuses (exits 2; not collected). The
# refusal is the expected result; any other outcome still stops the recipe.
rc=0
python3 tools/run_all.py --json "$run/ship-place.json" \
    "$(arm voice-ship voice_ship "$ship" 'VOICE_ONLY=1 PLACE_DENSITY=0.78 synth floorplan place')" || rc=$?
test "$rc" -eq 1
grep -q 'GPL-0301' "$run/ship-place.json"

# 3. collect, then read the verdicts
full=1_synth.json,1_synth.log,1_2_yosys.log,2_1_floorplan.json,2_1_floorplan.log,2_3_floorplan_tapcell.log,3_3_place_gp.json,3_3_place_gp.log,3_4_place_resized.json,3_4_place_resized.log,3_5_place_dp.json,3_5_place_dp.log
syn=1_synth.json,1_synth.log,1_2_yosys.log
python3 pnr/orfs/collect_voice_only.py --out "$run/fit" \
    --batch "$run/replay.json" --batch "$run/arms.json" --batch "$run/ship-fp.json" --batch "$run/ship-hier.json" \
    --run "control-replay-d1e5068=$logs:$syn" \
    --source "control-replay-d1e5068=2c7e3b53:$run/staged" --variant control-replay-d1e5068=archived \
    --run "voice-legacy-23287058=$run/work-voice-legacy/logs/gf180/synth_top/voice_legacy:$full" \
    --source "voice-legacy-23287058=23287058:$run/arms" --variant voice-legacy-23287058=voice_legacy \
    --run "voice-ship-23287058=$run/work-voice-ship-fp/logs/gf180/synth_top/voice_ship:$syn,2_1_floorplan.json,2_1_floorplan.log,2_3_floorplan_tapcell.log" \
    --source "voice-ship-23287058=23287058:$run/arms" --variant voice-ship-23287058=voice_ship \
    --run "joined-legacy-23287058=$run/work-joined-legacy/logs/gf180/synth_top/joined_legacy:$syn" \
    --source "joined-legacy-23287058=23287058:$run/arms" --variant joined-legacy-23287058=joined_legacy \
    --run "joined-ship-23287058=$run/work-joined-ship/logs/gf180/synth_top/joined_ship:$syn" \
    --source "joined-ship-23287058=23287058:$run/arms" --variant joined-ship-23287058=joined_ship \
    --run "voice-ship-hier-23287058=$run/work-voice-ship-hier/logs/gf180/synth_top/voice_ship_hier:$syn" \
    --source "voice-ship-hier-23287058=23287058:$run/arms" --variant voice-ship-hier-23287058=voice_ship_hier
python3 pnr/orfs/voice_only_fit.py report "$run/fit/voice-legacy-23287058"   # 0, FITS AT PLACEMENT
python3 pnr/orfs/voice_only_fit.py report "$run/fit/voice-ship-23287058"     # 1, DOES NOT FIT
```

The structure checks, inside the image with its Yosys, on each arm's checkpoint and on
the sources (`hierarchy.txt` records all ten):

```sh
R=$run/work-voice-ship-fp/results/gf180/synth_top/voice_ship
docker run --rm --platform linux/amd64 -v "$PWD:$PWD" -v "$run:$run" -w "$PWD" $IMG \
    bash -lc 'source /OpenROAD-flow-scripts/env.sh; python3 pnr/orfs/voice_only_fit.py hierarchy --no-drums --rtlil '"$R"'/1_1_yosys_canonicalize.rtlil'
```

The voice alone through the pins, from a clean checkout at `23287058`:

```sh
python3 rtl-sketch/verify_synth_top.py --m5a-smoke --filter2x --voice-only
python3 rtl-sketch/verify_synth_top.py --m5a-smoke --filter2x --voice-only --inject DRUM_READY_STALL --expect-fail
python3 rtl-sketch/verify_synth_top.py --m5a-smoke --filter2x --voice-only --inject VOICE_SILENT --expect-fail
python3 rtl-sketch/verify_synth_top.py --voice-only --expect-fail   # later commits: --inject DRUMS_ABSENT --expect-fail
python3 rtl-sketch/verify_synth_top.py --m5a-smoke --filter2x        # the joined default
```

To check the published verdicts, from the evidence checkout:

```sh
python3 pnr/orfs/voice_only_fit.py report pnr/orfs/evidence/voice_only/voice-legacy-23287058   # exit 0
python3 pnr/orfs/voice_only_fit.py report pnr/orfs/evidence/voice_only/voice-ship-23287058     # exit 1
```

## 6. What this does not establish

- **No routing, no timing closure, no DRC, no slot commitment.** The legacy voice's
  placement at 0.78 asked density is not a routability claim.
- **The pin bench simulates the RTL, not the synthesised netlist.** Rule 3 of
  `docs/verification-rules.md`: the cell counts say nothing about function, and the
  bench says nothing about the netlist ORFS built. The two are tied together by source
  revision, defines, the file list and `--check` on the generated top.
- **"Does not fit" is a statement about this flow and this voice.** A 9-track library,
  allowing `*_1` cells, a different ABC script, or a smaller 2× voice would give a
  different number; the hierarchical run is 11 % larger, not smaller. None of those is
  the flow the archive was made with, so none was run for a verdict. What would have to
  change for the 2× voice to fit — half its area — is a design question, not a flow one.
- **One host, one run per arm.** The control was run once; the previous attempt's
  control failure is the reason it is kept beside the passing one.
