#!/usr/bin/env python3
"""Render the Mini V4 reference suite on an operator Mac (#1050).

    python3 tools/render_miniv4_suite.py --list
    python3 tools/render_miniv4_suite.py --render M1B --out docs/scorecard/miniv4-suite/renders \
        --licence-established "serial activated, verified in Arturia Software Center on this Mac"

Mini V4 ships only for macOS/Windows, so **this script never runs its render
on a fleet worker** -- there is nothing to run it on. `--list` (the dry run)
works anywhere: it prints every case in `docs/scorecard/miniv4-suite/suite.json`
with its render settings and exits 0, having attempted nothing.

Outcomes, per this repository's exit contract (tools/exit_contract.py):

    exit 0  PASS     the case rendered and its record was written
    exit 1  FAIL     the calibration note rendered but its measurement failed
                     (demo-artefact detector fired). The run skips all cases
                     and writes only the optional --json run record
    exit 2  REFUSED  a precondition of the apparatus is unmet, so nothing was
                     measured: wrong plugin version, unstated licence, no
                     plugin host, an unusable or write-protected run-record
                     path, or a rig that renders silence or sounds the
                     wrong pitch

REFUSED is first-class and distinct from FAIL on purpose (docs/failure-modes.md):
a wrong plugin version or an unlicensed bundle is a correct instrument in a
wrong state, and its output looks exactly like data. Every refusal names the
unmet precondition.

The three lessons this script asserts rather than assumes, each one a
precondition that was once silently wrong here:

1.  **Identity.** The bundle must be exactly Mini V4 4.0.4.6366. Its
    identity, including the executable hash, must match before and after
    the host opens it. Every case records that session's snapshot.
2.  **Licence.** There is no licence probe for any plugin in this repository,
    so the operator STATES how the licence was established and the statement
    is recorded in the environment tuple -- the same discipline
    `refprofile.environment_tuple` applies. An unlicensed Arturia plugin
    inserts artefacts, as the unlicensed Diva did for a whole session.
3.  **Pitch and level.** The calibration note must sound (not exact silence --
    the Model D lesson) and within 50 cents of the commanded pitch (Mini V3's
    Range default was an octave down; Model D's is too). Assert what defaults
    wrongly, every time.

Every render's record carries the #123 environment tuple -- host, host
version, plugin identity, block, sample rate, licence, preset -- plus the
top-level `identity` block (`name`, `version`, `bundle_id`), which is
what `reference_suites.require_suite` reads at the scoring boundary; the
`suite` stamp is a convenience for humans reading the file, not what the
gate checks.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import math
import os
import pathlib
import sys
import tempfile

# numpy, audio_measure, dsp and refprofile are render-only: they are imported
# inside the functions that use them so `--help` and `--list` (the fleet-worker
# dry run documented above) work on stdlib Python (#1292).

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "model"))
sys.path.insert(0, str(ROOT / "audition"))

import exit_contract                                                # noqa: E402
import reference_suites as rs                                       # noqa: E402

OK, FAIL, REFUSED = exit_contract.PASS, exit_contract.FAIL, exit_contract.REFUSED

SR = 48000
BLOCK = 16
#: The calibration note's velocity. A case's velocity is its own, declared in
#: suite.json and sent as declared (#2394); this is never a case default.
CAL_VELOCITY = 100

#: Mini V4's macOS bundle path, beside the V3 path the rig layer already uses.
VST3 = "/Library/Audio/Plug-Ins/VST3"
PATH_MINIV4 = f"{VST3}/Mini V4.vst3"

#: The calibration note and its tolerance. MIDI 60 -> 261.63 Hz. An octave
#: default is 1200 cents away; 50 cents is far inside any real tuning and
#: far outside every wrong-default seen here.
CAL_NOTE = 60
CAL_CENTS_LIMIT = 50.0

#: The demo-artefact detector's calibration-note window: the detector looks
#: for isolated broadband transients against a stationary background, the
#: shape both Arturia's and u-he's demo modes take (model/reference_integrity.py).
#: Long enough that the pitched path holds >= 1 s of analysis after its
#: 0.5 s attack skip.
CAL_RENDER_S = 2.5


class Refused(rs.Refused):
    """A stated precondition of the render apparatus is unmet."""


# ===========================================================================
# the rig: the smallest plugin host this suite needs, and no more
# ===========================================================================
class _Rig:
    """One dawdreamer engine holding one Mini V4.

    Deliberately smaller than `reference_rigs._Plugin`: a rig class there
    claims capabilities (waveforms, envelope timing, cutoff reading) and every
    capability entry in `refprofile.RIG_VERDICTS` is `None` until measured.
    This suite needs exactly three things -- load, hold a note, read the
    audio back -- and refuses everything it has not measured."""

    name = "miniv4"
    host = "dawdreamer"

    def __init__(self, path: str = PATH_MINIV4, block: int = BLOCK, engine=None,
                 *, preflight_identity: dict | None = None):
        if preflight_identity is None:
            preflight_identity = check_plugin_version(path)
        try:
            import dawdreamer  # noqa: F401
        except ImportError as exc:
            raise Refused(f"no dawdreamer on this machine ({exc}); "
                          f"Mini V4 renders need the plugin host installed")
        import dawdreamer as daw
        self.path = path
        self.block = block
        self.eng = engine if engine is not None else daw.RenderEngine(SR, block)
        try:
            self.p = self.eng.make_plugin_processor(self.name, path)
        except Exception as exc:
            raise Refused(f"the host could not load Mini V4 at {path}: {exc}")
        self.eng.load_graph([(self.p, [])])
        self._identity = check_plugin_version(path)
        if self._identity != preflight_identity:
            raise Refused(f"Mini V4 bundle identity at {path} changed while "
                          f"the host was opening the rig")

    def identity(self) -> dict:
        """The load-time snapshot. Each manifest gets its own copy."""
        return self._identity.copy()

    def set_parameter(self, idx: int, value: float) -> None:
        self.p.set_parameter(int(idx), float(value))

    def render_note(self, note: int, seconds: float, velocity: int,
                    note_at: float = 0.02):
        import reference_rigs as rr
        return rr.render_midi_note(self.p, self.eng, self.name, note, velocity,
                                   note_at, seconds, seconds)


# ===========================================================================
# preconditions, each asserted at the point of use
# ===========================================================================
def check_plugin_version(path: str = PATH_MINIV4) -> dict:
    """The bundle must exist, and claim exactly 4.0.4.6366. REFUSED otherwise."""
    import refprofile as rp
    ident = rp.plugin_identity(path)
    if not ident.get("present"):
        raise Refused(f"Mini V4 is not installed at {path} "
                      f"(it ships for macOS/Windows only; renders happen on "
                      f"an operator Mac, never on a fleet worker)")
    version = ident.get("bundle_version")
    if version != rs.V4_REQUIRED_VERSION:
        raise Refused(
            f"Mini V4 version found is {version!r}, but this suite baselines "
            f"exactly {rs.V4_REQUIRED_VERSION!r}. A plugin update is a change "
            f"of instrument: record the new identity in the suite registry "
            f"first, never render over it")
    if not ident.get("binary_sha256"):
        raise Refused(
            f"the Mini V4 bundle at {path} claims {version!r} but has no "
            f"readable binary under Contents/MacOS, so there is no "
            f"binary_sha256 to record. The version string is what the bundle "
            f"CLAIMS and the hash is what it IS; a bundle that cannot be "
            f"hashed cannot anchor the V4 baseline (the same case "
            f"refprofile.environment_tuple refuses)")
    return ident


def check_licence(licence_established: str | None) -> str:
    """The operator states HOW the licence position was established, and the
    statement is recorded verbatim. There is no licence probe here; an empty
    statement refuses, because an unlicensed plugin renders artefacts and
    calls them reference audio."""
    if not licence_established or not licence_established.strip():
        raise Refused(
            "no licence statement: pass --licence-established '<how it was "
            "established>'. There is no licence probe for any plugin in this "
            "repository, so the position must be stated and recorded, not "
            "assumed")
    return licence_established.strip()


def check_calibration(rig: _Rig) -> dict:
    """The rig sounds, and sounds the pitch that was commanded.

    Renders one calibration note and asserts BOTH halves of the assertion:
    not exact silence (a host that returns no signal answers no question --
    the Model D lesson) and within CAL_CENTS_LIMIT of the commanded pitch
    (Mini V3's Range default was an octave down; the check that exists
    because a defaulted knob once passed silently)."""
    import numpy as np
    import audio_measure as am
    import dsp
    y = rig.render_note(CAL_NOTE, CAL_RENDER_S, CAL_VELOCITY)
    peak = float(np.max(np.abs(y))) if len(y) else 0.0
    if peak == 0.0:
        raise Refused(
            "the rig rendered exact silence -- peak 0.0 over the whole "
            "calibration note. An apparatus that returns no signal answers "
            "no question (the Model D lesson); fix the rig before rendering")
    probe = am.dominant_frequency(y[int(0.1 * SR):], 100.0, 600.0, SR)
    if not probe.ok:
        raise Refused(f"calibration pitch unreadable: {probe.reason}")
    expected = dsp.note_hz(CAL_NOTE)
    cents = 1200.0 * math.log2(float(probe.value) / expected)
    if abs(cents) > CAL_CENTS_LIMIT:
        raise Refused(
            f"calibration note sounds {cents:+.0f} cents from the commanded "
            f"MIDI {CAL_NOTE} ({float(probe.value):.2f} Hz vs {expected:.2f} Hz). "
            f"A defaulted octave is 1200 cents away; this is the assert-what-"
            f"defaults-wrongly precondition")
    demo = _demo_artefact_scan(y, float(probe.value))
    return {"peak": peak, "measured_hz": float(probe.value), "cents_error": cents,
            "demo_artefact_scan": demo}


def _demo_artefact_scan(y, f0_hz: float) -> dict:
    """Sparse impulsive transients against a stationary background -- the
    shape both Arturia's and u-he's demo modes take. The pitched path is the
    one already ground-truthed in model/reference_integrity.py (#225): a saw
    puts one broadband burst per period, so the block is whole periods of the
    measured f0 and a clean note reports ~no events. A clean scan is NOT
    proof of licence (stated limitation); it is one detector, and a fired
    scan FAILs (exit 1) rather than refusing, because the render did happen
    and was measured."""
    import audio_measure as am
    from reference_integrity import transient_report
    try:
        return transient_report(y, SR, f0_hz=f0_hz)
    except am.InsufficientEvidence as exc:
        raise Refused(
            f"the demo-artefact detector cannot run on this calibration "
            f"note: {exc}. Lengthen the note rather than trust a scan that "
            f"did not happen")


# ===========================================================================
# the render itself
# ===========================================================================
def host_version() -> str:
    try:
        return importlib.metadata.version("dawdreamer")
    except importlib.metadata.PackageNotFoundError:
        return "unstated"


def _case_paths(out_dir: pathlib.Path, case_id: str) -> tuple[pathlib.Path, pathlib.Path]:
    return (out_dir / f"{case_id}-miniv4-raw.wav",
            out_dir / f"{case_id}-miniv4-manifest.json")


def _case_velocity(case: dict) -> int:
    """The case's declared note-on velocity: a JSON integer in 1-127, and
    REFUSED as anything else. `bool` is refused first because it IS an `int`
    in Python, so JSON `true` would otherwise sound at velocity 1; 0 is a
    MIDI note-off, not a note-on; a float, a string or null is not a
    velocity. The suite loader checks that the key is present, never what it
    holds, so this is the last check before the value reaches the plugin."""
    v = case["velocity"]
    if isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= 127:
        raise Refused(
            f"{case['case_id']} declares velocity {v!r}, which is not a MIDI "
            f"note-on velocity (a JSON integer 1-127; 0 is note-off). No note "
            f"was sent to the plugin and no case file was written")
    return v


def render_case(case: dict, rig: _Rig, licence: str, out_dir: pathlib.Path) -> dict:
    """Render one case from the suite definition and write its record.

    The record carries the top-level `identity` block -- the block
    `reference_suites.require_suite` reads at the scoring boundary -- and
    the #123 environment tuple, built by the ONE recorder,
    `refprofile.environment_tuple`, from this rig's own host, block and
    loaded bundle. Both are checked before anything renders, so the
    writer and the reader cannot drift apart and a record whose plugin
    has no binary hash, or whose block nobody pinned, refuses here having
    measured nothing. The `suite` stamp is for humans, not for the gate.
    Raw float32 WAV, no normalisation, complete release inside the stated
    phrase length.

    The note sent is the case's own: its declared note and note-on velocity,
    the value `--list` prints and `case_spec` records, so a manifest never
    names a velocity the plugin did not receive (#2394). A malformed velocity
    refuses here, like a sealed holdout, before anything is dispatched."""
    plugin = rig.identity()
    identity = {
        "name": rs.V4_PLUGIN_NAME,
        "version": plugin.get("bundle_version"),
        "bundle_id": plugin.get("bundle_id"),
    }
    try:
        rs.require_suite({"identity": identity}, rs.SUITE_V4)
    except rs.Refused as exc:
        raise Refused(f"this render's identity is not classifiable as "
                      f"{rs.SUITE_V4}: {exc}") from exc
    import refprofile as rp
    try:
        env = rp.environment_tuple(
            host=rig.host, host_version=host_version(), plugin=plugin,
            block=rig.block, sr=SR,
            licence={"stated_by_operator": licence},
            preset="suite default patch (per-case patch fields in suite.json); "
                   "no vendor preset loaded",
            automates=False)
    except rp.Refused as exc:
        # rp.Refused and this module's Refused are siblings under
        # refusal.Refused, so the CLI boundary would not catch it unraised.
        raise Refused(f"the environment record for {case['case_id']}: "
                      f"{exc}") from exc
    phrase_s = float(case["phrase_s"])
    note = case["base_midi_note"]
    if note is None:
        raise Refused(
            f"{case['case_id']} is a sealed holdout: its note set is fixed "
            f"and recorded at the attended session before any tuning read "
            f"({case.get('sealing', 'no sealing statement')})")
    velocity = _case_velocity(case)
    y = rig.render_note(int(note), phrase_s, velocity)
    out_dir.mkdir(parents=True, exist_ok=True)
    wav_path, rec_path = _case_paths(out_dir, case["case_id"])
    _write_float32_wav(wav_path, y)
    record = {
        "schema": 1,
        "case_id": case["case_id"],
        "suite": rs.SUITE_V4,
        "identity": identity,
        "suite_manifest": "docs/scorecard/miniv4-suite/suite.json",
        "plugin_required_version": rs.V4_REQUIRED_VERSION,
        "environment": env,
        "audio": {
            "file": wav_path.name,
            "sample_rate_hz": SR,
            "channels": 1,
            "format": "IEEE float32 WAV",
            "samples": int(len(y)),
            "sha256": _sha256(wav_path),
        },
        "case_spec": {k: case[k] for k in
                      ("subject", "split", "batch", "base_midi_note",
                       "patch", "phrase_s", "velocity")},
    }
    rec_path.write_text(json.dumps(record, indent=1) + "\n")
    return record


def _write_float32_wav(path: pathlib.Path, y) -> None:
    import numpy as np
    from scipy.io import wavfile
    wavfile.write(path, SR, y.astype(np.float32))


def _sha256(path: pathlib.Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ===========================================================================
# CLI
# ===========================================================================
def _list_cases(suite: dict) -> int:
    print(f"suite {suite['suite_id']}  plugin {suite['plugin']['name']} "
          f"{suite['plugin']['required_version']}  state: {suite['state']}")
    print(f"render: {suite['render']['sample_rate_hz']} Hz, "
          f"{suite['render']['bit_depth']}, velocity {suite['render']['velocity']}")
    for c in suite["cases"]:
        note = c["base_midi_note"] if c["base_midi_note"] is not None else "SEALED"
        ref = c["reference_before_v4"] or "none"
        print(f"  {c['case_id']:4s} {c['split']:12s} note {str(note):6s} "
              f"len {c['phrase_s']:4.1f}s vel {c['velocity']} | {c['subject']}"
              f" | pre-V4 reference: {ref}")
    waiting = [c["case_id"] for c in suite["cases"]
               if c["render_state"] == "awaiting-render"]
    print(f"{len(waiting)} of {len(suite['cases'])} cases awaiting a render: "
          f"{' '.join(waiting)}")
    return OK


def _check_run_record(path: pathlib.Path, out_dir: pathlib.Path,
                      suite: dict) -> tuple[pathlib.Path, str | None]:
    """The resolved --json destination and why it cannot take the run record,
    judged before the rig opens. The writer publishes to that same path."""
    try:
        destination = path.resolve(strict=True)
        exists = True
    except FileNotFoundError:
        destination = path.resolve()
        exists = False
    if exists and not destination.is_file():
        return destination, "is not a regular file"
    # casefold: reserve these paths on case-insensitive volumes as well.
    out = out_dir.resolve()
    if str(destination).casefold() in {str(d).casefold() for d in (out, *out.parents)}:
        return destination, "takes a path reserved for the --out directory"
    names = {p.name.casefold() for p in (path, destination, *destination.parents)}
    for case in suite["cases"]:
        for artifact in _case_paths(out_dir, case["case_id"]):
            # --json can name an earlier render even after --out changes.
            if (artifact.name.casefold() in names or destination == artifact.resolve()
                    or (exists and artifact.exists() and destination.samefile(artifact))):
                return destination, f"conflicts with the case file {artifact.name}"
    return destination, _write_problem(destination, exists)


def _write_problem(destination: pathlib.Path, exists: bool) -> str | None:
    """Why the writer could not, or should not, write this destination."""
    if not exists:
        # Try creating something in the nearest directory that does exist.
        with tempfile.TemporaryDirectory(
                dir=next(d for d in destination.parents if d.exists())):
            pass
        return None
    old = destination.stat()
    # The write goes into the file itself, so every other name would change too.
    if old.st_nlink > 1:
        return "has other hard links, which writing it would also change"
    # Mode bits as well as access(): root may write a protected file.
    if not old.st_mode & 0o222 or not os.access(destination, os.W_OK):
        return "is write-protected"
    with open(destination, "r+"):  # changes nothing; raises if unwritable
        pass
    return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--list", action="store_true",
                    help="dry run: list every case and its settings; no plugin needed")
    ap.add_argument("--render", metavar="CASE", action="append", default=[],
                    help="render one case id from the suite (repeatable)")
    ap.add_argument("--out", default="docs/scorecard/miniv4-suite/renders",
                    metavar="PATH", help="output directory for render records")
    ap.add_argument("--licence-established", default=None, metavar="STATEMENT",
                    help="HOW the licence position was established, recorded verbatim")
    ap.add_argument("--json", default=None, metavar="PATH",
                    help="write the run record here (e.g. run.json inside --out); "
                         "case WAV and manifest filenames are reserved")
    args = ap.parse_args(argv)

    try:
        suite = rs.load_v4_suite()
    except rs.Refused as why:
        print(f"REFUSED  {why}")
        return REFUSED

    if args.list and not args.render:
        return _list_cases(suite)

    out_dir = ROOT / args.out
    record_path = None
    if args.json:
        try:
            record_path, problem = _check_run_record(pathlib.Path(args.json), out_dir, suite)
        except (OSError, RuntimeError) as why:  # pathlib < 3.13 uses RuntimeError for symlink loops
            print(f"REFUSED  cannot use --json {args.json}: {why}")
            return REFUSED
        if problem:
            print(f"REFUSED  --json {args.json} {problem}; "
                  "choose a separate run record such as run.json")
            return REFUSED

    run: dict = {"suite": rs.SUITE_V4, "requested": list(args.render),
                 "outcomes": {}, "records": {}}
    try:
        ident = check_plugin_version(PATH_MINIV4)
        licence = check_licence(args.licence_established)
        rig = _Rig(PATH_MINIV4, preflight_identity=ident)
        cal = check_calibration(rig)
        run["calibration"] = cal
    except Refused as why:
        print(f"REFUSED  {why}")
        run["outcome"] = "REFUSED"
        run["refusal"] = str(why)
        _write_run_record(run, record_path)
        return REFUSED

    n_events = int(cal["demo_artefact_scan"].get("n_events", 0))
    if n_events > 0:
        why = (f"the calibration note carries {n_events} impulsive transient "
               f"event(s) -- the demo-artefact detector fired. No case was "
               f"rendered and no case WAV or manifest was written. A licensed "
               f"plugin should come back clean; investigate before retrying")
        print(f"FAIL     {why}")
        run["outcome"] = "FAIL"
        run["failure"] = why
        _write_run_record(run, record_path)
        return FAIL

    code = OK
    for cid in args.render:
        case = next((c for c in suite["cases"] if c["case_id"] == cid), None)
        if case is None:
            print(f"REFUSED  {cid} is not a case in the suite manifest")
            run["outcomes"][cid] = "REFUSED"
            code = REFUSED
            continue
        try:
            rec = render_case(case, rig, licence, out_dir)
            run["records"][cid] = rec
            run["outcomes"][cid] = "PASS"
            print(f"PASS     {cid} rendered -> {out_dir / rec['audio']['file']}")
        except Refused as why:
            print(f"REFUSED  {cid}: {why}")
            run["outcomes"][cid] = "REFUSED"
            code = max(code, REFUSED)
            continue

    if code == OK:
        run["outcome"] = "PASS"
    _write_run_record(run, record_path)
    return code


def _write_run_record(run: dict, path: pathlib.Path | None) -> None:
    """Write to the destination `_check_run_record` resolved and accepted."""
    if path is None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    # In place, so an existing record keeps its owner, mode and ACL (it holds
    # the licence statement). "r+" omits O_CREAT, which Linux can refuse on
    # another user's file in a sticky directory.
    with open(path, "r+" if path.exists() else "w") as record:
        record.write(json.dumps(run, indent=1) + "\n")
        record.truncate()


if __name__ == "__main__":
    sys.exit(main())
