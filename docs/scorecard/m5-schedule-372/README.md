# M5 phrase schedule receipts (#372)

Real-RTL runs of the M5A and M5B phrases, SPI pins in to I2S pins out, with the
`absolute` schedule of #372 and with the `legacy-relative` control. Each
directory holds the bench's own records for one run:

| file | what it is |
|---|---|
| `run.txt` | `verify_synth_top.py` stdout, including the bench's own report lines and the source hashes |
| `top_bx_cmds.txt` | the stimulus as sent: `wait_frames flag sec addr data`, one line per write |
| `top_wrs_VOICE_OSC_2X.txt` | the bench's write log, one line per write: **applied frame**, flag, section, address, data, **pin-predicted frame** |
| `m5-schedule.json` | the schedule check `verify_synth_top.py` ran: target, applied and offset frames per gate |
| `check.txt`, `m5-schedule-reread.json` | the same write log re-read by `tools/check_phrase_schedule.py` (full phrases only) |

The decoded I2S and core sample streams are 26 MB per M5A run and are not
committed; their lengths are in `run.txt` ("N I2S periods decoded from the
wire, every one identical to the model").

## Configuration

| | |
|---|---|
| simulator (full phrases) | Verilator 5.050 2026-07-01, `--simulator verilator` |
| simulator (smoke) | Icarus Verilog 13.0 (stable), and Verilator 5.050 for the cross-simulator control |
| Python | 3.12.3, numpy 2.5.5, scipy 1.18.1 |
| host | shared 16-vCPU dispatch worker, Intel Xeon Platinum 8488C, each run pinned to 2 cores at nice 10 |
| `m5a-absolute/`, `m5b-absolute/` | built from `c8216c25` |
| every other directory | built from `50b518f8` |

`c8216c25` and `50b518f8` differ by four deleted lines in
`tools/refusal_exit_shape_scan.py` and nothing else (`git diff --stat
c8216c25 50b518f8`), so the two commits build the same stimulus, bench and RTL.

**Why these are not the pinned build box.** They were produced on a shared
dispatch worker, because this host has no build-box access. Each run was kept
to 2 cores and one job pair at a time. Verilator was used for the full phrases
because Icarus was estimated at about an hour for M5A alone, from the smoke
run's 4,802 frames; that Icarus figure was not measured on the full phrase. The two simulators were
cross-checked on the smoke phrase first (below). Rule 6 applies: the timing
results are a claim about this configuration.

## Per gate: target, pin-predicted and applied frame

Targets come from the manifest's timing map (`tools/check_phrase_schedule.py
targets()`), predictions from the bench's CS_N pin, and applied frames from the
register port's own write log. All three agree on every gate of every
`absolute` run. The permitted error is 0 frames.

**M5A** (`docs/scorecard/mono-m5a-miniv3/manifest.json`), 4 events in 2 segments:

| gate | target | predicted = applied (no override, saw drive 0.35, saw cutoff + volume) | legacy-relative applied |
|---|---:|---:|---:|
| seg 0 ev 0 GATE_ON | 4799 | 4799 | 4854 (+55) |
| seg 0 ev 0 GATE_OFF | 33599 | 33599 | 33652 (+53) |
| seg 0 ev 1 GATE_ON | 273599 | 273599 | 273649 (+50) |
| seg 0 ev 1 GATE_OFF | 302399 | 302399 | 302447 (+48) |
| seg 1 ev 0 GATE_ON | 662355 | 662355 | 662446 (+91) |
| seg 1 ev 0 GATE_OFF | 691155 | 691155 | 691244 (+89) |
| seg 1 ev 1 GATE_ON | 931155 | 931155 | 931241 (+86) |
| seg 1 ev 1 GATE_OFF | 959955 | 959955 | 960039 (+84) |

**M5B** (`docs/scorecard/mono-m5b-miniv3/manifest.json`), 4 events in 2 segments:

| gate | target | predicted = applied (no override, saw cutoff + volume) |
|---|---:|---:|
| seg 0 ev 0 GATE_ON | 4799 | 4799 |
| seg 0 ev 0 GATE_OFF | 33599 | 33599 |
| seg 0 ev 1 GATE_ON | 196799 | 196799 |
| seg 0 ev 1 GATE_OFF | 225599 | 225599 |
| seg 1 ev 0 GATE_ON | 374355 | 374355 |
| seg 1 ev 0 GATE_OFF | 403155 | 403155 |
| seg 1 ev 1 GATE_ON | 566355 | 566355 |
| seg 1 ev 1 GATE_OFF | 595155 | 595155 |

## Verdicts

| directory | schedule | writes | predicted ≠ applied | schedule check | I2S vs model |
|---|---|---:|---:|---|---|
| `m5a-absolute/` | absolute | 61 | 0 | PASS, every offset 0 | 1,305,513 periods, 0 differ |
| `m5a-saw-drive-0.35/` | absolute | 73 | 0 | PASS, every offset 0 | 1,305,513 periods, 0 differ |
| `m5a-saw-cutoff-20khz/` | absolute | 67 | 0 | PASS, every offset 0 | 1,305,513 periods, 0 differ |
| `m5a-legacy-relative/` | legacy-relative | 61 | 0 | **REFUSED** by `verify_synth_top.py` (exit 2); **FAIL** by the checker (exit 1) | not compared: refused first |
| `m5b-absolute/` | absolute | 61 | 0 | PASS, every offset 0 | 729,513 periods, 0 differ |
| `m5b-saw-cutoff-20khz/` | absolute | 67 | 0 | PASS, every offset 0 | 729,513 periods, 0 differ |
| `smoke-absolute/` | absolute, Icarus | 61 | 0 | PASS, every offset 0 | 4,801 periods, 0 differ |
| `smoke-absolute-verilator/` | absolute, Verilator | 61 | 0 | PASS, every offset 0 | 4,801 periods, 0 differ |
| `smoke-legacy-relative/` | legacy-relative, Icarus | 61 | 0 | **REFUSED** (exit 2): +55, +50, +47, +42 | not compared: refused first |

The decoded lengths are the `audio_duration_s + 1` frame the absolute schedule
promises. The bench also reported no busy tick, no overrun, no overflow and
no missing sample strobe in any run.

The overrides change register data only: the saw drive run sends 12 more
writes and the saw cutoff + volume run 6 more, and the eight gate frames are
the same as the no-override run.

**The control reproduces the history.** `m5a-legacy-relative/` lands the
gates at +55, +50, +91, +86 (GATE_ON) and +53, +48, +89, +84 (GATE_OFF) against
the scorer's map. That is the no-override row of the table in
`docs/scorecard/mono-m5a-policy.md`, predicted before this run from the link
timing model. The bench's pin prediction equals the applied frame on all 61
writes, so the phrase is wrong because of the schedule, not the link.

## Cross-simulator control (smoke)

`smoke-absolute/` (Icarus) and `smoke-absolute-verilator/` (Verilator) are the
same command with a different `--simulator`. The committed write log, command
file and schedule check are byte-identical. The uncommitted streams were also
byte-identical when compared:

| stream | sha256 (first 16) | lines |
|---|---|---:|
| `top_i2s_VOICE_OSC_2X.txt`, both simulators | `e9c93da8667babda` | 4801 |
| `top_samp_VOICE_OSC_2X.txt`, both simulators | `412a0b987aab9f29` | 4802 |

This is a 61-write, 4,801-period check. It supports reading the Verilator full
phrases as the same bench; it does not by itself show the two simulators agree
over 1.3 million periods.

## Commands

Run from the repository root with the Python above. `OUT` is the directory.

```
PY=.venv/bin/python
$PY rtl-sketch/verify_synth_top.py --m5a --m5a-manifest docs/scorecard/mono-m5a-miniv3/manifest.json --osc2x --simulator verilator --outdir build/m5a-372-absolute
$PY rtl-sketch/verify_synth_top.py --m5a --m5a-manifest docs/scorecard/mono-m5a-miniv3/manifest.json --osc2x --m5a-saw-drive 0.35 --simulator verilator --outdir build/m5a-372-sawdrive
$PY rtl-sketch/verify_synth_top.py --m5a --m5a-manifest docs/scorecard/mono-m5a-miniv3/manifest.json --osc2x --m5a-saw-cutoff-hz 20000 --m5a-saw-volume-correction-db -0.45428 --simulator verilator --outdir build/m5a-372-sawcutoff
$PY rtl-sketch/verify_synth_top.py --m5a --m5a-manifest docs/scorecard/mono-m5b-miniv3/manifest.json --osc2x --simulator verilator --outdir build/m5b-372-absolute
$PY rtl-sketch/verify_synth_top.py --m5a --m5a-manifest docs/scorecard/mono-m5b-miniv3/manifest.json --osc2x --m5a-saw-cutoff-hz 20000 --m5a-saw-volume-correction-db -0.45428 --simulator verilator --outdir build/m5b-372-sawcutoff
$PY tools/check_phrase_schedule.py --manifest docs/scorecard/mono-m5a-miniv3/manifest.json m5a=build/m5a-372-absolute
$PY tools/check_phrase_schedule.py --manifest docs/scorecard/mono-m5b-miniv3/manifest.json m5b=build/m5b-372-absolute
```

The control is the first command with `--m5a-schedule legacy-relative`, which
must exit 2 with `REFUSED -- the phrase did not land on M5A's timing map`. The
smoke commands are the same with `--m5a-smoke` and without the manifest flag.

## Not established here

- **No sound claim.** Nothing in the voice changed. The M5A and M5B scores
  have not been re-cut on the moved stimulus, and the stale receipts listed in
  `mono-m5a-policy.md` are marked, not refreshed.
- **Not the pinned build box.** `make verify`, `make controls` and
  `make verify-full` were not run for this change, on this host or the box.
- **Icarus full phrases** were not run; the full-phrase Icarus timing is
  inferred from the smoke cross-check and the 4,801-period agreement only.
