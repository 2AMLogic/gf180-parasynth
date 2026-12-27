#!/usr/bin/env python3
"""Controls for `tools/estimator_refusal_census.py` (#1782, #1925): the #1763
walk, committed, plus the rules that walk was blind to -- `Estimate.require()`,
one hop through a function that raises nothing itself, and (#1925) every
chain to a fixed point, with the NaN class reported apart.

Every planted shape is RUN before the census is asked about it. The planted
modules are real, importable Python, and each caller is started as a command
with an input that makes its estimator refuse: the interpreter then either
shows `audio_measure.InsufficientEvidence` or `audio_measure.NonFiniteAudio`
in an exit-1 traceback (ESCAPED) or the caller's own `REFUSED` line and exit
2 (HANDLED). The census row is held to that verdict, not to the rule that
produced it -- the hold the #1718 controls put on `refusal_sibling_scan` --
so a rule that misreads a shape cannot pass by agreeing with itself. What
escapes and is not a candidate is never dropped: it is classed where the
census says why (the NaN class), or named where it says what it cannot see
(an Estimate that arrives as a parameter).

THE #1925 CONTROL (rule 8) is `c_chain_two_hop` and `c_chain_two_hop_guarded`:
the same two-hop call, once under a Refused-only handler (ESCAPED, and a
candidate -- the one-hop census left it in "CHAINS BEYOND ONE HOP", which is
where the red run left it) and once under a handler naming the family
(HANDLED, not a candidate). Its adversary for the NaN class is `c_nan_mixed`:
a NaN site must not hide an evidence refusal beside it.

STARTED RED (docs/verification-rules.md rule 1). #1782: run against a stub
whose `Census` reported no origins, no rows and no blind spots, all 53
controls failed; the stub's run is recorded in the PR. #1925: the new
controls run against the one-hop census of `78874bcc` (`main` when #1925 was
built, the worktree's base) in a scratch tree -- 17 red where the fixed point
makes them green, recorded in the PR. Running the planted code before the census
existed was worth two fixes to the fixtures themselves -- one caller named
`refusal.Refused` without importing `refusal`, so its own handler raised a
NameError over the refusal it was written to catch; and the "guarded inside"
shape exits 0, not 2, because the callee absorbs its own refusal -- both
found by the interpreter, neither by reading; and #1925 added four more,
three of them EXPECTATIONS rather than rules, each found by running the
controls and none by reading: the `__main__` guard's call of `main()` becomes
a site at the fixed point (every planted module gained a `<module>` row); a
cycle's back-edge is listed among its members' edges (`ping` -> `pong` when
`pong` is itself an origin); and a one-hop origin's `through` grows by every
chain edge the tree always held (`tone_project` -> `tone_amplitude` ->
`_as_float`, which #1782's table of edges did not show because nothing
followed it). The fourth was a fixture: the cycle first seeded itself with a
DIRECT origin, `am.plateau_db(...)`, which the #1763 walk sees -- so the
module was a real candidate under `--rules direct` and broke the walk's
parity; it is seeded with the one-hop `corner_from_curve` now. The
frozen-tree controls read `origin/main` as it stood when #1782 was filed
straight out of git, so the known escape is shown absent under the old rules
and present under the new ones on the bytes that had it -- the way
`fpga/test_verify_xdc_binding.py` reads `383f10b^` -- and they skip VISIBLY,
naming the commit, in a clone without the object.
"""
from __future__ import annotations

import ast
import contextlib
import json
import os
import pathlib
import signal
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import estimator_refusal_census as erc                  # noqa: E402
import refusal_sibling_scan as rss                      # noqa: E402

OK, REFUSED = 0, 2

#: `origin/main` when #1782's edges were verified: `tools/f1_level_capture.py`
#: calls `reference_rigs.SurgeRig.tone_project` under no handler in it
PINNED_ESCAPE_TREE = "0314839944a59674220703ba056341f5a5c6b677"
#: the tree #1763's ten-row table was read from. "#1751 applied" was a
#: commit of its own then, so `tools/probes/rs_mode_drive.py` is an eleventh
#: shape row on this tree and in no table
PINNED_1763_TREE = "e26d7f29e8248da46bdccb68c7defd6dde0b7943"

# ---------------------------------------------------------------------------
# the planted tree: an estimator module that refuses, a rig module that
# reaches it two ways, the common refusal base and a `require` that is not an
# estimator's. Pure Python on purpose -- these are imported and run.
# ---------------------------------------------------------------------------

REFUSAL = '''
class Refused(Exception):
    pass
'''

REQUIRE_RAISING = '''    def require(self, what=""):
        if not self.ok or self.value is None:
            raise InsufficientEvidence(
                f"{what or 'estimate'}: insufficient evidence -- {self.reason}")
        return float(self.value)
'''

REQUIRE_QUIET = '''    def require(self, what=""):
        return float(self.value or 0.0)
'''

AUDIO_MEASURE = '''
class InsufficientEvidence(AssertionError):
    """An estimator was asked for a number it cannot honestly supply."""


class NonFiniteAudio(InsufficientEvidence):
    pass


class Estimate:
    def __init__(self, value=None, ok=True, reason="", detail=None):
        self.value, self.ok, self.reason = value, ok, reason
        self.detail = detail or {}

''' + REQUIRE_RAISING + '''

def _fail(reason, **detail):
    return Estimate(None, False, reason, detail)


def is_silent(x):
    return not x or max(abs(v) for v in x) <= 1e-9


def plateau_db(freqs, gain_db, band) -> float:
    sel = [g for f, g in zip(freqs, gain_db) if band[0] <= f <= band[1]]
    if not sel:
        raise InsufficientEvidence("plateau_db: no measured points in the reference band")
    sel.sort()
    return sel[len(sel) // 2]


def corner_from_curve(freqs, gain_db, *, ref_band=None) -> Estimate:
    ref = plateau_db(freqs, gain_db, ref_band or (freqs[0], freqs[0] * 2.0))
    return Estimate(ref)


def guarded_plateau(freqs, gain_db, band) -> Estimate:
    try:
        return Estimate(plateau_db(freqs, gain_db, band))
    except InsufficientEvidence as e:
        return _fail(str(e))


def cycle_average(x, f0, sr=48000, *, n=1024):
    if is_silent(x):
        raise InsufficientEvidence("cycle_average: silent")
    return x[:n], 0.0


def harmonic_signature(x, sr=48000, *, f0=None) -> dict:
    if len(x) < 8:
        raise InsufficientEvidence("harmonic_signature: too few samples")
    return {"f0": f0}


def waveform_id(x, f0, sr=48000, *, kmax=9):
    det = {"f0": float(f0)}
    try:
        cyc, jit = cycle_average(x, f0, sr)
    except InsufficientEvidence as e:
        return ("refused", str(e), det)
    det["signature"] = harmonic_signature(x, sr, f0=f0)
    return ("named", "saw", det)


def tone_amplitude(x, hz, sr=48000) -> Estimate:
    if is_silent(x):
        return _fail("silent")
    return Estimate(1.0)


def rms(x) -> float:
    return 0.5


def require_finite(x, what="the signal"):
    """The NaN boundary of the real module, in miniature: the one def here
    that raises `NonFiniteAudio`."""
    if any(v != v for v in x):
        raise NonFiniteAudio(f"{what}: non-finite samples")
    return x


def _as_float(x, *, finite=True, what="the signal"):
    return require_finite([float(v) for v in x], what)


def band_energy(x, band=(0.0, 24000.0)) -> float:
    """Two hops from `require_finite`, as every estimator that ingests through
    `_as_float` is."""
    y = _as_float(x, what="band_energy")
    return float(sum(v * v for v in y))


NOTED = []


def rethrown_plateau(freqs, gain_db, band) -> float:
    """Notes the exception, then puts it back: the handler catches and is no
    guard at all (the `r0_capture._write_atomic` shape)."""
    try:
        return plateau_db(freqs, gain_db, band)
    except Exception as exc:
        NOTED.append(type(exc).__name__)
        raise
'''

REFERENCE_RIGS = '''
import audio_measure as am


class Rig:
    name = "rig"


class ProbedRig(Rig):
    """An `__init__` with a real edge to a refusal: the seed that, at a fixed
    point, a by-NAME credit of every `super().__init__` would grow into a
    site in every `class Refused(Exception)` of the tree."""
    def __init__(self, amp):
        self.levels = [am.tone_amplitude([0.0] * 4, 440.0).require("init probe 440 Hz")]
        self.amp = amp


class OurLadder(Rig):
    def tone_gain_db(self, freqs, cut, res, amp):
        out = []
        for f in freqs:
            a = am.tone_amplitude(cut, f).require(f"ours probe {f:.0f} Hz")
            out.append(a / amp)
        return out


class SurgeRig(Rig):
    @staticmethod
    def tone_project(y, parts, amp, name="tone"):
        out = []
        for i0, nw, f in parts:
            a = am.tone_amplitude(y[i0: i0 + nw], f).require(f"{name} probe {f:.0f} Hz")
            out.append(a / amp)
        return out

    @staticmethod
    def tone_gain_db(freqs, cut, res, amp):
        return SurgeRig.tone_project(cut, [(0, 4, f) for f in freqs], amp, "surge")

    def curve(self, freqs, cut, res, amp):
        return self.tone_project(cut, [(0, 4, f) for f in freqs], amp, self.name)
'''

RIG_QUALIFICATION = '''
import refusal


class RigRefusal(refusal.Refused):
    pass


class Qualification:
    qualified = False

    def require(self):
        """Return self when qualified; otherwise REFUSE -- a `require` that is
        not an estimator's (the name #1782's collision control plants)."""
        if self.qualified:
            return self
        raise RigRefusal("rig not qualified")
'''

CALLER = '''\
import sys
{imports}

{setup}
def {fn}({args}):
{body}
def main():
    try:
        {call}
    except {handler} as e:
        print(f"REFUSED  {{e}}")
        return 2
    return 0

if __name__ == "__main__":
    sys.exit(main())
'''

SILENT = "[0.0] * 16"
REFUSED_ONLY = "refusal.Refused"
CURVE = "[100.0, 200.0], [0.0, -1.0], ref_band=(1000.0, 2000.0)"
REQUIRE_TONE = f"am.tone_amplitude({SILENT}, 440.0).require('probe 440 Hz')"


def _c(imports="", setup="", fn="measure", args="", body="", call=None, handler=REFUSED_ONLY):
    body = "".join(f"    {ln}\n" for ln in body.strip("\n").split("\n") if ln)
    return CALLER.format(imports=imports, setup=setup, fn=fn, args=args, body=body,
                         call=call or f"{fn}()", handler=handler)


#: name -> source: one planted caller per shape
PLANTED = {
    # the three controls #1782's acceptance criteria name
    "c_require_unguarded": _c("import audio_measure as am", body=REQUIRE_TONE),
    "c_require_guarded": _c("import audio_measure as am\nimport refusal", body=REQUIRE_TONE,
                            handler="(refusal.Refused, am.InsufficientEvidence)"),
    "c_require_other_object": _c("import refusal\nimport rig_qualification as rq",
                                 args="q", body="return q.require()",
                                 call="measure(rq.Qualification())"),
    # Rule 2: one hop through a function that raises nothing itself
    "c_corner_one_hop": _c("import audio_measure as am",
                           body=f"return am.corner_from_curve({CURVE})"),
    "c_waveform_one_hop": _c("import audio_measure as am",
                             body="return am.waveform_id([1.0] * 4, 440.0)"),
    "c_guarded_edge": _c("import audio_measure as am",
                         body="return am.guarded_plateau([100.0, 200.0], [0.0, -1.0], "
                              "(1000.0, 2000.0))"),
    "c_reraised_origin": _c("import audio_measure as am",
                            body="return am.rethrown_plateau([100.0, 200.0], [0.0, -1.0], (1000.0, 2000.0))"),
    # a boundary handler that catches the family and puts it back: the
    # #1763 walk read `except Exception` as covering (`fpga/play_song.py`)
    "c_reraising_handler": f"""import sys
import audio_measure as am
import refusal


def measure():
    return am.plateau_db([100.0, 200.0], [0.0, -1.0], (1000.0, 2000.0))


def main():
    try:
        measure()
    except refusal.Refused as e:
        print(f"REFUSED  {{e}}")
        return 2
    except Exception as exc:
        print(f"noted {{type(exc).__name__}}")
        raise
    return 0


if __name__ == "__main__":
    sys.exit(main())
""",
    "c_raise_of_the_caught_name": f"""import sys
import audio_measure as am


def measure():
    return am.plateau_db([100.0, 200.0], [0.0, -1.0], (1000.0, 2000.0))


def main():
    try:
        measure()
    except am.InsufficientEvidence as e:
        print("noted")
        raise e
    return 0


if __name__ == "__main__":
    sys.exit(main())
""",
    # a handler that raises a NEW exception stops the family: a library, not run
    "c_converting_handler": """import audio_measure as am
import refusal


def level(y, band):
    try:
        return am.plateau_db(y, y, band)
    except am.InsufficientEvidence as e:
        raise refusal.Refused(f"no plateau: {e}") from e
""",
    # the known escape in its own shape: a function-local import and a
    # class's static method, under a Refused-only handler at the boundary
    "c_known_escape": _c(
        "import refusal", fn="capture_curve",
        body="import reference_rigs as rr\n"
             f"return rr.SurgeRig.tone_project({SILENT}, [(0, 4, 40.0)], 0.25, "
             "'open20k/a0.2500/take1')"),
    "c_untyped_receiver": _c(
        "import reference_rigs as rr",
        body="dev = rr.OurLadder()\n"
             "return dev.tone_gain_db([440.0, 880.0], [0.0] * 16, 0.7, 0.1)"),
    # what a guard has to name
    "c_assertion_handler": _c("import audio_measure as am", body=REQUIRE_TONE,
                              handler="AssertionError"),
    "c_exception_handler": _c("import audio_measure as am", body=REQUIRE_TONE, handler="Exception"),
    "c_subclass_only_handler": _c("import audio_measure as am", body=REQUIRE_TONE,
                                  handler="am.NonFiniteAudio"),
    "c_alias_handler": _c("import audio_measure as am",
                          setup="IE = am.InsufficientEvidence",
                          body=REQUIRE_TONE, handler="IE"),
    # the ways an Estimate and an estimator are spelled
    "c_reexport_require": _c(
        "import reference_rigs as rr",
        body=f"return rr.am.tone_amplitude({SILENT}, 440.0).require('ring')"),
    "c_assigned_name_require": _c(
        "import audio_measure as am",
        body=f"e = am.tone_amplitude({SILENT}, 440.0)\nreturn e.require('probe 440 Hz')"),
    "c_from_import_alias": _c("from audio_measure import tone_amplitude as tone",
                              body=f"return tone({SILENT}, 440.0).require('probe 440 Hz')"),
    "c_module_alias": _c("import audio_measure as AM",
                         body=f"return AM.corner_from_curve({CURVE})"),
    # positive typing: a `.require()` after a call into the estimator module
    # is not enough -- `rms` returns a float, so this is an AttributeError
    "c_non_estimate_require": _c("import audio_measure as am",
                                 body="return am.rms([1.0] * 16).require('level')"),
    # a library with the call and no handler of any kind is not the shape:
    # #1763's criterion is a Refused-only boundary, and this has none
    "c_library_no_handler": "import audio_measure as am\n\n\ndef level(y):\n"
                            "    return am.tone_amplitude(y, 440.0).require('level')\n",
    # the remaining stated blind spot: it escapes, and the census must say so
    "c_parameter_require": _c("import audio_measure as am", fn="use", args="est",
                              setup=f"def give():\n    return am.tone_amplitude({SILENT}, 440.0)\n",
                              body="return est.require('passed in')", call="use(give())"),
    # Rule 3 (#1925): the chain to a fixed point. The two-hop shape under a
    # Refused-only handler ESCAPES and must be a candidate (rule 8's control:
    # red on the one-hop census, which left it in no list but "blind"); the
    # same module with a handler that catches the refusal must not be
    "c_chain_two_hop": _c("import reference_rigs as rr\nimport refusal",
                           body="return rr.SurgeRig.tone_gain_db([440.0], [0.0] * 16, "
                                "0.7, 0.1)"),
    "c_chain_two_hop_guarded": _c(
        "import reference_rigs as rr\nimport audio_measure as am\nimport refusal",
        body="return rr.SurgeRig.tone_gain_db([440.0], [0.0] * 16, 0.7, 0.1)",
        handler="(refusal.Refused, am.InsufficientEvidence)"),
    # a chain through a guarded edge stops there: the callee absorbs the
    # refusal, so its own caller reaches no origin and the module has no site
    "c_guarded_chain": f"""import sys
import reference_rigs as rr
import audio_measure as am
import refusal


def measure():
    try:
        return rr.SurgeRig.tone_gain_db([440.0], [0.0] * 16, 0.7, 0.1)
    except am.InsufficientEvidence:
        return []


def main():
    try:
        measure()
    except refusal.Refused as e:
        print(f"REFUSED  {{e}}")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
""",
    # a cycle terminates: `pong` -> `ping` -> `pong` bottoms out in a ONE-HOP
    # origin (`corner_from_curve`, which the #1763 walk cannot see, so this
    # module stays no candidate under `--rules direct`), so every def on it is
    # an origin and `main`'s call is three hops out, by the shortest chain and
    # not the one round the loop; `loop_a`/`loop_b` cycle with nothing seeding
    # them and are nothing
    "c_cycle": f"""import sys
import audio_measure as am
import refusal


def ping(n, freqs, gain):
    if n <= 0:
        return am.corner_from_curve(freqs, gain, ref_band=(1000.0, 2000.0))
    return pong(n - 1, freqs, gain)


def pong(n, freqs, gain):
    return ping(n, freqs, gain)


def loop_a(n):
    return loop_b(n)


def loop_b(n):
    return loop_a(n)


def main():
    try:
        pong(2, [100.0, 200.0], [0.0, -1.0])
    except refusal.Refused as e:
        print(f"REFUSED  {{e}}")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
""",
    # the NaN class: a chain that ends at `require_finite` can raise
    # `NonFiniteAudio` alone. It ESCAPES a Refused-only handler exactly as an
    # evidence refusal does, and is reported apart, not as a candidate row
    "c_nan_two_hop": _c("import audio_measure as am",
                         body="return am.band_energy([float('nan')] * 8)"),
    "c_nan_guarded": _c("import audio_measure as am\nimport refusal",
                         body="return am.band_energy([float('nan')] * 8)",
                         handler="(refusal.Refused, am.InsufficientEvidence)"),
    # the adversary for the class (rule 8): a NaN site does not hide an
    # evidence refusal in the same module -- this one raises InsufficientEvidence
    "c_nan_mixed": _c("import audio_measure as am",
                       body="am.band_energy([1.0] * 8)\n"
                            f"return am.tone_amplitude({SILENT}, 440.0).require('probe 440 Hz')"),
    # `super().m(...)` is read precisely, never credited by method name: a
    # `super().__init__` on a base the AST can name (here `refusal.Refused`,
    # which defines no `__init__`) reaches nothing, though `ProbedRig.__init__`
    # elsewhere in the tree is an origin. Credited by name, this module would
    # be a candidate four hops from a refusal; the interpreter says HANDLED
    "c_super_init": """import sys
import refusal


class Failure(refusal.Refused):
    def __init__(self, msg):
        super().__init__(msg)


def main():
    try:
        raise Failure("nothing measured")
    except refusal.Refused as e:
        print(f"REFUSED  {e}")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
""",
    # ...and on a base that IS an origin, the precise reading finds it
    "c_super_resolved": """import sys
import reference_rigs as rr
import refusal


class MyRig(rr.ProbedRig):
    def __init__(self, amp):
        super().__init__(amp)


def main():
    try:
        MyRig(0.1)
    except refusal.Refused as e:
        print(f"REFUSED  {e}")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
""",
}

#: what the interpreter does with each planted caller and what the census must
#: say: (escapes, a candidate under the #1763 rules, a candidate under all
#: rules, how the site is resolved, which rule carries it[, the def the site
#: is written in, when how+via alone match more than one]). `True` escapes as
#: an exit-1 traceback; `False` is handled at the boundary (exit 2, REFUSED);
#: `"RETURNED"` never raises, the callee having absorbed its own refusal
#: (exit 0); `"AttributeError"` is not a refusal at all; `None` marks a
#: library that is not run.
SHAPES = {
    "c_require_unguarded": (True, False, True, "estimate", "require"),
    "c_require_guarded": (False, False, False, None, None),
    "c_require_other_object": (False, False, False, None, None),
    "c_corner_one_hop": (True, False, True, "import", "one-hop"),
    "c_waveform_one_hop": (True, False, True, "import", "one-hop"),
    "c_guarded_edge": ("RETURNED", False, False, None, None),
    "c_reraised_origin": (True, False, True, "import", "one-hop"),
    "c_reraising_handler": (True, False, True, "import", "direct"),
    "c_raise_of_the_caught_name": (True, False, True, "import", "direct"),
    "c_converting_handler": (None, False, False, None, None),
    "c_known_escape": (True, False, True, "class", "one-hop"),
    "c_untyped_receiver": (True, False, True, "untyped-receiver", "one-hop"),
    "c_assertion_handler": (False, False, False, None, None),
    "c_exception_handler": (False, False, False, None, None),
    "c_subclass_only_handler": (True, False, True, "estimate", "require"),
    "c_alias_handler": (False, False, False, None, None),
    "c_reexport_require": (True, False, True, "estimate", "require"),
    "c_assigned_name_require": (True, False, True, "estimate", "require"),
    "c_from_import_alias": (True, False, True, "estimate", "require"),
    "c_module_alias": (True, False, True, "import", "one-hop"),
    "c_non_estimate_require": ("AttributeError", False, False, None, None),
    "c_library_no_handler": (None, False, False, None, None),
    "c_parameter_require": (True, False, False, None, None),
    # #1925: the two-hop chain is a candidate at the fixed point; its guarded
    # twin and the NaN-only shapes are not, each for its own stated reason
    "c_chain_two_hop": (True, False, True, "class", "chain"),
    "c_chain_two_hop_guarded": (False, False, False, None, None),
    "c_guarded_chain": ("RETURNED", False, False, None, None),
    "c_cycle": (True, False, True, "local", "chain", "main"),
    "c_nan_two_hop": (True, False, False, None, None),
    "c_nan_guarded": (False, False, False, None, None),
    "c_nan_mixed": (True, False, True, "estimate", "require"),
    # `super().m()` is read precisely, not credited by method name
    "c_super_init": (False, False, False, None, None),
    "c_super_resolved": (True, False, True, "super", "one-hop"),
}

BASE = {"refusal": REFUSAL, "audio_measure": AUDIO_MEASURE, "reference_rigs": REFERENCE_RIGS,
        "rig_qualification": RIG_QUALIFICATION}


def _plant(tmp_path: pathlib.Path, replace: dict[str, str] | None = None,
           without=()) -> dict[str, pathlib.Path]:
    """Write the planted tree and return its modules by name."""
    src = {**BASE, **PLANTED, **(replace or {})}
    out = {}
    for name, body in src.items():
        if name in without:
            continue
        p = tmp_path / f"{name}.py"
        p.write_text(body)
        out[name] = p
    return out


def _line(src: str, needle: str, exact: bool = False) -> int:
    """The 1-based line `needle` first appears on -- or, with `exact`, equals
    once stripped (a bare `raise` is a substring of every other one)."""
    hits = [i for i, ln in enumerate(src.split("\n"), 1)
            if (ln.strip() == needle if exact else needle in ln)]
    assert hits, needle
    return hits[0]


def _row(census, name):
    rows = [r for r in census.rows if r["path"] == f"{name}.py"]
    assert len(rows) == 1, (name, [r["path"] for r in census.rows])
    return rows[0]


def _site(census, name, **match):
    """The one site of the module's row whose fields equal `match`. A module
    that reaches an estimator through a function of its own has two sites --
    the function's call, and `main`'s call of that function, itself one hop
    from the refusal -- so a control names the one it is about."""
    row = _row(census, name)
    sites = [s for s in row["sites"] if all(s[k] == v for k, v in match.items())]
    assert len(sites) == 1, (name, match, row["sites"])
    return sites[0]


def _listed(census, name):
    return _row(census, name)["candidate"]


def _verdict(tree: pathlib.Path, name: str) -> str:
    """What the interpreter does with a planted caller run as a command. A
    `NonFiniteAudio` leaving is an escape exactly as an `InsufficientEvidence`
    is: the traceback names the subclass alone."""
    r = subprocess.run([sys.executable, f"{name}.py"], cwd=tree, capture_output=True,
                       text=True, timeout=120)
    err = r.stderr
    escaped = ("audio_measure.InsufficientEvidence", "audio_measure.NonFiniteAudio")
    if r.returncode == 1 and "Traceback" in err and any(c in err for c in escaped):
        return "ESCAPED"
    if r.returncode == OK and not err.strip():
        return "RETURNED"
    if r.returncode == 1 and "AttributeError" in err:
        return "AttributeError"
    if r.returncode == REFUSED and "REFUSED" in r.stdout:
        return "HANDLED"
    return f"OTHER exit={r.returncode} {err.strip()[-160:]}"


def _pair(files, rules=("direct", "transitive")):
    """A tree read under each rule set from ONE parse of it: the real tree
    costs more to index than to read."""
    index = rss.build_index(files)
    return tuple(erc.Census(files, rules=r, index=index) for r in rules)


@contextlib.contextmanager
def _alarm(seconds: int):
    """RED, not slow (#1925): a read that does not answer within `seconds`
    raises. The origin pass iterates to a fixed point, and one that did not
    converge would hang every control at once with nothing to show. Where the
    platform has no alarm the read is unbounded, as it was."""
    if not hasattr(signal, "SIGALRM"):
        yield
        return

    def fire(*_):
        raise TimeoutError(f"the census did not answer within {seconds}s: "
                           "a fixed point that does not converge?")
    was = signal.signal(signal.SIGALRM, fire)
    signal.alarm(seconds)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, was)


def _read_at(tree: pathlib.Path, files, rules=("direct", "transitive")):
    """`Census` records each path relative to `erc.ROOT` as it is built; name
    the tree for exactly that long, and no longer -- a fixture that moved
    `ROOT` for its whole life would hand every later test a tree that is not
    the repository's -- so a planted or frozen row's `path` is tree-relative
    exactly as it is repo-relative in a real run."""
    root, erc.ROOT = erc.ROOT, tree
    try:
        with _alarm(600):
            return _pair(files, rules)
    finally:
        erc.ROOT = root


@pytest.fixture(scope="module")
def planted(tmp_path_factory):
    tree = tmp_path_factory.mktemp("planted")
    old, new = _read_at(tree, list(_plant(tree).values()))
    return tree, old, new


@pytest.mark.parametrize("name", sorted(SHAPES))
def test_each_planted_shape_runs_and_the_census_row_agrees_with_the_interpreter(planted, name):
    tree, old, new = planted
    escapes, old_listed, new_listed, how, via, *rest = SHAPES[name]
    if escapes is True:
        assert _verdict(tree, name) == "ESCAPED", name
    elif escapes is False:
        assert _verdict(tree, name) == "HANDLED", name
    elif escapes == "AttributeError":
        assert _verdict(tree, name) == "AttributeError", name
    elif escapes == "RETURNED":
        assert _verdict(tree, name) == "RETURNED", name
    assert _listed(old, name) is old_listed, (name, "old rules", _row(old, name))
    assert _listed(new, name) is new_listed, (name, "new rules", _row(new, name))
    if new_listed:
        # at the fixed point a module reaching an origin through its own
        # `main` has a site at the `__main__` guard too: `main` is an origin
        site = _site(new, name, **({"fn": rest[0]} if rest else {}), how=how, via=via)
    # what ESCAPES and is not a candidate is never dropped silently: it is
    # named where the census says what it cannot see, or classed where it says
    # why it is not a candidate row (the NaN class, #1925)
    if escapes is True and not new_listed:
        blind = new.to_json()["blind"]
        unattributed = [u for u in blind["unresolved_requires"] if u["path"] == f"{name}.py"]
        assert unattributed or _row(new, name)["nan_class"], (
            name, "an escape the census neither lists, classes nor declares blind to")


# --- the three controls the acceptance criteria name ------------------------

def test_control_an_unguarded_require_under_a_refused_only_handler_is_listed(planted):
    """AC: "a synthetic module with an unguarded `.require()` under a
    `Refused`-only handler must be listed"."""
    _, old, new = planted
    src = PLANTED["c_require_unguarded"]
    row = _row(new, "c_require_unguarded")
    assert row["candidate"] and row["printed"] and not row["is_test"]
    assert row["refused_handlers"] == [
        f"{_line(src, 'except refusal.Refused')}:refusal.Refused"], row
    assert row["family_handlers"] == []
    site = _site(new, "c_require_unguarded", via="require")
    assert (site["line"], site["fn"], site["guarded"]) == (
        _line(src, ".require("), "measure", False), site
    assert site["callees"] == ["audio_measure.Estimate.require"], site
    # and the #1763 walk never saw it: `.require()` is a method
    assert _row(old, "c_require_unguarded")["sites"] == []


def test_control_the_same_require_under_an_insufficient_evidence_handler_is_not(planted):
    """AC: "the same with `except AM.InsufficientEvidence` must not"."""
    _, _, new = planted
    src = PLANTED["c_require_guarded"]
    row = _row(new, "c_require_guarded")
    assert not row["candidate"]
    assert row["family_handlers"] == [
        f"{_line(src, 'except (')}:(refusal.Refused, am.InsufficientEvidence)"], row
    # the guard is lexical: `main()`'s try wraps its call of `measure()`, and
    # the `.require()` inside `measure` carries no try of its own
    assert _site(new, "c_require_guarded", how="local")["guarded"] is True, row
    assert _site(new, "c_require_guarded", via="require")["guarded"] is False, row


def test_control_a_require_on_an_object_that_is_not_an_estimate_is_not_listed(planted):
    """AC: "a `.require()` on a non-`audio_measure` object must not (name
    collision)". `rig_qualification.Qualification.require` raises a
    `RigRefusal`, which the Refused handler catches (the interpreter says
    HANDLED), so listing the module would be a false candidate."""
    _, _, new = planted
    row = _row(new, "c_require_other_object")
    assert row["sites"] == [] and not row["candidate"], row
    # and the site is not dropped: it is declared unattributed
    un = [u for u in new.unresolved_requires if u["path"] == "c_require_other_object.py"]
    assert [(u["line"], u["fn"], u["receiver"]) for u in un] == [
        (_line(PLANTED["c_require_other_object"], "q.require()"), "measure", "q")], (
        new.unresolved_requires)


# --- Rule 2: one hop, and the per-callee note -------------------------------

def test_one_hop_through_a_function_that_raises_nothing_itself_is_an_origin(planted):
    _, old, new = planted
    assert "audio_measure.corner_from_curve" not in old.direct
    assert "audio_measure.corner_from_curve" not in new.direct
    edges = new.one_hop["audio_measure.corner_from_curve"]
    assert [(e["kind"], e["callee"], e["guarded"], e["line"]) for e in edges] == [
        ("direct", "audio_measure.plateau_db", False,
         _line(AUDIO_MEASURE, "ref = plateau_db("))], edges
    site = _site(new, "c_corner_one_hop", how="import")
    assert (site["via"], site["through"]) == ("one-hop", ["audio_measure.plateau_db"]), site
    # start red: the #1763 walk did not list this module, and the estimator
    # still escapes it (the interpreter's verdict, above)
    assert not _listed(old, "c_corner_one_hop")


def test_a_guarded_edge_is_noted_per_callee_and_does_not_hide_the_unguarded_one(planted):
    """AC: "a per-callee note when the caller guards the edge
    (`waveform_id`/`cycle_average`)". `waveform_id` guards `cycle_average`
    and does not guard `harmonic_signature`; both edges are reported, each
    with its own guard state."""
    _, _, new = planted
    edges = new.one_hop["audio_measure.waveform_id"]
    assert {e["callee"]: e["guarded"] for e in edges} == {
        "audio_measure.cycle_average": True, "audio_measure.harmonic_signature": False}, edges
    assert _site(new, "c_waveform_one_hop", how="import")["through"] == [
        "audio_measure.cycle_average [guarded]", "audio_measure.harmonic_signature"]


def test_a_function_whose_only_raising_edge_is_guarded_is_not_an_origin(planted):
    _, _, new = planted
    assert "audio_measure.guarded_plateau" not in new.one_hop
    assert "audio_measure.guarded_plateau" not in new.direct
    edges = new.guarded_only["audio_measure.guarded_plateau"]
    assert [(e["kind"], e["callee"], e["guarded"]) for e in edges] == [
        ("direct", "audio_measure.plateau_db", True)], edges
    row = _row(new, "c_guarded_edge")
    assert row["sites"] == [] and not row["candidate"], row


def test_a_handler_that_puts_the_exception_back_is_no_guard_so_its_edge_is_unguarded(planted):
    """`rethrown_plateau` catches `Exception` and raises again. Its edge to
    `plateau_db` is therefore not guarded and it is a one-hop origin -- not a
    direct one: a bare `raise` names nothing, and whether it lets the family
    out is a question about the try it sits under. (Counting every bare
    `raise` under a broad handler as an origin made `r0_capture._write_atomic`
    one; its try body cannot raise the family at all.)"""
    _, old, new = planted
    for table in (old.direct, new.direct):
        assert "audio_measure.rethrown_plateau" not in table
    assert "audio_measure.rethrown_plateau" not in new.guarded_only
    assert [(e["kind"], e["callee"], e["guarded"]) for e in new.one_hop["audio_measure.rethrown_plateau"]] == [
        ("direct", "audio_measure.plateau_db", False)]
    site = _site(new, "c_reraised_origin", how="import")
    assert (site["via"], site["through"]) == ("one-hop", ["audio_measure.plateau_db"]), site
    assert not _listed(old, "c_reraised_origin")


def test_a_boundary_handler_that_raises_again_does_not_cover_and_the_walk_never_saw_it(planted):
    """`except Exception as exc: ...; raise` catches the family and puts it
    back: the interpreter shows the refusal leaving `main()`. The #1763 walk
    read a handler by NAME, so under `--rules direct` this module is covered
    and in no table; under the default rules it is a candidate, and the row
    says why."""
    _, old, new = planted
    src = PLANTED["c_reraising_handler"]
    assert not _listed(old, "c_reraising_handler")
    assert _row(old, "c_reraising_handler")["walk"] is True
    row = _row(new, "c_reraising_handler")
    assert row["candidate"] and row["new"] and row["family_handlers"] == [], row
    assert row["reraising_handlers"] == [f"{_line(src, 'except Exception as exc')}:Exception"], row


def test_a_raise_of_the_caught_name_is_a_reraise_and_a_new_exception_is_not(planted):
    """`raise e` for the exception the handler bound puts it back; `raise
    Refused(...) from e` raises something else and stops the family."""
    _, _, new = planted
    row = _row(new, "c_raise_of_the_caught_name")
    src = PLANTED["c_raise_of_the_caught_name"]
    assert row["candidate"] and row["reraising_handlers"] == [
        f"{_line(src, 'except am.InsufficientEvidence as e')}:am.InsufficientEvidence"], row
    converted = _row(new, "c_converting_handler")
    src = PLANTED["c_converting_handler"]
    assert converted["reraising_handlers"] == [] and converted["family_handlers"] == [
        f"{_line(src, 'except am.InsufficientEvidence as e')}:am.InsufficientEvidence"], converted


def test_a_chain_beyond_one_hop_is_an_origin_at_the_fixed_point_and_its_caller_is_listed(planted):
    """THE #1925 CONTROL (rule 8, started red). `SurgeRig.tone_gain_db` calls
    `SurgeRig.tone_project` and `SurgeRig.curve` calls `self.tone_project`, a
    one-hop origin, which calls `Estimate.require`: two hops. The interpreter
    shows the caller escaping as an exit-1 traceback, and the one-hop census
    left it in no list but "CHAINS BEYOND ONE HOP". At the fixed point each
    is an origin two hops out, and the module is a candidate."""
    _, old, new = planted
    src = PLANTED["c_chain_two_hop"]
    for chain in ("reference_rigs.SurgeRig.tone_gain_db", "reference_rigs.SurgeRig.curve"):
        assert chain not in new.one_hop and chain not in new.direct, chain
        edges = new.chains[chain]
        assert [(e["kind"], e["callee"], e["guarded"]) for e in edges] == [
            ("chain", "reference_rigs.SurgeRig.tone_project", False)], edges
        assert new.hops[chain] == 2 and new.to_json()["origins"]["terminals"][chain] == [
            "audio_measure.Estimate.require"]
    assert not _listed(old, "c_chain_two_hop")
    row = _row(new, "c_chain_two_hop")
    assert row["candidate"] and row["new"] and row["family_handlers"] == [], row
    site = _site(new, "c_chain_two_hop", how="class", via="chain")
    assert (site["line"], site["fn"], site["callees"], site["hops"]) == (
        _line(src, "rr.SurgeRig.tone_gain_db("), "measure",
        ["reference_rigs.SurgeRig.tone_gain_db"], 2), site
    assert site["through"] == ["reference_rigs.SurgeRig.tone_project"], site
    assert site["ends"] == ["audio_measure.Estimate.require"], site
    # and `main`'s call of `measure` is itself a site: `measure` is now an
    # origin three hops out, which is what a fixed point means
    outer = _site(new, "c_chain_two_hop", how="local", via="chain", fn="main")
    assert (outer["callees"], outer["hops"], outer["through"]) == (
        ["c_chain_two_hop.measure"], 3, ["reference_rigs.SurgeRig.tone_gain_db"]), outer


def test_the_same_chain_module_with_a_handler_that_catches_the_refusal_is_not_listed(planted):
    """The other half of the rule-8 control: the identical two-hop call under
    a handler naming the family is HANDLED by the interpreter and is not a
    candidate -- the chain is reached, and stopped at the boundary."""
    _, _, new = planted
    row = _row(new, "c_chain_two_hop_guarded")
    src = PLANTED["c_chain_two_hop_guarded"]
    assert not row["candidate"] and not row["nan_class"], row
    assert row["family_handlers"] == [
        f"{_line(src, 'except (')}:(refusal.Refused, am.InsufficientEvidence)"], row
    assert _site(new, "c_chain_two_hop_guarded", how="class", via="chain")["hops"] == 2


def test_a_chain_through_a_guarded_edge_stops_there(planted):
    """`measure` calls the two-hop origin under a try that stops the family:
    the refusal ends inside it (the interpreter: RETURNED), `measure` is not
    an origin, `main`'s call of `measure` reaches nothing, and the module's
    one site is that guarded call. A guarded edge transmits neither
    origin-ness nor a class."""
    _, _, new = planted
    assert ("c_guarded_chain.measure" not in new.one_hop
            and "c_guarded_chain.measure" not in new.chains)
    edges = new.guarded_only["c_guarded_chain.measure"]
    assert [(e["kind"], e["callee"], e["guarded"]) for e in edges] == [
        ("chain", "reference_rigs.SurgeRig.tone_gain_db", True)], edges
    row = _row(new, "c_guarded_chain")
    assert not row["candidate"] and row["printed"], row
    assert [(s["fn"], s["callees"], s["guarded"]) for s in row["sites"]] == [
        ("measure", ["reference_rigs.SurgeRig.tone_gain_db"], True)], row


def test_a_cycle_terminates_and_a_cycle_nothing_seeds_is_no_origin(planted):
    """`pong` -> `ping` -> `pong` bottoms out in `corner_from_curve`, a
    one-hop origin, so the pass must visit the cycle and stop: `ping` two
    hops out, `pong` three, `main`'s call three (the shortest chain, not the
    one round the loop). `loop_a` <-> `loop_b` raise nothing and reach
    nothing: neither is an origin, and nothing lists them. The read itself
    ran under `_alarm`: a pass that did not converge would be RED, not slow."""
    _, _, new = planted
    assert new.hops["c_cycle.ping"] == 2 and new.hops["c_cycle.pong"] == 3
    assert {(e["kind"], e["callee"], e["guarded"]) for e in new.chains["c_cycle.ping"]} == {
        ("chain", "audio_measure.corner_from_curve", False), ("chain", "c_cycle.pong", False)}
    assert [(e["kind"], e["callee"], e["guarded"]) for e in new.chains["c_cycle.pong"]] == [
        ("chain", "c_cycle.ping", False)]
    for loop in ("c_cycle.loop_a", "c_cycle.loop_b"):
        for table in (new.direct, new.one_hop, new.chains, new.guarded_only):
            assert loop not in table, (loop, table)
    assert _listed(new, "c_cycle")
    site = _site(new, "c_cycle", how="local", via="chain", fn="main")
    assert (site["callees"], site["hops"], site["fn"]) == (["c_cycle.pong"], 3, "main"), site
    assert site["through"] == ["c_cycle.ping"], site
    assert site["ends"] == ["audio_measure.plateau_db"], site
    assert site["classes"] == ["InsufficientEvidence"], site


def test_the_nan_class_is_reported_apart_and_points_at_the_register(planted):
    """AC (#1925): "chains whose terminal origin is `_as_float` ->
    `require_finite` go in a separate class; not 100+ candidate rows; the
    report points at the nan-boundary register". `band_energy` ->
    `_as_float` -> `require_finite` raises `NonFiniteAudio`, which passes a
    Refused-only handler (the interpreter: ESCAPED). The module is in the
    class and NOT a candidate; its row carries the class and the site."""
    _, _, new = planted
    src = PLANTED["c_nan_two_hop"]
    assert new.hops["audio_measure._as_float"] == 1 and new.hops["audio_measure.band_energy"] == 2
    assert new.to_json()["origins"]["terminals"]["audio_measure.band_energy"] == [
        "audio_measure.require_finite"]
    row = _row(new, "c_nan_two_hop")
    assert row["nan_class"] and not row["candidate"] and row["printed"], row
    assert row["family_handlers"] == [] and row["raises"] == ["NonFiniteAudio"], row
    # `measure`'s call, `main`'s call of `measure`, the `__main__` guard's
    # call of `main`: every one can let a NonFiniteAudio out, none an
    # InsufficientEvidence
    assert (row["nan_sites"], row["n_sites"]) == (3, 3), row
    site = _site(new, "c_nan_two_hop", how="import", via="chain")
    assert (site["line"], site["callees"], site["through"], site["hops"]) == (
        _line(src, "am.band_energy("), ["audio_measure.band_energy"],
        ["audio_measure._as_float"], 2), site
    assert site["classes"] == ["NonFiniteAudio"], site


def test_a_nan_site_does_not_hide_an_evidence_refusal_in_the_same_module(planted):
    """Rule 8's adversary for the class: a module with a NaN site AND a site
    that raises `InsufficientEvidence` is a candidate, the NaN site listed
    beside it -- the class must not become where evidence refusals vanish."""
    _, _, new = planted
    row = _row(new, "c_nan_mixed")
    assert row["candidate"] and not row["nan_class"], row
    assert row["raises"] == ["InsufficientEvidence", "NonFiniteAudio"], row
    assert (row["nan_sites"], row["n_sites"]) == (1, 4), row
    evidence = _site(new, "c_nan_mixed", via="require")
    assert evidence["classes"] == ["InsufficientEvidence"], evidence
    nan = _site(new, "c_nan_mixed", how="import", via="chain")
    assert nan["classes"] == ["NonFiniteAudio"], nan


def test_the_nan_class_under_a_handler_that_catches_it_is_covered_not_classed(planted):
    _, _, new = planted
    row = _row(new, "c_nan_guarded")
    assert not row["nan_class"] and not row["candidate"] and row["n_sites"] == 2, row
    assert row["family_handlers"], row
    # ...and `main`'s edge to `measure` is guarded, so `main` is no origin
    # and the `__main__` guard's call of it is no site
    assert {s["fn"] for s in row["sites"]} == {"measure", "main"}, row


def test_a_super_call_is_read_precisely_and_never_credited_by_method_name(planted):
    """Rule 8's input for the fixed point (#1925). `ProbedRig.__init__` has a
    real edge to `Estimate.require`, so at the fixed point it is an origin;
    `super().__init__` is written in every class of the tree, and a by-NAME
    credit of it makes them all one blob -- `c_super_init`, whose only call is
    `super().__init__` on `refusal.Refused` (which defines none), would be a
    candidate four hops from a refusal while the interpreter says HANDLED.
    The precise reading resolves `super().m()` to a base of the enclosing
    class and finds nothing there; on a base that IS an origin it finds it
    (`c_super_resolved`, how `super`)."""
    _, _, new = planted
    assert "reference_rigs.ProbedRig.__init__" in new.one_hop
    assert "c_super_init.Failure.__init__" not in new.one_hop and "c_super_init.Failure.__init__" not in new.chains
    assert _row(new, "c_super_init")["sites"] == [] and not _listed(new, "c_super_init")
    resolved = _site(new, "c_super_resolved", how="super", via="one-hop")
    assert (resolved["fn"], resolved["callees"], resolved["through"]) == (
        "__init__", ["reference_rigs.ProbedRig.__init__"], ["audio_measure.Estimate.require"]
    ), resolved
    # the constructor `MyRig(0.1)` is not followed into `__init__`: a stated
    # blind spot, so `main` is no origin here and the module's one site is
    # the `super()` call
    assert _row(new, "c_super_resolved")["n_sites"] == 1 and _listed(new, "c_super_resolved")


def test_without_the_nan_class_in_the_estimator_module_it_refuses(tmp_path):
    """If `NonFiniteAudio` were renamed, the class would silently hold
    nothing and every NaN chain would be a candidate row -- the flood #1925
    exists to prevent. An instrument in the wrong state refuses."""
    assert "class NonFiniteAudio(InsufficientEvidence):" in AUDIO_MEASURE
    renamed = AUDIO_MEASURE.replace("class NonFiniteAudio(InsufficientEvidence):",
                                    "class OtherAudio(InsufficientEvidence):")
    renamed = renamed.replace("raise NonFiniteAudio(", "raise OtherAudio(")
    files = _plant(tmp_path, replace={"audio_measure": renamed})
    with pytest.raises(erc.PreconditionRefused, match="NonFiniteAudio"):
        erc.Census(list(files.values()))


# --- the known escape, in its own shape --------------------------------------

def test_the_known_escape_shape_is_invisible_to_the_old_rules_and_listed_by_the_new(planted):
    """`tools/f1_level_capture.py` `capture_curve`, replanted: a
    function-local `import reference_rigs as rr` and
    `rr.SurgeRig.tone_project(...)`, under `except refusal.Refused` in
    `main()`."""
    _, old, new = planted
    src = PLANTED["c_known_escape"]
    assert not _listed(old, "c_known_escape")
    row = _row(new, "c_known_escape")
    assert row["candidate"] and row["entry"] == "__main__"
    site = _site(new, "c_known_escape", how="class")
    assert (site["line"], site["fn"], site["how"], site["via"]) == (
        _line(src, "rr.SurgeRig.tone_project("), "capture_curve", "class", "one-hop"), site
    assert site["callees"] == ["reference_rigs.SurgeRig.tone_project"]
    assert site["through"] == ["audio_measure.Estimate.require"], site


def test_an_instance_call_on_a_local_variable_is_credited_by_method_name_and_flagged(planted):
    """By METHOD NAME, so every def of that name is credited: at the fixed
    point `SurgeRig.tone_gain_db` is an origin too (two hops, through
    `tone_project`), and an untyped `dev.tone_gain_db(...)` could be either
    rig. The shortest chain decides `via`; `through` shows both."""
    _, _, new = planted
    site = _site(new, "c_untyped_receiver", how="untyped-receiver")
    assert site["callees"] == ["reference_rigs.OurLadder.tone_gain_db",
                               "reference_rigs.SurgeRig.tone_gain_db"], site
    assert (site["via"], site["hops"]) == ("one-hop", 1), site
    assert site["through"] == ["audio_measure.Estimate.require",
                               "reference_rigs.SurgeRig.tone_project"], site


# --- what counts as an Estimate, and what a guard has to name ----------------

def test_a_require_after_a_call_that_returns_no_estimate_is_not_attributed(planted):
    """Positive typing, not "a call into the estimator module followed by
    `.require()`": `rms` returns a float, and `.require` on it is an
    AttributeError (the interpreter's verdict), not a refusal."""
    _, _, new = planted
    row = _row(new, "c_non_estimate_require")
    assert row["sites"] == [] and not row["candidate"], row
    assert [u["receiver"] for u in new.unresolved_requires
            if u["path"] == "c_non_estimate_require.py"] == ["am.rms([1.0] * 16)"]


def test_an_estimate_arriving_as_a_parameter_is_a_declared_blind_spot(planted):
    _, _, new = planted
    un = [u for u in new.unresolved_requires if u["path"] == "c_parameter_require.py"]
    assert [(u["line"], u["fn"], u["receiver"]) for u in un] == [
        (_line(PLANTED["c_parameter_require"], "est.require("), "use", "est")], (
            new.unresolved_requires)


def test_a_subclass_only_handler_does_not_catch_the_family(planted):
    """`except am.NonFiniteAudio` catches that subclass alone; a plain
    `InsufficientEvidence` passes it (the interpreter: ESCAPED). #1763's
    prose listed `NonFiniteAudio` among the handlers that cover, and the
    walk that produced its table counted it the same way. Neither is right."""
    _, _, new = planted
    row = _row(new, "c_subclass_only_handler")
    assert row["candidate"] and row["family_handlers"] == []
    assert row["subclass_only_handlers"] == [
        f"{_line(PLANTED['c_subclass_only_handler'], 'except am.NonFiniteAudio')}"
        ":am.NonFiniteAudio"], row
    require = _site(new, "c_subclass_only_handler", via="require")
    assert require["classes"] == ["InsufficientEvidence"]


def test_an_alias_of_the_family_class_is_a_guard(planted):
    _, _, new = planted
    row = _row(new, "c_alias_handler")
    assert not row["candidate"]
    assert row["family_handlers"] == [
        f"{_line(PLANTED['c_alias_handler'], 'except IE')}:IE"], row


def test_the_established_spelling_of_an_estimate_and_an_estimator_all_resolve(planted):
    _, _, new = planted
    reexport = _site(new, "c_reexport_require", via="require")
    assert (reexport["via"], reexport["callees"]) == ("require", ["audio_measure.Estimate.require"])
    src = PLANTED["c_assigned_name_require"]
    assigned = _site(new, "c_assigned_name_require", via="require")
    assert (assigned["line"], assigned["via"]) == (_line(src, "e.require("), "require")
    assert _site(new, "c_from_import_alias", via="require")["via"] == "require"
    alias = _site(new, "c_module_alias", how="import")
    assert (alias["how"], alias["callees"]) == ("import", ["audio_measure.corner_from_curve"])


def test_a_library_with_the_call_and_no_handler_at_all_is_not_the_shape(planted):
    _, _, new = planted
    row = _row(new, "c_library_no_handler")
    assert row["sites"] and not row["printed"] and not row["candidate"], row


# ---------------------------------------------------------------------------
# the real tree, frozen: the escape and #1763's table, on the bytes that had them
# ---------------------------------------------------------------------------

def _tree_at(rev: str, dest: pathlib.Path, root: pathlib.Path = ROOT) -> pathlib.Path:
    """Every tracked `.py` at `rev`, read out of git into `dest` -- all of
    them, the way the walk's `git ls-files *.py` listed them. NUL-delimited
    (#1999): a name with a quote, a tab or a newline is C-quoted without
    `-z` and then ends in `"`, not `.py`, so it was never asked for. A
    newline is still past the `--batch` line protocol below; neither pinned
    tree (`03148399`, `e26d7f29`) holds a `.py` so named."""
    ls = subprocess.run(["git", "-C", str(root), "ls-tree", "-r", "-z", "--name-only", rev],
                        capture_output=True)
    if ls.returncode != 0:
        why = ls.stderr.decode(errors="replace").strip()[:80]
        pytest.skip(f"git ls-tree {rev[:8]} is unavailable in this clone: {why}")
    names = [os.fsdecode(n) for n in ls.stdout.split(b"\0") if n.endswith(b".py")]
    ask = "".join(f"{rev}:{n}\n" for n in names).encode(errors="surrogateescape")
    batch = subprocess.run(["git", "-C", str(root), "cat-file", "--batch"], input=ask,
                           capture_output=True, check=True).stdout
    pos = 0
    for n in names:
        end = batch.index(b"\n", pos)
        size = int(batch[pos:end].split()[2])
        body = batch[end + 1:end + 1 + size]
        pos = end + 1 + size + 1
        p = dest / n
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(body)
    return dest


@pytest.fixture(scope="module")
def escape_pair(tmp_path_factory):
    tree = _tree_at(PINNED_ESCAPE_TREE, tmp_path_factory.mktemp("escape-tree"))
    return _read_at(tree, sorted(tree.rglob("*.py")))


@pytest.fixture(scope="module")
def old_at_table_tree(tmp_path_factory):
    tree = _tree_at(PINNED_1763_TREE, tmp_path_factory.mktemp("table-tree"))
    return _read_at(tree, sorted(tree.rglob("*.py")), rules=("direct",))[0]


def test_red_first_the_old_rules_miss_the_known_escape_and_the_new_rules_list_it(escape_pair):
    """THE control (#1782, "starts red"). On `origin/main` as it stood when
    the issue was filed, `tools/f1_level_capture.py` calls
    `reference_rigs.SurgeRig.tone_project` -- which raises through
    `Estimate.require` -- under handlers that name `Refused` alone. The #1763
    rules do not list the module; a census that does not find the known
    escape is wrong."""
    old, new = escape_pair
    assert "tools/f1_level_capture.py" not in [r["path"] for r in old.candidates]
    row, = [r for r in new.candidates if r["path"] == "tools/f1_level_capture.py"]
    assert row["entry"] == "__main__" and row["family_handlers"] == [], row
    # #1782's edge is `Estimate.require`; at the fixed point `tone_project`
    # also has the chain edge the tree has always held -- it calls
    # `tone_amplitude`, which ingests through `_as_float` (#1925)
    tone_project = (["reference_rigs.SurgeRig.tone_project"], "one-hop", "class",
                    ["audio_measure.Estimate.require", "audio_measure.tone_amplitude"])
    sites = [s for s in row["sites"] if s["callees"] == ["reference_rigs.SurgeRig.tone_project"]]
    got = {(s["line"], s["fn"]): (s["callees"], s["via"], s["how"], s["through"]) for s in sites}
    assert got == {(154, "_projected_low_db"): tone_project,
                   (362, "capture_curve"): tone_project}, got


def test_the_edges_of_the_issue_table_hold_on_the_frozen_tree(escape_pair):
    """#1782's table of edges ("by AST"), each read off the tree by the
    census: what it credits is what the AST holds, by line. At the fixed
    point a one-hop origin has every edge to an origin the tree holds, so
    the table's edges are asserted PRESENT, not alone (#1925)."""
    _, new = escape_pair
    assert new.direct["audio_measure.plateau_db"] == [2088]
    assert new.direct["audio_measure.Estimate.require"] == [378]
    assert new.direct["audio_measure.harmonic_signature"] == [2379, 2389]
    assert "audio_measure.corner_from_curve" not in new.direct
    corner = {e["callee"]: e["guarded"] for e in new.one_hop["audio_measure.corner_from_curve"]}
    assert corner == {"audio_measure.plateau_db": False, "audio_measure._as_float": False}, corner
    waveform = {e["callee"]: e["guarded"] for e in new.one_hop["audio_measure.waveform_id"]}
    assert waveform["audio_measure.cycle_average"] is True, waveform
    assert waveform["audio_measure.harmonic_signature"] is False, waveform
    assert set(waveform) > {"audio_measure.cycle_average", "audio_measure.harmonic_signature"}
    for origin in ("reference_rigs.SurgeRig.tone_project", "reference_rigs.OurLadder.tone_gain_db",
                   "reference_rigs.MiniV3Rig.tone_gain_db"):
        assert ("require", "audio_measure.Estimate.require", False) in {
            (e["kind"], e["callee"], e["guarded"]) for e in new.one_hop[origin]}, origin
        assert new.hops[origin] == 1, origin
    # the chain #1782 put out of scope, on the bytes that have it: at the
    # fixed point it is an origin two hops out, by the shortest chain (#1925)
    assert new.hops["reference_rigs.SurgeRig.tone_gain_db"] == 2
    assert ("chain", "reference_rigs.SurgeRig.tone_project", False) in {
        (e["kind"], e["callee"], e["guarded"])
        for e in new.chains["reference_rigs.SurgeRig.tone_gain_db"]}
    assert new.terminals["reference_rigs.SurgeRig.tone_gain_db"] == [
        "audio_measure.Estimate.require", "audio_measure.require_finite"]


TABLE_1763 = {
    # module: (estimator calls at their lines, Refused handler lines)
    "tools/measure_m5a_pulse_duty.py": ({"harmonic_signature": [84, 85]}, [140]),
    "tools/measure_m5a_signal_path.py": ({"harmonic_signature": [80, 90]}, [161]),
    "tools/pekonen_coloration_probe.py": ({"harmonic_signature": [116]}, [222, 281]),
    "tools/probes/f1_level_scaling.py": ({"plateau_db": [242, 324]}, [458]),
    "tools/probes/f1_selected_path.py": ({"plateau_db": [216, 344, 345, 346]}, [393]),
    "model/ladder_headroom.py": ({"harmonic_signature": [490]}, [390, 697]),
    "model/reference_voice.py": ({"harmonic_signature": [157]}, []),
    "tools/probes/corner_reference_convention.py": ({"plateau_db": [164]}, []),
    "tools/probes/holdout_f1d_preconditions.py": ({"plateau_db": [86]}, []),
    "tools/mono_m5a_score.py": ({"harmonic_signature": [219, 464, 465]}, [310]),
}
#: the #1751 site: in the walk's rows on this tree, in no table, because
#: #1763's was read with the #1751 repair applied
RS_MODE_DRIVE = "tools/probes/rs_mode_drive.py"


def test_old_rules_reproduce_the_ten_rows_of_1763_on_the_tree_they_were_read_from(
        old_at_table_tree):
    """AC: "a parity test that the old-rules mode reproduces #1763's 10-row
    table" -- every module, every estimator call at its line, every Refused
    handler at its line, and the counts around it (28 callers, 20 printed),
    on `e26d7f29`."""
    old = old_at_table_tree
    got = {r["path"]: r for r in old.candidates}
    assert set(got) == set(TABLE_1763) | {RS_MODE_DRIVE}
    assert len(old.direct) == 10, sorted(old.direct)
    assert "audio_measure.Estimate.require" not in old.direct
    for path, (calls, refused) in TABLE_1763.items():
        row = got[path]
        assert not row["is_test"] and row["family_handlers"] == [], row
        assert row["entry"] == ("none" if path == "tools/mono_m5a_score.py" else "__main__"), row
        lines: dict[str, list[int]] = {}
        for s in row["sites"]:
            assert s["via"] == "direct", s
            for c in s["callees"]:
                lines.setdefault(c.split(".")[-1], []).append(s["line"])
        assert lines == calls, (path, lines, calls)
        assert sorted({int(h.split(":")[0]) for h in row["refused_handlers"]}) == refused, (
            path, row["refused_handlers"])
    assert len([r for r in old.rows if r["n_sites"]]) == 28
    assert len([r for r in old.rows if r["n_sites"] and r["printed"]]) == 20


def test_the_new_rules_add_to_the_ten_and_take_none_away(escape_pair):
    old, new = escape_pair
    a = {r["path"] for r in old.candidates}
    b = {r["path"] for r in new.candidates}
    nan = {r["path"] for r in new.nan_class}
    assert a <= b | nan, sorted(a - b - nan)
    assert "tools/f1_level_capture.py" in b - a


#: the 19 Refused-only modules #1925's table names: 79 two-hop sites the
#: one-hop census could list only as "CHAINS BEYOND ONE HOP". The table was
#: read at `a92ba38b` and first at `03148399` with the same numbers, so it
#: is checked on the frozen tree the escape is checked on.
TABLE_1925 = (
    "tools/measure_promoted_bands.py", "model/voice_fx_sweep.py",
    "tools/probes/repeat_period_multiple.py", "tools/score_ensemble_i2s.py",
    "tools/probes/estimator_domains.py", "tools/probes/hihat/hh_probe.py",
    "tools/probes/lowband_onset_window.py", "model/probe_rungs_2_4_gaps.py",
    "tools/envelope_history_337.py", "tools/f1_rtl_filter_path.py",
    "tools/probes/edge_leak_flatness.py", "tools/probes/hihat/hh_probe4.py",
    "tools/pytest_collection_inventory.py", "tools/compare_mono_attack_context.py",
    "tools/measure_m5a_attack_bias.py", "tools/mono_m1a_score.py",
    "tools/probe_orphan_reap.py", "tools/rolloff_systematic.py", "tools/stage_case.py",
)


def test_the_nineteen_refused_only_modules_of_issue_1925_are_each_a_row_of_one_class_or_the_other(
        escape_pair):
    """AC (#1925): "the 19 Refused-only modules in the table above are
    reported as candidates, or each has a stated reason it is not". On the
    tree the table was read from, every one is a candidate (it can raise
    InsufficientEvidence) or in the NaN class (it can raise NonFiniteAudio
    alone, every chain ending at `require_finite`, and the section says so and
    points at the register): none is left in no row, and none in both."""
    _, new = escape_pair
    rows = {r["path"]: r for r in new.rows}
    for path in TABLE_1925:
        row = rows[path]
        assert row["printed"] and row["family_handlers"] == [] and not row["is_test"], (path, row)
        assert row["candidate"] != row["nan_class"], (path, row)
    for path in (p for p in TABLE_1925 if rows[p]["nan_class"]):
        assert {e for s in rows[path]["sites"] for e in s["ends"]} == {
            "audio_measure.require_finite"}, path
    for path in (p for p in TABLE_1925 if rows[p]["candidate"]):
        assert "InsufficientEvidence" in rows[path]["raises"], path


def _scratch_walk(root: pathlib.Path) -> list[tuple]:
    """The walk of #1763's first comment as posted, with two lines changed
    (each marked `changed`): it took its root from `argv` and listed tracked
    files through git. It returns the `rows` it built instead of printing
    them."""
    ROOT = pathlib.Path(root).resolve()                                   # changed
    files = sorted(ROOT.rglob("*.py"))                                    # changed

    def raises_classes(fn):
        out = set()
        for n in ast.walk(fn):
            if isinstance(n, ast.Raise) and isinstance(n.exc, ast.Call):
                e = n.exc.func
                out.add(e.attr if isinstance(e, ast.Attribute) else getattr(e, "id", None))
        return out

    am_tree = ast.parse((ROOT / "model/audio_measure.py").read_text())
    raising = set()
    for n in am_tree.body:
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and (
                {"InsufficientEvidence", "NonFiniteAudio"} & raises_classes(n)):
            raising.add(n.name)

    def alias_map(tree):
        am_names, direct = set(), {}
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                for a in n.names:
                    if a.name == "audio_measure":
                        am_names.add(a.asname or "audio_measure")
            if isinstance(n, ast.ImportFrom) and n.module == "audio_measure":
                for a in n.names:
                    direct[a.asname or a.name] = a.name
        return am_names, direct

    def handler_classes(tree):
        named = set()
        for n in ast.walk(tree):
            if isinstance(n, ast.ExceptHandler):
                t = n.type
                elts = t.elts if isinstance(t, ast.Tuple) else [t]
                for e in elts:
                    named.add(ast.unparse(e))
        return named

    def has_entry(tree):
        return any(isinstance(n, ast.If) and "__main__" in ast.unparse(n.test) for n in ast.walk(tree))

    rows = []
    for f in files:
        try:
            src = f.read_text()
            tree = ast.parse(src)
        except Exception:
            continue
        am_names, direct = alias_map(tree)
        if not am_names and not direct:
            continue
        calls = set()
        for n in ast.walk(tree):
            if isinstance(n, ast.Call):
                fn = n.func
                if isinstance(fn, ast.Attribute) and isinstance(fn.value, ast.Name) and fn.value.id in am_names and fn.attr in raising:
                    calls.add(fn.attr)
                if isinstance(fn, ast.Name) and direct.get(fn.id) in raising:
                    calls.add(direct[fn.id])
        if not calls:
            continue
        h = handler_classes(tree)
        refused = sorted(x for x in h if x.endswith("Refused"))
        covers_ie = any(x.split(".")[-1] in ("InsufficientEvidence", "AssertionError", "Exception", "BaseException", "AM.InsufficientEvidence")
                        or x.split(".")[-1] in ("NonFiniteAudio",) for x in h)
        broad = [x for x in h if x.split(".")[-1] in ("Exception", "BaseException")]
        rows.append((str(f.relative_to(ROOT)), sorted(calls), refused, covers_ie, broad, has_entry(tree), "test_" in f.name))
    return rows


@pytest.fixture(scope="module")
def live_pair():
    return _pair(erc.tracked_files())


def test_old_rules_agree_with_the_1763_walk_on_this_tree(live_pair):
    """Differential parity, so it holds on whatever this tree becomes: for
    every module the #1763 walk lists, the committed old-rules mode lists it
    with the same calls, the same Refused handlers and the same entry point,
    and the same ones are candidates. The walk cannot read a bare `except:`
    (`ast.unparse(None)`), found by running it on a planted tree; a tree
    with one in an estimator caller skips here, saying so."""
    try:
        scratch = {r[0]: r for r in _scratch_walk(ROOT)}
    except AttributeError as e:
        pytest.skip(f"the #1763 walk cannot read this tree ({e}); its parity is unverified here")
    old, _ = live_pair
    mine = {r["path"]: r for r in old.rows if r["n_sites"]}
    assert set(mine) == set(scratch), sorted(set(mine) ^ set(scratch))
    for path, (_rel, calls, refused, covers, _broad, entry, is_test) in scratch.items():
        row = mine[path]
        assert sorted({c.split(".")[-1] for s in row["sites"] for c in s["callees"]}) == calls, path
        assert sorted({h.split(":", 1)[1] for h in row["refused_handlers"]}) == refused, path
        assert row["printed"] is bool(refused or entry), path
        assert row["is_test"] is is_test, path
        expected = bool(refused or entry) and not covers and not is_test
        assert row["candidate"] is expected, (path, row)


def test_the_two_rule_sets_are_reported_with_consistent_counts_and_labels(live_pair):
    """Not a pin (NOT A GATE): the numbers a report quotes must add up, a
    row must carry what tells a new candidate from a #1763 row, and the
    Refused-only modules must fall into exactly one of the two classes the
    report keeps: a candidate (it can raise InsufficientEvidence) or the NaN
    class (it can raise NonFiniteAudio alone) -- never both, never neither."""
    old, new = live_pair
    a = {r["path"] for r in old.candidates}
    b = {r["path"] for r in new.candidates}
    nan = {r["path"] for r in new.nan_class}
    assert not b & nan
    assert a <= b | nan, sorted(a - b - nan)
    out = new.to_json()
    assert out["counts"]["candidates_direct"] == len(a)
    assert out["counts"]["candidates_transitive"] == len(b)
    assert out["counts"]["candidates_new"] == len(b - a)
    assert out["counts"]["callers_direct"] == len([r for r in old.rows if r["n_sites"]])
    assert out["counts"]["callers_transitive"] == len([r for r in new.rows if r["n_sites"]])
    assert out["counts"]["origins_chains"] == len(new.chains)
    assert out["counts"]["nan_class"] == len(nan)
    assert out["counts"]["nan_sites"] == sum(r["nan_sites"] for r in new.nan_class)
    assert {r["path"] for r in new.candidates if r["new"]} == b - a
    assert all(r["candidate"] and not r["is_test"] and r["family_handlers"] == []
               for r in new.candidates)
    classes = new.classes
    for r in new.rows:
        if r["n_sites"] and not r["is_test"]:
            assert r["raises"], r
            shape = r["printed"] and not r["family_handlers"]
            assert r["candidate"] is (shape and not r["nan_class"]), r
            assert r["nan_class"] is (shape and r["nan_sites"] == r["n_sites"] > 0), r
            assert r["nan_sites"] == len([s for s in r["sites"] if s["classes"] == [erc.NAN_CLASS]])
            for s in r["sites"]:
                assert (s["via"] == "chain") == (s["hops"] >= 2), (r["path"], s)
                assert s["classes"] == sorted({c for d in s["callees"] for c in classes[d]}), s


# ---------------------------------------------------------------------------
# preconditions: an instrument in the wrong state refuses
# ---------------------------------------------------------------------------

def test_without_an_estimator_module_it_refuses(tmp_path):
    files = _plant(tmp_path, without=("audio_measure",))
    with pytest.raises(erc.PreconditionRefused, match="audio_measure"):
        erc.Census(list(files.values()))


def test_an_estimator_module_without_the_family_class_refuses(tmp_path):
    files = _plant(tmp_path, replace={"audio_measure": "x = 1\n"})
    with pytest.raises(erc.PreconditionRefused, match="InsufficientEvidence"):
        erc.Census(list(files.values()))


def test_two_modules_named_audio_measure_are_not_guessed(tmp_path):
    files = _plant(tmp_path)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    files["duplicate"] = elsewhere / "audio_measure.py"
    files["duplicate"].write_text(AUDIO_MEASURE)
    with pytest.raises(erc.PreconditionRefused, match="2 modules"):
        erc.Census(list(files.values()))


def test_a_require_that_raises_nothing_refuses_rather_than_censusing_nothing(tmp_path):
    """If `Estimate.require` stopped raising the family -- a rebase onto
    `refusal.Refused` is #1763's recorded design decision -- Rule 1 is void,
    and a census that silently reported no `.require()` origins would look
    exactly like one that found none."""
    assert REQUIRE_RAISING in AUDIO_MEASURE
    quiet = AUDIO_MEASURE.replace(REQUIRE_RAISING, REQUIRE_QUIET)
    files = _plant(tmp_path, replace={"audio_measure": quiet})
    with pytest.raises(erc.PreconditionRefused, match="require"):
        erc.Census(list(files.values()))


def test_a_file_that_does_not_parse_refuses(tmp_path):
    files = _plant(tmp_path, replace={"broken": "def f(:\n    pass\n"})
    with pytest.raises(erc.PreconditionRefused, match="broken"):
        erc.Census(list(files.values()))


def test_an_unknown_rules_value_is_refused(tmp_path):
    with pytest.raises(erc.PreconditionRefused, match="rules"):
        erc.Census(list(_plant(tmp_path).values()), rules="everything")


# ---------------------------------------------------------------------------
# the file set: every tracked .py, by its real name (#1999)
# ---------------------------------------------------------------------------

def _git_repo(path: pathlib.Path, *names: str, commit: bool = False) -> str:
    """A throwaway repository at `path` holding one tracked `.py` per name,
    so the readers meet these names from git itself, not from a mock of it.
    Returns the commit's rev with `commit`, else ""."""
    def git(*a: str) -> bytes:
        return subprocess.run(["git", "-C", str(path), *a], capture_output=True,
                              check=True).stdout
    git("init", "-q", "-b", "main")
    for k, v in (("user.email", "control@example.com"), ("user.name", "control"),
                 ("commit.gpgsign", "false")):
        git("config", k, v)
    for n in names:
        (path / n).write_text("x = 1\n")
    git("add", "-f", "--", *names)
    if not commit:
        return ""
    git("commit", "-q", "-m", "t")
    return git("rev-parse", "HEAD").decode().strip()


def test_control_a_tracked_py_with_a_space_in_its_name_is_censused_not_dropped(
        tmp_path, monkeypatch):
    """THE control (#1999, "starts red"). `git ls-files` prints `a b.py` as
    it is, and `str.split()` tore it into `a` and `b.py`, each failing
    `exists()`: a file absent from the census with no message, which looks
    exactly like a file in which it found nothing. A newline in a name is
    C-quoted without `-z` and was lost the same way. The reader returns
    every tracked `.py` by its real name."""
    _git_repo(tmp_path, "a b.py", "c\nd.py", "plain.py")
    monkeypatch.setattr(erc, "ROOT", tmp_path)
    got = sorted(p.name for p in erc.tracked_files())
    assert got == ["a b.py", "c\nd.py", "plain.py"], got


def test_a_tracked_py_missing_from_the_working_tree_refuses_rather_than_being_dropped(
        tmp_path, monkeypatch):
    """The other way the reader dropped a file without a word: a tracked
    `.py` not on disk (`rm` without `git rm`, a sparse checkout) failed the
    same `exists()` filter. The census cannot see that file, so it refuses
    and exits 2 rather than report a smaller tree as the whole of it."""
    _git_repo(tmp_path, "gone.py", "kept.py")
    (tmp_path / "gone.py").unlink()
    monkeypatch.setattr(erc, "ROOT", tmp_path)
    with pytest.raises(erc.PreconditionRefused, match="gone.py"):
        erc.tracked_files()


def test_control_the_frozen_tree_reader_keeps_a_py_whose_name_git_quotes(tmp_path):
    """`_tree_at` read `ls-tree` line by line: a space survives that, but a
    quote, a tab or a newline does not -- without `-z` git C-quotes such a
    path, the quoted form ends in `"` not `.py`, and the file was never
    asked for. Neither pinned tree holds such a name, so nothing else in
    this file would see the reader regress."""
    repo = tmp_path / "repo"
    repo.mkdir()
    rev = _git_repo(repo, 'c"d.py', "plain.py", commit=True)
    tree = _tree_at(rev, tmp_path / "tree", root=repo)
    assert sorted(p.name for p in tree.rglob("*.py")) == ['c"d.py', "plain.py"]
    assert (tree / 'c"d.py').read_text() == "x = 1\n"


# ---------------------------------------------------------------------------
# main(): the report, its header, and its exit status
# ---------------------------------------------------------------------------

def _main_tree(tmp_path, monkeypatch, replace=None):
    tree = tmp_path / "tree"
    tree.mkdir()
    files = _plant(tree, replace=replace)
    monkeypatch.setattr(erc, "ROOT", tree)
    monkeypatch.setattr(erc, "tracked_files", lambda: list(files.values()))
    return tree


def _section(out: str, header: str) -> list[str]:
    """The lines under the line that starts with `header`, up to the next
    section."""
    lines = out.splitlines()
    start, = [i for i, ln in enumerate(lines) if ln.startswith(header)]
    end = next((i for i in range(start + 1, len(lines)) if lines[i][:1].isupper()), len(lines))
    return lines[start + 1:end]


def test_main_prints_the_tree_it_read_both_rule_sets_and_the_candidates(
        tmp_path, monkeypatch, capsys):
    _main_tree(tmp_path, monkeypatch)
    assert erc.main([]) == 0
    out = capsys.readouterr().out
    head, = [ln for ln in out.splitlines() if ln.startswith("# estimator_refusal_census")]
    assert "origin/main" in head and "behind" in head, head
    assert any("CANDIDATES, NOT DEFECTS" in ln for ln in out.splitlines()), out
    assert "rules=direct (the #1763 walk): 3 callers, 0 candidates" in out, out
    assert ("rules=transitive: 29 callers, 17 candidates (17 new); "
            "NaN class 1 module apart, not candidates") in out, out
    assert "origins 5 direct, 20 one-hop, 33 beyond one hop (to a fixed point; 9 more fully " \
        "guarded, not origins)" in out, out
    # the three the walk called covered are the two that raise again and the
    # one that converts: none is a Refused-only boundary the walk could see
    assert not [ln for ln in _section(out, "CANDIDATES (") if "c_converting_handler" in ln], out
    cand = _section(out, "CANDIDATES (")
    assert any(ln.startswith("  c_known_escape.py") for ln in cand), out
    assert "capture_curve" in "\n".join(cand), out
    assert "reference_rigs.SurgeRig.tone_project" in "\n".join(cand), out
    # the #1925 control, in the report: the two-hop module is a candidate row
    # with its chain spelled out, and its guarded twin is covered
    assert any(ln.startswith("  c_chain_two_hop.py") for ln in cand), out
    assert any("c_chain_two_hop.measure  through reference_rigs.SurgeRig.tone_gain_db  (hops 3)"
               in ln for ln in cand), out
    assert not any(ln.startswith("  c_chain_two_hop_guarded.py") for ln in cand), out
    assert not any(ln.startswith("  c_require_guarded.py") for ln in cand), out
    assert not any(ln.startswith("  c_nan_two_hop.py") for ln in cand), out
    assert any("c_chain_two_hop_guarded.py" in ln for ln in _section(out, "COVERED")), out
    assert any("c_require_guarded.py" in ln for ln in _section(out, "COVERED")), out
    assert any("c_library_no_handler.py" in ln for ln in _section(out, "NOT THE SHAPE")), out
    # the NaN class is its own section, names where its chains end, and
    # points at the register; the NaN-and-evidence module stays a candidate
    header, = [ln for ln in out.splitlines() if ln.startswith("NAN CLASS (")]
    assert header.startswith("NAN CLASS (1) -- can raise NonFiniteAudio ALONE: every chain ends "
                             "at audio_measure.require_finite"), header
    assert "tools/nan_guard_audit.py" in header, header
    nan = _section(out, "NAN CLASS (")
    assert any(ln.startswith("  c_nan_two_hop.py  3 sites  ends at audio_measure.require_finite")
               for ln in nan), out
    assert not any(ln.startswith("  c_nan_mixed.py") for ln in nan), out
    assert any(ln.startswith("  c_nan_mixed.py") for ln in cand), out
    assert "CHAINS BEYOND ONE HOP" not in out, out
    unattributed = _section(out, "UNRESOLVED .require()")
    assert any(ln.startswith("  c_parameter_require.py") for ln in unattributed), out


def test_main_json_is_machine_readable_and_host_independent(tmp_path, monkeypatch, capsys):
    tree = _main_tree(tmp_path, monkeypatch)
    assert erc.main(["--json"]) == 0
    text = capsys.readouterr().out
    assert str(tree) not in text, "the --json census must not carry host paths"
    out = json.loads(text)
    assert out["rules"] == "transitive"
    assert set(out["counts"]) >= {"candidates_direct", "candidates_transitive", "candidates_new",
                                  "callers_direct", "callers_transitive", "origins_direct",
                                  "origins_one_hop", "origins_chains", "origins_guarded_only",
                                  "nan_class", "nan_sites"}
    assert {"rev", "origin_main", "behind_origin_main"} <= set(out)
    assert out["nan_register"] == "tools/nan_guard_audit.py"
    assert set(out["origins"]) == {"direct", "one_hop", "chains", "guarded_only", "hops",
                                   "classes", "terminals"}
    assert out["origins"]["hops"]["reference_rigs.SurgeRig.tone_gain_db"] == 2
    assert out["origins"]["terminals"]["audio_measure.band_energy"] == [
        "audio_measure.require_finite"]
    assert "blind" in out and set(out["blind"]) == {"unresolved_requires", "test_files"}, (
        "nothing may be declared blind that the fixed point now reaches")
    rows = {r["path"]: r for r in out["rows"]}
    assert rows["c_known_escape.py"]["candidate"] is True
    assert rows["c_known_escape.py"]["new"] is True
    assert rows["c_library_no_handler.py"]["candidate"] is False
    assert rows["c_chain_two_hop.py"]["candidate"] is True
    assert rows["c_chain_two_hop_guarded.py"]["candidate"] is False
    nan = rows["c_nan_two_hop.py"]
    assert (nan["nan_class"], nan["candidate"], nan["nan_sites"], nan["n_sites"]) == (
        True, False, 3, 3), nan
    assert rows["c_nan_mixed.py"]["candidate"] is True and not rows["c_nan_mixed.py"]["nan_class"]
    assert out["counts"]["nan_class"] == 1 and out["counts"]["nan_sites"] == 3
    assert "c_parameter_require.py" in {u["path"] for u in out["blind"]["unresolved_requires"]}


def test_main_rules_direct_is_the_1763_walk(tmp_path, monkeypatch, capsys):
    _main_tree(tmp_path, monkeypatch)
    assert erc.main(["--rules", "direct", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["rules"] == "direct"
    assert not [r["path"] for r in out["rows"] if r["candidate"]]


def test_main_refuses_with_exit_2_when_the_estimator_module_is_absent(
        tmp_path, monkeypatch, capsys):
    _main_tree(tmp_path, monkeypatch, replace={"audio_measure": "x = 1\n"})
    assert erc.main([]) == 2
    err = capsys.readouterr().err
    assert err.startswith("REFUSED") and "InsufficientEvidence" in err, err
