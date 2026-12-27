#!/usr/bin/env python3
"""Fill the scorecard: render our side, load the reference side, measure, write
the result JSON that `tools/scorecard.py` renders.

    tools/run_case.py D01A                     one case
    tools/run_case.py --batch "First 32"       a batch from docs/scorecard/cases.csv
    tools/run_case.py --list                   what is covered, what is not, and why
    tools/run_case.py --inject REF_F0_20PCT D01A --results /tmp/x   an injected control

`docs/scorecard/cases.csv` names 100 cases and `tools/scorecard.py` renders the
board from `docs/scorecard/results/<case_id>.json`. Until this file existed,
nothing wrote those. This does.

WHAT IT REFUSES TO DO, because each is a way a scorecard starts lying
---------------------------------------------------------------------

**An invalid measurement gets no distance, not zero.** Every estimator here
returns `audio_measure.Estimate`, which may be a refusal. A refusal is written
as `"valid": false` with the reason and **no `error` key at all**. Zero would
read on the board as a perfect match.

**A case we cannot run is not quietly dropped.** It is either written as a
no-verdict with the reason (we tried, the apparatus said no) or listed by
`--list` as deliberately not run with the reason (we did not try, and why).
Both are in `COVERAGE` below; neither is silent.

**Every result names its engine.** `fixed-model` for everything *this runner*
produces: the integer models `model/drums_fx.py` and `model/voice_fx.py`, in
this process, never a committed WAV. A case measured on the chip is scored
elsewhere -- `tools/score_m5a_i2s.py` for the mono anchor,
`tools/score_ensemble_i2s.py` for the ensemble one -- and carries
`integrated-rtl`; `tools/scorecard.py` prints which engines the board holds and
says so out loud when the instrument is absent from it. **This runner will not
overwrite one of those anchors with a model result**: see `result_destination`,
which keeps the anchor and writes the model's measurement beside it. A model
result replacing a measurement of the instrument, silently, is the one way this
file could make the board less true than it was.

**Tolerances are frozen before the measurement, from the reference's own
documentation, and are never per case.** Three classes, chosen before any
number was computed (see `TOLERANCE_POLICY`). Retuning a tolerance after
seeing an error is fitting around a deficiency, and the board would still
look green.

One tolerance has since been RE-DERIVED, and the distinction matters because
the paragraph above is exactly what would excuse never touching it. The bass
drum's f0 tolerance moved from 10 % of the reference to an absolute 2.370 Hz
(#127, `F0_DISCRIMINATION_BAND`). What it is derived from is measurements of
the REFERENCE MACHINE -- how far it differs from itself between two recording
sessions, and how far its own knobs move its f0 -- and not from any error of
ours; the numbers come from `docs/bd-repeatability-results.json`, which was
committed before this. And it moved TIGHTER, 5.06 Hz to 2.370 Hz, which is the
opposite direction from fitting around a deficiency: the old figure was 1.38x
everything the machine's own controls could do, so it could not fail a kick
rendered at the wrong end of the voice's range.

**The apparatus asserts its preconditions at the point of use and REFUSES
rather than reports.** The reference corpus must be present, the named file
must exist, the sound must be in the kit, and the reference clip must not be
silent. Each failure produces a stated no-verdict, never a number.

**A `Holdout`-split case is REFUSED unless its settings were committed before
this render.** `docs/scorecard/cases.csv` marks twenty cases `Holdout` and
`docs/scorecard/README.md` states the policy they exist for; until `tools/
holdout.py` there was nothing between that policy and an agent picking a
setting, rendering it and reading the error in one pass -- with, as this file's
own `NOT_RUN` table put it, "no way to tell afterwards which it was". The gate is
in `run_case` rather than in each family's runner so a future scorer cannot route
around it: the seal must be tracked and clean in git, the record carries what it
was measured against (`holdout.seal_commit`, `holdout.seal_core_sha256`), the
read is appended to `docs/scorecard/holdout/LEDGER.json`, and a SECOND read taken
after the model moved is refused until the transition is recorded. A holdout with
no seal is a stated no-verdict naming the missing seal, never a score.

**And it asserts the premise of the BATCH before any of it runs.** An earlier
run of this file returned eight honest per-case refusals -- "the eight-stop kit
does not implement LC / MT / MC / HC / CL / RS / MA / CY" -- from a worktree
that was two commits behind `origin/main`, where the complete sixteen-sound kit
had already landed. Every one of those records was true of the tree it had and
false about the project, and eight of them together read as a permanent hole in
the instrument. `base_check` now refuses the whole batch when the tree is
behind `origin/main` or its drum-circuit count differs from it, because a stale
premise is a property of the checkout and must never come out looking like a
property of the instrument.

THE CONTROLS (`--inject`)
-------------------------

A runner's only failure mode that matters is a false green, so the two states
that are easy to get wrong are injectable and are checked in
`tools/test_run_case.py` and by `make controls`:

    REF_F0_20PCT   shift the reference pitch by 20 %, which is twice the
                   frequency tolerance: the case MUST come back `fail`
    REF_MISSING    point the reference at a file that is not there: the case
                   MUST come back `no verdict`, with a stated reason

`--inject` refuses to write into `docs/scorecard/results`, and into
`build/scorecard`, where the board's response curves and rendered WAVs live: a
filter case's curve and a drum or ensemble case's WAV are written beside the
record (`response_destination`, `wav_destination`). Drum and ensemble controls
also refuse a final WAV path that refers to the case's published recording,
including through a linked model-twin directory or a hard link (#1414). A
control's output is not evidence about the instrument and must never be
mistaken for it.

A CLEAN run is the one those refusals cannot cover. Until #1422 both mono
writers chose the published WAV themselves and were never told the results
directory, so a run given a `--results` of its own still wrote the file the
board's row names. A clean off-board run's model WAV now goes beside the JSON,
including under model-twin/ when the case has an RTL anchor. A run whose WAV would be
the published one -- `build/scorecard` for an M5 case, its own directory for
M1A -- is refused before anything runs, with the case, the published WAV and
the colliding destination on stderr.

The same question is asked of every family's artefact (#1430). A drum,
ensemble or filter case given `--results build/scorecard` was off the board
by the `--inject` refusals' definition and on it by the file's: "beside the
record" named the published WAV or curve itself, and a clean run replaced it
with nothing injected to refuse. `artefact_destination` now asks each chosen
case, before anything runs, where its artefact will go, and refuses the
invocation when that is the board's own file -- however it is spelled: a
symlinked or `..`-ridden directory, a symlink to the file, a hard link to it.
Only a run that will write the artefact is asked. `--no-audio` writes none,
for M5 too: its writer ignored the flag until #1430, which is how an
`--expect` control's clean baseline came to write the published model WAV.

PROVENANCE, AND THE EXIT CODE
-----------------------------

Nothing else in this repository records what it ran against -- no verifier here
calls `rev-parse` -- so a result cannot be told apart from a stale one, and with
many worktrees live at once that is not hypothetical. Every result carries a
`provenance` block: the commit AND a hash of the uncommitted tree (a clean SHA
that silently means "plus whatever was in the working tree" is worse than no
SHA), the exact command and configuration, content hashes of every generated
input including the reference recording, the path to the raw artefact so a
number can be re-derived rather than re-trusted, and the engine.
`tools/scorecard.py` gives **no verdict** to a result without one.

The exit status follows the repository's verifier convention, and the same code
is written onto each record as `provenance.outcome_code`:

    0  match         every requested case passed
    1  mismatch      at least one case was measured and scored badly -- a RESULT
    2  did not run   at least one case produced no evidence: no verdict, not run,
                     or an internal error

A case with no evidence and a case that was measured and failed need opposite
responses, so they are never the same code and never the same cell on the board.
`--expect` switches to control semantics: exit 0 exactly when every case landed
in the stated state.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import pathlib
import subprocess
import sys
import traceback
import wave

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "model"))
sys.path.insert(0, str(ROOT / "audition"))
sys.path.insert(0, str(ROOT / "tools"))

import numpy as np                                                   # noqa: E402
from scipy.io import wavfile                                         # noqa: E402
from scipy.signal import butter, sosfiltfilt                         # noqa: E402

import audio_measure as am                                           # noqa: E402
from finite_number import is_finite_number                           # noqa: E402
import drum_verify as dv                                             # noqa: E402
import holdout                                                       # noqa: E402
import i2s_transcript                                                # noqa: E402
import refprofile as rp                                              # noqa: E402
import mono_m5a_score as mono_m5a                                    # noqa: E402
import provenance                                                    # noqa: E402
import partial_trajectory as PT                                      # noqa: E402
import preparation_contract as prep_contract                         # noqa: E402

CASES_CSV = ROOT / "docs" / "scorecard" / "cases.csv"
RESULTS = ROOT / "docs" / "scorecard" / "results"
AUDIO_OUT = ROOT / "build" / "scorecard"

ENGINE = "fixed-model"          # the integer model, rendered in this process
SR_OURS = 48000

# The reference corpus. Not committed -- fetch it yourself:
#   git clone --depth 1 https://github.com/tidalcycles/sounds-tr808-fischer /tmp/tr808-ref
REFS_ENV = "GF180_TR808_REFS"
REFS_DEFAULT = "/tmp/tr808-ref"
# Legacy spelling, still honoured as an ALIAS (measure_partial_balance used it as
# its only name). Setting both to different values is an error, not a pick.
REFS_ALIAS_ENV = "TR808_REFS"
# Set to 1 where the reference-integration tests are a REQUIRED gate: a missing
# corpus then fails them (REFUSED) instead of skipping, because a required
# job that goes green through skips has checked nothing.
REFS_REQUIRED_ENV = "GF180_REQUIRE_TR808_REFS"


def refs_child_env(path) -> dict:
    """Environment overlay that points a CHILD process's configured_refs() at
    `path`. The variable names stay owned here (#522); the alias is blanked
    (falsy to configured_refs) so an inherited one cannot make the child
    REFUSE on disagreement."""
    return {REFS_ENV: str(path), REFS_ALIAS_ENV: ""}


def configured_refs() -> pathlib.Path:
    """The one place the corpus location is decided: ${GF180_TR808_REFS} (alias
    ${TR808_REFS}), else /tmp/tr808-ref. The CLI default, the tests and EVERY
    probe read it here; tools/test_corpus_path_single_source.py fails if any
    other module reads the variable or the default itself (#522).

    The path names the Fischer repository ROOT: `<refs>/bd8/BD5050.WAV`
    (model/drum_verify.REF_MAIN), not its parent. If both variables are set and
    disagree this raises rather than silently choosing one."""
    main, alias = os.environ.get(REFS_ENV), os.environ.get(REFS_ALIAS_ENV)
    if main and alias and pathlib.Path(main) != pathlib.Path(alias):
        raise RuntimeError(f"REFUSED: {REFS_ENV}={main} and {REFS_ALIAS_ENV}={alias} disagree; "
                           f"unset {REFS_ALIAS_ENV}")
    return pathlib.Path(main or alias or REFS_DEFAULT)
REF_ID = ("Fischer/Technopolis 1994, CC0-1.0 via TidalCycles, real TR-808 "
          "s/n 103852, individual voice outputs, 16-bit/44.1 kHz")


# ===========================================================================
# 1. The tolerance policy. Frozen here, before any measurement, and sourced.
# ===========================================================================
TOLERANCE_POLICY = {
    "frequency": "10 % of the reference value -- the TR-808's own component "
                 "tolerance on an oscillator's f0 (docs/tr808-reference.md 1.7)",
    "frequency discrimination band": (
        "the geometric mean of two MEASURED bounds for this voice's f0: the "
        "floor is the largest session-to-session difference the same machine "
        "shows at one setting, the ceiling is everything the machine's own "
        "knobs do to that f0 across its whole grid. Measured in "
        "docs/bd-repeatability-measurement.md / bd-repeatability-results.json; "
        "see F0_DISCRIMINATION_BAND. Unlike the 10 % rule this is an ABSOLUTE "
        "Hz figure, because 1.7's +-10 % is a UNIT-TO-UNIT spread and the "
        "reference here is a recording of ONE unit, not a nominal"),
    "time": "50 % of the reference value -- 1.7 states +-50 % on Q, and for "
            "these bridged-T resonators tau is proportional to Q",
    "energy ratio": "3 dB, the half-power convention. A stated convention, not "
                    "a number derived from any error of ours",
    "event timing": "10 ms -- the positional accuracy audio_measure.onsets "
                    "states for itself; a failure is larger than the estimator's "
                    "own resolution",
    "bus sum": "0.5 dB -- the final output must be the sum of the per-bus stems",
    "rail": "0.01 % of samples at the rail, a stated budget for a render with "
            "no limiter in the path",
    "rolloff": "1.5 dB per octave -- audio_measure.slope_db_oct's own "
               "max_residual_db. That estimator REFUSES a straight-line fit "
               "whose RMS residual exceeds it, so a difference smaller than it "
               "is inside the fit's own scatter and is not a difference. A "
               "number the estimator states about itself, not one derived from "
               "any error of ours",
}


def tol_frequency(ref: float, ctx: dict) -> tuple:
    return abs(ref) * 0.10, "frequency"


def tol_frequency_of_f0(ref: float, ctx: dict) -> tuple:
    """For a metric that is a DIFFERENCE of two frequencies, 10 % of a
    difference is not the machine's tolerance -- 10 % of the voice's own
    steady f0 is."""
    f0 = ctx.get("ref_f0")
    if f0 is None:
        return abs(ref) * 0.10, "frequency"
    return abs(f0) * 0.10, "frequency (10 % of the reference steady f0)"


# ===========================================================================
# 1a. The f0 DISCRIMINATION BAND (#127), and why a percentage was the wrong
#     shape rather than the wrong number.
#
# `tol_frequency`'s 10 % is sourced -- docs/tr808-reference.md 1.7, quoting
# W14a section 11: "+-20 % capacitors and +-5 % resistors ... Every f0 below is
# therefore a +-10 % nominal". READ IT AGAIN: that is a UNIT-TO-UNIT figure. It
# says where a randomly-drawn 808's f0 may sit relative to the DESIGN VALUE.
# It is exactly the right number for `LINE_SEARCH_FRAC` below, which has to
# find a real partial belonging to an unknown unit near a nominal frequency.
#
# It is the wrong number for a SCORECARD TOLERANCE, because the reference on
# the other side of that comparison is not a nominal -- it is a recording of
# one specific machine, s/n 103852. Matching a recording to +-10 % of a
# unit-to-unit spread grants our model the whole population's variation as
# free credit against a single member of it.
#
# What that cost, measured in docs/bd-repeatability-measurement.md section 4:
# on the bass drum the 10 % tolerance is 5.06 Hz, and everything the machine's
# own DECAY and TONE controls do to its f0 across the full 6x6 grid at both
# accents is 3.66 Hz. The tolerance was 1.38x the travel of the thing it
# scores, so NO TWO SETTINGS OF THE VOICE COULD BE TOLD APART -- a kick
# rendered at the wrong end of its own range passed.
#
# A tolerance has two measured bounds and they point opposite ways:
#
#   FLOOR    the same machine, recorded twice at one setting, differs by this
#            much. A tolerance below it convicts the 808 of not being itself,
#            which is #101's trap on the band split: a number that scores the
#            recording session instead of the instrument.
#   CEILING  the machine's own knobs move the metric this much. A tolerance
#            above it cannot distinguish any two settings.
#
# WHICH POINT IN THE BAND: the geometric mean, and that is a derivation rather
# than a taste. Neither bound has an argued margin attached to it, so the
# defensible choice is the one that is as far as possible from BOTH failures at
# once -- and sqrt(floor*ceiling) is the unique point whose two ratio margins,
# tol/floor and ceiling/tol, are equal. It maximises the smaller of the two. On
# the bass drum that is sqrt(1.5345 * 3.6612) = 2.370 Hz: 1.54x the worst
# session pair, and 0.65x the knob travel. No fraction is chosen by hand.
#
# 2.370 Hz is 4.76 % of D01A's 49.78 Hz reference, which sits above the ~3 %
# that same section says f0 "could not be tightened below ... without becoming
# scoring noise". The derivation and the doc's own limit agree; they were not
# fitted to each other.
#
# THE NUMBERS ARE TRANSCRIBED, SO A TEST CHECKS THE TRANSCRIPTION.
# `tools/test_run_case.py::test_f0_discrimination_band_matches_the_measurement`
# reads docs/bd-repeatability-results.json and asserts every field below,
# because a hand-copied measurement is a claim until something re-derives it.
#
# SCOPE: BD only, and deliberately. This table needs a MEASURED floor and a
# MEASURED ceiling per voice, and #126 measured them for one voice. The other
# three f0 cases still on `tol_frequency` (D04A/D06A/D08A, the congas) are not
# in the same state and were checked rather than assumed: their tuning pot
# spans +-10 % of nominal (reference 1.7), so their f0 travel is ~20 % of
# nominal against a 10 % tolerance -- tol/travel ~ 0.5, under 1, so the
# bass drum's specific defect is not present there. Their session-to-session
# floor is unmeasured, so the floor half of the band cannot be derived for
# them at all and no entry is invented here. The general question #126 raised
# -- does this recur elsewhere on the board -- is NOT closed by this change;
# it is closed one voice at a time by measuring one voice at a time, and this
# table is where each measurement lands.
F0_DISCRIMINATION_BAND = {
    "BD": dict(
        # session_to_session.metrics["Pitch trajectory"].abs_diff_max, Hz.
        # The MAX over the six comparable TONE positions, not the 1.3852
        # median the doc's table quotes: the floor has to clear every pair of
        # recordings of the same machine that was actually observed, and a
        # median lets half of them fail by construction.
        machine_hz=1.5345,
        # knob_travel["both accents"]["Pitch trajectory"].grid_span, Hz --
        # the union over both accents of the full 6 DECAY x 6 TONE grid,
        # 50.5448 to 54.2060 Hz.
        travel_hz=3.6612,
        # self_test.editing_noise["Pitch trajectory"].span, Hz. Recorded to be
        # asserted against, not used in the arithmetic: the estimator's own
        # scatter on six editor-trim variants of ONE recording. Four orders of
        # magnitude below the machine floor, which is what makes the machine
        # floor a measurement of the machine.
        apparatus_hz=0.00035088462684029764,
        source=("docs/bd-repeatability-measurement.md sections 2-4 and "
                "docs/bd-repeatability-results.json (#111/#126), 808 From Mars "
                "clean Digital bass drum, 144 files x 2 editions"),
    ),
}

#: The `tolerance_basis` every voice in `F0_DISCRIMINATION_BAND` reports. A
#: top-level `TOLERANCE_POLICY` key, so the recorded basis resolves to the
#: frozen policy text whether a consumer reads the whole string or splits it
#: at " (" the way `test_tolerances_are_frozen_in_one_place` does.
F0_BAND_BASIS = "frequency discrimination band"


def f0_discrimination_tolerance(voice: str) -> float:
    """sqrt(floor * ceiling) for `voice`, in Hz. Raises KeyError for a voice
    whose band has not been measured -- see `tol_f0_discrimination`."""
    band = F0_DISCRIMINATION_BAND[voice]
    return math.sqrt(band["machine_hz"] * band["travel_hz"])


def tol_f0_discrimination(voice: str):
    """A tolerance rule for `voice`'s f0: an absolute Hz figure derived from
    that voice's own MEASURED discrimination band, ignoring the reference
    value.

    **Two preconditions, both asserted here rather than assumed.**

    A voice with no measured band raises `KeyError` AT IMPORT, when the plan
    is built -- not a fallback to 10 %, because the whole finding of #127 is
    that 10 % is the wrong shape, and a silent fallback would re-introduce it
    under a name that reads as if it had been measured.

    A voice whose measured floor does not sit below its measured ceiling has
    no usable tolerance at all: there is no value that both spares the machine
    its own repeat spread and separates two of its settings. That is a REFUSAL
    of the metric -- `measure_pair` turns the non-finite tolerance into an
    invalid metric carrying this reason -- and not an exception, because it
    disqualifies one metric and not the runner."""
    band = F0_DISCRIMINATION_BAND[voice]        # KeyError: measure it first
    floor, ceiling = band["machine_hz"], band["travel_hz"]
    if not (0.0 < floor < ceiling):
        why = (f"{F0_BAND_BASIS} (REFUSED: {voice}'s measured f0 floor "
               f"{floor} Hz does not sit below its measured knob travel "
               f"{ceiling} Hz, so no tolerance can both spare the machine its "
               f"own repeat spread and separate two of its settings)")

        def refuse(ref: float, ctx: dict) -> tuple:
            return math.nan, why
        return refuse
    tol = f0_discrimination_tolerance(voice)

    def f(ref: float, ctx: dict) -> tuple:
        return tol, F0_BAND_BASIS
    return f


def tol_time(ref: float, ctx: dict) -> tuple:
    return abs(ref) * 0.50, "time"


def tol_db(ref: float, ctx: dict) -> tuple:
    return 3.0, "energy ratio"


def tol_fixed(value: float, basis: str):
    def f(ref: float, ctx: dict) -> tuple:
        return value, basis
    return f


# WHAT EACH METRIC'S ERROR MEANS (plan075 section 6; decision record 0017).
# Every metric not named here is a two-sided MATCH. A metric named here is
# scored by `scorecard.metric_distance` in its declared direction, and the
# direction is written into every record so the board and compare() read it
# from the evidence rather than from this file.
#
# "unwanted difference tone" (the cowbell, D13A) is a DEFECT CEILING. It exists
# to catch DR 0010's structural defect -- one swing gate on the SUM of the two
# squares, nl(a + b), which put the tone 42 dB ABOVE the machine's. Having less
# of it than the machine (ours -102 dB against its -68 dB) is not a defect,
# and scoring that deficit two-sided was #141: an 11.34x headline pointing at
# the wrong defect. The `CB_GATE_THE_SUM` control shows the ceiling still
# fails the defect it exists for.
METRIC_PURPOSE = {
    "unwanted difference tone": "defect ceiling",
}


def metric_purpose(name: str) -> str:
    return METRIC_PURPOSE.get(name, "match")


# ===========================================================================
# 2. Estimators
#
# Everything that can be is `model/audio_measure.py`, which is ground-truthed
# against closed-form signals in `model/test_audio_measure.py`. The four added
# here are ground-truthed the same way in `tools/test_run_case.py`, named on
# each function -- six estimator bugs were found the day that suite was
# written, and an estimator that has never met a signal with a known answer is
# not a measurement.
# ===========================================================================
#: How far either side of a NOMINAL partial frequency a real one is looked for.
#: 10 % is the TR-808's own component tolerance on an oscillator's f0
#: (docs/tr808-reference.md 1.7), so the search covers exactly the range a unit
#: is allowed to sit in.
#:
#: UNCHANGED BY #127, AND FOR THE REASON #127 TURNS ON. 1.7's +-10 % is a
#: UNIT-TO-UNIT spread, which is precisely what a search window needs: the
#: partial belongs to an unknown unit and may sit anywhere in that band. It is
#: NOT what a tolerance against a recording of ONE known unit needs, which is
#: why the bass drum's f0 tolerance left this figure behind (see
#: `F0_DISCRIMINATION_BAND`) while this window keeps it. The two used to be
#: described here as "the same figure", and they were the same number for two
#: different reasons.
LINE_SEARCH_FRAC = 0.10

#: How far above its own measured floor a reading has to sit before it is a
#: measurement rather than the estimator. 6 dB, which is the margin
#: `audio_measure.harmonic_signature` already uses for the same decision.
FLOOR_MARGIN_DB = 6.0

def band_ratio_db(x, sr: int, split_hz: float, lo: float = 0.0,
                  hi: float | None = None, *, floor_db: float = -80.0) -> am.Estimate:
    """10*log10(energy above `split_hz` / energy below it), both inside
    [lo, hi]. The dimensionless balance the drum work reports as a body/air or
    body/noise split, in a unit that combines with a dB tolerance.

    The energy comes from `audio_measure.band_energy`, which filters rather
    than summing FFT bins. That is not a detail: `spectrum` applies a Hann
    window, so on a decaying voice it weights the middle of the file and
    reports the TAIL's spectrum instead of the event's energy -- on a real
    TR-808 cymbal the two disagree by a factor of four in the 5-9 kHz band,
    and the windowed answer is the misleading one. This function summed FFT
    bins until that was found.

    Refuses when either side is empty, or when the ratio is past `floor_db`:
    a band with nothing in it has no balance, it has an absence.

    Ground truth: test_band_ratio_db_of_two_sines_is_their_amplitude_ratio."""
    hi = min(sr / 2.0 - 1.0, 20000.0 if hi is None else hi)
    lo = max(lo, 1.0)
    if hi <= split_hz or split_hz <= lo:
        return am.Estimate(None, False, "the split is outside the band",
                           dict(lo=lo, split=split_hz, hi=hi))
    e_lo, e_hi = am.band_energy(x, ((lo, split_hz), (split_hz, hi)), sr)
    if e_lo <= 0.0 or e_hi <= 0.0:
        return am.Estimate(None, False, "one side of the split holds no energy",
                           dict(e_lo=e_lo, e_hi=e_hi))
    r = 10.0 * math.log10(e_hi / e_lo)
    if r < floor_db or r > -floor_db:
        return am.Estimate(None, False, "band ratio past the stated floor",
                           dict(ratio_db=r, floor_db=floor_db))
    return am.Estimate(r, True, "", dict(e_lo=e_lo, e_hi=e_hi))


#: How much of the fixed-window band ratio may be the DECAY rather than the
#: balance before the answer is refused. DERIVED: a matched-decay pair already
#: costs 0.41 dB at rimshot speed (`tools/probes/estimator_domains.py` 2, with
#: the pre-onset lead `band_energy` requires), which is the irreducible cost of
#: handing a fixed-window integral a decaying signal at all. A decay-rate
#: mismatch adds 10*log10(tau_a/tau_b) on top of that, so the bound is the
#: mismatch that adds no more than the matched pair already costs -- 0.5 dB,
#: i.e. a tau ratio of 1.12. Above it the number is mostly the decay, and
#: `balance_trajectory_db` is the estimator that has no window to fold in.
BAND_PAIR_MAX_DECAY_BIAS_DB = 0.5

#: How far inside its band a partial must sit. The TR-808's own component
#: tolerance, +-10 % (docs/tr808-reference.md 1.7), the same figure
#: `LINE_SEARCH_FRAC` uses and for the same unit-to-unit reason: a band that
#: does not hold the partial with that much margin cannot hold it for a
#: DIFFERENT unit of the same machine. Measured cost at exactly that margin: 0.011 dB; at 2 % of the
#: band's half-width from the edge, 5.3 dB.
BAND_PAIR_EDGE_MARGIN = LINE_SEARCH_FRAC

BAND_PAIR_DOMAIN = am.register_domain(am.ValidatedDomain(
    estimator="band_pair_db",
    axes=(
        am.DomainAxis(am.AXIS_SIGNAL_CLASS, values=("stationary", "decaying"),
                      enforced=False,
                      basis="stationary is where it is exact (0.032 dB worst over "
                            "a 54 dB range); decaying is inside the domain only "
                            "with the decay-rate axis below satisfied, and costs "
                            "0.41 dB even then"),
        am.DomainAxis(am.AXIS_DECAY_RATE, lo=-BAND_PAIR_MAX_DECAY_BIAS_DB,
                      hi=BAND_PAIR_MAX_DECAY_BIAS_DB,
                      units="dB of A^2*tau bias the record's own two bands imply",
                      basis="a fixed-window band ratio is A^2*tau, not A^2 (#109), "
                            "so unequal decay puts 10*log10(tau_a/tau_b) into the "
                            "answer. Measured -6.0 dB of bias at a 4:1 tau ratio "
                            "and -11.4 dB at 10:1, against a truth of 0 dB "
                            "(tools/probes/estimator_domains.py 2). The bound is "
                            "the mismatch that adds no more than the 0.41 dB a "
                            "MATCHED decaying pair already costs"),
        am.DomainAxis(am.AXIS_DETUNING, lo=BAND_PAIR_EDGE_MARGIN, hi=None,
                      units="fraction of the band edge a resolved line must clear",
                      basis="the TR-808's own +-10 % component tolerance. A 4th-order "
                            "Butterworth is -3 dB AT its edge: measured 0.011 dB of "
                            "loss with 10 % of margin, 1.3 dB at 0.2 of the band's "
                            "half-width and 6.0 dB sitting on the edge "
                            "(tools/probes/estimator_domains.py 3). Enforced only "
                            "when the band holds a resolvable line -- a cymbal band "
                            "holds broadband content and has nothing to be detuned"),
        am.DomainAxis(am.AXIS_PARTIAL_SEPARATION, lo=0.0, units="Hz of overlap between "
                      "the two bands",
                      basis="two overlapping bands share energy, so the ratio counts "
                            "the same partial on both sides; refused outright"),
        am.DomainAxis(am.AXIS_SNR, lo=-80.0, hi=80.0, units="dB of band ratio",
                      basis="the pre-existing `floor_db` gate: a ratio past it is an "
                            "absence rather than a balance"),
        am.DomainAxis(am.AXIS_RECORD_LENGTH, lo=0.050, units="s", enforced=False,
                      basis="band_energy's own docstring: it filters rather than "
                            "summing bins, and below about 50 ms a rectangular-FFT "
                            "Parseval split is the better instrument. Declared, not "
                            "enforced, because the caller windows the record"),
    ),
    worst_error="0.032 dB over a 54 dB range on stationary two-sine signals; "
                "0.41 dB on a matched-decay pair at rimshot speed",
    evidence=("tools/probes/estimator_domains.py sections 1-3",
              "tools/test_run_case.py::test_band_pair_db_of_two_sines_is_their_amplitude_ratio",
              "docs/conga-body-spectrum-spread.md section 2 -- the band-split "
              "family's original closed-form validation, worst 0.088 dB over a "
              "30 dB range, re-run against band_pair_db itself in section 1"),
    notes="#115 relocated docs/conga-body-spectrum-spread.md's 0.088 dB check "
          "onto this estimator and re-measured it here (0.032 dB on these "
          "bands). The issue's own 'holds to 1.4 dB over +-10 % detuning' was "
          "carried forward unverified by its curation pass and is NOT encoded: "
          "the measured cost at +-10 % of band-edge margin is 0.011 dB, and "
          "the 1.4 dB figure does not correspond to anything measured here.",
))


def _centroid_s(p, sr: int) -> float:
    p = np.asarray(p, dtype=np.float64)
    total = float(p.sum())
    if total <= 0.0:
        return 0.0
    return float((np.arange(len(p)) / sr * p).sum()) / total


def _band_ring_centroid_s(sr: int, band, n: int) -> float:
    """The centroid of the BAND-PASS'S OWN power impulse response.

    A 4th-order Butterworth of bandwidth B rings for about 1/B, so a narrow
    band's filtered power lasts materially longer than a wide one's for the
    same input. Measured on the two bands this file uses for the rimshot, that
    alone put -1.03 dB of apparent decay mismatch into a signal whose two
    partials decay at exactly the same rate. Centroids add under convolution,
    so subtracting the filter's own is the correction -- and it is MEASURED
    from the filter rather than derived from its bandwidth, so it stays right
    if the order or the band edges change."""
    from scipy.signal import sosfiltfilt
    sos = _bandpass_sos(sr, float(band[0]), float(band[1]))
    m = max(n, 8 * _sosfiltfilt_padlen(sos))
    imp = np.zeros(m)
    imp[0] = 1.0
    return _centroid_s(sosfiltfilt(sos, imp) ** 2, sr)


def _effective_span_s(p, sr: int, *, centroid_s: float | None = None) -> float:
    """The EFFECTIVE integration length of one band's instantaneous power `p`,
    in seconds: `E / p(0)` for a decaying band, the record length for a
    stationary one, and the right thing in between.

    For p(t) = P*exp(-t/theta) on [0, L] -- theta = tau/2, because power decays
    twice as fast as amplitude -- the two things a fixed window can see are

        g = E/P        = theta*(1 - exp(-L/theta))
        c = centroid   = theta - L*exp(-L/theta)/(1 - exp(-L/theta))

    and both are strictly monotone in theta/L, so measuring `c` and inverting
    gives `g` without ever needing P. **The centroid is the estimator that
    works at both ends**, which is why it is here rather than the obvious
    first-half/second-half energy ratio: with tau = 6 ms in a 260 ms record the
    second half holds nothing but the filter's own numerical floor, and the
    ratio estimator saturates there -- measured, it read -0.8 dB of bias where
    the truth was -6.0 dB. This one reads -6.0.

    `c/L` is bounded by 1/2 (a stationary band), which is the degenerate case
    the bisection is clamped to."""
    p = np.asarray(p, dtype=np.float64)
    n = len(p)
    total = float(p.sum())
    if n < 2 or total <= 0.0:
        return n / sr
    length_s = n / sr
    c = _centroid_s(p, sr) if centroid_s is None else centroid_s
    frac = c / length_s
    if frac >= 0.5 - 1e-9:
        return length_s
    if frac <= 1e-9:
        return 0.0

    def centroid_frac(u):                        # u = theta / L
        if u > 1e6:
            return 0.5
        e = math.exp(-1.0 / u)
        return u - e / max(1.0 - e, 1e-300)

    lo, hi = 1e-9, 1e6
    for _ in range(200):
        mid = math.sqrt(lo * hi)
        if centroid_frac(mid) < frac:
            lo = mid
        else:
            hi = mid
    u = math.sqrt(lo * hi)
    return length_s * u * (1.0 - math.exp(-1.0 / u))


def band_pair_decay_bias_db(x, sr: int, band_a, band_b) -> float | None:
    """How much of a fixed-window `band_pair_db` is the DECAY rather than the
    balance, estimated from the record itself.

    A fixed-window band ratio is A^2*tau, not A^2 (#109): what it integrates is
    each band's own effective span, so the answer carries
    10*log10(span_a/span_b) on top of the amplitude ratio it is read as.
    `_effective_span_s` measures each span from the band-filtered power, so
    subtracting the returned bias from the reported ratio recovers the
    amplitude ratio.

    Both spans are measured FROM THE RECORD'S OWN ONSET (`_onset_index`), not
    from sample zero: a record that arrives with the pre-onset lead
    `band_energy` requires would otherwise charge that lead to both bands and
    pull every span towards the record length.

    Returns None when the bias is UNDEFINED, rather than 0 (#1743): a band
    with no energy after the onset -- `_effective_span_s` reads that as the
    stationary case, the record length, so two silent bands read a span ratio
    of 1 -- or a span of exactly 0 on either side, a record more impulsive
    than the filter's own ring, where two zeros have no ratio. Until #1743 the
    last line divided `max(span, 1e-300)` by `max(span, 1e-300)` and both read
    0.0 dB. The early `return 0.0` guards are the document's own
    no-correction case for a record too short to estimate on, not silence.

    Validated against known tau pairs in `tools/probes/estimator_domains.py` 2."""
    from scipy.signal import sosfiltfilt
    x = np.asarray(x, dtype=np.float64)
    # Silence is judged BEFORE the short-record no-correction defaults below: a
    # 16-sample record of zeros is silent, not "too short to estimate on".
    if not (np.isfinite(x).all() and bool(np.any(x != 0.0))):
        return None
    if len(x) < 8:
        return 0.0
    i0 = _onset_index(x)
    seg = x[i0:]
    if len(seg) < 8:
        return 0.0
    spans = []
    for band in (band_a, band_b):
        sos = _bandpass_sos(sr, float(band[0]), float(band[1]))
        if len(seg) <= _sosfiltfilt_padlen(sos):
            return 0.0
        p = sosfiltfilt(sos, seg) ** 2
        if not (np.isfinite(p).all() and float(p.sum()) > 0.0):
            return None
        c = _centroid_s(p, sr) - _band_ring_centroid_s(sr, band, len(seg))
        spans.append(_effective_span_s(p, sr, centroid_s=max(c, 0.0)))
    if spans[0] <= 0.0 or spans[1] <= 0.0:
        return None
    return 10.0 * math.log10(spans[0] / spans[1])


def _line_edge_margin(x, sr: int, band) -> tuple:
    """(fractional margin of the band's strongest line from the nearer edge,
    the line's frequency), or (None, None) when the band holds no resolvable
    line -- which is not a failure: a cymbal band holds broadband content and
    has no line to be detuned."""
    lo, hi = float(band[0]), float(band[1])
    e = am.dominant_frequency(x, lo, hi, sr, min_prominence_db=6.0)
    if not e.ok or e.value is None:
        return None, None
    f = float(e.value)
    return min(f / lo - 1.0, hi / f - 1.0), f


def band_pair_db(x, sr: int, band_a, band_b, *, floor_db: float = -80.0,
                 min_decay_bias_db: float | None = BAND_PAIR_MAX_DECAY_BIAS_DB,
                 edge_margin: float | None = BAND_PAIR_EDGE_MARGIN) -> am.Estimate:
    """10*log10(energy in `band_a` / energy in `band_b`), for a voice whose
    balance is between two named partials rather than either side of one
    split -- the rimshot's two bridged-T modes, the cymbal's bands.

    IT DECLARES A DOMAIN AND REFUSES OUTSIDE IT (#115)
    --------------------------------------------------
    `BAND_PAIR_DOMAIN` is this function's validated envelope as data, and the
    two axes it enforces are the two ways this measure is read as something it
    is not:

      * **decay rate.** A fixed-window band ratio is A^2*tau, not A^2 -- the
        thing `balance_trajectory_db`'s docstring has said since #109 and
        which nothing checked. `band_pair_decay_bias_db` estimates that term
        FROM THE RECORD, and a record whose two bands decay far enough apart
        to put more than `min_decay_bias_db` into the answer is refused
        rather than reported: measured bias reaches -6.0 dB at a 4:1 tau ratio
        and -11.4 dB at 10:1, against a 3 dB energy-ratio tolerance.
      * **detuning.** A 4th-order Butterworth is -3 dB at its own edge, so a
        partial that has drifted towards one reads low -- 6.0 dB low sitting
        on the edge. A band whose strongest line does not clear both edges by
        `edge_margin` (the TR-808's own +-10 %) is refused. A band with no
        resolvable line is not checked, because broadband content has nothing
        to detune.

    Pass `min_decay_bias_db=None` / `edge_margin=None` to measure the
    out-of-domain case deliberately -- which is what
    `tools/probes/estimator_domains.py` does to produce the numbers above, and
    the only honest way to ask an estimator what it does where it is wrong.

    Ground truth: test_band_pair_db_of_two_sines_is_their_amplitude_ratio,
    test_band_pair_db_refuses_partials_that_decay_at_different_rates,
    test_band_pair_db_refuses_a_partial_sitting_on_a_band_edge."""
    lo_a, hi_a = float(band_a[0]), float(band_a[1])
    lo_b, hi_b = float(band_b[0]), float(band_b[1])
    overlap = min(hi_a, hi_b) - max(lo_a, lo_b)
    if overlap > 0.0:
        return BAND_PAIR_DOMAIN.refuse(am.AXIS_PARTIAL_SEPARATION, -overlap,
                                       band_a=(lo_a, hi_a), band_b=(lo_b, hi_b))
    e_a, e_b = am.band_energy(x, (tuple(band_a), tuple(band_b)), sr)
    if e_a <= 0.0 or e_b <= 0.0:
        return am.Estimate(None, False, "one of the two bands holds no energy",
                           dict(e_a=e_a, e_b=e_b), BAND_PAIR_DOMAIN)
    r = 10.0 * math.log10(e_a / e_b)
    if r < floor_db or r > -floor_db:
        return am.Estimate(None, False, "band ratio past the stated floor",
                           dict(ratio_db=r, floor_db=floor_db), BAND_PAIR_DOMAIN)
    detail = dict(e_a=e_a, e_b=e_b)
    if edge_margin is not None:
        for tag, band in (("a", band_a), ("b", band_b)):
            margin, f = _line_edge_margin(x, sr, band)
            if margin is None:
                continue
            detail[f"line_{tag}_hz"], detail[f"edge_margin_{tag}"] = f, margin
            if margin < edge_margin:
                return BAND_PAIR_DOMAIN.refuse(
                    am.AXIS_DETUNING, margin, lo=edge_margin, ratio_db=r,
                    band=tag, line_hz=f, band_lo=float(band[0]), band_hi=float(band[1]),
                    **detail)
    if min_decay_bias_db is not None:
        bias = band_pair_decay_bias_db(x, sr, band_a, band_b)
        if bias is None:
            return am.Estimate(None, False, "the decay bias is undefined: a band holds no energy "
                               "after the onset, or has a zero effective span", detail, BAND_PAIR_DOMAIN)
        detail["decay_bias_db"] = bias
        if abs(bias) > min_decay_bias_db:
            return BAND_PAIR_DOMAIN.refuse(
                am.AXIS_DECAY_RATE, bias, lo=-min_decay_bias_db, hi=min_decay_bias_db,
                ratio_db=r, balance_db=r - bias, **detail)
    else:
        detail["decay_bias_db"] = band_pair_decay_bias_db(x, sr, band_a, band_b)
    return am.Estimate(r, True, "", detail, BAND_PAIR_DOMAIN)


def _joint_headroom(al, ah, floor_lo, floor_hi):
    """How far ABOVE both partials' own measured floors a single instant sits,
    the SMALLER of the two headrooms -- the instant is only trustworthy when
    NEITHER partial is buried. Returns (headroom_db array, headroom_lo, headroom_hi)."""
    la = 20.0 * np.log10(np.clip(al, 1e-300, None) / np.clip(floor_lo, 1e-300, None))
    lh = 20.0 * np.log10(np.clip(ah, 1e-300, None) / np.clip(floor_hi, 1e-300, None))
    return np.minimum(la, lh), la, lh


BALANCE_TRAJECTORY_DOMAIN = am.register_domain(am.ValidatedDomain(
    estimator="balance_trajectory_db",
    axes=(
        am.DomainAxis(am.AXIS_SIGNAL_CLASS, values=("stationary", "decaying"),
                      enforced=False,
                      basis="both, and that is the point of it: a ratio at ONE "
                            "INSTANT has no duration to fold a decay into, where "
                            "band_pair_db's fixed window has"),
        am.DomainAxis(am.AXIS_DECAY_RATE, enforced=False,
                      basis="UNBOUNDED, by construction rather than by permission. "
                            "This is the axis band_pair_db has to refuse on -- "
                            "A^2*tau, not A^2 (#109) -- and it is the reason this "
                            "estimator exists"),
        am.DomainAxis(am.AXIS_SNR, lo=FLOOR_MARGIN_DB,
                      units="dB above the record's own floor, on BOTH partials at "
                            "once",
                      basis="the joint-headroom gate. The floor is measured on the "
                            "same record at guard frequencies known to hold neither "
                            "partial (#92), never quoted"),
        am.DomainAxis(am.AXIS_DETUNING, enforced=True,
                      units="the caller's own f_lo_range / f_hi_range",
                      basis="the lines are FOUND (partial_trajectory.find_partial) "
                            "inside the ranges the operating point declares, not "
                            "probed at a nominal; a range holding no line refuses"),
        am.DomainAxis(am.AXIS_PARTIAL_SEPARATION, enforced=True,
                      basis="line_is_resolved (#389): find_partial returns the "
                            "STRONGEST line in its range, which on a record holding "
                            "no partial is the pick's own selection bias -- white "
                            "noise cleared the floor gate at both shipping "
                            "operating points before this was added. The "
                            "precondition is on the line's SHAPE, where that bias "
                            "divides out"),
        am.DomainAxis(am.AXIS_RECORD_LENGTH, enforced=True,
                      units="the caller's own t_end, in s",
                      basis="t_end is an outer bound on the SEARCH, not a span that "
                            "gets integrated, so a reference swap to a longer or "
                            "shorter take does not change how much floor is "
                            "averaged in -- there is no averaging"),
    ),
    worst_error="2.4 dB for RS and 1.1 dB for CB against known two-partial "
                "signals at the shipping operating points; 2.37 dB worst over "
                "true balances 0 to -24 dB at the shipped (1000, 1100) guard set",
    evidence=("tools/measure_partial_balance.py `cmd_validate`",
              "tools/probes/rs_guard_band.py",
              "tools/test_run_case.py::test_balance_trajectory_db_* (six cases)"),
    notes="#115 asked for the three ad-hoc validation measurements sitting "
          "BESIDE the estimators to be relocated INTO them. This is one of the "
          "three: the 2.4 dB figure was a comment in this file's "
          "RS_BALANCE_OP block, reachable only by reading the comment.",
))


def balance_trajectory_db(x, sr: int, f_lo_range, f_hi_range, *, win_ms: float,
                          hop_ms: float, t_end: float, guards, min_gap_ms: float,
                          floor_margin_db: float = 6.0) -> am.Estimate:
    """The two partials' amplitude ratio at the EARLIEST instant the record can
    support measuring it, not `band_pair_db`/`tone_ratio_db`'s single window
    integrated over a fixed span (#109).

    `band_pair_db` over a fixed window is A^2*tau, not A^2: a filtered band's
    energy over a span includes how long the band rings, so it silently
    carries the same information a separate `tail decay`/`decay` row already
    scores. This is a raw amplitude ratio at ONE INSTANT -- decay-invariant by
    construction, because an instant has no duration to fold in.

    A single instant still cannot show a trajectory that MOVES (the rimshot's
    high mode leads for ~5 ms and then falls behind; the cowbell's balance
    falls all the way through the note) -- see `test_run_case.py`'s ground
    truth for a sign-changing-balance signal a one-point read cannot resolve
    on its own. So this reports the EARLIEST and LATEST instants the record
    supports (`t1`/`balance1` scored; `t2`/`balance2`/`slope_db_per_ms` carried
    as evidence, not scored, because two points is a trajectory and a third
    scored number two windows wide is the disease this function exists to
    cure), rather than reducing the whole trajectory to one integral.

    THE WINDOW IS THE RECORD'S OWN, not a quoted span (#92): `f_lo`/`f_hi` are
    the real lines (`partial_trajectory.find_partial`, not a nominal chart
    value), and every instant is checked against a FLOOR measured on the same
    record at `guards` -- frequencies known to hold neither partial
    (`partial_trajectory.floor_at`). An instant where either partial is within
    `floor_margin_db` of that floor is not evidence and is excluded, exactly
    as #92 asks; `t_end` is a generous outer bound on the search, not the
    thing being integrated, so a reference swap to a shorter or longer take
    does not change how much floor gets averaged in -- there is no averaging.

    REFUSES when no instant in [0, t_end] clears the floor on BOTH partials at
    once, with the best margin actually found, rather than reporting a
    contaminated ratio.

    AND REFUSES WHEN EITHER "PARTIAL" IS NOT A RESOLVED LINE (#389), which the
    floor gate on its own could not see. `find_partial` returns the STRONGEST
    line in its search range -- a maximum over ~4800 and ~14000 grid points --
    while `floor_at` reads FIXED guard frequencies, so on a record that holds no
    partial the headroom between the two is the pick's own selection bias, and
    it cleared 6 dB at some instant out of the 240 this trajectory visits: white
    noise was REPORTED a balance at both shipping operating points, for most
    seeds. The floor gate cannot be tightened to close that, because our own
    rimshot clears it by 0.4 dB and noise clears it by 6 dB and more, so any
    raised floor or margin silences D10A -- a real record with a real defect in
    it -- before it silences noise. The precondition is on the line's SHAPE
    instead, where the pick's bias divides out:
    `partial_trajectory.line_is_resolved`.

    THE FLOOR GATE RUNS FIRST, so a record with no energy at all keeps naming
    the floor, which is that case's own ground truth
    (test_..._refuses_when_no_instant_clears_the_floor).

    Ground truth: test_balance_trajectory_db_reports_two_points_not_one,
    test_balance_trajectory_db_a_flat_balance_reads_flat,
    test_balance_trajectory_db_excludes_a_point_below_the_floor,
    test_balance_trajectory_db_refuses_when_no_instant_clears_the_floor,
    test_balance_trajectory_db_refuses_white_noise_at_both_operating_points."""
    f_lo = PT.find_partial(x, sr, *f_lo_range, seconds=t_end)
    f_hi = PT.find_partial(x, sr, *f_hi_range, seconds=t_end)
    if f_lo is None or f_hi is None:
        return am.Estimate(None, False, "no line found for one of the two partials",
                           dict(f_lo_range=f_lo_range, f_hi_range=f_hi_range),
                           BALANCE_TRAJECTORY_DOMAIN)
    ts, al = PT.trajectory(x, sr, f_lo, win_ms=win_ms, hop_ms=hop_ms, t_end=t_end)
    _, ah = PT.trajectory(x, sr, f_hi, win_ms=win_ms, hop_ms=hop_ms, t_end=t_end)
    fl_lo = PT.floor_at(x, sr, f_lo, guards, win_ms=win_ms, hop_ms=hop_ms, t_end=t_end)
    fl_hi = PT.floor_at(x, sr, f_hi, guards, win_ms=win_ms, hop_ms=hop_ms, t_end=t_end)
    headroom, hlo, hhi = _joint_headroom(al, ah, fl_lo, fl_hi)
    ok = (headroom >= floor_margin_db) & (al > 0) & (ah > 0)
    idxs = np.nonzero(ok)[0]
    if len(idxs) == 0:
        i = int(np.argmax(headroom))
        return am.Estimate(None, False,
                           f"no instant in [0, {t_end*1e3:.0f}] ms clears the record's own "
                           f"floor by {floor_margin_db:.0f} dB on both partials at once "
                           f"(best joint headroom {headroom[i]:.1f} dB at t={ts[i]*1e3:.1f} ms: "
                           f"low partial {hlo[i]:.1f} dB, high partial {hhi[i]:.1f} dB)",
                           dict(f_lo=f_lo, f_hi=f_hi, best_t_ms=float(ts[i] * 1e3),
                                best_headroom_db=float(headroom[i])),
                           BALANCE_TRAJECTORY_DOMAIN)
    shapes = {}
    for tag, f in (("low", f_lo), ("high", f_hi)):
        shape = PT.line_is_resolved(x, sr, f, seconds=t_end)
        if not shape["ok"]:
            return am.Estimate(None, False,
                               f"the {tag} partial is not a resolved line: "
                               f"{shape['reason']}",
                               dict(f_lo=f_lo, f_hi=f_hi, unresolved=tag,
                                    unresolved_hz=float(f),
                                    line_resid_db=shape["resid_db"],
                                    line_tau_ms=shape["tau_ms"],
                                    line_drop1_db=shape["drop1_db"]),
                               BALANCE_TRAJECTORY_DOMAIN)
        shapes[tag] = shape
    i1 = int(idxs[0])
    balance1 = 20.0 * math.log10(ah[i1] / al[i1])
    # THE SHAPE EVIDENCE TRAVELS WITH AN ACCEPTED VERDICT TOO, not only with a
    # refusal (review of #405). `line_is_resolved`'s own docstring tells a reader
    # to watch the residual against its tolerance -- the margin is 1.29x on the
    # worst real partial measured -- and a verdict that records the number only
    # when it fails cannot show that margin moving. The gate's value is recorded
    # beside the two residuals so the pair is readable without going to look up
    # which default was in force; `max_resid_db` and `n_bins` are still
    # `partial_trajectory` defaults rather than members of the OP dicts, and
    # `detail` is not serialised on the accepted path, so the scorecard JSON
    # still cannot show this (Judge's non-blocking (2)/(3) on PR #405 -- the
    # remaining half is plumbing `detail` into `diagnostics`, which touches every
    # metric and is not this change).
    detail = dict(f_lo=f_lo, f_hi=f_hi, t1_ms=float(ts[i1] * 1e3),
                 balance1_db=balance1, headroom1_db=float(headroom[i1]),
                 n_points_above_floor=int(len(idxs)), n_points_total=int(len(ts)),
                 lo_resid_db=shapes["low"]["resid_db"],
                 lo_tau_ms=shapes["low"]["tau_ms"],
                 hi_resid_db=shapes["high"]["resid_db"],
                 hi_tau_ms=shapes["high"]["tau_ms"],
                 line_max_resid_db=shapes["low"]["max_resid_db"])
    later = idxs[ts[idxs] > ts[i1] + min_gap_ms * 1e-3]
    if len(later):
        i2 = int(later[-1])
        balance2 = 20.0 * math.log10(ah[i2] / al[i2])
        dt_ms = float((ts[i2] - ts[i1]) * 1e3)
        detail.update(t2_ms=float(ts[i2] * 1e3), balance2_db=balance2,
                     headroom2_db=float(headroom[i2]),
                     slope_db_per_ms=(balance2 - balance1) / dt_ms)
    return am.Estimate(balance1, True, "", detail, BALANCE_TRAJECTORY_DOMAIN)


def pitch_drop_hz(x, sr: int, band, *, early=(0.004, 0.018), late=(0.060, 0.150),
                  smooth_ms: float = 3.0, origin: int = 0) -> am.Estimate:
    """How far the voice's pitch falls between an early and a late window, in
    Hz, from the analytic phase derivative (`audio_measure.instantaneous_
    frequency`, ground-truthed against a known glide) of the band-limited body.

    NOT two windowed FFTs. A 30 ms window holds under three periods of a 90 Hz
    tom, so a spectrum of it cannot resolve the pitch at all, and the first
    version of this measurement was that -- it read the reference's drop as
    1.2 Hz where a phase derivative reads 7.

    Refuses when either window falls below `-30 dB` of the peak envelope,
    where the phase derivative is noise.

    **Its floor is about 2 Hz** -- the band-pass transient biases the early
    window by that much on a tone that does not move at all
    (`test_pitch_drop_hz_is_zero_for_a_steady_tone`). A reading inside +-2 Hz
    is "no measurable sweep", not "a small sweep".

    Ground truth: test_pitch_drop_hz_on_a_known_exponential_glide."""
    lo, hi = band
    x = np.asarray(x, dtype=np.float64)
    if am.is_silent(x):
        return am.Estimate(None, False, "silent", {})
    from scipy.signal import butter as _butter, sosfiltfilt as _sos
    sos = _butter(4, [max(lo, 5.0) / (sr / 2.0), min(hi, sr / 2.0 - 1.0) / (sr / 2.0)],
                  btype="band", output="sos")
    # The whole record, lead included: this is the one estimator here that
    # filters everything it is given, so the segment it hands `sosfiltfilt`
    # already begins in `prepare()`'s guaranteed silence. `origin` is where
    # t = 0 sits in it, so `early` and `late` mean what they meant before.
    y = _sos(sos, x)
    env = am.analytic_envelope(y)
    fi = am.instantaneous_frequency(y, sr, smooth_ms=smooth_ms)
    pk = float(env.max())
    out = []
    for name, (t0, t1) in (("early", early), ("late", late)):
        a, b = origin + int(t0 * sr), min(len(fi), origin + int(t1 * sr))
        if b - a < 16:
            return am.Estimate(None, False, f"{name} window too short", dict(n=b - a))
        if float(env[a:b].max()) < pk * 10 ** (-30.0 / 20.0):
            return am.Estimate(None, False,
                               f"{name} window is below -30 dB, where the phase "
                               f"derivative is noise", dict(window=name))
        out.append(float(np.median(fi[a:b])))
    return am.Estimate(out[0] - out[1], True, "", dict(early_hz=out[0], late_hz=out[1]))


def attack_ms(x, sr: int, *, window_ms: float = 4.0,
              onset_frac: float = 0.02) -> am.Estimate:
    """Onset to peak of the short-time RMS envelope, in ms.

    The RMS envelope, never the analytic one: a hi-hat's instantaneous
    amplitude beats by tens of dB and its analytic maximum lands on a beat.
    The window smears the answer by up to about one window, which is why the
    ground-truth test states a window-sized bound rather than an exact value,
    and why `docs/drum-verification.md` compares attack ratios rather than
    absolute attack times across different windows.

    Refuses silence and a record whose envelope peaks on its first sample.
    It does NOT refuse an attack faster than its own window -- it cannot see
    one, and reports about a window instead. That floor is stated rather than
    hidden, and it is why both sides of every comparison below are taken with
    the same window.

    Ground truth: test_attack_ms_finds_a_known_linear_rise,
    test_attack_ms_cannot_resolve_an_attack_shorter_than_its_window."""
    x = np.asarray(x, dtype=np.float64)
    if am.is_silent(x):
        return am.Estimate(None, False, "silent", {})
    env = am.rms_envelope(x, window_ms, sr)
    pk = int(np.argmax(env))
    if pk == 0:
        return am.Estimate(None, False, "envelope peaks on the first sample", dict(pk=pk))
    above = np.nonzero(env[: pk + 1] >= onset_frac * env[pk])[0]
    if not len(above):
        return am.Estimate(None, False, "no onset below the peak", dict(pk=pk))
    ms = (pk - int(above[0])) / sr * 1e3
    if ms <= 0.0:
        return am.Estimate(None, False, "no measurable rise", dict(ms=ms))
    return am.Estimate(ms, True, "", dict(peak_index=pk, window_ms=window_ms))



def find_line(x, sr: int, hz_nominal: float, *,
              search: float = LINE_SEARCH_FRAC) -> am.Estimate:
    """The frequency of the real partial nearest `hz_nominal`, not
    `hz_nominal`.

    #108: `tone_ratio_db` probed the cowbell at 800 and 540 Hz. **The
    machine's lines are 558.35 and 823.70 Hz.** Probing the same recording at
    trims inside Roland's own +-10 % swings the reference value from 8.79 to
    15.91 dB -- 7.1 dB against a 3.0 dB tolerance, and non-monotonically. The
    unit we have happens to sit where nominal probing reads 15.15 against
    15.21 on its true lines, which is luck and not method: a different 808, or
    this one after a trim adjustment, moves the reference by twice the
    tolerance with the instrument unchanged.

    This is the same failure as `refine_f0` before #87 -- a rig ASSUMING a
    frequency instead of measuring one. There, assuming pitch took a
    per-period residual from 0.6 % to 25 % because Mini V3 played 0.14 cents
    sharp.

    Refuses when the band holds no line, rather than returning the nominal:
    "there is no partial here" and "the partial is exactly where the chart
    says" are opposite findings and must not share a return value."""
    e = am.dominant_frequency(x, hz_nominal * (1 - search), hz_nominal * (1 + search), sr)
    if not e.ok:
        return am.Estimate(None, False,
                           f"no line within +-{search*100:.0f} % of {hz_nominal:.1f} Hz: "
                           f"{e.reason}", dict(nominal_hz=hz_nominal, **(e.detail or {})))
    return am.Estimate(e.value, True, "",
                       dict(nominal_hz=hz_nominal, found_hz=e.value,
                            offset_pct=100.0 * (e.value / hz_nominal - 1.0),
                            **(e.detail or {})))


def _amplitude_at(x, sr: int, hz: float, label: str) -> am.Estimate:
    """A WINDOWED coherent projection, which is the right primitive for a free
    ring: `tone_amplitude`'s rectangular projection is exact only over a whole
    number of periods, and a partial found by measurement never lands on one.
    The window's coherent gain is divided out, so a ratio of two of these is
    exact for partials further apart than its 8-bin main lobe."""
    e = am.windowed_tone_amplitude(x, hz, sr)
    if not e.ok:
        return am.Estimate(None, False, f"{label} {hz:.2f} Hz: {e.reason}", e.detail)
    return e


#: How many FFT bins apart the two lines must sit. MEASURED, against the
#: 8-bin figure `windowed_tone_amplitude`'s docstring states for itself: over a
#: full sweep of relative phase the ratio is exact to 0.0000 dB at 4 bins,
#: costs 0.22 dB at 3 and 3.45 dB at 2 (tools/probes/estimator_domains.py 4b).
#: So the docstring's bound is conservative by 2x and 4 bins is where the
#: measurement puts the last exact point -- encoding 8 would refuse readings
#: that are exact, which is the over-aggressive half of this failure.
TONE_RATIO_MIN_SEPARATION_BINS = 4.0

TONE_RATIO_DOMAIN = am.register_domain(am.ValidatedDomain(
    estimator="tone_ratio_db",
    axes=(
        am.DomainAxis(am.AXIS_SIGNAL_CLASS, values=("stationary",), enforced=False,
                      basis="a coherent projection over one fixed window. On a "
                            "DECAYING pair at rimshot speed (tau ~ 6 ms) the lines "
                            "are too broad for find_line to resolve and this "
                            "refuses -- measured, both for matched and for 4:1 "
                            "mismatched decay (tools/probes/estimator_domains.py 4d "
                            "and tools/probes/verify_109_claims.py 1b). It does not "
                            "report a biased ratio, which is the pre-#108 behaviour "
                            "the issue that asked for this file withdrew"),
        am.DomainAxis(am.AXIS_DETUNING, lo=-LINE_SEARCH_FRAC, hi=LINE_SEARCH_FRAC,
                      units="fraction off the nominal frequency",
                      basis="the TR-808's own +-10 % component tolerance, which is "
                            "find_line's search band. Measured EXACT to 0.0008 dB "
                            "at 0/1/5/9/9.9 % off nominal, and a REFUSAL at 15 % "
                            "(tools/probes/estimator_domains.py 4a). This is the "
                            "post-#108 behaviour; the pre-#108 losses of 7.3 dB at "
                            "1 % and 16.0 dB at 5 % are withdrawn and are NOT what "
                            "this domain describes"),
        am.DomainAxis(am.AXIS_PARTIAL_SEPARATION, lo=TONE_RATIO_MIN_SEPARATION_BINS,
                      units="FFT bins between the two found lines",
                      basis="measured over a full sweep of relative phase: 0.0000 dB "
                            "of error at 4 bins and wider, 0.22 dB at 3, 3.45 dB at "
                            "2, 5.24 dB at 1 (tools/probes/estimator_domains.py 4b). "
                            "windowed_tone_amplitude's docstring claims 8 bins; the "
                            "measurement says that is conservative by 2x"),
        am.DomainAxis(am.AXIS_RECORD_LENGTH, lo=4.0,
                      units="FFT bins the +-search band spans",
                      basis="what binds is find_line's search band holding a "
                            "resolvable peak, not windowed_tone_amplitude's 12 "
                            "periods: measured exact at 4.3 bins of search band "
                            "(40 ms at 540 Hz) and REFUSED at 3.2 "
                            "(tools/probes/estimator_domains.py 4c)"),
        am.DomainAxis(am.AXIS_SNR, lo=6.0, units="dB of peak prominence in the "
                      "search band",
                      basis="dominant_frequency's own min_prominence_db, which is "
                            "what find_line refuses on"),
        am.DomainAxis(am.AXIS_DECAY_RATE, enforced=False,
                      basis="not separately bounded: differential decay shows up "
                            "here as lines too broad to resolve, and the "
                            "signal_class axis above is where that is recorded"),
    ),
    worst_error="0.0008 dB over +-10 % of detuning on stationary two-tone "
                "signals, at 4 bins of separation and wider",
    evidence=("tools/probes/estimator_domains.py section 4",
              "tools/probes/verify_109_claims.py section 1",
              "tools/test_run_case.py::test_tone_ratio_db_of_two_known_sines",
              "tools/test_run_case.py::"
              "test_tone_ratio_db_finds_a_detuned_line_the_nominal_probe_misses"),
    notes="#108 replaced the nominal-probe estimator with this find_line-based "
          "one. The figures in #115's own table (-7.3 dB at 1 % detuning, "
          "-16.0 at 5 %, -8.7 on differential decay) describe the ESTIMATOR "
          "THAT WAS REPLACED and were withdrawn by that issue's own verified "
          "corrections; verify_109_claims.py is the regression guard against "
          "them being reinstated as a baseline.",
))


def tone_ratio_db(x, sr: int, hz_num: float, hz_den: float, *,
                  search: float = LINE_SEARCH_FRAC,
                  min_separation_bins: float | None = TONE_RATIO_MIN_SEPARATION_BINS
                  ) -> am.Estimate:
    """Level of the partial NEAR `hz_num` over the partial NEAR `hz_den`, in
    dB: both lines are found in the record and then measured between (#108).

    The nominal frequencies are search centres, not probe points. On this unit
    it changes the answer by 0.06 dB, which is exactly why it is worth doing
    now, while it is a no-op, rather than after a reference swap makes it a
    mystery.

    ITS DOMAIN IS `TONE_RATIO_DOMAIN`, AND IT REFUSES OUTSIDE IT (#115)
    -------------------------------------------------------------------
    Three of its four axes were already enforced, by machinery that did not
    say what it was enforcing: detuning past +-10 % and a search band too
    narrow to hold a peak both come back from `find_line`, and a record too
    short to project comes back from `windowed_tone_amplitude`. The one that
    was NOT checked is PARTIAL SEPARATION -- two nominal frequencies close
    enough that both searches land on the SAME line return 0.0 dB, a number
    with no refusal anywhere in it. That is now refused, at the separation
    measurement puts the last exact reading at rather than the one the window's
    docstring claims.

    Pass `min_separation_bins=None` to measure the unresolved case on purpose.

    Ground truth: test_tone_ratio_db_of_two_known_sines,
    test_tone_ratio_db_finds_a_detuned_line_the_nominal_probe_misses,
    test_tone_ratio_db_refuses_two_lines_inside_one_main_lobe."""
    fn, fd = find_line(x, sr, hz_num, search=search), find_line(x, sr, hz_den, search=search)
    if not fn.ok:
        return am.Estimate(None, False, f"numerator: {fn.reason}", fn.detail,
                           TONE_RATIO_DOMAIN)
    if not fd.ok:
        return am.Estimate(None, False, f"denominator: {fd.reason}", fd.detail,
                           TONE_RATIO_DOMAIN)
    if min_separation_bins is not None and len(x):
        bins = abs(fn.value - fd.value) * len(x) / sr
        if bins < min_separation_bins:
            return TONE_RATIO_DOMAIN.refuse(
                am.AXIS_PARTIAL_SEPARATION, bins, lo=min_separation_bins,
                num_hz=fn.value, den_hz=fd.value,
                num_nominal_hz=hz_num, den_nominal_hz=hz_den,
                bin_hz=sr / len(x))
    a = _amplitude_at(x, sr, fn.value, "numerator")
    b = _amplitude_at(x, sr, fd.value, "denominator")
    if not a.ok:
        return am.Estimate(None, False, a.reason, a.detail, TONE_RATIO_DOMAIN)
    if not b.ok:
        return am.Estimate(None, False, b.reason, b.detail, TONE_RATIO_DOMAIN)
    if a.value <= 0 or b.value <= 0:
        return am.Estimate(None, False, "a line measured at zero amplitude",
                           dict(num=a.value, den=b.value), TONE_RATIO_DOMAIN)
    return am.Estimate(20.0 * math.log10(a.value / b.value), True, "",
                       dict(num=a.value, den=b.value,
                            num_hz=fn.value, den_hz=fd.value,
                            num_nominal_hz=hz_num, den_nominal_hz=hz_den,
                            num_offset_pct=fn.detail["offset_pct"],
                            den_offset_pct=fd.detail["offset_pct"],
                            separation_bins=abs(fn.value - fd.value) * len(x) / sr),
                       TONE_RATIO_DOMAIN)


def difference_tone_db(x, sr: int, hz_hi: float, hz_lo: float, *,
                       search: float = LINE_SEARCH_FRAC) -> am.Estimate:
    """Level at the DIFFERENCE of the two real partials, over the upper one,
    in dB.

    The difference tone is not a line to be searched for -- the whole point of
    the metric is that it should not be there -- so its frequency is DERIVED
    from the two lines that were found rather than looked for as a peak. That
    is still #108's fix: the frequency probed comes from measurement and not
    from a chart. Searching for a peak here would be the opposite error,
    because "no peak at the difference frequency" is the PASSING case and must
    not come back as a refusal.

    Ground truth: test_difference_tone_db_probes_the_measured_difference."""
    fh, fl = find_line(x, sr, hz_hi, search=search), find_line(x, sr, hz_lo, search=search)
    if not fh.ok:
        return am.Estimate(None, False, f"upper partial: {fh.reason}", fh.detail)
    if not fl.ok:
        return am.Estimate(None, False, f"lower partial: {fl.reason}", fl.detail)
    f_diff = fh.value - fl.value
    if f_diff <= 0 or f_diff >= sr / 2:
        return am.Estimate(None, False, "the difference frequency is outside (0, Nyquist)",
                           dict(hi_hz=fh.value, lo_hz=fl.value, diff_hz=f_diff))
    a = _amplitude_at(x, sr, f_diff, "difference tone")
    b = _amplitude_at(x, sr, fh.value, "upper partial")
    lo_a = _amplitude_at(x, sr, fl.value, "lower partial")
    if not a.ok:
        return a
    if not b.ok:
        return b
    if not lo_a.ok:
        return lo_a
    if a.value <= 0 or b.value <= 0:
        return am.Estimate(None, False, "a line measured at zero amplitude",
                           dict(num=a.value, den=b.value))

    # THE FLOOR, MEASURED (#92). Two partials 60 dB above the thing being
    # looked for leak into its bin, and a projection that reports that leakage
    # as a difference tone is the "25 dB of separation" failure again -- the
    # rectangular projection this replaced read our render's difference tone at
    # -41 dB where the windowed one reads -102. So the same two partials are
    # resynthesised alone, at the amplitudes measured here, and projected at
    # the same difference frequency: whatever that reads is leakage, because
    # the synthetic signal has no difference tone in it at all.
    n = len(x)
    t = np.arange(n) / sr
    leak = (b.value * np.sin(2 * math.pi * fh.value * t)
            + lo_a.value * np.sin(2 * math.pi * fl.value * t))
    fl_e = am.windowed_tone_amplitude(leak, f_diff, sr)
    floor = float(fl_e.value) if fl_e.ok else 0.0
    floor_db = 20.0 * math.log10(floor / b.value) if floor > 0 else float("-inf")
    value = 20.0 * math.log10(a.value / b.value)
    detail = dict(num=a.value, den=b.value, diff_hz=f_diff,
                  hi_hz=fh.value, lo_hz=fl.value,
                  hi_nominal_hz=hz_hi, lo_nominal_hz=hz_lo,
                  floor_db=floor_db, headroom_db=value - floor_db,
                  floor_margin_db=FLOOR_MARGIN_DB)
    if value < floor_db + FLOOR_MARGIN_DB:
        # `harmonic_signature` already does exactly this -- it returns None for
        # any harmonic within 6 dB of its measured floor -- and that pattern is
        # right. A row at the floor reports the estimator, not the signal.
        return am.Estimate(None, False,
                           f"the difference tone at {f_diff:.1f} Hz reads {value:.1f} dB, "
                           f"within {FLOOR_MARGIN_DB:.0f} dB of the {floor_db:.1f} dB the "
                           f"two partials leak into that bin by themselves: there is no "
                           f"difference tone here to measure, only the window", detail)
    return am.Estimate(value, True, "", detail)


def worst_event_offset_ms(x, sr: int, scheduled_s, *, group_s: float = 0.020) -> am.Estimate:
    """Worst |detected onset - scheduled time| over a render, in ms.

    Scheduled hits closer together than `group_s` are one event: two stops
    struck in the same frame produce one onset and counting them as two would
    make a correct render look like a miss. Refuses -- rather than matching
    greedily and reporting a plausible number -- when the detected count does
    not equal the scheduled group count, because then the pairing is a guess.

    The detector's minimum gap is taken from the SCHEDULE, at half the smallest
    interval in it. That is a property of the stimulus we wrote, not of the
    result: without it, a bass drum whose T20 (348 ms) outlasts the gap between
    its own hits (363 ms) beats against its own ring and reads 12 onsets where
    10 were written. It is never allowed below `audio_measure.onsets`'s own
    20 ms default, so it can only ever reject rises closer together than the
    stimulus can contain.

    Ground truth: test_worst_event_offset_ms_on_bursts_at_known_times,
    test_worst_event_offset_ms_survives_hits_that_ring_into_each_other."""
    groups: list[float] = []
    for t in sorted(scheduled_s):
        if not groups or t - groups[-1] > group_s:
            groups.append(float(t))
    gaps = [b - a for a, b in zip(groups, groups[1:])]
    min_gap = max(0.020, 0.5 * min(gaps)) if gaps else 0.020
    all_found = [i / sr for i in am.onsets(x, sr, min_gap_s=min_gap)]
    lo, hi = groups[0] - 0.020, groups[-1] + min_gap
    found = [t for t in all_found if lo <= t <= hi]
    outside = len(all_found) - len(found)
    detail = dict(scheduled=len(groups), detected_in_window=len(found),
                  min_gap_s=round(min_gap, 4), onsets_outside_the_schedule=outside)
    if len(found) != len(groups):
        return am.Estimate(None, False,
                           "detected onsets do not match the scheduled events", detail)
    worst = max(abs(f - g) for f, g in zip(found, groups)) * 1e3
    return am.Estimate(worst, True, "", detail)


# ===========================================================================
# 3. Signal preparation, identical on both sides. Nothing is resampled: the
#    references are 44.1 kHz and our renders 48 kHz, and every metric here is
#    rate-independent.
#
#    THE PRE-ONSET LEAD (#101, #103, docs/analysis-conventions.md sections 0-2)
#    --------------------------------------------------------------------------
#    `scipy.signal.sosfiltfilt` defaults to `padtype='odd'` and pads by
#    `3*(2*len(sos)+1 - ...)` samples, extended ODDLY through the first sample.
#    Hand it a segment that begins at full amplitude and it manufactures an
#    edge; hand it one that begins in silence and the extension is exactly
#    zero. So the lead a segment carries before the strike is not cosmetic --
#    it decides whether a band split is the sound or the filter.
#
#    `prepare()` used to trim to `max(0, onset - 1 ms)`, and **the `max(0, ...)`
#    was the whole bug**: every one of the sixteen Fischer references crosses
#    2 % of peak within 5-52 samples, so the clamp fired on all sixteen and the
#    reference side got 0.11-1.18 ms of lead while our renders -- which begin
#    with 10 ms of digital silence -- got exactly 1.00 ms. Two sides of every
#    comparison, filtered under different boundary conditions, and nothing in
#    the record said so. #101 measured 6.07 dB of it against a 3.0 dB
#    tolerance on the congas.
#
#    Both numbers are inside or barely outside the pad, which is why neither is
#    enough. The pad is COMPUTED here rather than quoted, because both issues
#    quoted 12-15 samples: that is the figure for a 4th-order LOW-pass. The
#    band-pass this code builds is 8th order overall -- 4 sections, 27 samples,
#    0.562 ms at 48 kHz and 0.612 ms at 44.1 kHz.
# ===========================================================================
def _sosfiltfilt_padlen(sos) -> int:
    """`scipy.signal.sosfiltfilt`'s own default pad length, from its own
    formula. Computed and not quoted: see above."""
    sos = np.asarray(sos)
    return int(3 * (2 * len(sos) + 1
                    - min((sos[:, 2] == 0).sum(), (sos[:, 5] == 0).sum())))


def _bandpass_sos(sr: int, lo: float, hi: float, order: int = 4):
    return butter(order, [max(lo, 5.0) / (sr / 2.0), min(hi, sr / 2.0 - 1.0) / (sr / 2.0)],
                  btype="band", output="sos")


#: 27 samples, for every 4th-order band-pass in this file and in
#: `audio_measure.band_energy`. Independent of the rate and of the band edges:
#: it is a function of the section count alone.
BANDPASS_PADLEN = _sosfiltfilt_padlen(_bandpass_sos(48000, 20.0, 400.0))

#: The lead every analysed segment gets before the strike, on BOTH sides.
#: `docs/analysis-conventions.md` section 1: at least 10 ms, or 20x the
#: filter's `padlen`, whichever is larger. 20 x 27 = 540 samples wins at both
#: our rates -- 11.25 ms at 48 kHz, 12.24 ms at 44.1 kHz. Measured there: the
#: band split is settled to 0.12 dB by 2 ms of lead and to 0.001 dB by 10 ms.
LEAD_MS = 10.0
LEAD_PADLENS = 20

#: Where t = 0 sits for every window in section 6: 1 ms before the onset, which
#: is where it has always sat. The lead is added BEFORE it rather than shifting
#: it, so that this change moves numbers for one reason and not two.
TRIM_MS = 1.0

#: The crossing that marks the onset, and the level below which a record counts
#: as not yet sounding.
ONSET_FRAC = 0.02


def required_lead_samples(sr: int) -> int:
    """True silence before t = 0, in samples. Stated in SAMPLES because
    `padlen` is a sample count: the same millisecond figure is a different
    number of pads at 44.1 and 48 kHz."""
    return max(int(round(LEAD_MS * 1e-3 * sr)), LEAD_PADLENS * BANDPASS_PADLEN)


def _onset_index(x, pk: float | None = None) -> int:
    x = np.asarray(x)
    pk = float(np.abs(x).max()) if pk is None else pk
    return int(np.argmax(np.abs(x) > ONSET_FRAC * pk))


def prepare(x, sr: int, *, side: str = "the recording") -> np.ndarray:
    """DC out from the PRE-ONSET region, trimmed so that exactly
    `required_lead_samples(sr) + 1 ms` of TRUE silence precedes the strike,
    peak-normalised.

    **The lead is guaranteed, not attempted.** When the record cannot supply
    it, the missing part is made of digital silence -- an operation that cannot
    change what the machine did, and the one `test_prepare_is_unchanged_by_
    prepended_silence` asserts is free. When the record cannot support even
    that, because it begins at or above the onset threshold and so was cut
    INTO the strike, this REFUSES. A clamp was what produced #101: it turned a
    missing precondition into a number.

    **Not by subtracting the mean of the whole buffer, and that is not a style
    choice.** These are single strikes in a buffer seconds long, so the mean of
    the whole thing is a constant offset left across every silent sample after
    the voice has gone. A constant has constant energy density and never
    decays, so it dominates a backward-integrated energy curve: it put 0.19 %
    of the rimshot's energy in a floor that never ended and `schroeder_t20`
    duly reported a **4.5-second** T20 for a 15 ms sound. A 20 Hz zero-phase
    high-pass removes the references' converter DC without adding anything.

    The DC estimate needs a pre-onset region to estimate FROM, so it is only
    taken when the record itself supplies 5 ms of one. **None of the sixteen
    Fischer references does** -- they carry 5 to 52 pre-onset samples and a
    converter offset of 0.1-0.4 % of peak, which is therefore left in place,
    exactly as it was before this change. `lead_report()` records that per
    side so it is visible rather than assumed. It is not corrected here
    because it is a separate defect from the one this function is fixing, and
    fixing two things at once makes neither attributable.

    The level-matched copy is what every metric below is taken on, and that is
    not a convenience: the Fischer set states that LEVEL was pinned at maximum
    for every voice, so its levels between voices are not the machine's. Every
    metric here is a frequency, a time or a ratio, all invariant under the
    normalisation; the original-gain peak and RMS are recorded in the result's
    diagnostics so the discarded information is still on record."""
    x = np.asarray(x, dtype=np.float64)
    # BOTH sides of every comparison pass through here before any metric sees
    # them, so this is where this runner asserts that what it was handed is made
    # of numbers -- BEFORE `is_silent`, which a NaN DEFEATS rather than trips
    # (NaN <= 1e-9 is False, so a NaN record is pronounced "not silent"; #133,
    # #134). Without this the refusal below still fired, but for the WRONG
    # reason: `np.abs(x) > ONSET_FRAC * nan` is False everywhere, so the onset
    # landed at index 0 and a NaN render was reported as "cut into the strike".
    # A misdiagnosis in a refusal is how an hour goes into the wrong apparatus.
    try:
        am.require_finite(x, side)
    except am.NonFiniteAudio as why:
        raise Refused(str(why)) from why
    if am.is_silent(x):
        return x
    pk = float(np.abs(x).max())
    i = _onset_index(x, pk)
    need = required_lead_samples(sr) + int(round(TRIM_MS * 1e-3 * sr))
    # DC from the PRE-ONSET region, where there is no voice to bias it, and
    # only when the record supplies enough of one to estimate from. A
    # zero-phase high-pass would do the job too and was tried, but filtfilt is
    # not causal: a 20 Hz first-order high-pass puts a precursor tens of ms
    # AHEAD of a sharp strike, which moved the trim point back and read the
    # rimshot's 2 ms attack as 11 ms.
    dc = float(x[:i].mean()) if i >= int(5e-3 * sr) else 0.0
    if i >= need:
        y = x[i - need:] - dc
    else:
        if i == 0:
            raise Refused(
                f"{side} begins at or above {ONSET_FRAC*100:.0f} % of its own peak: it was "
                f"cut into the strike, so there is no pre-onset region and prepending "
                f"silence would manufacture the very edge the lead exists to avoid. "
                f"{required_lead_samples(sr)} samples of true lead are required and 0 "
                f"are available")
        y = np.concatenate([np.zeros(need - i, dtype=np.float64), x - dc])
    p = float(np.abs(y).max())
    return y / p if p > 0 else y


def lead_report(x, sr: int) -> dict:
    """What `prepare()` did to one side, for the result record.

    Section 8 row 12 and #103: nothing in a result used to state the windowing
    convention, and a number that cannot be re-derived can only be re-trusted.
    `dc_removed` is here because the answer for every Fischer reference is
    `false` and that should be readable rather than inferred from the code."""
    x = np.asarray(x, dtype=np.float64)
    if am.is_silent(x):
        return {"silent": True}
    pk = float(np.abs(x).max())
    i = _onset_index(x, pk)
    lead = required_lead_samples(sr)
    need = lead + int(round(TRIM_MS * 1e-3 * sr))
    from_record = min(i, need)
    return {
        "onset_index": i,
        "onset_ms_into_the_record": round(i / sr * 1e3, 4),
        "lead_samples": lead,
        "lead_ms": round(lead / sr * 1e3, 4),
        "trim_ms": TRIM_MS,
        "lead_from_the_record_samples": int(from_record),
        "lead_manufactured_samples": int(max(0, need - i)),
        "junction_level_frac_of_peak": round(float(abs(x[0])) / pk, 6),
        "dc_removed": bool(i >= int(5e-3 * sr)),
        "dc_frac_of_peak": round(float(x[:max(i, 1)].mean()) / pk, 8),
        "padtype": "odd (scipy default)",
        "bandpass_padlen_samples": BANDPASS_PADLEN,
        "lead_in_padlens": round(lead / BANDPASS_PADLEN, 2),
        "convention": ("both sides are trimmed so that exactly lead_samples + trim_ms "
                       "of TRUE silence precede the strike; t = 0 for every window is "
                       "trim_ms before the onset, and the lead sits before it"),
    }


def window(y, sr: int, t0: float, t1: float | None) -> np.ndarray:
    """The analysis window [t0, t1), measured from `TRIM_MS` before the onset.

    `prepare()` puts `required_lead_samples(sr)` samples of silence in front of
    that origin, so the indices here are offset by it. The times in section 6's
    plans therefore mean exactly what they meant before this change."""
    o = required_lead_samples(sr)
    a = o + int(t0 * sr)
    b = len(y) if t1 is None else min(len(y), o + int(t1 * sr))
    return y[a:b]


def window_with_lead(y, sr: int, t0: float, t1: float | None) -> tuple:
    """The same window, but starting at the front of `prepare()`'s guaranteed
    lead instead of at `t0`, and how many samples of it precede `t0`.

    **Everything that zero-phase filters goes through this**, so the filter
    always meets the segment's edge in silence rather than mid-strike. The
    caller either drops the returned prefix afterwards (`_bandpass`) or is
    summing energy, which leading silence cannot change (`band_energy`)."""
    o = required_lead_samples(sr)
    a = o + int(t0 * sr)
    b = len(y) if t1 is None else min(len(y), o + int(t1 * sr))
    return y[:b], min(a, b)


def highpass(y, sr: int, hz: float, order: int = 4) -> np.ndarray:
    sos = butter(order, hz / (sr / 2.0), btype="highpass", output="sos")
    return sosfiltfilt(sos, y)


# ===========================================================================
# 4. The reference side
# ===========================================================================
# The Fischer file each of the sixteen sounds is compared against, at Roland's
# own June-1981 tuning chart -- every knob at 12 o'clock, the setting the case
# file calls "the documented reference setting". Taken from `model/drum_verify.py`
# rather than copied: a second copy of a reference mapping is a second thing to
# go stale, and this one gained eight entries while this runner was being written.
REF_MAIN = dv.REF_MAIN

#: A precondition of the apparatus failed. REFUSED is a first-class outcome
#: here, distinct from pass and from fail: the case is written as a no-verdict
#: carrying this reason, and never as a number. Defined in
#: `preparation_contract` (#163) so that the pair-site contract raises THIS
#: class, which every caller of `drum_measurements` already turns into a
#: REFUSED record; `rc.Refused` is the same object it always was to them.
Refused = prep_contract.Refused


def require_int16_pcm(x, path, refuse=Refused):
    """REFUSE any WAV the `/32768.0` full-scale divisor is not correct for (#1117).

    `/32768` is only the 16-bit divisor: `scipy.io.wavfile.read` returns 24-bit
    PCM as left-justified int32, which that divisor reads 96 dB hot, and
    float32 or uint8 files are wrong by other factors, with nothing raised.
    Same refusal shape as `model/test_discrimination.read_wav` (#817)."""
    if x.dtype != np.int16:
        raise refuse(f"{path}: {x.dtype} samples, expected 16-bit PCM (int16)")


def load_reference(voice: str, refdir: pathlib.Path, inject: str = "") -> tuple:
    rel, setting = REF_MAIN[voice]
    if inject == "REF_MISSING":
        rel = "bd8/NO-SUCH-FILE.WAV"
    path = refdir / rel
    if not refdir.exists():
        raise Refused(f"reference corpus not at {refdir} -- clone "
                      f"tidalcycles/sounds-tr808-fischer or set {REFS_ENV}")
    if not path.exists():
        raise Refused(f"reference recording missing: {rel} under {refdir}")
    sr, x = wavfile.read(str(path))
    raw = x                       # keep the dtype: the width guard below needs it
    x = np.asarray(x, dtype=np.float64)
    if x.ndim > 1:
        x = x.mean(axis=1)
    x = x / 32768.0
    # The external corpus is a WAV this repository did not write, so finiteness
    # is a precondition to assert, not to assume -- and it is asserted BEFORE
    # the silence test because a NaN defeats that test instead of tripping it
    # (#133's seven-check miss, generalised by #134).
    try:
        am.require_finite(x, f"reference recording {rel}")
    except am.NonFiniteAudio as why:
        raise Refused(str(why)) from why
    # Width guard (#1117) goes AFTER the finiteness assert, not before: an int16
    # file cannot hold a NaN, so guarding first would make `require_finite`
    # unreachable here (a float32 NaN would get the format refusal instead).
    # Nothing between the read and this line depends on the sample width.
    require_int16_pcm(raw, path)
    if am.is_silent(x):
        raise Refused(f"reference recording {rel} is silent")
    if inject == "REF_F0_20PCT":
        # Resample by 1.2 in time, which moves every frequency in it by -20 %:
        # twice the frequency tolerance, so a correct runner must report fail.
        n = int(len(x) * 1.2)
        x = np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x)
    return x, int(sr), rel, setting


# ===========================================================================
# 5. Our side
# ===========================================================================
# The cymbal and the open hat ring for over a second; a render that ends before
# the decay does cannot have its own decay read off it, and `schroeder_t20`
# refuses exactly that. These are `drums_fx_render.solo_renders`'s own spans.
SOLO_SECONDS = {"CY": 3.6, "OH": 3.6}


def _gate_the_sum(kit: list) -> list:
    """INJECTED CONTROL `CB_GATE_THE_SUM`: DR 0010's defect put back. The
    cowbell's two per-oscillator paths become ONE path taking SRC_SQPAIR --
    the two squares summed before a single swing gate, nl(a + b) -- and the
    other path is switched off. SQPAIR is SQ 4 + SQ 5 term for term, so the
    level is unchanged and only the intermodulation is new. The one-sided
    "unwanted difference tone" must still fail this."""
    import drums_fx as dx
    img = dict(kit)
    cb = sorted(a for a in range(dx.A_PATH, dx.A_PATH + dx.N_PATH)
                if a in img and ((img[a] >> 20) & 31) == dx.M_CBBP
                and (img[a] & 31) in (dx.SRC_SQ + dx.SQPAIR[0], dx.SRC_SQ + dx.SQPAIR[1]))
    if len(cb) != 2:
        raise Refused(f"CB_GATE_THE_SUM expects the cowbell's two per-oscillator "
                      f"paths and found {len(cb)}: the kit is not the one DR 0010 describes")
    img[cb[0]] = (img[cb[0]] & ~31) | dx.SRC_SQPAIR
    img[cb[1]] = dx.path_word(dx.SRC_OFF, dx.ENV_NONE, dest=dx.DEST_MIX)
    return sorted(img.items())


DRUM_SOLO_HIT_FRAME = 480               # int(0.01 * dx.SR); the lead the windower needs


def render_drum_solo(sound: str, accent: float = 1.0, inject: str | None = None,
                     hit_frame: int | None = None, frames: int | None = None) -> tuple:
    """One hit of one SOUND from the kit that ships, rendered here and now
    through the register interface -- never a committed WAV, so what is
    measured is the design as it stands.

    Sixteen sounds sit on eleven circuits and five of them are pairs sharing
    one, so the circuit is switched to the named sound with `kit_with_sounds`
    before the hit: rendering LC by striking the LT stop would measure the
    low tom and call it a conga.

    `hit_frame` and `frames` move the strike and the render length; both
    default to the scorecard's own render and no case uses anything else. They
    exist for the integrated-RTL anchor (tools/score_drum_i2s.py), where the
    chip's strike lands wherever the SPI link puts it and the CONTROLLED
    comparison -- is the decoded wire the fixed model? -- has to be made at the
    frame the strike actually landed in. The noise LFSR free-runs, so a render
    whose strike is in a different frame is a different waveform even when the
    engine is bit-identical, which is precisely what this parameter isolates."""
    import drums_fx as dx
    if sound not in dx.SOUND_NAMES:
        raise Refused(f"{sound} is not one of the sixteen sounds the kit implements "
                      f"({', '.join(dx.SOUND_NAMES)})")
    stop = dx.SOUND_STOP[sound]
    seconds = SOLO_SECONDS.get(sound, 2.2)
    n = int(seconds * dx.SR) if frames is None else int(frames)
    hit = DRUM_SOLO_HIT_FRAME if hit_frame is None else int(hit_frame)
    if hit < 0 or hit >= n:
        raise Refused(f"the strike must fall inside the render ({hit} of {n} frames)")
    d = dx.DrumsFx()
    kit = dx.kit_with_sounds(sound)
    if inject == "CB_GATE_THE_SUM":
        if sound != "CB":
            raise Refused(f"CB_GATE_THE_SUM is a cowbell control; {sound} does not "
                          f"strike the cowbell, so it would inject nothing")
        kit = _gate_the_sum(kit)
    dm, bd = d.play(dx.hit_writes([(hit, stop, accent)], kit), n)
    g = dx.accent_reg(0.45)
    out = dx.output_fx(np.zeros(n), 0, dm, g, bd, g)
    return np.asarray(out, dtype=np.float64) / 32768.0, dx.SR


def _bass_line(notes, bpm: float, kw: dict, start_s: float, gate_frac: float = 0.9):
    """The patch's own note list placed on the 16th grid of the case's tempo:
    one note every other 16th, so two bars hold eight notes."""
    step = 60.0 / bpm / 4.0
    return [(start_s + i * 2 * step, n, 2 * step, dict(kw, gate=2 * step * gate_frac))
            for i, n in enumerate(notes)]


# Two bars at 124 BPM, the tempo the ensemble cases state. Sparse is the
# reference 808 groove; dense adds the tom and clap rows of
# model/drums_fx_render.py, which puts several stops in the same frame.
PATTERN_DENSE_EXTRA = {"LT": "....x.x.....xx..", "MT": "..x.......x...x.",
                       "HT": "..x.......x...x.", "CP": "....X.......X...",
                       "CB": "x..x..x...x..x.."}


def render_ensemble(patch_name: str, dense: bool, seconds: float = 6.0,
                    bpm: float = 124.0) -> dict:
    """The final output and the per-bus stems, from one render.

    Stems are the SAME buses through the SAME output stage with the other two
    sources zeroed, so "does the output equal the sum of the stems" is a
    question about `drums_fx.output_fx`'s one hard rail and nothing else."""
    import drums_fx as dx
    import voice_fx as vf
    import patches

    name, seq, _ = next(p for p in patches.MONO if p[0].endswith(patch_name))
    kw = dict(seq[0][3])
    notes = [ev[1] for ev in seq]
    n = int(seconds * dx.SR)

    line = _bass_line(notes, bpm, kw, start_s=0.05)
    v = vf.VoiceFx()
    vf.render_mono_fx(line, seconds, v)
    vca = v.trace["vca"]

    pattern = dict(dx.PATTERN_808)
    if dense:
        for k, row in PATTERN_DENSE_EXTRA.items():
            pattern[k] = row
    hits = [h for h in dx.pattern_hits(pattern, bpm=bpm, bars=2, start_s=0.05) if h[0] < n - 2]
    d = dx.DrumsFx()
    dm, bd = d.play(dx.hit_writes(hits, dx.kit_808()), n)

    g = dx.accent_reg(0.45)
    zero = np.zeros(n, dtype=np.int64)
    mix = dx.output_fx(vca, vf.VOL_REF, dm, g, bd, g)
    stems = {
        "voice": dx.output_fx(vca, vf.VOL_REF, zero, 0, zero, 0),
        "drum-mix": dx.output_fx(zero, 0, dm, g, zero, 0),
        "body": dx.output_fx(zero, 0, zero, 0, bd, g),
    }

    # Event timing is asked PER STOP, each row rendered alone through the same
    # path. On the mixed drum bus it cannot be asked at all: a sum of eight
    # voices beats by several dB, so `audio_measure.onsets` finds rises in the
    # tail that are no strike and misses a hat under a ringing kick -- measured,
    # 19 detections against 18 scheduled events, five of them after the last
    # hit. That is a limit of onset detection on a mixture, not of the render,
    # and the well-posed version of the same question is one stop at a time.
    per_stop = {}
    for stop_name in sorted(pattern):
        s_i = dx.SOUND_STOP[stop_name]
        rows = [h for h in hits if h[1] == s_i]
        if not rows:
            continue
        d1 = dx.DrumsFx()
        dm1, bd1 = d1.play(dx.hit_writes(rows, dx.kit_808()), n)
        one = dx.output_fx(zero, 0, dm1, g, bd1, g)
        per_stop[stop_name] = (np.asarray(one, dtype=np.float64),
                               sorted(h[0] / dx.SR for h in rows))

    return dict(mix=np.asarray(mix, dtype=np.float64),
                stems={k: np.asarray(s, dtype=np.float64) for k, s in stems.items()},
                per_stop=per_stop,
                hits_s=sorted(h[0] / dx.SR for h in hits),
                patch=name, bpm=bpm, sr=dx.SR, n=n,
                render="voice_fx %s + drums_fx %s groove, %.0f BPM, 2 bars, "
                       "buses 0.45/0.45, no limiter"
                       % (name, "dense" if dense else "sparse", bpm))


# ===========================================================================
# 6. The measurement plans, one per case.
#
# A plan is a list of (metric name, units, estimator, tolerance rule). The
# metric NAMES are exactly the case's `required_measurements`, because
# tools/scorecard.py invalidates a case whose required component is missing --
# and it should: the cheapest route to a better score is to stop measuring the
# inconvenient thing.
# ===========================================================================
# Per-sound analysis settings come from `model/drum_verify.py`'s own tables --
# BAND (where the voice lives), SPLIT_HZ (what separates its body from its air
# or noise) and ENV_WIN_MS (a window spanning several periods of its own
# fundamental). Imported, not copied, for the same reason as REF_MAIN.
BAND, SPLIT_HZ, ENV_WIN_MS = dv.BAND, dv.SPLIT_HZ, dv.ENV_WIN_MS

#: How far the backward-integrated energy curve may depart from a straight line
#: before its T20 is refused: 6 dB over the 20 dB range it is fitted across.
MAX_T20_RESIDUAL_DB = 6.0


def _t20_ms(t0: float = 0.0, t1: float | None = None, band=None):
    """Decay as T20 off the backward-integrated energy curve
    (`audio_measure.schroeder_t20`), for EVERY voice, and never a single
    exponential's tau.

    This was `decay_tau` and it refused five of the eight references outright:
    "not a single exponential", residuals of 4 to 23 dB. It was right to. The
    hats, the cowbell and the cymbal are sums of incommensurate squares whose
    envelope beats by 6-10 dB, and the clap is three bursts over a tail -- two
    exponentials, and a single tau fitted across them is the error that had the
    snare's TONE law withdrawn (`docs/discrimination.md` section 2).

    The right response to a refused precondition is an estimator whose
    precondition holds, not a looser threshold on the first one. T20 off the
    Schroeder curve assumes no model at all: the curve is monotone by
    construction, so beating cannot make it read a trough, and on a signal that
    IS a single exponential it equals ln(10)*tau exactly
    (`test_schroeder_t20_equals_ln10_tau_on_a_damped_sinusoid`). It is also the
    convention Roland's own chart column is comparable to."""
    def f(y, sr):
        seg = window(y, sr, t0, t1) if band is None else _bandpass(y, sr, band, t0, t1)
        e = am.schroeder_t20(seg, sr)
        if not e.ok:
            return e
        # A T20 fitted across a KNEE is not a decay time. The Schroeder curve
        # is monotone but it need not be straight -- a voice that decays and
        # then sits on a floor gives a line fit that is neither. The estimator
        # reports the worst residual; this refuses past MAX_T20_RESIDUAL_DB of
        # it, which is 30 % non-linearity over the 20 dB range and is the same
        # bound on both sides of every comparison.
        r = float(e.detail.get("residual_db", 0.0))
        if r > MAX_T20_RESIDUAL_DB:
            return am.Estimate(None, False,
                               "the energy decay curve is not straight -- a T20 "
                               "fitted across a knee is not a decay time", e.detail)
        return am.Estimate(e.value * 1e3, True, "", e.detail)
    return f


def _bandpass(y, sr, band, t0, t1):
    """The band-limited analysis window -- FILTERED from the front of the
    guaranteed lead and sliced afterwards, never filtered from `t0`.

    The difference is the whole of #101. `sosfiltfilt` extends oddly through
    the first sample of whatever it is given: from `t0` that first sample is
    mid-strike and the extension manufactures an edge; from the lead it is
    silence and the extension is exactly zero. The samples between the two
    points are dropped after filtering, so the window analysed is the same one
    as before -- the filter simply saw how the sound started."""
    lo, hi = band
    seg, drop = window_with_lead(y, sr, t0, t1)
    return sosfiltfilt(_bandpass_sos(sr, lo, hi), seg)[drop:]


def _energy_window(y, sr, t0, t1):
    """The window a BAND-ENERGY metric is taken over, extended back through the
    guaranteed lead so that `band_energy`'s own `sosfiltfilt` meets silence at
    the edge. Leading silence adds no energy, so a fraction-of-total cannot
    move -- `test_split_db_is_unchanged_by_prepended_silence` asserts exactly
    that -- which is why this one does not have to be sliced off again.

    Only legal for a window that opens at or before the onset. Extending one
    that opens mid-strike would sum sound from outside the window, so that
    REFUSES rather than quietly reporting a different quantity."""
    seg, drop = window_with_lead(y, sr, t0, t1)
    if drop != required_lead_samples(sr):
        raise Refused(
            f"a band-energy window that opens {t0*1e3:.1f} ms after t = 0 cannot be "
            f"extended back through the lead without summing sound from outside it")
    return seg


def _f0(sound: str, t0: float, t1: float):
    lo, hi = BAND[sound]

    def f(y, sr):
        return am.dominant_frequency(window(y, sr, t0, t1), lo, hi, sr)
    return f


def _pitch_drop(sound: str):
    band = (BAND[sound][0], SPLIT_HZ[sound])

    def f(y, sr):
        return pitch_drop_hz(y, sr, band, origin=required_lead_samples(sr))
    return f


def _split_db(sound: str, t0: float, t1: float | None, lo: float | None = None,
              hi: float | None = None):
    b_lo, b_hi = BAND[sound]
    split = SPLIT_HZ[sound]

    def f(y, sr):
        return band_ratio_db(_energy_window(y, sr, t0, t1), sr, split,
                             b_lo if lo is None else lo, b_hi if hi is None else hi)
    return f


def _attack(sound: str, t1: float = 0.250):
    ms = ENV_WIN_MS[sound]

    def f(y, sr):
        return attack_ms(window(y, sr, 0.0, t1), sr, window_ms=ms)
    return f


def _noise_t20_ms(sound: str, t0: float):
    """The T20 of the voice's ABOVE-split content alone -- the snare's noise,
    separated from its two body modes by a band-pass before the curve is
    integrated, so the number is the noise's decay and not a blend."""
    return _t20_ms(t0, None, band=(SPLIT_HZ[sound], min(BAND[sound][1], 20000.0)))


def _burst_span_ms(sound: str):
    ms = ENV_WIN_MS[sound]

    def f(y, sr):
        env = am.rms_envelope(window(y, sr, 0.0, 0.120), ms, sr)
        bursts = am.envelope_bursts(env, sr, min_sep_s=0.006, min_dip_db=2.0)
        if len(bursts) < 2:
            return am.Estimate(None, False, "fewer than two bursts in the flam",
                               dict(bursts=len(bursts)))
        return am.Estimate((bursts[-1][0] - bursts[0][0]) * 1e3, True, "",
                           dict(bursts=len(bursts)))
    return f


#: Metrics whose estimator is shown UNQUALIFIED for the voice's domain. The
#: value is still computed and kept in the record (`unqualified_value`), but the
#: metric is REFUSED -- valid: false -- so it can neither pass nor fail and the
#: case cannot be a whole-case pass by it (plan084 section 5: "Do not claim a
#: whole-case pass by dropping the problematic property"). A measurement-version
#: change: `carry_rubric_history` keeps the verdict it replaces.
UNQUALIFIED = {
    ("CP", "Burst timing"): (
        "UNQUALIFIED for noise-excited clap envelopes (measurement version 2026-09-26): "
        "the accepted-peak span of a 4 ms RMS envelope misreads noise inside a sustained "
        "strike as extra strikes -- it failed every condition of an independent known-schedule "
        "check at both rates, and is exact on a noise-free carrier "
        "(docs/scorecard/clap-d12a/burst-timing-qual.json, plan081 B). Programmed strike "
        "times are model/RTL state and are not a comparison with the recording"),
}


def unqualified_metric(units: str, why: str, measured: dict) -> dict:
    """An UNQUALIFIED metric: refused (valid false, no `error` key -- no distance,
    not zero), with what the estimator read kept beside it, labelled, so the
    number is on record without being usable as evidence either way."""
    m = invalid_metric(units, why, measured.get("tolerance"))
    m["qualification"] = "UNQUALIFIED"
    for k in ("value", "reference", "error"):
        if k in measured:
            m[f"unqualified_{k}"] = measured[k]
    return m


def _early_late_db(t_split: float, t_end: float):
    def f(y, sr):
        e_early = float(np.sum(window(y, sr, 0.0, t_split) ** 2))
        e_late = float(np.sum(window(y, sr, t_split, t_end) ** 2))
        if e_early <= 0 or e_late <= 0:
            return am.Estimate(None, False, "one half of the window holds no energy",
                               dict(early=e_early, late=e_late))
        return am.Estimate(10.0 * math.log10(e_early / e_late), True, "",
                           dict(early=e_early, late=e_late))
    return f


def _difference_tone(hz_hi: float, hz_lo: float, t1: float = 0.100):
    def f(y, sr):
        return difference_tone_db(window(y, sr, 0.0, t1), sr, hz_hi, hz_lo)
    return f


# `_line_ratio`/`_band_pair`, the fixed-window wrappers around
# `tone_ratio_db`/`band_pair_db` that D10A/D13A's "Partial balance" used
# before #109, are gone: nothing in `DRUM_PLAN` calls them any more (checked
# by grep, not assumed -- both were exactly zero call sites once RS and CB
# moved to `_balance_trajectory` below). `tone_ratio_db`/`band_pair_db`
# themselves stay -- `_difference_tone` above still uses `difference_tone_db`,
# and both remain ground-truthed and available should a future case want a
# fixed-window ratio again.
def _balance_trajectory(f_lo_range, f_hi_range, *, win_ms: float, hop_ms: float,
                        t_end: float, guards, min_gap_ms: float):
    """Wraps `balance_trajectory_db` (#109) on the FULL prepared record -- it
    searches its own window internally (`t_end` bounds the search, it is not a
    span to integrate), so this passes `y` unsliced rather than through
    `window()`/`_energy_window()`."""
    def f(y, sr):
        return balance_trajectory_db(y, sr, f_lo_range, f_hi_range, win_ms=win_ms,
                                     hop_ms=hop_ms, t_end=t_end, guards=guards,
                                     min_gap_ms=min_gap_ms)
    return f


# The sixteen sounds, and the drum case that anchors each.
DRUM_CASE_VOICE = {
    "D01A": "BD", "D02A": "SD", "D03A": "LT", "D04A": "LC", "D05A": "MT",
    "D06A": "MC", "D07A": "HT", "D08A": "HC", "D09A": "CL", "D10A": "RS",
    "D11A": "MA", "D12A": "CP", "D13A": "CB", "D14A": "CY", "D15A": "OH",
    "D16A": "CH",
}


def _tom_plan(sound: str, drop: bool):
    """The six tom/conga sounds differ only in whether the case asks for the
    pitch DROP or the pitch. Three tunings of one circuit twice over."""
    first = (("Pitch drop", "Hz", _pitch_drop(sound), tol_frequency_of_f0) if drop
             else ("Pitch", "Hz", _f0(sound, 0.010, 0.200), tol_frequency))
    return [first,
            ("body spectrum", "dB", _split_db(sound, 0.0, 0.150), tol_db),
            ("decay", "ms", _t20_ms(0.005), tol_time)]


# RS/CB "Partial balance" operating points for `balance_trajectory_db` (#109).
# `win_ms`/`hop_ms`/`t_end` match the validated diagnostic in
# measure_partial_balance.py's OP table (its own cmd_validate proves a worst
# balance error of 2.4 dB for RS and 1.1 dB for CB against known two-partial
# signals at these settings). `guards` are frequencies MEASURED to hold
# neither partial, chosen in the gap between the two search ranges rather than
# below or above them -- both references and both of our own renders were
# checked against candidate guard sets before this pair was picked; a guard
# below the low partial picked up broadband attack-transient leakage large
# enough to swamp the floor on our own render (tools/measure_partial_balance.py
# `apparatus`-style check, run by hand during #109's investigation).
# `min_gap_ms` is how far apart the reported t1/t2 must be for a slope to be
# worth reporting at all -- a few hops, not a fraction of a fast rimshot's own
# decay.
#
# RS's LOWER guard moved 900 -> 1000 Hz (#380), because at 900 Hz it was still
# reading THE STRIKE rather than the record's floor -- the same
# attack-transient-leakage failure mode the paragraph above says the gap was
# chosen to escape, just not escaped on the gap's low side.
#
# Measured on a struck synthetic carrying ONLY the low partial, so it has zero
# steady energy at any guard and every reading there is leakage: 900 Hz reads
# -17.5 dB re the low partial, 1000 Hz -19.9, 1100 Hz -21.5, falling
# monotonically with distance from the partial across the whole gap. It is the
# onset STEP's broadband splash and not the window's stationary sidelobes -- the
# same partial with no onset step reads -35.2 dB at 900 Hz, 18 dB lower. Since
# `floor_at` takes the MAX over guards, the lowest member sets the floor for the
# whole set, so 900 Hz was putting it 2.4 dB above what the rest of the gap
# warranted.
#
# On our own RS render that 2.4 dB was the whole difference between a verdict and
# a refusal, because our high mode is nearly buried to begin with: it sits
# -12.1 dB re our low mode where the machine's sits +6.6 dB, leaving it 0.5 dB
# above the 900 Hz floor and 5.4 dB above the 1100 Hz one -- under the 6 dB gate
# either way, so D10A could not report the 15.6 dB balance error it exists to
# score.
#
# This is NOT the gate loosened to manufacture a pass, and the two measurements
# that establish that are in `tools/probes/rs_guard_band.py`:
#   - CONTAMINATION SENSITIVITY IS UNCHANGED. Injecting a real mid-band
#     component into a clean two-partial signal, (1000, 1100) refuses at exactly
#     the same level as (900, 1100) for every injection frequency across the
#     gap: -15 dB re the low partial at 900 Hz, -18 dB at 1000 and 1100 Hz,
#     -15 dB at 1200 Hz. The 900 Hz guard was buying no sensitivity it did not
#     already have from 1000/1100.
#   - THE SCORED NUMBER IS A PROPERTY OF THE VOICE, NOT OF THE GUARD. Every
#     in-gap candidate that clears at all reports the same `balance1`: the
#     reference +3.85 dB and our render -11.7 dB, for (1000,1100), (1050,1150),
#     (1100,1150) and (1100,) alike. D10A therefore now reports a large FAIL
#     (error -15.5 dB against a 3.0 dB tolerance, worst 5.17), not a pass.
#   - Accuracy on signals of CHOSEN balance is 2.37 dB worst over true balances
#     0 to -24 dB, inside the +-2.4 dB this operating point declares. Moving the
#     guard further up (1100, 1150) costs 2.85 dB and leaves that envelope,
#     which is why the smallest move that clears the sidelobe was taken.
# #380 also refuted the hypothesis it was filed on: our render's 900-1100 Hz
# content is 4.9 dB QUIETER than the machine's relative to each record's own low
# partial, so the refusal was never excess mid-band in our model.
RS_BALANCE_OP = dict(f_lo_range=(380, 620), f_hi_range=(1450, 2150),
                     win_ms=6.0, hop_ms=0.25, t_end=0.060,
                     guards=(1000.0, 1100.0), min_gap_ms=2.0)
CB_BALANCE_OP = dict(f_lo_range=(460, 700), f_hi_range=(700, 1000),
                     win_ms=20.0, hop_ms=2.0, t_end=0.600,
                     guards=(300.0, 350.0, 1150.0, 1300.0), min_gap_ms=20.0)

# #109 item 4 ("do not compare `worst` across cases that use different
# estimators -- D10A and D13A share a name, a tolerance, and nothing else")
# is resolved for THIS pair as a side effect of the trajectory fix, not as a
# separate change: before #109, D10A's "Partial balance" was `_band_pair`
# (a fixed-window filtered-energy ratio) and D13A's was `_line_ratio` (a
# fixed-window coherent-projection ratio) -- two different functions with
# different arithmetic. Both now call the SAME function, `_balance_trajectory`
# / `balance_trajectory_db`, parameterised per voice by the OP dicts above.
# `scorecard.py`'s `worst` for these two rows is therefore now a ratio of the
# same estimator's error to the same estimator's own tolerance, which is the
# comparability item 4 asks for. The GENERAL board-level rule -- grouping
# `worst` comparability by estimator family for every case, not just this
# pair -- is #116/#143's scope (both open, unclaimed, as of 2026-09-27) and is
# deliberately not duplicated here; see this issue's PR description.


# name -> (units, estimator, tolerance rule). Names match cases.csv exactly,
# because scorecard.py invalidates a case whose required component is missing --
# and it should: the cheapest route to a better score is to stop measuring the
# inconvenient thing.
DRUM_PLAN = {
    "BD": [
        # NOT `tol_frequency`. 10 % of this reference is 5.06 Hz and the
        # machine's own DECAY and TONE controls move its f0 by 3.66 Hz in
        # total, so the 10 % rule could not fail a kick rendered anywhere in
        # the voice's own range (#127). The absolute figure here is derived
        # from that measured travel and from the machine's measured repeat
        # spread -- see `F0_DISCRIMINATION_BAND`.
        ("Pitch trajectory", "Hz", _f0("BD", 0.010, 0.500),
         tol_f0_discrimination("BD")),
        # A TIME split, not a frequency one. The first version asked for the
        # energy above 300 Hz inside a 10 ms window, and 10 ms is three periods
        # of a 49 Hz kick: too short for a spectrum to resolve the split and
        # too short for a 4th-order filter to settle. Early-against-body is
        # what "no attack, no harmonics" (docs/drum-verification.md 4.1) is a
        # statement about anyway, and it needs no filter at all.
        ("early/body energy", "dB", _early_late_db(0.010, 0.200), tol_db),
        ("decay", "ms", _t20_ms(0.005), tol_time),
    ],
    "SD": [
        ("Body/noise balance", "dB", _split_db("SD", 0.0, 0.100), tol_db),
        ("attack", "ms", _attack("SD"), tol_time),
        ("noise decay", "ms", _noise_t20_ms("SD", 0.002), tol_time),
    ],
    "LT": _tom_plan("LT", drop=True),
    "MT": _tom_plan("MT", drop=True),
    "HT": _tom_plan("HT", drop=True),
    "LC": _tom_plan("LC", drop=False),
    "MC": _tom_plan("MC", drop=False),
    "HC": _tom_plan("HC", drop=False),
    "CL": [
        ("Pitch", "Hz", _f0("CL", 0.002, 0.060), tol_frequency),
        ("attack duration", "ms", _attack("CL", 0.060), tol_time),
        ("tail decay", "ms", _t20_ms(0.002), tol_time),
    ],
    "RS": [
        # Two bridged-T networks on one circuit: reference section 5 gives the
        # low mode at 455 Hz Q 6.7 and the high at 1786 Hz Q 13.5. #109: the
        # balance is the two REAL lines' amplitude ratio at the earliest
        # floor-clearing instant, not a fixed window's filtered energy ratio
        # (which is A^2*tau and double-charges the decay already scored by
        # "tail decay" below).
        ("Partial balance", "dB", _balance_trajectory(**RS_BALANCE_OP), tol_db),
        ("attack", "ms", _attack("RS", 0.060), tol_time),
        ("tail decay", "ms", _t20_ms(0.002), tol_time),
    ],
    "MA": [
        ("Rise time", "ms", _attack("MA", 0.060), tol_time),
        ("band energy", "dB", _split_db("MA", 0.0, 0.150), tol_db),
        ("decay", "ms", _t20_ms(0.001), tol_time),
    ],
    "CP": [
        ("Burst timing", "ms", _burst_span_ms("CP"), tol_time),
        ("burst/tail ratio", "dB", _early_late_db(0.030, 0.200), tol_db),
        ("decay", "ms", _t20_ms(0.002), tol_time),
    ],
    "CB": [
        # Nominal frequencies, used as SEARCH CENTRES and not as probe points
        # (#108). This machine's lines are 558.35 and 823.70 Hz; the difference
        # tone is at their measured difference, not at the 260 Hz the chart
        # implies. #109: the balance is the two lines' amplitude ratio at the
        # earliest floor-clearing instant, not a fixed 0-100 ms window's
        # coherent-projection ratio, which cannot show that the machine's
        # balance falls through the whole note while a single window can only
        # match it at one accidental instant.
        ("Partial balance", "dB", _balance_trajectory(**CB_BALANCE_OP), tol_db),
        ("unwanted difference tone", "dB", _difference_tone(800.0, 540.0), tol_db),
        ("decay", "ms", _t20_ms(0.005), tol_time),
    ],
    "CY": [
        ("Band energy", "dB", _split_db("CY", 0.0, 0.400), tol_db),
        ("band decay", "ms", _t20_ms(0.002, None, band=(SPLIT_HZ["CY"], 20000.0)), tol_time),
        ("total decay", "ms", _t20_ms(0.002), tol_time),
    ],
    "OH": [
        ("Band energy", "dB", _split_db("OH", 0.0, 0.200), tol_db),
        ("attack", "ms", _attack("OH"), tol_time),
        ("decay", "ms", _t20_ms(0.002), tol_time),
    ],
    "CH": [
        ("Band energy", "dB", _split_db("CH", 0.0, 0.100), tol_db),
        ("attack", "ms", _attack("CH"), tol_time),
        ("decay", "ms", _t20_ms(0.001), tol_time),
    ],
}

ENSEMBLE_CASES = {
    "E1A": ("01-bass-classic", False),
    "E1B": ("01-bass-classic", True),
    "E2A": ("03-lead-line", False),
}

# ===========================================================================
# 6b. The filter side, from the FROZEN reference profile
#
# Nothing here renders a plugin. `refprofile.load_clip` reads audio that was
# rendered once, cached and hashed, and REFUSES when the cache is absent or has
# drifted from the hash in `refprofile/profile.json`. That is the difference
# between a reference and a render: a re-rendered reference moves when the
# plugin updates and moves silently, because the number coming out looks the
# same.
#
# Our side (plan074 C) is the SELECTED Mono filter path -- the causal 2x
# `RateConvertedLadder` the M5A/M5B engine ships -- under the named, frozen
# calibration `surge-type2-clean-v1`, whose gain/ogain words come from the
# production host conversion (`voice_fx.ladder_regs`). `tools/f1_filter_path.py`
# builds it, checks its identity and proves it bit-exact against a real
# selected-voice note before any number is read. Until plan074 it was
# `reference_rigs.OurLadder`, the legacy base-rate standalone component with
# the global words; that reading is kept on every record as
# `diagnostics.legacy_standalone`, and the superseded records are under
# docs/scorecard/f1-calibrated/legacy-records/. No plugin is involved on either
# side of this comparison at run time.
# ===========================================================================
#: Below this, relative to the same curve's passband plateau, the stepped-tone
#: projection is reading the path's own truncation noise: a slope fitted
#: through it reads first far too steep and then far too shallow.
#: `reference_compare.response_row` caps its fit band there and
#: `refprofile.ESTIMATOR_FLOORS` publishes the number; this reads it from the
#: profile's table rather than keeping a second copy.
STOPBAND_FLOOR_DB = rp.ESTIMATOR_FLOORS["stepped-tone stopband"]["value_db"]


def _ref_band(freqs, cut_hz):
    """The passband a corner, a peak and a plateau are measured against --
    `reference_compare.response_row`'s own band, so the two agree by
    construction."""
    return (freqs[0], max(freqs[0] * 2.5, (cut_hz or 400.0) * 0.25))


def filt_corner(cut_hz: float):
    """The -3 dB corner READ OFF the measured response, never the commanded
    cutoff. The cases say "verified by measurement" and mean it: Surge is
    commanded at 250 Hz and its four cascaded poles put the -3 dB point well
    below it, which is a property of a 4-pole low-pass and not a tuning error.

    THE BIAS THAT WAS NOT COMMON MODE (#150)
    ----------------------------------------
    This measured -3 dB relative to the MEDIAN of `_ref_band`, a band that
    moves with the commanded cutoff. The docstring said the resulting bias was
    "COMMON MODE" and that only the absolute value was affected. **It is not
    common mode across cutoffs**, which is the axis every Filters conclusion is
    read along. On an ideal 4-pole, whose corner/cutoff ratio is 0.4342 at
    every cutoff by construction, this read

        commanded    250 Hz    1000 Hz    4000 Hz
        ratio        0.4998     0.4446     0.4342      (grid 40 Hz-12 kHz, 32 pts)
        bias        +15.1 %     +2.4 %     +0.0 %

    -- 15 points of droop manufactured by the instrument, concentrated exactly
    where #146 read a trend and attributed it to our cutoff mapping. A
    CONSTANT 16 % tuning error read back as -11.9 / -15.3 / -15.7 %, a
    3.8-point trend out of no trend at all.

    The reference is now `audio_measure.dc_plateau_db`: the same band, fitted
    against `(f/cut)^2` and extrapolated to DC, which is shape-agnostic for any
    real filter and does not depend on where the band sits relative to the
    cutoff. Measured on ideal 2-, 4- and 6-pole responses over 250 Hz-4 kHz the
    ratio's spread falls from 8.92 / 15.10 / 20.93 % to 0.43 / 0.73 / 0.80 %,
    and a constant 16 % error reads back as -15.59 / -15.91 / -15.98 %, a
    0.39-point trend where there was a 3.84-point one.

    WHAT IS LEFT, AND IT IS NOT ZERO. Up to 0.80 % of residual spread, from the
    log grid's own 20.2 % spacing and the linear-in-dB interpolation across it
    -- the same systematic `filt_rolloff` documents, and it is now the whole of
    this estimator's frequency dependence. **A trend smaller than about 1 %
    across the range is this instrument and not a filter's**, which is the
    number a reader of F1A/F1B/F1C needs and did not have.

    THE GRID IS PART OF THE INSTRUMENT. #150 records two different readings of
    this control, 0.500/0.445/0.434 and 0.460/0.439/0.432. Both are right: the
    first is `reference_compare.FREQS`, `geomspace(40, 12000, 32)`, which is
    the grid the board is actually measured on; the second is
    `geomspace(20, 18000, 32)`, which reproduces to 0.4597/0.4390/0.4317 and
    -14.66/-15.97/-15.96. A 20 Hz floor puts the plateau band lower relative to
    the cutoff, so it catches less droop and the bias is smaller. The number to
    correct against is the FIRST, because `probe_freqs()` is the profile's own
    grid. Pinned in test_run_case.py::test_filt_corner_grid_dependence_is_the
    _reconciliation_of_150s_two_readings.

    Ground truth: test_filt_corner_ratio_is_constant_across_the_range,
    test_filt_corner_reads_a_constant_tuning_error_as_constant,
    test_filt_corner_recovers_a_known_ratio_between_two_corners,
    audio_measure.dc_plateau_db's own tests."""
    def f(freqs, g):
        band = _ref_band(freqs, cut_hz)
        ref = am.dc_plateau_db(freqs, g, band, scale_hz=(cut_hz or 400.0))
        if not ref.ok:
            return am.Estimate(None, False,
                               "no passband reference to measure a corner against: "
                               + ref.reason, ref.detail)
        e = am.corner_from_curve(freqs, g, ref_band=band, ref_db=ref.value)
        if e.ok:
            e.detail.update({k: ref.detail[k] for k in
                             ("fit_residual_db", "extrapolation_db", "n")})
            e.detail["plateau_basis"] = "dc-extrapolated (#150)"
        return e
    return f


def filt_lowband_gain(cut_hz: float, open_plateau_db: float):
    """Passband level with the filter AT the cutoff, relative to the SAME
    instrument with its filter effectively out of the way. A ratio inside one
    instrument, so a fixed gain difference between two synthesisers cancels
    out of it by construction -- which is the rule every number in
    `model/reference_compare.py` is held to and the reason a raw plateau in
    dBFS is not quoted here.

    Ground truth: test_run_case.py::test_filt_lowband_gain_reads_a_known_offset."""
    def f(freqs, g):
        rb = _ref_band(freqs, cut_hz)
        try:
            pl = am.plateau_db(freqs, g, rb)
        except am.InsufficientEvidence as e:
            return am.Estimate(None, False, str(e), dict(band=rb))
        return am.Estimate(pl - open_plateau_db, True, "",
                           dict(plateau_db=round(pl, 4),
                                wide_open_plateau_db=round(open_plateau_db, 4),
                                band_hz=[round(b, 2) for b in rb]))
    return f


def filt_rolloff(cut_hz: float):
    """Stopband slope in dB per octave, fitted between 2.2 and 7 times the
    device's OWN measured corner (the same 2.2-7x band definition as
    `reference_compare.response_row`, positioned from the DC-plateau corner
    `filt_corner` reports; see below).

    **Each device is measured over its own band, not over a shared one, and
    the raw slope is reported with no correction.** An earlier version of this
    subtracted the slope an ideal analogue 4-pole gives over the same band
    (`reference_compare.ideal_4pole_slope`), on the argument that two filters
    with different corners are fitted over different bands. That correction was
    measured before it was used and it was WORSE than the thing it corrected:
    `ideal_4pole_slope`'s `fp` is a POLE frequency and what this has is a -3 dB
    CORNER, which for a 4-pole are a factor of 2.3 apart, so the "ideal" it
    subtracted was the wrong curve. On closed-form ideal 4-poles it read +3.77,
    +4.09 and +4.99 dB/oct at pole frequencies of 250, 312 and 500 Hz -- three
    different answers for three filters of identical shape.

    THE GRID SYSTEMATIC, MEASURED (tools/rolloff_systematic.py, issue #169,
    `reference_compare.FREQS`, closed-form `|1/(1+jf/fp)|^4`). The band is
    scale-invariant in principle, so two filters of the same shape should read
    the same slope wherever their corners are. They do not quite, because the
    measured corner is interpolated on a log grid whose points are 20.2 %
    apart and that interpolation's error depends on where the corner falls
    between two of them. Observed on this grid and this fixture only:

      fp 250 / 312.5 / 500 Hz -> -17.06 / -17.47 / -17.46 dB/oct (corner
      108.4 / 135.1 / 216.2 Hz): 0.41 dB/oct over a 2:1 range, and 0.41 for
      the 25 % pair 250 vs 312.5.
      Fine sweep fp 200-800 Hz (41 points): -18.19 to -17.06, a 1.13 dB/oct
      spread; worst 25 % pair over fp 200-640 Hz (5 Hz steps): 0.56 dB/oct.

    These are finite-grid observations, not a general bound, and the effect
    is not monotonic in the corner. The "-18.68 to -17.46 dB/oct, 0.32 dB/oct
    per 25 %" that stood here was measured against the older moving-median
    corner (`rolloff_531aa8a`, see test_f1_selected_path.py), before #178 put
    the corner on the DC-plateau reference; it does not describe this
    estimator, and the `band_systematic_db_oct_per_25pct_corner` detail field
    that hardcoded it was retired (no consumer read it). The old "F1A's 8 %
    corner difference" is #146-era too; the repaired corner difference is
    16.8 % (issue #169). Bounds actually enforced:
    test_run_case.py::test_filt_rolloff_is_nearly_scale_invariant.

    Relation to `reference_compare.response_row`: since #546 that function also
    reads its corner against the DC-plateau reference (`am.corner_dc_referenced`),
    so the two share the corner definition and the 2.2-7x band. They still differ
    where the plateau refuses: `response_row` yields no slope there, this
    profile's `_ref_band` does the same. The moving-median convention they used
    to share read an ideal 4-pole +82 / +25 / +6 % high at 100 / 200 / 400 Hz
    (tools/probes/corner_reference_convention.py).

    Refuses whenever `slope_db_oct` refuses -- a curve that is not a straight
    line over the band has no slope, and that refusal is what found the
    quantisation floor this profile's probe level is chosen inside.

    Ground truth: test_run_case.py::test_filt_rolloff_of_an_ideal_4pole,
    test_filt_rolloff_sees_a_pole_that_is_not_there."""
    def f(freqs, g):
        rb = _ref_band(freqs, cut_hz)
        # Keep the corner definition identical to filt_corner.  Using the
        # old moving-median reference here makes the fit band inherit the
        # frequency-dependent bias that #150/#164 removed from corner.
        ref = am.dc_plateau_db(freqs, g, rb, scale_hz=(cut_hz or 400.0))
        if not ref.ok:
            return am.Estimate(None, False,
                               "no passband reference to measure a corner against: "
                               + ref.reason, ref.detail)
        c = am.corner_from_curve(freqs, g, ref_band=rb, ref_db=ref.value)
        if not c.ok:
            return am.Estimate(None, False,
                               "no measured corner, so no band to fit a slope over: "
                               + c.reason, c.detail)
        try:
            pl = am.plateau_db(freqs, g, rb)
        except am.InsufficientEvidence as e:
            return am.Estimate(None, False, str(e), dict(band=rb))
        live = np.asarray(freqs)[np.asarray(g) > pl + STOPBAND_FLOOR_DB]
        top = float(live.max()) if len(live) else 9000.0
        band = (2.2 * c.value, min(7.0 * c.value, 9000.0, top))
        sl = am.slope_db_oct(freqs, g, band)
        if not sl.ok:
            return sl
        return am.Estimate(sl.value, True, "",
                           dict(band_hz=[round(b, 2) for b in band],
                                corner_hz=round(c.value, 3),
                                n_points=int(sl.detail.get("n", 0)),
                                fit_residual_db=round(float(sl.detail.get("residual_db", 0.0)), 4),
                                stopband_floor_db=STOPBAND_FLOOR_DB))
    return f


#: The First-32 filter cases this runner can measure, and the frozen clips each
#: one is measured against. `res_ours` is our own control's value, not a
#: translation of Surge's: `k = 4*res` (model/fixed.py regs), so res 0.0 is our
#: zero and the two zeros are the same physical setting. Resonance grids above
#: zero are NOT commensurable between devices and nothing here maps one onto
#: the other -- which is why F2A is not in this table.
FILTER_CASES = {
    "F1A": dict(ref_clip="surge-type2/lp-cut250-res0.00",
                ref_open_clip="surge-type2/lp-open20k-res0.00",
                cut_hz=250.0, open_hz=20000.0, res_ref=0.0, res_ours=0.0),
    # The other two cutoff REGIONS `cases.csv` states for this family. Same
    # stimulus, same probe level, same estimators, same wide-open clip on the
    # far side of the ratio: the ONLY thing that moves is the commanded cutoff,
    # which is what makes F1A/F1B/F1C a sweep of one variable rather than three
    # separate measurements. `refprofile.CUT_REGIONS_HZ` renders them.
    "F1B": dict(ref_clip="surge-type2/lp-cut1000-res0.00",
                ref_open_clip="surge-type2/lp-open20k-res0.00",
                cut_hz=1000.0, open_hz=20000.0, res_ref=0.0, res_ours=0.0),
    "F1C": dict(ref_clip="surge-type2/lp-cut4000-res0.00",
                ref_open_clip="surge-type2/lp-open20k-res0.00",
                cut_hz=4000.0, open_hz=20000.0, res_ref=0.0, res_ours=0.0),
}

#: All three cutoff-response cases state the same three measurements, so they
#: share one plan rather than three copies of it that could drift apart.
_CUTOFF_RESPONSE_PLAN = [
    ("Corner frequency", "Hz", "corner", tol_frequency),
    ("low-band gain", "dB", "lowband", tol_db),
    ("rolloff", "dB/oct", "rolloff", tol_fixed(1.5, "rolloff")),
]

FILTER_PLAN = {cid: _CUTOFF_RESPONSE_PLAN for cid in FILTER_CASES}

#: What a filter case needs stated before it can be measured. `FILTER_CASES`
#: above holds the DEVELOPMENT cases, written in this file; a Holdout case's
#: entries are the same keys read out of its committed seal
#: (`docs/scorecard/holdout/<case>.json`) instead, which is the whole point --
#: the party tuning the model cannot edit a setting and read its error in one
#: pass, because `tools/holdout.py` refuses a seal that is not committed and
#: clean. `tools/probes/hihat/hh_probe5.py`'s module-level `HOLDOUT` dict is the
#: pattern this generalises; a dict inside one probe cannot be checked from
#: outside it, and a file in the repository can.
FILTER_SPEC_KEYS = ("ref_clip", "ref_open_clip", "cut_hz", "open_hz",
                    "res_ref", "res_ours")


def sealed_settings(case_id: str) -> dict | None:
    """The committed settings for a sealed Holdout case, or None.

    A seal that does not load at all (absent, malformed, wrong schema) returns
    None here on purpose: `run_case` then REFUSES the case with the seal's OWN
    reason, which is more use than this function guessing a plan from a seal the
    gate is about to reject."""
    try:
        return holdout.load_seal(case_id).get("settings") or None
    except holdout.Refused:
        return None


def sealed_plans() -> dict:
    """case id -> the plan its seal says it takes ('filter', ...). Only cases
    whose seal names a plan this runner implements can leave `NOT_RUN`."""
    out = {}
    if not holdout.SEAL_DIR.is_dir():
        return out
    for path in sorted(holdout.SEAL_DIR.glob("*.json")):
        if path.name == holdout.LEDGER.name:
            continue
        settings = sealed_settings(path.stem) or {}
        if settings.get("plan"):
            out[path.stem] = settings["plan"]
    return out


def filter_spec(case_id: str) -> dict:
    """The frozen clips and control values one filter case is measured at --
    from `FILTER_CASES` for a development case, from the committed seal for a
    holdout one. REFUSES a seal that does not state the whole spec: a partially
    specified holdout would be completed by a default nobody sealed."""
    if case_id in FILTER_CASES:
        return FILTER_CASES[case_id]
    settings = sealed_settings(case_id) or {}
    missing = [k for k in FILTER_SPEC_KEYS if k not in settings]
    if missing:
        raise Refused(f"the seal for {case_id} takes the filter plan but does not "
                      f"state {', '.join(missing)}; a holdout completed by a default "
                      f"is not a sealed setting")
    return {k: settings[k] for k in FILTER_SPEC_KEYS}


def load_filter_reference(clip_id: str, inject: str = "") -> tuple:
    """The frozen reference response curve, derived from cached audio whose
    content hash is checked on every read.

    `refprofile.load_clip` raises `refprofile.Refused` for a cache that is
    absent, short, at the wrong rate, silent, or whose bytes do not hash to
    what the committed profile says. Every one of those is a stated
    no-verdict here and never a number."""
    profile = rp.load_profile()
    if inject == "REF_PROFILE_MISSING":
        clip_id = "surge-type2/NO-SUCH-CLIP"
    if inject == "REF_PROFILE_TAMPERED":
        # Exercise the real refusal: the audio on disk no longer matches the
        # hash in the committed profile. Done by moving the profile's expected
        # hash rather than by damaging the cache, because a control must not be
        # able to leave the operator's reference corpus broken behind it.
        profile = json.loads(json.dumps(profile))
        m = profile["clips"][clip_id]
        h = m["sha256"]
        m["sha256"] = ("0" if h[0] != "0" else "1") + h[1:]
    y, sr, meta = rp.load_clip(clip_id, profile)
    freqs = list(meta["freqs_hz"])
    parts = [(int(a), int(b), float(f)) for a, b, f in meta["parts"]]
    amp = float(meta["amp"])
    try:
        import reference_rigs as rr
        g = rr.SurgeRig.tone_project(y, parts, amp, clip_id)
    except am.InsufficientEvidence as e:
        raise Refused(f"the frozen clip {clip_id} could not be projected: {e}")
    freqs = np.asarray(freqs, dtype=np.float64)
    g = np.asarray(g, dtype=np.float64)
    if inject == "REF_CORNER_2X":
        # The measured curve for a reference whose filter corner is an octave
        # lower. ONLY the reference's axis moves: the device under test keeps
        # the frozen probe grid (`dut_probe_grid`, plan075 4). Before that
        # repair our side was rendered on this halved axis too, which left
        # F1C's rolloff band with 3 points and the control NO-VERDICT. This is equivalent to time-stretching the original audio by
        # 2 before projection, but keeping the already-projected response makes
        # the mutation independently testable without a plugin/cache.
        freqs = freqs / 2.0
    return freqs, g, meta


def dut_probe_grid(meta: dict) -> np.ndarray:
    """The stepped-tone frequencies the DEVICE UNDER TEST is driven with: the
    frozen profile's own grid, read from the clip's metadata, never from the
    (possibly mutated) reference axis. A reference-side control must not be
    able to change the DUT's stimulus -- asserted in `run_filter_case`."""
    return np.asarray([float(f) for f in meta["freqs_hz"]], dtype=np.float64)


def our_filter_curve(freqs, cut_hz: float, res: float, amp: float):
    """Our ladder through the SAME stepped tone at the SAME level. Rendered
    here and now from the integer model -- never a committed WAV -- so what is
    measured is the design as it stands."""
    import reference_rigs as rr
    dev = rr.OurLadder("ours")
    try:
        g = dev.tone_gain_db(list(freqs), cut_hz, res, amp)
    except am.InsufficientEvidence as e:
        raise Refused(f"our ladder's stepped-tone probe refused at cutoff {cut_hz:.0f} Hz, "
                      f"resonance {res}: {e}")
    return np.asarray(g, dtype=np.float64)


#: plan074 C. The official F1 model side is the SELECTED Mono filter path
#: (causal 2x `RateConvertedLadder`) under the named, frozen calibration, built
#: and identity-checked by `tools/f1_filter_path.py`. The legacy standalone
#: `OurLadder` reading is kept on every record as named history
#: (`diagnostics.legacy_standalone`), never as the scored value.
#: `F1_LEGACY_SUBSTITUTE` asks for the legacy base-rate component under the
#: selected label and must REFUSE (no verdict), however close its numbers.
F1_INJECTS = ("F1_LEGACY_SUBSTITUTE",)


def _legacy_reads(ref_f, cut, res, amp, open_f, open_hz):
    """The pre-plan074 model side (OurLadder), read by the same estimators."""
    g = our_filter_curve(ref_f, cut, res, amp)
    og = our_filter_curve(open_f, open_hz, res, amp)
    pl = am.plateau_db(open_f, og, _ref_band(open_f, cut))
    return {"engine": "reference_rigs.OurLadder (legacy base-rate standalone component, "
                      "global gain/ogain words)",
            "corner_hz": _est_value(filt_corner(cut)(ref_f, g)),
            "lowband_db": _est_value(filt_lowband_gain(cut, pl)(ref_f, g)),
            "rolloff_db_oct": _est_value(filt_rolloff(cut)(ref_f, g)),
            "wide_open_plateau_db": round(float(pl), 4)}


def run_filter_case(case: dict, inject: str, keep_audio: bool, *,
                    engine_path=None,
                    response_dest: pathlib.Path | None = None) -> dict:
    """One F1 case, scored against its frozen Surge clip.

    `engine_path` replaces the model filter path with any object offering
    `SelectedFilterPath`'s interface (`engine`, `curve`, `record`, `probe_profile`,
    `calibration`, `match`, `path_version`). That is how a case is anchored on
    another engine -- `tools/score_f1_rtl.py` passes the RTL filter chain -- and
    it exists so the RTL reading and the `fixed-model` reading it is compared
    with come out of the SAME estimators, references and tolerance policy. A
    second copy of this function would have been free to drift from its twin.
    The record's engine is the PATH's own `engine` attribute (the fixed model's
    path declares `fixed-model`, the RTL chain `integrated-rtl`); there is no
    second, independently selectable label to disagree with it (#1492). A
    substituted path that declares none, or declares the fixed model's, is
    refused below.

    `response_dest` is the file the response curve is written to, resolved by
    the caller from where the record goes (`response_destination`); both CLIs
    pass it. Left at None, a caller that states no results directory gets the
    established model path. This function never places the curve itself, which
    is what let every caller's run share one file (#1412).
    """
    # Asserted before anything is loaded or rendered, so a caller that swaps the
    # engine and forgets to say so cannot spend twenty minutes of simulation
    # producing a record labelled with the wrong engine.
    if engine_path is not None:
        record_engine = getattr(engine_path, "engine", None)
        if not isinstance(record_engine, str) or record_engine.strip() in ("", ENGINE):
            raise Refused(f"a substituted filter path must name its engine with a nonblank "
                          f"string distinct from {ENGINE!r}, got {record_engine!r}")
        if inject:
            raise Refused("a substituted filter path and a reference-side injection cannot be "
                          "combined: the control would not say which side moved")
    cid = case["case_id"]
    spec = filter_spec(cid)
    required = [m.strip() for m in case["required_measurements"].split(";") if m.strip()]
    cut, amp = spec["cut_hz"], rp.PROBE_AMP

    ref_f, ref_g, meta = load_filter_reference(spec["ref_clip"], inject)
    open_f, open_g, open_meta = load_filter_reference(spec["ref_open_clip"])
    # The DUT's grid is the frozen probe grid whatever a reference-side control
    # does to the reference axis. Without an injection the two are identical.
    dut_f = dut_probe_grid(meta)
    if not inject and not np.array_equal(dut_f, ref_f):
        raise Refused("the reference axis differs from the frozen probe grid with no injection")
    if not np.array_equal(dut_f, dut_probe_grid(open_meta)):
        raise Refused("the cutoff clip and the wide-open clip do not share one probe grid")
    import f1_filter_path as fp
    try:
        path = engine_path
        if path is None:
            path = fp.SelectedFilterPath(
                substitute_profile="legacy" if inject == "F1_LEGACY_SUBSTITUTE" else None)
            record_engine = path.engine
        ours_g, ours_info = path.curve(dut_f, cut, spec["res_ours"], amp)
        ours_open_g, ours_open_info = path.curve(open_f, spec["open_hz"], spec["res_ours"], amp)
    except fp.Refused as e:
        raise Refused(f"F1 selected filter path: {e}")
    except Exception as e:                      # a substituted path's own refusal
        if engine_path is not None and type(e).__name__ == "Refused":
            raise Refused(f"F1 {record_engine} filter path: {e}")
        raise
    legacy = _legacy_reads(dut_f, cut, spec["res_ours"], amp, open_f, spec["open_hz"])

    ref_open_plateau = am.plateau_db(open_f, open_g, _ref_band(open_f, cut))
    ours_open_plateau = am.plateau_db(open_f, ours_open_g, _ref_band(open_f, cut))

    ests = {
        "corner": (filt_corner(cut), filt_corner(cut)),
        "lowband": (filt_lowband_gain(cut, ours_open_plateau),
                    filt_lowband_gain(cut, ref_open_plateau)),
        "rolloff": (filt_rolloff(cut), filt_rolloff(cut)),
    }
    metrics = {}
    # A sealed holdout case takes the family's plan (`_CUTOFF_RESPONSE_PLAN`);
    # anything it requires that the plan does not measure is marked invalid by
    # the `required` loop below, never dropped from the maximum.
    for name, units, key, tol_rule in FILTER_PLAN.get(cid, _CUTOFF_RESPONSE_PLAN):
        e_ours, e_ref = ests[key]
        metrics[name] = measure_pair(name, units, e_ours, (dut_f, ours_g),
                                     (ref_f, ref_g), tol_rule, {}, est_ref=e_ref)
    for m in required:
        metrics.setdefault(m, invalid_metric("", "this runner has no estimator for it"))

    audio = f"reference {spec['ref_clip']} (frozen, sha256 {meta['sha256'][:12]})"
    audio_path = "not written (--no-audio)"
    if keep_audio:
        pth = (AUDIO_OUT / f"{cid}-ours-response.json"
               if response_dest is None else response_dest)
        pth.parent.mkdir(parents=True, exist_ok=True)
        pth.write_text(json.dumps({"freqs_hz": [float(f) for f in dut_f],
                                   "reference_freqs_hz": [float(f) for f in ref_f],
                                   "engine": record_engine,
                                   "engine_profile": path.probe_profile["name"],
                                   "filter_calibration": path.calibration,
                                   "ours_gain_db": [float(v) for v in ours_g],
                                   "reference_gain_db": [float(v) for v in ref_g],
                                   "cut_hz": cut, "res_ours": spec["res_ours"],
                                   "res_reference": spec["res_ref"], "amp": amp},
                                  indent=1) + "\n")
        audio_path = stated_path(pth.resolve())
        audio = f"{audio}; ours {audio_path}"

    import reference_rigs as rr
    prof = rp.load_profile()
    rig = prof["rigs"][meta["rig"]]
    base = {
        "engine": record_engine, "case_id": cid, "subject": case["subject"],
        "source_commit": source_commit(), "analysis_run": analysis_run(),
        "provenance": provenance(
            model_input_hashes({
                f"frozen:{spec['ref_clip']}": "sha256:" + meta["sha256"][:16],
                f"frozen:{spec['ref_open_clip']}": "sha256:" + open_meta["sha256"][:16],
                "tools/f1_filter_path.py": _file_sha(ROOT / "tools/f1_filter_path.py"),
                "tools/probes/f1_selected_path.py":
                    _file_sha(ROOT / "tools/probes/f1_selected_path.py"),
                "model/filter_rate_chain.py": _file_sha(ROOT / "model/filter_rate_chain.py"),
                "model/fixed.py": _file_sha(ROOT / "model/fixed.py"),
            }),
            {"ours": audio_path, "reference": meta["file"]},
            dict(cut_hz=cut, res_ours=spec["res_ours"], res_reference=spec["res_ref"],
                 probe_amp=amp, probe_level_dbfs=rp.PROBE_LEVEL_DBFS,
                 n_probe_tones=len(ref_f), inject=inject or None,
                 engine_profile=path.probe_profile["name"],
                 filter_calibration=path.calibration,
                 gain=ours_info["regs"]["gain"], ogain=ours_info["regs"]["ogain"],
                 sr_hz=rp.SR)),
        "reference_profile": (f"{meta['rig']}:{spec['ref_clip']} "
                              f"(commanded {cut:.0f} Hz, readback "
                              f"{meta['cutoff_readback_hz']} Hz, resonance "
                              f"{spec['res_ref']}), frozen at "
                              f"{prof['built']['worktree']['commit']}"),
        "reference_identity": (
            f"{rig['plugin'].get('bundle_version', '?')} "
            f"{rig['plugin'].get('bundle_id', '?')}, binary sha256 "
            f"{str(rig['plugin'].get('binary_sha256'))[:16]}; LP Vintage Ladder "
            f"subtype Type 2 = sst-filters VintageLadder::Huov, Huovilainen DAFx-04, "
            f"the same paper DR 0001 implements. Rendered once through the qualified "
            f"rig of #87 and frozen: this result did not run a plugin."),
        "model_path": path.record() | {"cut_registers": ours_info,
                                       "open_registers": ours_open_info},
        "render_run": (f"selected Mono filter path {path.probe_profile['name']} "
                       f"({getattr(path, 'render_label', f'causal 2x RateConvertedLadder, tools/f1_filter_path.py {fp.PATH_VERSION}')})"
                       f" under filter calibration {path.calibration} "
                       f"(gain {ours_info['regs']['gain']}, ogain {ours_info['regs']['ogain']} "
                       f"from VoiceFx.patch_regs; exact match to a selected-voice note "
                       f"{path.match['frames']} frames, 0 mismatches); "
                       f"stepped tone, {len(dut_f)} frequencies {dut_f[0]:.0f}-{dut_f[-1]:.0f} Hz, "
                       f"amp {amp} ({rp.PROBE_LEVEL_DBFS:+.2f} dBFS), cutoff {cut:.0f} Hz, "
                       f"resonance {spec['res_ours']} (k = 4*res, so this is our zero), "
                       f"{rp.SR} Hz, no resampling anywhere"),
        "audio": audio,
        "tolerance_policy": TOLERANCE_POLICY,
        "estimator_floors": rp.ESTIMATOR_FLOORS,
        "metrics": metrics,
        "diagnostics": {
            "ours_corner_hz": _est_value(filt_corner(cut)(dut_f, ours_g)),
            "dut_probe_grid_sha256": hashlib.sha256(dut_f.tobytes()).hexdigest()[:16],
            "reference_axis_sha256": hashlib.sha256(
                np.asarray(ref_f, dtype=np.float64).tobytes()).hexdigest()[:16],
            "reference_corner_hz": _est_value(filt_corner(cut)(ref_f, ref_g)),
            "ours_wide_open_plateau_db": round(float(ours_open_plateau), 4),
            "reference_wide_open_plateau_db": round(float(ref_open_plateau), 4),
            "legacy_standalone": legacy,
            "reference_commanded_cutoff_hz": meta["commanded"]["cut_hz"],
            "reference_cutoff_readback_hz": meta["cutoff_readback_hz"],
            "probe_level_dbfs": rp.PROBE_LEVEL_DBFS,
            "note": ("levels are never compared across the two instruments: every "
                     "number here is a ratio inside one of them, a frequency, or a "
                     "slope. The wide-open plateaus are recorded so the discarded "
                     "absolute levels are still on the record."),
        },
    }
    # `provenance()` stamps this module's own engine. A substituted path makes
    # that label wrong, and a result whose provenance disagrees with its headline
    # about what produced the audio is exactly the kind of record #94 was filed
    # about (`tools/score_m5a_i2s.py` overrides the same field for the same reason).
    base["provenance"]["engine"] = record_engine
    if inject:
        base["INJECTED_CONTROL"] = inject
    return base


def _est_value(e):
    return round(float(e.value), 4) if e.ok else None


# Deliberately not run, with the reason. `--list` prints this table and the PR
# carries it: a case nobody attempted has to say so, or "not run" and "we
# forgot" become the same entry.
#
# This prose sits inside `tools/run_case.py`, itself a MODEL_INPUT -- editing
# one of these strings changes this file's hash on every future provenance
# record, same as any other source edit. It does NOT trip `base_check`'s
# StaleBase refusal, because this file is not in DEPENDENCIES: see the
# rationale on DEPENDENCIES above (#129).
NOT_RUN = {}

# These twenty entries used to read "out of scope for this reference profile,
# which freezes the 250 Hz cutoff region". That was true of the profile and it
# was the WRONG REASON for most of them, which is the failure mode a not-run
# table exists to prevent: one plausible sentence covering twenty cases stops
# anybody asking what each is actually blocked on. The profile now freezes
# 1 kHz and 4 kHz as well (`refprofile.CUT_REGIONS_HZ`) and exactly two of the
# twenty ran as a result -- F1B and F1C, above. The other eighteen were never
# blocked on the cutoff, and each now says what it is blocked on.
#
# It was most visibly wrong for F4A, whose cutoff region is 250 Hz: the one the
# profile froze from the start. Nothing about that case was ever out of scope
# for the cutoff reason it was given.

#: The holdout trajectories. The SEQUENCING rule these four were held on is now
#: a mechanism rather than a sentence: `tools/holdout.py` refuses a Holdout-split
#: case whose settings are not committed and clean, records every read, and
#: refuses a second read taken after the model moved. F1D is sealed
#: (docs/scorecard/holdout/F1D.json) and therefore out of this table -- it is
#: attempted, and it is a stated no-verdict until its reference clip is rendered.
#:
#: The other three stay here, AND THE REASON THEY STAY IS NOT SEALING. The
#: sentence this entry used to carry -- "the rig, the profile and the estimators
#: are all ready" -- was one plausible line covering four cases, which is exactly
#: what the comment at the top of this table says a not-run table exists to
#: prevent. It was false for three of them: F2D, F3D and F5D are blocked on the
#: same things their A/B/C rungs are blocked on, none of which is a sequencing
#: rule. Sealing them now would produce three seals nothing can read.
NOT_RUN["F2D"] = (
    "blocked on exactly what F2A/F2B/F2C are blocked on, and NOT on sealing: the "
    "case requires 'Bass loss; Playing weight; peak frequency; peak gain', and a "
    "peak gain quoted at a fixed input level is a statement about that level "
    "because Surge Type 2 is level-independent over the whole probed range and "
    "our fixed-point ladder is not (+32.1 dB at -60 dBFS against +10.0 at -12, at "
    "res 1.20). See NOT_RUN['F2A'] for the measurement and for why "
    "reference_compare.stage_peakdrive's matched-drive answer is not available to "
    "us. A holdout needs a setting whose reading MEANS something; sealing a "
    "resonance trajectory before that definition exists would seal a number "
    "nobody can interpret. The sealing mechanism it will use when the definition "
    "lands is tools/holdout.py, and docs/scorecard/holdout/F1D.json is its "
    "worked example.")
NOT_RUN["F3D"] = (
    "blocked on exactly what F3A/F3B/F3C are blocked on, and NOT on sealing: the "
    "case requires separating MIXER DRIVE from output gain, Surge's mixer drive is "
    "Pre-Filter Gain (parameter 316), and the qualified rig PINS it at '0.00 dB' "
    "as a setting that is not the thing under test. Making 316 the thing under "
    "test is a change to reference_rigs.SurgeRig and to what 'the qualified rig' "
    "means, and it has to be re-qualified after -- not a clip this profile can "
    "render, and not a setting a seal can conjure. Seal it (tools/holdout.py) "
    "once the rig can drive it.")
NOT_RUN["F5D"] = (
    "blocked on exactly what F5A/F5B/F5C are blocked on, and NOT on sealing: no "
    "clip in this profile automates a parameter, deliberately, and our side has no "
    "swept-cutoff render at all -- reference_rigs.OurLadder answers three "
    "questions (tone_gain_db, ring, drive_tone) and a sweep is not one of them. "
    "'Stepping' also cannot be attributed between plugin and host without the "
    "host's automation block size pinned (docs/failure-modes.md: all three plugins "
    "appeared to step at 94 Hz because that was the host's block rate). A sealed "
    "cutoff-motion trajectory would be a setting neither side can produce.")

#: The resonance family. Unblocked on audio since this commit; still blocked on
#: the same definition F2A is.
for _c in ("F2B", "F2C"):
    NOT_RUN[_c] = (
        "blocked on exactly what F2A is blocked on, and no longer on the cutoff: "
        "a peak gain quoted at a fixed input level is a statement about that "
        "level, because Surge Type 2 is level-independent over the whole probed "
        "range and our fixed-point ladder is not (+32.1 dB at -60 dBFS against "
        "+10.0 at -12, at res 1.20). See NOT_RUN['F2A'] for the measurement and "
        "for why reference_compare.stage_peakdrive's matched-drive answer is not "
        "available to us. The resonance LADDER at 1 kHz and 4 kHz was "
        "deliberately not frozen: whoever writes the matched-drive definition "
        "decides which rungs it needs, and freezing ten guesses per region now "
        "would move every consumer's profile hash to cache audio no case can "
        "read. The 250 Hz ladder is already frozen and is enough to write the "
        "definition against.")

#: Mixer drive. A rig change, not a runner change.
for _c in ("F3B", "F3C"):
    NOT_RUN[_c] = (
        "blocked on exactly what F3A is blocked on, and no longer on the cutoff: "
        "the case requires separating MIXER DRIVE from output gain, Surge's "
        "mixer drive is Pre-Filter Gain (parameter 316), and the qualified rig "
        "PINS it at '0.00 dB' as a setting that is not the thing under test. "
        "#87's rig refuses to build when a pin does not hold, which is the "
        "behaviour to keep. Making 316 the thing under test is a change to "
        "reference_rigs.SurgeRig and to what 'the qualified rig' means, and it "
        "has to be re-qualified after, at every cutoff region -- not a clip this "
        "profile can render.")

#: Self oscillation. Renderable on BOTH sides today; no estimator, and no
#: matched-resonance definition.
for _c in ("F4A", "F4B", "F4C", "F4D"):
    NOT_RUN[_c] = (
        "no self-oscillation clip in the profile, and -- separately -- no "
        "estimator in this runner for what the case asks: frequency tracking, "
        "spectrum, stability. The cutoff was never the blocker; F4A's region is "
        "250 Hz, which this profile froze from the beginning, and it still "
        "carried the cutoff excuse. What is actually missing, measured here so "
        "the next agent does not have to: BOTH sides ring. "
        "reference_rigs.OurLadder.ring at resonance 2.00 peaks at 0.55 and "
        "sounds at 236.8 / 949.4 / 1425.2 / 3803.3 Hz for commanded cutoffs of "
        "250 / 1000 / 1500 / 4000 Hz, and SurgeRig.ring exists and is the same "
        "excite-then-remove stimulus. So the audio is a render away. The two "
        "things that are not: (1) an estimator, because 'spectrum' and "
        "'stability' have no definition in this repository yet and a frequency "
        "read off a decaying ring is not the same measurement as one off a "
        "sustained oscillation; (2) WHICH resonance each device is set to, "
        "which is F2A's incommensurability again -- 'each device at its own "
        "maximum' is a defensible definition and it is a definition somebody "
        "has to write down and defend before a number is published against it.")

#: Cutoff motion. Our side cannot produce the stimulus at all.
for _c in ("F5B", "F5C"):
    NOT_RUN[_c] = (
        "blocked on exactly what F5A is blocked on, and no longer on the cutoff: "
        "no clip in this profile automates a parameter, deliberately, and "
        "'stepping' cannot be attributed between the plugin and the host without "
        "the host's automation block size pinned -- docs/failure-modes.md records "
        "all three plugins appearing to step at 94 Hz because that was the "
        "host's block rate. Our side additionally has no swept-cutoff render: "
        "reference_rigs.OurLadder answers three questions (tone_gain_db, ring, "
        "drive_tone) and a sweep is not one of them, so there would be nothing "
        "to compare a frozen sweep against.")

#: Audio-rate modulation. The same missing stimulus as F5, one decade faster.
for _c in ("F6A", "F6B", "F6C", "F6D"):
    NOT_RUN[_c] = (
        "the same missing stimulus as F5, and not the cutoff: the case wants an "
        "identical MODULATED control trace through both devices with the "
        "modulation rate and depth pinned, and reference_rigs.OurLadder has no "
        "modulation input -- its cutoff is an argument to _render, fixed for the "
        "whole buffer. SurgeRig.swept_cutoff can drive the reference side and is "
        "a slow sweep through host automation, which is a different thing from "
        "audio-rate modulation and would be capped by the host block rate "
        "anyway. Sidebands and foldback measured against a stimulus only one "
        "side can produce would be a property of the stimulus. Our ladder "
        "needs a per-sample cutoff input before this case means anything.")

NOT_RUN["F2A"] = (
    "the reference is frozen and the resonance ladder is in the profile; the "
    "COMPARISON is not well posed at a fixed input level. Measured: Surge Type 2's "
    "response at 250 Hz is identical to two decimal places at -60, -36 and -12 dBFS "
    "(its thermal = 1/70 input scaling keeps it small-signal throughout), while our "
    "measured peak at res 1.20 is +32.1 dB at -60 dBFS, +28.3 at -36 and +10.0 at "
    "-12. The two are therefore never at the same drive into their own "
    "nonlinearity, and a peak gain quoted at a fixed input level is a statement "
    "about that level. reference_compare.stage_peakdrive's answer -- match a "
    "fraction of each device's own self-oscillation onset and read the "
    "small-signal end -- is not available to us: our small-signal end is inside "
    "our own quantisation floor, where slope_db_oct refuses every resonant row. "
    "This needs a matched-drive definition written down before it is measured. "
    "The ten-rung ladder is frozen in refprofile/profile.json so whoever writes "
    "it does not have to re-render the reference.")

NOT_RUN["F3A"] = (
    "the case requires separating MIXER DRIVE from output gain. Surge's mixer "
    "drive is Pre-Filter Gain, parameter 316, which the qualified rig PINS at "
    "'0.00 dB' as a setting that is not the thing under test -- and #87's rig "
    "refuses to build when a pin does not hold, which is the behaviour to keep, "
    "not to work around. Making 316 the thing under test is a change to the rig, "
    "not to this runner. The three drive clips at stated input levels are frozen "
    "in the profile and already show the shape of the answer: Surge's h3 at 250 Hz "
    "/ res 0.5 is -113.0 dB at -6 dBFS and -100.6 dB at 0 dBFS against a MEASURED "
    "floor of -122.6 dB, where ours is -22.7 dB at 0 dBFS. That ~78 dB gap is "
    "Surge's documented thermal = 1/70 input scaling, not a finding about either "
    "filter's harmonic ratios, and publishing it as one would be the scorecard "
    "lying in our favour's direction.")

NOT_RUN["F5A"] = (
    "no clip in this profile automates a parameter, deliberately. The case asks "
    "for cutoff MOTION and for the host automation block size to be pinned, and "
    "'stepping' cannot be attributed between the plugin and the host without that "
    "control: docs/failure-modes.md records all three plugins appearing to step at "
    "94 Hz because that was the host's block rate. Our side additionally has no "
    "swept-cutoff render -- reference_rigs.OurLadder answers three questions and a "
    "sweep is not one of them -- so there is nothing to compare a frozen sweep "
    "against yet.")

for _c in ("M2A", "M3A", "M4A", "M6A", "M7A", "M8A"):
    NOT_RUN[_c] = (
        "no qualified Mono reference, and the two candidates failed for different "
        "reasons that are MEASURED and recorded in refprofile/profile.json rather "
        "than inherited. Model D -- the cross-check these cases name -- renders "
        "EXACT silence UNDER DAWDREAMER: peak 0.0 with oscillator 1 on at full "
        "level and the filter wide open, and peak 0.0 with the filter "
        "self-oscillating. That is a property of (plugin, HOST), not of the "
        "plugin: under pedalboard the same Model D renders at full level -- peak "
        "1.000, 8.57 % of samples at the rail, strongest partial 131.00 Hz for "
        "MIDI 60, an octave down and the same default trap as Mini V3 -- and Mini "
        "V3 is the exact reverse, sounding under dawdreamer and silent under "
        "pedalboard. See #123; naming the tool and not the pair is the fifth "
        "instance of it here and the first already written into a file that "
        "presents itself as a reference. So the rig builds and its pins hold, and "
        "under dawdreamer it makes no sound, so nothing downstream of THAT "
        "combination can be a reference until the pair is qualified. Mini V3 does "
        "make sound under dawdreamer, and every "
        "one of its parameters is a bare 0..1 with no units and no readback: its "
        "cutoff can be calibrated against its own self-oscillation "
        "(reference_compare.calibrate_knob) and its ENVELOPE knobs cannot, because "
        "nothing in this repository maps a Mini V3 envelope knob to a time. EACH "
        "OF THESE SIX CASES NAMES 'envelope' IN ITS OWN required_measurements "
        "(capabilities_for() derives it), so a Mini V3 patch frozen at a stated "
        "envelope setting would compare our envelope against an arbitrary knob "
        "position and publish the difference as a result. The envelope-knob "
        "calibration is the missing piece and it is a deliverable of its own. "
        "WHAT THIS ENTRY NO LONGER CLAIMS (#136): it used to say 'Every Mono case "
        "requires envelope timing', which was false and which parked work that was "
        "never blocked. M5C/M5D ask for 'Pitch; harmonic shape; foldback energy' "
        "and name no envelope at all, and M1A/M5A/M5B run TODAY by comparing "
        "against the measured envelope of a frozen Mini V3 recording -- no "
        "knob-to-time mapping anywhere in the path. The blocker is per-capability "
        "and is recorded as one: refprofile.RIG_VERDICTS['miniv3']['capabilities'] "
        "is envelope_timing False with pitch, waveform and sustained_filter True.")
NOT_RUN["E3A"] = ("no shipped patch uses the noise source or oscillator-3 "
                  "modulation, so the stimulus cannot be built from frozen "
                  "material without inventing a patch.")


# ===========================================================================
# what a case consumes FROM THE REFERENCE RIG (#136)
# ===========================================================================
# `refprofile.RIG_VERDICTS` now records a verdict per (rig, host, CAPABILITY).
# That is only half of the fix: a runner can ask "is this rig qualified for what
# this case needs" only if the case says what it needs. This is that half.
#
# **Derived from the case's own `required_measurements` cell, not authored
# beside it.** `docs/scorecard/cases.csv` is the committed spec and it already
# declares, per case, the list of measurements the case is made of. A second
# hand-written table of required capabilities would be a parallel decision
# record free to drift from the spec -- and a capability list that disagrees
# with the case's own measurement list is worse than none, because both look
# authoritative. So the mapping is from MEASUREMENT TERM to capability, the
# terms come out of the spec, and `test_run_case.py` refuses a term that this
# table does not classify.
#
# The partition is complete for the families whose reference is a plugin rig
# (Mono, Filters) and is deliberately not attempted for the ones whose
# reference is frozen audio -- see `REFERENCE_WITHOUT_A_RIG`.

#: Measurement term -> the capabilities measuring it consumes from the rig.
#: Lowercased and stripped, matched EXACTLY against one semicolon-separated
#: field of `required_measurements` -- not by substring. A substring match makes
#: "tracking" (F5, cutoff motion) and "frequency tracking" (F4, self
#: oscillation) the same term, and they are two different capabilities.
CAPABILITY_TERMS = {
    # --- pitch: the rig sounds the note commanded ---------------------------
    "pitch": ("pitch",),
    "pitch trajectory": ("pitch",),
    "pitch/glide trajectory": ("pitch",),
    "frequency tracking": ("pitch",),
    "fundamental/harmonics": ("pitch", "waveform"),
    # --- waveform: what the rig is producing, identified from its output ----
    "harmonic distribution": ("waveform",),
    "harmonic ratios": ("waveform",),
    "harmonic shape": ("waveform",),
    "timbre": ("waveform",),
    "spectrum": ("waveform",),
    "spectral bands": ("waveform",),
    "sidebands": ("waveform",),
    "foldback": ("waveform",),
    "foldback energy": ("waveform",),
    "noise statistics": ("waveform",),
    # --- sustained_filter: a stated operating point, held ------------------
    "corner frequency": ("sustained_filter",),
    "rolloff": ("sustained_filter",),
    "low-band gain": ("sustained_filter",),
    "bass level": ("sustained_filter",),
    "bass loss": ("sustained_filter",),
    "bass retention": ("sustained_filter",),
    "peak frequency": ("sustained_filter",),
    "peak gain": ("sustained_filter",),
    "playing weight": ("sustained_filter",),
    "compression": ("sustained_filter",),
    "dc": ("sustained_filter",),
    "stability": ("sustained_filter",),
    # A trajectory is a value that MOVES, so it needs both the operating point
    # and the proof that commanding it causes the move.
    "resonance trajectory": ("sustained_filter", "filter_causality"),
    "modulation sidebands": ("waveform", "filter_causality"),
    # --- envelope_timing: a COMMANDED time, in seconds ---------------------
    "envelope": ("envelope_timing",),
    "envelope attack": ("envelope_timing",),
    "envelope release": ("envelope_timing",),
    "attack": ("envelope_timing",),
    "decay": ("envelope_timing",),
    "rise/decay": ("envelope_timing",),
    "residual tail": ("envelope_timing",),
    # --- filter_causality: commanding the control causes the effect --------
    "tracking": ("filter_causality",),
    "stepping": ("filter_causality",),
    # Oscillator 3 on a Minimoog can be routed to filter cutoff, to oscillator
    # pitch, or to both. Mapped to `filter_causality` alone because that is the
    # destination M8's own stimulus names; a case that pins the destination to
    # pitch instead should add `pitch_causality` to this entry rather than
    # relying on the reader to infer it.
    "modulation rate/depth": ("filter_causality",),
}

#: Terms that consume NO rig capability, each with the reason -- because "this
#: term is not on the capability axis" and "I forgot to classify this term" look
#: identical in an empty result, and the second one silently shrinks a
#: requirement set.
TERMS_WITHOUT_CAPABILITY = {
    "gain": "a level comparison. Level and clipping are "
            "`rig_qualification.check_level`'s question, which is a PRECONDITION "
            "of every capability (a reference at the rail has lost information "
            "for all of them) rather than a capability of its own. Promoting it "
            "to the axis would make every case require it, which states nothing.",
    "clipping": "the same precondition as `gain`: `check_level` reports the "
                "fraction of samples at the rail, and 8.57 % of Model D's default "
                "patch sits there. An apparatus precondition, not a capability.",
}

#: Families whose reference is FROZEN AUDIO and not a rig under our control, so
#: no rig capability is consumed at all, whatever the case measures. Keyed on
#: the `reference_target` cell so this follows the spec rather than a second
#: list of case ids.
REFERENCE_WITHOUT_A_RIG = {
    "Fischer hardware sample":
        "a hardware recording from the Fischer TR-808 corpus. Nothing commands "
        "it; every measurement is read off the record, so there is no rig whose "
        "capabilities could gate the case.",
    "Second documented hardware setting":
        "the same, at a second documented setting (the Holdout rung).",
    "Qualified mono and drum stems":
        "our own per-bus stems and the written hit schedule. The reference is "
        "this repository's output, not a plugin's.",
}

#: Capabilities a case's TERMS imply but which the case does not actually
#: consume, with the measurement that makes that true. This is the exemption
#: mechanism and it exists because of exactly one distinction, which is the
#: whole of #136: measuring an envelope OFF A RECORD needs no knob-to-time
#: mapping, while commanding one does.
#:
#: Keyed by case id, and every entry must name its evidence -- an exemption
#: without one is how a requirement gets dropped because it was inconvenient.
WITHOUT_CAPABILITY = {
    cid: {"envelope_timing":
          "this case does not command the reference's envelope: it compares our "
          "envelope against the MEASURED envelope of a frozen Mini V3 recording. "
          "The provenance record says so in its own words -- "
          "`envelope_calibration_source` reads 'frozen " + cid + " Mini V3 "
          "measurements' (tools/mono_m5a_score.py) -- and the case runs and "
          "scores today, which is the evidence that no knob-to-time mapping is "
          "in the path. Mini V3's envelope knobs are uncalibrated and that is "
          "irrelevant here, which is the distinction one boolean per rig could "
          "not express."}
    for cid in ("M1A", "M5A", "M5B")
}


def _case_row(case_id: str) -> dict:
    for c in load_cases():
        if c["case_id"] == case_id:
            return c
    raise KeyError(case_id)


def measurement_terms(case: dict) -> list:
    """The case's own `required_measurements` cell, as terms."""
    return [t.strip().lower()
            for t in (case.get("required_measurements") or "").split(";")
            if t.strip()]


def capabilities_for(case_id: str, case: dict | None = None) -> tuple:
    """Which rig capabilities this case consumes -- `refprofile.CAPABILITIES`
    names, sorted into that table's order.

    `()` is a real answer and means "no reference RIG is in this case's path"
    (`REFERENCE_WITHOUT_A_RIG`). An unclassified term RAISES rather than
    shrinking the set: a requirement that vanishes because nobody mapped its
    term is how one boolean came to park 32 cases in the first place."""
    case = case if case is not None else _case_row(case_id)
    target = (case.get("reference_target") or "").strip()
    if target in REFERENCE_WITHOUT_A_RIG:
        return ()
    want: set = set()
    for term in measurement_terms(case):
        if term in CAPABILITY_TERMS:
            want.update(CAPABILITY_TERMS[term])
        elif term in TERMS_WITHOUT_CAPABILITY:
            continue
        else:
            raise rp.Refused(
                f"{case_id}'s required_measurements names {term!r}, which "
                f"CAPABILITY_TERMS does not classify. Add it there with the "
                f"capabilities measuring it consumes, or to "
                f"TERMS_WITHOUT_CAPABILITY with why it consumes none. An "
                f"unclassified term must not silently shrink a case's "
                f"requirements")
    for cap, _why in (WITHOUT_CAPABILITY.get(case_id) or {}).items():
        want.discard(cap)
    return tuple(c for c in rp.CAPABILITIES if c in want)


def capability_refusal(case_id: str, rig: str, host: str,
                       case: dict | None = None) -> str | None:
    """`None` if `rig` under `host` is qualified for everything `case_id`
    consumes; otherwise the refusal, NAMING THE CAPABILITY.

    #136's item 3 at the case level. "Mini V3 is not qualified" sent a reader
    looking for a missing qualification run and parked 32 cases; "M3A needs
    envelope_timing and Mini V3 is not qualified for it (it IS qualified for
    pitch, waveform, sustained_filter)" sends them to the one calibration that
    is missing, and tells the next person which cases do not need it."""
    want = capabilities_for(case_id, case)
    missing = []
    for cap in want:
        try:
            rp.require_capability(rig, host, cap)
        except rp.Refused as why:
            missing.append(str(why))
    if not missing:
        return None
    return (f"{case_id} consumes {', '.join(want)} from its reference rig and "
            f"{len(missing)} of those is not available: " + " | ".join(missing))


def plan_for(case_id: str) -> str:
    """What this runner will do with a case: 'drum', 'ensemble', 'not-run' or
    'unplanned'."""
    if case_id == "M1A":
        return "mono-bass"
    if case_id in ("M5A", "M5B"):
        return "mono"
    if case_id in NOT_RUN:
        return "not-run"
    # A Holdout case with a committed seal is ATTEMPTED, under the plan its seal
    # names. Whether it produces a number is then a question about the apparatus
    # (F1D's reference clip is not frozen yet, so it is a stated no-verdict) and
    # no longer a question about sequencing, which is what `NOT_RUN` was holding
    # these four cases on.
    sealed = sealed_plans().get(case_id)
    if sealed:
        return sealed
    if case_id in DRUM_CASE_VOICE:
        return "drum"
    if case_id in ENSEMBLE_CASES:
        return "ensemble"
    if case_id in FILTER_CASES:
        return "filter"
    return "unplanned"


# ===========================================================================
# 7. Running one case
# ===========================================================================
# The commit/uncommitted-tree/content-hash primitives below used to be
# defined here. They now live in `tools/provenance.py` so the
# render/analyse/accept manifest scheme (`tools/manifest.py`, issue #68) can
# produce provenance blocks in the same shape without a second, competing
# format -- this is a pure extraction, re-exported under the same names so
# every call site below (and every existing test that reaches for
# `run_case.worktree_state` etc.) is unchanged.
_sha = provenance.sha_of
_git = provenance.git
source_commit = provenance.source_commit
worktree_state = provenance.worktree_state
_file_sha = provenance.file_sha
_now = provenance.now

# The bench prints this, whole, on the exit-0 path of an M5A run and nowhere
# else. It is the question that is the M5A runner's own; whether the transcript
# is one clean, un-injected PASS from a named simulator is `i2s_transcript`'s.
M5A_SPI_I2S_VERIFIED = "M5A path verified from SPI pins through the production voice and I2S pins"


def mono_reference_pulse_mapping(manifest: dict) -> str:
    """Summarize only waveform labels the reference actually classified."""
    values = {str(measurement["waveform"])
              for segment in manifest["timeline"]["segments"]
              if segment["wave"] == "pulse"
              for measurement in segment["measurements"]
              if measurement.get("waveform") is not None}
    return ", ".join(sorted(values)) or "waveform not classified in frozen reference"


# 0 match, 1 mismatch (a result), 2 did not run (no evidence). The repository's
# verifier convention, kept on the record as well as in the exit status: a case
# that produced no evidence and a case that was measured and scored badly need
# opposite responses, and a scorecard that renders them alike gets the wrong one.
OUTCOME_CODE = {"pass": 0, "fail": 1, "no verdict": 2, "not run": 2}
OUTCOME_MEANING = "0 match, 1 mismatch (a result), 2 did not run (no evidence)"


class StaleBase(Exception):
    """The premise of the whole batch is false. Not a per-case refusal."""


# The inputs a result DEPENDS ON and does not own. If one of these differs from
# `origin/main`, an earlier green run does not cover the tree -- which is
# exactly what happened: eight drum cases refused because this worktree's
# `drums_fx.py` had eight circuits while origin/main's had eleven.
# `refprofile/profile.json` is here because a result measured against a
# different frozen reference is not comparable with one measured against this
# one -- the same argument that put `drums_fx.py` here.
#
# `model/reference_rigs.py` is deliberately NOT here, although the filter
# cases render our side from it. It is the file a reference-profile branch
# changes, so gating on it would make the gate unsatisfiable on exactly the
# branch that has to run the board -- and CLAUDE.md is explicit that an
# unsatisfiable gate is worse than no gate. It is hashed onto every record
# through MODEL_INPUTS instead, so a stale result is still detectable.
#
# `refprofile/profile.json` names the EVIDENCE-ONLY file (#129): clip hashes,
# commanded and read-back parameters, rig identity. Its prose sibling,
# `refprofile/profile-notes.json` (verdict/why/readback-caption text), is
# deliberately NOT here and never will be -- that split is the fix for the
# incident #129 opens with, where a verdict string living inside the hashed
# file meant correcting a factual error in it refused every measurement
# checked against that file's hash for the wrong reason. `refprofile.
# load_profile()` merges the two back in memory for a reader; nothing here
# reads the merged form, only the evidence file's bytes.
#
# `tools/run_case.py` (this file) is NOT here either, although its own
# `NOT_RUN` table carries prose of the same shape (why a case is not run).
# Unlike `profile.json`, this file's prose sits inside a MODEL_INPUT, not a
# DEPENDENCY: editing a `NOT_RUN` string changes this file's hash in every
# future provenance record, which is a CORRECT statement about a source file
# that changed -- this is code, not frozen evidence, and every edit to it is
# supposed to look like a new tool. It only becomes #129's problem if this
# file is ever added to DEPENDENCIES, which would gate a batch's refusal on
# a comment edit. Keep it out.
DEPENDENCIES = ("model/drums_fx.py", "model/voice_fx.py", "model/audio_measure.py",
                "model/drum_verify.py", "refprofile/profile.json",
                "docs/scorecard/cases.csv")


def base_check(allow_stale: bool = False) -> dict:
    """Assert the premise of the whole batch BEFORE any of it runs.

    This exists because of a specific, expensive shape of wrong answer. Eight
    drum cases came back

        REFUSED: the eight-stop kit does not implement LC / MT / MC / HC /
        CL / RS / MA / CY

    which is exactly what the runner should say about the tree it had -- and
    was a false statement about the project, because the complete sixteen-sound
    kit had landed on `origin/main` two commits earlier. Eight honest per-case
    refusals read as a permanent hole in the instrument, and the next person
    would have re-implemented voices that already existed.

    A stale premise is a property of the BATCH, not of a case, so it refuses
    the batch. Per-case refusals describe the instrument; this describes our
    checkout, and the two must never come out looking alike.

    **What it refuses on is the DEPENDENCIES, not the commit count.** `main`
    moves several times an hour here and most of those commits cannot change a
    measurement; refusing on all of them would train everyone to pass
    `--allow-stale`, and an ignored gate is worse than no gate. So: any of
    `DEPENDENCIES` differing from `origin/main`, or a drum circuit count that
    differs, refuses. Being behind on anything else is recorded and warned
    about, because it is still worth knowing when reading the record.

    **AHEAD IS NOT BEHIND.** A content difference against `origin/main` was
    enough to refuse, and that made the gate unsatisfiable on exactly the
    branches that have most reason to run it: a branch whose whole subject is
    repairing `model/audio_measure.py` differs from `origin/main` BECAUSE of
    the repair, and the only way to measure the repair was `--allow-stale`,
    which then stamped every record with a staleness warning that was false.
    An ignored gate and a lying record are both worse than no gate.

    Compare differing dependencies against the common ancestor: a repair on
    this branch stays measurable when main gains an unrelated documentation
    commit. A differing dependency that changed upstream still refuses, even
    when this branch also changed it. All differences remain in provenance.
    If the common ancestor is unavailable, retain the conservative refusal.
    """
    ref = "origin/main"
    have = _git("rev-parse", "--verify", f"{ref}^{{commit}}").strip()
    if not have:
        return {"checked": False,
                "why": f"no {ref} in this clone -- the base could not be checked"}
    behind = int(_git("rev-list", "--count", f"HEAD..{ref}").strip() or 0)
    import drums_fx as dx

    stale_deps = {}
    upstream_text = {}
    for rel in DEPENDENCIES:
        theirs = _git("show", f"{ref}:{rel}")
        upstream_text[rel] = theirs
        ours = ""
        try:
            ours = (ROOT / rel).read_text()
        except OSError:
            pass
        if theirs and ours and theirs != ours:
            stale_deps[rel] = {"origin_main": hashlib.sha256(theirs.encode()).hexdigest()[:12],
                               "here": hashlib.sha256(ours.encode()).hexdigest()[:12]}

    theirs_stops = None
    for line in _git("show", f"{ref}:model/drums_fx.py").splitlines():
        if line.startswith("N_STOPS, N_ENV"):
            try:
                theirs_stops = int(line.split("=")[1].split(",")[0])
            except (IndexError, ValueError):
                theirs_stops = None
            break

    ahead = int(_git("rev-list", "--count", f"{ref}..HEAD").strip() or 0)
    is_ahead_only = behind == 0
    upstream_changed = set(DEPENDENCIES)
    if not is_ahead_only:
        common = _git("merge-base", "HEAD", ref).strip()
        if common:
            for rel in DEPENDENCIES:
                previous = _git("show", f"{common}:{rel}")
                # Empty/failed reads retain the conservative refusal.
                if previous and previous == upstream_text[rel]:
                    upstream_changed.discard(rel)
    stale = {rel: detail for rel, detail in stale_deps.items()
             if not is_ahead_only and rel in upstream_changed}
    ahead_deps = {rel: detail for rel, detail in stale_deps.items() if rel not in stale}
    state = {"checked": True, "origin_main": have[:12], "behind_commits": behind,
             "ahead_commits": ahead,
             "n_stops_here": dx.N_STOPS, "n_stops_origin_main": theirs_stops,
             "stale_dependencies": stale,
             "ahead_dependencies": ahead_deps,
             "allow_stale": allow_stale}
    problems = []
    if stale:
        problems.append("these inputs differ from origin/main: " + ", ".join(sorted(stale)))
    if theirs_stops is not None and theirs_stops != dx.N_STOPS and "model/drums_fx.py" in stale:
        problems.append(f"the kit here has {dx.N_STOPS} drum circuits, {ref} has {theirs_stops}")
    state["problems"] = problems
    if ahead_deps:
        state["ahead_note"] = (
            f"These inputs differ because this branch changed them, while {ref} "
            f"has no missing changes to these dependencies: {', '.join(sorted(ahead_deps))}.")
    if problems and not allow_stale:
        raise StaleBase("; ".join(problems) +
                        f" -- rebase onto {ref} and re-run. Refusing the whole batch: "
                        f"per-case refusals from a stale checkout describe our tooling, "
                        f"not the instrument, and read like capability gaps. "
                        f"--allow-stale overrides and records that it did.")
    if behind and not problems:
        state["note"] = (f"{behind} commit(s) behind {ref}, none of them touching an "
                         f"input this measurement depends on")
    return state


BASE_STATE: dict = {}


def provenance(inputs: dict, artefacts: dict, config: dict) -> dict:
    """What this result was produced by, in enough detail to re-derive it
    rather than re-trust it."""
    return {
        "engine": ENGINE,
        "worktree": worktree_state(),
        "base_check": BASE_STATE,
        "command": " ".join([os.path.relpath(sys.argv[0], ROOT)] + sys.argv[1:])
                   if sys.argv and sys.argv[0] else "(imported)",
        "config": config,
        "python": sys.version.split()[0],
        "run_at": _now(),
        "inputs": inputs,
        "artefacts": artefacts,
        "outcome_code": None,            # filled in once the board has judged it
        "outcome_code_meaning": OUTCOME_MEANING,
    }


# The generated inputs every result here depends on: change one and an earlier
# green result no longer covers the tree.
MODEL_INPUTS = ("model/drums_fx.py", "model/voice_fx.py", "model/audio_measure.py",
                "model/reference_rigs.py", "tools/run_case.py", "tools/refprofile.py",
                "tools/mono_m5a_score.py", "tools/measure_mono_m5a_reference.py",
                "tools/scorecard.py", "refprofile/profile.json", "docs/scorecard/cases.csv")


def model_input_hashes(extra: dict | None = None) -> dict:
    d = {rel: _file_sha(ROOT / rel) for rel in MODEL_INPUTS}
    d.update(extra or {})
    return d


def analysis_run() -> str:
    return (f"run_case@{_sha(__file__)} + audio_measure@{_sha(ROOT / 'model' / 'audio_measure.py')}"
            f" + mono_m5a_score@{_sha(ROOT / 'tools' / 'mono_m5a_score.py')}"
            f" + scorecard@{_sha(ROOT / 'tools' / 'scorecard.py')}"
            f" at {_now()}")


RUBRIC_CHANGE = "rubric change (measurement-version change), not a sound change"


#: Where a `fixed-model` result goes when the case it names is already anchored
#: on the integrated RTL. A SUBDIRECTORY of results/ rather than a sibling file,
#: because `tools/scorecard.py` reads `results/<case>.json` and
#: `tools/scorecard_delta.py` globs `results/*.json` -- a sibling
#: `E1A-fixed-model.json` would read as a case called "E1A-fixed-model".
MODEL_TWIN_DIR = "model-twin"


def result_destination(dest: pathlib.Path, res: dict, *, prepare: bool = True) -> pathlib.Path:
    """Where this result may be written, which is not always where it was asked
    to go.

    A MODEL RESULT MUST NOT SILENTLY REPLACE AN INTEGRATED-RTL ANCHOR. Every
    case here is scored `fixed-model`, and the board has exactly one result path
    per case -- so `run_case.py --batch "First 32"` (which `make board` runs)
    would overwrite an anchor measured on the chip with a measurement of the
    model of the chip, leave no trace, and the board would go back to saying no
    case has been measured on the instrument. That is the expensive direction of
    the mistake: the model can be re-derived in seconds, the anchor is a
    twenty-five-minute RTL run.

    So an anchor is kept and the model result is written beside it under
    `results/model-twin/`, with the swap announced. Neither is discarded, and
    `tools/compare_ensemble_candidate.py` is the tool that compares them.
    Pass `prepare=False` to locate the record before writing a WAV or filter
    curve beside it. The lookup skips directory creation and the write announcement."""
    if res.get("engine") == "integrated-rtl" or not dest.is_file():
        return dest
    try:
        held = json.loads(dest.read_text())
    except (OSError, ValueError) as e:
        # Unreadable is not "not an anchor": it may BE an anchor (a 25-minute
        # RTL run) that is merely damaged, and the caller is about to write, so
        # a model result must not overwrite it (#610). An integrated-rtl result
        # returned `dest` above, but that only SELECTS the destination: the
        # write path (`write_result`) then runs `carry_rubric_history`, which
        # refuses the corrupt record too, so no engine repairs it. Restoring it
        # from git is the only repair, by design.
        raise Refused(f"{dest} is present but unreadable ({type(e).__name__}: {e}); "
                      f"it may be an integrated-rtl anchor, so a {res.get('engine')} "
                      f"result will not overwrite it. Restore it from git.")
    if held.get("engine") != "integrated-rtl":
        return dest
    twin = dest.parent / MODEL_TWIN_DIR / dest.name
    if not prepare:
        return twin
    twin.parent.mkdir(parents=True, exist_ok=True)
    print(f"{dest.stem}: {dest.name} holds an integrated-rtl measurement "
          f"({held.get('source_commit', '?')}); this {res.get('engine')} result is written to "
          f"{twin.relative_to(dest.parent.parent) if dest.parent.parent in twin.parents else twin}"
          f" rather than replacing it. Neither is discarded.")
    return twin


def stated_path(path: pathlib.Path) -> str:
    """A path as a record states it: relative to the checkout while it is
    inside one, absolute once it is not.

    `path.relative_to(ROOT)` raised for anything outside the checkout, so an
    artefact written out there could not have been recorded at all."""
    if path.is_relative_to(ROOT):
        return str(path.relative_to(ROOT))
    return str(path if path.is_absolute() else path.resolve())


def on_board(results_dir: pathlib.Path) -> bool:
    """Whether `--results` is the published results directory, however it is
    spelled. The one question every artefact's placement asks, asked here so
    that no writer answers it by a comparison of its own."""
    return results_dir.resolve() == RESULTS.resolve()


def artefact_directory(results_dir: pathlib.Path, *,
                       model_record_case: str | None = None) -> pathlib.Path:
    """Choose where to write a filter response curve or a rendered WAV.

    A run that lands on the board keeps the established directory under
    `build/scorecard`, because that is the path the published records name
    (`provenance.artefacts`). Off the board, a drum or ensemble WAV and this
    runner's model filter curve follow their model record into `model-twin/`
    when an RTL anchor occupies the requested JSON path; `model_record_case`
    names the case whose record the artefact is written beside. An artefact
    whose record another CLI writes straight into the requested directory --
    the RTL scorer's curve -- states no case, and stays there.
    Mono cases use `model_wav_destination` because M1A publishes its WAV
    beside its frozen reference.

    Both CLIs (`main` here and `tools/score_f1_rtl.py` for the RTL curve)
    refuse an injected run whose requested directory is `AUDIO_OUT`, where
    the run could overwrite a board artefact."""
    if on_board(results_dir):
        return AUDIO_OUT
    if model_record_case is not None:
        # An RTL anchor can already exist beyond a not-yet-created "missing/..".
        # Look it up in the eventual directory, keeping --results as spelled.
        directory = results_dir.resolve()
        record = result_destination(directory / f"{model_record_case}.json",
                                    {"engine": ENGINE}, prepare=False)
        return results_dir / record.parent.relative_to(directory)
    return results_dir


def response_destination(results_dir: pathlib.Path, case_id: str,
                         tag: str = "") -> pathlib.Path:
    """Where a filter case's response curve is written, resolved through
    `artefact_directory` from the same decision as the record's destination
    rather than independently of it.

    Until #1412 the writer took a file-name SUFFIX and chose the directory
    itself, so every run of an engine wrote one shared file: an injected
    control given a `--results` of its own still replaced the clean board
    curve, and the control's record named the clean run's curve as its own.

    Off the board this runner's model curve follows its record (#1450): when
    an RTL anchor in the requested directory sends the record to
    `model-twin/`, the curve is written there too. Until then the curve alone
    stayed in the requested directory, so copying `model-twin/` carried the F1
    score without the response it was read from. The RTL scorer's curve
    (a `tag`, `tools/score_f1_rtl.py`) does not follow: that CLI writes its
    record straight into the requested directory, and its curve belongs
    beside it.

    Off the board, a destination that IS the board's own curve for this case
    is refused rather than returned (#1430). `--results build/scorecard` is
    not the board, so "beside the record" names the published curve itself,
    and a clean run carries no `--inject` for the earlier refusal to catch.

    The directory is chosen once, by the call that returns it, and the check
    is asked of that directory: wherever the curve is finally written, the
    check has looked at the same place."""
    name = f"{case_id}-ours-response{tag}.json"
    model_record = None if tag else case_id
    directory = artefact_directory(results_dir, model_record_case=model_record)
    if not on_board(results_dir):
        _refuse_published(directory.absolute(), AUDIO_OUT / name, case_id,
                          own="response curve", kind="response curve")
    return directory / name


RENDERED_WAV_SUFFIX = {"drum": "-ours.wav", "ensemble": "-mix.wav"}


def wav_destination(results_dir: pathlib.Path | None, case_id: str,
                    suffix: str, *, injected: bool = False) -> pathlib.Path:
    """Where a rendered WAV is written: through `artefact_directory`, under the
    writer's own file name (`-ours.wav` for a drum case, `-mix.wav` for an
    ensemble case).

    Until #1414 both writers took no results directory and wrote `AUDIO_OUT`
    whatever `--results` said, so an injected control given a directory of its
    own still replaced the WAV a published record names, and the control's
    record named that shared file as its own.

    Off the board, a destination that IS the board's own WAV for this case is
    refused rather than returned (#1430), on the file it resolves to: through
    `model-twin/`, through a symlinked directory, or through a link to the WAV.
    An injected control (`injected`) is refused the same file on its own terms,
    wherever its directory is (#1414).

    `None` is a caller that states no results directory -- today the one
    direct caller, `tools/clap_d12a_probe.py`, which takes the clap's numbers
    alone and writes no record. It gets the established shared path, as
    `run_filter_case` gives its curve."""
    filename = f"{case_id}{suffix}"
    directory = artefact_directory(results_dir or RESULTS, model_record_case=case_id)
    candidate = directory / filename
    published = AUDIO_OUT / filename
    if injected and _names_one_file(candidate, published):
        raise Refused(f"{case_id}: --inject refuses to write {stated_path(candidate.absolute())}, "
                      f"which is the published WAV {stated_path(published.resolve())}. "
                      "Pass another --results.")
    if results_dir is not None and not on_board(results_dir):
        _refuse_published(directory.absolute(), published, case_id,
                          own="WAV", kind="WAV")
    return candidate


#: The plans whose case writes a model WAV that a published record names.
MODEL_WAV_KINDS = ("mono", "mono-bass")


def published_model_wav(kind: str, case_id: str) -> pathlib.Path:
    """The model WAV a published record of a mono family case names in
    `provenance.artefacts.ours`: under the shared directory for M5
    (`results/M5B.json` names `build/scorecard/M5B-model.wav`), beside its
    frozen reference for M1A (`results/M1A.json` names
    `docs/scorecard/mono-m1a-miniv3/m1a-model.wav`). Two directories, which is
    why the mono writers cannot take `wav_destination` as it stands."""
    if kind == "mono":
        return wav_destination(RESULTS, case_id, "-model.wav")
    if kind == "mono-bass":
        import mono_m1a_score
        return mono_m1a_score.PUBLISHED_MODEL_WAV
    raise Refused(f"a {kind} case has no model WAV")


def _names_one_file(candidate: pathlib.Path, published: pathlib.Path) -> bool:
    """Whether `candidate` and `published` are one file: the same path once
    symlinks, `.` and `..` are resolved -- or, both existing, the same inode,
    which is what a hard link is and no path comparison can see. Two paths of
    which one does not exist are not one file."""
    candidate = candidate.resolve()
    published = published.resolve()
    if candidate == published:
        return True
    if not (candidate.exists() and published.exists()):
        return False
    return os.path.samefile(candidate, published)


def _refuse_published(directory: pathlib.Path, published: pathlib.Path, case_id: str, *,
                      own: str, kind: str) -> None:
    """Refuse an off-board artefact destination that is the board's own file
    for the same case (#1430). `directory` is where the artefact would go,
    spelled as the run spelled its `--results`; `published` is the board's
    file for it. One file by `_names_one_file`'s two tests, and by neither
    more nor less, so a destination helper cannot be stricter or looser than
    its sisters.

    The destination is named as it was given and the published file as it
    resolves, because those are the two things a person needs to see that
    `--results` and the board's artefact are one path."""
    candidate = directory / published.name
    if _names_one_file(candidate, published):
        raise Refused(f"{case_id}: --results would put this run's {own} at "
                      f"{stated_path(candidate)}, which is the published {kind} "
                      f"{stated_path(published.resolve())} that "
                      f"{stated_path(RESULTS / f'{case_id}.json')} names; "
                      "pass another --results")


def model_wav_destination(results_dir: pathlib.Path, kind: str, case_id: str, *,
                          keep_audio: bool = True) -> pathlib.Path | None:
    """Where a CLEAN run's model WAV is written for a case of a mono family,
    or `None` when the run writes none.

    On the board it is the published WAV, so a default run keeps the path its
    published record names. Anywhere else it is beside the selected model
    record (under model-twin/ for an RTL anchor) under the same file name,
    so a directory outside the checkout is stated
    absolutely (`stated_path`) -- except when "beside the record" IS the
    published WAV. `--results build/scorecard` (M5B) and `--results
    docs/scorecard/mono-m1a-miniv3` (M1A) are legal spellings of exactly that:
    the run would put its own render under the board row's name, and no
    `--inject` refusal applies because nothing is injected. That destination
    is refused, as the file it resolves to and not as the spelling given.

    Until #1422 neither mono writer was told the results directory, so every
    clean run wrote the published WAV whatever `--results` said.

    An injected control's WAV is tagged with its injection and is not routed
    here. `keep_audio` counts where the writer has it: without audio neither
    mono writer writes a WAV, so no destination of such a run can collide.
    (Until #1430 M5's measurement wrote its WAV whatever `--no-audio` said,
    so for an M5 case the destination was checked whatever the flag said.)"""
    published = published_model_wav(kind, case_id)
    if not keep_audio:
        return None
    if on_board(results_dir):
        return published
    directory = artefact_directory(results_dir, model_record_case=case_id)
    _refuse_published(directory.absolute(), published, case_id, own="model WAV", kind="WAV")
    return directory.resolve() / published.name


def artefact_destination(results_dir: pathlib.Path, kind: str, case_id: str, *,
                         keep_audio: bool = True, injected: bool = False) -> pathlib.Path | None:
    """The artefact a run of `case_id` writes that a published record names,
    or `None` when the run writes none: the one question `main` asks of every
    chosen case before anything runs.

    It asks through the helpers the family's writer will use, so a refusal
    raised here is the writer's own, raised before `base_check` and before a
    sample is rendered rather than from inside the writer -- and so the two
    cannot disagree about where the artefact goes. A plan with no artefact, or
    a run that will not write one, has nothing that can collide.

    A clean run is asked of every family (#1430). An injected run is asked only
    of the rendered WAVs, whose final path can enter `model-twin/` or be a hard
    link even in an ordinary results directory (#1414): a mono control's WAV
    is tagged with its injection and is never the published name."""
    if injected:
        if keep_audio and kind in RENDERED_WAV_SUFFIX:
            # main creates --results before measuring. Inspect its eventual
            # directory even if a component before ".." does not exist yet.
            return wav_destination(results_dir.resolve(), case_id,
                                   RENDERED_WAV_SUFFIX[kind], injected=True)
        return None
    if kind in MODEL_WAV_KINDS:
        return model_wav_destination(results_dir, kind, case_id, keep_audio=keep_audio)
    if not keep_audio:
        return None
    if kind in RENDERED_WAV_SUFFIX:
        return wav_destination(results_dir, case_id, RENDERED_WAV_SUFFIX[kind])
    if kind == "filter":
        return response_destination(results_dir, case_id)
    return None


def write_result(case: dict, dest: pathlib.Path, res: dict, *,
                 carry_history: bool = True) -> pathlib.Path:
    """The batch write path, in the order it must run: choose WHERE
    (`result_destination`), carry the record's earlier scores
    (`carry_rubric_history`), and only then write. Returns the path written.

    Both guards raise `Refused` before a byte changes, so a corrupt existing
    record is never overwritten by any engine (#600, #610). A `Refused` is not
    caught here; inside `--batch` it ends the run (#615)."""
    dest = result_destination(dest, res)
    if carry_history:
        carry_rubric_history(case, dest, res)
    dest.write_text(json.dumps(res, indent=2, sort_keys=False) + "\n")
    return dest


def carry_rubric_history(case: dict, dest: pathlib.Path, res: dict) -> None:
    """Keep a record's earlier scores when the RUBRIC under it changes.

    When the record being replaced was scored under a different measurement
    policy -- a metric's purpose, tolerance, units or the required set -- its
    verdict is appended to `rubric_history`, labelled as a rubric change, so a
    headline that moves because the ruler moved cannot be read as the sound
    improving (#141: the cowbell's 11.34 -> 2.82 is exactly that). Earlier
    history is carried forward unchanged. Same policy: history is only
    carried, never added to, because a re-measurement is not a rubric change."""
    import scorecard
    old = None
    if dest.exists():
        # A record that is present but unreadable is REFUSED, not read as "no
        # earlier record": that dropped its rubric_history and the write that
        # follows then overwrote it (#600).
        try:
            old = json.loads(dest.read_text())
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as e:
            raise Refused(f"{dest} is present but unreadable ({type(e).__name__}: "
                          f"{e}); its rubric_history would be lost. Restore it from git.")
    history = list((old or {}).get("rubric_history") or [])
    if old is not None:
        before, after = scorecard.evaluate(case, old), scorecard.evaluate(case, res)
        # A property newly marked UNQUALIFIED is a measurement-version change too.
        # The new record is then a no-verdict and carries no measurement_policy,
        # so the comparison below cannot see it; this does (plan084 section 5:
        # "preserve history").
        newly_unq = sorted(n for n, m in (res.get("metrics") or {}).items()
                           if m.get("qualification") == "UNQUALIFIED"
                           and (old.get("metrics") or {}).get(n, {}).get("qualification") != "UNQUALIFIED")
        if newly_unq and before.get("measurement_policy"):
            history.append({
                "kind": RUBRIC_CHANGE,
                "changed": {n: {"before": "qualified (estimator in use)", "after": "UNQUALIFIED"}
                            for n in newly_unq},
                "superseded_at": _now(),
                "state": before["state"], "worst": before["worst"], "why": before["why"],
                "properties": before.get("properties"),
                "measurement_policy": before["measurement_policy"],
                "source_commit": old.get("source_commit"),
                "analysis_run": old.get("analysis_run"),
                "metrics": old.get("metrics"),
                "note": ("the superseded record may also predate a SOUND change; compare its "
                         "source_commit and provenance.inputs with the new record's"),
            })
        elif (before.get("measurement_policy") and after.get("measurement_policy")
                and before["measurement_policy"] != after["measurement_policy"]):
            bp, ap = before["measurement_policy"], after["measurement_policy"]
            changed = {n: {"before": bp["metrics"].get(n), "after": ap["metrics"].get(n)}
                       for n in sorted(set(bp["metrics"]) | set(ap["metrics"]))
                       if bp["metrics"].get(n) != ap["metrics"].get(n)}
            if bp["required"] != ap["required"]:
                changed["(required)"] = {"before": bp["required"], "after": ap["required"]}
            history.append({
                "kind": RUBRIC_CHANGE,
                "changed": changed,
                "superseded_at": _now(),
                "state": before["state"], "worst": before["worst"], "why": before["why"],
                "properties": before.get("properties"),
                "measurement_policy": before["measurement_policy"],
                "source_commit": old.get("source_commit"),
                "analysis_run": old.get("analysis_run"),
                "metrics": old.get("metrics"),
            })
    if history:
        res["rubric_history"] = history


def invalid_metric(units: str, why: str, tolerance: float | None = None) -> dict:
    """No distance, not zero distance. There is deliberately no `error` key."""
    m = {"units": units, "valid": False, "why": why}
    if tolerance:
        m["tolerance"] = tolerance
    return m


def measure_pair(name, units, est, ours, ref, tol_rule, ctx, est_ref=None) -> dict:
    """`est_ref`, when given, is the estimator for the REFERENCE side.

    It exists for one metric and is not a loophole: "low-band gain" is a gain
    against the SAME instrument with its filter out of the way, so each side's
    estimator carries its own wide-open plateau. A plateau in dBFS compared
    across two instruments is a level mismatch wearing a measurement's
    clothes; a ratio inside one instrument is not. Everything else here passes
    one estimator and it is used on both sides, which is the rule."""
    a = est(*ours)
    b = (est if est_ref is None else est_ref)(*ref)
    # An estimate that says ok with a non-finite number is refused HERE, at
    # the point of use: json writes NaN happily and the board must never be
    # handed one as an error (review of #241).
    for side, e in (("reference", b), ("ours", a)):
        if e.ok and not is_finite_number(e.value):
            return invalid_metric(units, f"{side}: estimator returned a non-finite "
                                         f"value {e.value!r}")
    if not b.ok:
        return invalid_metric(units, f"reference: {b.reason} {b.detail}")
    tol, basis = tol_rule(b.value, ctx)
    if not a.ok:
        m = invalid_metric(units, f"ours: {a.reason} {a.detail}", tol)
        m["reference"] = round(float(b.value), 4)
        return m
    if not tol or not math.isfinite(tol):
        # The basis carries the rule's own reason when it has one (a tolerance
        # rule that REFUSES says why -- see `tol_f0_discrimination`), and a
        # reason is the difference between a refusal and a shrug.
        why = f"no usable tolerance for reference {b.value!r}"
        return invalid_metric(units, f"{why}: {basis}" if basis else why)
    return {"value": round(float(a.value), 4), "units": units,
            "reference": round(float(b.value), 4),
            "error": round(float(a.value) - float(b.value), 4),
            "tolerance": round(float(tol), 4), "valid": True,
            "tolerance_basis": basis, "purpose": metric_purpose(name)}


def write_wav16(path: pathlib.Path, x, sr: int):
    path.parent.mkdir(parents=True, exist_ok=True)
    y = np.clip(np.asarray(x) * 32768.0, -32768, 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(y.tobytes())


def drum_measurements(voice: str, ours_x, ours_sr: int, ref_x, ref_sr: int,
                      rel: str, required: list) -> tuple:
    """The drum plan applied to one pair of recordings: the metrics and the
    windowing convention both sides were measured under.

    Split out of `run_drum_case` so that an engine OTHER than the fixed model
    can be scored through exactly this estimator chain -- the integrated-RTL
    anchor (tools/score_drum_i2s.py) passes the samples it decoded off the I2S
    pins as `ours_x`. Nothing here knows which engine produced them, which is
    the point: a second copy of this loop is a second measurement contract."""
    # Each side names itself, so a refused lead says WHICH recording could not
    # supply one. A reference that was cut into the strike and a render that
    # was need opposite responses.
    ref_y = prepare(ref_x, ref_sr, side=f"the reference recording {rel}")
    ours_y = prepare(ours_x, ours_sr, side=f"our {voice} render")
    # #163: the two calls above READ as symmetric, and #101, #160 F2 and #161
    # were three comparisons that read exactly that way and were not. So the
    # pair asserts the state `prepare` left both sides in -- rates windowed
    # alike in samples, the guaranteed lead on each side, finite, not silent --
    # and REFUSES, naming every violating field, before any metric runs. It
    # compares apparatus state only: first sample, peak and length are the
    # sounds' own and legitimately differ. tools/preparation_contract.py.
    prep_contract.check_prepared_pair(
        prep_contract.Side(f"the reference recording {rel}", ref_y, ref_sr),
        prep_contract.Side(f"our {voice} render", ours_y, ours_sr))
    ref, ours = (ref_y, ref_sr), (ours_y, ours_sr)
    windowing = {"ours": lead_report(ours_x, ours_sr),
                 "reference": lead_report(ref_x, ref_sr)}

    ctx = {}
    f0 = _f0(voice, 0.010, 0.200)(*ref)
    if f0.ok:
        ctx["ref_f0"] = f0.value

    metrics = {}
    for name, units, est, tol_rule in DRUM_PLAN[voice]:
        metrics[name] = measure_pair(name, units, est, ours, ref, tol_rule, ctx)
        if (voice, name) in UNQUALIFIED:
            metrics[name] = unqualified_metric(units, UNQUALIFIED[(voice, name)], metrics[name])
    for m in [m for m in required if m not in metrics]:
        metrics[m] = invalid_metric("", "this runner has no estimator for it")
    return metrics, windowing


def run_drum_case(case: dict, refdir: pathlib.Path, inject: str, keep_audio: bool, *,
                  results_dir: pathlib.Path | None = None) -> dict:
    """One drum case: our solo render against its Fischer recording.

    `results_dir` is where this run's record goes, and so where its WAV is
    written (`wav_destination`). A caller that states none -- one that writes
    no record anywhere -- gets the established shared path."""
    voice = DRUM_CASE_VOICE[case["case_id"]]
    required = [m.strip() for m in case["required_measurements"].split(";") if m.strip()]
    base = {"engine": ENGINE, "case_id": case["case_id"], "subject": case["subject"],
            "source_commit": source_commit(), "analysis_run": analysis_run()}

    why = ""
    if voice not in REF_MAIN:
        why = f"the Fischer corpus has no reference recording mapped for {voice}"
    elif voice not in DRUM_PLAN:
        why = f"this runner has no measurement plan for {voice}"
    if why:
        base.update({
            "reference_profile": "none",
            "render_run": "not rendered", "audio": "none",
            "note": (f"REFUSED: {why}. There is nothing to compare, so this case "
                     f"has no distance -- not a zero one."),
            "provenance": provenance(model_input_hashes(), {},
                                     dict(voice=voice, refs=str(refdir), inject=inject or None)),
            "metrics": {m: invalid_metric("", why) for m in required}})
        return base

    ref_x, ref_sr, rel, setting = load_reference(voice, refdir, inject)
    ours_x, ours_sr = render_drum_solo(voice, inject=inject or None)
    metrics, windowing = drum_measurements(voice, ours_x, ours_sr, ref_x, ref_sr, rel, required)

    import drums_fx as dx
    audio_path, audio = "not written (--no-audio)", f"reference {rel}; ours not written"
    if keep_audio:
        p = wav_destination(results_dir, case["case_id"], RENDERED_WAV_SUFFIX["drum"],
                            injected=bool(inject))
        write_wav16(p, ours_x, ours_sr)
        audio_path = stated_path(p)
        audio = f"reference {rel}; ours {audio_path}"

    base.update({
        "provenance": provenance(
            model_input_hashes({f"reference:{rel}": _file_sha(refdir / rel)}),
            {"ours": audio_path, "reference": str(refdir / rel)},
            dict(voice=voice, refs=str(refdir), inject=inject or None,
                 render_seconds=SOLO_SECONDS.get(voice, 2.2), accent=1.0,
                 bus_gain=0.45, level_matched=True)),
        "reference_profile": f"fischer-tr808-103852:{rel} ({setting})",
        "reference_identity": REF_ID,
        "render_run": (f"drums_fx@{_sha(ROOT / 'model' / 'drums_fx.py')} "
                       f"kit_with_sounds({voice!r}) solo, one hit at accent 1.0, "
                       f"{SOLO_SECONDS.get(voice, 2.2):.2f} s, both drum buses 0.45, "
                       f"{dx.SR} Hz, circuit {dx.SOUND_STOP[voice]} of {dx.N_STOPS}"),
        "audio": audio,
        "tolerance_policy": TOLERANCE_POLICY,
        # #103 and section 8 row 12: a number that cannot be re-derived can
        # only be re-trusted. This is the convention both sides were windowed
        # under, per side, so a reader can check the thing #101 turned out to
        # be rather than assume it.
        "windowing": windowing,
        "metrics": metrics,
        "diagnostics": {
            "ours_peak_fs": round(float(np.abs(ours_x).max()), 6),
            "ours_rms_fs": round(float(am.rms(ours_x)), 6),
            "reference_peak_fs": round(float(np.abs(ref_x).max()), 6),
            "reference_rate_hz": ref_sr, "ours_rate_hz": ours_sr,
            "level_matched": True,
            "note": ("levels are not compared: the Fischer set pinned LEVEL at "
                     "maximum for every voice, so its inter-voice levels are not "
                     "the machine's. Original-gain peak and RMS are recorded above."),
        },
    })
    if inject:
        base["INJECTED_CONTROL"] = inject
    return base


def run_ensemble_case(case: dict, keep_audio: bool, *,
                      results_dir: pathlib.Path | None = None, injected: bool = False) -> dict:
    """One ensemble case: the final mix against its own stems and schedule.

    `results_dir` is where this run's record goes, and so where its WAV is
    written (`wav_destination`), as in `run_drum_case`."""
    patch, dense = ENSEMBLE_CASES[case["case_id"]]
    required = [m.strip() for m in case["required_measurements"].split(";") if m.strip()]
    r = render_ensemble(patch, dense)
    sr, mix = r["sr"], r["mix"]
    stem_sum = sum(r["stems"].values())

    metrics = {}

    # Event timing: each stop's row alone, against the frames its writes were
    # made at. The reference is the schedule itself, which is why this case
    # needs no external reference at all -- and the worst stop is what is
    # reported, never an average over the stops that were on time.
    tol, basis = tol_fixed(10.0, "event timing")(0.0, {})
    worst, worst_stop, refusal, outside_total = None, "", "", 0
    for stop_name, (sig, sched) in r["per_stop"].items():
        e = worst_event_offset_ms(sig / 32768.0, sr, sched)
        outside_total += int((e.detail or {}).get("onsets_outside_the_schedule", 0))
        if not e.ok:
            refusal = refusal or f"{stop_name}: {e.reason} {e.detail}"
            continue
        if worst is None or e.value > worst:
            worst, worst_stop = e.value, stop_name
    if refusal or worst is None:
        metrics["Event timing"] = invalid_metric("ms", refusal or "no stop to measure", tol)
    else:
        metrics["Event timing"] = {"value": round(worst, 4), "units": "ms", "reference": 0.0,
                                   "error": round(worst, 4), "tolerance": tol, "valid": True,
                                   "tolerance_basis": basis, "worst_stop": worst_stop}

    # Bus balance: does the one hard rail in output_fx change the sum?
    if am.rms(stem_sum) <= 0 or am.rms(mix) <= 0:
        metrics["bus balance"] = invalid_metric("dB", "a silent render")
    else:
        v = 20.0 * math.log10(am.rms(mix) / am.rms(stem_sum))
        metrics["bus balance"] = {"value": round(v, 4), "units": "dB", "reference": 0.0,
                                  "error": round(v, 4), "tolerance": 0.5, "valid": True,
                                  "tolerance_basis": "bus sum"}

    # Output artifacts: samples on the rail of the unnormalised final output.
    rail = 100.0 * am.clipped_fraction(mix, 32767.0)
    metrics["output artifacts"] = {"value": round(rail, 6), "units": "% of samples",
                                   "reference": 0.0, "error": round(rail, 6),
                                   "tolerance": 0.01, "valid": True,
                                   "tolerance_basis": "rail"}

    for m in required:
        metrics.setdefault(m, invalid_metric("", "this runner has no estimator for it"))

    audio = "not written (--no-audio)"
    if keep_audio:
        p = wav_destination(results_dir, case["case_id"], RENDERED_WAV_SUFFIX["ensemble"],
                            injected=injected)
        write_wav16(p, mix / 32768.0, sr)
        audio = stated_path(p)

    return {
        "engine": ENGINE, "case_id": case["case_id"], "subject": case["subject"],
        "source_commit": source_commit(), "analysis_run": analysis_run(),
        "provenance": provenance(model_input_hashes(), {"mix": audio},
                                 dict(patch=patch, dense=dense, bpm=r["bpm"],
                                      seconds=r["n"] / sr, bus_gain=0.45, limiter=False)),
        "reference_profile": ("our own per-bus stems and the written hit schedule; "
                              "no external reference is involved in this case"),
        "render_run": r["render"], "audio": audio,
        "tolerance_policy": TOLERANCE_POLICY,
        "metrics": metrics,
        "diagnostics": {
            "peak_fs": round(float(np.abs(mix).max()) / 32768.0, 6),
            "stem_peaks_fs": {k: round(float(np.abs(s).max()) / 32768.0, 6)
                              for k, s in r["stems"].items()},
            "scheduled_events": len(r["hits_s"]),
            "stops_timed": sorted(r["per_stop"]),
            "onsets_outside_the_schedule": outside_total,
            "dc_offset_fs": round(float(mix.mean()) / 32768.0, 8),
            "patch": r["patch"], "bpm": r["bpm"],
        },
    }


def is_holdout(case: dict) -> bool:
    return (case.get("split") or "").strip().lower() == "holdout"


def _empty_record(case: dict, refdir: pathlib.Path, inject: str) -> dict:
    cid = case["case_id"]
    return {"engine": ENGINE, "case_id": cid, "subject": case.get("subject", ""),
            "source_commit": source_commit(), "analysis_run": analysis_run(),
            "reference_profile": "", "render_run": "", "audio": "",
            "provenance": provenance(model_input_hashes(), {},
                                     dict(refs=str(refdir), inject=inject or None))}


def run_case(case: dict, refdir: pathlib.Path, inject: str = "",
             keep_audio: bool = True, *, record_reads: bool = True,
             results_dir: str = "") -> dict | None:
    """One case's result dict, or None when the case is deliberately not run.

    **A `Holdout`-split case is REFUSED unless its settings are already
    committed.** That gate is here rather than in each family's runner so no
    future scorer can route around it: `tools/holdout.py` asserts that the seal
    is tracked and clean, puts what it was measured against on the record, and
    records the read. A holdout scored like an ordinary development case is the
    failure this repository could not detect after the fact -- "there is no way
    to tell afterwards which it was" -- and it costs one function call to make
    impossible.

    `results_dir` is where this run's records go, and so where a filter case's
    response curve, a drum or ensemble case's WAV and a mono case's model WAV
    are placed beside the record (`response_destination`, `wav_destination`,
    `model_wav_destination`); a caller that leaves it unstated gets the
    established board path for them."""
    cid = case["case_id"]
    kind = plan_for(cid)
    if kind == "not-run":
        return None
    block = None
    if is_holdout(case):
        model_state = holdout.model_state_sha256(model_input_hashes())
        try:
            block = holdout.assert_readable(cid, model_state=model_state)
        except holdout.Refused as e:
            required = [m.strip() for m in (case.get("required_measurements") or "").split(";")
                        if m.strip()]
            res = _empty_record(case, refdir, inject)
            res["note"] = f"REFUSED: {e}"
            res["holdout"] = {"state": "unsealed", "holdout_claim": False,
                              "why": str(e), "how_to_check": holdout.HOW_TO_CHECK}
            res["metrics"] = {m: invalid_metric("", f"holdout not sealed: {e}")
                              for m in required}
            if inject:
                res["INJECTED_CONTROL"] = inject
            return res
    res = _measure_case(case, refdir, inject, keep_audio, results_dir=results_dir)
    if res is None:
        return None
    if block is not None:
        res["holdout"] = block
        if record_reads and not inject and holdout.was_read(res):
            # A number was taken off a sealed holdout. THAT is the act the policy
            # is about, so it goes in the ledger before anybody reads the record:
            # a second reading at a different model state is refused from here on
            # until the transition is recorded.
            state, worst, _why = verdict_of(case, res)
            entry = holdout.record_read(
                cid, block, engine=res.get("engine", ENGINE), state=state,
                worst=worst, result_path=results_dir or "(not stated by the caller)",
                command=" ".join([os.path.relpath(sys.argv[0], ROOT)] + sys.argv[1:])
                        if sys.argv and sys.argv[0] else "(imported)")
            res["holdout"]["ledger_read"] = entry["n"]
            res["holdout"]["ledger"] = str(holdout.LEDGER.relative_to(ROOT)) \
                if ROOT in holdout.LEDGER.parents else str(holdout.LEDGER)
    return res


def _measure_case(case: dict, refdir: pathlib.Path, inject: str = "",
                  keep_audio: bool = True, *, results_dir: str = "") -> dict | None:
    """The measurement itself. `run_case` is the entry point: it holds the
    holdout gate, which must not be reachable around."""
    cid = case["case_id"]
    kind = plan_for(cid)
    if kind == "not-run":
        return None
    base = _empty_record(case, refdir, inject)
    required = [m.strip() for m in (case.get("required_measurements") or "").split(";")
                if m.strip()]
    # Where this run's record goes, for every artefact written beside it; None
    # when the caller states none, and each writer then takes the established
    # shared path.
    record_dir = pathlib.Path(results_dir) if results_dir else None
    try:
        if kind == "mono-bass":
            import mono_m1a_score
            # An injected control's WAV keeps its injection-tagged name under the
            # shared directory; a clean run's follows its record.
            wav = None
            if inject:
                wav = AUDIO_OUT / f"M1A-{inject}-model.wav"
            elif record_dir is not None:
                wav = model_wav_destination(record_dir, kind, cid, keep_audio=keep_audio)
            return mono_m1a_score.run(case, inject, keep_audio, wav_dest=wav)
        if kind == "drum":
            return run_drum_case(case, refdir, inject, keep_audio, results_dir=record_dir)
        if kind == "ensemble":
            return run_ensemble_case(case, keep_audio, results_dir=record_dir,
                                     injected=bool(inject))
        if kind == "filter":
            # asked only of a run that will write the curve: `--no-audio` into
            # the published directory is an ordinary off-board run (#1430)
            dest = (response_destination(record_dir, cid)
                    if record_dir is not None and keep_audio else None)
            return run_filter_case(case, inject, keep_audio, response_dest=dest)
        if kind == "mono":
            if inject:
                output_path = AUDIO_OUT / f"{cid}-model-control-{inject}.wav"
            elif record_dir is not None:
                output_path = model_wav_destination(record_dir, kind, cid, keep_audio=keep_audio)
            else:
                # a caller that states no results directory: the writer's own path
                output_path = None
            # `keep_audio` reaches the writer itself (#1430): with it off no
            # WAV is written, wherever this run's destination was going to be
            measured = mono_m5a.measure(case_id=cid, engine="selected", inject=inject,
                                         output_path=output_path, keep_audio=keep_audio)
            report_path = None
            smoke_sha = None
            if cid == "M5A":
                smoke_dir = ROOT / "build/scorecard/M5A-spi-i2s"
                report_path = smoke_dir / "verification.txt"
                smoke = subprocess.run(
                    [sys.executable, str(ROOT / "rtl-sketch/verify_synth_top.py"),
                     "--m5a-smoke", "--filter2x", "--m5a-pulse-shape", mono_m5a.M5A_PULSE_WAVE,
                     "--m5a-saw-cutoff-hz", "20000",
                     "--m5a-saw-volume-correction-db", "-0.45428",
                     "--outdir", str(smoke_dir),
                     "--wav-out", str(smoke_dir / "m5a-i2s.wav")],
                    cwd=ROOT, capture_output=True, text=True, timeout=3600)
                report_path.parent.mkdir(parents=True, exist_ok=True)
                report_path.write_text(smoke.stdout + smoke.stderr)
                text = report_path.read_text()
                where = report_path.relative_to(ROOT)
                if smoke.returncode != 0:
                    raise mono_m5a.Refused(f"SPI-to-I2S M5A smoke did not pass; see {where}")
                wav_path = smoke_dir / "m5a-i2s.wav"
                if not wav_path.is_file():
                    raise mono_m5a.Refused(f"SPI-to-I2S M5A smoke wrote no decoded WAV; see {where}")
                # The transcript must be ONE clean PASS and must digest the WAV
                # the bench wrote beside it: a control run, a run that also said
                # `FAIL --` (#1376) or a transcript from another WAV is not evidence.
                i2s_transcript.validate_clean_pass(
                    text, wav_sha256=hashlib.sha256(wav_path.read_bytes()).hexdigest(),
                    refuse=mono_m5a.Refused, prefix=f"SPI-to-I2S M5A smoke ({where}): ")
                if M5A_SPI_I2S_VERIFIED not in text:
                    raise mono_m5a.Refused(f"SPI-to-I2S M5A smoke did not verify the M5A path; see {where}")
                smoke_sha = hashlib.sha256(report_path.read_bytes()).hexdigest()
            profile = mono_m5a.MANIFESTS[cid]
            manifest = json.loads(profile.read_text())
            notes = sorted({ev["note"] for seg in manifest["timeline"]["segments"]
                            for ev in seg["midi_events"]})
            duration = manifest["timeline"]["audio_duration_s"]
            pulse_mapping = mono_reference_pulse_mapping(manifest)
            outputs = {"ours": measured["audio"]}
            if report_path is not None:
                outputs["spi_i2s"] = str(report_path.relative_to(ROOT))
            inputs = model_input_hashes({f"frozen:{cid}:audio": "sha256:" + measured["reference_sha256"],
                                         f"frozen:{cid}:manifest": "sha256:" + measured["manifest_sha256"]})
            config = {**measured["model_configuration"],
                      "case_id": cid,
                      "reference": "frozen Mini V3 WAV",
                      "reference_pulse_classification": pulse_mapping,
                      "inject": inject or None}
            if smoke_sha:
                config["spi_i2s_smoke"] = "selected filter2x, saw 20000 Hz, gain correction -0.45428 dB"
            base.update({
                "reference_profile": (f"Mini V3 {manifest['identity']['version']} via "
                                      f"dawdreamer {manifest['identity']['host_version']}; frozen raw audio"),
                "reference_identity": manifest["reference_kind"],
                "analysis_version": measured["analysis_version"],
                "render_run": (
                    f"fixed integer model; engine={config['name']}; "
                    f"osc2x={config['oscillator_oversample_2x']}; "
                    f"filter_rate_converted={config['filter_rate_converted']}; "
                    f"filter_preserve_headroom={config['filter_preserve_headroom']}; "
                    f"filter_causal={config['filter_causal']}; "
                    f"pulse479_filter_candidate={config['pulse479_filter_candidate']}; "
                    f"pulse control={config['pulse_control_label']}; "
                    f"effective pulse={config['pulse_effective_waveform']} "
                    f"({config['pulse_effective_duty_percent']:.2f}% duty); "
                    f"saw cutoff={config['saw_cutoff_override_hz']} Hz; "
                    f"saw gain correction={config['saw_volume_correction_db']:+.5f} dB; "
                    f"envelope={config['envelope_calibration_source']}; MIDI {notes}, "
                    f"complete {duration:.2f} s phrase"),
                "audio": measured["audio"], "note": measured["note"],
                "tolerance_policy": mono_m5a.TOLERANCES,
                "metrics": measured["metrics"],
                "diagnostics": {"reference_sha256": measured["reference_sha256"],
                                "reference_manifest_sha256": measured["manifest_sha256"],
                                "cutoff_calibration": measured["cutoff_calibration"],
                                "model_segments": measured["model_segments"],
                                "events": measured["event_diagnostics"],
                                "wrong_then_right": measured["wrong_then_right"],
                                "duration_s": measured["duration_s"],
                                **({"spi_i2s_report_sha256": smoke_sha} if smoke_sha else {})},
                "provenance": provenance(inputs, outputs, config)})
            if inject:
                base["INJECTED_CONTROL"] = inject
            return base
        base["note"] = "REFUSED: this runner has no plan for this case."
        base["metrics"] = {m: invalid_metric("", "no measurement plan") for m in required}
        return base
    except (Refused, rp.Refused, mono_m5a.Refused) as e:
        base["note"] = f"REFUSED: {e}"
        base["metrics"] = {m: invalid_metric("", str(e)) for m in required}
        if inject:
            base["INJECTED_CONTROL"] = inject
        return base
    except Exception as e:                       # pragma: no cover - guard
        base["note"] = f"REFUSED: {type(e).__name__}: {e}"
        base["traceback"] = traceback.format_exc(limit=6)
        base["metrics"] = {m: invalid_metric("", f"{type(e).__name__}: {e}")
                           for m in required}
        return base


# ===========================================================================
# 8. CLI
# ===========================================================================
def load_cases() -> list[dict]:
    with open(CASES_CSV) as fh:
        return list(csv.DictReader(fh))


def verdict_of(case: dict, res: dict | None) -> tuple:
    """The board's own verdict for one result, so the runner reports what the
    board will say rather than its own opinion of it."""
    sys.path.insert(0, str(ROOT / "tools"))
    import scorecard
    r = scorecard.evaluate(case, res)
    return r["state"], r["worst"], r["why"]


def control_changed(clean: tuple, injected: tuple) -> bool:
    """Return whether an injection changed an observable board outcome.

    A state-only control is false green when the clean case already fails.
    Preserve the useful distance in that situation: a valid injected result
    must either change state or move the board's worst error.  Missing worst
    values cannot establish a change, so two refusals never count as a fired
    control.
    """
    clean_state, clean_worst = clean[:2]
    injected_state, injected_worst = injected[:2]
    if clean_state != injected_state:
        return True
    if clean_worst is None or injected_worst is None:
        return False
    return not math.isclose(float(clean_worst), float(injected_worst),
                            rel_tol=1e-9, abs_tol=1e-6)


CONTROL_CAUSE = {
    "REF_MISSING": "no-such-file.wav",
    "REF_PROFILE_MISSING": "no-such-clip",
    "REF_PROFILE_TAMPERED": "hashes",
    "F1_LEGACY_SUBSTITUTE": "not the selected filter",
}


def control_outcome(expect: str, inject: str, case_ids: list[str],
                    plans: dict[str, str], clean: dict[str, tuple],
                    injected: dict[str, tuple]) -> tuple[str, str]:
    """Judge an injected control only when its clean baseline is usable.

    `REFUSED` is distinct from a caught defect: missing references, unplanned
    cases, and incomplete comparisons cannot make an injection look effective.
    Verdict tuples contain (state, worst, explanation, injection note).
    """
    if not case_ids:
        return "refused", "no cases were selected"
    unplanned = [cid for cid in case_ids if plans.get(cid) in (None, "not-run", "unplanned")]
    if unplanned:
        return "refused", f"cases are not implemented: {unplanned}"
    if set(clean) != set(case_ids) or set(injected) != set(case_ids):
        return "refused", "clean and injected runs did not execute the same nonempty case set"

    def valid_measurement(v: tuple) -> bool:
        state, worst = v[:2]
        return state in ("pass", "fail") and is_finite_number(worst)

    for cid in case_ids:
        baseline, result = clean[cid], injected[cid]
        if not valid_measurement(baseline):
            return "refused", f"{cid} clean baseline has no valid measured verdict"
        if expect == "changed":
            if not valid_measurement(result):
                return "refused", f"{cid} injected run has no valid measured verdict"
            if not control_changed(baseline, result):
                return "fail", f"{cid} is indistinguishable from the clean baseline"
        elif expect == "no verdict":
            if result[0] != "no verdict":
                if result[0] == "not run":
                    return "refused", f"{cid} injected run did not execute"
                return "fail", f"{cid} injection did not produce no verdict"
            cause = CONTROL_CAUSE.get(inject)
            note = " ".join(str(part) for part in result[2:]).lower()
            if not cause or cause not in note:
                return "fail", f"{cid} refusal does not identify the {inject} mutation"
        elif expect == "fail":
            if not valid_measurement(result):
                return "refused", f"{cid} injected run has no valid measured verdict"
            if baseline[0] != "pass":
                return "refused", f"{cid} clean baseline must pass to qualify a fail control"
            if result[0] != "fail":
                return "fail", f"{cid} injection did not produce fail"
        elif expect == "pass":
            if not valid_measurement(result):
                return "refused", f"{cid} injected run has no valid measured verdict"
            if result[0] != "pass":
                return "fail", f"{cid} injection did not produce pass"
    return "pass", f"{inject} caused the expected result on {len(case_ids)} measured case(s)"


def cmd_list(cases: list[dict]) -> int:
    if not cases:
        print("0 cases match the selection")
        return 0
    print(f"{'case':<7}{'family':<10}{'batch':<14}{'plan':<11}reason / reference")
    print("-" * 100)
    counts = {}
    for c in cases:
        kind = plan_for(c["case_id"])
        counts[kind] = counts.get(kind, 0) + 1
        why = ""
        if kind == "not-run":
            why = NOT_RUN[c["case_id"]]
        elif kind == "drum":
            v = DRUM_CASE_VOICE[c["case_id"]]
            why = (f"{v} vs {REF_MAIN[v][0]} ({REF_MAIN[v][1]})" if v in REF_MAIN
                   else f"{v} is not implemented by the kit -- no verdict, with the reason")
        elif kind == "ensemble":
            p, d = ENSEMBLE_CASES[c["case_id"]]
            why = f"{p}, {'dense' if d else 'sparse'} 808 groove, stems vs final output"
        elif kind == "filter":
            try:
                f = filter_spec(c["case_id"])
                why = (f"selected 2x path + surge-type2-clean-v1 vs frozen "
                       f"{f['ref_clip']} (cut {f['cut_hz']:.0f} Hz, res {f['res_ref']})")
            except Refused as e:
                why = f"REFUSED: {e}"
            if is_holdout(c):
                why = f"[sealed holdout] {why}"
        elif kind == "mono":
            why = ("fixed integer-model phrase vs frozen Mini V3; " +
                   ("includes SPI-to-I2S smoke" if c["case_id"] == "M5A"
                    else "model-only; no integrated RTL claim"))
        elif is_holdout(c):
            why = ("Holdout with no committed seal: REFUSED rather than scored "
                   "(tools/holdout.py)")
        else:
            why = "no plan in this runner"
        print(f"{c['case_id']:<7}{c['family']:<10}{c['batch']:<14}{kind:<11}{why[:70]}")
    print("-" * 100)
    print("  ".join(f"{k}: {v}" for k, v in sorted(counts.items())))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cases", nargs="*", help="case ids, e.g. D01A")
    ap.add_argument("--batch", help='a batch from cases.csv, e.g. "First 32"')
    ap.add_argument("--family", help="Drums | Mono | Filters | Ensemble")
    ap.add_argument("--all", action="store_true", help="every case in cases.csv")
    ap.add_argument("--list", action="store_true", help="print the plan and stop")
    ap.add_argument("--refs", default=str(configured_refs()),
                    help=f"the Fischer TR-808 corpus (default {REFS_DEFAULT}, ${REFS_ENV})")
    ap.add_argument("--results", default=None,
                    help="where result JSON goes; off the board, a filter case's "
                         "response curve, a drum or ensemble case's WAV and a mono "
                         "case's model WAV go beside it. A directory whose file would "
                         "be the board's own published artefact is refused")
    ap.add_argument("--inject", default="",
                    choices=["", "REF_F0_20PCT", "REF_MISSING", "REF_CORNER_2X",
                             "MONO_PITCH_UP_25_CENTS", "CB_GATE_THE_SUM",
                             "REF_PROFILE_MISSING", "REF_PROFILE_TAMPERED",
                             *F1_INJECTS],
                    help="an injected control; requires --results outside the board")
    ap.add_argument("--expect", default="",
                    choices=["", "pass", "fail", "no verdict", "changed"],
                    help="exit 1 unless every case lands in this state (for controls); "
                         "'changed' compares injected results with a clean run")
    ap.add_argument("--no-audio", action="store_true",
                    help="do not write the rendered WAVs or response curves (any family)")
    ap.add_argument("--allow-stale", action="store_true",
                    help="run even though this tree is behind origin/main, and say so "
                         "on every record it writes")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)

    all_cases = load_cases()
    if a.list:
        sel = all_cases
        if a.batch:
            sel = [c for c in sel if c["batch"] == a.batch]
        if a.family:
            sel = [c for c in sel if c["family"] == a.family]
        return cmd_list(sel)

    by_id = {}
    for c in all_cases:
        # keyed by case id, so of two rows of one id only the later would be
        # selected and run, the earlier never seen (#2222). cases.csv is read
        # by a bare csv.DictReader: no validator sits ahead of this.
        if c["case_id"] in by_id:
            n = sum(1 for other in all_cases if other["case_id"] == c["case_id"])
            print(f"REFUSED: cases.csv holds case {c['case_id']!r} {n} times, and the runner "
                  "selects a case by id: of two rows only the later would be run",
                  file=sys.stderr)
            return 2
        by_id[c["case_id"]] = c
    chosen: list[dict] = []
    for cid in a.cases:
        if cid not in by_id:
            print(f"no such case: {cid}", file=sys.stderr)
            return 2
        chosen.append(by_id[cid])
    if a.batch:
        chosen += [c for c in all_cases if c["batch"] == a.batch]
    if a.family:
        chosen += [c for c in all_cases if c["family"] == a.family]
    if a.all:
        chosen += all_cases
    if not chosen:
        ap.error("name at least one case, or --batch / --family / --all / --list")
    if a.expect and not a.inject:
        ap.error("--expect is only meaningful together with --inject")
    seen, uniq = set(), []
    for c in chosen:
        if c["case_id"] not in seen:
            seen.add(c["case_id"])
            uniq.append(c)
    chosen = uniq

    outdir = pathlib.Path(a.results) if a.results else RESULTS
    # An injected control's output is not evidence. It must not be able to
    # land on the board, whatever else goes wrong in this invocation.
    if a.inject and outdir.resolve() == RESULTS.resolve():
        print("--inject refuses to write into docs/scorecard/results; pass --results",
              file=sys.stderr)
        return 2
    # Nor into the directory the board's response curves and rendered WAVs live
    # in: a filter case's curve and a drum or ensemble case's WAV are written
    # beside the results, so a control whose --results IS that directory would
    # replace the clean board's own (#1412, #1414).
    if a.inject and outdir.resolve() == AUDIO_OUT.resolve():
        print(f"--inject refuses to write into {stated_path(AUDIO_OUT)}, where the "
              "board's response curves and rendered WAVs live; pass another --results",
              file=sys.stderr)
        return 2
    # Check every selected artefact before starting the batch. The final path
    # can enter model-twin/ or be a hard link even in an ordinary results
    # directory. A clean run is asked of every family: its artefact follows its
    # record, so a --results whose "beside the record" IS the published one
    # would put this run's own render or curve under the board row's name with
    # nothing injected to refuse it (#1422 for the mono families, #1430 for the
    # rest). An injected run is asked only what can overwrite a board file
    # from an ordinary directory (#1414).
    try:
        for c in chosen:
            artefact_destination(outdir, plan_for(c["case_id"]), c["case_id"],
                                 keep_audio=not a.no_audio, injected=bool(a.inject))
    except Refused as e:
        print(f"REFUSED: {e}", file=sys.stderr)
        return 2

    # The premise of the batch, asserted before any of it runs. A stale
    # checkout produces per-case refusals that read like capability gaps, and
    # that has already happened once here.
    global BASE_STATE
    try:
        BASE_STATE = base_check(a.allow_stale)
    except StaleBase as e:
        print(f"REFUSED: {e}", file=sys.stderr)
        return 2
    if not BASE_STATE.get("checked"):
        print(f"NOTE: {BASE_STATE.get('why')}")
    elif BASE_STATE.get("problems"):
        print(f"WARNING (--allow-stale): {'; '.join(BASE_STATE['problems'])}")
    elif BASE_STATE.get("note"):
        print(f"base: {BASE_STATE['note']}")

    refdir = pathlib.Path(a.refs)
    outdir.mkdir(parents=True, exist_ok=True)
    print(f"reference corpus: {refdir}{'' if refdir.exists() else '   (ABSENT)'}")
    print(f"results into:     {outdir}")
    if a.inject:
        print(f"INJECTED CONTROL: {a.inject} -- this output is a control, not evidence")
    print()
    print(f"{'case':<7}{'state':<12}{'worst':>7}  note")
    print("-" * 96)

    states, errors, code = {}, 0, 0
    clean_verdicts = {}
    plans = {c["case_id"]: plan_for(c["case_id"]) for c in chosen}
    if a.expect:
        unplanned = [cid for cid, kind in plans.items() if kind in ("not-run", "unplanned")]
        if unplanned:
            print(f"CONTROL REFUSED: cases are not implemented: {unplanned}",
                  file=sys.stderr)
            return 2
        print("CONTROL BASELINE: measuring the same cases without the injection")
        for c in chosen:
            # A control's baseline is not evidence about the instrument, so it
            # does not consume a sealed holdout's reading either.
            clean = run_case(c, refdir, "", keep_audio=False, record_reads=False)
            clean_verdicts[c["case_id"]] = (*verdict_of(c, clean), clean.get("note", ""))
        print("CONTROL BASELINE: complete\n")
    injected_verdicts = {}
    for c in chosen:
        cid = c["case_id"]
        if plan_for(cid) == "not-run":
            states["not run"] = states.get("not run", 0) + 1
            code = max(code, OUTCOME_CODE["not run"])
            print(f"{cid:<7}{'not run':<12}{'--':>7}  {NOT_RUN[cid][:60]}")
            continue
        res = run_case(c, refdir, a.inject, keep_audio=not a.no_audio,
                       record_reads=not a.dry_run, results_dir=str(outdir))
        # Judge BEFORE writing, so the outcome code on the record is the board's
        # verdict and not this runner's opinion of it.
        state, worst, why = verdict_of(c, res)
        injected_verdicts[cid] = (state, worst, why, res.get("note", ""))
        res.setdefault("provenance", {})["outcome_code"] = OUTCOME_CODE[state]
        if not a.dry_run:
            # A `Refused` from here (a corrupt existing record, #600/#610) is
            # deliberately NOT caught: it ends the whole batch, because
            # skipping the case would leave a stale record on the board that
            # reads as current. Documented and tested (#615).
            write_result(c, outdir / f"{cid}.json", res, carry_history=not a.inject)
        states[state] = states.get(state, 0) + 1
        code = max(code, OUTCOME_CODE[state])
        if "traceback" in res:
            errors += 1
        w = f"{worst:.2f}" if worst is not None else "--"
        note = why or res.get("note", "")
        print(f"{cid:<7}{state:<12}{w:>7}  {note[:60]}")

    print("-" * 96)
    print("  ".join(f"{k}: {v}" for k, v in sorted(states.items())))
    if a.expect:
        outcome, reason = control_outcome(
            a.expect, a.inject, [c["case_id"] for c in chosen], plans,
            clean_verdicts, injected_verdicts)
        if outcome == "refused":
            print(f"CONTROL REFUSED: {reason}", file=sys.stderr)
            return 2
        if outcome == "fail":
            print(f"CONTROL DID NOT FIRE: {reason}", file=sys.stderr)
            return 1
        print(f"control fired: {reason}")
        return 0
    if errors:
        print(f"{errors} case(s) hit an unexpected internal error; see the result JSON",
              file=sys.stderr)
    print(f"exit {code}: {OUTCOME_MEANING}")
    return code


if __name__ == "__main__":
    sys.exit(main())
