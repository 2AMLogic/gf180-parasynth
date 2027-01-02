# Arty wrapper UART-bridge clean run, after the shark-tooth modulation tap fix (#2418)

The wrapper's digital proof for the tree whose `voice_dp.v` taps oscillator 3's
shark-tooth **uncorrected** for modulation (contract 6.4 / 6.9), in R2's
configuration `OSC2X=1 FILTER2X=1 PULSE2X=1`. `build_arty.IMAGE_VERIFICATION["r2"]`
names it because it is the record that covers the live sources.

**It is not the published R2 image's proof.** R2 was built from `3182638` and
stays bound, byte for byte, to `reports/arty/r2-clean`
(`fpga/release/r2_release.py`); no image contains this change.

    python3 fpga/verify_uart_bridge.py --pulse2x --scenario phrase --outdir build/out/uart
    python3 fpga/verify_uart_bridge.py --pulse2x --start-red --outdir build/2418/uart-red

| file | what |
|---|---|
| `verification.json` / `.txt` | clean `phrase`: 87/87 writes, 6,734 I2S periods bit-exact against the integer model, `worst_strobe_cycle` **171** of 256. Spot batch job `rs-20270102T065151Z-7b820d04-...-s02`, source commit `7b820d04` |
| `start-red.json` / `.txt` | the same bench and configuration against `fpga/stubs/arty_a7_uart_stub.v`: `FAIL`, 0 of 26 writes. Run locally, Icarus 13.0 |

Against `r2-clean` exactly one source digest moves, `rtl-sketch/voice_dp.v`, and
the transcript is byte-identical.

**Scope.** The phrase is a sawtooth voice. It proves the wrapper and the
unchanged paths on these sources and does not exercise the shark-tooth; that is
`rtl-sketch/verify_voice.py --only sharkmod,sharkmod_tri,sharkmod_busy` with the
`SHARK_MOD_TAP` control. No Vivado, no bitstream, no board.
