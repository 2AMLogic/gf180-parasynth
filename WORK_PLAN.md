# Work plan

Forge lifecycle snapshot maintained by Guide. The current finishing scope is the voice-only silicon target and Mini V4 reference suite described in #1048 and #2375. The drum section remains a simulation-verified block in the repository. Lifecycle labels describe workflow, and acoustic acceptance requires qualified evidence on untouched conditions. The generated region below carries its own snapshot date. See [the roadmap](docs/ROADMAP.md) for the project's direction.

<!-- guide:plan-body:start -->
_Generated: 2026-12-27T16:20:21Z (snapshot; compare against live labels)_
## Operator Attention: Merge-Risk-Hold Pileup

Judge-approved PRs under a hold (`loom:blocked` or `loom:operator`) — a human merge decision, or the prerequisite shown, is missing.

_None._

## Very Important

`loom:very-important` (one counts per workspace); every stage takes these first.

- **#1363**: Remove duplicate environment_tuple builder in tools/render_miniv4_suite.py so Mini V4 manifests enforce refprofile's binary-hash and block-rate checks

## Important

`loom:important`; taken before unlabelled work.

- **#257**: A per-frame, resonance-keyed cutoff correction: closing most of the 105 cents issue #237 measured and declined to fix in-place *(held)*
- **#306**: uart_host: live held-note hold overshoots the requested 1920 frames by ~1235 frames (~26 ms)
- **#372**: M5 phrase stimulus lands later notes up to 0.56 ms early (with or without override)
- **#1049**: [voice-only] Measure synthesized+placed area of a voice-only top against one quarter slot
- **#1148**: rtl-full step 8 is red on main: M5A filter2x SPI-to-I2S diverges from the model in 815424 of 1305549 frames (62%) *(held)*
- **#1416**: Stop Mini V4 case renders before a failed calibration overwrites the reference

## Ready

Human-approved issues (`loom:issue`) ready for implementation — excluding held (`loom:blocked`/`loom:operator`/`loom:frozen`), `loom:building`, and issues with an open linked PR (native admission `OPEN_PR`; listed under Issues with Open PRs).

_None._

## Issues with Open PRs (Not Dispatchable)

`loom:issue` issues an open linked PR already holds — native admission would refuse them (`OPEN_PR`); listed with the PR and its stage, not counted above.

- **#325**: Consolidated physical setup session sheet (R0 first, then R1) — open PR #331 (draft)

## In Progress

Issues currently being built (`loom:building`).

- **#306**: uart_host: live held-note hold overshoots the requested 1920 frames by ~1235 frames (~26 ms)
- **#372**: M5 phrase stimulus lands later notes up to 0.56 ms early (with or without override)
- **#1049**: [voice-only] Measure synthesized+placed area of a voice-only top against one quarter slot
- **#1363**: Remove duplicate environment_tuple builder in tools/render_miniv4_suite.py so Mini V4 manifests enforce refprofile's binary-hash and block-rate checks
- **#1416**: Stop Mini V4 case renders before a failed calibration overwrites the reference
- **#2354**: nan_guard_audit --aggregates --check is red on main: #1957's nested-def walk narrowing left two mono_artifact_probe entries STALE

## PRs Awaiting Review

PRs waiting on Judge (`loom:review-requested`).

- **#2381**: fix: route Mini V4 manifests through refprofile.environment_tuple so binary-hash and block-rate checks are enforced

## Approved (Awaiting Merge)

PRs that passed review (`loom:pr`); unmarked PRs are queued for Champion auto-merge, PRs marked `*(held …)*` are not (the hold decides).

_None._

## Proposed

Issues carrying `loom:curated`.

- **#33**: The joined chip does not fit in one quarter slot — two slots, or cut something *(curated)* *(held)*
- **#138**: We already have a discriminator at balanced accuracy 1.000 — the open question is what it is NOT measuring *(curated)* *(held)*
- **#205**: Lane E: PULSE2X=1 Arty build with its own fit/timing/warning qualification *(curated)* *(held)*
- **#208**: Record the first qualified R0 physical I2S capture on the Arty *(curated)* *(held)*
- **#247**: Model/RTL mismatch: glide between increments >= 2^23 (register-legal, above Nyquist) diverges after ~7 frames *(curated)* *(held)*
- **#282**: Epic: great-sounding mono Moog-like synth and complete 808 kit (plan098) *(curated)*
- **#285**: CLAUDE.md headless rule: say how to wait on jobs longer than one foreground call (10 min cap) *(curated)* *(held)*
- **#306**: uart_host: live held-note hold overshoots the requested 1920 frames by ~1235 frames (~26 ms) *(curated)*
- **#324**: R1 capture inputs: R1-bound references and commands for the physical capture procedure *(curated)* *(held)*
- **#325**: Consolidated physical setup session sheet (R0 first, then R1) *(curated)*
- **#337**: Sound: mono character — oscillator mixtures, drift, drive/resonance, envelope response; M1A as a phase-aware question *(curated)* *(held)*
- **#353**: Harvest the finished half-slot route: one command, four files, one DAG node *(curated)* *(held)*
- **#372**: M5 phrase stimulus lands later notes up to 0.56 ms early (with or without override) *(curated)*
- **#1049**: [voice-only] Measure synthesized+placed area of a voice-only top against one quarter slot *(curated)*
- **#1085**: Probe klt drc, klt lvs (power_connectivity) and klt erc on the committed ladder_dp route, and file each klt gap upstream (tool probe; no T1 credit) *(curated)*
- **#1148**: rtl-full step 8 is red on main: M5A filter2x SPI-to-I2S diverges from the model in 815424 of 1305549 frames (62%) *(curated)* *(held)*
- **#1416**: Stop Mini V4 case renders before a failed calibration overwrites the reference *(curated)*
- **#2354**: nan_guard_audit --aggregates --check is red on main: #1957's nested-def walk narrowing left two mono_artifact_probe entries STALE *(curated)*

## Proposed (Architect / Hermit)

- **#1416**: Stop Mini V4 case renders before a failed calibration overwrites the reference *(hermit)*

## Epics

- **#282**: Epic: great-sounding mono Moog-like synth and complete 808 kit (plan098)

## Backlog Balance

| Bucket | Count |
|------|-------|
| Operator merge-risk holds | 0 |
| Very important | 1 |
| Important | 6 |
| Ready (`loom:issue`, net of holds/building/open-linked-PRs) | 0 |
| In Progress (`loom:building`) | 6 |
| Held, no other bucket | 9 |
| PRs awaiting review | 1 |
| Approved PRs awaiting merge | 0 |
| Curated | 18 |
| Architect / Hermit proposals | 1 |
| Active epics | 1 |
<!-- guide:plan-body:end -->
