# Voice-only quarter-slot fit — evidence (issue #1049)

**The archived synthesis control FAILED.** The quarter-slot verdict for both
voices is **REFUSED**. The six comparison arms at `afe54f98` are uncontrolled.
A seventh run was collected as the archive replay. Its command and Yosys log
point to the measurement worktree, and its synthesis metrics match the joined
legacy arm. [Control comparison and reproduction](../../../../docs/pnr-voice-only.md)

| directory | what it is | stage files kept |
|---|---|---|
| `control-replay-d1e5068/` | Failed replay. The archive has 59,289 cells, 1,979,380 µm², 63,319 nets and 9 I/Os. This run has 86,224 cells, 2,858,170 µm², 91,003 nets and 11 I/Os. | `1_synth.json`, `1_2_yosys.log`, `1_synth.log`; the accompanying `config.mk` is the intended archive config |
| `joined-legacy-afe54f98/` | `WITH_DRUMS=1`, no defines: the joined chip with the legacy voice | `1_synth.json`, `1_2_yosys.log`, `synth_stat.txt` |
| `joined-ship-afe54f98/` | `WITH_DRUMS=1`, `-DVOICE_OSC_2X -DVOICE_FILTER_2X` | same |
| `voice-legacy-afe54f98/` | `WITH_DRUMS=0`, no defines: synthesised, floorplanned, **placed** in the quarter slot | every stage `.json`, the floorplan, tapcell, global-placement, resize and detailed-placement logs, `synth_stat.txt` |
| `voice-ship-afe54f98/` | `WITH_DRUMS=0`, shipping defines: synthesised and floorplanned, **not placed** | `1_synth.*`, `2_1_floorplan.*`, `2_3_floorplan_tapcell.log`, `synth_stat.txt` |
| `voice-legacy-hier-afe54f98/`, `voice-ship-hier-afe54f98/` | `SYNTH_HIERARCHICAL=1`: the per-block split of the write-up's section 4; **not** fit numbers | `1_synth.json`, `synth_stat.txt` |

`run.json` records the ORFS command and its exit status. For the failed replay,
the declared archive commit, staged input hashes and config describe the
intended inputs. The original attribution is retained under `rejected_source`
in its receipt. The Yosys log records the actual tech-map paths.
`MANIFEST.json` lists the committed files and hashes.

`hierarchy.txt` is the transcript of the structure checks: the four checkpoints ORFS
synthesised, the sources under both selections and both define sets, and the two
readings of the previous selector (`t:*drum_kit`) that show why `voice_only_fit.py`'s end
in `*`. `pin-bench.txt` is the transcript of the voice alone through the SPI and I2S pins.

Image: `openroad/orfs:26Q3-296-gda37dce1c@sha256:ebc8142da6d65d1a1e9a528aa2cedcde356243465dd859af8d3ade51075f8cb2`.
Die `0 0 1314.88 1317.12`, core `10.64 11.76 1304.24 1305.36`, set on every command line;
`CORE_UTILIZATION` is not set. Nothing here is evidence that the chip computes anything:
function is `rtl-sketch/verify_synth_top.py --voice-only`'s business, and the netlist
ORFS built was never simulated.
