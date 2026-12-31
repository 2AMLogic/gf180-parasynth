#!/usr/bin/env python3
"""tools/r0_release_resolution.py -- what release displacement can the R0
capture analysis actually SEE, per held command? (#306)

    python tools/r0_release_resolution.py --out fpga/reports/release-resolution-306.json

The rendered live references (fpga/release/evidence/r0-reference-live/) let
the analysis compare a held take's release. "Compared" is not "resolves any
error": a slow release moved 2 ms differs by about -49 dB, far below the
-20 dB residual limit. This sweeps the gate-off's due, renders each schedule
with the integer model, scores it with the production `r0_capture.analyse`,
and records which displacements FAIL.

The model stands in for the RTL only where that is shown: at 0 it must equal
the committed live reference sample for sample, and at +-96 the committed
RTL-rendered displaced captures (fpga/hold_rtl_batch.py). Otherwise the tool
REFUSES. The result is written into each live reference record, where
`r0_capture.release_qualification` requires it. The capture is DIGITAL (model audio with the synthetic interface's
delay, gain, clock and noise); a physical chain can only resolve less.

Exit: 0 measured, 2 REFUSED.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import shutil
import sys
import tempfile

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parents[1]
for _p in ("fpga", "model", "rtl-sketch", "audition", "tools", "fpga/release"):
    sys.path.insert(0, str(ROOT / _p))

import hold_rtl_batch as batch              # noqa: E402
import hold_timing as ht                    # noqa: E402
import r0_capture as rc                     # noqa: E402
import r0_reference as rr                   # noqa: E402
import refusal                              # noqa: E402
import synth_top_model as stm               # noqa: E402
import verify_uart_bridge as vub            # noqa: E402

LIVE = ROOT / "fpga" / "release" / "evidence" / "r0-reference-live"
DISPLACED = batch.DISPLACED
TAKES = {"held-default": "held-1", "held-m5a-saw": "tone-1", "held-m5a-pulse": "pulse-1"}
STEPS = (96, 240, 480, 960, 1440)   # an early shift of the whole hold is no note


class Refused(refusal.Refused):
    pass


def wav(path) -> np.ndarray:
    return rr.read_wav_int16(path)[1][:, 0]


def model_audio(key: str, work: pathlib.Path, shift: int, periods: int) -> np.ndarray:
    """The integer model on the host's live schedule, gate-off moved `shift`."""
    m = ht.measure(ht.HELD_COMMANDS[key])
    if ht.hold_verdict(m)[0] != ht.PASS:
        raise Refused(f"{key}: the scripted-device run is not clean")
    prefix = work / key
    ht.write_held_rtl_capture(m["_harness"], prefix)
    items, planned, _, _ = vub.rows_from_capture(str(prefix))
    exp = vub.expected_execution(items, [r for rows in planned for r in rows])
    off = ht._gate_addrs()[1]
    writes = [(e[0] + (shift if e[5] == "event" and e[3] == off else 0),
               e[1], e[2], e[3], e[4]) for e in exp]
    return np.asarray(vub.config_model(stm).run(writes, periods + 64)["i2s"],
                      dtype=np.int16)


def aligned(model: np.ndarray, ref: np.ndarray) -> np.ndarray:
    """The model's samples on the reference's I2S period axis (the wire starts
    a fixed few periods off the model's frame 0). REFUSES unless one small lag
    makes them identical over the whole reference."""
    for lag in range(-8, 9):
        y = np.concatenate([np.zeros(max(lag, 0), np.int16), model[max(-lag, 0):]])
        if y.size >= ref.size and np.array_equal(y[:ref.size], ref):
            return lag
    raise Refused("the model does not reproduce the RTL-rendered audio")


def place(model: np.ndarray, lag: int, n: int) -> np.ndarray:
    y = np.concatenate([np.zeros(max(lag, 0), np.int16), model[max(-lag, 0):]])
    return y[:n]


def displaced_control(key: str, way: str, ref_size: int, lag: int,
                      work: pathlib.Path) -> None:
    """REFUSE unless the committed `way` capture is the recorded displaced
    replay, whole. Its length and bytes come from the REPLAY -- the record's
    digests and the displaced schedule -- never from the WAV being checked: a
    clean prefix ending before the displaced gate-off equals the model too."""
    shift = batch.DISPLACEMENTS[way]
    path = DISPLACED / f"{key}-{way}.wav"
    try:
        rec = json.loads(batch.RECORD.read_text())["keys"][key]["displaced"][way]
        want_wav, want_cmds = rec["wav_sha256"], rec["live_cmds_sha256"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise Refused(f"{key} {way}: no displaced replay on record ({exc!r})")
    if batch.sha256(path) != want_wav:
        raise Refused(f"{key} {way}: the capture is not the recorded replay's WAV")
    m = ht.measure(ht.HELD_COMMANDS[key])
    prefix = work / f"{key}-{way}" / key
    ht.write_held_rtl_capture(m["_harness"], prefix)
    if batch.displace_capture(prefix, shift) != want_cmds:
        raise Refused(f"{key} {way}: the recorded replay did not send this displaced schedule")
    rtl = wav(path)
    # the render keeps a fixed tail after the last write (the gate-off), so
    # moving it by `shift` moves the end by exactly as much
    if rtl.size != ref_size + shift:
        raise Refused(f"{key} {way}: the capture has {rtl.size} frames; the displaced "
                      f"replay and its scored tail need {ref_size + shift}")
    if not np.array_equal(place(model_audio(key, work, shift, rtl.size), lag, rtl.size), rtl):
        raise Refused(f"{key} {shift:+d}: the model is not the RTL's displaced render")


def production_calls(clean: pathlib.Path, refs: pathlib.Path) -> dict:
    """take id -> the exact arguments `r0_capture.analyse` gives `analyse_take`
    on the clean session (frozen calibration, noise floor, release
    qualification), so a shift is scored by the production comparison without
    re-analysing every other take."""
    calls, real = {}, rc.analyse_take

    def spy(take, *args, **kw):
        calls[take["id"]] = (take, args, kw)
        return real(take, *args, **kw)
    rc.analyse_take = spy
    try:
        rec = rc.analyse(clean, refdir=refs)
    finally:
        rc.analyse_take = real
    if rec["verdict"] != rc.PASS:
        raise Refused(f"the clean session is {rec['verdict']}: {rec.get('reasons')}")
    return calls


def score(call: tuple, audio: np.ndarray, i: int, tmp: pathlib.Path) -> dict:
    take, (ref, _cap, dac, frozen, floor), kw = call
    y = rc.synth_take(audio / 32768.0, delay=rc.CLEAN["delays"][i], gain=rc.CLEAN["gain"],
                      ppm=rc.CLEAN["ppm"], noise_dbfs=rc.CLEAN["noise_dbfs"],
                      hpf_hz=rc.CLEAN["hpf_hz"], rng=np.random.default_rng(99))
    rc.write_capture_wav(tmp / "take.wav", y)
    cap = rc.read_capture(tmp / "take.wav")[1]
    # the release is forced INTO the comparison: whether it may count is what
    # this sweep decides
    got = rc.analyse_take(take, ref, cap, dac, frozen, floor,
                          **{**kw, "capb_all": None, "release": (True, "resolution sweep")})
    return {"fails": sorted(got["fails"]), "residual_db": got["metrics"].get("residual_db")}


def sweep(tmp: pathlib.Path, keys=tuple(TAKES), steps=STEPS) -> dict:
    refs = tmp / "refs"
    shutil.copytree(rc.REFERENCES, refs)
    for f in LIVE.iterdir():
        shutil.copyfile(f, refs / f.name)
    # a session on the REAL path (live CLI host logs, synthetic markers removed):
    # the same builder the acceptance tests use
    import test_r0_capture as t
    (tmp / "held").mkdir()
    clean = t._held_live_session(rc.synth_session(tmp / "syn", refdir=refs), tmp / "held")
    calls = production_calls(clean, refs)
    order = [t for t, _ in rc.SYNTH_TAKES]
    out = {}
    for key in keys:
        ref = wav(LIVE / f"{key}.wav")
        lag = aligned(model_audio(key, tmp, 0, ref.size), ref)
        for way in batch.DISPLACEMENTS:
            displaced_control(key, way, ref.size, lag, tmp)
        rows = {}
        for shift in [0] + [s * step for step in steps for s in (-1, 1)]:
            audio = place(model_audio(key, tmp, shift, ref.size), lag, ref.size)
            rows[shift] = score(calls[TAKES[key]], audio, order.index(TAKES[key]), tmp)
        if rows[0]["fails"]:
            raise Refused(f"{key}: the undisplaced take fails {rows[0]['fails']}")
        # the smallest step from which EVERY displacement, both ways, fails
        floor = None
        for step in sorted(steps, reverse=True):
            if not (rows[step]["fails"] and rows[-step]["fails"]):
                break
            floor = step
        out[key] = {"caught_from_frames": floor,
                    "by_shift": {str(k): rows[k] for k in sorted(rows)}}
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", type=pathlib.Path, required=True)
    a = ap.parse_args(argv)
    try:
        with tempfile.TemporaryDirectory() as td:
            res = sweep(pathlib.Path(td))
    except refusal.Refused as exc:
        print(f"REFUSED: {exc}")
        return 2
    # bind each result to the audio it was measured on, in the reference record
    for key, v in res.items():
        path = LIVE / f"{key}.json"
        rec = json.loads(path.read_text())
        rec["release_resolution"] = {
            "caught_from_frames": v["caught_from_frames"],
            "largest_tested_frames": max(STEPS), "wav_sha256": rec["wav_sha256"],
            "tool": "tools/r0_release_resolution.py"}
        path.write_text(json.dumps(rec, indent=1, sort_keys=True) + "\n")
    a.out.write_text(json.dumps(
        {"what": "#306: release displacement the capture analysis fails, per held command",
         "steps_frames": list(STEPS), "commands": res}, indent=1) + "\n")
    for k, v in res.items():
        print(k, "caught from", v["caught_from_frames"], "frames",
              {s: r["fails"] for s, r in v["by_shift"].items()})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
