#!/usr/bin/env python3
"""Known-answer exit-status controls for issue #2333: a `uart_host.py --preset`
the host cannot build must reach the CLI as REFUSED (exit 2), never as an
uncaught exit-1 traceback.

THE DEFECT, AS MEASURED ON main @ 6d2d9956 (2026-11-29, red-first run of every
control in this file, before the fix): `fpga/uart_host.py main` assembles the
command list from three reads of the named preset -- `voice_image_writes`
(line 1958), `voice_mixer_writes` (1961) and `preset_regs` for the note-on
(1968) -- and a fourth inside `qualify` (1998), all ABOVE the `try` whose
`except Refused` / `except ValueError` handlers render `uart_host: REFUSED`,
exit 2. Each read resolves the name through `selected_preset.definition`,
which raises a plain `ValueError("unknown selected preset: ...")` for a name
outside `NAMES`, so `run --preset bogus --note 72 --fixture none --dry-run`
left the process at exit 1 with a traceback: REFUSED rendered as FAIL, the
inversion tools/exit_contract.py exists to prevent (#804), the class of
#1614 and of #2321 (the same raiser at `fpga/midi_session.py`). `--preset`
has no `choices=`, and `--dry-run` opens no port, so the defect needs no
pyserial stand-in to reach.

THE KNOWN ANSWERS, independent of anything this repository models: an exit
status is 0, 1 or 2, and the exit contract says which a refusal is. Every
input below was run by hand against the pre-fix tree first. The REASON each
refusing input must be reported with is read from the raising function
itself: the test calls `selected_preset.definition` in-process on the same
name and the same manifest file and requires the entry point's line to carry
exactly that text, so a paraphrase cannot pass.

WHAT THE ENTRY POINT OWES, and what these controls assert:

  unknown name      `load`, `note-on`, `run` and the flag-before-subcommand
                    form each exit REFUSED (2) with
                    `uart_host: REFUSED -- unknown selected preset: <name>`
                    on stderr, once, no traceback, no schedule printed; the
                    refusal also comes before any port is opened (a
                    `bridge_factory` spy is never called), with or without
                    `--engineering`
  manifest          a missing manifest (FileNotFoundError) and a corrupt one
                    (json.JSONDecodeError) at the preset read exit 2 REFUSED
                    with the raiser's own text, as `fpga/play_song.py` already
                    renders the same read
  ordering          `--preset <unknown> --fixture m5a` still refuses on the
                    fixture conflict, which is decided first
  unrelated errors  a manifest without its `audio` key (KeyError) and a plain
                    RuntimeError injected at the same read STILL exit 1 as
                    execution errors: the handler names (ValueError, OSError)
                    and catches neither Exception nor Refused's base, which
                    would relabel an execution error as a refusal
                    (tools/refusal.py's "inverse defect"). Those two are also
                    the inputs that defeat a handler written against
                    Exception or with KeyError added (verification rule 8)
  later reads       a plain ValueError raised at the schedule read still goes
                    through the handler that was already there (exit 2)
  positive control  `--preset m5a-saw` still builds the same writes: the
                    captured plan's live writes equal the image, mixer and
                    note-on writes the preset's registers produce, in order,
                    and its one scheduled event is the gate-off; exit 0
                    FEASIBLE. Pre- and post-fix the dry-run's stdout, .cmds
                    and .plan.json were byte-identical (recorded in the PR)
  injected bug      the conversion removed from `main` (the except clause
                    swapped for one that cannot match) lets the preset read
                    escape again, and the refusal check this file uses goes
                    red on exactly that escape (verification rule 5)

HOW THE ENTRY POINT IS DRIVEN: the real file, as `__main__`, in a child
interpreter (the pattern tools/test_midi_session_kit_refusal.py uses), after
ONE seam -- `mono_m5a_score.MANIFEST` is pointed at the fixture file, which
is the only path `selected_preset.definition` reads. Run as `__main__`,
uart_host.py is re-executed as a second module object, so a seam on
`uart_host` itself would never reach the code that runs; this one is on a
third module, which `selected_preset` imports by name from `sys.modules`.
That the seam reached the running code is asserted per control by the
reason text: the real manifest parses and has its `audio` key, so a
JSONDecodeError or a `KeyError: 'audio'` can only have come from the fixture,
and a missing file's reason carries the fixture's own path. A control with
no seam at all is compared against a plain `python fpga/uart_host.py` run
and must be identical, so the harness is shown to be transparent before any
result through it is read.

WHAT THE CONTROLS SEE (a mutation matrix, run 2026-11-29 against the fix as
committed beside this file; verification rule 4 -- what a control is BLIND to
is listed, not only what it caught). Each mutant is one edit to the new
handler in `main`, applied to the real file; this file ran against it; the
file was restored and checked by digest. The pre-fix file (6d2d9956) is the
first row: the red-first record of this file exactly as committed -- 9 red,
7 green, every red at the intended assertion (the child at exit 1 with
`ValueError: unknown selected preset: bogus`, with `FileNotFoundError` naming
the fixture's own path, or with `json.decoder.JSONDecodeError`; the
port-ordering control at `escaped the handler: ValueError: ...`).

  mutant                             RED
  pre-fix file (6d2d9956)            unknown x5, manifest[missing], manifest[corrupt],
                                      before-port, injected-bug
  `except Refused` alone             the same nine (the handler main already had)
  `return 1`                         the same nine
  reason paraphrased                 the same nine
  `except (ZeroDivisionError,)`      the same nine
  `except OSError` alone             unknown x5, manifest[corrupt], before-port, injected-bug
  `except ValueError` alone          manifest[missing], injected-bug
  `except Exception`                 exec-error x2, injected-bug
  `+ KeyError`                       exec-error[manifest_without_audio], injected-bug
  guard moved ahead of the conflict  conflict-first, and nothing else
  note-on given no regs               positive, and nothing else

  BLIND by construction: `later-handler` to every row (its defect is an edit
  to the OTHER handler, which no row makes); `transparent` and `classes` to
  every row (they pin the harness and the Python class facts).
  `manifest[missing]` is BLIND to `except Exception`, `+ KeyError` and
  `except OSError` alone -- correctly: FileNotFoundError is an OSError, so
  the refusal still happens; `manifest[corrupt]` is what tells `except
  OSError` alone from `except ValueError` alone. `injected-bug` is red in
  every row that edits the except clause's text, which the control locates
  by `src.count(...) == 1`: there it is red at its own precondition, BEFORE
  its escape check runs -- rule 5's condition 2, not a control that fired.
  Its escape check executes in the clean run (green: the in-process mutant
  escaped, the unmutated main did not) and in the last two rows.

THE SAME SHAPE, re-measured on origin/main @ ee70addf (2026-11-29; the
issue's table was as of 04250707) -- every caller of
`selected_preset.definition` / `uart_host.preset_regs` that a CLI's
`--preset` can reach:

  fpga/midi_session.py MidiSession.__init__   yes -- #2321, still open: its
      CLI's handler catches (uh.Refused, dx.KitRefused), not ValueError
  fpga/uart_host.py run / load / note-on      this file; fixed here
  fpga/play_song.py --preset                  no `choices=`; `except (ValueError,
      OSError)` -> `play_song: REFUSED -- unknown selected preset: bogus`,
      exit 2 (re-run)
  fpga/play.py --preset                       `choices=selected_preset.NAMES`:
      argparse usage error, exit 2 (re-run)
  fpga/release/release_manifest.py, tools/verify_voice_scoped.py,
      tools/measure_m5_saw_drive.py r1_binding    fixed names; no `--preset`
  verify_live_midi.py, measure_mac_midi_latency.py, r1_candidate.py
                                              no `preset=` passed
  fpga/test_selected_preset.py, tools/test_refusal_candidate_traces_noexcept.py
                                              tests
  No other instance.

WRONG-THEN-RIGHT (3, all in the apparatus, each caught by a control rather
than by inspection). (1) The first red run was red for the wrong reason: the
child ran the file through `runpy.run_path`, which does not put the script's
directory on sys.path[0] as `python fpga/uart_host.py` does, so every child
died at `import spi_host` with ModuleNotFoundError -- exit 1, the defect's
own code, from the harness. The transparency control caught it. (2) The
positive control's oracle first compared the plan's rows in SEND order with
the writes in APPLY order; the planner preloads the scheduled gate-off
first. Caught by running the positive control against the pre-fix tree,
where it has to be green. (3) The corrupt-manifest control matched the
raiser's class by `type(e).__name__` against a dotted name; `__name__` is
`JSONDecodeError`. Caught by the matrix's clean baseline row, red in that
column before the matrix was read.
"""
from __future__ import annotations

import contextlib
import inspect
import io
import json
import pathlib
import subprocess
import sys
import traceback

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
for _p in ("tools", "fpga", "fpga/release", "model"):
    if str(ROOT / _p) not in sys.path:
        sys.path.insert(0, str(ROOT / _p))

import exit_contract                                      # noqa: E402
import mono_m5a_score as score                            # noqa: E402
import selected_preset as sp                              # noqa: E402
import uart_host as uh                                    # noqa: E402

UART_HOST = ROOT / "fpga/uart_host.py"
BOGUS = "bogus"
VALID = "m5a-saw"
NOTE_ONLY = ("--note", "72", "--fixture", "none")
BOGUS_RUN = ["run", "--preset", BOGUS, *NOTE_ONLY, "--dry-run"]
VALID_RUN = ["run", "--preset", VALID, *NOTE_ONLY, "--dry-run"]

_CHILD = """\
import runpy, sys
from pathlib import Path
script, manifest, inject, *args = sys.argv[1:]
here = Path(script).resolve()
sys.path.insert(0, str(here.parent))
if manifest != "-" or inject != "none":
    sys.path.insert(0, str(here.parents[1] / "tools"))
    import mono_m5a_score
    if manifest != "-":
        mono_m5a_score.MANIFEST = Path(manifest)
    if inject == "definition-runtime-error":
        import selected_preset
        def _raise(name):
            raise RuntimeError("injected at the preset read: an execution error, not a refusal")
        selected_preset.definition = _raise
sys.argv = [script, *args]
runpy.run_path(script, run_name="__main__")
"""


def _missing(tmp_path: pathlib.Path) -> pathlib.Path:
    return tmp_path / "no-such-manifest.json"


def _corrupt(tmp_path: pathlib.Path) -> pathlib.Path:
    p = tmp_path / "manifest.json"
    p.write_text("{")
    return p


def _without_audio(tmp_path: pathlib.Path) -> pathlib.Path:
    rec = json.loads(score.MANIFEST.read_text())
    del rec["audio"]
    p = tmp_path / "manifest.json"
    p.write_text(json.dumps(rec))
    return p


def _run(*args, manifest=None, inject="none"):
    """The CLI as a shell runs it: the real file as `__main__` in a child
    interpreter, after the one seam and (for the controls) one named
    injection; `manifest=None` applies no seam at all."""
    return subprocess.run(
        [sys.executable, "-c", _CHILD, str(UART_HOST), str(manifest or "-"), inject, *args],
        capture_output=True, text=True, timeout=300, cwd=str(ROOT))


def _assert_refused(p, reason: str) -> None:
    """Exit 2; the raiser's own reason on stderr, once; no traceback, no schedule."""
    assert p.returncode == exit_contract.REFUSED, (p.returncode, p.stdout[-600:], p.stderr[-600:])
    line = f"uart_host: REFUSED -- {reason}"
    assert line in p.stderr, (line, p.stderr[-600:])
    assert p.stderr.count("REFUSED") == 1, p.stderr[-600:]
    assert "REFUSED" not in p.stdout, p.stdout[-600:]
    assert "Traceback" not in p.stderr and "Traceback" not in p.stdout, p.stderr[-600:]
    assert "preflight:" not in p.stdout, "a refused run must not print a schedule"


def _assert_execution_error(p, exc: str) -> None:
    assert p.returncode == exit_contract.FAIL, (p.returncode, p.stdout[-600:], p.stderr[-600:])
    assert "Traceback (most recent call last):" in p.stderr and exc in p.stderr, p.stderr[-600:]
    assert "REFUSED" not in p.stdout and "REFUSED" not in p.stderr, \
        "an execution error must not be relabelled a refusal"


def _raiser_reason(monkeypatch, preset: str, manifest=None,
                   exc=(ValueError, OSError)) -> tuple:
    """`selected_preset.definition`'s own class and reason for the name and
    the file, as `(type(e), str(e))`."""
    if manifest is not None:
        monkeypatch.setattr(score, "MANIFEST", manifest)
    with pytest.raises(exc) as e:
        sp.definition(preset)
    return type(e.value), str(e.value)


def _main_quietly(main, argv, **kw):
    """main() in-process, through its own documented seam `bridge_factory`,
    with both streams captured."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = main(argv, **kw)
    return rc, err.getvalue()


def _check_refused(main, argv, reason: str, **kw) -> None:
    """The refusal check the controls below use; the injected-bug control
    turns THIS red, not merely observes an exception."""
    try:
        rc, err = _main_quietly(main, argv, **kw)
    except Exception as exc:
        raise AssertionError(f"the preset read escaped the handler: "
                             f"{type(exc).__name__}: {exc}") from exc
    assert rc == exit_contract.REFUSED, (rc, err[-600:])
    assert f"uart_host: REFUSED -- {reason}" in err and err.count("REFUSED") == 1, err[-600:]
    assert "Traceback" not in err


def test_preset_read_errors_are_valueerror_or_oserror_and_never_refused():
    """Why the `except Refused` already in main could not have been enough,
    and why the handler names a class pair rather than a base."""
    assert not issubclass(ValueError, uh.Refused)
    assert not issubclass(OSError, uh.Refused)
    assert issubclass(json.JSONDecodeError, ValueError)
    assert issubclass(FileNotFoundError, OSError)
    assert not issubclass(KeyError, (ValueError, OSError))
    assert not issubclass(RuntimeError, (ValueError, OSError))


def test_child_without_a_seam_is_the_cli_unchanged():
    """The harness is transparent: with no seam and no injection the child
    runs the real file exactly as `python fpga/uart_host.py` does."""
    child = _run(*VALID_RUN)
    plain = subprocess.run([sys.executable, str(UART_HOST), *VALID_RUN],
                           capture_output=True, text=True, timeout=300, cwd=str(ROOT))
    assert plain.returncode == exit_contract.PASS, plain.stderr[-600:]
    assert (child.returncode, child.stdout, child.stderr) == \
        (plain.returncode, plain.stdout, plain.stderr), (child.stdout[-300:], child.stderr[-300:])


@pytest.mark.parametrize("argv", [
    BOGUS_RUN,
    ["load", "--preset", BOGUS, "--dry-run"],
    ["note-on", "--preset", BOGUS, "--note", "72", "--dry-run"],
    ["--preset", BOGUS, "run", *NOTE_ONLY, "--dry-run"],
    BOGUS_RUN + ["--engineering"],
])
def test_cli_unknown_preset_exits_refused_2(argv, monkeypatch):
    """Every subcommand that reads the preset refuses the unknown name with
    the raiser's own text, in the flag-after and flag-before forms, with the
    release-domain validator on and off."""
    assert _raiser_reason(monkeypatch, BOGUS) == (ValueError, f"unknown selected preset: {BOGUS}")
    _assert_refused(_run(*argv), f"unknown selected preset: {BOGUS}")


@pytest.mark.parametrize("make,klass", [(_missing, FileNotFoundError),
                                        (_corrupt, json.JSONDecodeError)],
                         ids=["missing", "corrupt"])
def test_cli_missing_or_corrupt_manifest_exits_refused_2(make, klass, tmp_path, monkeypatch):
    """The name is valid but its definition cannot be built: the manifest is
    missing or is not JSON. The raiser's class is read in-process on the
    fixture, so the control names which of the two the handler must catch."""
    manifest = make(tmp_path)
    raised, reason = _raiser_reason(monkeypatch, VALID, manifest)
    assert raised is klass, (raised, reason)
    p = _run(*(["run", "--preset", VALID, *NOTE_ONLY, "--dry-run"]), manifest=manifest)
    _assert_refused(p, reason)
    if make is _missing:
        assert str(manifest) in reason, \
            "the reason must name the fixture: the seam reached the read"


def test_cli_fixture_conflict_refusal_still_comes_first():
    """`--preset <unknown> --fixture m5a`: the fixture conflict is decided
    before any preset read, and its refusal must still be the one printed."""
    p = _run("run", "--preset", BOGUS, "--note", "72", "--fixture", "m5a", "--dry-run")
    _assert_refused(p, f"--preset {BOGUS} with --fixture m5a: the fixture loads its own patch "
                       "over the preset")


@pytest.mark.parametrize("make,inject,exc", [
    (_without_audio, "none", "KeyError: 'audio'"),
    (None, "definition-runtime-error",
     "RuntimeError: injected at the preset read: an execution error, not a refusal"),
], ids=["manifest_without_audio", "runtime_error_at_the_preset_read"])
def test_cli_execution_errors_at_the_same_preset_read_still_exit_1(make, inject, exc, tmp_path):
    """Verification rule 8's defeating inputs: the handler is a class pair,
    not Exception, so an internal fault at the same read is not relabelled."""
    manifest = make(tmp_path) if make else None
    p = _run(*(["run", "--preset", VALID, *NOTE_ONLY, "--dry-run"]),
             manifest=manifest, inject=inject)
    _assert_execution_error(p, exc)


def test_refusal_precedes_any_port_open():
    """The non-dry-run edge: with a --port given, nothing is opened before
    the preset is known to build."""
    opened = []

    def spy(port, baud):
        opened.append((port, baud))
        raise AssertionError("the port was opened")

    argv = ["run", "--preset", BOGUS, *NOTE_ONLY, "--port", "no-such-port"]
    _check_refused(uh.main, argv, f"unknown selected preset: {BOGUS}", bridge_factory=spy)
    assert opened == []


def test_a_value_error_at_a_later_read_still_takes_the_existing_handler(monkeypatch):
    """The handler that was already in main (the dry-run schedule read) is
    unchanged: a plain ValueError raised there is still REFUSED, exit 2."""
    def _boom(commands, **_kw):
        raise ValueError("injected at the schedule read")
    monkeypatch.setattr(uh, "plan_show", _boom)
    _check_refused(uh.main, VALID_RUN, "injected at the schedule read")


def test_cli_valid_preset_still_builds_the_same_writes(tmp_path):
    """The positive control. Send order is the planner's (the scheduled
    gate-off is preloaded first), so the live stream is compared in order
    and the scheduled events as what they are. The last four asserts are
    what keeps the oracle from being blind to a read that fell back to the
    default patch (verification rule 4)."""
    prefix = tmp_path / "m5a"
    p = _run(*VALID_RUN, "--capture", str(prefix))
    assert p.returncode == exit_contract.PASS, (p.returncode, p.stdout[-600:], p.stderr[-600:])
    assert "REFUSED" not in p.stderr + p.stdout and "Traceback" not in p.stderr, p.stderr[-600:]
    assert "preflight: FEASIBLE" in p.stdout, p.stdout[-600:]
    plan = json.loads(prefix.with_suffix(".plan.json").read_text())
    assert {r["kind"] for r in plan["rows"]} == {"write", "event"}

    def decoded(kind):
        return [(r["expect"]["flag"], r["expect"]["sec"], r["expect"]["addr"], r["expect"]["data"])
                for r in plan["rows"] if r["kind"] == kind]

    regs = uh.preset_regs(VALID)
    assert decoded("write") == [tuple(w) for w in uh.voice_image_writes(VALID)] \
        + [tuple(w) for w in uh.voice_mixer_writes(VALID)] \
        + [tuple(w) for w in uh.note_writes(72, True, preset_regs=regs)]
    assert decoded("event") == [tuple(w) for w in uh.note_writes(72, False)]
    assert regs != uh.preset_regs(None)
    assert uh.voice_image_writes(VALID) != uh.voice_image_writes(None)
    assert uh.voice_mixer_writes(VALID) != uh.voice_mixer_writes(None)
    assert uh.note_writes(72, True, preset_regs=regs) != uh.note_writes(72, True)


def test_injected_bug_removing_the_conversion_turns_the_refusal_check_red():
    """Verification rule 5: the defect as it shipped, reinstated in-process.
    `main`'s source is recompiled with the guard's except clause swapped for
    one that cannot match, and the refusal check the controls use must go
    red on exactly the escape. Three conditions, all asserted: the unmutated
    main passes the same check (the red is the mutant's, not the check's);
    the mutant is a different function built from the tagged source; and the
    assertion that fails is the escape, raised from selected_preset.py
    through the mutant's own frame."""
    src = inspect.getsource(uh.main)
    needle = "except (ValueError, OSError) as exc:"
    assert src.count(needle) == 1, "the guard's except clause is in main(), once"
    tag = "<uart_host.main: conversion removed>"
    ns = dict(vars(uh))
    exec(compile(src.replace(needle, "except (ZeroDivisionError,) as exc:"), tag, "exec"), ns)
    mutant = ns["main"]
    assert mutant is not uh.main and mutant.__code__.co_filename == tag
    reason = f"unknown selected preset: {BOGUS}"
    escaped = r"escaped the handler: ValueError: unknown selected preset: bogus"
    with pytest.raises(AssertionError, match=escaped) as e:
        _check_refused(mutant, BOGUS_RUN, reason)
    files = [f.filename for f in traceback.extract_tb(e.value.__cause__.__traceback__)]
    assert tag in files and any(f.endswith("selected_preset.py") for f in files), files
    _check_refused(uh.main, BOGUS_RUN, reason)
