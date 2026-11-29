"""#2271: `verify_synth_top` dispatches its plain-string mode and modifier options
on PRESENCE (`is not None`), never on truthiness.

An empty value (`--opt ""`, `--opt=`, `--opt "$UNSET_VAR"`) used to fall through
every `if a.opt:` to the default full-chip stimulus, so a shell typo ran a
different bench than the one asked for and reported it under that bench's name.
These are stub-based controls: `script()` and `simulate()` are replaced by
recorders, so a test reads WHICH path was taken rather than an exit code that
two paths share -- a refusal and a failed simulation are both 2.

Start red on origin/main @ 4973a226: every empty-value test here reached
`script` (the full-chip stimulus) instead of refusing."""
import os
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "rtl-sketch"))
sys.path.insert(0, str(ROOT / "model"))

import verify_synth_top as vst  # noqa: E402

CAL = "surge-type2-clean-v1"       # a calibration vf.FILTER_CALIBRATIONS knows
MODES = [("--f1cal-smoke", "f1cal_script", CAL),
         ("--drum-solo", "drum_solo_script", "BD"),
         ("--ensemble", "ensemble_script", "E1A")]
# the whole-chip cover, which `script()` would return: the default path passes
# its own coverage check and proceeds to simulate()
FULL_COVER = {"stops": set(range(vst.dx.N_STOPS)), "swapped": [b for _, b in vst.dx.PAIRS],
              "sounds": len(vst.dx.SOUND_NAMES), "drum_reset": True, "voice_reset": True}


class Reached(Exception):
    """Raised by a stub in place of the function it stands for. Not a subclass of
    anything main() catches (ValueError, KeyError, OSError, CalibrationError,
    StopIteration), so it can only mean the dispatch reached that function."""


class Spy:
    """Recorders for the stimulus dispatch and the simulation. `script()` and
    `simulate()` always raise `Reached`; the mode handlers are either replaced
    the same way (`mode_stubs`) or wrapped around the REAL function so its own
    refusal of "" is what the test exercises (`mode_passthrough`)."""

    def __init__(self, monkeypatch, cover=None):
        self.calls = []
        self.monkeypatch = monkeypatch
        self.real = {n: getattr(vst, n) for n in ("f1cal_script", "drum_solo_script", "ensemble_script")}
        script = self._raise("script") if cover is None else self._return("script", ((), 0, cover))
        monkeypatch.setattr(vst, "script", script)
        monkeypatch.setattr(vst, "simulate", self._raise("simulate"))

    def _raise(self, name):
        def stub(*args, **kwargs):
            self.calls.append((name, args, kwargs))
            raise Reached(name)
        return stub

    def _return(self, name, value):
        def stub(*args, **kwargs):
            self.calls.append((name, args, kwargs))
            return value
        return stub

    def mode_stubs(self):
        for n in self.real:
            self.monkeypatch.setattr(vst, n, self._raise(n))

    def mode_passthrough(self):
        for n, real in self.real.items():
            def wrap(*args, _n=n, _real=real, **kwargs):
                self.calls.append((_n, args, kwargs))
                return _real(*args, **kwargs)
            self.monkeypatch.setattr(vst, n, wrap)

    def names(self):
        return [c[0] for c in self.calls]


@pytest.fixture
def spy(monkeypatch):
    return Spy(monkeypatch)


def run(argv, spy, tmp_path):
    """main() with the recorders armed. A fall-through to script()/simulate()
    is reported as the path that was taken, not as an exception from a stub."""
    try:
        return vst.main(argv + ["--outdir", str(tmp_path)])
    except Reached as e:
        pytest.fail(f"the invocation reached {e} instead of refusing: {spy.names()}")


# ---- an empty mode value reaches its own handler, which refuses it ----------

@pytest.mark.parametrize("opt, handler, _", MODES, ids=[m[0][2:] for m in MODES])
@pytest.mark.parametrize("form", ["separate", "equals"])
def test_empty_mode_value_is_refused_by_its_handler_not_dropped(spy, tmp_path, capsys, opt, handler, _, form):
    spy.mode_passthrough()
    rc = run([opt, ""] if form == "separate" else [f"{opt}="], spy, tmp_path)
    assert rc == 2
    assert "REFUSED" in capsys.readouterr().out
    assert spy.names() == [handler], \
        f"the empty {opt} must reach {handler} (which refuses it); reached {spy.names()}"


@pytest.mark.parametrize("opt, handler, value", MODES, ids=[m[0][2:] for m in MODES])
def test_valid_mode_value_reaches_its_handler(spy, tmp_path, opt, handler, value):
    spy.mode_stubs()
    with pytest.raises(Reached, match=handler):
        vst.main([opt, value, "--outdir", str(tmp_path)])
    assert spy.names() == [handler]
    assert spy.calls[0][1][0] == value


def test_omitted_modes_reach_the_default_stimulus(spy, tmp_path):
    spy.mode_stubs()
    with pytest.raises(Reached, match="script"):
        vst.main(["--outdir", str(tmp_path)])
    assert spy.names() == ["script"]


@pytest.mark.parametrize("argv", [
    ["--drum-solo", "", "--m5a"],
    ["--ensemble", "", "--m5a"],
    ["--f1cal-smoke", "", "--m5a"],
], ids=["drum-solo", "ensemble", "f1cal-smoke"])
def test_empty_mode_value_still_triggers_mutual_exclusion(spy, tmp_path, argv):
    spy.mode_stubs()
    with pytest.raises(SystemExit) as e:
        vst.main(argv + ["--outdir", str(tmp_path)])
    assert e.value.code == 2
    assert spy.calls == [], f"the conflicting pair reached {spy.names()} before being refused"


@pytest.mark.parametrize("argv, handler", [
    [["--f1cal-smoke", "", "--f1cal-fault", "LEGACY_WORDS"], "f1cal_script"],
    [["--ensemble", "", "--schedule-out", "x.json"], "ensemble_script"],
], ids=["f1cal-fault", "schedule-out"])
def test_a_requirement_of_an_empty_mode_is_refused_by_the_handler(spy, tmp_path, capsys, argv, handler):
    """--f1cal-fault and --schedule-out used to satisfy their `requires` check
    by the empty value's truthiness alone (argparse error) or skip it; the
    handler's own refusal of "" is the one that names the empty value."""
    spy.mode_passthrough()
    rc = run(argv, spy, tmp_path)
    assert rc == 2
    assert "REFUSED" in capsys.readouterr().out
    assert spy.names() == [handler]


# ---- an empty --rtl / --inject refuses before any stimulus is generated -----

@pytest.mark.parametrize("opt", ["--rtl", "--inject"])
@pytest.mark.parametrize("value", ["", "   "], ids=["empty", "blank"])
def test_empty_rtl_or_inject_is_refused_before_any_stimulus(spy, tmp_path, capsys, opt, value):
    """The CWD trap: os.path.abspath("") is the CWD, which IS a directory, so a
    guard placed after abspath passes isdir and proceeds. Asserted here so the
    test carries the input that defeats that guard."""
    assert os.path.isdir(os.path.abspath("")), "precondition: the CWD must be a directory"
    rc = run([opt, value], spy, tmp_path)
    assert rc == 2
    out = capsys.readouterr().out
    assert "REFUSED" in out and opt in out
    assert spy.calls == [], f"the empty {opt} fell through to {spy.names()}"


@pytest.mark.parametrize("value", ["", "   "], ids=["empty", "blank"])
def test_empty_inject_never_reaches_the_compile_defines(monkeypatch, tmp_path, capsys, value):
    """script() returns the full cover, so the default path WOULD pass its own
    coverage check and reach simulate(); with an empty --inject it must not,
    and INJECT_BUG_ must never be built."""
    spy = Spy(monkeypatch, cover=FULL_COVER)
    rc = run(["--inject", value], spy, tmp_path)
    assert rc == 2
    assert "REFUSED" in capsys.readouterr().out
    assert spy.calls == [], f"the empty --inject reached {spy.names()}: the guard must precede script()"


@pytest.mark.parametrize("opt, value", [("--rtl", " rtl"), ("--inject", "LADDER_XG25")],
                         ids=["rtl", "inject"])
def test_valid_rtl_or_inject_reaches_the_simulation(monkeypatch, tmp_path, opt, value):
    rtl = tmp_path / "rtl"
    rtl.mkdir()
    spy = Spy(monkeypatch, cover=FULL_COVER)
    with pytest.raises(Reached, match="simulate"):
        vst.main([opt, str(rtl) if opt == "--rtl" else value, "--outdir", str(tmp_path)])
    assert spy.names() == ["script", "simulate"]
    defines = spy.calls[1][1][0]
    assert ("INJECT_BUG_LADDER_XG25" in defines) == (opt == "--inject")


def test_missing_rtl_directory_is_still_refused(spy, tmp_path, capsys):
    rc = run(["--rtl", str(tmp_path / "no-such-dir")], spy, tmp_path)
    assert rc == 2
    assert "REFUSED" in capsys.readouterr().out
    assert spy.calls == []
