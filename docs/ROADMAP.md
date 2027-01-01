# Roadmap

gf180-parasynth is a Minimoog-shaped paraphonic voice (three oscillators into a
nonlinear four-pole ladder filter and a VCA) with a TR-808-style drum section,
written as RTL that is bit-exact against its fixed-point models and targeting
gf180mcu ([`README.md`](../README.md)). Since the operator rulings in #1048
(2026-11-18) and #2375 (2026-12-19) the work is to bring the repository to a
mostly finished state against a **voice-only silicon target**: the voice
measured to fit one wafer.space quarter slot, compared against a Mini V4
reference suite, and graded against the T1 evidence tier, with the drum section
kept as a simulation-verified block that is not on the chip. It is a canary
block: the instrument is the payload and exercising the layout toolchain is the
point ([`CLAUDE.md`](../CLAUDE.md), "Why this block exists").

Status as of 2026-12-21, `main` @ `25ef7a08`.

This is the hand-written ordering of the work. It does not replace the three
generated views, which stay authoritative for their own facts: the capability
graph and acceptance board in [`README.md`](../README.md) (regenerated on every
push by `tools/compile_dag.py`), the issue lifecycle snapshot in
[`WORK_PLAN.md`](../WORK_PLAN.md), and the evidence-tier verdict in
[`manifests/verdict.txt`](../manifests/verdict.txt). Where this file and a
generated view disagree, the generated view is right and this file is stale.

## Where it stands

**The scope changed twice since the last revision of this file.** #1048 moved
the silicon target to the voice alone. #2375 then cut the backlog to a
finishing list (main green, voice-only scope, evidence tier, Mini V4 reference
suite, and human-filed work that is not about the drum section) and closed the
rest as not planned. The README, the spec and `CLAUDE.md` ("Current milestone
priority", which still names #282 with a complete 808-style kit) have not been
re-scoped yet; that is #1051, and it is not ratified.

- **Voice-only fit: not measured on `main`.**
  [`pnr-voice-only.md`](pnr-voice-only.md) records the verdict for #1049 as
  REFUSED: a legal quarter-slot placement was reported on the issue, but neither
  the measured source nor its stage files were committed. The operator ruled on
  2026-12-21 (#1049) to drop the recovery and re-measure from current `main`.
- **Joined chip (history, still the only routed evidence):** `synth_top` with
  the real `drum_kit` is larger than one quarter slot and routes in two at
  60.1 % utilisation with 0 router DRC errors
  ([`pnr-synth-top.md`](pnr-synth-top.md)). The half-slot padframe run was lost
  before its route was harvested: the committed evidence stops at step 42, before
  detailed routing, and the run directory went with a fleet host that was
  terminated on 2026-11-23 ([`pnr-shuttle-halfslot.md`](pnr-shuttle-halfslot.md),
  #353). No LVS, no sign-off DRC, no gate-level simulation.
- **Evidence tier:** `tier: none`, T1 2 of 11 items met (9 testbenches, 10 repo
  hygiene). Item 8 has a report
  ([`characterization-synth-top.md`](characterization-synth-top.md)) that the
  grader refuses for missing ss/ff Fmax and power, and it describes the joined
  top, not the voice-only one (#1088). The gap tracker is #724.
- **Capability graph:** F1, F2, M1, M2 and D1 stamped; F3, D2, I1, I2, S1 and
  S3 green; M3 refused (its results file carries no verdict key); D3 red
  (`model/sound_report.py` exits 1); M4 and S2 blocked. The Minimoog voice has
  no green fidelity evidence against anything external.
- **Acceptance board:** 10 of 100 cases have a valid measurement: 6 pass, 4
  fail, 16 no verdict, 74 not run; 9 records are refused because their commit
  is not on `origin/main` ([`scorecard/BOARD.md`](scorecard/BOARD.md)). Mono has
  2 valid cases of 32, Filters 3 of 24.
- **References:** the Mini V3 records are frozen and cannot be regenerated; Mini
  V4 is a separate suite ([`corpus-lineage.md`](corpus-lineage.md),
  `scorecard/miniv4-suite/suite.json`) whose renders need an attended session
  on an operator Mac (#1048).
- **CI:** the push workflows were green on `f4e669b1` (2026-12-19) after the
  main-green repair, PR #2379. The scheduled nightly failed on every run from
  2026-12-06 to 2026-12-20; #2375 records `sound-report` and
  `reference-freshness` as not addressed, and `rtl-full` step 8 is red (#1148).
- **Hardware:** the first qualified R0 physical I2S capture is still open
  (#208).

## Now

Dispatchable (`loom:issue`, not held) or awaiting triage on the finishing list.

| What | Done when | Issue |
|---|---|---|
| Measure the voice-only top against one quarter slot | the archived joined synthesis replays exactly, then voice-only synthesis and detailed placement are committed with commands, source SHA and stage files, and the verdict reads fits, does not fit or REFUSED | #1049 (needs an ORFS-capable or batch host) |
| `nan_guard_audit --aggregates --check` is red on `main` | the check is green, with the nested-def question answered | #2354 |
| One `environment_tuple` builder for Mini V4 manifests | the duplicate in `tools/render_miniv4_suite.py` is gone and manifests enforce the binary-hash and block-rate checks | #1363 |
| Stop Mini V4 case renders before a failed calibration overwrites the reference | a failed calibration refuses before any case render | #1416 (`loom:triage`) |
| Live held-note hold overshoots by about 26 ms | the hold lands on the requested frame count | #306 |
| M5 phrase stimulus lands later notes up to 0.56 ms early | notes land on schedule | #372 |
| One operator sheet for the first hardware session | the sheet is reviewed against the R0 checklist and merged | #325 (draft PR #331) |

## Next

Each waits on a named item above.

| What | Done when | Issue | Waits on |
|---|---|---|---|
| Decision record and re-scope of README, this file, `area-budget.md`, `ARCHITECTURE.md` and the spec to voice-only | a proposed record in `spec/decision-records/` and the doc edits, marked pending ratification | #1051 | #1049 publishing "fits at placement" |
| Re-attest T1 item 8 for the voice-only top | a characterization with per-corner Fmax and power that `klt signoff --attest 8` accepts | #1088 | a routed voice-only top (after #1049) |
| Close out the scope ruling | board cases name their reference suite; ruling steps 1 to 6 done | #1048 | #1049, #1051 |
| Reconcile #282's acceptance criteria with the finishing scope | the epic names only work that is still planned | #282 | see Open direction questions |

## Later

Direction; each needs its question answered first.

- **T1 items 2, 3, 4, 7 and 11** need a routed layout and the gf180mcu flow
  (#724). Which layout they are graded on follows #1049 and #1051.
- **T1 items 1 and 5.** What binds a committed gate-level netlist to the RTL,
  and which spec table is ratified? `spec/NUMERIC-CONTRACT.md` extensions are
  proposed records.
- **M3, matches software references.** Needs Mini V4 renders and a results file
  that carries a verdict; mono character work (#337) is parked on the same
  renders.
- **M4, matches real hardware.** 0 of 222 recordings in hand qualify; it needs
  one documented self-oscillation clip.
- **Resonance-keyed cutoff correction** (#257, decision record 0024) and the
  above-Nyquist glide mismatch (#247).
- **PULSE2X Arty build** with its own qualification (#205).

## Blocked and waiting

16 open issues carry `loom:blocked` (not counting the Champion digest, #2378)
and 3 carry `loom:operator`. The causes group as:

- **Needs a batch-capable or ORFS-capable host:** #1085 (run `klt drc`, `klt
  lvs` and `klt erc` on the committed `ladder_dp` route; the remainder is parked
  on a worker profile crew hosts do not have yet) and the #1049 run.
- **Needs the pinned build box:** #1148 (repeat the full non-pulse2x M5A phrase
  under the pinned Verilator and record the verdict), #247, #205.
- **Needs the operator at the bench or the Mac** (`loom:operator`): #208 (R0
  capture on the Arty), #324 (R1 capture inputs), #124 (pedalboard-backed
  reference rig, which #122 waits on); Mini V4 renders (#1048 step 5), which
  #337 waits on.
- **Waits on the scope chain:** #1048 and #1051 on #1049; #1088 on a routed
  voice-only top.
- **Waits on #282:** #33 (the joined-chip half-slot route; the first run was
  lost before harvest, recorded under #353, so a post-route answer needs a new
  route), and #23.
- **Process holds:** #287 (require the trial-release-bound check on `main`),
  #373, #285, #138.

Eight pull requests are open; the two with a current purpose are #2376 (Guide
maintenance of `WORK_PLAN.md`) and #331 (session sheet draft). #176 and #175
carry `loom:merge-conflict`.

## Not planned

- A drums-only or filter-only chip, buying further reference plugins, or any
  tape-out slot commitment (#1048, "Out of scope").
- Drum-section sound-quality and qualification issues, and tooling-on-tooling
  follow-ups, closed as not planned in #2375. Nothing under the drum section is
  deleted and its tests keep running.
- A new follow-up issue for a class search or a same-shape sweep: a finding
  that blocks a finishing-list item is fixed in the pull request that hit it
  (#2375, "Going forward").
- Editing or regenerating the frozen Mini V3 records, or comparing V4 renders
  against V3 expectations (#1048).
- Widening a tolerance to make a failing case pass
  ([`plans/README.md`](plans/README.md)).

## Open direction questions

1. `CLAUDE.md` ("Current milestone priority") and epic #282 still name a
   complete 808-style kit and put sound ahead of everything else, while #2375
   closed the drum sound issues as not planned. Is the kit still part of #282's
   acceptance, and does #23 (four-note paraphony and a complete 808 on one
   chip) stay open as a target or close?
2. #33 paused gf180mcu ASIC work until #282 is met, but the finishing list in
   #2375 includes evidence-tier items (#1085, #1088) that need new routes. Is
   the ASIC pause lifted for the voice-only top?
3. Is the joined-chip half-slot route (#33, #353) still wanted as evidence, or
   retired now that the silicon target is voice-only? #1051 calls it a separate
   question and does not resolve it.
4. Which T1 items must be met for the repository to count as "mostly finished"
   under #2375: all eleven, or a named subset?
5. For mono character (#337): which Mini V4 cases answer the original sound
   questions, and who owns the lead-saw drive setting of 0.50?
