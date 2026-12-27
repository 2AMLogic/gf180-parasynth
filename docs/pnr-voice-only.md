# Voice-only quarter-slot placement

**Verdict for #1049 (2026-12-27, `afe54f98`): the voice that ships does not fit the
quarter slot; the legacy single-rate voice does.** Which voice is meant decides the
answer, and the two differ by a factor of 2.9 in standard-cell area:

| `WITH_DRUMS = 0`, synthesised with | standard cells | std-cell area | of the 1,673,401 µm² core | outcome on the quarter slot |
|---|---:|---:|---:|---|
| the Arty image's defines (`VOICE_OSC_2X`, `VOICE_FILTER_2X`) | **91,386** | **3,321,371 µm²** | **198.5 %** | **does not fit**: the cells alone are 1.92× the whole 1,731,850 µm² die |
| no defines (voice_dp's legacy oscillator and filter) | 37,187 | 1,132,962 µm² | 67.7 % | fits at placement: legal detailed placement at PLACE_DENSITY 0.78 (section 3) |

The second row is the configuration every earlier measurement of this question used,
including the 67.06 % a previous Builder posted for `209e661e`. The first row is the
configuration `make verify` drives through the pins (`--m5a-smoke --filter2x`) and
`fpga/build_selected.py` builds the Arty image with. **#1051's re-scope has to start
from 3.32 mm² of standard cells, or from a decision to drop the 2× chain.** The
evidence is in `pnr/orfs/evidence/voice_only/`, re-derived by
`pnr/orfs/voice_only_fit.py report` (section 5).

Nothing here is a routing result, a timing sign-off or a slot commitment (out of
scope in #1049). The fit row is a *placement* result: every cell inside the fixed
core, no overlap, `check_placement` clean.

## Wrong, then right, in producing this page

Five things here were wrong before they were right. Each was caught by a control,
not by reading:

1. **A selector that can be blind to the drums.** `select -assert-none t:*drum_regs
   t:*drum_kit`, the absence check the previous revision of this page specified,
   sees a parameterised instance only when yosys writes its derived name in the
   hashed form, `$paramod$<hash>\drum_kit`. Written in the value form,
   `$paramod\drum_kit\STOPS=…` — which is what the fixture's drum modules get
   under plain `read_verilog` on yosys 0.67 — the assertion is **satisfied by the
   joined design**: measured on the fixture, exit 0 (`evidence/voice_only/hierarchy.txt`
   §E). The real drum modules got the hashed form under every yosys and read mode
   tried here (§D, §E: exit 1), so the earlier control was right by luck of naming;
   which form a module gets was not measured. The trailing `*` in
   `voice_only_fit.py`'s selectors matches both forms; the fixture test pins it.
2. **A completion test satisfied by the command echo.** The first `hierarchy` read
   "did yosys finish" as `marker in output`. Yosys prints the whole command line
   before running it, so a script that died on its first assertion looked finished
   and a design with no I²S passed. Caught by the missing-`i2s_tx` control.
3. **An error-line guard that no real error line could trip.** `report` looked for
   the literal `[ERROR]`; OpenROAD writes `[ERROR DPL-0034] …`, the bracket closing
   after the code. Caught by the injected-line control the day it was written; the
   committed control now injects both that line and a yosys-style `ERROR:`.
4. **A tool version quoted from the wrong image.** The first draft of §1 gave the
   OpenROAD of `openroad/orfs:latest` (26Q3-1510), not of the pinned image the runs
   used (26Q3-1260). Each `run.json` carries the versions read from inside the
   image, and the page quotes those.
5. **The 67 % itself, three times.** Two earlier Builders and this page's previous
   revision treated the config-default voice as "the voice".
   `pnr/orfs/synth_top/config.mk` synthesises the legacy one unless `VERILOG_DEFINES`
   is passed; its header now says so.

A sixth did not reach the record: a backgrounded `cd … && cmd &` ran the joined-top
bench from the primary checkout with the system Python and died on `import numpy`,
writing nothing. The bench runs go through `tools/run_all.py` now.

## 1. What was run

One host (`loom-crew-11`, x86-64, Docker), one image, one flow, five ORFS runs on
the same tree, plus two hierarchical-synthesis runs for the per-block split of
section 4. The pinned build box has no route from this host (no `.env`, no SSH
alias); the operator ruling of 2026-12-21 names an ORFS-capable host as acceptable.

| | |
|---|---|
| source | `afe54f98` on `feature/issue-1049` (RTL `6deb0bf1`), tree clean; every input file's sha256 is in each `run.json` |
| image | `openroad/orfs:26Q3-296-gda37dce1c@sha256:ebc8142da6d65d1a1e9a528aa2cedcde356243465dd859af8d3ade51075f8cb2` — the image the archived evidence was made with |
| tools | Yosys `0.68+post`, OpenROAD `26Q3-1260-g06a5a02279` (both read from inside the image, in every `run.json`) |
| flow | `pnr/orfs/run-orfs.sh synth_top …`, `pnr/orfs/synth_top/config.mk`: `gf180`, `TRACK_OPTION=7t`, `CORNER=TC` (tt_025C_5v00), 81.38 ns SDC, stock `DONT_USE_CELLS = *_1`, `ABC_AREA=1`, `SYNTH_MEMORY_MAX_BITS=65536` |
| die, core | **inputs**, set on every command line: die `0 0 1314.88 1317.12` = 1,731,850 µm², core `10.64 11.76 1304.24 1305.36` = 1,673,401 µm² (`docs/pnr-synth-top.md` §2). `CORE_UTILIZATION` is not set anywhere. |
| selection | `VERILOG_TOP_PARAMS='WITH_DRUMS 0'` for the voice alone; the default (1) for the joined chip |

### The control: the archived synthesis, replayed (acceptance criterion 1)

`git archive 2c7e3b53 -- rtl-sketch spec/reference/tables pnr/orfs/synth_top pnr/orfs/gf180_7t`
(the `rtl-sketch/` and `spec/reference/tables/` trees are the same objects as at
`d1e5068`: `73b9f9dc` and `18bd9967`), the current launcher, the image above, the
archived `config.mk` with the quarter-slot rectangles on the command line:

```
[control]  59,289 standard cells, 1,979,380 µm², 63,319 nets, 9 IOs   — archived: 59,289 / 1,979,380 / 63,319 / 9
voice_only_fit.py control  →  control PASSED
```

`pnr/orfs/evidence/voice_only/control-replay-d1e5068/`. The instrument reproduces
the archive at its published precision before any voice number below is quoted.

### The comparison: both selections from one revision (criterion 2)

| run (`FLOW_VARIANT`) | defines | top | cells | std-cell area | nets | of which sequential |
|---|---|---|---:|---:|---:|---:|
| `joined_legacy` | none | `WITH_DRUMS=1` | 86,224 | 2,858,175 µm² | 91,003 | 836,213 µm² (29.3 %), 12,288 flops |
| `joined_ship` | 2× saw + 2× filter | `WITH_DRUMS=1` | 141,816 | 5,036,717 µm² | 168,378 | 1,032,405 µm² (20.5 %), 15,171 flops |
| `voice_legacy` | none | `WITH_DRUMS=0` | 37,187 | 1,132,962 µm² | 40,003 | 242,671 µm² (21.4 %), 3,566 flops |
| `voice_ship` | 2× saw + 2× filter | `WITH_DRUMS=0` | **91,386** | **3,321,371 µm²** | 116,642 | 438,862 µm² (13.2 %), 6,449 flops |

The joined chip at this revision is 45 % larger than at `d1e5068` (86,224 against
59,289 cells) with the same defines, and 2.4× with the shipping ones. Both are far
outside one quarter slot and were not floorplanned.

**Structure, read from the cells ORFS actually synthesised.** For each run, on the
run's own `1_1_yosys_canonicalize.rtlil` with the image's Yosys:

| checkpoint | asked | result |
|---|---|---|
| `joined_legacy`, `joined_ship` | `--drums` (the negative control) | the absence assertion rejected exactly `synth_top/g_drums.u_drums`, `synth_top/g_drums.u_dregs`; voice_dp, ladder_dp_n, spi_ctl, i2s_tx each present once |
| `voice_legacy`, `voice_ship` | `--no-drums` | no drum_regs or drum_kit cell; voice_dp, ladder_dp_n, spi_ctl, i2s_tx each present once |

The `voice_ship` checkpoint also carries all six 2× modules (`osc_2x_saw_bank`,
`osc_2x_saw_path`, `polyblep_saw_pair`, `osc_substep_pair`, `decimate_2x_tm_sym`,
`rate_conv_2x`), which binds the 91,386 to the shipping voice and not to the legacy
one. Transcripts: `evidence/voice_only/hierarchy.txt`.

## 2. Through the pins: the voice alone plays, and the bench knows when it does not

These runs were made on the branch revision that carries the change (section 6).
There, `rtl-sketch/verify_synth_top.py --voice-only` builds `synth_top` with
`WITH_DRUMS = 0` by the same named-parameter override ORFS uses, keeps its outputs
in `*_voice_only.txt`, and refuses a run whose bench report does not name the
selection it asked for. Stimulus: the M5A smoke phrase over the SPI pins, decoded
from BCLK/LRCLK/SDATA, compared sample for sample with the model.

| run | result |
|---|---|
| `--m5a-smoke --filter2x --voice-only --inject DRUM_READY_STALL --expect-fail` | **CAUGHT for its reason**: `FAIL -- the frame budget was not met: a datapath was busy at 4837 tick(s), overrun 1, 4838 frame(s) with no sample` |
| `… --voice-only --inject VOICE_SILENT --expect-fail` | **CAUGHT for its reason**: `FAIL -- of 4837 decoded I2S periods: 4541 differ from the model`; first at period 296, model −22, wire 0 |
| `… --voice-only --expect-fail` (the default, drum-bearing stimulus) | **CAUGHT for its reason**: 2,245 of 2,851 periods differ; first at 336, model 1668, wire 772 |
| `… --m5a-smoke --filter2x --voice-only` | **PASS**: 61 writes, 4,837 periods, every one identical to the model; sample strobed in every frame, worst cycle 171 of 256; busy at 0 ticks; overrun 0; overflow 0 |
| `… --m5a-smoke --filter2x` (default selection, the joined chip) | **PASS**, 4,837 periods identical — the default did not move |

Both start-red controls elaborate and run for their full 4,838 frames; neither is
a compile failure counted as a catch. Their `make controls` and `make verify`
entries are part of the deferred change (section 6), so nothing on `main` re-runs them.

## 3. Placement of the voice alone

**`voice_ship` was not placed, and that is the result.** Its floorplan step ends with

```
[INFO IFP-0102] Core area:                      1673400.960 um^2
[INFO IFP-0103] Total instances area:           3321370.528 um^2
[INFO IFP-0104] Effective utilization:                1.985
```

Standard cells cannot overlap, so 3,321,371 µm² of them cannot lie in a
1,673,401 µm² core: that is the physical limiting evidence, the same class the
archived `quarterslot-does-not-fit/` rests on (118.3 %). No placement was attempted
because there is none to find. `evidence/voice_only/voice_ship-afe54f98/`.

**`voice_legacy` was placed in the fixed rectangle.** Synthesis, floorplan,
global placement, resize and detailed placement all completed on the quarter-slot
die; `pnr/orfs/voice_only_fit.py report` re-derives the following from the stage
files and refuses anything but the fixed rectangles:

| stage | instances | area | of the 1,673,401 µm² core | setup WNS @tt |
|---|---:|---:|---:|---:|
| synth | 37,187 | 1,132,962 µm² | | |
| floorplan (die `0 0 1314.88 1317.12`, core `10.64 11.76 1304.24 1305.36`; 1,992 tapcells, 660 endcaps inserted) | 37,187 | 1,132,962 µm² | 67.70 % | +52.40 ns |
| **place** (density asked 0.78, ended 0.7838 after the routability loop) | **38,283** | **1,120,280 µm²** | **66.95 %** | **+46.93 ns** |

- remaining core area **553,121 µm²** (33.05 % of the core)
- `detailed_placement`: negotiation legalizer, 38,283 height-1-row cells;
  `check_placement`'s final counts: 0 cells in wrong regions, 0 row-alignment
  problems, 0 site-alignment problems, 0 overlaps; `detailedplace__design__violations = 0`;
  no `[ERROR]` line in any stage log; every stage metrics file records 0 flow errors
- the count and the area move between the floorplan metrics (37,187 cells,
  1,132,962 µm²) and the global-placement metrics (38,283, 1,120,280 µm²); the
  resizer and the detailed placement then leave both unchanged. At detailed
  placement OpenROAD reports 1,108,633 µm² movable and 11,643 µm² fixed inside the
  core, and lists 35,631 single-height cells and 2,663 fixed cells (the 1,992
  tapcells, the 660 endcaps and the I/O buffers)

`evidence/voice_only/voice-legacy-afe54f98/` (`1_synth.json`,
`2_1_floorplan.{json,log}`, `3_3_place_gp.{json,log}`, `3_4_place_resized.{json,log}`,
`3_5_place_dp.{json,log}`, `2_3_floorplan_tapcell.log`, `run.json`).

The placement density (0.78, a global-placement target) and the achieved
utilisation (66.95 %, placed area over core) are different quantities and are
recorded apart.

## 4. Where the shipping voice's area is

A per-block split needs the hierarchy kept, so these two runs synthesise
hierarchically (`SYNTH_HIERARCHICAL=1`, `FLOW_VARIANT=voice_legacy_hier` and
`voice_ship_hier`). They are **not** the fit numbers — keeping module boundaries
disables cross-boundary optimisation and adds 2 % (legacy) to 11 % (shipping)
against the flat runs of section 1 — and are compared only with each other.

| block, µm² (cells incl. submodules) | legacy voice | shipping voice |
|---|---:|---:|
| `synth_top`, whole | 1,159,996 (37,718) | 3,676,416 (105,644) |
| `voice_dp`, incl. submodules | 1,089,414 | 3,608,233 (103,800) |
| `voice_dp`'s own logic (mixer, envelopes, ROMs, VCA, master mix) | 870,105 | 898,921 (29,941) |
| `ladder_dp_n` | 195,531 | 193,691 |
| `osc_2x_saw_bank` — 3 × `osc_2x_saw_path` | — | 1,225,257 (39,231) |
| … each path: `polyblep_saw_pair` 208,990 + `osc_substep_pair` 198,747 (of which `decimate_2x_tm_sym` 192,256) | | |
| `rate_conv_2x` | — | 1,266,119 (27,838) |
| `spi_ctl` | 55,337 | 52,937 |
| `recip_div` | 23,778 | 24,244 |
| `i2s_tx` | 9,490 | 9,490 |

`evidence/voice_only/*-hier-*/synth_stat.txt`.

What the table measures: the 2× saw bank and the 2× rate converter are 69 % of the
shipping voice's hierarchical area, and the ladder itself is 5 %. The step from
the legacy voice is almost entirely combinational: sequential area rises by
0.20 mm² and combinational area by 1.99 mm² (flat numbers, section 1). *Why* the
rate converter costs 1.27 mm² was not measured here; no mechanism is claimed.

## 5. Reproducing it, and re-deriving the verdict

From the repository root checked out at `afe54f98` (step 4 needs `31d01fc0`; `main`
does not carry the parameter, section 6), with the image above pulled.
`run-orfs.sh` reads `rtl-sketch/` and `pnr/orfs/synth_top/config.mk` from the
checkout it is invoked from, so the tree must be clean and at that revision; each
evidence `run.json` records the exact command, the image digest, the tool versions
and the sha256 of every input file.

```sh
# 1. the control (the archived tree, the archived config, the current launcher)
git diff --exit-code d1e5068 2c7e3b53 -- rtl-sketch spec/reference/tables
run=$(mktemp -d)
git archive -o "$run/control.tar" 2c7e3b53 -- rtl-sketch spec/reference/tables \
    pnr/orfs/synth_top pnr/orfs/gf180_7t
tar -xf "$run/control.tar" -C "$run"
cp pnr/orfs/run-orfs.sh "$run/pnr/orfs/"
ORFS_WORK="$run/control-work" "$run/pnr/orfs/run-orfs.sh" synth_top \
    FLOW_VARIANT=archived "DIE_AREA=0 0 1314.88 1317.12" "CORE_AREA=10.64 11.76 1304.24 1305.36" synth
python3 pnr/orfs/voice_only_fit.py control \
    pnr/orfs/evidence/synth_top/quarterslot-does-not-fit/1_synth.json \
    "$run/control-work/logs/gf180/synth_top/archived/1_synth.json"

# 2. both selections at one revision (the two joined arms are synthesis only)
die="DIE_AREA=0 0 1314.88 1317.12"; core="CORE_AREA=10.64 11.76 1304.24 1305.36"
ship="VERILOG_DEFINES=-DVOICE_OSC_2X -DVOICE_FILTER_2X"
pnr/orfs/run-orfs.sh synth_top FLOW_VARIANT=joined_legacy "$die" "$core" synth
pnr/orfs/run-orfs.sh synth_top FLOW_VARIANT=joined_ship "$ship" "$die" "$core" synth
pnr/orfs/run-orfs.sh synth_top FLOW_VARIANT=voice_legacy "VERILOG_TOP_PARAMS=WITH_DRUMS 0" "$die" "$core" synth floorplan
pnr/orfs/run-orfs.sh synth_top FLOW_VARIANT=voice_legacy "VERILOG_TOP_PARAMS=WITH_DRUMS 0" PLACE_DENSITY=0.78 "$die" "$core" place
pnr/orfs/run-orfs.sh synth_top FLOW_VARIANT=voice_ship "$ship" "VERILOG_TOP_PARAMS=WITH_DRUMS 0" "$die" "$core" synth floorplan
# per-block split of section 4 (not fit numbers)
pnr/orfs/run-orfs.sh synth_top FLOW_VARIANT=voice_legacy_hier SYNTH_HIERARCHICAL=1 "VERILOG_TOP_PARAMS=WITH_DRUMS 0" "$die" "$core" synth
pnr/orfs/run-orfs.sh synth_top FLOW_VARIANT=voice_ship_hier SYNTH_HIERARCHICAL=1 "$ship" "VERILOG_TOP_PARAMS=WITH_DRUMS 0" "$die" "$core" synth

# 3. structure, from the cells ORFS synthesised (inside the image: its Yosys)
R=pnr/orfs/work/results/gf180/synth_top
docker run --rm --platform linux/amd64 -v "$PWD:$PWD" -w "$PWD" openroad/orfs:26Q3-296-gda37dce1c@sha256:ebc8142da6d65d1a1e9a528aa2cedcde356243465dd859af8d3ade51075f8cb2 \
    bash -lc 'source /OpenROAD-flow-scripts/env.sh; python3 pnr/orfs/voice_only_fit.py hierarchy --drums --rtlil '"$R"'/joined_ship/1_1_yosys_canonicalize.rtlil'
docker run --rm --platform linux/amd64 -v "$PWD:$PWD" -w "$PWD" openroad/orfs:26Q3-296-gda37dce1c@sha256:ebc8142da6d65d1a1e9a528aa2cedcde356243465dd859af8d3ade51075f8cb2 \
    bash -lc 'source /OpenROAD-flow-scripts/env.sh; python3 pnr/orfs/voice_only_fit.py hierarchy --no-drums --rtlil '"$R"'/voice_ship/1_1_yosys_canonicalize.rtlil'
# and from the sources, for both selections (any Yosys)
cd rtl-sketch
python3 ../pnr/orfs/voice_only_fit.py hierarchy --drums --top synth_top *.v
python3 ../pnr/orfs/voice_only_fit.py hierarchy --no-drums --top synth_top --chparam WITH_DRUMS=0 *.v
cd ..

# 4. the voice alone through the pins, at 31d01fc0: one clean run, three controls
python3 rtl-sketch/verify_synth_top.py --m5a-smoke --filter2x --voice-only
python3 rtl-sketch/verify_synth_top.py --m5a-smoke --filter2x --voice-only --inject DRUM_READY_STALL --expect-fail
python3 rtl-sketch/verify_synth_top.py --m5a-smoke --filter2x --voice-only --inject VOICE_SILENT --expect-fail
python3 rtl-sketch/verify_synth_top.py --voice-only --expect-fail

# 5. the verdict, re-derived from the committed stage files
python3 pnr/orfs/voice_only_fit.py report pnr/orfs/evidence/voice_only/voice-legacy-afe54f98
python3 pnr/orfs/collect_voice_only.py --help      # how the evidence directory was assembled
```

Step 3's source form reads `rtl-sketch/*.v`, which includes testbenches; the
hierarchy check only looks at the cells under `synth_top`, so they are ignored.

## 6. The RTL change these runs used is not on `main` yet

The runs above need `synth_top`'s `WITH_DRUMS` parameter, and section 2 also needs
the bench's `--voice-only` option. Neither lands with this page. `synth_top.v` is a
compiled source of the Arty image and the FPGA publication path binds its evidence
to the exact bytes it compiled, so changing it needs a release re-bind first: a
re-run of `fpga/verify_uart_bridge.py` (`--scenario phrase` and `--start-red`) as a
new record directory, and a release record, which names an image and so needs a
Vivado build on the box.

The change is kept in this branch's history at `31d01fc0`: `rtl-sketch/synth_top.v`,
`rtl-sketch/tb_top_bx.v`, `rtl-sketch/verify_synth_top.py` and the `Makefile`
entries for the clean run and the three controls. Because `main` then holds those
commits followed by their removal, merging that revision again will not restore
them; take the files from it explicitly (or cherry-pick) and re-bind in the same PR.

## 7. What this does not establish


- **No routing, no timing closure, no DRC, no slot commitment.** Placement at 0.78
  density is not a routability claim; the joined chip's routed runs in
  `docs/pnr-synth-top.md` are the only route evidence here.
- **The pin bench simulates the RTL, not the synthesised netlist.** Rule 3 of
  `docs/verification-rules.md`: the cell counts say nothing about function, and
  the bench says nothing about the netlist ORFS built. The two are tied together
  only by source revision, defines and the parameter.
- **The shipping-voice row is synthesis and floorplan only.** A different
  synthesis strategy (different ABC script, hierarchical synthesis, a 9-track
  library, allowing `*_1` cells) would give a different number. None of those is
  the flow the archive was made with, so none was run.
- **One host, one run per arm.** The control passed on this host; the runs are not
  repeated elsewhere.
