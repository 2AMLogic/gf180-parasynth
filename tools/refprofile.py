#!/usr/bin/env python3
"""The frozen reference profile: reference audio rendered ONCE, cached, hashed,
and described in a file that is committed.

    tools/refprofile_restore.py         restore the exact committed audio archive
    tools/refprofile.py                 verify the cache against the profile
    tools/refprofile.py --list          what the profile holds
    tools/refprofile.py --render        re-render it (an explicit act, a visible diff)

WHY A PROFILE AND NOT A RENDER-ON-DEMAND
----------------------------------------
A reference that is re-rendered on demand is not a reference. It moves when the
plugin updates, when the host block rate changes, when a preset drifts -- and
it moves silently, because the number that comes out looks the same. Every
comparison made against it before the move is then a comparison against
something nobody can reconstruct.

So the reference side is rendered once and frozen:

  * the AUDIO is cached (`refprofile/cache/`, gitignored) and hashed
  * the HASHES, the plugin identity, every parameter the rig set, and the
    commit it was built at live in `refprofile/profile.json`, which IS
    committed and IS a hashed input (`tools/run_case.py`'s `DEPENDENCIES` and
    `MODEL_INPUTS`) -- editing anything in it is supposed to look like a new
    reference
  * the PROSE -- the rig's own qualification verdict, per-clip rationale,
    boilerplate readback captions -- lives in the sibling
    `refprofile/profile-notes.json`, which is committed and is deliberately
    NOT a hashed input. #129: a verdict string sitting inside `profile.json`
    meant correcting a factual error in it invalidated every measurement
    checked against that file's hash. `load_profile` merges the two back into
    one in-memory dict, so every reader still sees `why`/`verdict` where it
    always did; only what a *measurement* depends on is gated
  * `load_clip` reads the cache and REFUSES if it is absent or if its content
    hash is not the one in the profile. It never renders. Re-rendering is
    `--render` and nothing else, so it always produces a diff somebody reviews

This is the shape `refaudio/` already uses (index committed, audio fetched),
with one difference: this audio has no upstream to fetch from. It exists
because a plugin on an operator's machine produced it, and the profile is the
record of what that was.

THREE OUTCOMES, kept apart on purpose -- `tools/refaudio_fetch.py`'s convention
--------------------------------------------------------------------------
    exit 0  OK       every clip in the profile is on disk and hashes correctly
    exit 1  FAIL     a clip is there and is NOT what the profile describes
    exit 2  REFUSED  a precondition is unmet, so nothing was attempted -- no
                     cache at all, or (for --render) no plugin host on this box

REFUSED is not a failure of the profile and must never be read as one. Most
hosts in this fleet have neither the plugins nor `dawdreamer`; on those, every
case that depends on the profile is a stated no-verdict, which is the correct
answer and not a hole in the instrument.

WHAT IS AND IS NOT IN HERE, AND WHY
-----------------------------------
`--list` prints the qualification table. It has entries that say **no**, and
those are the load-bearing ones:

  * **Model D renders exact silence headlessly.** Measured here, not inherited:
    oscillator 1 on at full level with the filter wide open, and with the
    filter self-oscillating, both produce a buffer whose peak is 0.0. Moog's
    own Model D is therefore NOT in this profile and cannot be the cross-check
    the Mono cases name.
  * **Mini V3's Range control defaults an octave down.** Measured: MIDI note
    48 sounds at 65.42 Hz, exactly half of 130.81 Hz, until parameter 45 is
    written. `reference_rigs.MiniV3Rig.osc_tone` already writes it; anything
    else driving that plugin has to as well.
  * **Surge renames parameters 259-267 by oscillator type** and dawdreamer
    keeps reporting the Classic oscillator's names, so only the readback can
    tell them apart. The rig pins them by readback; this profile records the
    readback it was built at, so a Surge update that moves them is a diff and
    not a silent change of what "the reference" means. The names are not even
    stable within one session: 259/260/264/265 report their Audio In names
    after the first clip render (#231). Since #233 `--render` re-reads every
    pin after EVERY clip and accepts exactly that rename, readback enforced;
    profiles built before it made no post-render check (`post_render_checked`).

THE ESTIMATOR FLOOR, AND WHY THE PROBE LEVEL IS WHAT IT IS
----------------------------------------------------------
Issue #92: a published floor that was not actually constant withdrew a whole
column of #61. So the floor here is a MEASURED window, quoted with the
measurement, and the profile refuses to be built outside it.

Surge XT's Huovilainen ladder scales its `tanh` argument by `thermal = 1/70`,
so it is linear over every level tested: its corner, plateau, peak and slope
at 250 Hz are identical to two decimal places at -60, -36 and -12 dBFS. Our
fixed-point ladder is not, in both directions:

    input      our corner at res 0      our corner at res 1.20 (resonant)
    -60 dBFS        --                   55.7 Hz   (quantisation noise)
    -36 dBFS        --                  282.6 Hz
    -24 dBFS      125.2 Hz                --
    -18 dBFS      124.3 Hz                --
    -12 dBFS      117.8 Hz              361.2 Hz
     -6 dBFS      105.0 Hz                --

Below about -24 dBFS the stepped-tone probe on our 16-bit ladder is reading
truncation noise -- at -60 dBFS `slope_db_oct` refuses every resonant row and
the corner moves by 300 Hz. Above -12 dBFS our own saturation moves the corner
(105 Hz at -6, against 125 Hz small-signal). **-12 dBFS is the only level
inside the window at every resonance in the grid**, and it is also the level
`reference_compare.response_curve` has probed at since #87, so it is not a
level chosen after seeing an answer.

That window is a property of OUR side, and it is stated here because it bounds
what the reference can be compared against -- not because the reference has it.
"""
from __future__ import annotations

import argparse
import copy
import datetime
import hashlib
import json
import os
import pathlib
import plistlib
import subprocess
import sys

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "model"))
sys.path.insert(0, str(ROOT / "audition"))
sys.path.insert(0, str(ROOT / "tools"))

# ONE implementation of "is this audio made of numbers", shared with every other
# boundary (#134). `audio_measure` imports nothing but `math` and `numpy`, so
# this costs a reader of the profile nothing.
import audio_measure as am                                          # noqa: E402
import refusal
import manifest                                                     # noqa: E402
import run_all                                                      # noqa: E402

PROFILE_DIR = ROOT / "refprofile"
PROFILE_JSON = PROFILE_DIR / "profile.json"
#: The prose sibling (#129). Never named in `tools/run_case.py`'s
#: `DEPENDENCIES` or `MODEL_INPUTS` -- that absence IS the fix. Computed next
#: to whatever `PROFILE_JSON` resolves to (not hardcoded off `PROFILE_DIR`), so
#: a monkeypatched `PROFILE_JSON` in a test or a `--render --out` carries its
#: notes sibling with it.
def notes_path_for(profile_json: pathlib.Path) -> pathlib.Path:
    return profile_json.with_name(profile_json.stem + "-notes.json")


CACHE = PROFILE_DIR / "cache"
SCHEMA = "refprofile/1"
SCHEMA_NOTES = "refprofile-notes/1"

#: Keys that are commentary, not evidence: correctable prose that explains or
#: judges what the evidence next to it means. Never grown ad hoc -- a future
#: free-text key belongs in one of these three tables, not as a fourth split
#: point, so `split_profile`/`merge_notes` stay each other's exact inverse.
#: `capability_why` is prose for the same reason `why` is, one axis down: a
#: per-capability verdict is evidence (a bool or a None) and the sentence that
#: says WHICH MEASUREMENT produced it is commentary. #136 added it here on
#: purpose rather than nesting the sentence inside the `capabilities` map --
#: `split_profile` pops TOP-LEVEL keys only, so a `why` nested one level down
#: would ride into `profile.json` and reintroduce #129's defect (correcting a
#: sentence invalidates every measurement hashed against that file) at the
#: capability level.
RIG_PROSE_KEYS = ("why", "verdict_source", "capability_why")
DISQUALIFIED_PROSE_KEYS = ("verdict",)
CLIP_PROSE_KEYS = ("why", "readback_note", "stimulus", "parts_note")

OK, FAIL, REFUSED = 0, 1, 2


class Refused(refusal.Refused, Exception):
    """A precondition of the apparatus failed. REFUSED is a first-class
    outcome here, distinct from pass and from fail."""


class NotQualified(Refused):
    """The one refusal from `require_capability` that IS an answer: the
    capability was measured, and the answer is no.

    Everything else it refuses on is a question it cannot answer -- a rig it
    does not know, a host the verdict is not scoped to, a capability nobody
    has defined or measured -- and a handler that books those as a FAILED
    verdict publishes a measurement that was never taken (#1873, the shape
    #1854 was filed for). The split is at the type so a handler never has to
    read the message to tell a verdict from a gap. `except Refused` still
    catches this, so `run_case.capability_refusal` and every other handler
    that wants the refusal's WORDS is unchanged."""


def _rel(p) -> str:
    """A path for a human, and one that CANNOT raise. `relative_to` throws for
    anything outside the repository, and every use of it here is inside a
    REFUSAL message -- a formatter that raises turns a stated refusal into a
    traceback, which is the one thing a refusal must never become."""
    p = pathlib.Path(p)
    try:
        return str(p.relative_to(ROOT))
    except ValueError:
        return str(p)


# ===========================================================================
# 1. What is frozen. This table is the profile's source; `--render` executes it
#    and writes the hashes, and nothing else may write into the cache.
# ===========================================================================
SR = 48000

#: The probe level, in dBFS, and the one number in this file that a later
#: change would invalidate every clip over. See the module docstring: it is the
#: level `reference_compare.response_curve` has used since #87 and the only one
#: inside our own side's measured window at every resonance.
PROBE_AMP = 0.25
PROBE_LEVEL_DBFS = -12.04

#: The stepped-tone grid, taken from `reference_compare.FREQS` rather than
#: copied, so the profile and the study cannot drift apart.
def _freqs():
    import reference_compare as rc
    return [float(f) for f in rc.FREQS]


#: The nominal cutoff the First-32 filter cases state. "Verified by
#: measurement" is their own wording: what the profile freezes is the audio,
#: and the corner is read off it.
CUT_HZ = 250.0

#: The OTHER cutoff regions the Filters cases state, in Hz. `docs/scorecard/
#: cases.csv` names three for the cutoff-response family -- "nominal cutoff
#: region 250 Hz / 1000 Hz / 4000 Hz, verified by measurement" -- and the
#: profile froze only the first, which is what `run_case.py`'s twenty
#: `out of scope for this reference profile` entries were about.
#:
#: Only resonance ZERO is rendered at the new regions, and that is a deliberate
#: limit rather than an oversight: F1B and F1C are the only cases these clips
#: can be read by. F2B/F2C want a resonance ladder and are blocked on a
#: matched-drive DEFINITION (see run_case.NOT_RUN["F2A"]), not on audio, so
#: freezing eighteen more ladder clips here would freeze audio no case can
#: consume and would move every consumer's profile hash to do it. Whoever
#: writes that definition renders the ladder the definition asks for.
CUT_REGIONS_HZ = (1000.0, 4000.0)

#: Wide open, for the passband insertion loss the cases call "low-band gain".
#: A gain against the SAME device with its filter out of the way is a ratio
#: inside one instrument; a plateau in dBFS compared across two instruments is
#: a level mismatch wearing a measurement's clothes.
CUT_OPEN_HZ = 20000.0

#: Surge's own resonance grid, from `reference_compare.RES_GRID`, plus its
#: zero. Resonance controls are NOT commensurable between devices and nothing
#: here averages across them; the grid is frozen so the trajectory can be
#: re-read from the same audio later.
def _res_ladder():
    import reference_compare as rc
    return [0.0] + list(rc.RES_GRID["surge"])


def clip_specs() -> list[dict]:
    """Every clip in the profile, as data. One entry, one cached WAV."""
    fr = _freqs()
    specs = [
        dict(clip_id="surge-type2/lp-open20k-res0.00", rig="surge-type2", kind="tone_train",
             cut_hz=CUT_OPEN_HZ, res=0.0, amp=PROBE_AMP, freqs=fr,
             why="the filter effectively out of the way: the passband reference "
                 "that makes 'low-band gain' a ratio inside one instrument"),
    ]
    for res in _res_ladder():
        specs.append(dict(
            clip_id=f"surge-type2/lp-cut{CUT_HZ:.0f}-res{res:.2f}", rig="surge-type2",
            kind="tone_train", cut_hz=CUT_HZ, res=res, amp=PROBE_AMP, freqs=fr,
            why=("the cutoff-response anchor: resonance zero, the setting F1A states"
                 if res == 0.0 else
                 "one rung of Surge's own resonance ladder at the same cutoff")))
    # The drive clips. They are frozen because the audio is cheap and the next
    # agent should not have to re-render it -- NOT because F3A can be scored off
    # them. See `tools/run_case.py`'s NOT_RUN entry for why it cannot.
    for lv in (-12.0, -6.0, 0.0):
        specs.append(dict(
            clip_id=f"surge-type2/drive-100hz-cut{CUT_HZ:.0f}-res0.50-in{lv:+.0f}dbfs",
            rig="surge-type2", kind="drive_tone", cut_hz=CUT_HZ, res=0.5,
            f_in=100.0, amp=float(10 ** (lv / 20.0)), level_dbfs=lv,
            why="a steady 100 Hz tone into the filter at a stated input level"))
    # APPENDED, not interleaved with the 250 Hz block above. The fourteen
    # original clips keep their identity and their render ORDER, so a re-render
    # on any host reproduces their committed sha256 or does not -- which is the
    # control that says this host's rig is the one that built the profile.
    # Grouping the regions together would read better and would throw that
    # control away on the same commit that needed it.
    for cut in CUT_REGIONS_HZ:
        specs.append(dict(
            clip_id=f"surge-type2/lp-cut{cut:.0f}-res0.00", rig="surge-type2",
            kind="tone_train", cut_hz=cut, res=0.0, amp=PROBE_AMP, freqs=fr,
            why=f"the cutoff-response anchor for the {cut:.0f} Hz region, at the "
                f"resonance zero F1B and F1C state"))
    return specs


#: The capability axis of a verdict (#136). A capability is one thing a
#: reference rig can be TRUSTED TO DELIVER, and it is deliberately a property of
#: the rig as an instrument rather than of a case or of a measurement:
#:
#:   pitch              the rig sounds the note that was commanded. Mini V3's
#:                      Range default and Model D's default patch both answer a
#:                      commanded note an octave down, so this is a real axis and
#:                      not a formality.
#:   waveform           WHICH waveform the rig is producing is identifiable from
#:                      its output -- never from what was requested. The rig
#:                      asked Surge for a saw and a study published a 50 % pulse.
#:   sustained_filter   the rig's cutoff and resonance can be put at a stated
#:                      operating point and HELD there for a whole record, so a
#:                      sustained response can be read off it. Commanded in Hz
#:                      with readback (Surge) or calibrated against the rig's own
#:                      self-oscillation (Mini V3) both qualify; a bare 0..1 knob
#:                      with neither does not.
#:   envelope_timing    a COMMANDED envelope time -- attack/decay/release in
#:                      seconds -- is honoured and readable, so our envelope can
#:                      be compared against a KNOWN one.
#:
#:                      **This is not the same thing as measuring an envelope off
#:                      a record, and the difference is the whole of #136.**
#:                      M1A/M5A/M5B compare our envelope against the measured
#:                      envelope of a FROZEN Mini V3 recording
#:                      (`envelope_calibration_source` in their provenance reads
#:                      "frozen M5A Mini V3 measurements"), which needs no
#:                      knob-to-time mapping at all and is why those cases run
#:                      today. A case needs THIS capability only when it requires
#:                      the reference to be AT a stated envelope setting.
#:   pitch_causality    commanding +N semitones moves the MEASURED pitch to the
#:                      ratio it should (#137). Distinct from `pitch`: a rig an
#:                      octave down at every note still doubles correctly, and a
#:                      rig whose pitch command does nothing still plays the right
#:                      note at the base.
#:   filter_causality   commanding the cutoff measurably moves the spectrum,
#:                      monotonically, by a stated amount (#137).
#:
#: The last two are here because #137's causality checks are per-(rig,
#: capability) facts of exactly this shape -- "Mini V3's pitch causality holds,
#: its envelope timing is unmeasured" -- so the axis accommodates them rather
#: than being re-cut when they land. `model/rig_qualification.qualify_voice`
#: already runs both as named checks; nothing has run that battery on a
#: dawdreamer-hosted rig yet, which is why both read `None` for Surge and
#: Mini V3 instead of being inferred from the checks' existence.
CAPABILITIES = ("pitch", "waveform", "sustained_filter", "envelope_timing",
                "pitch_causality", "filter_causality")


#: Rigs this profile knows about, and the verdict on each. A rig that is not
#: qualified is named here with the measurement that disqualified it, because
#: "we did not use Model D" and "Model D cannot be used" are different facts
#: and only one of them tells the next person not to try.
#:
#: **EVERY VERDICT IS SCOPED TO A HOST, and that is a finding and not a
#: formality (#123).** On one machine, with one set of binaries, at one note:
#:
#:                  pedalboard                  dawdreamer 0.9.0
#:   Model D        peak 1.000000  SOUND        peak 0.0  SILENT
#:   Mini V3        peak 0.000000  SILENT       sounds
#:
#: So a key here names a (rig, host) pair -- `modeld` is the dawdreamer-hosted
#: Model D and `modeld-pedalboard` is the pedalboard-hosted one -- and the
#: `host` field says which. The two entries are SEPARATE VERDICTS and neither
#: replaces the other: overwriting the dawdreamer entry with the pedalboard
#: result would erase the measurement that says this plugin renders silence
#: under the host the rest of this profile was built with.
#:
#: `why` text that predates host scoping said "renders exact silence headlessly"
#: with no host named. The wording below is host-scoped, and so is
#: `disqualification_probe`'s `modeld` verdict; `tools/run_case.py`'s own
#: NOT_RUN prose already named the host. The committed `refprofile/profile.json`
#: carried the unscoped sentence for a while after this table was fixed,
#: because it was a hashed input and correcting a prose string there meant
#: re-rendering or invalidating every measurement checked against its hash
#: (#129). #129 split the prose into `refprofile/profile-notes.json`, which is
#: not hashed, and corrected the stale sentence there.
#:
#: **AND EVERY VERDICT IS ALSO SCOPED TO A CAPABILITY (#136).** This table used
#: to carry one boolean per rig, and the comment that stood here said a
#: capability map was "a separate, smaller change". It was -- and leaving it
#: undone cost 32 cases. #122 asserted that Mini V3's uncalibrated envelope
#: knobs block every Mono case, because a single boolean forces the MOST
#: RESTRICTIVE capability to gate all the others. An oscillator-waveform
#: comparison and a sustained-filter comparison need no envelope timing at all,
#: and both were parked behind a calibration they do not depend on.
#:
#: So the key is now **(rig, host, capability)**. `qualified` survives as the
#: conservative AND -- "may this rig's clips be frozen into the profile, full
#: stop" -- and `capabilities` is what a caller should ask when it knows what it
#: actually needs. `verdict_for(rig, host, capability=...)`,
#: `capability_verdict` and `require_capability` are the accessors; a refusal
#: from them names the capability, not just the rig.
#:
#: Each capability is `True` / `False` / `None` and the three are NOT
#: interchangeable, exactly as at the rig level: `None` is "nothing in this
#: repository has measured it", `False` is "measured and rejected". Collapsing
#: them is the mistake #123 fixed at the rig level, and a capability map is a
#: fresh chance to make it one level down.
#:
#: Entries here are not guesses. Every `True` and every `False` names the
#: measurement in `capability_why`, and the honest answer for a capability
#: nobody has probed is `None` even where the plugin would obviously pass --
#: Surge's `pitch` is `None` because nothing here has read Surge's fundamental
#: against a commanded note, while Mini V3's is `True` because its Range
#: default was BROKEN and somebody therefore had to measure it (MIDI 48 at
#: 65.42 Hz, exactly half of 130.81). That asymmetry is informative and it is
#: the shape of this table: what is recorded is what was measured.
RIG_VERDICTS = {
    "surge-type2": dict(
        qualified=True, host="dawdreamer",
        builder="reference_rigs.SurgeRig(subtype='Type 2')",
        why="Surge XT is open source and its LP Vintage Ladder subtype Type 2 is "
            "sst-filters' VintageLadder::Huov -- Huovilainen's DAFx-04 model, the "
            "same paper DR 0001 implements. It is the only reference here whose "
            "cutoff is commanded in Hz and reads back in Hz.",
        capabilities=dict(
            pitch=None, waveform=True, sustained_filter=True,
            envelope_timing=None, pitch_causality=None, filter_causality=True),
        capability_why=dict(
            pitch="NOT MEASURED HERE, and None rather than True for that reason "
                  "alone. Surge's note is a MIDI note and nothing in this "
                  "repository has read its fundamental back against a commanded "
                  "one -- every clip this profile freezes from Surge drives the "
                  "filter through the Audio In oscillator, where the note is not "
                  "the thing under test. `SurgeRig.osc_tone` can produce the "
                  "stimulus; nobody has pointed `rig_qualification.check_pitch` "
                  "at it.",
            waveform="MEASURED, and enforced by readback. `SurgeRig.select_osc` "
                     "refuses unless the plugin agrees which oscillator is "
                     "selected AND its Shape/Width read the values the mapping "
                     "was measured at -- the check that caught index 265 "
                     "renaming from 'Unison Voices' to the Audio In high cut, "
                     "and the one whose absence let a 'square' publish with h2 "
                     "at +79.6 dB.",
            sustained_filter="MEASURED, and it is the capability this rig is in "
                             "the profile for. Cutoff is commanded in Hz and "
                             "reads back in Hz, and the frozen tone_train clips "
                             "hold the response at three cutoff regions "
                             "(CUT_REGIONS_HZ) at a stated input level.",
            envelope_timing="NOT MEASURED. Surge's envelope times ARE in units "
                            "and would read back, so this is very likely "
                            "answerable -- but no clip here exercises it and no "
                            "calibration has been run, so the entry is None. "
                            "'Probably fine' is not a verdict.",
            pitch_causality="NOT MEASURED. "
                            "`_Plugin.qualify` now runs the `qualify_voice` "
                            "battery (#137) through `SurgeRig.render_note`, "
                            "but no run on a host with Surge XT + dawdreamer "
                            "has recorded a verdict yet, so the entry stays "
                            "None. Surge's oscillator is Audio In: the pitch "
                            "is the host-fed saw, so this tests the input "
                            "path, not MIDI transposition.",
            filter_causality="MEASURED, by the frozen clips rather than by "
                             "`check_filter_causality`: CUT_REGIONS_HZ freezes "
                             "the response at 250 / 1000 / 4000 Hz commanded and "
                             "the corner tracks the command across all three "
                             "(F1A/F1B/F1C read it). That is the same claim the "
                             "centroid-monotonicity check makes, taken off audio "
                             "this profile commits.")),
    "modeld": dict(
        qualified=False, host="dawdreamer",
        builder="reference_rigs.ModelDRig()",
        why="renders exact silence UNDER DAWDREAMER 0.9.0 -- measured, see "
            "`--render`'s disqualification probe. The rig BUILDS (its pins hold); "
            "it produces no audio under this host, so nothing downstream of it "
            "can be a reference. This verdict is about the (plugin, host) pair "
            "and not about the plugin: see `modeld-pedalboard`.",
        capabilities=dict(
            pitch=False, waveform=False, sustained_filter=False,
            envelope_timing=False, pitch_causality=False, filter_causality=False),
        capability_why={c: "False for every capability, and MEASURED rather than "
                           "inferred: under dawdreamer 0.9.0 this bundle renders "
                           "a buffer whose peak is exactly 0.0, with oscillator 1 "
                           "on at full level and the filter wide open, and again "
                           "with the filter self-oscillating. An apparatus that "
                           "returns no signal answers no question, so a "
                           "capability-scoped query must not be able to resurrect "
                           "it -- which is why each entry is written out as a "
                           "measured False and not left None."
                        for c in CAPABILITIES}),
    "modeld-pedalboard": dict(
        qualified=None, host="pedalboard",
        builder="reference_rigs.ModelDPedalboardRig()",
        why="NOT SILENT under pedalboard -- peak 1.000, 8.57 % of samples at the "
            "rail, strongest partial 131.00 Hz for a commanded MIDI 60 (261.63 Hz, "
            "so an octave down). Both of those disqualify the DEFAULT PATCH, and "
            "the rig exists to try to correct them through Model D's own "
            "parameters and measure whether it worked: it sweeps Osc 1 Range and "
            "selects the position that sounds the commanded note, and steps the "
            "master volume to the loudest setting with zero samples at the rail. "
            "`qualified` is None because no operator has run it on a machine with "
            "the bundle yet -- see docs/pedalboard-rig.md. None is NOT false: "
            "'this rig has no verdict' and 'this rig cannot be used' are "
            "different facts, and writing either one as the other is what #123 "
            "was about. Run tools/qualify_modeld_pedalboard.py to fill it in. "
            "WHAT IS MISSING NARROWED ON 2026-09-30: the HOST is no longer part "
            "of it. `pedalboard` 0.9.25 installs cleanly from a wheel on Linux / "
            "CPython 3.12 into an isolated venv, the rig's whole API surface has "
            "been read against that install and holds, and both suites (117 "
            "cases) pass with it importable. The refusal on this fleet is now "
            "'Moog Model D is not installed at ...', not 'no pedalboard on this "
            "machine'. The one remaining blocker is the licensed Model D binary, "
            "which no venv produces -- so this stays None, and it stays None "
            "rather than False for the same reason as before: nothing has "
            "measured the plugin.",
        verdict_source="docs/pedalboard-rig.md",
        capabilities={c: None for c in CAPABILITIES},
        capability_why={c: "None, like the rig-level verdict and for the same "
                           "reason: no operator has run this rig on a machine "
                           "with the licensed Model D bundle, so nothing has "
                           "measured ANY capability of it. The default patch's "
                           "two measured defects (peak 1.000 with 8.57 % of "
                           "samples at the rail, and 131.00 Hz for a commanded "
                           "261.63 Hz) are facts about the DEFAULT PATCH, which "
                           "this rig exists to correct through Model D's own "
                           "parameters and then measure. Writing them in here as "
                           "capability Falses would publish a rejection of the "
                           "corrected rig that nobody has measured."
                        for c in CAPABILITIES}),
    "miniv3": dict(
        qualified=False, host="dawdreamer",
        builder="reference_rigs.MiniV3Rig()",
        why="the rig qualifies and makes sound under dawdreamer (it is SILENT "
            "under pedalboard -- the exact reverse of Model D), but every "
            "parameter is a bare 0..1 with no units and no readback. Its cutoff "
            "can be calibrated "
            "against its own self-oscillation (reference_compare.calibrate_knob); "
            "its ENVELOPE knobs cannot -- nothing in this repository maps a Mini "
            "V3 envelope knob to a time, so a Mini V3 patch frozen AT A STATED "
            "ENVELOPE SETTING would compare our envelope against an arbitrary "
            "knob position and report the difference as a result. `qualified` is "
            "False on that basis and on that basis ONLY -- see `capabilities`. "
            "This sentence used to end 'The Mono cases require envelope timing', "
            "which was the wrong assertion #136 is a postmortem of: it is false "
            "of M5C/M5D (Pitch; harmonic shape; foldback energy -- no envelope "
            "term at all) and it is the wrong reading of M1A/M5A/M5B, which "
            "compare against the MEASURED envelope of a frozen Mini V3 recording "
            "and need no knob-to-time mapping. One restrictive capability was "
            "gating three that hold.",
        capabilities=dict(
            pitch=True, waveform=True, sustained_filter=True,
            envelope_timing=False, pitch_causality=None, filter_causality=None),
        capability_why=dict(
            pitch="MEASURED, and measured because it was BROKEN: Range Osc1 "
                  "defaults to the Model D's sub-audio 'Low' position, so MIDI 48 "
                  "sounded at 65.42 Hz, exactly half of 130.81 Hz. "
                  "`MiniV3Rig.osc_tone` writes parameter 45 to 0.575 ('8\\'') and "
                  "the commanded note then sounds. The defect, the number and the "
                  "correction are all on the record; this is the best-evidenced "
                  "entry in the table.",
            waveform="MEASURED from the record. `MiniV3Rig.WAVES` selects the "
                     "Model D's six panel waveforms by parameter 48, and the "
                     "frozen M5A/M5B reference is classified from its own audio "
                     "-- `run_case.mono_reference_pulse_mapping` reads it as "
                     "'pulse:47.9%' (pinned in tools/test_run_case.py), not as "
                     "whatever the patch asked for.",
            sustained_filter="MEASURED, by calibration rather than by readback. "
                             "The cutoff knob is a bare 0..1 with no units, and "
                             "`reference_compare.calibrate_knob` bisects it "
                             "against the rig's OWN self-oscillation to put a "
                             "stated frequency on it; M5A/M5B carry the result as "
                             "`cutoff_calibration` in their diagnostics. The "
                             "knob's taper between calibrated points is unknown "
                             "and is reported, never assumed -- which is why this "
                             "capability is `sustained_filter` and not 'cutoff "
                             "accuracy'.",
            envelope_timing="MEASURED ABSENT, and this is the one that disqualifies "
                            "the rig overall. VCF and VCA attack/decay/sustain are "
                            "parameters 26-31, each a bare 0..1 with no units and "
                            "no readback, and nothing in this repository maps any "
                            "of them to a time. There is no bisection to run "
                            "either: self-oscillation gives the cutoff knob a "
                            "frequency to aim at and no envelope knob has an "
                            "equivalent. A number published against a commanded "
                            "Mini V3 envelope time would be a number about a knob "
                            "position.",
            pitch_causality="NOT MEASURED. `_Plugin.qualify` now runs the "
                            "`qualify_voice` battery on this rig (#137, "
                            "`MiniV3Rig.render_note`), but no run on a host "
                            "with Mini V3 + dawdreamer has recorded a verdict "
                            "yet, so the entry stays None.",
            filter_causality="NOT MEASURED as the monotonicity check states it. "
                             "`calibrate_knob` converging at all is weak evidence "
                             "that the knob does something, and weak evidence of a "
                             "related claim is not this claim: the check asks for "
                             "a monotonic centroid across a stated knob grid. It is "
                             "now wired into `_Plugin.qualify` (#137, "
                             "`MiniV3Rig.render_cutoff`) and has not been run "
                             "on a host with the plugin.")),
    "diva": dict(
        qualified=False, host="dawdreamer",
        builder="reference_rigs.DivaRig()",
        why="found running unlicensed and inserting clicks (docs/reference-integrity.md "
            "section 1); it is also a general analogue-modelling synth rather than a "
            "Minimoog emulation, and is excluded from the oscillator study for that "
            "reason already.",
        capabilities={c: False for c in CAPABILITIES},
        capability_why={c: "False for every capability. The disqualification is at "
                           "the INTEGRITY level, not the capability level: this "
                           "plugin was found running unlicensed and inserting "
                           "clicks into its own output "
                           "(docs/reference-integrity.md section 1), so every "
                           "measurement taken through it is a measurement of an "
                           "instrument in an undeclared state. Nothing it answers "
                           "is evidence, which is a stronger statement than any "
                           "per-capability gap and is written across all of them so "
                           "no capability-scoped query can route around it."
                        for c in CAPABILITIES}),
}


def verdict_for(rig: str, host: str, capability: str | None = None) -> dict:
    """The verdict for one (rig, host) pair -- or one (rig, host, capability)
    triple -- or a REFUSAL.

    Reading `RIG_VERDICTS[rig]` and using it under whatever host happens to be
    loaded is the mistake #123 found: `modeld`'s verdict is about dawdreamer and
    says nothing about the same bundle under pedalboard. This accessor makes the
    host part of the lookup, so a caller cannot forget it.

    `capability` makes the same move on the axis #136 found. With it, the
    returned dict's `qualified` is the verdict FOR THAT CAPABILITY -- which is
    what a caller that knows what it needs should branch on -- and the rig-level
    AND is preserved as `rig_qualified` rather than overwritten. Asking for a
    capability this rig has no entry for is a REFUSAL and never a False: "we did
    not record it" and "we measured it and it is unusable" are the two facts
    this whole table exists to keep apart."""
    v = RIG_VERDICTS.get(rig)
    if v is None:
        raise Refused(f"{rig!r} is not a rig this profile knows about "
                      f"({', '.join(sorted(RIG_VERDICTS))})")
    if v.get("host") != host:
        raise Refused(
            f"{rig!r}'s verdict is scoped to host {v.get('host')!r} and was asked "
            f"for under {host!r}. A verdict measured under one host is not "
            f"evidence about another: Model D renders silence under dawdreamer "
            f"0.9.0 and peak 1.000 under pedalboard (#123). Re-derive it, or use "
            f"the rig whose host matches")
    out = dict(v)
    if capability is None:
        return out
    if capability not in CAPABILITIES:
        raise Refused(
            f"{capability!r} is not a capability this profile knows about "
            f"({', '.join(CAPABILITIES)}). A capability nobody has defined cannot "
            f"be qualified for: add it to CAPABILITIES with what it means and what "
            f"would measure it, and give every rig an entry")
    caps = out.get("capabilities") or {}
    if capability not in caps:
        raise Refused(
            f"{rig!r} under {host!r} has NO RECORDED VERDICT for {capability!r}. "
            f"That is a refusal and not a False: nothing has measured this rig's "
            f"{capability}, so there is no verdict to report. It records "
            f"{', '.join(sorted(caps)) or '(nothing)'}")
    out["rig_qualified"] = out.get("qualified")
    out["capability"] = capability
    out["qualified"] = caps[capability]
    out["why"] = (out.get("capability_why") or {}).get(capability, out.get("why", ""))
    return out


def capability_verdict(rig: str, host: str, capability: str):
    """`True` / `False` / `None` for one (rig, host, capability) triple, or a
    REFUSAL if the triple is not recorded. The three-state value is returned as
    itself -- a caller that wants a boolean has to decide what to do with
    "nobody measured it", which is the decision this returns rather than makes."""
    return verdict_for(rig, host, capability)["qualified"]


def require_capability(rig: str, host: str, capability: str) -> dict:
    """The verdict for one (rig, host, capability), or a REFUSAL THAT NAMES THE
    CAPABILITY.

    #136's item 3, and the reason it is a function rather than a convention: a
    refusal that says "Mini V3 is not qualified" sends the reader to look for a
    missing qualification run, and the true statement -- "Mini V3 is not
    qualified for envelope timing; it IS qualified for pitch, waveform and
    sustained filter" -- sends them to the one calibration that is actually
    missing. The first wording parked 32 cases.

    The refusal has two types, and the difference is the caller's exit code
    (`capability_pack`): `NotQualified` when the capability was MEASURED and
    rejected -- a verdict, which a gate may FAIL on -- and plain `Refused`
    when there is no verdict to report, which a gate must REFUSE on and never
    FAIL."""
    v = verdict_for(rig, host, capability)
    q = v["qualified"]
    if q is True:
        return v
    state = ("is NOT QUALIFIED for" if q is False
             else "has NO VERDICT for (nobody has measured it)")
    ok = [c for c in CAPABILITIES
          if (v.get("capabilities") or {}).get(c) is True]
    msg = (f"{rig} under {host} {state} {capability}. "
           f"It IS qualified for: {', '.join(ok) or '(nothing)'}. "
           f"Why: {v.get('why') or '(no reason recorded)'}")
    if q is False:
        raise NotQualified(msg)
    raise Refused(msg)


def qualified_rigs(host: str | None = None, capability: str | None = None) -> list:
    """Rig names whose verdict is `qualified is True` -- never the ones whose
    verdict is None. A rig nobody has qualified yet is not a qualified rig, and
    `None or False` collapsing to "not usable" is the same conflation in the
    other direction.

    With `capability`, the question becomes "which rigs are qualified for THIS"
    and **the rig-level `qualified` flag is deliberately not consulted**. That
    is the whole point of #136: Mini V3's rig-level verdict is False because of
    envelope timing alone, and `qualified_rigs(capability="waveform")` must
    include it or the capability map has bought nothing. A rig disqualified at
    the apparatus level cannot slip through, because its capability entries are
    written out as measured Falses (`modeld`, `diva`) rather than left blank."""
    if capability is not None and capability not in CAPABILITIES:
        raise Refused(f"{capability!r} is not a capability this profile knows "
                      f"about ({', '.join(CAPABILITIES)})")
    out = []
    for n, v in sorted(RIG_VERDICTS.items()):
        if host is not None and v.get("host") != host:
            continue
        if capability is None:
            if v.get("qualified") is True:
                out.append(n)
        elif (v.get("capabilities") or {}).get(capability) is True:
            out.append(n)
    return out


def capability_matrix() -> list:
    """`--capabilities`' rows: one per rig, in the `CAPABILITIES` column order.
    Rendered through `verdict_word`, so a `None` prints as "no verdict" and
    never as "NO" -- the renderer defect that leaked #123's whole point straight
    back out, one axis down."""
    rows = []
    for name, v in sorted(RIG_VERDICTS.items()):
        caps = v.get("capabilities") or {}
        rows.append({
            "rig": name, "host": v.get("host"),
            "rig_qualified": v.get("qualified"),
            "capabilities": {c: caps.get(c, "unrecorded") for c in CAPABILITIES},
        })
    return rows


#: The three words `--list` may print in the `qualified` column, and there are
#: THREE of them for the same reason `qualified_rigs` exists.
#:
#: **`--list` used to print `"yes" if r.get("qualified") else "NO"`**, so the
#: moment a `qualified: None` entry existed the table would have announced
#: "NO" -- the tool stating a rejection nobody measured, in the one place a
#: reader goes to find out what this profile rejects. Found by review on the
#: same change that introduced the `None`; it is the whole point of that change
#: leaking straight back out through the renderer.
VERDICT_WORDS = {True: "yes", False: "NO", None: "no verdict"}


def verdict_word(qualified) -> str:
    """The word for one `qualified` value. Anything that is not exactly True,
    False or None is `?`, never one of the three: a renderer that maps an
    unexpected value onto a verdict is how a verdict gets invented."""
    return VERDICT_WORDS.get(qualified, "?") if isinstance(qualified, (bool, type(None))) \
        else "?"


#: The LEVEL a clip must clear to be frozen, and to be read back afterwards.
#: Issue #481.
#:
#: This is deliberately NOT `rig_qualification.SILENCE_FLOOR` (1e-9,
#: `audio_measure.is_silent`'s default), which answers a different question:
#: "did the host hand back zeros". A clip peaking at 1e-7 answers that with
#: *no* -- and is still 140 dB below `PROBE_LEVEL_DBFS`, the level every
#: consumer of this profile reads these clips at. It hashes correctly, so the
#: profile describes it exactly; it is not silent; and every number measured
#: off it would be the path's own truncation noise, carrying this profile's
#: provenance block. Unusable is not the same as absent, and until #481 the
#: only gate here answered the absent question.
#:
#: The value is the prior art's corpus gate, `max_val_05 < 1e-6` (quoted from
#: issue #125 -- second-hand, see `model/rig_qualification.py`'s docstring for
#: why). That comparison found our numbers stricter than the prior art's
#: everywhere except here, and here the prior art is right, because here it is
#: the same question: is this audio worth keeping at all?
#:
#: It is a flat floor and NOT `rig_qualification.check_level`'s window, which
#: would be the richer check and is the wrong one. That window's `PEAK_MIN` is
#: 0.05 and the quietest clip in the committed profile
#: (`surge-type2/drive-100hz-cut250-res0.50-in-12dbfs`) peaks at 0.0357 BY
#: DESIGN -- it is the clip driven at -12 dBFS. Gating on that window would
#: refuse a clip the profile exists to hold, i.e. an unsatisfiable gate, which
#: CLAUDE.md is explicit is worse than no gate at all.
LEVEL_FLOOR = 1e-6

#: `audio_measure.is_silent`'s default, and `rig_qualification.SILENCE_FLOOR`.
#: `LEVEL_FLOOR` above subsumes it as a gate; this is kept so the refusal can
#: still tell the two apart in words. `model/rig_qualification.py`'s docstring
#: is written against exactly one confusion -- "a rig peaking at 1e-7 is not
#: silent and is not usable, and collapsing those two into one threshold is how
#: a level defect gets reported as an absence of signal" -- so the threshold is
#: collapsed here (one gate) and the *report* is not (two sentences).
SILENCE_FLOOR = 1e-9


def level_refusal(what: str, pk: float) -> str:
    """Why `what`, peaking at `pk`, is not usable as a reference.

    One gate (`LEVEL_FLOOR`), two possible readings of it, and the caller does
    not get to lose the second one: below `SILENCE_FLOOR` the finding is that
    the host produced nothing at all, which is a fault of the apparatus, and
    between the floors it is that the level is wrong, which is a fault of the
    patch. Both refuse; they do not have the same cause."""
    why = (f"{what} peaks at {pk:.3g}, at or below the level floor "
           f"{LEVEL_FLOOR:.0g}: not usable as a reference")
    if pk <= SILENCE_FLOOR:
        why += (f" -- and at or below the silence floor {SILENCE_FLOOR:.0g} too, "
                f"so it is silent and not merely too quiet")
    return why


#: The finding at every site in this file, and in `f1_level_capture.worker`, where
#: a plugin's render holds no sample at all (#2066). One sentence, so a same-shape
#: search for `EMPTY_RENDER_WHY` finds every site that refuses one.
#:
#: WHY IT IS ITS OWN CASE, and not covered by the finiteness check before it or
#: the level floor after it: `require_finite` asks whether every sample is a
#: number, and an empty buffer has no sample that is not one, so it passes; the
#: next line, `np.abs(y).max()`, then raises `ValueError` on zero samples. An
#: empty buffer is also not silent. Silence has samples and they are all zero --
#: a fault of the patch, in `level_refusal`'s terms -- and an empty buffer has
#: no sample to be at any level, which is a fault of the apparatus: the host
#: returned nothing. `audio_measure.is_silent` answers True for an empty buffer
#: (its `peak` is 0.0 when there is nothing to peak), which is exactly how the
#: two get collapsed if a site reads only that.
#:
#: WHAT THIS GUARD DOES NOT CATCH (rule 8): what satisfies it while violating
#: its intent is a buffer with at least one sample that is not a render -- one
#: sample of value 0.5 passes it, clears the level floor, and would be frozen
#: as a one-frame clip. The length a render must have is not known here (it is
#: the stimulus's, and each clip's stimulus differs), so no minimum is stated;
#: `load_clip` reads `frames` back from the profile, which is written from the
#: same render, and so cannot see it either. A measured short-render case is
#: what would reopen that.
EMPTY_RENDER_WHY = ("the host returned an empty buffer (0 frames): there is no "
                    "sample to be at any level, which is a fault of the apparatus "
                    "and not a silent render")


def is_empty_render(y) -> bool:
    """True when a render holds no sample at all (#2066). `.size` and not
    `len()`: `np.abs(y).max()` raises on zero ELEMENTS, and a `(2, 0)` array
    has a length."""
    return np.asarray(y).size == 0


#: The estimator floors this profile's clips are read through, stated here so a
#: consumer can refuse a row inside one. Issue #92: a floor that is published
#: and not actually constant is worse than none.
ESTIMATOR_FLOORS = {
    "probe level": {
        "value_dbfs": PROBE_LEVEL_DBFS,
        "basis": "the only input level inside our own fixed-point ladder's "
                 "measured stability window at every resonance in the grid "
                 "(-24 dBFS quantisation noise below, -6 dBFS self-saturation "
                 "above); Surge is level-independent across the whole range, "
                 "so the window is ours and is stated as ours",
        "measured": True,
    },
    "audio_measure.slope_db_oct": {
        "refuses_past_db": 1.5,
        "basis": "its own max_residual_db: a curve that is not a straight line "
                 "over the band has no slope. It refused every resonant row at "
                 "-36 and -60 dBFS on our side, which is how the window above "
                 "was found",
    },
    "audio_measure.harmonic_signature": {
        "floor": "measured per harmonic, per clip, from four noise draws either "
                 "side of k*f0; the largest is used and a harmonic within "
                 "floor_margin_db of it is reported as None, never as a number",
        "basis": "audio_measure.harmonic_signature's own documented behaviour; "
                 "it is not a constant and is deliberately not quoted as one",
    },
    "stepped-tone stopband": {
        "value_db": -70.0,
        "relative_to": "the passband plateau of the same curve",
        "basis": "below it the coherent projection is reading the path's own "
                 "truncation noise and a fitted slope reads first too steep and "
                 "then too shallow. `reference_compare.response_row` already caps "
                 "its fit band there; this profile records the same number so a "
                 "consumer can apply it without re-deriving it",
    },
}


# ===========================================================================
# 2. Identity and provenance
# ===========================================================================
def _git(*args) -> str:
    try:
        return subprocess.check_output(["git", "-C", str(ROOT), *args], text=True,
                                       stderr=subprocess.DEVNULL)
    except Exception:
        return ""


def worktree_state() -> dict:
    """The commit AND a hash of everything uncommitted. A clean SHA that
    silently means 'plus whatever was in the working tree' is worse than no
    SHA; `tools/run_case.py` says the same and for the same reason."""
    h = hashlib.sha256()
    diff = _git("diff", "HEAD")
    h.update(diff.encode())
    untracked = [f for f in _git("ls-files", "--others", "--exclude-standard").split("\n") if f]
    for rel in sorted(untracked):
        try:
            h.update(rel.encode())
            h.update(hashlib.sha256((ROOT / rel).read_bytes()).digest())
        except OSError:
            h.update(b"?")
    return {"commit": (_git("rev-parse", "--short", "HEAD").strip() or "?"),
            "branch": (_git("rev-parse", "--abbrev-ref", "HEAD").strip() or "?"),
            # `_git` returns "" on failure; unanswered git is not "clean" (#615)
            "dirty": bool(diff.strip() or untracked) or not _git("rev-parse", "HEAD").strip(),
            "uncommitted_sha256": h.hexdigest()[:16],
            "untracked_files": len(untracked)}


def file_sha256(path) -> str:
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def _binary_dirs() -> tuple[str, ...]:
    """Where a `.vst3` bundle may keep its binary, this platform's own layout
    first. `reference_rigs.VST3_BINARY_DIR` is the one table of the layouts the
    VST3 spec defines (imported here, lazily, because it is a heavy module and
    reading the profile should not be). The macOS layout stays as the fallback:
    it is where every record before #1980 was hashed from, and on a platform
    that cannot load such a binary the load refuses long before this matters."""
    import reference_rigs as rr
    own, mac = rr.VST3_BINARY_DIR.get(sys.platform), "Contents/MacOS"
    return (own, mac) if own and own != mac else (mac,)


def plugin_identity(vst3_path: str) -> dict:
    """What produced the audio, in enough detail that a plugin update is a
    visible change rather than a silent one. The version string is what the
    bundle claims; the binary hash is what it actually is, and they answer
    different questions -- a vendor who ships a fix without bumping the version
    moves only the second.

    The binary hashed is the one THIS platform loads (#1980). Only
    `Contents/MacOS` was read before, so a native Linux or Windows build --
    two of the three layouts the spec defines -- had no binary here, and
    `environment_tuple` then refused a bundle its host had just loaded.

    Under `Contents/MacOS` the binary is the one `Info.plist` declares as
    `CFBundleExecutable`, and nothing stands in for it when it is missing.
    Hidden files are never candidates: a Finder `.DS_Store` sorts first, and
    was hashed as the plugin. A binary that cannot be read leaves no hash (and
    says why in `binary_error`), so `environment_tuple` refuses it."""
    p = pathlib.Path(vst3_path)
    out = {"path": str(p), "present": p.exists()}
    if not p.exists():
        return out
    info = p / "Contents" / "Info.plist"
    declared = None
    if info.exists():
        try:
            d = plistlib.loads(info.read_bytes())
            out["bundle_version"] = d.get("CFBundleShortVersionString") or d.get("CFBundleVersion")
            out["bundle_id"] = d.get("CFBundleIdentifier")
            declared = d.get("CFBundleExecutable")
        except Exception as e:                                   # pragma: no cover
            out["bundle_version_error"] = f"{type(e).__name__}: {e}"
    binary = None
    for rel in _binary_dirs():
        if rel == "Contents/MacOS" and declared:
            candidates = [p / rel / str(declared)]
        else:
            candidates = sorted(f for f in (p / rel).glob("*")
                                if not f.name.startswith("."))
        binary = next((f for f in candidates if f.is_file()), None)
        if binary:
            break
    if binary:
        out["binary"] = binary.name
        try:
            out["binary_sha256"] = file_sha256(binary)
            out["binary_bytes"] = binary.stat().st_size
        except OSError as e:
            out["binary_error"] = f"{type(e).__name__}: {e}"
    return out


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------------------
# The environment tuple every clip carries (#123)
#
# ONE mechanism, used by both hosts. The pedalboard rig (#124) needed the same
# tuple the dawdreamer path already recorded, and a second recorder would have
# been a second thing to keep in step -- which is how "the reference" comes to
# mean two different things in one file.
#
# Every field here is REQUIRED. A field nobody has established is recorded as
# the literal string "unstated" and the caller has to pass that, deliberately:
# a tuple with a field missing looks identical to a tuple whose field was never
# asked about, and one of those is a gap somebody should close.
# ---------------------------------------------------------------------------
ENV_FIELDS = ("host", "host_version", "plugin", "block", "sr", "licence", "preset")

#: BLOCK SIZE IS NOT BOOKKEEPING. Three unrelated plugins once appeared to step
#: identically at 94 Hz; that was dawdreamer applying parameter automation once
#: per host block, at the default 512 samples (93.75 Hz), and a 16-sample block
#: REVERSED the conclusion. pedalboard's own default buffer is 8192 -- a 5.86 Hz
#: chunk rate, straight through the middle of an envelope measurement. So the
#: block is recorded with its rate spelled out, next to whether the clip
#: automates anything at all, because the artefact needs both to appear.
BLOCK_NOTE = ("the host block size, and its rate in Hz. A host block rate that "
              "lands inside the analysis band can manufacture a result: three "
              "plugins once appeared to step at 94 Hz because that was "
              "dawdreamer's 512-sample automation rate, and a 16-sample block "
              "reversed the conclusion. pedalboard's default buffer is 8192 "
              "(5.86 Hz), which is why every rig here pins it rather than "
              "inheriting it")


def environment_tuple(*, host: str, host_version: str, plugin: dict, block: int,
                      sr: int, licence, preset, automates: bool = False,
                      note: str | None = None) -> dict:
    """The #123 tuple for one rig, or a REFUSAL.

    `plugin` is a `plugin_identity()` dict. `licence` and `preset` are dicts (or
    the literal string "unstated"): a licence position has to say HOW it was
    established, because there is no licence probe for any plugin here -- the one
    licence finding in this repository was an unlicensed Diva found by hearing
    its clicks.

    Refuses rather than reports on:

      * any field absent, None or empty -- pass "unstated" to say so on purpose
      * a plugin that is not present, or present with no binary hash. "What
        produced this audio" cannot be answered by a path
    """
    given = dict(host=host, host_version=host_version, plugin=plugin, block=block,
                 sr=sr, licence=licence, preset=preset)
    missing = [k for k in ENV_FIELDS
               if given.get(k) is None or given.get(k) == "" or given.get(k) == {}]
    if missing:
        raise Refused(
            f"the environment tuple is missing {', '.join(missing)}. Every field "
            f"is required (#123); a field nobody has established is recorded as "
            f"the string \"unstated\", deliberately, because an absent field and "
            f"an unasked one look identical afterwards")
    if not isinstance(plugin, dict):
        raise Refused(
            f"plugin is {plugin!r}, not a plugin_identity() dict. 'what produced "
            f"this audio' has to carry the bundle's path, its claimed version and "
            f"its binary hash; a string cannot")
    if not plugin.get("present"):
        raise Refused(f"the plugin bundle at {plugin.get('path')!r} is not present: "
                      f"'what produced this audio' cannot be answered by a path")
    if not plugin.get("binary_sha256"):
        raise Refused(
            f"no binary hash for {plugin.get('path')!r}. The version string is "
            f"what the bundle CLAIMS and the hash is what it IS -- a vendor who "
            f"ships a fix without bumping the version moves only the second")
    # `block` and `sr` may NOT be "unstated". Every other field can be: a licence
    # position may be unestablished and a host may not report a version. But the
    # block size and the sample rate were handed TO the host by the caller, so
    # not knowing them is not a gap in the evidence -- it is a caller that did
    # not pin them, which is the 94 Hz artefact waiting to happen.
    for k, v in (("block", block), ("sr", sr)):
        try:
            iv = int(v)
        except (TypeError, ValueError):
            raise Refused(
                f"{k} is {v!r}. The block size and the sample rate cannot be "
                f"'unstated': the caller handed them to the host. A host block "
                f"rate nobody wrote down is how three plugins came to appear to "
                f"step at 94 Hz") from None
        if iv <= 0:
            raise Refused(f"{k} is {iv}, which is not a size")
    block, sr = int(block), int(sr)
    out = {
        "host": str(host),
        "host_version": str(host_version),
        "plugin": plugin,
        "block": block,
        "block_rate_hz": round(sr / block, 4) if block else None,
        "block_note": BLOCK_NOTE,
        "sr": sr,
        "automates_a_parameter": bool(automates),
        "licence": licence,
        "preset": preset,
    }
    if note:
        out["note"] = note
    return out


def preset_identity(plugin_obj, *, source: str) -> dict:
    """What patch the rig started from, hashed where the host can hand it over.

    `pedalboard` exposes `preset_data` (the plugin's own serialised state) and
    dawdreamer does not, so this records the hash where it is available and says
    plainly that it is not where it is not. "The plugin's defaults, plus the
    writes the rig made" is a complete description only because
    `parameters_after_setup` dumps every parameter beside it."""
    out = {"source": source}
    data = getattr(plugin_obj, "preset_data", None)
    if isinstance(data, (bytes, bytearray)) and len(data):
        out["preset_data_sha256"] = hashlib.sha256(bytes(data)).hexdigest()
        out["preset_data_bytes"] = len(data)
    else:
        out["preset_data"] = ("not exposed by this host; the patch is the plugin's "
                              "own defaults plus the writes the rig made, and every "
                              "parameter is dumped in `parameters_after_setup`")
    return out


# ===========================================================================
# 3. The cache: float32 mono WAV, written whole or not at all
# ===========================================================================
def write_clip(path: pathlib.Path, y: np.ndarray, sr: int = SR) -> None:
    """float32, because that is the precision dawdreamer hands back: writing
    int16 would freeze a LOSSY copy of the reference and call it the reference.

    Written through a `.part` and renamed, so an interrupted render can never
    leave a short file that every downstream tool will happily open --
    `tools/refaudio_fetch.py` was built around exactly that defect.

    **Non-finite audio is refused here, not only on the way back in (#134).**
    `load_clip` already refuses it, and had to: #133 found all-NaN audio that
    passed seven checks there. But a hash vouches for BYTES, so once non-finite
    samples are in the cache and in the profile the hash says they are the right
    bytes forever -- the integrity record certifies the defect. The cheapest
    place to not have that problem is to never write it."""
    from scipy.io import wavfile
    try:
        am.require_finite(y, f"the audio for {path.name}")
    except am.NonFiniteAudio as why:
        raise Refused(f"refusing to freeze {path.name}: {why}") from why
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    try:
        wavfile.write(str(part), sr, np.asarray(y, dtype=np.float32))
        part.replace(path)
    finally:
        part.unlink(missing_ok=True)


def read_clip_file(path: pathlib.Path) -> tuple[np.ndarray, int]:
    """The bytes at `path` as (mono float64, sr). REFUSES a path that is not
    a readable WAV file (#1861) -- a hash says the bytes are the profile's,
    not that they are audio."""
    from scipy.io import wavfile
    try:
        sr, y = wavfile.read(str(path))
    except (OSError, ValueError) as exc:
        raise Refused(f"{path}: unreadable WAV ({exc})") from exc
    y = np.asarray(y, dtype=np.float64)
    if y.ndim > 1:
        y = y.mean(axis=1)
    return y, int(sr)


# ===========================================================================
# 4. Reading the profile -- no plugin, no host, no render
# ===========================================================================
def split_profile(prof: dict) -> tuple[dict, dict]:
    """Separate a combined profile dict -- the shape `render()` still builds --
    into (evidence, notes) (#129).

    EVIDENCE is what a measurement depends on: clip hashes, commanded and
    read-back parameters, rig identity. NOTES is prose that explains or judges
    that evidence -- a verdict, a why, a boilerplate readback caption -- and is
    exactly what must NOT be a hashed input: correcting a sentence in it must
    never invalidate a measurement or trip `run_case.base_check`'s refusal.

    `merge_notes` is this function's exact inverse: `merge_notes(*split_profile(p))`
    reproduces `p`, so the split can never silently drop or duplicate a field."""
    evidence = copy.deepcopy(prof)
    notes: dict = {
        "schema": SCHEMA_NOTES,
        "what": "Prose commentary on refprofile/profile.json's evidence -- rig "
                "disqualification verdicts, per-clip rationale, boilerplate "
                "readback captions. Deliberately NOT a hashed input: "
                "tools/run_case.py's DEPENDENCIES and MODEL_INPUTS name only "
                "profile.json, so editing a sentence here never trips "
                "base_check's StaleBase refusal or changes a provenance "
                "record's model_input_hashes (#129).",
        "rigs": {}, "disqualified": {}, "clips": {},
    }
    for name, r in evidence.get("rigs", {}).items():
        n = {k: r.pop(k) for k in RIG_PROSE_KEYS if k in r}
        if n:
            notes["rigs"][name] = n
    for name, d in evidence.get("disqualified", {}).items():
        n = {k: d.pop(k) for k in DISQUALIFIED_PROSE_KEYS if k in d}
        if n:
            notes["disqualified"][name] = n
    for cid, c in evidence.get("clips", {}).items():
        n = {k: c.pop(k) for k in CLIP_PROSE_KEYS if k in c}
        if n:
            notes["clips"][cid] = n
    return evidence, notes


def merge_notes(evidence: dict, notes: dict) -> dict:
    """`split_profile`'s inverse: fold NOTES' prose back into a copy of
    EVIDENCE, in memory only. This never touches a file, so a caller that reads
    the merged result (`--list`, a rejection's `why`) still sees exactly what
    it saw before #129, while what is written to and hashed from
    `refprofile/profile.json` carries none of it."""
    merged = copy.deepcopy(evidence)
    for name, n in notes.get("rigs", {}).items():
        merged.setdefault("rigs", {}).setdefault(name, {}).update(n)
    for name, n in notes.get("disqualified", {}).items():
        merged.setdefault("disqualified", {}).setdefault(name, {}).update(n)
    for cid, n in notes.get("clips", {}).items():
        merged.setdefault("clips", {}).setdefault(cid, {}).update(n)
    return merged


def _load_json_refused(path: pathlib.Path, what: str) -> dict:
    """`manifest.load_json_refused` re-typed as this module's `Refused` (#882):
    a truncated profile must refuse with its path and the way to restore it,
    never a bare JSONDecodeError that reads as a bug in the reader."""
    try:
        return manifest.load_json_refused(path, what)
    except manifest.Refused as e:
        raise Refused(str(e)) from e


def write_json(dest: pathlib.Path, obj) -> None:
    """Atomic replace (#882): a kill mid-write leaves the previous profile at
    `dest` standing -- run_case/scorecard read it as apparatus state."""
    run_all.write_json_atomic(str(dest), obj)


def load_profile() -> dict:
    if not PROFILE_JSON.exists():
        raise Refused(f"no frozen reference profile at {_rel(PROFILE_JSON)}")
    d = _load_json_refused(PROFILE_JSON, "reference profile")
    if d.get("schema") != SCHEMA:
        raise Refused(f"profile schema is {d.get('schema')!r}, this tool reads {SCHEMA!r}")
    notes_path = notes_path_for(PROFILE_JSON)
    if notes_path.exists():
        notes = _load_json_refused(notes_path, "profile notes")
        d = merge_notes(d, notes)
    return d


def clip_path(meta: dict) -> pathlib.Path:
    return PROFILE_DIR / meta["file"]


def load_clip(clip_id: str, profile: dict | None = None) -> tuple[np.ndarray, int, dict]:
    """The frozen audio for one clip, or a REFUSAL.

    This function never renders. That is the whole point: if the cache is not
    there, the answer is "no evidence, here is why", and the fix is an explicit
    `--render` that somebody reviews the diff of -- not a silent re-render that
    quietly redefines what the reference was.

    The hash is checked on every read. A cache file that has drifted from the
    profile is a FAILURE, not a warning: it is audio that no committed record
    describes, and a number measured off it would carry the profile's
    provenance block while not having come from the profile at all."""
    prof = load_profile() if profile is None else profile
    meta = prof.get("clips", {}).get(clip_id)
    if meta is None:
        raise Refused(f"{clip_id!r} is not a clip in the frozen reference profile "
                      f"({len(prof.get('clips', {}))} clips; see tools/refprofile.py --list)")
    p = clip_path(meta)
    if not p.exists():
        raise Refused(
            f"the frozen reference audio for {clip_id!r} is not in the cache "
            f"({_rel(p)}). Restore the frozen audio without a plugin: "
            f"tools/refprofile_restore.py")
    got_bytes = p.stat().st_size
    if got_bytes != meta["bytes"]:
        raise Refused(f"{clip_id!r} is {got_bytes} bytes, the profile says {meta['bytes']}: "
                      f"this is not the file the profile describes")
    got = file_sha256(p)
    if got != meta["sha256"]:
        raise Refused(f"{clip_id!r} hashes {got[:16]}, the profile says "
                      f"{meta['sha256'][:16]}: this is not the audio the profile describes")
    y, sr = read_clip_file(p)
    if sr != meta["sr"]:
        raise Refused(f"{clip_id!r} is at {sr} Hz, the profile says {meta['sr']}")
    if len(y) != meta["frames"]:
        raise Refused(f"{clip_id!r} holds {len(y)} frames, the profile says {meta['frames']}")
    # BEFORE the level test below, because a non-finite sample DEFEATS it (it
    # defeated the silence test this replaced, for the same reason): NaN and
    # Inf both compare False against the threshold, so `all NaN` and `all Inf`
    # audio passed every check here -- profile membership, byte count, sha256,
    # rate, frame count and silence -- and loaded as a reference.
    #
    # A matching hash says the bytes are the ones the profile describes. It says
    # nothing about whether those bytes are numbers. Found by review, reproduced
    # against this function before it was fixed.
    #
    # #134: one shared implementation now (`audio_measure.require_finite`), used
    # by every boundary where audio enters -- this reader, `write_clip`,
    # `render`'s freeze decision, `run_case.load_reference`, `run_case.prepare`,
    # `reference_rigs.render_midi_note` and `audio_measure._as_float`. Which
    # boundaries those are is written down in `tools/nan_guard_audit.py`, whose
    # `--check` asserts each one still makes the assertion.
    try:
        am.require_finite(y, f"{clip_id!r}")
    except am.NonFiniteAudio as why:
        raise Refused(f"{why} The file hashes correctly, so this is what was "
                      f"frozen -- it is not usable as audio.") from why
    # #481: this used to compare against a bare 1e-9, `is_silent`'s default,
    # which is the "did the host hand back zeros" question, and refused only
    # a buffer of zeros. A clip at 1e-7 passed it -- hashing correctly, 140 dB
    # under the level every consumer reads it at, and unusable. The gate is a
    # LEVEL floor now; `level_refusal` still names silence separately when that
    # is what it is.
    pk = float(np.abs(y).max())
    # `not (pk > LEVEL_FLOOR)`, not `pk <= LEVEL_FLOOR`: identical for every real
    # number and opposite for a NaN, which is the whole of #134. The explicit
    # check above already refused a NaN, so this is the fails-closed shape rather
    # than a second gate -- it means this guard stays right if that one moves.
    if not (pk > LEVEL_FLOOR):
        raise Refused(level_refusal(f"{clip_id!r}", pk))
    return y, sr, meta


def verify(profile: dict | None = None) -> tuple[int, list[str]]:
    """Every clip, against the profile. Returns (exit code, lines)."""
    try:
        prof = load_profile() if profile is None else profile
    except Refused as why:
        return REFUSED, [f"REFUSED  {why}"]
    clips = prof.get("clips", {})
    if not clips:
        return REFUSED, ["REFUSED  the profile holds no clips"]
    if not CACHE.exists():
        return REFUSED, [
            f"REFUSED  no reference-audio cache at {_rel(CACHE)}: this host "
            f"has never rendered the profile.",
            "         The profile is committed and the audio is not, by design. Every "
            "case that depends on it is a stated no-verdict here, which is the correct "
            "answer and not a hole in the instrument."]
    lines, bad, missing = [], 0, 0
    for cid in sorted(clips):
        try:
            load_clip(cid, prof)
            lines.append(f"OK       {cid}")
        except Refused as why:
            s = str(why)
            if "not in the cache" in s:
                missing += 1
                lines.append(f"ABSENT   {cid}")
            else:
                bad += 1
                lines.append(f"FAIL     {cid}\n         {s}")
    lines.append(f"{len(clips) - bad - missing} verified, {bad} failed, {missing} absent")
    if bad:
        return FAIL, lines
    if missing:
        return REFUSED, lines
    return OK, lines


# ===========================================================================
# 5. Rendering -- the explicit act
# ===========================================================================
def _param_dump(p) -> dict:
    """Every parameter the plugin exposes, by index, with its name and its
    readback text. This is what "record every parameter set" means: not the
    handful the rig writes, but the whole state, so a default that moves under
    a plugin update is a diff in a committed file."""
    out = {}
    try:
        n = len(p.get_parameters_description())
    except Exception:                                            # pragma: no cover
        return out
    for i in range(n):
        try:
            out[str(i)] = [p.get_parameter_name(i), p.get_parameter_text(i),
                           round(float(p.get_parameter(i)), 6)]
        except Exception:                                        # pragma: no cover
            out[str(i)] = ["?", "?", None]
    return out


#: The one name change a pinned Surge parameter may show after a render, and
#: only at these four indices. Measured in #231 (`tools/f1_level_capture.py`,
#: whose `AUDIO_IN_NAMES` this matches): straight after construction dawdreamer
#: reports 259/260/264/265 under the Classic oscillator's names -- which is
#: what `SurgeRig.PINS` carries -- and after the NEXT render under their true
#: Audio In names, every readback unchanged. Keyed by index AND by the Classic
#: name the rig pins, so the alias cannot widen if a pin's name is edited, and
#: the readback is still required exactly. Any other name change refuses.
SURGE_AUDIO_IN_ALIASES = {
    259: ("A Osc 1 Shape", "A Osc 1 Audio In Channel"),
    260: ("A Osc 1 Width 1", "A Osc 1 Audio In Gain"),
    264: ("A Osc 1 Unison Detune", "A Osc 1 Low Cut"),
    265: ("A Osc 1 Unison Voices", "A Osc 1 High Cut"),
}

def post_render_checked(rig: dict) -> bool:
    """Did the renderer that wrote this rig's record re-check the pins after
    every clip? Only renderers from #233 on write `post_render_check`. Before
    it, `pins_held_after_render: true` was written as a CONSTANT after a
    single pre-render check -- the committed profile (built at daf9e64,
    builder 4bbd8e90...) is one of those, and its flag is not evidence of a
    post-render check. Its clips reproduce bit-identically
    (`repro-report.json`), which is separate evidence and not this check."""
    q = rig.get("qualification", {})
    chk = q.get("post_render_check")
    return bool(chk and chk.get("per_clip")
                and chk.get("clips_checked") == chk.get("clips_rendered")
                and q.get("pins_held_after_render") is True)


def check_pins_post_render(dev) -> tuple[list, list]:
    """Every pinned setting, re-read AFTER a render: (problems, aliased
    indices). A problem is (index, 'NAME'|'VALUE', expected, got). The
    readback is enforced for every pin, aliased or not."""
    bad, aliased = [], []
    for idx, _val, name, want in dev.PINS:
        got_name = dev.p.get_parameter_name(idx)
        classic, audio_in = SURGE_AUDIO_IN_ALIASES.get(idx, (None, None))
        if name is not None and got_name != name:
            if name == classic and got_name == audio_in:
                aliased.append(idx)
            else:
                bad.append((idx, "NAME", name, got_name))
                continue
        if want is not None and dev.text(idx) != want:
            bad.append((idx, "VALUE", want, dev.text(idx)))
    return bad, aliased


def _probed(y) -> dict:
    """What one of `disqualification_probe`'s renders measured (#2066): `peak`
    and `silent` when there is a sample to measure, and `empty` told apart
    from both. An empty buffer has no peak and is not silent --
    `audio_measure.is_silent` answers True for it, because its peak is 0.0
    when there is nothing to peak -- so it gets `None` for the two and `True`
    for its own."""
    if is_empty_render(y):
        return {"peak": None, "silent": None, "empty": True}
    return {"peak": float(np.abs(y).max()), "silent": bool(am.is_silent(y)),
            "empty": False}


def disqualification_probe() -> dict:
    """The measurements behind the `qualified: false` verdicts, taken here so
    they are evidence in a committed file rather than lore in a docstring.

    Each of these is a plugin that BUILDS -- its pinned settings hold, the rig
    does not refuse it -- and is still unusable. A rig that qualifies is not the
    same as a reference that works, and the gap between the two is where a
    silent wrong answer lives.

    A recorder, not a decision path: a render that comes back EMPTY is recorded
    as what it is, beside `rig_builds: True` (#2066). Until that, the
    `.max()` on an empty buffer raised inside each `try` and the handler wrote
    `rig_builds: False` with the error text -- a rig that did not build, which
    is not what happened. `render` refuses the same buffer; this records it."""
    import audio_measure as am
    import reference_rigs as rr
    out = {}

    try:
        md = rr.ModelDRig()
        md.set(md.I['o1_on'], 1.0)
        md.set(md.I['o1_vol'], 0.9)
        md.set(md.I['o1_wave'], 0.4)
        md.set(md.I['cutoff'], 1.0)
        md.set(md.I['emphasis'], 0.0)
        md.note = 48
        y = md.render(np.zeros(1), 2.0)
        ring = md.ring(0.75, 0.95, 1.5)
        note, self_osc = _probed(y), _probed(ring)
        # The verdict is a measurement too, so it may not say "exact silence"
        # about a buffer that has no sample. For any render WITH samples it is
        # the committed sentence, unchanged.
        if note["empty"] or self_osc["empty"]:
            with_what = " and ".join(
                what for what, m in (("the oscillator on", note),
                                     ("the filter self-oscillating", self_osc))
                if m["empty"])
            opening = (f"returns NO SAMPLES UNDER DAWDREAMER 0.9.0, with {with_what}: "
                       f"{EMPTY_RENDER_WHY}. ")
        else:
            opening = ("renders exact silence UNDER DAWDREAMER 0.9.0, with the "
                       "oscillator on AND with the filter self-oscillating. ")
        out["modeld"] = {
            "rig_builds": True,
            "osc1_on_note48_peak": note["peak"],
            "osc1_on_note48_silent": note["silent"],
            "osc1_on_note48_empty": note["empty"],
            "self_oscillation_peak": self_osc["peak"],
            "self_oscillation_silent": self_osc["silent"],
            "self_oscillation_empty": self_osc["empty"],
            "verdict": opening + ("This verdict is about the (plugin, host) pair "
                                  "and not about the plugin: see `modeld-pedalboard`, "
                                  "which is NOT silent under pedalboard. Not usable "
                                  "as a reference under this host."),
        }
        del md
    except Exception as e:                                       # pragma: no cover
        out["modeld"] = {"rig_builds": False, "error": f"{type(e).__name__}: {e}"}

    try:
        import voice_fx as vf
        mv = rr.MiniV3Rig()
        got = {}
        for label, rng in (("range_default", None), ("range_8ft", 0.575)):
            mv.set(48, mv.WAVES["saw"])
            mv.set(mv.I['lvl_ext'], 0.0)
            mv.set(mv.I['ext_sw'], 0.0)
            if rng is not None:
                mv.set(45, rng)
            mv.set(mv.I['lvl_o1'], 0.9)
            mv.set(mv.I['o1'], 1.0)
            mv.set(mv.I['cutoff'], 1.0)
            mv.set(mv.I['emphasis'], 0.0)
            mv.note = 48
            y = mv.render(np.zeros(1), 1.5)[int(0.3 * SR):]
            # #2066: the trim above can leave NOTHING. A render shorter than
            # 0.3 s slices to an empty buffer -- the shape
            # `render_midi_note`'s latency trim has, once the reported latency
            # reaches the render length -- and `dominant_frequency` calls that
            # "silent" (`is_silent` of an empty buffer is True) whereupon the
            # `.max()` below raised, and the rig was recorded as not built.
            if is_empty_render(y):
                got[label] = {"peak": None, "f0_hz": None, "empty": True,
                              "f0_why": "nothing left after the 0.3 s trim: the render "
                                        f"is shorter than the trim. {EMPTY_RENDER_WHY}"}
                continue
            f = am.dominant_frequency(y, 10.0, 4000.0)
            got[label] = {"peak": float(np.abs(y).max()),
                          "f0_hz": (float(f.value) if f.ok else None),
                          "f0_why": (None if f.ok else f.reason),
                          "empty": False}
        out["miniv3"] = {
            "rig_builds": True, "note": 48, "note_hz": float(vf.note_hz(48)),
            "measured": got,
            "verdict": "makes sound, and its Range control defaults an octave down: "
                       "note 48 sounds at 65.42 Hz until parameter 45 is written. "
                       "Not disqualifying on its own -- what disqualifies it for the "
                       "Mono cases is that its envelope knobs are unitless and "
                       "nothing here calibrates one to a time.",
        }
        del mv
    except Exception as e:                                       # pragma: no cover
        out["miniv3"] = {"rig_builds": False, "error": f"{type(e).__name__}: {e}"}
    return out


def render(probe_disqualified: bool = True) -> dict:
    """Render every clip once, write the cache, return the profile dict.

    Refuses rather than reports when the host cannot do it: no `dawdreamer`, no
    plugin bundle. An empty or partial profile written on a host that could not
    render would be indistinguishable from a real one that had shrunk."""
    try:
        import dawdreamer                                        # noqa: F401
    except ImportError as e:
        raise Refused(f"no plugin host on this machine ({e}). Rendering the reference "
                      f"profile needs dawdreamer and the VST3 bundles; verifying it "
                      f"does not.")
    import reference_rigs as rr
    if not pathlib.Path(rr.PATH_SURGE).exists():
        raise Refused(f"Surge XT is not installed at {rr.PATH_SURGE}")

    prof = {
        "schema": SCHEMA,
        "what": "reference audio rendered once through a qualified rig, cached and "
                "hashed. The audio is not committed; this file is.",
        "sr": SR,
        "probe_level_dbfs": PROBE_LEVEL_DBFS,
        "estimator_floors": ESTIMATOR_FLOORS,
        "built": {
            "at": _now(),
            "worktree": worktree_state(),
            "command": " ".join([os.path.relpath(sys.argv[0], ROOT)] + sys.argv[1:])
                       if sys.argv and sys.argv[0] else "(imported)",
            "python": sys.version.split()[0],
            "numpy": np.__version__,
            "dawdreamer": getattr(dawdreamer, "__version__", "unknown"),
            "platform": sys.platform,
            "rig_source_sha256": file_sha256(ROOT / "model" / "reference_rigs.py"),
            "builder_sha256": file_sha256(pathlib.Path(__file__)),
        },
        "rigs": {},
        "clips": {},
    }

    devices, specs = {}, clip_specs()
    post_checks: dict[str, list] = {}
    needed = sorted({s["rig"] for s in specs})
    for rig_name in needed:
        verdict = dict(RIG_VERDICTS[rig_name])
        if not verdict["qualified"]:                             # pragma: no cover
            raise Refused(f"{rig_name} is marked not qualified; it cannot hold clips")
        dev = rr.SurgeRig(subtype="Type 2")
        # `qualify()` already ran inside the constructor and raises if the pins
        # did not hold. Re-reading them here puts the verdict ON THE RECORD:
        # "the rig refused to build" and "the rig built and these are the
        # settings it built with" are different claims and the profile makes
        # the second one checkable.
        still_bad = dev.check_pins()
        if still_bad:                                            # pragma: no cover
            raise Refused(f"{rig_name}: pinned settings did not hold after setup: {still_bad}")
        verdict.update({
            "plugin": plugin_identity(dev.path),
            # The SAME recorder the pedalboard path uses (#124), not a second
            # one: `environment_tuple` refuses a tuple with a field missing, so
            # "host and version, plugin and binary hash, block size, sample
            # rate, licence state, preset" (#123) is enforced rather than
            # remembered.
            "host": environment_tuple(
                host="dawdreamer",
                host_version=getattr(dawdreamer, "__version__", "unknown"),
                plugin=plugin_identity(dev.path), block=dev.block, sr=SR,
                licence=getattr(dev, "licence", None) or {
                    "state": "unverified",
                    "how": "no licence probe exists for any plugin here; the one "
                           "licence finding in this repository (an unlicensed Diva "
                           "inserting clicks, docs/reference-integrity.md section 1) "
                           "was found by hearing them"},
                preset=preset_identity(dev.p, source="the plugin's own defaults plus "
                                                     "reference_rigs.SurgeRig.setup"),
                automates=False,
                note="no clip in this profile automates a parameter, so no number "
                     "here can be the host's 93.75 Hz block rate in disguise"),
            "qualification": {
                # derived after the clips render, from the per-clip checks
                "pins_held_after_render": None,
                "pinned_readback": dev.pinned_report(),
                "n_pins": len(dev.PINS),
                "how": "reference_rigs._Plugin.qualify(): render once, then hold every "
                       "pinned setting to its NAME and its READBACK. 7/7 deliberately "
                       "wrong setups are rejected (#87). Then, after EVERY clip render "
                       "and before that clip is written, every pin is re-read "
                       "(refprofile.check_pins_post_render, #233): readback exact, name "
                       "exact except the measured Classic->Audio In rename at "
                       "259/260/264/265.",
            },
            "parameters_after_setup": _param_dump(dev.p),
        })
        prof["rigs"][rig_name] = verdict
        devices[rig_name] = dev

    for spec in specs:
        dev = devices[spec["rig"]]
        cid = spec["clip_id"]
        rel = pathlib.Path("cache") / (cid + ".wav")
        dest = PROFILE_DIR / rel
        t0 = datetime.datetime.now()
        if spec["kind"] == "tone_train":
            y, parts, read = dev.tone_render(spec["freqs"], spec["cut_hz"],
                                             spec["res"], spec["amp"])
            stim = {"stimulus": "stepped sine, an integer number of periods per step",
                    "freqs_hz": spec["freqs"], "amp": spec["amp"],
                    "settle_s": dev.TONE_SETTLE_S, "window_s": dev.TONE_WINDOW_S,
                    "parts": [[int(a), int(b), float(f)] for a, b, f in parts],
                    "parts_note": "(start sample, window length, Hz) into THIS file"}
        elif spec["kind"] == "drive_tone":
            y = dev.drive_tone(spec["f_in"], spec["cut_hz"], spec["res"], spec["amp"])
            read = float(dev.text(dev.I['f1_cut']).split()[0])
            stim = {"stimulus": f"steady {spec['f_in']:.0f} Hz sine",
                    "amp": spec["amp"], "level_dbfs": spec["level_dbfs"],
                    "f_in_hz": spec["f_in"]}
        else:                                                    # pragma: no cover
            raise Refused(f"unknown clip kind {spec['kind']!r}")
        # #233: the pins are re-read after THIS clip's render and before it is
        # written. Checking them once before the first clip certified nothing
        # about the clips that followed.
        bad, aliased = check_pins_post_render(dev)
        if bad:
            raise Refused(f"{cid}: pinned settings did not hold after rendering this "
                          f"clip: {bad}")
        post_checks.setdefault(spec["rig"], []).append({"clip_id": cid, "aliased": aliased})
        # #481: the SAME floor as `load_clip`'s, and deliberately so. A
        # freeze-time floor below the read-time one lets a clip at, say, 5e-7
        # be written, hashed and committed by a `--render` that reports
        # success, and then be refused by every consumer forever afterwards.
        # The two gates are one number because they are one question.
        # ...and BEFORE that floor, finiteness, for the reason #134 is about: a
        # NaN does not fail the floor test, it is INVISIBLE to it. `nan <=
        # LEVEL_FLOOR` is False, so an all-NaN render reads as "comfortably
        # above the floor" and is frozen, hashed and committed.
        try:
            am.require_finite(y, f"{cid}'s render")
        except am.NonFiniteAudio as why:
            raise Refused(f"{cid}: refusing to freeze it -- {why}") from why
        # #2066: and BETWEEN finiteness and the floor, "is there a sample at
        # all". An empty buffer is finite -- no sample in it is non-finite --
        # so the check above passed it, and the `.max()` below raised
        # `ValueError` on zero samples: a traceback where a refusal belongs.
        # The floor check after it handles a SILENT render correctly; only the
        # empty buffer was missing (`EMPTY_RENDER_WHY`).
        if is_empty_render(y):
            raise Refused(f"{cid}: refusing to freeze it -- {EMPTY_RENDER_WHY}")
        pk = float(np.abs(y).max())
        # `not (pk > LEVEL_FLOOR)` rather than `pk <= LEVEL_FLOOR`: the two
        # differ ONLY for a non-finite `pk`, which is exactly the case that
        # matters, and this shape refuses it instead of passing it. Belt and
        # braces behind the explicit check above -- written this way so that the
        # guard is still correct if somebody ever moves that check (#134 §4).
        if not (pk > LEVEL_FLOOR):
            raise Refused(f"{cid}: refusing to freeze it -- "
                          + level_refusal("the rig's output", pk))
        write_clip(dest, y)
        prof["clips"][cid] = {
            "rig": spec["rig"], "kind": spec["kind"], "why": spec["why"],
            "file": str(rel),
            "commanded": {k: v for k, v in spec.items()
                          if k not in ("clip_id", "rig", "kind", "freqs", "why")},
            "cutoff_readback_hz": read,
            "readback_note": "Surge's own cutoff readback, in Hz, at the moment of the "
                             "render. The COMMANDED cutoff is in `commanded`; the corner "
                             "this produces is neither and is read off the audio.",
            **stim,
            "sr": SR, "frames": int(len(y)), "dtype": "float32",
            "bytes": dest.stat().st_size,
            "sha256": file_sha256(dest),
            "peak": round(float(np.abs(y).max()), 9),
            "rms": round(float(np.sqrt(np.mean(np.square(y)))), 9),
            "pins_after_render": {"held": True, "name_aliases": aliased},
        }
        # How long the render took is a stopwatch reading, not provenance of the
        # audio, and putting it in the file would make every re-render show a
        # diff whether or not anything about the reference changed. The diff IS
        # the review here, so it carries only what a reader must act on.
        print(f"rendered {cid}  {len(y)} frames  peak {np.abs(y).max():.4f}  "
              f"{(datetime.datetime.now() - t0).total_seconds():.2f} s", flush=True)

    for rig_name in devices:
        rendered = [s["clip_id"] for s in specs if s["rig"] == rig_name]
        checked = post_checks.get(rig_name, [])
        q = prof["rigs"][rig_name]["qualification"]
        q["pins_held_after_render"] = bool(
            rendered and [c["clip_id"] for c in checked] == rendered)
        q["post_render_check"] = {
            "per_clip": True,
            "clips_rendered": len(rendered),
            "clips_checked": len(checked),
            "name_aliases_observed": sorted({i for c in checked for i in c["aliased"]}),
            "permitted_aliases": {str(i): list(v) for i, v in SURGE_AUDIO_IN_ALIASES.items()},
        }

    for d in devices.values():
        del d
    if probe_disqualified:
        print("probing the rigs that do NOT qualify ...", flush=True)
        prof["disqualified"] = disqualification_probe()
    for name, v in RIG_VERDICTS.items():
        prof["rigs"].setdefault(name, dict(v))
    return prof


# ===========================================================================
# 6. CLI
# ===========================================================================
def cmd_capabilities() -> int:
    """The (rig, host, capability) matrix. Sourced from `RIG_VERDICTS` and NOT
    from the committed profile, deliberately: this has to answer on the hosts
    that have neither the plugins nor the cache, which is most of this fleet,
    and a `--render` only copies this table into `profile.json` anyway."""
    print("per-(rig, host, capability) verdicts -- tools/refprofile.py "
          "RIG_VERDICTS (#136)")
    print("a render copies this into refprofile/profile.json; this table is the "
          "source")
    print()
    short = {"pitch": "pitch", "waveform": "wave", "sustained_filter": "sus-filt",
             "envelope_timing": "env-time", "pitch_causality": "pitch-caus",
             "filter_causality": "filt-caus"}
    head = f"{'rig':<20}{'host':<12}{'overall':<11}"
    head += "".join(f"{short.get(c, c):<12}" for c in CAPABILITIES)
    print(head)
    print("-" * len(head))
    for row in capability_matrix():
        line = (f"{row['rig']:<20}{str(row['host']):<12}"
                f"{verdict_word(row['rig_qualified']):<11}")
        line += "".join(f"{verdict_word(row['capabilities'][c]):<12}"
                        for c in CAPABILITIES)
        print(line)
    print("-" * len(head))
    print("'no verdict' is NOT 'NO': nothing has measured it. "
          "`capability_why` in RIG_VERDICTS says which measurement produced each "
          "entry.")
    for c in CAPABILITIES:
        print(f"qualified for {c:<18}{', '.join(qualified_rigs(capability=c)) or '(none)'}")
    return OK


def cmd_list() -> int:
    try:
        prof = load_profile()
    except Refused as why:
        print(f"REFUSED  {why}")
        return REFUSED
    b = prof.get("built", {})
    w = b.get("worktree", {})
    print(f"profile   {_rel(PROFILE_JSON)}   schema {prof['schema']}")
    print(f"built     {b.get('at')} at {w.get('commit')} "
          f"({'DIRTY ' + str(w.get('uncommitted_sha256')) if w.get('dirty') else 'clean'})")
    print(f"probe     {prof.get('probe_level_dbfs')} dBFS, {prof.get('sr')} Hz")
    for name, r in sorted(prof.get("rigs", {}).items()):
        if r.get("qualified") and not post_render_checked(r):
            print(f"pins      {name}: checked BEFORE rendering only. Its renderer "
                  f"predates #233 and wrote pins_held_after_render as a constant")
    print()
    print(f"{'rig':<18}{'host':<12}{'qualified':<12}why")
    print("-" * 100)
    for name, r in sorted(prof.get("rigs", {}).items()):
        q = verdict_word(r.get("qualified"))
        pl = r.get("plugin", {})
        ver = f" [{pl.get('bundle_version')}]" if pl.get("bundle_version") else ""
        host = r.get("host")
        # `host` is the #123 environment tuple for a rig that RENDERED clips and
        # a bare name for one that only carries a verdict. Both are legitimate;
        # what is not is printing a dict into a 12-column field.
        host = host.get("host", "?") if isinstance(host, dict) else (host or "?")
        print(f"{name:<18}{host:<12}{q:<12}{(r.get('why', '') + ver)[:58]}")
    print()
    print(f"{'clip':<46}{'frames':>9}{'sha256':>14}  what")
    print("-" * 100)
    for cid, c in sorted(prof.get("clips", {}).items()):
        here = "" if clip_path(c).exists() else "  (NOT CACHED HERE)"
        print(f"{cid:<46}{c['frames']:>9}{c['sha256'][:12]:>14}  {c['why'][:28]}{here}")
    print("-" * 100)
    print(f"{len(prof.get('clips', {}))} clips")
    return OK


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--render", action="store_true",
                   help="re-render every clip and rewrite the profile. Needs the "
                        "plugins and dawdreamer; produces a diff on purpose")
    g.add_argument("--list", action="store_true", help="what the profile holds")
    g.add_argument("--capabilities", action="store_true",
                   help="the per-(rig, capability) verdict matrix (#136). Read "
                        "from RIG_VERDICTS, so it answers on a host with no "
                        "profile and no cache at all")
    ap.add_argument("--out", default=None,
                    help="write the rendered evidence here instead of "
                         "refprofile/profile.json (notes go to its -notes.json sibling)")
    a = ap.parse_args(argv)

    if a.capabilities:
        return cmd_capabilities()

    if a.list:
        return cmd_list()

    if a.render:
        try:
            prof = render()
        except Refused as why:
            print(f"REFUSED  {why}")
            return REFUSED
        evidence, notes = split_profile(prof)
        dest = pathlib.Path(a.out) if a.out else PROFILE_JSON
        notes_dest = notes_path_for(dest)
        write_json(dest, evidence)
        write_json(notes_dest, notes)
        print(f"\nwrote {dest} and {notes_dest} -- {len(evidence['clips'])} clips. "
              f"Review the diff: {dest.name} IS the reference; {notes_dest.name} is "
              f"commentary and is never a hashed input (#129).")
        return OK

    code, lines = verify()
    for ln in lines:
        print(ln)
    return code


if __name__ == "__main__":
    sys.exit(main())
