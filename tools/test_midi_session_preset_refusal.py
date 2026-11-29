#!/usr/bin/env python3
"""Known-answer exit-status controls: an unknown `--preset` name, and a missing,
corrupt or drifted preset manifest, must leave fpga/midi_session.py as REFUSED
(exit 2), never as an uncaught exit-1 traceback (#2321).

THE DEFECT, AS MEASURED ON origin/main @ 04250707 (2026-11-29, red-first run of
this file before the fix): `MidiSession.__init__` resolves `--preset` through
`selected_preset.definition(preset)` (fpga/midi_session.py:339), which states
its refusals as a plain ValueError -- `unknown selected preset: ...`
(fpga/selected_preset.py:21), the reference-audio digest mismatch (:25) -- or
as whatever the manifest read raises (json.JSONDecodeError, FileNotFoundError).
None is a uart_host.Refused, and main()'s only handler around the construction
is `except (uh.Refused, dx.KitRefused)` (:1171), so `--preset bogus` left the
process at exit 1 with `ValueError: unknown selected preset: bogus` on the last
traceback line -- REFUSED rendered as FAIL, the inversion tools/exit_contract.py
exists to prevent (#804), and the class of #1614 and #2309.

WHAT LANDED RED, on that tree with this file copied in and nothing else: 9
failed, 9 passed. Each red was read by its own reason: exit 1 where 2 is owed,
with the raiser on the last traceback line -- `ValueError: unknown selected
preset: bogus` (unknown name), FileNotFoundError (a missing manifest; a manifest
whose audio file is absent), `json.decoder.JSONDecodeError: Expecting value:
line 1 column 1 (char 0)` (corrupt), `ValueError: selected preset reference
audio differs from frozen manifest` (drifted); the in-process control, because
the constructor raised the ValueError itself; the rule-5 control twice, because
it refuses to build when there is no conversion to remove; and the rule-8
marker as XPASS(strict), because with no handler yet a bug-class ValueError
already exited 1. The 9 green are the pins that must be green on both sides:
the premise, the injections compiling, the three unrelated-error rows (on the
unfixed tree everything exits 1), and the positive controls. On the fixed tree:
16 passed, 1 xfailed (the marker), and the two real-simulator controls NO
VERDICT on this host (below).

THE KNOWN ANSWERS, independent of anything this repository models: an exit
status is 0, 1 or 2, and the exit contract says which a refusal is. The REASON
each input must be reported with is read from the raiser itself: the test calls
`selected_preset.definition('m5a-saw')` in-process on the same fixture, asserts
the exception's class is the one the fixture says it moved (so a fixture that
moved nothing cannot pass as one that did), and requires the entry point's line
to carry its text verbatim -- a paraphrase cannot pass.

WHAT THE HANDLER MUST NOT DO (verification rule 8): a handler written against
`Exception` would relabel an execution error as a refusal -- tools/refusal.py's
"inverse defect". The inputs that defeat it, each STILL exit 1 with the
exception on the last traceback line and no REFUSED line: a manifest without
its `audio` key (KeyError), a RuntimeError injected inside the read, and a plain
ValueError at the NEXT read, the patch check -- the clause wraps the preset
read and nothing else (#2309 / #2323 own that one).

THE ADVERSARY THIS HANDLER CANNOT CLOSE, pinned as a strict xfail (the form
tools/test_standalone_wav_refusal.py's rule-8 markers take): an implementation
error inside `definition()`'s own calls that happens to be a ValueError or an
OSError is relabelled REFUSED, because definition() states its legitimate
refusals as exactly those classes and no class can tell them apart here. The
marker asserts the correct outcome (exit 1), so it stays red while the hole is
open and turns the suite over the day it closes -- a typed Refused at the
source (#1674) plus a narrowed clause -- at which point it retires itself. It
is a record of a known limit, not an endorsement of it.

THE INJECTED BUG (verification rule 5): with the conversion removed -- a text
mutation of the real file back to its pre-#2321 expression, verbatim, asserted
to have applied and to compile -- the refusal ESCAPES again, exit 1, on both
classes of the clause (ValueError for an unknown name, JSONDecodeError for a
corrupt manifest).

HOW THE ENTRY POINT IS DRIVEN: the real file, as __main__, in a child
interpreter (the pattern tools/test_midi_session_kit_refusal.py uses), after
one seam -- `mono_m5a_score.MANIFEST` pointed at the fixture (selected_preset
looks it up on the module at call time) or one named injection. The child
stands in for pyserial's module: the CI workflows install numpy, scipy and
pytest only, and without pyserial uart_host._require_serial exits 2 before the
preset is ever read. The stand-in is the port object, which MidiSession.__init__
never touches before the preset read (`uart_host.Bridge.on_serial` does no I/O
at construction), and never the code under test. `--port` names a serial port,
not `sim`: the simulator runs on the wall clock and is refused on a loaded
host, and nothing in the refusal controls needs it.

THE POSITIVE CONTROLS, on each of the three roads the restructured read has
(the default patch, both shipped presets, and `patch=` passed directly), are
in-process and always run. The two that drive the real CLI through the real
pyserial port against the real pty simulator are skipped where pyserial is
absent, and NO VERDICT where the host is loaded (the CLI's own refusal): they
ran green on the unfixed tree, and on the fixed tree this host (load 35 on 16
CPUs) never let them run.

WHAT THE CONTROLS SEE (a mutation matrix, run 2026-11-29 against the fix as
committed beside this file; verification rule 4 -- what a control is BLIND to
is listed, not only what it caught). Each mutant is one edit to the handler;
the file was restored afterwards and checked by digest:

  remove the conversion          unknown name, all four manifest rows, in-process
  `except Exception`             the KeyError row, the RuntimeError row
  `except ValueError` (no OSError) missing manifest, manifest without its audio
  `except OSError` (no ValueError) unknown name, corrupt, drifted, in-process
  `except RuntimeError`          every refusal control, the RuntimeError row
  `raise ... from None`          in-process only (the `__cause__` assertion)
  reason paraphrased             unknown name, all four manifest rows, in-process
  converted at main() instead,    the plain-ValueError-at-the-patch-check row,
    by widening main()'s clause  in-process
  main returns 1                 unknown name, all four manifest rows

Two columns of that matrix need saying out loud. The rule-5 control is red
under EVERY mutant, not because it sees them but because its text match fails
and it refuses to build -- it counts for the first row only. And under `except
OSError` or `except RuntimeError` the rule-8 marker goes red as XPASS(strict):
those mutants no longer relabel a bug-class ValueError, which is the marker
retiring exactly as designed. BLIND: a handler that also relabels the `patch=`
road's `dict(patch)` (no CLI reaches it), and anything after the construction.

WRONG-THEN-RIGHT (3, none in a measurement the controls rest on). The first
version of the without-its-audio-file fixture symlinked the "missing" audio to
the real file through the shared helper: the digest would have matched and the
case would have raised nothing. Caught by re-reading the helper before the
first run; `_raiser_reason`'s class assertion is what would have caught it at
run time (DID NOT RAISE). The first mutation driver did not compile (a stray
quote in the pre-fix text) and was caught by its own `compile`, before any
mutant was written. And `fpga/uart_host.py` was recorded as handled because a
grep showed `except ValueError` in the file; running it showed the preset reads
sit above that try and it exits 1 the same way -- read, then run (#2333).

COMPARATOR, NOT A REPAIR: fpga/play_song.py already renders this refusal REFUSED
through `except (ValueError, OSError)` (re-measured: `play_song: REFUSED --
unknown selected preset: bogus`, exit 2); this fix copies it.
"""
from __future__ import annotations

import json
import pathlib
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
for _p in ("tools", "fpga", "fpga/release", "model"):
    if str(ROOT / _p) not in sys.path:
        sys.path.insert(0, str(ROOT / _p))

import exit_contract                                     # noqa: E402
import mono_m5a_score as score                           # noqa: E402
import refusal                                           # noqa: E402
import selected_preset                                   # noqa: E402
import uart_host as uh                                   # noqa: E402
import voice_fx as vf                                    # noqa: E402
import midi_session as ms                                # noqa: E402

MIDI_SESSION = ROOT / "fpga/midi_session.py"
# the issue's own command: a serial port, so main() neither starts the wall-clock
# simulator nor consults the load average
PORT_ARGS = ("--port", "/dev/ttyFAKE", "--midi-in", "scripted:coverage")
SIM_ARGS = ("--port", "sim", "--midi-in", "scripted:coverage")
REFUSED = "midi_session: REFUSED -- "
UNKNOWN = "unknown selected preset: bogus"

# The child: the real tree's directories on sys.path, the stand-in pyserial,
# the seams (one manifest, one named injection), then the real file as __main__.
_CHILD = """\
import runpy, sys, types
from pathlib import Path
root, script, manifest, inject, port, *args = sys.argv[1:]
for p in ("fpga", "fpga/release", "model", "tools"):
    sys.path.insert(0, str(Path(root) / p))
if port == "fake":
    serial = types.ModuleType("serial")
    serial.Serial = lambda *_a, **_k: object()
    serial.SerialException = type("SerialException", (OSError,), {})
    sys.modules["serial"] = serial
import mono_m5a_score as score
import qualified_domain as qd
if manifest != "-":
    score.MANIFEST = Path(manifest)
__INJECT__
sys.argv = [script, *args]
runpy.run_path(script, run_name="__main__")
"""
# The injections, each a whole statement block substituted for __INJECT__.
# midi_session.py imports qualified_domain and selected_preset rather than
# re-executing them, and selected_preset looks `score.MANIFEST` and
# `score.engine_configuration` up on the module at call time, so each seam
# reaches the code that runs.
INJECT = {
    "none": "",
    "value-error-at-the-patch-check": (
        "def check_patch(regs, **kw):\n"
        "    raise ValueError(f'injected at the patch check ({kw['name']}): '\n"
        "                     'an execution error, not a refusal')\n"
        "qd.check_patch = check_patch\n"),
    "runtime-error-in-the-read": (
        "def engine_configuration(name='selected'):\n"
        "    raise RuntimeError('injected inside the preset read: '\n"
        "                       'an execution error, not a refusal')\n"
        "score.engine_configuration = engine_configuration\n"),
    "value-error-in-the-read": (
        "def engine_configuration(name='selected'):\n"
        "    raise ValueError('injected inside the preset read: '\n"
        "                     'a bug-class ValueError, not a stated refusal')\n"
        "score.engine_configuration = engine_configuration\n"),
}
INJECTED = {
    "value-error-at-the-patch-check": "ValueError: injected at the patch check (m5a-saw)",
    "runtime-error-in-the-read": "RuntimeError: injected inside the preset read",
    "value-error-in-the-read": "ValueError: injected inside the preset read",
}

# The conversion as committed, and the lines it replaced (origin/main @
# 04250707, verbatim): the injected bug is the text substitution from one to
# the other, asserted to have applied. The conversion is one comment-free block.
_CONVERTED = (
    "        if patch is not None:\n"
    "            regs = dict(patch)\n"
    "        elif preset:\n"
    "            try:\n"
    '                regs = selected_preset.definition(preset)["registers"]\n'
    "            except (ValueError, OSError) as exc:\n"
    "                raise uh.Refused(str(exc)) from exc\n"
    "        else:\n"
    "            regs = vf.VoiceFx.patch_regs()\n")
_PRE_FIX = (
    "        regs = (dict(patch) if patch is not None else\n"
    '                selected_preset.definition(preset)["registers"] if preset else\n'
    "                vf.VoiceFx.patch_regs())\n")


# ---------------------------------------------------------------------------
# fixtures: the preset manifest, each with ONE thing moved
# ---------------------------------------------------------------------------
def _record() -> dict:
    return json.loads(score.MANIFEST.read_text())


def _copy(tmp_path: pathlib.Path, rec: dict, *, with_audio: bool = True) -> pathlib.Path:
    """A manifest copy in tmp_path, with the real reference audio beside it as
    definition() locates it (score.MANIFEST.parent / audio.file) unless the
    case is that the audio is not there."""
    p = tmp_path / "manifest.json"
    p.write_text(json.dumps(rec))
    if with_audio:
        audio = score.MANIFEST.parent / _record()["audio"]["file"]
        (tmp_path / rec["audio"]["file"]).symlink_to(audio)
    return p


def _missing_manifest(tmp_path: pathlib.Path) -> pathlib.Path:
    return tmp_path / "no-such-manifest.json"


def _corrupt_manifest(tmp_path: pathlib.Path) -> pathlib.Path:
    p = tmp_path / "manifest.json"
    p.write_bytes(b"this is not json at all, just text")
    return p


def _drifted_manifest(tmp_path: pathlib.Path) -> pathlib.Path:
    """The reference audio's sha256 flipped: the file still reads, the digest
    no longer matches (the case #1674 gives a typed Refused)."""
    rec = _record()
    sha = rec["audio"]["sha256"]
    rec["audio"]["sha256"] = ("0" if sha[0] != "0" else "1") + sha[1:]
    return _copy(tmp_path, rec)


def _manifest_without_its_audio_file(tmp_path: pathlib.Path) -> pathlib.Path:
    rec = _record()
    rec["audio"]["file"] = "no-such-audio.wav"
    return _copy(tmp_path, rec, with_audio=False)


def _manifest_without_its_audio_key(tmp_path: pathlib.Path) -> pathlib.Path:
    rec = _record()
    del rec["audio"]
    return _copy(tmp_path, rec, with_audio=False)


MANIFEST_CASES = [
    ("missing", _missing_manifest, FileNotFoundError),
    ("corrupt", _corrupt_manifest, json.JSONDecodeError),
    ("drifted-reference-audio", _drifted_manifest, ValueError),
    ("without-its-audio-file", _manifest_without_its_audio_file, FileNotFoundError),
]
UNRELATED = [
    ("a_manifest_without_its_audio_key", _manifest_without_its_audio_key, "none",
     "KeyError: 'audio'"),
    ("a_runtime_error_injected_inside_the_read", None, "runtime-error-in-the-read",
     INJECTED["runtime-error-in-the-read"]),
    ("a_plain_value_error_at_the_patch_check", None, "value-error-at-the-patch-check",
     INJECTED["value-error-at-the-patch-check"]),
]


# ---------------------------------------------------------------------------
# the entry point, as a shell would run it
# ---------------------------------------------------------------------------
def _run(script: pathlib.Path, *args, manifest=None, inject="none", port="fake"):
    child = _CHILD.replace("__INJECT__", INJECT[inject])
    return subprocess.run(
        [sys.executable, "-c", child, str(ROOT), str(script), str(manifest or "-"),
         inject, port, *args],
        capture_output=True, text=True, timeout=300, cwd=str(ROOT))


def _cli(*args, **kw):
    p = _run(MIDI_SESSION, *args, **kw)
    loaded = "midi_session: REFUSED -- load average" in p.stderr \
        or "midi_session: NO-VERDICT" in p.stderr
    if loaded:
        pytest.skip("NO VERDICT: midi_session refused --port sim because this host is loaded")
    return p


def _assert_refused(p: subprocess.CompletedProcess, reason: str) -> None:
    """Exit 2; `midi_session: REFUSED -- <the raiser's own reason>` on stderr,
    once, as its own line; no traceback anywhere; no session started."""
    err = p.stderr[-600:]
    assert p.returncode == exit_contract.REFUSED, (p.returncode, p.stdout[-600:], err)
    assert REFUSED + reason in p.stderr.splitlines(), err
    assert p.stderr.count("REFUSED") == 1, err
    assert "REFUSED" not in p.stdout, p.stdout[-600:]
    assert "Traceback" not in p.stderr and "Traceback" not in p.stdout, err
    assert "playing --" not in p.stdout, "a refused run must not start a session"


def _assert_execution_error(p: subprocess.CompletedProcess, last: str) -> None:
    """Exit 1 with the exception on the last traceback line; never relabelled."""
    err = p.stderr[-600:]
    assert p.returncode == exit_contract.FAIL, (p.returncode, p.stdout[-600:], err)
    assert "Traceback (most recent call last):" in p.stderr, err
    assert p.stderr.rstrip().splitlines()[-1].startswith(last), err
    assert "REFUSED" not in p.stderr and "REFUSED" not in p.stdout, \
        "an execution error must not be relabelled a refusal"


def _raiser_reason(monkeypatch, manifest: pathlib.Path, exc) -> str:
    """selected_preset.definition('m5a-saw') on the fixture, in-process: the
    exception is the one the fixture says it moved, and its text is what the
    CLI's line must carry verbatim, so a paraphrase cannot pass."""
    monkeypatch.setattr(score, "MANIFEST", manifest)
    with pytest.raises((ValueError, OSError)) as e:
        selected_preset.definition("m5a-saw")
    assert type(e.value) is exc, (type(e.value), exc, str(e.value))
    return str(e.value)


def _mutant(src: str) -> str:
    """The injected bug: the conversion's text replaced by the lines it
    replaced. Refuses to answer if the conversion's text is not there exactly
    once -- a control whose mutant did not apply looks exactly like one that
    passed."""
    assert src.count(_CONVERTED) == 1, "the conversion's text was not found exactly once"
    out = src.replace(_CONVERTED, _PRE_FIX)
    compile(out, "<mutant>", "exec")                # the mutant must still run
    return out


class _Nul:
    """A port object MidiSession.__init__ never writes to (fpga/test_named_r2.py)."""
    timeout = 0

    def write(self, b):
        return len(b)

    def read(self, n=1):
        return b""

    def flush(self):
        pass


# ---------------------------------------------------------------------------
# the premises the fix rests on
# ---------------------------------------------------------------------------
def test_the_premise_no_refusal_of_the_preset_read_is_a_refused_by_class():
    """Why main()'s `except uh.Refused` around the construction could not have
    seen any of them, and why one clause covers all four."""
    assert issubclass(uh.Refused, refusal.Refused)
    for klass in (ValueError, OSError, json.JSONDecodeError, FileNotFoundError):
        assert not issubclass(klass, refusal.Refused), klass
    assert issubclass(json.JSONDecodeError, ValueError)
    assert issubclass(FileNotFoundError, OSError)
    assert not issubclass(KeyError, (ValueError, OSError)), "the defeating input's licence"
    assert not issubclass(RuntimeError, (ValueError, OSError))


def test_every_injection_compiles():
    """A stub that cannot run makes the child die with SyntaxError, exit 1 --
    the defect's own code -- and reads as a confirmation."""
    for name, block in INJECT.items():
        compile(_CHILD.replace("__INJECT__", block), f"<child:{name}>", "exec")


# ---------------------------------------------------------------------------
# CLI: the unknown name -- the defect
# ---------------------------------------------------------------------------
def test_cli_an_unknown_preset_name_exits_refused_2():
    with pytest.raises(ValueError) as e:
        selected_preset.definition("bogus")
    assert str(e.value) == UNKNOWN
    p = _cli(*PORT_ARGS, "--preset", "bogus")
    _assert_refused(p, str(e.value))


# ---------------------------------------------------------------------------
# CLI: the manifest the preset is read from -- the same clause, by class
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(("make", "exc"), [c[1:] for c in MANIFEST_CASES],
                         ids=[c[0] for c in MANIFEST_CASES])
def test_cli_a_missing_corrupt_or_drifted_manifest_exits_refused_2(make, exc, tmp_path,
                                                                   monkeypatch):
    manifest = make(tmp_path)
    reason = _raiser_reason(monkeypatch, manifest, exc)
    p = _cli(*PORT_ARGS, "--preset", "m5a-saw", manifest=manifest)
    _assert_refused(p, reason)


# ---------------------------------------------------------------------------
# CLI: unrelated errors still exit 1 -- the handler is not total
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(("make", "inject", "last"), [c[1:] for c in UNRELATED],
                         ids=[c[0] for c in UNRELATED])
def test_cli_unrelated_errors_still_exit_1(make, inject, last, tmp_path):
    manifest = make(tmp_path) if make else None
    p = _cli(*PORT_ARGS, "--preset", "m5a-saw", manifest=manifest, inject=inject)
    _assert_execution_error(p, last)


# ---------------------------------------------------------------------------
# the adversary this handler cannot close (rule 8), pinned as a strict xfail
# ---------------------------------------------------------------------------
@pytest.mark.xfail(strict=True, raises=AssertionError,
                   reason="the input that defeats this handler (verification rule 8): a "
                          "bug-class ValueError inside the preset read is relabelled REFUSED. "
                          "Retire this the day selected_preset.definition states its refusals "
                          "as a typed Refused and this clause is narrowed (#1674)")
def test_a_bug_class_value_error_inside_the_read_is_an_execution_error_not_a_refusal():
    p = _cli(*PORT_ARGS, "--preset", "m5a-saw", inject="value-error-in-the-read")
    _assert_execution_error(p, INJECTED["value-error-in-the-read"])


# ---------------------------------------------------------------------------
# in-process: the constructor's own conversion, and the positive control
# ---------------------------------------------------------------------------
def test_constructor_converts_the_preset_read_s_refusal_to_uart_host_refused():
    with pytest.raises(uh.Refused, match=UNKNOWN) as caught:
        ms.MidiSession(_Nul(), image="tree", preset="bogus")
    assert isinstance(caught.value, refusal.Refused)
    assert str(caught.value) == UNKNOWN
    assert isinstance(caught.value.__cause__, ValueError), "raise ... from exc"
    assert not isinstance(caught.value, ValueError)


_ROADS = [None, *selected_preset.NAMES]


@pytest.mark.parametrize("name", _ROADS, ids=["default", *_ROADS[1:]])
def test_the_shipped_presets_still_construct_through_the_real_read(name):
    """Positive control, on each of the three roads the restructured read has:
    the default patch, and both shipped presets -- the constructor's registers
    are what the pre-fix expression produced, unchanged."""
    expected = (vf.VoiceFx.patch_regs() if name is None
                else selected_preset.definition(name)["registers"])
    assert ms.MidiSession(_Nul(), image="tree", preset=name).regs == expected
    assert ms.MidiSession(_Nul(), image="tree", patch=dict(expected)).regs == expected


@pytest.mark.parametrize("name", selected_preset.NAMES)
def test_cli_the_shipped_presets_still_play_on_the_real_simulator(name):
    """The successful path through the real CLI, on the real pyserial port
    against the real pty simulator (skipped where pyserial is absent)."""
    pytest.importorskip("serial")
    p = _cli(*SIM_ARGS, "--preset", name, "--duration", "1", port="real")
    assert "midi_session: playing --" in p.stdout, (p.stdout[-600:], p.stderr[-600:])
    assert "REFUSED" not in p.stderr and "Traceback" not in p.stderr, p.stderr[-600:]


# ---------------------------------------------------------------------------
# the injected bug (rule 5): without the conversion, the refusal escapes
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(("preset", "last"), [("bogus", f"ValueError: {UNKNOWN}"),
                                              ("m5a-saw", "json.decoder.JSONDecodeError")])
def test_control_without_the_conversion_the_refusal_escapes(preset, last, tmp_path):
    mutant = _mutant(MIDI_SESSION.read_text())
    assert _CONVERTED not in mutant
    script = tmp_path / "midi_session.py"
    script.write_text(mutant)
    manifest = _corrupt_manifest(tmp_path) if preset == "m5a-saw" else None
    p = _run(script, *PORT_ARGS, "--preset", preset, manifest=manifest)
    _assert_execution_error(p, last)
