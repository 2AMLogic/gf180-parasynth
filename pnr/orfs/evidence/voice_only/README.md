# Voice-only quarter-slot fit — evidence (issue #1049)

**The archived synthesis control PASSED.** The legacy voice alone **FITS AT PLACEMENT** in the
quarter slot. The voice the Arty image builds — `VOICE_OSC_2X` and `VOICE_FILTER_2X` —
**DOES NOT FIT**: its synthesised standard cells alone are 198.6 % of the slot's core.
Every arm below was run from one staged commit, `23287058`, on the pinned image, and each
receipt binds the arm's stage files to one batch record. [Write-up](../../../../docs/pnr-voice-only.md)

| directory | what it is | stage files kept |
|---|---|---|
| `control-replay-d1e5068/` | **Passing replay** of the archived synthesis: `git archive 2c7e3b53` (the `d1e5068` RTL and ROMs, the archived flow config), staged launcher, fresh work directory. 59,289 cells, 1,979,380 µm², 63,319 nets, 9 I/Os — the archive's four numbers | `1_synth.json`, `1_synth.log`, `1_2_yosys.log` |
| `control-replay-rejected-worktree/` | The replay the previous attempt committed, **kept as the negative control**: same flow, but launched from the measurement worktree, so Yosys read that tree's tech maps and synthesised its joined design (86,224 cells). `control` exits 1 on it; `report` refuses beside it. Its receipt predates the image pin; `rejected_source` records what was intended | same, plus the intended `config.mk` |
| `voice-legacy-23287058/` | `VOICE_ONLY=1`, no defines: the single-rate voice alone, synthesised, floorplanned and **placed** in the quarter slot | `1_synth.*`, `1_2_yosys.log`, floorplan, tapcell, global-placement, resize and detailed-placement `.json`/`.log` |
| `voice-ship-23287058/` | `VOICE_ONLY=1`, `-DVOICE_OSC_2X -DVOICE_FILTER_2X`: synthesised and floorplanned; **does not fit** (198.6 %). Placement was attempted separately and refused by the placer (write-up §3) | `1_synth.*`, `1_2_yosys.log`, `2_1_floorplan.*`, `2_3_floorplan_tapcell.log` |
| `joined-legacy-23287058/`, `joined-ship-23287058/` | the joined chip (`synth_top.v`), synthesis only: the same-revision comparison each voice arm is read against | `1_synth.*`, `1_2_yosys.log` |
| `voice-ship-hier-23287058/` | `SYNTH_HIERARCHICAL=1`, shipping defines: a different synthesis strategy, **not a fit number** (write-up §4) | `1_synth.*`, `1_2_yosys.log` |

`run.json` in each directory records the ORFS command, exit status, seconds, the image
digest, the tool versions read inside the image, the sha256 of every RTL and config file
the staged tree held, and the sha256 of each kept stage file. `MANIFEST.json` lists the
committed files and hashes. `hierarchy.txt` is the transcript of the structure checks on
the cells ORFS synthesised and on the sources; `pin-bench.txt` is the voice alone through
the SPI and I²S pins, clean and with its start-red controls.

| arm | std cells | cell area µm² | nets | I/Os |
|---|---:|---:|---:|---:|
| archived joined chip at `d1e5068` (the control) | 59,289 | 1,979,380 | 63,319 | 9 |
| `joined-legacy` | 86,211 | 2,857,900 | 90,982 | 11 |
| `joined-ship` | 142,418 | 5,054,250 | 168,976 | 11 |
| `voice-legacy` | 37,187 | 1,132,960 | 40,003 | 11 |
| `voice-ship` | 91,460 | 3,322,910 | 116,717 | 11 |
| `voice-ship-hier` | 105,834 | 3,680,850 | 132,344 | 11 |

Image `openroad/orfs:26Q3-296-gda37dce1c@sha256:ebc8142da6d65d1a1e9a528aa2cedcde356243465dd859af8d3ade51075f8cb2`
(Yosys 0.68+post, OpenROAD 26Q3-1260-g06a5a02279). Die `0 0 1314.88 1317.12`, core
`10.64 11.76 1304.24 1305.36` = 1,673,401 µm², set on every command line; `CORE_UTILIZATION`
is not set. The voice alone is `rtl-sketch/synth_top_voice.v`, generated from `synth_top.v`
by `tools/gen_synth_top_voice.py`; no Arty compiled source changed at `23287058`.
Nothing here is evidence that a netlist computes anything: function is
`rtl-sketch/verify_synth_top.py --voice-only`'s business, and the netlists ORFS built were
never simulated.
