# Arty wrapper UART-bridge clean run, after the shark-tooth modulation tap fix (#2418)

The wrapper's digital proof for the tree whose `voice_dp.v` taps oscillator 3's
shark-tooth **uncorrected** for modulation (contract 6.4 / 6.9), in R2's
configuration `OSC2X=1 FILTER2X=1 PULSE2X=1`. `build_arty.IMAGE_VERIFICATION["r2"]`
names it because it is the record that covers the live sources.

**It is not the published R2 image's proof.** R2 was built from `3182638` and
stays bound, byte for byte, to `reports/arty/r2-clean`
(`fpga/release/r2_release.py`); no image contains this change.

[CI run 53289330793](https://github.com/2AMLogic/gf180-parasynth/actions/runs/53289330793/job/165030007972)
captured both runs on the test merge of `24d125c9b` into `085c928d1`. It used
the pinned OSS CAD Suite (Icarus 14.0, `s20260301-476-g1a23d1ffd-dirty`).
The UART checks completed before the packaging tests rejected the previous
record. These files come from the job's `arty-digital-evidence` artifact.

    python3 fpga/verify_uart_bridge.py --pulse2x --start-red
    python3 fpga/verify_uart_bridge.py --pulse2x --scenario phrase

| Files | Result |
|---|---|
| `start-red.json` / `.txt` | The stub `fpga/stubs/arty_a7_uart_stub.v` failed as expected with 0 of 26 writes. |
| `verification.json` / `.txt` | The clean phrase delivered 87/87 writes and matched the integer model over 6,734 I2S periods. The latest strobe was at cycle 171. |

Against `r2-clean` exactly one source digest moves, `rtl-sketch/voice_dp.v`, and
the transcript is byte-identical.

**Scope.** The phrase is a sawtooth voice. It proves the wrapper and the
unchanged paths on these sources and does not exercise the shark-tooth; that is
`rtl-sketch/verify_voice.py --only sharkmod,sharkmod_tri,sharkmod_busy` with the
`SHARK_MOD_TAP` control. `tools/test_voice_shark_deadline.py` checks the
overlapping windows under pitch feedback with and without `VOICE_PULSE_2X`.
No Vivado, no bitstream, no board.
