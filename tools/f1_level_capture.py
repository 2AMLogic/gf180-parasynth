#!/usr/bin/env python3
"""Matched-level Surge XT Type 2 references for F1A/F1B/F1C, stored SEPARATELY
from the frozen profile.

    tools/f1_level_capture.py --capture     render every take (needs Surge + dawdreamer)
    tools/f1_level_capture.py               verify the committed captures (no plugin)

WHY
---
#228 found our selected-path corner error is LEVEL-DEPENDENT on our side, but
the Surge reference existed at ONE level (amp 0.25, -12.04 dBFS). The
reference's level independence was documented (`thermal = 1/70`) and NOT
re-verified. This tool renders the same stepped-tone stimulus through the same
rig at three amplitudes -- 0.25 (nominal), 0.125 and 0.0625 -- at the three F1
cutoffs plus the wide-open condition, TWICE each, every take in its own process
so the VST3 is reloaded and the rig re-qualified between takes.

It never touches `refprofile/`: the frozen profile and its archive are read
only, to take the plugin identity the captures must match and to compare the
nominal-level takes against the frozen bytes.

PRECONDITIONS, asserted at the point of use; each one REFUSES (exit 2)
----------------------------------------------------------------------
  * dawdreamer imports; the Surge bundle exists
  * bundle version AND binary sha256 equal the ones the frozen profile records
    -- a different Surge build is a different reference, not a second take
  * the rig's own qualification: every pinned parameter holds its NAME and its
    READBACK after a render (`check_pins_post_render`: the rig's pins, plus the
    measured Audio-In name alias for 259/260/264/265). This is the check that
    catches Surge's by-oscillator-type renaming of 259-267 (the Audio In high
    cut); it is re-run after EVERY clip, not only at construction
  * filter type/subtype read back 'LP Vintage Ladder' / 'Type 2'
  * cutoff readback within 0.5 % of the commanded Hz
  * host block and sample rate equal the frozen profile's (512 / 48 kHz). No
    clip automates a parameter, so the block rate cannot enter a number; it is
    asserted anyway because it is part of the rig's recorded state
  * the rendered clip is finite, not EMPTY (#2066: an empty buffer is finite,
    and summarising it raised `ValueError` where a refusal belongs), not
    silent, and its wide-open low band sits
    within 6 dB of the frozen wide-open clip's (a gross wrong-state guard: a
    stray high cut or mute reads tens of dB down; it is NOT a level-dependence
    test, which is what the captures are for)

Licence: Surge XT is GPL-3 open source; no licence state exists to assert.
Octave: the stimulus enters through the Audio In oscillator, so no oscillator
pitch/range setting is in the path; the held MIDI note only opens the gate.

Exit: 0 verified, 1 a clip is present and is not what the manifest says,
2 refused.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import math
import pathlib
import subprocess
import sys
import zipfile
from functools import cache

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "model"))
sys.path.insert(0, str(ROOT / "tools"))

import refprofile as rp        # noqa: E402
import refusal

OK, FAIL, REFUSED = 0, 1, 2
OUT_DIR = ROOT / "docs" / "scorecard" / "f1-level" / "captures"
MANIFEST = OUT_DIR / "manifest.json"
ARCHIVE = OUT_DIR / "audio.zip"

#: The three stimulus amplitudes. 0.25 is the frozen profile's PROBE_AMP; the
#: other two are -6 and -12 dB below it.
AMPS = (0.25, 0.125, 0.0625)
TAKES = (1, 2)
#: condition -> (commanded cutoff Hz, the frozen clip it matches at amp 0.25)
CONDITIONS = {
    "open20k": (20000.0, "surge-type2/lp-open20k-res0.00"),
    "cut250": (250.0, "surge-type2/lp-cut250-res0.00"),
    "cut1000": (1000.0, "surge-type2/lp-cut1000-res0.00"),
    "cut4000": (4000.0, "surge-type2/lp-cut4000-res0.00"),
}
RES = 0.0
READBACK_TOL = 0.005
OPEN_GUARD_DB = 6.0
#: How far a capture's low-band gain may sit from the FROZEN clip of the same
#: condition. The frozen profile is committed independently of these captures
#: and Surge is linear here, so a genuine capture agrees at every level; a
#: recording filed under the wrong level is off by 20*log10(amp ratio), which
#: is 6.02 dB for neighbouring levels. Half of that is the threshold.
LEVEL_ANCHOR_DB = 3.0
#: The closest two frozen shapes (cut4000 and open20k) are 11.44 dB RMS
#: apart across the tone grid after removing low-band gain. A 5 dB radius
#: keeps the four acceptance regions disjoint.
CONDITION_ANCHOR_DB = 5.0


class Refused(refusal.Refused, Exception):
    pass


class CaptureIdentityError(Refused):
    """The manifest cannot establish which capture the bytes belong to."""


class LevelBindingError(CaptureIdentityError):
    """A recording's level disagrees with the frozen clip for its condition."""


class ConditionBindingError(CaptureIdentityError):
    """The recording's response shape disagrees with its declared cutoff."""


class FrozenReferenceUnavailable(Refused):
    """The reference clip cannot supply a gain curve for this condition."""


class ProjectionError(Refused):
    """The capture cannot supply the stepped-tone response curve."""


def amp_tag(amp: float) -> str:
    return f"a{amp:.4f}"


def clip_key(cond: str, amp: float, take: int) -> str:
    return f"{cond}/{amp_tag(amp)}/take{take}"


def require_distinct_capture_cells(clips: dict) -> None:
    """A recording may repeat across takes of one condition and amplitude."""
    cell_by_digest = {}
    for key, meta in clips.items():
        cell = key.rsplit("/", 1)[0]
        digest = meta.get("sha256") if isinstance(meta, dict) else None
        if not isinstance(digest, str):
            raise CaptureIdentityError(f"{key}: capture record has no sha256 digest")
        owner = cell_by_digest.setdefault(digest, cell)
        if owner != cell:
            raise CaptureIdentityError(f"{digest[:12]} shared across capture cells {owner} and {cell}")


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _read_capture_record(path: pathlib.Path) -> dict:
    try:
        record = json.loads(path.read_text())
    except (OSError, ValueError) as e:
        raise Refused(f"cannot read capture record {path}: {e}") from e
    if not isinstance(record, dict):
        raise Refused(f"expected a JSON object in capture record {path}")
    return record


def frozen_rig() -> dict:
    return rp.load_profile()["rigs"]["surge-type2"]


def assert_plugin_identity() -> dict:
    """REFUSE unless the installed Surge is byte-for-byte the frozen one."""
    import reference_rigs as rr
    want = frozen_rig()["plugin"]
    got = rp.plugin_identity(rr.PATH_SURGE)
    if not got.get("present"):
        raise Refused(f"Surge XT is not installed at {rr.PATH_SURGE}")
    for k in ("bundle_version", "binary_sha256"):
        if got.get(k) != want.get(k):
            raise Refused(f"Surge {k} is {got.get(k)!r}; the frozen profile was built with "
                          f"{want.get(k)!r}. A different build is a different reference.")
    return got


#: Surge's TRUE names for the Audio In oscillator's parameters. `SurgeRig.PINS`
#: carries the Classic oscillator's names because that is what dawdreamer
#: reports straight after construction; measured here (2026-09-25), the names
#: flip to these after the NEXT render -- 0.1 s of silence is enough -- with
#: every readback unchanged. The refprofile renderer never saw this because it
#: checks pins once, before rendering any clip, and records
#: `pins_held_after_render: true` as a constant. A post-render check must
#: therefore accept either name for these four indices and still demand the
#: readback; any other index keeps its single expected name.
AUDIO_IN_NAMES = {259: "A Osc 1 Audio In Channel", 260: "A Osc 1 Audio In Gain",
                  264: "A Osc 1 Low Cut", 265: "A Osc 1 High Cut"}


def check_pins_post_render(dev) -> list:
    """`SurgeRig.check_pins` with the one measured name alias above. Readback
    is required for every pin exactly as the rig states it."""
    bad = []
    for idx, _val, name, want in dev.PINS:
        got_name = dev.p.get_parameter_name(idx)
        ok_names = {name, AUDIO_IN_NAMES.get(idx, name)}
        if name is not None and got_name not in ok_names:
            bad.append((idx, "NAME", sorted(ok_names), got_name))
        elif want is not None and dev.text(idx) != want:
            bad.append((idx, "VALUE", want, dev.text(idx)))
    return bad


def _projected_low_db(y, parts, amp, n=4) -> float:
    import reference_rigs as rr
    g = rr.SurgeRig.tone_project(y, parts[:n], amp, "guard")
    return float(np.median(g))


# ---------------------------------------------------------------------------
# the worker: ONE take, one process, one freshly loaded and qualified plugin
# ---------------------------------------------------------------------------
def worker(amp: float, take: int, out: pathlib.Path) -> dict:
    try:
        import dawdreamer
    except ImportError as e:
        raise Refused(f"no plugin host: {e}")
    import reference_rigs as rr
    ident = assert_plugin_identity()
    frozen = frozen_rig()
    dev = rr.SurgeRig(subtype="Type 2")          # qualify() runs inside; raises if pins fail
    if dev.block != frozen["host"]["block"] or rr.SR != frozen["host"]["sr"]:
        raise Refused(f"host block/sr {dev.block}/{rr.SR} != frozen "
                      f"{frozen['host']['block']}/{frozen['host']['sr']}")
    prof = rp.load_profile()
    freqs = [float(f) for f in prof["clips"][CONDITIONS["open20k"][1]]["freqs_hz"]]
    if freqs != rp._freqs():
        raise Refused("the frozen stepped-tone grid differs from reference_compare.FREQS")
    frozen_open_y, _, frozen_open_meta = rp.load_clip(CONDITIONS["open20k"][1], prof)
    fparts = [(int(a), int(b), float(f)) for a, b, f in frozen_open_meta["parts"]]
    frozen_open_low = _projected_low_db(frozen_open_y, fparts, float(frozen_open_meta["amp"]))

    rec = {"amp": amp, "take": take, "plugin": ident,
           "dawdreamer": getattr(dawdreamer, "__version__", "unknown"),
           "block": dev.block, "sr": rr.SR, "latency_samples": int(dev.p.get_latency_samples()),
           "pinned_readback": None, "clips": {}}
    for cond, (cut, _fz) in CONDITIONS.items():
        y, parts, read = dev.tone_render(freqs, cut, RES, amp)
        bad = check_pins_post_render(dev)
        if bad:
            raise Refused(f"{cond}: pinned settings did not hold after render: {bad}")
        if dev.text(dev.I["f1_type"]) != "LP Vintage Ladder" or dev.text(dev.I["f1_sub"]) != "Type 2":
            raise Refused(f"{cond}: filter reads {dev.text(dev.I['f1_type'])!r}/"
                          f"{dev.text(dev.I['f1_sub'])!r}")
        if abs(read - cut) / cut > READBACK_TOL:
            raise Refused(f"{cond}: cutoff readback {read} Hz vs commanded {cut} Hz")
        # #2066: finiteness, then "is there a sample at all", then the level.
        # An empty buffer is finite -- no sample in it is non-finite -- so the
        # first half of the line below is False for it, the second half ran,
        # and its `.max()` raised `ValueError` on zero samples where a refusal
        # belongs. A SILENT render was refused correctly; only the empty buffer
        # was missing, and it gets its own words so the two are not confused
        # (`refprofile.EMPTY_RENDER_WHY`).
        if rp.is_empty_render(y):
            raise Refused(f"{cond}: {rp.EMPTY_RENDER_WHY}")
        if not np.all(np.isfinite(y)) or float(np.abs(y).max()) <= 1e-9:
            raise Refused(f"{cond}: non-finite or silent render")
        if cond == "open20k":
            low = _projected_low_db(y, parts, amp)
            if abs(low - frozen_open_low) > OPEN_GUARD_DB:
                raise Refused(f"open low band {low:.2f} dB vs frozen {frozen_open_low:.2f} dB: "
                              f"the path is not in the frozen rig's state")
        dest = out / f"{cond}.wav"
        rp.write_clip(dest, y)
        rec["clips"][cond] = {
            "commanded": {"cut_hz": cut, "res": RES, "amp": amp},
            "cutoff_readback_hz": read,
            "parts": [[int(a), int(b), float(f)] for a, b, f in parts],
            "freqs_hz": freqs,
            "frames": int(len(y)), "sha256": rp.file_sha256(dest),
            "bytes": dest.stat().st_size,
            "peak": round(float(np.abs(y).max()), 9),
            "rms": round(float(np.sqrt(np.mean(np.square(y)))), 9)}
        print(f"take {take} amp {amp} {cond}: readback {read} Hz peak {np.abs(y).max():.5f}",
              flush=True)
    rec["pinned_readback"] = dev.pinned_report()
    (out / "take.json").write_text(json.dumps(rec, indent=1) + "\n")
    return rec


# ---------------------------------------------------------------------------
# the orchestrator
# ---------------------------------------------------------------------------
def capture(work: pathlib.Path) -> dict:
    try:
        import dawdreamer
    except ImportError as e:
        raise Refused(f"no plugin host: {e}")
    ident = assert_plugin_identity()
    code, lines = rp.verify()
    if code != rp.OK:
        raise Refused("the frozen profile cache does not verify; restore it first "
                      "(tools/refprofile_restore.py): " + lines[-1])
    takes = {}
    for amp in AMPS:
        for take in TAKES:
            d = work / amp_tag(amp) / f"take{take}"
            d.mkdir(parents=True, exist_ok=True)
            r = subprocess.run([sys.executable, __file__, "--worker", "--amp", repr(amp),
                                "--take", str(take), "--out", str(d)], cwd=str(ROOT))
            if r.returncode != 0:
                raise Refused(f"take {take} at amp {amp} did not complete (exit {r.returncode})")
            takes[(amp, take)] = _read_capture_record(d / "take.json")

    prof = rp.load_profile()
    clips, blobs = {}, {}
    for (amp, take), rec in takes.items():
        for cond, c in rec["clips"].items():
            b = (work / amp_tag(amp) / f"take{take}" / f"{cond}.wav").read_bytes()
            assert _sha(b) == c["sha256"]
            blobs.setdefault(c["sha256"], b)
            clips[clip_key(cond, amp, take)] = {**c, "condition": cond, "take": take,
                                                "archive_member": c["sha256"][:16] + ".wav"}
    require_distinct_capture_cells(clips)
    # take-to-take
    t2t = {}
    for cond in CONDITIONS:
        for amp in AMPS:
            a, b = clips[clip_key(cond, amp, 1)], clips[clip_key(cond, amp, 2)]
            ya, _ = rp.read_clip_file(work / amp_tag(amp) / "take1" / f"{cond}.wav")
            yb, _ = rp.read_clip_file(work / amp_tag(amp) / "take2" / f"{cond}.wav")
            t2t[f"{cond}/{amp_tag(amp)}"] = {
                "bit_identical": a["sha256"] == b["sha256"],
                "max_abs_diff": float(np.max(np.abs(ya - yb))) if len(ya) == len(yb) else None}
    # nominal takes against the frozen bytes
    vs_frozen = {}
    for cond, (_cut, fz) in CONDITIONS.items():
        want = prof["clips"][fz]["sha256"]
        yf, _, _ = rp.load_clip(fz, prof)
        for take in TAKES:
            c = clips[clip_key(cond, 0.25, take)]
            y, _ = rp.read_clip_file(work / amp_tag(0.25) / f"take{take}" / f"{cond}.wav")
            vs_frozen[clip_key(cond, 0.25, take)] = {
                "frozen_clip": fz, "frozen_sha256": want[:16], "sha256": c["sha256"][:16],
                "bit_identical": c["sha256"] == want,
                "max_abs_diff": float(np.max(np.abs(y - yf))) if len(y) == len(yf) else None}

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    tmp = ARCHIVE.with_suffix(".zip.part")
    with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED) as z:
        for h in sorted(blobs):
            zi = zipfile.ZipInfo(h[:16] + ".wav", date_time=(2026, 1, 1, 0, 0, 0))
            zi.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(zi, blobs[h])
    tmp.replace(ARCHIVE)
    first = takes[(AMPS[0], 1)]
    manifest = {
        "schema": "f1-level-captures/1",
        "what": "matched-level Surge XT Type 2 stepped-tone captures for F1A-F1C, "
                "separate from and never replacing refprofile/",
        "built": {"at": rp._now(), "worktree": rp.worktree_state(),
                  "command": "tools/f1_level_capture.py --capture",
                  "python": sys.version.split()[0], "numpy": np.__version__,
                  "dawdreamer": getattr(dawdreamer, "__version__", "unknown"),
                  "platform": sys.platform,
                  "rig_source_sha256": rp.file_sha256(ROOT / "model" / "reference_rigs.py"),
                  "capture_tool_sha256": rp.file_sha256(pathlib.Path(__file__))},
        "plugin": ident,
        "host": {"sr": first["sr"], "block": first["block"],
                 "latency_samples": first["latency_samples"]},
        "rig": "reference_rigs.SurgeRig(subtype='Type 2'), LP Vintage Ladder, Audio In "
               "oscillator, resonance 0, every other setting pinned by name and readback",
        "pinned_readback": first["pinned_readback"],
        "stimulus": {"kind": "stepped sine, integer periods per step (reference_rigs.tone_train)",
                     "settle_s": 0.06, "window_s": 0.20, "n_tones": len(rp._freqs()),
                     "grid_hz": [rp._freqs()[0], rp._freqs()[-1]],
                     "amps": list(AMPS),
                     "levels_dbfs": [round(20 * math.log10(a), 2) for a in AMPS]},
        "takes_per_condition": len(TAKES),
        "take_independence": "each take is a separate process: VST3 reloaded, rig "
                             "re-qualified, all four conditions rendered in the order "
                             + ", ".join(CONDITIONS),
        "frozen_profile_sha256": rp.file_sha256(rp.PROFILE_JSON)[:16],
        "archive_sha256": rp.file_sha256(ARCHIVE),
        "clips": clips,
        "take_to_take": t2t,
        "nominal_vs_frozen": vs_frozen,
    }
    MANIFEST.write_text(json.dumps(manifest, indent=1) + "\n")
    return manifest


# ---------------------------------------------------------------------------
# reading: no plugin; every read hash-checked
# ---------------------------------------------------------------------------
def load_manifest() -> dict:
    if not ARCHIVE.is_file():
        raise Refused(f"missing level capture archive {ARCHIVE}")
    return _read_capture_record(MANIFEST)


def load_capture(cond: str, amp: float, take: int, manifest: dict | None = None,
                 inject: str = "") -> tuple[np.ndarray, dict]:
    """(audio, clip meta). REFUSES if the archived bytes do not hash to the
    manifest's sha256 (`inject='TAMPERED'` moves the expected hash, for the
    control)."""
    m = load_manifest() if manifest is None else manifest
    key = clip_key(cond, amp, take)
    clips = m.get("clips") if isinstance(m, dict) else None
    if not isinstance(clips, dict) or key not in clips:
        raise Refused(f"{key} is not a capture in the manifest")
    meta = clips[key]
    command = meta.get("commanded") if isinstance(meta, dict) else None
    if (not isinstance(command, dict) or cond not in CONDITIONS
            or meta.get("condition") != cond or meta.get("take") != take
            or type(meta.get("take")) is not int
            or command.get("cut_hz") != CONDITIONS[cond][0] or command.get("amp") != amp):
        raise CaptureIdentityError(f"{key}: capture identity differs from its manifest key")
    missing = [f for f in ("sha256", "archive_member", "frames") if f not in meta]
    if missing:
        raise CaptureIdentityError(f"{key}: capture record lacks {', '.join(missing)}")
    if not isinstance(meta["sha256"], str) or not isinstance(meta["archive_member"], str):
        raise CaptureIdentityError(f"{key}: sha256 and archive_member must be strings")
    want = meta["sha256"]
    if inject == "TAMPERED":
        want = ("0" if want[0] != "0" else "1") + want[1:]
    with zipfile.ZipFile(ARCHIVE) as z:
        try:
            b = z.read(meta["archive_member"])
        except KeyError:
            raise Refused(f"{key}: {meta['archive_member']} is absent from the archive")
    if _sha(b) != want:
        raise Refused(f"{key} hashes {_sha(b)[:16]}, the manifest says {want[:16]}")
    from scipy.io import wavfile
    sr, y = wavfile.read(io.BytesIO(b))
    if sr != rp.SR or len(y) != meta["frames"]:
        raise Refused(f"{key}: sr {sr} / {len(y)} frames, manifest says {rp.SR} / {meta['frames']}")
    y = np.asarray(y, dtype=np.float64)
    problems = _evidence_problems(y, meta)
    if problems:
        raise Refused(f"{key}: decoded audio disagrees with its capture evidence: "
                      + "; ".join(problems))
    _validate_windows(meta, len(y), key)
    return y, meta


def _evidence_problems(y: np.ndarray, meta: dict) -> list[str]:
    """Check the decoded samples against the peak and RMS recorded for this clip."""
    out: list[str] = []
    if type(meta.get("frames")) is not int or meta["frames"] <= 0 or len(y) <= 0:
        return [f"no positive sample population ({len(y)} decoded, "
                f"{meta.get('frames')!r} recorded)"]
    if y.ndim != 1:
        return ["expected mono audio for tone projection"]
    if not np.all(np.isfinite(y)):
        return ["non-finite samples"]
    peak = float(np.abs(y).max())
    rms = float(np.sqrt(np.mean(np.square(y))))
    if peak <= 1e-9:
        out.append("silent")
    for name, got in (("peak", peak), ("rms", rms)):
        want = meta.get(name)
        if (type(want) not in (int, float) or not math.isfinite(want)
                or abs(got - want) > 1e-4 * max(abs(want), 1e-9) + 1e-9):
            out.append(f"{name} {got:.9g} vs recorded {want!r}")
    return out


@cache
def _projection_schedule(grid: tuple[float, ...]) -> tuple:
    """Use the capture rig's stimulus, keeping only its windows across takes."""
    import reference_rigs as rr
    _, parts = rr.tone_train(grid, 1.0, rr.SurgeRig.TONE_SETTLE_S, rr.SurgeRig.TONE_WINDOW_S)
    return tuple(parts)


def _validate_windows(meta: dict, frames: int, key: str) -> None:
    parts, freqs = meta.get("parts"), meta.get("freqs_hz")
    grid = rp._freqs()
    if (not isinstance(parts, list) or not isinstance(freqs, list)
            or len(parts) != len(grid) or len(freqs) != len(grid)):
        raise ProjectionError(f"{key}: expected one projection window per tone "
                              f"on the {len(grid)}-tone grid")
    schedule = _projection_schedule(tuple(grid))
    for i, (part, hz, step) in enumerate(zip(parts, freqs, schedule)):
        start_want, length_want, expected = step
        if not isinstance(part, list) or len(part) != 3:
            raise ProjectionError(f"{key}: malformed projection window {i}")
        start, length, freq = part
        if (type(start) is not int or type(length) is not int
                or start < 0 or length <= 0 or start + length > frames):
            raise ProjectionError(f"{key}: projection window {i} has start {start!r} "
                                  f"and length {length!r} for {frames} decoded frames")
        if (type(freq) not in (int, float) or not 0 < freq < rp.SR / 2
                or freq != hz or not math.isclose(freq, expected)):
            raise ProjectionError(f"{key}: projection window {i} does not match "
                                  f"the {expected:g} Hz tone")
        if (start, length) != (start_want, length_want):
            raise ProjectionError(f"{key}: projection window {i} for the {expected:g} Hz tone "
                                  f"is {(start, length)}, stimulus requires {(start_want, length_want)}")


def capture_curve(cond: str, amp: float, take: int, manifest=None, inject="") -> tuple:
    """(freqs, gain_db) of one capture, by the frozen reference's projection."""
    import audio_measure as am
    import reference_rigs as rr
    y, meta = load_capture(cond, amp, take, manifest, inject)
    key = clip_key(cond, amp, take)
    try:
        g = rr.SurgeRig.tone_project(y, meta["parts"], amp, key)
    except am.InsufficientEvidence as e:
        raise ProjectionError(f"{key}: unusable projection window: {e}") from e
    _bind_to_frozen_clip(cond, amp, key, g)
    return np.asarray(meta["freqs_hz"], dtype=np.float64), np.asarray(g, dtype=np.float64)


@cache
def _frozen_gain_db(cond: str) -> np.ndarray:
    import audio_measure as am
    import reference_rigs as rr
    clip = CONDITIONS[cond][1]
    try:
        y, _, meta = rp.load_clip(clip)
        _validate_windows(meta, len(y), clip)
        if meta.get("amp") != rp.PROBE_AMP:
            raise FrozenReferenceUnavailable(f"{clip}: expected frozen amplitude {rp.PROBE_AMP}")
        return rr.SurgeRig.tone_project(y, meta["parts"], rp.PROBE_AMP, clip)
    except (rp.Refused, am.InsufficientEvidence) as e:
        raise FrozenReferenceUnavailable(f"cannot anchor {cond} to {clip}: {e}") from e


def _bind_to_frozen_clip(cond: str, amp: float, key: str, g: np.ndarray) -> None:
    """Check the commanded level and cutoff against an independently filed clip."""
    frozen = _frozen_gain_db(cond)
    low_db = float(np.median(g[:4]))
    frozen_low_db = float(np.median(frozen[:4]))
    level_error = low_db - frozen_low_db
    if not math.isfinite(level_error) or abs(level_error) > LEVEL_ANCHOR_DB:
        raise LevelBindingError(
            f"{key}: low-band gain {low_db:.2f} dB re the commanded {amp:g} amplitude is "
            f"{level_error:+.2f} dB from the frozen {CONDITIONS[cond][1]} ({frozen_low_db:.2f} dB); "
            f"this recording was not made at that level")
    # Removing each curve's low-band gain isolates the cutoff from input level.
    shape_error = (g - low_db) - (frozen - frozen_low_db)
    rms_db = float(np.sqrt(np.mean(shape_error ** 2)))
    if not math.isfinite(rms_db) or rms_db > CONDITION_ANCHOR_DB:
        raise ConditionBindingError(
            f"{key}: cutoff response differs from frozen {CONDITIONS[cond][1]} by "
            f"{rms_db:.2f} dB RMS over {len(g)} tones (limit {CONDITION_ANCHOR_DB:g} dB)")


def verify() -> int:
    try:
        m = load_manifest()
    except Refused as e:
        print(f"REFUSED  {e}")
        return REFUSED
    expected = {clip_key(c, a, t) for c in CONDITIONS for a in AMPS for t in TAKES}
    clips = m.get("clips")
    if not isinstance(clips, dict) or not clips:
        print(f"REFUSED  the capture manifest {MANIFEST} lists no "
              "clip, so there is nothing to verify and no verdict")
        return REFUSED
    if set(clips) != expected:
        missing = sorted(expected - set(clips))
        extra = sorted(set(clips) - expected)
        print(f"REFUSED  the capture manifest {MANIFEST} covers "
              f"{len(clips)}/{len(expected)} expected clips (missing {missing[:4]}, "
              f"unexpected {extra[:4]}), so the capture set is incomplete")
        return REFUSED
    verified, unanchored, verified_or_anchored = {}, [], {}
    for key, meta in sorted(clips.items()):
        cond, tag, take = key.split("/")
        try:
            capture_curve(cond, float(tag[1:]), int(take[4:]), m)
            verified[key] = verified_or_anchored[key] = meta
        except (LevelBindingError, ConditionBindingError) as e:
            unanchored.append(e)
            verified_or_anchored[key] = meta     # reported after the cell-sharing check, which names the cause
        except (CaptureIdentityError, ProjectionError, FrozenReferenceUnavailable) as e:
            print(f"REFUSED  {e}")
            return REFUSED
        except Refused as e:
            print(f"FAIL     {e}")
    try:
        require_distinct_capture_cells(verified_or_anchored)
    except CaptureIdentityError as e:
        print(f"REFUSED  {e}")
        return REFUSED
    if unanchored:
        print(f"REFUSED  {unanchored[0]}")
        return REFUSED
    for key, meta in verified.items():
        print(f"ok       {key}  {meta['sha256'][:12]}")
    bad = len(clips) - len(verified)
    print(f"{len(verified)} verified, {bad} failed")
    return FAIL if bad else OK


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--capture", action="store_true")
    ap.add_argument("--workdir", default=None)
    ap.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--amp", type=float)
    ap.add_argument("--take", type=int)
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    try:
        if a.worker:
            worker(a.amp, a.take, pathlib.Path(a.out))
            return OK
        if a.capture:
            import tempfile
            work = pathlib.Path(a.workdir or tempfile.mkdtemp(prefix="f1-level-"))
            m = capture(work)
            print(f"\nwrote {MANIFEST.relative_to(ROOT)}: {len(m['clips'])} clips, "
                  f"{len(set(c['sha256'] for c in m['clips'].values()))} unique")
            for k, v in m["nominal_vs_frozen"].items():
                print(f"nominal {k}: bit_identical={v['bit_identical']} "
                      f"max_abs_diff={v['max_abs_diff']}")
            for k, v in m["take_to_take"].items():
                print(f"take-to-take {k}: bit_identical={v['bit_identical']} "
                      f"max_abs_diff={v['max_abs_diff']}")
            return OK
    except (Refused, rp.Refused) as e:
        print(f"REFUSED  {e}")
        return REFUSED
    return verify()


if __name__ == "__main__":
    sys.exit(main())
