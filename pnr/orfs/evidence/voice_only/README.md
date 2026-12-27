# Voice-only quarter-slot fit — evidence (issue #1049)

Seven ORFS runs on one tree (`afe54f98`), one image, one flow, one host. The write-up
is `docs/pnr-voice-only.md`; `pnr/orfs/voice_only_fit.py` re-derives the controls and the
verdict from these files and refuses anything it cannot check.

| directory | what it is | stage files kept |
|---|---|---|
| `control-replay-d1e5068/` | the archived joined synthesis, replayed from `git archive 2c7e3b53` (same `rtl-sketch/` and ROM trees as `d1e5068`) with the archived `config.mk` and the image below. Matches 59,289 cells / 1,979,380 um2 / 63,319 nets / 9 IOs. | `1_synth.json`, `1_2_yosys.log`, `1_synth.log`, `config.mk` |
| `joined-legacy-afe54f98/` | `WITH_DRUMS=1`, no defines: the joined chip with the legacy voice | `1_synth.json`, `1_2_yosys.log`, `synth_stat.txt` |
| `joined-ship-afe54f98/` | `WITH_DRUMS=1`, `-DVOICE_OSC_2X -DVOICE_FILTER_2X` | same |
| `voice-legacy-afe54f98/` | `WITH_DRUMS=0`, no defines: synthesised, floorplanned, **placed** in the quarter slot | every stage `.json`, the floorplan, tapcell, global-placement, resize and detailed-placement logs, `synth_stat.txt` |
| `voice-ship-afe54f98/` | `WITH_DRUMS=0`, shipping defines: synthesised and floorplanned (198.5 % of the core), **not placed** | `1_synth.*`, `2_1_floorplan.*`, `2_3_floorplan_tapcell.log`, `synth_stat.txt` |
| `voice-legacy-hier-afe54f98/`, `voice-ship-hier-afe54f98/` | `SYNTH_HIERARCHICAL=1`: the per-block split of the write-up's section 4; **not** fit numbers | `1_synth.json`, `synth_stat.txt` |

In every directory, `run.json` records the command line, its exit status and wall time,
the image and its digest, the Yosys and OpenROAD versions read inside the image, the
source commit, and the sha256 of every RTL, config, SDC and tech-map file the run read.
`config.mk` and `constraint.sdc` are the copies the run used. `MANIFEST.json` lists every
file with its sha256.

`hierarchy.txt` is the transcript of the structure checks: the four checkpoints ORFS
synthesised, the sources under both selections and both define sets, and the two
readings of the previous selector (`t:*drum_kit`) that show why `voice_only_fit.py`'s end
in `*`. `pin-bench.txt` is the transcript of the voice alone through the SPI and I2S pins.

Image: `openroad/orfs:26Q3-296-gda37dce1c@sha256:ebc8142da6d65d1a1e9a528aa2cedcde356243465dd859af8d3ade51075f8cb2`.
Die `0 0 1314.88 1317.12`, core `10.64 11.76 1304.24 1305.36`, set on every command line;
`CORE_UTILIZATION` is not set. Nothing here is evidence that the chip computes anything:
function is `rtl-sketch/verify_synth_top.py --voice-only`'s business, and the netlist
ORFS built was never simulated.
