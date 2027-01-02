# Listening to the voice

No chip has been made. Everything here is simulation.

## Play it in a browser

From the top of the repository:

```bash
python3 -m http.server 8000 --bind 127.0.0.1 --directory docs/listen
```

Open <http://localhost:8000/>, press **Start audio** and play the on-screen keys or your computer
keyboard. Opening `index.html` as a file does not work, because browsers only run audio code from
`https` or `localhost`. The page needs no build step and loads nothing from any other site.

## Clips

| clip | what it is | configuration | length | peak | samples clipped |
|---|---|---|---:|---:|---:|
| demo ([MP3](audio/demo.mp3), [WAV](audio/demo.wav)) | one voice, five patches in turn, original tune | **single-rate voice** | 21.7 s | −1.6 dBFS | 0 |
| growl-bass ([MP3](audio/growl-bass.mp3), [WAV](audio/growl-bass.wav)) | one patch, original riff | **single-rate voice** | 4.3 s | −2.1 dBFS | 0 |
| bach-pluck ([MP3](audio/bach-pluck.mp3), [WAV](audio/bach-pluck.wav)) | one patch, Bach BWV 1007 prelude, bars 1 to 4 (public domain) | **single-rate voice** | 10.0 s | −2.8 dBFS | 0 |
| filter-sweep ([MP3](audio/filter-sweep.mp3), [WAV](audio/filter-sweep.wav)) | one patch, one held note | **single-rate voice** | 5.6 s | −4.7 dBFS | 0 |
| chords ([MP3](audio/chords.mp3), [WAV](audio/chords.wav)) | three notes at once, one oscillator each, sharing one filter | **single-rate voice** | 5.6 s | −5.1 dBFS | 0 |
| drums ([MP3](audio/drums.mp3), [WAV](audio/drums.wav)) | the drum block alone, original pattern | **drum block, simulation-verified, not on the planned voice-only chip** | 9.0 s | −3.5 dBFS | 0 |

**Single-rate** means the oscillators and the filter path run without the 2x rate option
(`VOICE_OSC_2X` and `VOICE_FILTER_2X` off). It is the only voice that
[fits one quarter slot at placement](../pnr-voice-only.md). The 2x voice, which the FPGA image
builds, does not fit, and nothing here renders it. The browser page is single-rate too.

The WAV files are the model's own 16-bit output: no normalising, no effects, no overdubs. Exact
levels are in [`audio/clips.json`](audio/clips.json).

**DC offset.** The voice clips carry a small constant offset, 69 to 597 steps out of 32,768 on
average (−54 to −35 dBFS). The voice has no DC-blocking stage, so the offset was left in. The largest
average over any 100 ms is −23 dBFS, which also counts part-cycles of low notes.

## What this proves

- **The browser voice is the model.** [`voice_fx.mjs`](voice_fx.mjs) gives the same answer as
  `model/voice_fx.py` on all 107,744 samples of the [test vectors](vectors/), and ends in the same
  internal state. The vectors are the RTL bench's own quick scenarios plus every preset with its
  knobs moving. Thirteen deliberately broken copies of the port are all caught.
- **The voice clips are what the RTL puts out.** The register writes behind each of the five voice
  clips were also played through `voice_dp.v` in Verilator. All 2,265,600 samples and every internal
  signal the bench compares were identical.
- **It runs live.** In [Headless Chrome 160 on an AMD Ryzen AI Max+ 395](browser-check.json),
  both keyboards sounded and went silent on release. During a 20.00 s hold, the worklet reported
  19.96 s of audio. Every report contained sound and Chrome reported zero dropouts. The worklet
  reports in blocks of about 101 ms, so the frame count can differ from the independent timer by
  up to one report plus scheduling jitter. This measures digital output on one machine.

## What it does not prove

- **How it sounds.** These files were checked by measurement only. Nobody had judged them by ear when
  this was written, and no claim is made that they sound like any particular instrument.
- **That a chip would work.** The voice has been placed, not routed, in this configuration. There is
  no sign-off DRC, LVS or gate-level simulation of it.
- **Anything after the digital output.** The DAC, amplifier and board are not modelled.
- **The drum clip, sample by sample.** The drum block is checked against its model on its own test
  set. This particular pattern was not run through the RTL.
- **The MP3 files.** They are lossy copies for convenience. The WAV files are the evidence.

## Check it yourself

```bash
python3 tools/listen_demo.py check            # files match the model (needs numpy; seconds)
python3 tools/listen_demo.py check --clips    # also re-renders every clip (under a minute)
node tools/listen_parity.mjs                  # browser voice against the model
node tools/listen_parity.mjs --controls       # every injected bug must be caught
node tools/listen_startup.mjs                 # keys pressed while the audio is starting
node tools/listen_browser_check.mjs --seconds 20 --record run.json  # headless Chrome, Node 22+
CHROME=/path/to/chrome python3 -m pytest -q tools/test_listen_demo.py -k live_playback
python3 tools/listen_demo.py rtl growl-bass   # one clip through the RTL (needs Verilator)
python3 tools/listen_demo.py rtl growl-bass --inject KEFF   # clean run, then bypass resonance compensation
```

The `KEFF` control requires the clean build to match the model for the entire clip.
It reports a catch only if the injected build first differs at `k_eff`. An incomplete
run or a missed frame deadline gives `REFUSED`.

The page itself has a **Run the comparison** button that repeats the sample check in your browser.

The live check needs at least 0.25 s to collect two reports. It requires consecutive reports,
with one within 125 ms of each end of the interval. It checks for silence after the release
tail before changing presets, since selecting a preset releases all keys.

Set `CHROME` to run the live tests. The previous checker incorrectly accepted all three broken
pages from review (early suspension, silent chord and stuck key). The tests require a clean
pass, then check that the tool rejects those three cases and two more where reports stop
or the chord goes silent partway through the hold.

## Putting the page on the web (operator step)

The page is not hosted. Publishing it needs a repository settings change:

1. Open **Settings → Pages** in `2AMLogic/gf180-parasynth`.
2. Under **Build and deployment**, set **Source** to **Deploy from a branch**.
3. Choose branch **`main`** and folder **`/docs`**, then **Save**.

The page would then be at `https://2amlogic.github.io/gf180-parasynth/listen/`. This serves all of
`docs/`, which is already public in the repository. `docs/.nojekyll` is there so that GitHub serves
the files as they are.
