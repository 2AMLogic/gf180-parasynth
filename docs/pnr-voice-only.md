# Voice-only quarter-slot placement

**The archived synthesis control FAILED.** The committed replay used the joined
design from the measurement worktree. Its standard-cell count, area, net count
and I/O count all disagree with the archive. The voice stage files at
`afe54f98` are uncontrolled. #1051 still needs a qualified fit decision.

| Voice-only run | Quarter-slot verdict for #1049 |
|---|---|
| `voice-legacy-afe54f98` | **REFUSED** |
| `voice-ship-afe54f98` | **REFUSED** |

The legacy voice reached detailed placement. The voice with the Arty image's
`VOICE_OSC_2X` and `VOICE_FILTER_2X` defines reached floorplan. The logs and
the pin-bench results remain available below. A fit or sizing decision for
either configuration requires a successful replay of the archived synthesis.

## Wrong, then right, in producing this page

Five errors were corrected during the original measurement. Review found a sixth
by running the control against the committed files.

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
6. **The archived replay was reported as passing.** The collector paired hashes
   from the staged archive with logs from a worktree run using the same flow
   variant. Both the collector and the report now check the source paths in
   the run. The report also compares the actual metrics before releasing a
   placement result. The verdict is withdrawn pending a genuine replay.

An earlier pin-bench launch also used the system Python and stopped at
`import numpy` before writing any data. The bench runs used `tools/run_all.py`.

## 1. What was run

One host (`loom-crew-11`, x86-64, Docker), one image, one flow, four flat comparison runs at
`afe54f98` and two hierarchical runs for section 4. The attempted archive
replay is a separate, failed control. The pinned build box has no route from this host (no `.env`, no SSH
alias); the operator ruling of 2026-12-21 names an ORFS-capable host as acceptable.

| | |
|---|---|
| source | `afe54f98` on `feature/issue-1049` (RTL `6deb0bf1`), tree clean; each comparison arm lists RTL and configuration hashes in `run.json` |
| image | `openroad/orfs:26Q3-296-gda37dce1c@sha256:ebc8142da6d65d1a1e9a528aa2cedcde356243465dd859af8d3ade51075f8cb2` — the image the archived evidence was made with |
| tools | Yosys `0.68+post`, OpenROAD `26Q3-1260-g06a5a02279` (both read from inside the image, in every `run.json`) |
| flow | `pnr/orfs/run-orfs.sh synth_top …`, `pnr/orfs/synth_top/config.mk`: `gf180`, `TRACK_OPTION=7t`, `CORNER=TC` (tt_025C_5v00), 81.38 ns SDC, stock `DONT_USE_CELLS = *_1`, `ABC_AREA=1`, `SYNTH_MEMORY_MAX_BITS=65536` |
| die, core | **inputs**, set on every command line: die `0 0 1314.88 1317.12` = 1,731,850 µm², core `10.64 11.76 1304.24 1305.36` = 1,673,401 µm² (`docs/pnr-synth-top.md` §2). `CORE_UTILIZATION` is not set anywhere. |
| selection | `VERILOG_TOP_PARAMS='WITH_DRUMS 0'` for the voice alone; the default (1) for the joined chip |

### Archived synthesis control (acceptance criterion 1)

| Synthesis metric | Joined archive at `d1e5068` | Committed replay |
|---|---:|---:|
| Standard cells | 59,289 | 86,224 |
| Standard-cell area (µm², JSON precision) | 1,979,380 | 2,858,170 |
| Nets | 63,319 | 91,003 |
| I/Os | 9 | 11 |

The replay command invoked `pnr/orfs/run-orfs.sh` in the worktree.
Its Yosys log read the tech maps from that worktree and the clock period from
`control-work2`. Its synthesis metrics are byte-identical to the joined legacy
arm. The archived input hashes in the original receipt described the separate
staging directory. The ORFS process exited 0. The archive comparison exits 1.

```sh
python3 pnr/orfs/voice_only_fit.py control \
    pnr/orfs/evidence/synth_top/quarterslot-does-not-fit/1_synth.json \
    pnr/orfs/evidence/voice_only/control-replay-d1e5068/1_synth.json
```

No successful replay accompanies these files. Section 5 gives the command to
run on an ORFS host using the staged launcher and a fresh work directory.
[Archive metrics](../pnr/orfs/evidence/synth_top/quarterslot-does-not-fit/1_synth.json) · [Replay log](../pnr/orfs/evidence/voice_only/control-replay-d1e5068/1_2_yosys.log)

### Comparison inputs (criterion 2)

The `joined_legacy` and `voice_legacy` arms use the single-rate voice.
The `joined_ship` and `voice_ship` arms enable the 2× saw and filter paths
selected by the Arty build. Both pairs use the same revision and differ within
the pair by the drum selection. Their raw synthesis metrics are retained in
the [evidence index](../pnr/orfs/evidence/voice_only/README.md).

**Structure, read from the cells ORFS actually synthesised.** For each run, on the
run's own `1_1_yosys_canonicalize.rtlil` with the image's Yosys:

| checkpoint | asked | result |
|---|---|---|
| `joined_legacy`, `joined_ship` | `--drums` (the negative control) | the absence assertion rejected exactly `synth_top/g_drums.u_drums`, `synth_top/g_drums.u_dregs`; voice_dp, ladder_dp_n, spi_ctl, i2s_tx each present once |
| `voice_legacy`, `voice_ship` | `--no-drums` | no drum_regs or drum_kit cell; voice_dp, ladder_dp_n, spi_ctl, i2s_tx each present once |

The `voice_ship` checkpoint also carries all six 2× modules (`osc_2x_saw_bank`,
`osc_2x_saw_path`, `polyblep_saw_pair`, `osc_substep_pair`, `decimate_2x_tm_sym`,
`rate_conv_2x`), which identifies the voice selected in that checkpoint. Transcripts: `evidence/voice_only/hierarchy.txt`.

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

## 3. Retained placement evidence (uncontrolled)

The legacy arm has a detailed-placement log with zero final violations.
Its synthesis count and area come from `1_synth.json`. Achieved placement
utilisation uses the **post-resize standard-cell area** in `3_5_place_dp.json`
divided by the fixed core area. The requested placer density of 0.78 is a
separate input. The shipping arm stops at floorplan and has no detailed-placement
record. Both arms currently return `REFUSED` from `voice_only_fit.py report`.
[Legacy placement metrics](../pnr/orfs/evidence/voice_only/voice-legacy-afe54f98/3_5_place_dp.json) · [Shipping floorplan metrics](../pnr/orfs/evidence/voice_only/voice-ship-afe54f98/2_1_floorplan.json)

## 4. Retained per-block evidence (uncontrolled)

The `voice_legacy_hier` and `voice_ship_hier` runs used
`SYNTH_HIERARCHICAL=1`. Their statistics preserve module boundaries and have
different optimisation opportunities from the flat runs. Block sizing also
awaits a passing archive control.
[Legacy synthesis statistics](../pnr/orfs/evidence/voice_only/voice-legacy-hier-afe54f98/synth_stat.txt) · [Shipping synthesis statistics](../pnr/orfs/evidence/voice_only/voice-ship-hier-afe54f98/synth_stat.txt)

## 5. Reproducing the control and comparison

Run the archive control from the checkout containing this document. The
launcher resolves the design directory relative to its own path. Copy it into
the staged archive and execute that copy. A fresh work directory keeps the
result separate from every comparison arm, including retries with the same
`FLOW_VARIANT`.

```sh
set -e
git diff --exit-code d1e5068 2c7e3b53 -- rtl-sketch spec/reference/tables
run=$(mktemp -d)
mkdir "$run/staged"
git archive -o "$run/control.tar" 2c7e3b53 -- rtl-sketch spec/reference/tables \
    pnr/orfs/synth_top pnr/orfs/gf180_7t
tar -xf "$run/control.tar" -C "$run/staged"
cp pnr/orfs/run-orfs.sh "$run/staged/pnr/orfs/"
python3 tools/run_all.py --json "$run/replay.json" \
    "env ORFS_IMAGE=openroad/orfs:26Q3-296-gda37dce1c@sha256:ebc8142da6d65d1a1e9a528aa2cedcde356243465dd859af8d3ade51075f8cb2 ORFS_WORK='$run/control-work' '$run/staged/pnr/orfs/run-orfs.sh' synth_top FLOW_VARIANT=archived 'DIE_AREA=0 0 1314.88 1317.12' 'CORE_AREA=10.64 11.76 1304.24 1305.36' synth"
logs="$run/control-work/logs/gf180/synth_top/archived"
python3 pnr/orfs/voice_only_fit.py control \
    pnr/orfs/evidence/synth_top/quarterslot-does-not-fit/1_synth.json "$logs/1_synth.json"
python3 pnr/orfs/collect_voice_only.py --out "$run/collection" --batch "$run/replay.json" \
    --run "control-replay-d1e5068=$logs:1_synth.json,1_synth.log,1_2_yosys.log" \
    --source "control-replay-d1e5068=2c7e3b53:$run/staged" --variant control-replay-d1e5068=archived
```

Keep the collected metrics, log and receipt together when replacing the failed
replay. The check compares the bundled metrics again before publishing fit.

The collector and the report need `ORFS_IMAGE` pinned on the recorded command,
because `run-orfs.sh` honors an inherited one. The voice receipts committed here
predate the pin, so a passing replay alone would not release their placement.
Those arms have to be run and collected again. Continue in the same shell to do
that: one staged source, one invocation per arm, and a work directory no other
command uses. The report reads the control beside each arm, so all three are
collected together.

```sh
mkdir "$run/arms"
git archive -o "$run/arms.tar" 31d01fc0 -- rtl-sketch spec/reference/tables \
    pnr/orfs/synth_top pnr/orfs/gf180_7t
tar -xf "$run/arms.tar" -C "$run/arms"
cp pnr/orfs/run-orfs.sh "$run/arms/pnr/orfs/"
arm() {  # NAME VARIANT [extra make words, quoted for the recorded command]
    echo "env ORFS_IMAGE=openroad/orfs:26Q3-296-gda37dce1c@sha256:ebc8142da6d65d1a1e9a528aa2cedcde356243465dd859af8d3ade51075f8cb2 ORFS_WORK='$run/work-$1' '$run/arms/pnr/orfs/run-orfs.sh' synth_top FLOW_VARIANT=$2 'VERILOG_TOP_PARAMS=WITH_DRUMS 0' PLACE_DENSITY=0.78 'DIE_AREA=0 0 1314.88 1317.12' 'CORE_AREA=10.64 11.76 1304.24 1305.36' $3 synth floorplan place"
}
python3 tools/run_all.py --serial --json "$run/arms.json" \
    "$(arm legacy voice_legacy)" \
    "$(arm ship voice_ship "'VERILOG_DEFINES=-DVOICE_OSC_2X -DVOICE_FILTER_2X'")"
files=1_synth.json,1_2_yosys.log,2_1_floorplan.json,2_1_floorplan.log,2_3_floorplan_tapcell.log,3_3_place_gp.log,3_5_place_dp.json,3_5_place_dp.log
python3 pnr/orfs/collect_voice_only.py --out "$run/fit" \
    --batch "$run/replay.json" --batch "$run/arms.json" \
    --run "control-replay-d1e5068=$logs:1_synth.json,1_synth.log,1_2_yosys.log" \
    --source "control-replay-d1e5068=2c7e3b53:$run/staged" --variant control-replay-d1e5068=archived \
    --run "voice-legacy-31d01fc0=$run/work-legacy/logs/gf180/synth_top/voice_legacy:$files" \
    --source "voice-legacy-31d01fc0=31d01fc0:$run/arms" --variant voice-legacy-31d01fc0=voice_legacy \
    --run "voice-ship-31d01fc0=$run/work-ship/logs/gf180/synth_top/voice_ship:$files" \
    --source "voice-ship-31d01fc0=31d01fc0:$run/arms" --variant voice-ship-31d01fc0=voice_ship
```

The collector refuses when more than one batch record could have written a log
directory, whatever image or exit status each had. After a retry, use a new work
directory. The report takes an arm only if its name matches its command:
`voice-legacy-*` needs `WITH_DRUMS 0` and no defines, and `voice-ship-*` needs
`WITH_DRUMS 0` and both 2× defines. It also reads only stage files listed in the
arm's own receipt, and refuses a placement whose area, utilisation or
`check_placement` counts contradict each other.

The historical comparison and pin bench use the `WITH_DRUMS` RTL. Revision
`31d01fc0` contains the bench and tools. Check the synthesis inputs against
the measured revision, then run the following from a separate checkout.

```sh
git diff --exit-code afe54f98 31d01fc0 -- rtl-sketch spec/reference/tables \
    pnr/orfs/run-orfs.sh pnr/orfs/synth_top pnr/orfs/gf180_7t
git worktree add --detach "$run/comparison" 31d01fc0
cd "$run/comparison"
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
# The corresponding source lists and selectors are recorded in hierarchy.txt.

# 4. the voice alone through the pins, at 31d01fc0: one clean run, three controls
python3 rtl-sketch/verify_synth_top.py --m5a-smoke --filter2x --voice-only
python3 rtl-sketch/verify_synth_top.py --m5a-smoke --filter2x --voice-only --inject DRUM_READY_STALL --expect-fail
python3 rtl-sketch/verify_synth_top.py --m5a-smoke --filter2x --voice-only --inject VOICE_SILENT --expect-fail
python3 rtl-sketch/verify_synth_top.py --voice-only --expect-fail

```

To check the published verdict, run each command below from the evidence
checkout. Both currently exit 2. The reporter reads the sibling replay before
it releases a voice area. The P&R tests collected by `make verify` also run
these entry points and check the published control status.

```sh
python3 pnr/orfs/voice_only_fit.py report pnr/orfs/evidence/voice_only/voice-legacy-afe54f98
python3 pnr/orfs/voice_only_fit.py report pnr/orfs/evidence/voice_only/voice-ship-afe54f98
```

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
- **The shipping arm records synthesis and floorplan only.** A different
  synthesis strategy (different ABC script, hierarchical synthesis, a 9-track
  library, allowing `*_1` cells) would give a different number. None of those is
  the flow the archive was made with, so none was run.
- **One host, one run per arm.** No successful archived replay is available for this batch.
