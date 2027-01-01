# The joined chip on a real shuttle half slot — LibreLane, measured

Companion to `docs/pnr-synth-top.md`, which measured the same RTL on ORFS against a
bare die with **no padframe**. This document measures it inside the wafer.space
gf180mcu project template's **half-height (1×0.5) slot**, with the template's own
padring, its five mandatory IP cells, and LibreLane 3 — a different toolchain, so
nothing here is transferred from the ORFS result.

> **Status, 2027-01-01 (#353): this run no longer exists, and its route was never
> harvested.** The run directory lived only on a fleet host, `loom-worker-1`. That host
> was terminated with its root volume on 2026-11-23 (apply record on 2AMLogic/2am#8378),
> and fleet hosts are outside the snapshot policy. No copy was found in this repository
> or on the three crew hosts that were looked at. Two of those looks were bounded
> rather than full disk searches, and the third did not record its extent. AWS was not
> queried for a manual snapshot and the other crew hosts were not inspected. So "lost"
> here means *no known copy*, not *proven destroyed*. The search is recorded on #353.
>
> - **The last committed evidence is step `42-openroad-stamidpnr-3`, before detailed
>   routing** (`pnr/shuttle/evidence/halfslot-metrics.json`). Every generated block on
>   this page is frozen as it stood at that step. Where one says the run "has not
>   completed" or "has not reached" something, read *nothing later was ever recorded*.
> - **There is no router violation count, no post-route antenna check and no post-route
>   timing, and this run can no longer supply them.** A read-only check on 2026-10-15
>   (#353) found the router's final `.def`, `.odb` and `.drc` on the host. It recorded
>   no violation count and did not say whether `state_out.json` existed, and no copy
>   off the host is recorded. So the route's outcome is *unknown*: not a pass, and not
>   a fail.
> - **A post-route answer needs a new route.** That is held by #33, which is paused
>   behind #282, and whether the joined-chip route is still wanted is open question 3 in
>   [`ROADMAP.md`](ROADMAP.md). Do not start one on the strength of this page.

**Read the caveats in §5 before quoting any number from this page.** In particular
this run **skipped every sign-off checker** (KLayout DRC, Magic DRC, Netgen LVS,
the GDS XOR, the density and antenna decks) and ran **no gate-level simulation**.
Where this page says "DRC" it means *the detailed router's own violation count*
and nothing else.

---

## 1. What question this answers

Issue #33 asked whether the joined chip (`synth_top` with the real `drum_kit`)
needed **two** quarter slots or a **structural cut** — dropping the modal bank,
the voice, or the writable configuration. Two quarter slots was already proven
(#36 / PR #40, 60.1 % utilisation, DRC-clean).

A later comment on #33 found the shuttle actually offers a **half slot** whose core
is 5.02 mm², about 1.5× the quarter-slot core the issue had budgeted against, and
computed that the design would sit near **40 % utilisation** there. That figure was
explicitly labelled *arithmetic on their measured core, not a routed result*, and
this repository has withdrawn three area projections, so it stood as a hypothesis.

**This page is what the flow had measured when its last evidence was committed, and
the verdict table says which questions it has not answered.** Every table below was
generated from the run's own metrics by `pnr/shuttle/report_halfslot.py` rather than
typed. None can be regenerated now, because that script needs the run directory.
Generating them mattered because an earlier draft of
this page, written while the run was still in global placement, asserted that measured
utilisation would come in *below* the ORFS route's 60.1 % and read the gap as margin.
It came in **above**. The prose was a prediction wearing the clothes of a result, and
the fix was to compute the comparison rather than to correct it.

**Which of the questions this run has answered is the verdict table's job, not this
paragraph's** — the page was first published while the route was still running, and a
sentence describing that state went stale within the hour. A condition the run did not
reach reads *not measured*, which is a different outcome from failing, and the table
keeps them apart. `pnr/shuttle/evidence/halfslot-verdict.json` was meant to carry the
same verdict as data for `docs/dag.json` node `S2`. It was never committed, so `S2`
reads no evidence file and is blocked by its own declaration.

**And the verdict is split in two on purpose.** "Does the joined chip fit one half
slot" is #33's question; "is this layout clean" is a different question with a much
longer condition list, nearly all of which (§5) this run did not run at all. Folding
them together would let a route that finishes with a handful of router shorts report
as *does not fit*, and send a decision about dies per wafer to a human on the strength
of a routing artefact.

The table below is the older, single-table form. The generator was split in two in
`5ab7958`, after this page was last generated, and the page was not regenerated before
the run was lost. On the committed metrics the generator on `main` gives the same verdicts:
the same two **yes** rows, and *not measured* for the route and for timing. It moves
the router's violation count to a separate "is the layout clean" table, which also
reads *not measured*.

### Verdict

<!-- BEGIN measured:verdict -->

| condition | verdict | measured |
|---|---|---|
| placed inside the template's own die and core | **yes** | `design__instance__utilization` = 73.07 % |
| detailed router reports no violations | *not measured* | the run has not completed a detailed route — no `route__drc_errors` |
| a populated padframe (S2's own condition) | **yes** | `design__instance__count__padcells` = 754 |
| setup closes post-route at every corner against 81.38 ns | *not measured* | no per-corner setup slack was recorded after detailed routing |

**This run does not establish that the joined chip fits one half slot.**

- NOT MEASURED: detailed router reports no violations

- NOT MEASURED: setup closes post-route at every corner against 81.38 ns

**NOT MEASURED is not FAILED**, and neither is evidence that the design is too big: §4.1 shows the cells placed inside the core with room left. Every condition above is a claim about **this run of this flow**. Read which condition is which before re-opening the area question — and in particular do not read an unfinished run as a negative result.

<!-- END measured:verdict -->

## 2. Provenance — what actually ran

| | |
|---|---|
| toolchain | LibreLane **3.1.0.dev2**, container `ghcr.io/librelane/librelane:3.1.0.dev2-x86_64` |
| flow | `Chip` (LibreLane's padring flow), `meta.version: 3` |
| PDK | gf180mcuD, ciel `f6eeac7dad085ffcc829ccfd721f7b4ce39edcf7`, **all libraries** |
| standard cells | `gf180mcu_fd_sc_mcu7t5v0` — 7-track, 5.0 V, same library as `pnr/orfs` |
| pad cells | `gf180mcu_fd_io` |
| clock | 81.38 ns = **12.288 MHz**, the architecture's core clock — same period as `pnr/orfs/synth_top/constraint.sdc` |
| die / core | **fixed inputs**, from the template's own `librelane/slots/slot_1x0p5.yaml`, copied byte for byte and not edited |
| reproduce | `pnr/shuttle/run_librelane.py full` (`--help`, and `check` runs the preconditions without starting a tool). That is a **new** route, which is held by #33 |
| host | **not** a sanctioned one — see §7 |
| committed evidence | `pnr/shuttle/evidence/halfslot-metrics.json` — every metric below with the step that wrote it (`check_route.py metrics`). The run directory itself was gigabytes and gitignored, and no longer exists. |
| flop census | `pnr/shuttle/evidence/flop-census.json` (`check_route.py census`) |

The upstream template drives LibreLane from a Nix shell. There is no Nix on the
hosts this repository runs on, so `run_librelane.py` runs the **same version the
template's `flake.lock` pins** from LibreLane's own container instead. That is a
substitution, and it is the reason the toolchain row above names an image digest.

### 2.1 The die and the core are inputs; utilisation is the measurement

`FP_SIZING: absolute`, and no utilisation target is set anywhere in the config
layering, so utilisation cannot be an input to this flow:

```
DIE_AREA  [0, 0, 3932, 2531]      = 9,952,492 µm²   INPUT
CORE_AREA [442, 442, 3490, 2089]  = 5,020,056 µm²   INPUT
```

`pnr/orfs/synth_top/config.mk` makes the same point at greater length and
`pnr/orfs/area_provenance.py` enforces it. The same trap applies here:
`PL_TARGET_DENSITY_PCT` **is** an input and is not a utilisation measurement — it
is the global placer's spreading target. This run left it unset, so LibreLane used
its own default; nothing on this page is `PL_TARGET_DENSITY_PCT` read back.

## 3. The chip is bigger than the arithmetic assumed

The ~40 % figure was computed against **2,033,110 µm²** of standard cells. That
number describes the `d1e5068`-era RTL at `MODES = 12`. `main` carries revision 10:
`MODES = 16`, and `drum_regs` grew with it.

<!-- BEGIN measured:growth -->

| | `d1e5068` (ORFS, `docs/pnr-synth-top.md`) | this run, `main` | source of the right-hand column |
|---|---:|---:|---|
| `drum_regs` flops declared | 2,276 | **3,520** | `check_route.py census` (yosys on `rtl-sketch/`) |
| sequential-cell area | 564,689 µm² | **781,500 µm²** | `design__instance__area__class:sequential_cell` |

Sequential cells alone grew by 38.4 % between the two runs. That is the design, not the flow.

<!-- END measured:growth -->

`drum_regs`'s bit count is re-derived from the RTL by `pnr/shuttle/check_route.py
census` (yosys, `hierarchy -top synth_top`, `proc`, `memory`) rather than quoted
from a document, because **both documented figures were wrong**:

- #33's own acceptance criterion asks for **2,276** — the `MODES = 12` figure, no
  longer in the RTL.
- `docs/capability-dag.md` says **3,232** for revision 10 — 288 short, one
  `ENVS × 16` bus.

The census is `pnr/shuttle/evidence/flop-census.json` and is regenerated, not
maintained by hand.

## 4. Measured

### 4.1 Area and utilisation

<!-- BEGIN measured:area -->

| quantity | value | metric key |
|---|---:|---|
| die area — **INPUT** | 9,951,890 µm² | `design__die__area` |
| core area — **INPUT** | 5,005,490 µm² | `design__core__area` |
| standard-cell area | 3,533,360 µm² | `design__instance__area__stdcell` |
| **utilisation of the core — MEASURED** | **73.07 %** | `design__instance__utilization` |
| standard-cell instances | 134,618 | `design__instance__count__stdcell` |
| of which sequential | 12,275 | `design__instance__count__class:sequential_cell` |
| tap cells | 32,635 | `design__instance__count__class:tap_cell` |
| standard-cell rows | 419 | `design__rows` |
| power (flow estimate) | 0.0124 | `power__total` |

**73.07 % of a 5.01 mm² core**, against **60.1 %** for the two-quarter-slot ORFS route on a 3.38 mm² core (`docs/pnr-synth-top.md`) — 13.0 points **above** it. The two are not the same measurement: this one is a padframe flow and its `design__instance__area__stdcell` includes the tap cells, end caps, clock tree and timing-repair buffers the flow inserted, which the earlier figure's core logic does not. Read §3 before treating the gap as a change in the design.

- timing-repair buffers: **814,435 µm²**, 23.0 % of the standard-cell area (`design__instance__area__class:timing_repair_buffer`)

- tap cells: **143,281 µm²**, 4.1 % of the standard-cell area (`design__instance__area__class:tap_cell`)

- end caps: **507,779 µm²**, 14.4 % of the standard-cell area (`design__instance__area__class:endcap_cell`)

- clock buffers: **87,615 µm²**, 2.5 % of the standard-cell area (`design__instance__area__class:clock_buffer`)

<!-- END measured:area -->

### 4.2 Timing per corner — and which of these are post-route

<!-- BEGIN measured:timing -->

Clock period 81.38 ns (12.288 MHz). Slack in ns; positive closes.

**The `written by` column is the point of this table.** LibreLane's metrics are cumulative, so a per-corner key that no step has updated since synthesis is still present in the final payload and reads exactly like a fresh measurement. A row whose step is not a post-route one is **not a post-route number** and is marked so; see §5.

| corner | setup WNS | hold WNS | implied min period | written by | post-route? |
|---|---:|---:|---:|---|---|
| `nom_tt_025C_5v00` | +34.061 | +0.724 | 47.32 ns | `42-openroad-stamidpnr-3` | **NO — written before the router ran** |
| **`nom_ss_125C_4v50`** | **-178.517** | +0.782 | 259.90 ns | `12-openroad-staprepnr` | **NO — written before the router ran** |
| `nom_ff_n40C_5v50` | -2.400 | +0.077 | 83.78 ns | `12-openroad-staprepnr` | **NO — written before the router ran** |

**This run has no post-route timing at any corner** — no per-corner setup slack was recorded after detailed routing. The un-suffixed `timing__setup__ws` reads **+34.061 ns** and was written by `42-openroad-stamidpnr-3` — it is the **nominal corner only**, so it is not the design's slack and must not be quoted as one. The per-corner rows above are `OpenROAD.STAPrePNR`'s: an unplaced, unrouted netlist with an ideal clock. The step that would produce real per-corner numbers is `OpenROAD.STAPostPNR`, which runs after detailed routing with extracted parasitics. This run has not reached it.

So **the 12.288 MHz question is open**, in both directions: this page neither shows the chip closing timing nor shows it failing to.

- setup TNS: **0** (`timing__setup__tns`, written by `35-openroad-stamidpnr-1`)

- max-slew violations: **20** (`design__max_slew_violation__count`, written by `42-openroad-stamidpnr-3`)

- max-cap violations: **112** (`design__max_cap_violation__count`, written by `42-openroad-stamidpnr-3`)

<!-- END measured:timing -->

### 4.3 The padframe

<!-- BEGIN measured:padframe -->

`docs/dag.json` node `S2` was blocked with *"routed die has padcells: 0"*. This is that number.

| quantity | value | metric key |
|---|---:|---|
| **pad cells placed** | **754** | `design__instance__count__padcells` |
| signal / bidirectional pads | 50 | `design__instance__count__class:input_output_pad` |
| input-only pads | 6 | `design__instance__count__class:input_pad` |
| power pads | 16 | `design__instance__count__class:power_pad` |
| pad spacers / fill | 682 | `design__instance__count__class:pad_spacer` |
| hard macros (the wafer.space IP cells) | 5 | `design__instance__count__macros` |
| top-level IO ports | 58 | `design__io` |

The five mandatory wafer.space IP cells (`qrcode_id`, `shuttle_id`, `project_id`, `marker`, `logo`) sit in the die margin **outside** `CORE_AREA`, so they consume no core area and do not appear in the utilisation figure above. Their contents are placeholders — see §5.

<!-- END measured:padframe -->

### 4.4 The cross-check that the run did real work

<!-- BEGIN measured:crosscheck -->

A DRC count cannot tell a real result from a collapsed netlist: **both are smaller and cleaner when the design has collapsed.** This repository quoted a "1,917-cell" `ladder_dp` three times before noticing every output was X. So the check is whether the flops the RTL *declares* are the flops the layout *places* — yosys on `rtl-sketch/` against the run's own DEF, two tools sharing no code path.

From `41-openroad-repairantennas/1-openroad-diodeinsertion/chip_top.def` (135,377 components), by `pnr/shuttle/check_route.py verify`:

| block | flops placed | flops declared (RTL) | |
|---|---:|---:|---|
| `u_dregs` | 3,520 | 3,520 | **the discriminator** |
| `u_drums.src` | 3,043 | 3,148 |  |
| `u_drums.bank` | 2,075 | 2,091 |  |
| `u_voice` | 2,624 | 2,732 |  |
| `u_voice.u_ladder` | 511 | 535 |  |
| `u_voice.u_div` | 55 | 79 |  |
| `u_spi` | 251 | 344 |  |
| `u_i2s` | 48 | 65 |  |
| `synth_top` | 126 | 29 |  |
| **total placed** | **12,275** | | |

**Only the `u_dregs` row is expected to match exactly, and only that row is asserted on.** Synthesis flattens `synth_top` and optimises across module boundaries, so a per-module census taken *before* flattening does not have to agree block by block with what survives after it — every other row here is lower than its census figure and that is the normal amount. `drum_regs` is different because it is a register file: every bit is architecturally visible at a port, so nothing can be merged away without changing the chip.

`drum_regs` places **3,520** flops; the RTL declares **3,520** — **equal**. `drum_regs` is the best single probe in this design: it is the largest register file and every bit of it is a declared `reg`, so a collapsed netlist cannot produce the number by accident.

The flop is attributed to a block by **the name of the net its `Q` drives**, not by its instance name: the netlist is flattened before placement, so every instance in the DEF is an auto-name (`_141690_`) and no hierarchy survives there. An earlier version of this check keyed on instance names, bucketed all 12,275 placed flops as 'outside `synth_top`', and reported the collapse signature for a layout that is fine. `drum_regs`'s own internal names do not survive either (`memory` rewrites its `reg [25:0] a1 [0:MODES-1]` arrays), so its bucket is the set of nets `u_dregs` drives — read out of `rtl-sketch/synth_top.v` on every run rather than listed here, so a port rename cannot quietly shrink it.

The flow's own count of sequential cells anywhere on the die is **12,275** (`design__instance__count__class:sequential_cell`), which includes the clock tree's own registers and anything outside `synth_top`.

<!-- END measured:crosscheck -->

**The "flops placed" column above can no longer be re-derived.** It was read from the
run's DEF by `check_route.py verify`. The DEF went with the run directory, and no
committed file holds the per-block counts. What still has a committed source is the
"declared" column (`pnr/shuttle/evidence/flop-census.json`) and the 12,275 total
(`design__instance__count__class:sequential_cell` in `halfslot-metrics.json`).

### 4.5 The router's own violation count, from both places that hold it

Where this page says "DRC" it means **this number** — the detailed router checking its
own work — and nothing else. §5 lists the sign-off decks that did not run, and §6.4 a
rule class the router skipped outright, which makes this count an *under*-count against
sign-off by an unknown amount.

<!-- BEGIN measured:router -->
<!-- END measured:router -->

**That block is empty because the route was never harvested, not because the router
found nothing. Empty is not zero.** `report_halfslot.py` fills it from
`route__drc_errors` and from the router's own log. The committed metrics stop before
detailed routing, the log went with the run directory, and no committed revision of
this page ever held a count here.

### 4.6 What the router's iteration schedule cost

The router's effort is bounded by an iteration *count*, and an iteration costs
anywhere from seconds to over an hour. The two rows that matter most are the longest
run at one violation count and whether the count improved **after** it — because a
draft of §6.5 assumed it did not, and was wrong. Generated from the router's own log.

<!-- BEGIN measured:iterations -->
<!-- END measured:iterations -->

**Empty for the same reason, and it will stay empty for this run.** The table was to be
generated from the router's log by `report_halfslot.plateaus()`. The log is gone, and no
committed revision of this page ever held the table. The only per-iteration figures
that exist are the ones written into §6.5's prose, and they can no longer be checked.

## 5. What this run does **not** show

Stated positively so it cannot be read as a claim by omission.

- **No post-route result of any kind.** The route was never harvested and the run
  directory is gone (status note at the top). There is no router violation count, no
  post-route antenna check and no post-route timing. Each is *not measured*, which is
  not the same as failed.
- **No sign-off DRC.** `run_librelane.py full` passes `--skip` for
  `KLayout.DRC`, `Magic.DRC`, `KLayout.Antenna`, `KLayout.Density`,
  `Netgen.LVS`, `KLayout.XOR` and `OpenROAD.IRDropReport`, and for each one's
  `Checker.*`. They are **skipped, not silenced**: the flow did not run them, so
  it cannot have passed them. `run_librelane.py signoff` runs them and is the mode
  a tapeout claim would need. This is the same distinction
  `docs/pnr-synth-top.md` §"⚠️ Read '0 DRC' precisely" draws for the ORFS result,
  and it applies here for the same reason.
- **No LVS.** The routed layout has not been compared against the netlist.
- **No gate-level simulation.** Nothing here shows the chip *computes* anything
  (`docs/verification-rules.md` rule 3). The flop cross-check in §4.4 shows the
  layout is the design's *structure*, which is a much weaker claim than
  correctness — it rules out a collapsed netlist, not a wrong one.
- **No IR-drop report.** `OpenROAD.IRDropReport` was skipped.
- **The five wafer.space IP cells are placeholders.** `macros_5v.yaml`'s own
  comments say so: "required: will be replaced with actual content". They occupy
  the right area in the die margin; their contents are not the shuttle's.
- **`WITH_UART = 0`.** The UART bridge is not elaborated in this build; its two
  pins are brought out and the transmit pin idles high. A `WITH_UART = 1` chip has
  not been placed and routed and would be bigger.

## 6. Tool findings

Recorded here because this block is a canary for the flow, and a workaround that
lives only in a script is a finding nobody else can use (`CLAUDE.md`).

<!-- BEGIN tool-findings -->

### 6.1 A stale per-corner slack is indistinguishable from a fresh one

**LibreLane 3.1.0.dev2.** LibreLane's metrics are cumulative: every step's
`state_out.json` carries forward every key any earlier step set. The mid-PnR STA
steps (`OpenROAD.STAMidPNR*`) analyse the default corner only: they update the
un-suffixed `timing__setup__ws` and 16 of the 17 `nom_tt_025C_5v00` corner keys (the
17th, `timing__hold_r2r_vio__count__corner:nom_tt_025C_5v00`, is still the value
`12-openroad-staprepnr` wrote), but **none** of the other corners'
`timing__*__corner:*` keys. So on this run,
`timing__setup__ws__corner:nom_ss_125C_4v50 = -178.5 ns` is present, byte-identical,
in all thirty steps after the one that wrote it — `12-openroad-staprepnr`, an
unplaced, unrouted netlist with an ideal clock.

A consumer reading the last step's metrics sees a routed chip missing the slow
corner by more than two clock periods. **That paragraph was drafted here before the
provenance was checked.** Nothing in the payload distinguishes a live key from a
fossil; it took diffing the metrics step by step to see it.

- *Mitigation in this repo*: `check_route.metric_source_step()` and
  `post_route_keys()`; the §4.2 table prints the writing step for every row and
  `report_halfslot.worst_setup()` returns "not measured" rather than falling back to
  the nominal-corner key.
- *Upstream shape*: a step that re-computes a metric family should clear or rewrite
  the whole family, or the payload should carry the writing step per key. **Filed as
  [librelane/librelane#1040](https://github.com/librelane/librelane/issues/1040).**
- *Wrong before it was right, while filing*: the first draft of this finding (and of
  #342) said the mid-PnR steps rewrite **no** per-corner key. The committed evidence
  (`pnr/shuttle/evidence/halfslot-metrics.json`) shows most `…__corner:nom_tt_025C_5v00`
  keys rewritten by `42-openroad-stamidpnr-3`; the stale keys are the corners the
  mid-PnR STA does not analyse, plus one `nom_tt` hold-violation count. The upstream
  report states the corrected form.

### 6.2 `--skip Checker.X` does not remove X from the flow's advertised claims

**LibreLane 3.1.0.dev2.** `run_librelane.py full` skips seven sign-off steps and each
one's `Checker.*`. The flow then completes with no indication in its own summary that
the skipped checks never ran — the distinction lives only in the invocation. §5 of
this page exists to carry it, which is the same workaround shape `CLAUDE.md` records
for `klt` placing no PDN without saying so.

- **Not filed — declined as a reporting preference, not a defect.** The skip is an
  explicit instruction on the command line, and the flow does what it was told. What
  is missing is a line in the summary, which is a request, not a bug, and this page
  already carries the equivalent in §5. Recorded under #342.

### 6.3 gf180mcu's default `ciel` library set omits the pad library

**ciel `f6eeac7dad085ffcc829ccfd721f7b4ce39edcf7`, gf180mcuD.** `ciel enable` without
`-l all` installs the standard-cell libraries only. A padframe flow then fails tens of
minutes in with an opaque Tcl `no files matched glob pattern` from
`libs.tech/librelane/config.tcl`, naming no library. `run_librelane.py`'s `check` mode
asserts the pad library's presence up front and REFUSES; `bootstrap-pdk` installs with
`-l all`. The same glob also swallows a pad library predating `*__blackbox_pp.v`.

- **Not filed — declined as configuration/documentation, not a defect.** `ciel enable`
  installing only the standard cells by default is a documented choice, and the fix
  on our side (`-l all`, plus the up-front REFUSE) is complete. The opaque glob error
  is a usability gap in the PDK's `libs.tech/librelane/config.tcl`, not a wrong
  result. Recorded under #342.

### 6.4 `DRT-0349`: `LEF58_ENCLOSURE with no CUTCLASS is not supported`

**OpenROAD 2026-02-17, gf180mcuD tech LEF.** The detailed router prints this for
`Via1` through `Via4` and skips the rule. Two lines per via layer, no summary, and the
run proceeds. A skipped enclosure rule is a rule the router is not honouring, so the
router's own violation count is an *under*-count against sign-off by an unknown
amount — which is a further reason §5's "no sign-off DRC" caveat is not a formality.

- **Not re-filed — already reported upstream.** The same warning for the same via
  layers (on sky130) is
  [librelane/librelane#550](https://github.com/librelane/librelane/issues/550) (open,
  migrated from efabless/openlane2#550, 2024). The maintainers' position there is that
  the PDK is correct and OpenROAD does not support the rule form, and it was taken to
  [OpenROAD discussion #5839](https://github.com/The-OpenROAD-Project/OpenROAD/discussions/5839).
  A duplicate would add nothing.

### 6.5 `DRT_OPT_ITERS` is a count, not a budget, and the cost per iteration spans 24×

**OpenROAD 2026-02-17 via LibreLane 3.1.0.dev2, `DRT_OPT_ITERS = 64`.** **The
per-iteration figures in this section are not reproducible, and none of them should be
quoted as a measurement.** They were taken from the router's log while the run was
live. They survive only in this prose and in the message of commit `347e11c`, which
the text below cites by its earlier id on `feature/issue-33`, `f5a92b1` (PR #348; that
id is not on `main`). §4.6 was meant to supersede them with a table generated from
that log by `report_halfslot.plateaus()`. It never did: no committed revision of this
page holds that table, and the log was lost with the run directory. The prose also
gives the plateau two lengths, 16 iterations and iterations 35 to 52 (18 of them), and
with the log gone that cannot be settled.

**This finding was wrong before it was right, twice.** The first draft said *"the
detailed router spends hours on iterations that improve nothing"*. It proposed
stopping when the violation count has not improved for K iterations. That draft was
written off a copy of the router's log that was **ninety minutes stale**. The run's
`openroad-detailedrouting.log` is block-buffered, and `docker logs` on the same
container was further along. On the live run the count sat at 3 for iterations 35 to
52, a 16-iteration plateau that cost about 4.8 CPU-hours, and **then went 3 → 1 at
iteration 53**. The proposed stop would have truncated the run before its last
improvement. K would have had to exceed 16, most of the 64-iteration cap, which makes
the rule nearly inert. **An early-stop heuristic keyed on no-improvement is the wrong
fix.** `feature/issue-33` withdrew it in `f5a92b1`. This PR then filed the withdrawn
version upstream an hour later anyway, because it took the "plateau at iteration 35"
from #342's text rather than from that branch or the log. That is the second time
through the same lagging-source failure as §6.1.

What survives is narrower. `DRT_OPT_ITERS` bounds the router's effort by an
**iteration count**, but the cost of an iteration on this design varies enormously.
`guides tiles` iterations take seconds. `stubborn tiles` iterations take 2.9 to 71.4
minutes of wall clock, a 24× spread (both as recorded from the lost log). So an
iteration count is not a usable proxy for effort: the same cap means minutes on one
design and most of a day on another. There
is no way to say "spend at most N hours", and no way to see the schedule (including a
plateau and its later recovery) without parsing the log by hand. `FlexDR::main()`
exits only on zero markers or the iteration cap (checked against OpenROAD `master`
`80c6be93c2`). Its `SKIP` flow state never engages, because `strategy()` changes the
args every iteration.

- *Shape of the fix*: a wall-clock or CPU budget alongside the iteration cap. Also, the
  per-iteration history (kind, elapsed, violations) in the step's own metrics, so the
  plateau and any later recovery are visible without re-deriving them from the log.
- **Filed as
  [The-OpenROAD-Project/OpenROAD#11537](https://github.com/The-OpenROAD-Project/OpenROAD/issues/11537),
  in its withdrawn form, and not yet corrected there.** As filed, #11537 says the count
  "reached its final value at iteration 35 of 64" and asks for an opt-in stop after K
  stagnant iterations. Both are wrong, as shown above. The correction is to retract the
  plateau claim, withdraw the K-iteration stop, and restate the issue as
  "iteration cap is not an effort budget, and expose per-iteration history as metrics".
  It **could not be posted by this fleet's integration token**. Creating the issue
  worked, but commenting, editing and closing all return `Resource not accessible by
  integration` (GraphQL `addComment` / `closeIssue`, REST 403 on
  `POST …/issues/11537/comments` and `PATCH …/issues/11537`). This is the
  create/comment asymmetry #342 describes. **A human with OpenROAD issue access has to
  post the correction.** The exact text is in PR #349's Doctor comment and on #342.
  Until then, the upstream issue and this section disagree, and this section is the
  correct one.
- The LibreLane half (surfacing the history in the `OpenROAD.DetailedRouting` step's
  metrics) waits on whatever OpenROAD exposes, and is not filed separately.

<!-- END tool-findings -->

## 7. What has not been done, and by whom

- **The run was not on a sanctioned host, and that is how it was lost.** It was started
  on a shared Loom dispatch worker by a sweep attempt that then died, leaving it running
  with no session behind it (filed as #310). `CLAUDE.md` places work of this size on the
  pinned build box. Nothing about the committed *numbers* is affected, but the
  eight-thread router was competing with other sweeps for eight cores, and the run
  directory existed only on that worker's root volume. The worker was terminated on
  2026-11-23 with nothing harvested (status note at the top). A new route belongs on
  the box.
- **The run had to be carried forward across two sessions, and the mechanism is a
  deliverable rather than a footnote.** `ERROR_ON_TR_DRC` defaults true, so a route
  ending with even one router violation aborts the flow at `Checker.TrDRC` — *before*
  `OpenROAD.RCX` and `OpenROAD.STAPostPNR`, the only two steps that produce post-route
  parasitics and per-corner timing. A run that stops there has a DRC number and no
  timing at all. `pnr/shuttle/run_librelane.py resume` carries the same run directory
  forward from a named step; `pnr/shuttle/finish_halfslot.py finish` orders the whole
  tail — wait for the router, resume, regenerate evidence and this page — on disk
  rather than in an agent's context, and REFUSES rather than reporting if the route
  recorded no state.
  **That tail never reached a harvest: the detached `finish` watcher stopped logging
  before it harvested anything (#353), so §4.5 holds no count. Had it run, the count
  would have been a route that would have aborted the flow, carried past the abort by
  `-c ERROR_ON_TR_DRC=false` for that run only, not a route that passed a checker.**
  The override is on the command line and not in the committed config, so a future
  clean run still stops; a test asserts it stays out of `config.yaml`.
- **Where the resume starts was wrong before it was right, and the wrong version would
  have looked fine.** The obvious resume point is `OpenROAD.RCX` — the first step that
  produces anything this page was missing. It is also nine steps too late. Between the
  router and `RCX` the Chip flow runs `OpenROAD.CheckAntennas-1` (the **post-route**
  antenna check, which #33 asks for by name), `Checker.DisconnectedPins`,
  `Checker.WireLength` and **`OpenROAD.FillInsertion`**. Resuming at `RCX` would have
  produced per-corner post-route timing for a die with no fillers and no post-route
  antenna check, and the flow would have reported success — the same shape as
  klayout-tools#2086, self-inflicted. The resume starts at
  `Odb.RemoveRoutingObstructions`, the first step after the route, so everything runs.
- **Where the run directory lived was not where LibreLane put it.** LibreLane writes
  its run beside the design config, inside the worktree. This worktree was moved aside
  and recreated while the container was routing; a bind mount follows the inode, so
  the router kept writing into the moved copy while its state files still named the
  original path. At the time the moved copy was whole and its absolute paths were still
  right, but a new container started from the recreated tree would have mounted a tree
  with no run in it. `finish_halfslot.py relocate` is that repair, and it refuses to do
  it under a live container. Nothing records it being applied to this run, which is now
  gone. It remains for a future one.
- **The tool findings in §6 were filed, or declined with a reason, under #342:**

  | finding | outcome |
  |---|---|
  | §6.1 stale per-corner slack | filed, [librelane/librelane#1040](https://github.com/librelane/librelane/issues/1040) |
  | §6.2 `--skip` absent from summary | declined: reporting preference, not a defect |
  | §6.3 `ciel` default omits pad library | declined: configuration/documentation |
  | §6.4 `DRT-0349` | already reported: [librelane/librelane#550](https://github.com/librelane/librelane/issues/550), [OpenROAD discussion #5839](https://github.com/The-OpenROAD-Project/OpenROAD/discussions/5839) |
  | §6.5 iteration cap is not an effort budget; no per-iteration history in metrics | filed as [The-OpenROAD-Project/OpenROAD#11537](https://github.com/The-OpenROAD-Project/OpenROAD/issues/11537), **but in the withdrawn "no improvement after iteration 35, stop after K" form. Correction pending: a human must post it (§6.5)** |

  Both direct upstream filings went through `./.loom/scripts/create-issue.sh --repo
  <owner/repo>` on the first attempt. The `2AMLogic/klayout-tools` canary-sink
  fallback was not needed. **Correcting a filing is a different story.** The token that
  created #11537 cannot comment on, edit or close it, so the access gap is real for
  follow-up, even though it is not for creation.
- **Re-running the report is not possible for this run.**
  `pnr/shuttle/report_halfslot.py <run-dir>` regenerates every table above and writes
  `evidence/halfslot-verdict.json`; `--check` exits non-zero if the page on disk is
  stale. Both need the run directory, so neither can be run, and the generated blocks
  stay as they stood at step 42. Pointed at a new run, the same command replaces them
  with that run's tables.

<!-- generated-from: halfslot step 42-openroad-stamidpnr-3 by pnr/shuttle/report_halfslot.py -->
