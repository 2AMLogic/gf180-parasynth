#!/usr/bin/env python3
"""An empty mode/modifier argument is refused or reaches its handler -- never the default simulation (#2270).

    .venv/bin/python -m pytest rtl-sketch/test_verify_cli_empty_args.py -q

Six block benches dispatched optional plain-string options on truthiness
(`if a.compare_only:`, `... if a.inject else []`, `if a.mutant else None`).
argparse accepts an empty value (`--opt ""`, `--opt=`, `--opt "$UNSET_VAR"`),
and the empty string is falsy: the bench silently ran the CLEAN DEFAULT
simulation while the caller had asked for a mode, a mutant or a re-analysis.
`--compare-only ""` was worse -- it exited 2, the very code the empty path's
refusal gives, so the exit code was green on the defect too (PR #2267's trap,
repeated: the evidence is WHICH FUNCTION RAN, never the exit code).

So every control here records calls. The heavy function (`simulate()` /
`run_spi()` / `run_arty()`) is stubbed with a recorder that must stay EMPTY
for an empty value; the handler (`compare`, `make_mutant`, `analyse_capture`)
is wrapped in a spy that must be REACHED with the value intact. Each refusal
case is paired with the same bench under the option OMITTED, or given a real
value, where the recorder must fire -- a recorder that cannot record proves
nothing, and an omitted option must still reach the default path.

No simulator runs: `generate()` (the model) is stubbed too, so the file costs
well under a second and cannot go red on simulator noise.
"""
from __future__ import annotations

import json
import os
import sys
from types import SimpleNamespace

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import verify_voice      # noqa: E402
import verify_ladder     # noqa: E402
import verify_drums      # noqa: E402
import verify_modal      # noqa: E402
import verify_ctl        # noqa: E402
import verify_deadline   # noqa: E402


class Recorder:
    """A stand-in for a bench's heavy function: records every call, returns `result`."""

    def __init__(self, result=None):
        self.calls = []
        self.result = result

    def __call__(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        return self.result


class Spy(Recorder):
    """A recorder that forwards to the real function: the handler must be reached."""

    def __init__(self, real):
        super().__init__()
        self.real = real
        self.returns = []

    def __call__(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        r = self.real(*args, **kwargs)
        self.returns.append(r)
        return r


def _empty(opt):
    """The ways a shell hands a bench an empty value: `--opt ""`, `--opt=`,
    and a whitespace-only `--opt " "` (which a `.strip()`-less check would
    compile into a define or resolve to `<cwd>/ `)."""
    return [["--" + opt, ""], ["--" + opt + "="], ["--" + opt, " "]]


def _exit_code(main, argv):
    """main(argv)'s exit code, with argparse's refusal (SystemExit 2) folded in."""
    try:
        return main(argv)
    except SystemExit as e:
        return e.code


def _refuses(main, argv, **must_not_run):
    """main(argv) must refuse: exit 2, and none of the `must_not_run` recorders fired.

    Both halves matter: on the defect `--inject ""` ran `simulate()` and STILL
    exited 2 (the recorder's `None` reads as "did not run to completion"), so
    the exit code alone is green on the defect."""
    rc = _exit_code(main, argv)
    fired = [n for n, r in must_not_run.items() if r.calls]
    assert not fired, (f"{' '.join(argv)!r}: {', '.join(fired)} ran on an empty value instead of "
                       f"refusing it (rc {rc!r})")
    assert rc == 2, f"{' '.join(argv)!r}: the refusal must exit 2, got {rc!r}"
    return rc


def _defines(call):
    """The one list argument of a recorded `simulate()` call: its `-D` defines."""
    args = call[0]
    lists = [a for a in args if isinstance(a, list)]
    assert len(lists) == 1, args
    return lists[0]


# ---------------------------------------------------------------------------
# verify_voice.py: --compare-only, --rtl, --only
# ---------------------------------------------------------------------------
@pytest.fixture
def voice(monkeypatch, tmp_path):
    sim, gen = Recorder(None), Recorder(([0] * 4, [0] * 4, [(0, 0, 0, 0)], [("k", 4)]))
    cmp = Spy(verify_voice.compare)
    monkeypatch.setattr(verify_voice, "simulate", sim)
    monkeypatch.setattr(verify_voice, "generate", gen)
    monkeypatch.setattr(verify_voice, "compare", cmp)
    return SimpleNamespace(main=verify_voice.main, simulate=sim, generate=gen, compare=cmp,
                           out=str(tmp_path), base=["--set", "quick", "--outdir", str(tmp_path)])


@pytest.mark.parametrize("argv", _empty("compare-only")[:2], ids=repr)
def test_voice_compare_only_empty_reaches_compare_and_never_simulates(voice, argv):
    rc = voice.main(voice.base + argv)
    assert len(voice.compare.calls) == 1 and "" in voice.compare.calls[0][0], (
        "never reached compare() -- the empty path was skipped as if --compare-only were absent")
    assert voice.compare.returns == [2], voice.compare.returns
    assert voice.simulate.calls == [], "simulate() ran although --compare-only was given"
    assert rc == 2


def test_voice_without_compare_only_still_simulates(voice):
    assert voice.main(voice.base) == 2
    (args, kwargs), = voice.simulate.calls
    assert args[2] is None, "rtl must default to None (voice_dp.v)"
    assert voice.compare.calls == []


@pytest.mark.parametrize("argv", _empty("rtl"), ids=repr)
def test_voice_rtl_empty_is_refused_before_simulate(voice, argv):
    # os.path.abspath("") is the CWD: unrefused, the bench would hand the
    # bench's own directory to iverilog in place of voice_dp.v
    _refuses(voice.main, voice.base + argv, simulate=voice.simulate)


def test_voice_rtl_real_file_reaches_simulate_intact(voice, tmp_path):
    alt = tmp_path / "alt.v"
    alt.write_text("// an alternative datapath\n")
    assert voice.main(voice.base + ["--rtl", str(alt)]) == 2
    (args, kwargs), = voice.simulate.calls
    assert args[2] == os.path.relpath(os.path.abspath(str(alt)), verify_voice.HERE)


@pytest.mark.parametrize("argv", _empty("only") + [["--only", ","]], ids=repr)
def test_voice_only_empty_is_refused_before_generate_and_simulate(voice, argv):
    # an empty filter names no scenario: the model must not be run for it either
    _refuses(voice.main, voice.base + argv, generate=voice.generate, simulate=voice.simulate)


def test_voice_only_real_key_reaches_generate(voice):
    key = verify_voice.scenarios("quick")[0][0]
    assert voice.main(voice.base + ["--only", key]) == 2
    (args, kwargs), = voice.generate.calls
    assert args[2] == {key}
    assert len(voice.simulate.calls) == 1


# ---------------------------------------------------------------------------
# verify_ladder.py, verify_drums.py, verify_modal.py: --compare-only, --inject
# ---------------------------------------------------------------------------
#: (module, what its stubbed generate() returns) -- each bench unpacks its own shape
COMPARE_BENCHES = {"ladder": (verify_ladder, ([0] * 4, None)),
                   "drums": (verify_drums, ([0] * 4, 1, None)),
                   "modal": (verify_modal, ([0] * 4, None))}


@pytest.fixture(params=sorted(COMPARE_BENCHES))
def bench(request, monkeypatch, tmp_path):
    mod, generated = COMPARE_BENCHES[request.param]
    sim, gen, cmp = Recorder(None), Recorder(generated), Spy(mod.compare)
    monkeypatch.setattr(mod, "simulate", sim)
    monkeypatch.setattr(mod, "generate", gen)
    monkeypatch.setattr(mod, "compare", cmp)
    return SimpleNamespace(main=mod.main, simulate=sim, generate=gen, compare=cmp,
                           out=str(tmp_path), base=["--outdir", str(tmp_path)])


@pytest.mark.parametrize("argv", _empty("compare-only")[:2], ids=repr)
def test_compare_only_empty_reaches_compare_and_never_simulates(bench, argv):
    rc = bench.main(bench.base + argv)
    assert len(bench.compare.calls) == 1 and "" in bench.compare.calls[0][0], (
        "never reached compare() -- the empty path was skipped as if --compare-only were absent")
    assert bench.compare.returns == [2], bench.compare.returns
    assert bench.simulate.calls == [], "simulate() ran although --compare-only was given"
    assert rc == 2


@pytest.mark.parametrize("argv", _empty("inject"), ids=repr)
def test_inject_empty_is_refused_before_simulate(bench, argv):
    # `" "` is truthy: unrefused, it compiled -DINJECT_BUG_<PREFIX>_<space>
    _refuses(bench.main, bench.base + argv, simulate=bench.simulate)


def test_inject_omitted_still_simulates_clean_and_a_real_name_compiles_its_define(bench):
    assert bench.main(bench.base) == 2
    (args, kwargs), = bench.simulate.calls
    assert _defines((args, kwargs)) == [], _defines((args, kwargs))
    bench.simulate.calls.clear()
    assert bench.main(bench.base + ["--inject", "SOME_BUG"]) == 2
    (args, kwargs), = bench.simulate.calls
    injected = [d for d in _defines((args, kwargs)) if d.startswith("INJECT_BUG_")]
    assert len(injected) == 1 and injected[0].endswith("_SOME_BUG"), _defines((args, kwargs))


# ---------------------------------------------------------------------------
# verify_ctl.py: --inject
# ---------------------------------------------------------------------------
@pytest.fixture
def ctl(monkeypatch, tmp_path):
    sim, stim = Recorder(None), Recorder([])
    monkeypatch.setattr(verify_ctl, "simulate", sim)
    monkeypatch.setattr(verify_ctl, "stimulus", stim)
    monkeypatch.setattr(verify_ctl, "print_blindness", lambda *a, **k: None)
    return SimpleNamespace(main=verify_ctl.main, simulate=sim, stimulus=stim, out=str(tmp_path),
                           base=["--outdir", str(tmp_path)])


@pytest.mark.parametrize("argv", _empty("inject"), ids=repr)
def test_ctl_inject_empty_is_refused_before_simulate(ctl, argv):
    _refuses(ctl.main, ctl.base + argv, simulate=ctl.simulate)


def test_ctl_inject_omitted_still_simulates_clean_and_a_real_name_compiles_its_define(ctl):
    assert ctl.main(ctl.base) == 2
    (args, kwargs), = ctl.simulate.calls
    assert args[1] == [], args
    ctl.simulate.calls.clear()
    assert ctl.main(ctl.base + ["--inject", "SPI_ADDR7"]) == 2
    (args, kwargs), = ctl.simulate.calls
    assert args[1] == ["INJECT_BUG_SPI_ADDR7"], args


# ---------------------------------------------------------------------------
# verify_deadline.py: --inject, --mutant, --write-mutant, --analyse-capture
# ---------------------------------------------------------------------------
@pytest.fixture
def deadline(monkeypatch, tmp_path):
    spi, arty, ana = Recorder(None), Recorder(None), Recorder(None)
    mut = Recorder(str(tmp_path / "mutant"))
    monkeypatch.setattr(verify_deadline, "run_spi", spi)
    monkeypatch.setattr(verify_deadline, "run_arty", arty)
    monkeypatch.setattr(verify_deadline, "make_mutant", mut)
    monkeypatch.setattr(verify_deadline, "analyse_capture", ana)
    return SimpleNamespace(main=verify_deadline.main, run_spi=spi, run_arty=arty, make_mutant=mut,
                           analyse_capture=ana, out=str(tmp_path),
                           base=["--scenario", "stress-saw", "--outdir", str(tmp_path)])


@pytest.fixture
def record(tmp_path):
    """A run's own JSON, as --analyse-capture reads it: a valid one, so that in
    the empty-directory cases the ONLY fault is the empty --analyse-capture."""
    p = tmp_path / "record.json"
    p.write_text(json.dumps(dict(scenario="stress-saw", configuration=dict(PULSE2X=0, OSC2X=1, FILTER2X=1))))
    return str(p)


@pytest.mark.parametrize("argv", _empty("inject"), ids=repr)
@pytest.mark.parametrize("scenario", ["stress-saw", "arty-uart"])
def test_deadline_inject_empty_is_refused_before_either_runner(deadline, argv, scenario):
    _refuses(deadline.main, ["--scenario", scenario, "--outdir", deadline.out] + argv,
             run_spi=deadline.run_spi, run_arty=deadline.run_arty)


@pytest.mark.parametrize("argv", _empty("mutant"), ids=repr)
def test_deadline_mutant_empty_is_refused_before_make_mutant_and_run_spi(deadline, argv):
    _refuses(deadline.main, deadline.base + argv, make_mutant=deadline.make_mutant, run_spi=deadline.run_spi)


@pytest.mark.parametrize("argv", _empty("write-mutant"), ids=repr)
def test_deadline_write_mutant_empty_is_refused_and_names_its_option(deadline, argv, capsys):
    # with a scenario the defect ran the simulation; without one it refused
    # with "--scenario is required" -- exit 2 for a fault that is not that one
    for extra in ([], ["--scenario", "stress-saw"]):
        _refuses(deadline.main, extra + argv, make_mutant=deadline.make_mutant, run_spi=deadline.run_spi)
        assert "--write-mutant" in capsys.readouterr().err


@pytest.mark.parametrize("argv", _empty("analyse-capture"), ids=repr)
def test_deadline_analyse_capture_empty_is_refused_before_analyse_capture(deadline, record, argv, capsys):
    # os.path.abspath("") is the CWD: the defect re-judged the bench's own
    # directory (for " ") or, with the empty value skipped, RAN the scenario
    # given beside it -- so a scenario is given, to make that path visible
    _refuses(deadline.main, deadline.base + ["--record", record] + argv,
             analyse_capture=deadline.analyse_capture, run_spi=deadline.run_spi, run_arty=deadline.run_arty)
    assert "--analyse-capture" in capsys.readouterr().err


def test_deadline_omitted_options_still_run_spi_clean(deadline):
    assert deadline.main(deadline.base) == 2
    (args, kwargs), = deadline.run_spi.calls
    assert kwargs["inject"] is None and kwargs["rtl_dir"] is None
    assert deadline.make_mutant.calls == [] and deadline.run_arty.calls == []


def test_deadline_real_mutant_and_inject_reach_run_spi_intact(deadline):
    assert deadline.main(deadline.base + ["--mutant", "late:5", "--inject", "VOICE_LATE_DONE"]) == 2
    (margs, mkw), = deadline.make_mutant.calls
    assert margs[0] == "late:5" and margs[1] == os.path.abspath(deadline.out)
    (args, kwargs), = deadline.run_spi.calls
    assert kwargs["inject"] == "VOICE_LATE_DONE" and kwargs["rtl_dir"] == deadline.make_mutant.result


def test_deadline_write_mutant_real_spec_reaches_make_mutant_and_prints_its_path(deadline, capsys):
    assert deadline.main(["--write-mutant", "late:5", "--outdir", deadline.out]) == 0
    (margs, mkw), = deadline.make_mutant.calls
    assert margs[0] == "late:5"
    assert capsys.readouterr().out.strip().endswith(os.path.join("mutant", "voice_dp.v"))
    assert deadline.run_spi.calls == [] and deadline.run_arty.calls == []


def test_deadline_analyse_capture_real_dir_reaches_analyse_capture_and_never_simulates(deadline, record, tmp_path):
    assert deadline.main(["--analyse-capture", str(tmp_path), "--record", record]) == 2
    (args, kwargs), = deadline.analyse_capture.calls
    assert args[0] == os.path.abspath(str(tmp_path))
    assert deadline.run_spi.calls == [] and deadline.run_arty.calls == []


# ---------------------------------------------------------------------------
# The function boundary: run_spi has a caller outside main() (tools/deadline_binding_probe.py)
# ---------------------------------------------------------------------------
@pytest.fixture
def runners(monkeypatch, tmp_path):
    """The REAL run_spi / run_arty over stubbed I/O, so the defect's path (a
    clean simulation) can run to completion here without a simulator."""
    import verify_uart_bridge as vub
    import verify_synth_top as vst
    import contextlib
    vst_sim, vub_sim = Recorder(None), Recorder(None)
    monkeypatch.setattr(vst, "write_cmds", lambda *a, **k: None)
    monkeypatch.setattr(vst, "simulate", vst_sim)
    monkeypatch.setattr(vub, "simulate", vub_sim)
    monkeypatch.setattr(verify_deadline, "monitor_attached", lambda *a, **k: contextlib.nullcontext())
    monkeypatch.setattr(verify_deadline, "arty_items", lambda: ([], {}))
    return SimpleNamespace(vst=vst_sim, vub=vub_sim, out=str(tmp_path))


@pytest.mark.parametrize("inject", ["", " ", None], ids=repr)
def test_run_spi_refuses_an_empty_inject_itself_and_passes_presence_through(runners, inject):
    if inject is not None:
        with pytest.raises(SystemExit, match="REFUSED"):
            verify_deadline.run_spi("stress-saw", osc2x=True, filter2x=True, pulse2x=False,
                                    inject=inject, outdir=runners.out, short=False)
        assert runners.vst.calls == [], "compiled the stimulus although the inject was refused"
        return
    # `None` is presence-absent: the clean run, with no INJECT_BUG_ define
    assert verify_deadline.run_spi("stress-saw", osc2x=True, filter2x=True, pulse2x=False,
                                   inject=None, outdir=runners.out, short=False) is None
    (args, kwargs), = runners.vst.calls
    assert not [d for d in args[0] if d.startswith("INJECT_BUG_")], args


@pytest.mark.parametrize("inject", ["", " ", None], ids=repr)
def test_run_arty_refuses_an_empty_inject_itself_and_passes_presence_through(runners, inject):
    if inject is not None:
        with pytest.raises(SystemExit, match="REFUSED"):
            verify_deadline.run_arty(inject=inject, outdir=runners.out)
        assert runners.vub.calls == [], "compiled the image although the inject was refused"
        return
    assert verify_deadline.run_arty(inject=None, outdir=runners.out) is None
    (args, kwargs), = runners.vub.calls
    assert args[1] is None, args
