#!/usr/bin/env python3
"""Known-answer exit-status controls: a patch outside the qualified domain must
leave fpga/midi_session.py and tools/verify_voice_scoped.py as REFUSED (exit 2),
never as an uncaught exit-1 traceback (#2309).

THE DEFECT, AS MEASURED ON origin/main @ edb777a5 (2026-11-29, red-first run of
every refusal control in this file before the fix): qualified_domain.Rejected is
`class Rejected(ValueError)` (fpga/release/qualified_domain.py:96) -- outside
refusal.Refused, so a boundary written as `except <module>.Refused` does not see
it. Two CLIs reach qd.check_patch with no handler on the path:

  fpga/midi_session.py:347      MidiSession.__init__'s preset check. main()
                                catches uart_host.Refused and KitRefused around
                                the construction; neither is a ValueError.
  tools/verify_voice_scoped.py  domain_scenarios() (check_patch at :121, :128;
     :121,:128,:131             check_note at :131), reached from main() by
                                --domain (:303) and by the `scns` dict entry of
                                `--recon-audit domain` (:285). main() had no
                                try/except at all.

Each of the four roads (--preset m5a-saw, --preset omitted, --domain,
--recon-audit domain) left the process as exit 1 -- FAIL's code for a
precondition that was not met (tools/exit_contract.py) -- with
`qualified_domain.Rejected: [PULSE2X] an unqualified patch` on the last
traceback line and no REFUSED line anywhere.

THE KNOWN ANSWERS, independent of anything this repository models: an exit
status is 0, 1 or 2, and the exit contract says which a refusal is. The REASON
each input must be reported with is the raiser's own text: the stub raises
`[PULSE2X] <name>: an unqualified patch` with the `name` the real call site
passed, so the entry point's line is required to carry it verbatim -- a
paraphrase cannot pass, and `default` in the line is what shows the
`--preset`-omitted road went through the same check.

HOW THE ENTRY POINTS ARE DRIVEN: the real file, as __main__, in a child
interpreter (the pattern tools/test_midi_session_kit_refusal.py uses), after
ONE seam -- qualified_domain.check_patch is stubbed to raise. midi_session.py
imports uart_host and qualified_domain rather than re-executing them, so the
seam on the imported module reaches the code that runs. The child stands in for
pyserial's module: the CI workflows install numpy, scipy and pytest only, and
without pyserial uart_host._require_serial exits 2 before the patch is ever
checked. The stand-in is the port object, which MidiSession.__init__ never
touches before the patch check. `--port` names a serial port, not `sim`: the
simulator runs on the wall clock and is refused on a loaded host, and nothing
in these controls needs it.

WHY A STUBBED CHECK AND NOT A REAL OUT-OF-DOMAIN PATCH: no shipped preset is
outside the domain (the two positive controls below construct the sessions and
the scenario list through the real check), which is why this escape was never
seen from the CLI. The stub is the tree whose preset has drifted -- the input
the check exists for -- placed at the one function every road goes through.

WHAT THE HANDLER MUST NOT DO (verification rule 8): a handler written against
Rejected's BASE class (ValueError) would relabel an execution error as a
refusal -- tools/refusal.py's "inverse defect". The defeating input is a plain
ValueError raised at the same read (and a KeyError, a register the patch
lacks): each STILL exits 1 as an execution error, with no REFUSED line.

THE INJECTED BUG (verification rule 5): with the conversion removed -- a text
mutation of the real file back to its pre-#2309 line, verbatim, asserted to
have applied -- the rejection ESCAPES again, exit 1, Rejected on the last
traceback line. verify_voice_scoped's two roads are each their own boundary, so
each mutant removes ONE and the other road is required to still refuse: that is
what shows the two conversions are separately load-bearing rather than one
boundary reached twice.

fpga/play_song.py: its Rejected handler was `except Exception` filtered on the
type NAME, placed AFTER `except (ValueError, OSError)`. Rejected is a
ValueError, so that first clause is what rendered it and the name filter was
never reached (measured: the dedicated "outside the qualified release domain"
line never printed). The fix is `except qd.Rejected` by class, before that
clause; its control restores the old order and requires the dedicated line to
be unreachable again.

WRONG-THEN-RIGHT (2, both in the reporting of the red run, neither in a
measurement the controls rest on). The first probe of `--recon-audit domain`
omitted --outdir, which argparse requires even for a report-only road, and
read exit 2 with a usage message. It was about to be recorded as "already
refuses" -- the exact code the fix must produce -- and was caught because the
same line said `traceback=False` and no REFUSED line; the re-run with --outdir
is the exit-1 traceback above. Then the first red run of this file's child
controls had a stub that did not compile (a stray brace in its f-string): every
child died with a SyntaxError, exit 1 -- the defect's own code -- and the run
read as seven confirmations. Caught because the failure text named SyntaxError
where the Rejected line belonged; every injection now compiles, and the green
assertions pin the stub's own text, so a stub that cannot run can pass nothing.
"""
from __future__ import annotations

import pathlib
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
for _p in ("tools", "fpga", "fpga/release", "model"):
    if str(ROOT / _p) not in sys.path:
        sys.path.insert(0, str(ROOT / _p))

import exit_contract                                     # noqa: E402
import uart_host as uh                                   # noqa: E402
import midi_session as ms                                # noqa: E402
import play_song as ps                                   # noqa: E402
import qualified_domain as qd                            # noqa: E402
import refusal                                           # noqa: E402
import verify_voice_scoped as vs                         # noqa: E402

MIDI_SESSION = ROOT / "fpga/midi_session.py"
PLAY_SONG = ROOT / "fpga/play_song.py"
SCOPED = ROOT / "tools/verify_voice_scoped.py"
MIDI_ARGS = ("--port", "/dev/ttyFAKE", "--midi-in", "scripted:coverage")
REJECTED = "an unqualified patch"
MIDI_LINE = "midi_session: REFUSED -- the loaded patch is outside the qualified release domain: "
SCOPED_LINE = "verify_voice_scoped: REFUSED -- outside the qualified release domain: "

# The child: put the real tree's directories on sys.path, apply the one seam
# (and, for the controls, one named injection), then run the script as __main__.
_CHILD = """\
import runpy, sys, types
from pathlib import Path
root, script, port, inject, *args = sys.argv[1:]
root = Path(root)
for p in ("fpga", "fpga/release", "model", "tools", "rtl-sketch"):
    sys.path.insert(0, str(root / p))
if port == "fake":
    serial = types.ModuleType("serial")
    serial.Serial = lambda *_a, **_k: object()
    serial.SerialException = type("SerialException", (OSError,), {})
    sys.modules["serial"] = serial
import qualified_domain as qd
real = qd.check_patch
def check_patch(regs, **kw):
    __INJECT__
qd.check_patch = check_patch
sys.argv = [script, *args]
runpy.run_path(script, run_name="__main__")
"""
INJECT = {
    "none": "return real(regs, **kw)",
    "rejected": 'raise qd.Rejected("PULSE2X", f"{kw[\'name\']}: ' + REJECTED + '")',
    "value-error": 'raise ValueError(f"injected at the patch check ({kw[\'name\']}): '
                   'an execution error, not a refusal")',
    "key-error": 'raise KeyError("waves")',
}
UNRELATED = [("value-error", "ValueError: injected at the patch check"),
             ("key-error", "KeyError: 'waves'")]

# The conversions as committed, and the lines they replaced (origin/main @
# edb777a5, verbatim): the injected bug is the text substitution from one to
# the other, asserted to have applied. Each conversion is one comment-free
# block so it can be matched whole.
_MS_CONVERTED = (
    '        try:\n'
    '            self.patch_summary = qd.check_patch(regs, name=preset or "default")\n'
    '        except qd.Rejected as exc:\n'
    '            raise uh.Refused(f"the loaded patch is outside the qualified "\n'
    '                             f"release domain: {exc}") from None\n')
_MS_PRE_FIX = '        self.patch_summary = qd.check_patch(regs, name=preset or "default")\n'
_SCOPED_SITES = {
    "recon-audit": (
        '        try:\n'
        '            scns = {"extremes0": lambda: extremes_only(0), "domain": domain_scenarios,\n'
        '                    "full": lambda: list(vv.scenarios("full"))}[a.recon_audit]()\n'
        '        except qd.Rejected as exc:\n'
        '            return refused_out_of_domain(exc)\n',
        '        scns = {"extremes0": lambda: extremes_only(0), "domain": domain_scenarios,\n'
        '                "full": lambda: list(vv.scenarios("full"))}[a.recon_audit]()\n'),
    "--domain": (
        '    try:\n'
        '        scns = domain_scenarios() if a.domain else extremes_only(a.extremes_index)\n'
        '    except qd.Rejected as exc:\n'
        '        return refused_out_of_domain(exc)\n',
        '    scns = domain_scenarios() if a.domain else extremes_only(a.extremes_index)\n'),
}
_ROADS = {"recon-audit": ("--recon-audit", "domain", "--outdir", "{t}/recon"),
          "--domain": ("--domain", "--outdir", "{t}/domain")}
_SONG_CONVERTED = (
    '    except qd.Rejected as exc:\n'
    '        print(f"play_song: REFUSED -- outside the qualified release domain: {exc}",\n'
    '              file=sys.stderr)\n'
    '        return 2\n'
    '    except (ValueError, OSError) as exc:\n'
    '        print(f"play_song: REFUSED -- {exc}", file=sys.stderr)\n'
    '        return 2\n')
_SONG_PRE_FIX = (
    '    except (ValueError, OSError) as exc:\n'
    '        print(f"play_song: REFUSED -- {exc}", file=sys.stderr)\n'
    '        return 2\n'
    '    except Exception as exc:                      # qualified_domain.Rejected\n'
    '        if type(exc).__name__ != "Rejected":\n'
    '            raise\n'
    '        print(f"play_song: REFUSED -- outside the qualified release domain: {exc}",\n'
    '              file=sys.stderr)\n'
    '        return 2\n')


def _mutant(src: str, converted: str, pre_fix: str) -> str:
    """The injected bug: the conversion's text replaced by the lines it
    replaced. Refuses to answer if the conversion's text is not there exactly
    once -- a control whose mutant did not apply looks exactly like one that
    passed."""
    assert src.count(converted) == 1, "the conversion's text was not found exactly once"
    out = src.replace(converted, pre_fix)
    compile(out, "<mutant>", "exec")                 # the mutant must still run
    return out


def _run(script: pathlib.Path, *args, port="fake", inject="rejected"):
    return subprocess.run(
        [sys.executable, "-c", _CHILD.replace("__INJECT__", INJECT[inject]),
         str(ROOT), str(script), port, inject, *args],
        capture_output=True, text=True, timeout=300, cwd=str(ROOT))


def _assert_refused(p: subprocess.CompletedProcess, line: str) -> None:
    """Exit 2; the reason on stderr, once, as its own line; no traceback anywhere."""
    assert p.returncode == exit_contract.REFUSED, (p.returncode, p.stdout[-600:], p.stderr[-600:])
    assert line in p.stderr.splitlines(), p.stderr[-600:]
    assert p.stderr.count("REFUSED") == 1, p.stderr[-600:]
    assert "REFUSED" not in p.stdout, p.stdout[-600:]
    assert "Traceback" not in p.stderr and "Traceback" not in p.stdout, p.stderr[-600:]


def _assert_execution_error(p: subprocess.CompletedProcess, last: str) -> None:
    """Exit 1 with the exception on the last traceback line; never relabelled."""
    assert p.returncode == exit_contract.FAIL, (p.returncode, p.stdout[-600:], p.stderr[-600:])
    assert "Traceback (most recent call last):" in p.stderr, p.stderr[-600:]
    assert p.stderr.rstrip().splitlines()[-1].startswith(last), p.stderr[-600:]
    assert "REFUSED" not in p.stderr and "REFUSED" not in p.stdout, \
        "an execution error must not be relabelled a refusal"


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
# the premise the fix rests on
# ---------------------------------------------------------------------------
def test_the_premise_rejected_is_a_value_error_outside_refused():
    """Why no `except uh.Refused` at either boundary could have seen it."""
    assert issubclass(qd.Rejected, ValueError)
    assert not issubclass(qd.Rejected, refusal.Refused)
    assert issubclass(uh.Refused, refusal.Refused)


# ---------------------------------------------------------------------------
# fpga/midi_session.py: the constructor's patch check
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(("preset_args", "name"), [
    (("--preset", "m5a-saw"), "m5a-saw"),
    (("--preset", "m5a-pulse"), "m5a-pulse"),
    ((), "default"),                                  # --preset omitted
], ids=["m5a-saw", "m5a-pulse", "no-preset"])
def test_midi_session_an_unqualified_patch_exits_refused_2(preset_args, name):
    p = _run(MIDI_SESSION, *MIDI_ARGS, *preset_args)
    _assert_refused(p, f"{MIDI_LINE}[PULSE2X] {name}: {REJECTED}")
    assert "playing --" not in p.stdout, "a refused run must not start a session"


@pytest.mark.parametrize(("inject", "last"), UNRELATED, ids=[i for i, _ in UNRELATED])
def test_midi_session_an_unrelated_error_at_the_same_check_still_exits_1(inject, last):
    p = _run(MIDI_SESSION, *MIDI_ARGS, "--preset", "m5a-saw", inject=inject)
    _assert_execution_error(p, last)


def test_control_midi_session_without_the_conversion_the_rejection_escapes(tmp_path):
    mutant = _mutant(MIDI_SESSION.read_text(), _MS_CONVERTED, _MS_PRE_FIX)
    assert _MS_CONVERTED not in mutant and "from None" not in mutant
    script = tmp_path / "midi_session.py"
    script.write_text(mutant)
    for preset_args in (("--preset", "m5a-saw"), ()):
        p = _run(script, *MIDI_ARGS, *preset_args)
        _assert_execution_error(p, "qualified_domain.Rejected: [PULSE2X] "
                                   + ("m5a-saw: " if preset_args else "default: ") + REJECTED)


def test_midi_session_constructor_converts_rejected_to_uart_host_refused(monkeypatch):
    """In-process: the class main() and any base-class handler sees, and the
    `from None` that keeps a leaked traceback from naming a ValueError."""
    def unqualified(regs, **kw):
        raise qd.Rejected("PULSE2X", f"{kw['name']}: {REJECTED}")
    monkeypatch.setattr(qd, "check_patch", unqualified)
    with pytest.raises(uh.Refused, match=r"\[PULSE2X\] m5a-saw: an unqualified patch") as caught:
        ms.MidiSession(_Nul(), image="tree", preset="m5a-saw")
    assert isinstance(caught.value, refusal.Refused)
    assert not isinstance(caught.value, ValueError)
    assert caught.value.__suppress_context__ and caught.value.__cause__ is None, "raise ... from None"


@pytest.mark.parametrize(("preset", "name"), [("m5a-saw", "m5a-saw"), ("m5a-pulse", "m5a-pulse"),
                                              (None, "default")])
def test_midi_session_the_shipped_patches_still_load_through_the_real_check(preset, name):
    """Positive control: no shipped preset is outside the domain, so the
    conversion refuses nothing on today's tree."""
    assert ms.MidiSession(_Nul(), image="tree", preset=preset).patch_summary["name"] == name


# ---------------------------------------------------------------------------
# tools/verify_voice_scoped.py: --domain, and --recon-audit domain
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("road", sorted(_ROADS))
def test_verify_voice_scoped_an_unqualified_patch_exits_refused_2(tmp_path, road):
    argv = [a.format(t=tmp_path) for a in _ROADS[road]]
    p = _run(SCOPED, *argv)
    _assert_refused(p, f"{SCOPED_LINE}[PULSE2X] default: {REJECTED}")
    assert sorted(x.name for x in tmp_path.iterdir()) == [], \
        "a refused run must simulate nothing and write no report"


@pytest.mark.parametrize(("inject", "last"), UNRELATED, ids=[i for i, _ in UNRELATED])
def test_verify_voice_scoped_an_unrelated_error_at_the_same_check_still_exits_1(tmp_path, inject, last):
    argv = [a.format(t=tmp_path) for a in _ROADS["--domain"]]
    p = _run(SCOPED, *argv, inject=inject)
    _assert_execution_error(p, last)


@pytest.mark.parametrize("removed", sorted(_SCOPED_SITES))
def test_control_each_road_needs_its_own_boundary(tmp_path, removed):
    """One mutant per boundary: the road whose boundary is removed escapes;
    the other road, through the boundary that is still there, still refuses."""
    script = tmp_path / "verify_voice_scoped.py"
    script.write_text(_mutant(SCOPED.read_text(), *_SCOPED_SITES[removed]))
    for road, args in _ROADS.items():
        p = _run(script, *[a.format(t=tmp_path) for a in args])
        if road == removed:
            _assert_execution_error(p, f"qualified_domain.Rejected: [PULSE2X] default: {REJECTED}")
        else:
            _assert_refused(p, f"{SCOPED_LINE}[PULSE2X] default: {REJECTED}")


def test_verify_voice_scoped_the_domain_scenarios_still_build_through_the_real_check():
    """Positive control: 3 presets x 2 resonances x 2 cutoffs are in the domain
    today, so the boundary refuses nothing on today's tree."""
    assert len(vs.domain_scenarios()) == 12


# ---------------------------------------------------------------------------
# fpga/play_song.py: the handler by class, before the ValueError clause
# ---------------------------------------------------------------------------
def test_play_song_a_note_outside_the_domain_is_refused_and_names_the_domain(capsys):
    assert ps.main(["--notes", "G9:1", "--dry-run"]) == exit_contract.REFUSED
    err = capsys.readouterr().err.splitlines()
    assert len(err) == 1 and err[0].startswith("play_song: REFUSED -- outside the qualified "
                                               "release domain: [INC_RANGE]"), err


def test_play_song_a_plain_value_error_keeps_its_own_line(capsys):
    assert ps.main(["--notes", "C3:1", "--gate", "0", "--dry-run"]) == exit_contract.REFUSED
    err = capsys.readouterr().err.splitlines()
    assert err == ["play_song: REFUSED -- --gate must be in (0, 1]"], err


def test_play_song_an_unrelated_exception_is_not_relabelled(monkeypatch):
    def boom(*_a, **_k):
        raise RuntimeError("injected in qualify: an execution error, not a refusal")
    monkeypatch.setattr(ps, "qualify", boom)
    with pytest.raises(RuntimeError, match="injected in qualify"):
        ps.main(["--notes", "C3:1", "--dry-run"])


def test_control_play_song_with_the_name_filter_after_the_value_error_clause(tmp_path):
    """The pre-#2309 handler, restored: the exit was already 2 (Rejected is a
    ValueError), but the dedicated line was unreachable -- which is all the
    name filter ever claimed to produce."""
    script = tmp_path / "play_song.py"
    script.write_text(_mutant(PLAY_SONG.read_text(), _SONG_CONVERTED, _SONG_PRE_FIX))
    p = _run(script, "--notes", "G9:1", "--dry-run", port="none", inject="none")
    assert p.returncode == exit_contract.REFUSED, (p.returncode, p.stderr[-600:])
    assert p.stderr.count("REFUSED") == 1, p.stderr[-600:]
    assert "outside the qualified release domain" not in p.stderr, p.stderr[-600:]
    assert "play_song: REFUSED -- [INC_RANGE]" in p.stderr, p.stderr[-600:]
