#!/usr/bin/env python3
"""Which refusal guards does a NaN walk straight through, and which boundaries
stop it? (#134)

    python3 tools/nan_guard_audit.py              # the audit, as a table
    python3 tools/nan_guard_audit.py --list       # every fails-open guard
    python3 tools/nan_guard_audit.py --check      # the standing check; exit 1 on a gap
    python3 tools/nan_guard_audit.py --sites       # every NaN-blind comparison site and its
                                                  # verdict (#1929); --ref origin/main to read
                                                  # main, not the checkout
    python3 tools/nan_guard_audit.py --sites --check  # exit 1 on an untriaged or stale site
    python3 tools/nan_guard_audit.py --aggregates  # every builtin max()/min() with a
                                                  # non-literal argument and its verdict
                                                  # (#2014); --ref reads another tree
    python3 tools/nan_guard_audit.py --aggregates --check  # exit 1 on an untriaged or stale site
                                                  # the same report prints COVERAGE DECISION (#2086):
                                                  # what each policy gates and leaves un-gated, and a
                                                  # scan of model/ and fpga/, from one walk

WHY THIS EXISTS

IEEE comparisons against NaN are always False, so the guard

    if float(np.abs(y).max()) <= 1e-9:
        raise Refused("silent")           # NaN <= 1e-9 is False -> "not silent"

does not merely miss a NaN, it is INVERTED by one: the check written to catch
bad values is the check bad values are most invisible to. #133 is the worked
example -- all-NaN audio passed seven checks in `refprofile.load_clip`
(profile membership, file present, byte count, sha256, sample rate, frame count,
not-silent) and loaded as a reference.

TWO HALVES, AND ONLY ONE OF THEM IS A GATE.

**The audit (default output) is a TRIAGE LIST, not a defect count.** It
classifies each refusal guard by what happens when its ordering comparisons are
forced False, which is what a NaN does to them:

    fails-open      the function CONTINUES -- a NaN reaching here is invisible
    fails-closed    the function REFUSES   -- `if not (x > t)` and friends
    indeterminate   the boolean structure does not decide it either way

A fails-open guard is only a defect if a NaN can actually reach it, and most
cannot: a guard on `len(x)`, `sel.sum()` or an `int(...)` is in the integer
domain where no NaN exists. Those are marked `int?` (a HEURISTIC on the operand
text, advisory only) so a reader can filter them out. Deciding reachability is
the human half of the audit and the tool does not pretend to do it.

**The boundary check (`--check`) is the gate, and it is deliberately narrow.**
Checking finiteness once per audio-entry boundary is tractable; rewriting a
hundred comparison guards is not, and would not help -- a value that reached
them is already a number. So `BOUNDARIES` below names each function where audio
ENTERS this repository from outside its own arithmetic, and `--check` asserts
that each one still contains a finiteness assertion in its own body. That
catches the regression this class of bug is really made of: a guard that is
quietly deleted or refactored away while the suite stays green (#113).

`--check` is asserted by `model/test_nan_invariance.py`, so `make verify` runs
it; the invariance property in that file is the dynamic half that no amount of
AST reading can replace.
"""
from __future__ import annotations

import argparse
import ast
import io
import pathlib
import re
import subprocess
import sys
import tarfile
import tokenize
from typing import NamedTuple

TOOLS = pathlib.Path(__file__).resolve().parent
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))
import vacuous_guard_audit as vga  # noqa: E402  -- the function walk every audit here shares

ROOT = pathlib.Path(__file__).resolve().parent.parent

#: The four files #134 names, in its own order.
AUDIT_FILES = (
    "model/audio_measure.py",
    "tools/run_case.py",
    "tools/refprofile.py",
    "model/reference_rigs.py",
)

#: Every function where audio ENTERS from outside this repository's own
#: arithmetic, and must therefore be proven to be numbers before anything
#: compares it with anything. `(file, qualified name, why it is a boundary)`.
#:
#: A function is on this list because audio arrives in it that nothing here
#: computed -- a WAV off the disk, a plugin host's buffer, a caller's array.
#: It is NOT on this list merely because it touches audio: `prepare()` is here
#: because every metric's input passes through it, `window()` is not, because
#: `prepare()` already vouched for what it slices.
BOUNDARIES = (
    ("model/audio_measure.py", "_as_float",
     "every estimator in the module ingests its signal through this one "
     "function; `finite=False` is the explicit, commented opt-out for the "
     "response-curve callers whose dB axis legitimately holds -inf/NaN"),
    ("tools/refprofile.py", "load_clip",
     "the frozen reference profile's reader -- #133's seven-check miss"),
    ("tools/refprofile.py", "write_clip",
     "the FREEZE side of the same cache: a hash vouches for the bytes, so "
     "non-finite audio must never become the bytes"),
    ("tools/refprofile.py", "render",
     "the decision to accept a plugin's clip INTO the profile, where the "
     "level floor it sits beside is the guard a NaN is invisible to"),
    ("tools/run_case.py", "load_reference",
     "the external reference corpus reader (a WAV this repository did not write)"),
    ("tools/run_case.py", "prepare",
     "both sides of every drum comparison pass through here before any metric "
     "sees them; it is the render path's boundary as well as the reference's"),
    ("model/reference_rigs.py", "render_midi_note",
     "the plugin host's output buffer -- a plugin in a wrong state (unlicensed, "
     "un-set-up, denormal-blowup) is exactly where non-finite audio comes from"),
    ("model/reference_rigs.py", "_PedalboardPlugin.render",
     "the OTHER plugin host's output buffer, the same boundary as "
     "`render_midi_note` under `pedalboard` -- and the one that went unchecked "
     "until #2106, so that a non-finite pedalboard render reached the rig's "
     "battery unasserted"),
)

#: What a refusal looks like in this repository.
REFUSAL_CALLS = ("_fail", "Refused", "KitRefused", "InsufficientEvidence",
                 "NonFiniteAudio", "level_refusal")

#: Forced to False by a NaN on either side.
FALSE_ON_NAN = (ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.Eq, ast.Is)
#: Forced to True by a NaN on either side.
TRUE_ON_NAN = (ast.NotEq, ast.IsNot)

#: Operand text that means "this cannot be a NaN": a count, a length, an index.
#: A HEURISTIC, for filtering the triage list only. Nothing is decided by it.
INT_DOMAIN_HINTS = ("len(", ".size", ".sum()", "int(", ".shape", "count_nonzero",
                    "n_", "_n", "len ", "nbins", "idx", "index")


class _Verdict:
    OPEN = "fails-open"
    CLOSED = "fails-closed"
    UNKNOWN = "indeterminate"


def _nan_value(node: ast.expr):
    """Three-valued evaluation of `node` with every ordering comparison forced
    to the value a NaN gives it. Returns True, False or None (unknown).

    This is the whole analysis, and it is small on purpose: the question "does
    this guard refuse when its comparisons are NaN-False" is a question about
    boolean structure, and boolean structure is exactly what an AST has."""
    if isinstance(node, ast.Compare):
        if any(isinstance(op, TRUE_ON_NAN) for op in node.ops):
            return True
        if all(isinstance(op, FALSE_ON_NAN) for op in node.ops):
            return False
        return None
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        v = _nan_value(node.operand)
        return None if v is None else (not v)
    if isinstance(node, ast.BoolOp):
        vals = [_nan_value(v) for v in node.values]
        if isinstance(node.op, ast.And):
            if any(v is False for v in vals):
                return False
            return True if all(v is True for v in vals) else None
        if any(v is True for v in vals):
            return True
        return False if all(v is False for v in vals) else None
    return None


def _refuses(body: list[ast.stmt]) -> bool:
    """Does this `if` body refuse, rather than fall through?"""
    for stmt in body:
        if isinstance(stmt, ast.Raise):
            return True
        if isinstance(stmt, ast.Return) and isinstance(stmt.value, ast.Call):
            fn = stmt.value.func
            name = fn.attr if isinstance(fn, ast.Attribute) else getattr(fn, "id", "")
            if name in REFUSAL_CALLS:
                return True
        # `return REFUSED, [...]` -- refprofile's verify() shape
        if isinstance(stmt, ast.Return) and isinstance(stmt.value, ast.Tuple):
            first = stmt.value.elts[0] if stmt.value.elts else None
            if isinstance(first, ast.Name) and first.id == "REFUSED":
                return True
    return False


class _Guard:
    def __init__(self, path: str, lineno: int, verdict: str, text: str, func: str):
        self.path, self.lineno, self.verdict, self.text, self.func = (
            path, lineno, verdict, text, func)

    @property
    def int_domain(self) -> bool:
        return any(h in self.text for h in INT_DOMAIN_HINTS)

    def __str__(self) -> str:
        mark = " [int?]" if self.int_domain else ""
        return f"{self.path}:{self.lineno} {self.func}: if {self.text}{mark}"


def _enclosing(tree: ast.Module) -> dict[int, str]:
    """line number -> qualified function name, for every line in a function."""
    out: dict[int, str] = {}

    def walk(node, prefix=""):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                name = f"{prefix}{child.name}"
                for ln in range(child.lineno, (child.end_lineno or child.lineno) + 1):
                    out.setdefault(ln, name)
                walk(child, prefix=f"{name}.")
            elif isinstance(child, ast.ClassDef):
                walk(child, prefix=f"{prefix}{child.name}.")
            else:
                walk(child, prefix=prefix)

    walk(tree)
    return out


def audit_file(rel: str, root: pathlib.Path = ROOT) -> list[_Guard]:
    """Every refusal guard in one file, classified."""
    src = (root / rel).read_text(encoding="utf-8")
    tree = ast.parse(src)
    where = _enclosing(tree)
    guards: list[_Guard] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.If) or not _refuses(node.body):
            continue
        if not any(isinstance(n, ast.Compare) for n in ast.walk(node.test)):
            continue
        v = _nan_value(node.test)
        verdict = (_Verdict.CLOSED if v is True
                   else _Verdict.OPEN if v is False else _Verdict.UNKNOWN)
        guards.append(_Guard(rel, node.test.lineno, verdict,
                             ast.unparse(node.test), where.get(node.lineno, "<module>")))
    return guards


#: The names `finite_checks` counts, as a per-FILE test as well: does this file
#: assert finiteness ANYWHERE? It says nothing about whether the call sits before a
#: given comparison, which is what the per-site verdicts below are for.
FINITENESS_NAMES = ("isfinite", "require_finite", "nonfinite_report", "isnan", "isinf")


def finite_checks(rel: str, root: pathlib.Path = ROOT) -> dict[str, int]:
    """qualified function name -> how many finiteness assertions its own body
    makes. A call to a helper whose NAME says finite counts, because that is
    how the boundary check is meant to be written."""
    src = (root / rel).read_text(encoding="utf-8")
    tree = ast.parse(src)
    where = _enclosing(tree)
    out: dict[str, int] = {}
    for node in ast.walk(tree):
        text = ""
        if isinstance(node, ast.Call):
            text = ast.unparse(node.func)
        if not text:
            continue
        if any(k in text for k in FINITENESS_NAMES):
            fn = where.get(node.lineno, "<module>")
            out[fn] = out.get(fn, 0) + 1
    return out


def boundary_gaps(root: pathlib.Path = ROOT) -> list[str]:
    """Which registered boundaries have NO finiteness assertion of their own.

    This is `--check`'s entire content, and the reason it is narrow: it does not
    guess where audio enters, it asserts that the places someone WROTE DOWN as
    entry points still check. Adding a reader without registering it here is a
    gap this cannot see -- which is why the dynamic property test exists too."""
    gaps = []
    by_file: dict[str, dict[str, int]] = {}
    for rel, func, _why in BOUNDARIES:
        if rel not in by_file:
            by_file[rel] = finite_checks(rel, root)
        if not by_file[rel].get(func):
            gaps.append(f"{rel}::{func} has no finiteness assertion in its own body")
    return gaps


# ---------------------------------------------------------------------------
# #1929: every comparison a NaN walks through, and what was decided about each
# ---------------------------------------------------------------------------
#
# `audit_file` above classifies REFUSAL guards by their boolean shape. This is
# the other half of the class: the two comparison FORMS a NaN passes through
# wherever they appear, in any file, whether or not they guard a refusal --
# filed as a triage list by #1870's closing search and decided site by site.
#
# The search is mechanical and the verdicts are not. A site is one LINE
# matching one of two shapes (#1929's regexes, verbatim):
#
#   A   abs\(.* - .*\)\s*>\s*[\w.]+      the comparison is False for a NaN
#   B   >\s*[A-Za-z_][\w.]*BOUND\b         the comparison is False for a NaN
#
# A match that begins inside a string literal is not a site: #1870's own
# docstring was the filed count's 71st line, and this file's table quotes every
# line it triages. `#` comment lines are skipped, as in the filed method.
#
# `SITE_VERDICTS` below is the triage, keyed by the line's text, so that
# EDITING a comparison -- not merely moving it -- asks for a fresh verdict.
#
# What `--sites --check` asserts, and what it does not. It asserts that the
# table is COMPLETE (every in-scope site has a verdict), FRESH (every verdict
# still names a site) and that every control a verdict names exists as a test.
# It cannot check that a verdict is TRUE: reading the operands is the human
# half, exactly as for `audit_file`. Each citation is a `file:line` a reader
# can check in seconds.
#
# Scope is #1929's: non-test .py under tools/, model/ and fpga/, excluding
# tools/probes/. Test files and tools/probes/ are counted and listed, not gated.
#
# BLIND SPOTS, stated rather than left to be found. The shapes are line
# regexes: a comparison wrapped across lines is not enumerated, and neither is
# a name that is exactly `BOUND` (shape B needs a character before the suffix)
# or a lowercase `..._bound`. Measured on origin/main @ dd0449e0, that hides
# nothing in scope: no such line outside test files and tools/probes/. The
# fails-closed form `not (abs(a - b) <= tol)` is not a site because it is True
# for a NaN; `max()` / `min()` is #1928's shape. A file that does not tokenise
# is scanned for `#` comments only, and is named in the output when that
# happens.

SHAPE_A = re.compile(r"abs\(.* - .*\)\s*>\s*[\w.]+")
SHAPE_B = re.compile(r">\s*[A-Za-z_][\w.]*BOUND\b")
SHAPES = (("A", SHAPE_A), ("B", SHAPE_B))
SITE_ROOTS = ("tools", "model", "fpga")

REACHABLE = "REACHABLE"
UNREACHABLE = "UNREACHABLE"
UNDETERMINED = "UNDETERMINED"
VERDICTS = (REACHABLE, UNREACHABLE, UNDETERMINED)


def _v(verdict: str, why: str, control: str | None = None) -> tuple:
    return (verdict, why, control)

#: The triage. `{_v}` is (verdict, why, control): `why` cites the path a NaN takes or
#: the guard that stops it, by `file:line` on the tree the verdict was written
#: against; `control` is `file::test`, the injected-NaN test that is red without the
#: assertion now in front of the comparison. A REACHABLE site with no `control` is
#: one still open -- either a repair on another branch or the #1929 follow-up.
#:
#: 71 sites on origin/main @ dd0449e0, and the same 71 at e2d1bae7 (non-test, outside tools/probes/):
#: 18 REACHABLE (6 repaired in #1929, 3 with a repair already
#: on another branch, 9 filed as one follow-up), 24 UNREACHABLE, 29 UNDETERMINED.
#:
#: WRONG BEFORE RIGHT (71 sites): 0 were first judged unreachable and then
#: found reachable -- the direction that hides a defect. Two were first judged
#: REACHABLE and then found unreachable: `tools/werner_fig4.py` L329 and L332, read
#: from `parse_content`'s `float(tok)` before `load_pdf`'s hash pin was read.
#: A path was also narrowed, not flipped: at `tools/cymbal_vca_clip.py` L999-L1008
#: only a NaN in FIRST position reaches the comparison -- `min()` / `max()` drop
#: any other NaN while `n` still counts it, which is #1928's shape and is in the
#: follow-up.
SITE_VERDICTS = {
    # --- REACHABLE, repaired here: an assertion names the field before the comparison (6) ---
    ('model/drift_probe.py', 'A',
     'if prev[n] is not None and v is not None and abs(v - prev[n]) > 1e-6:'):
        _v(REACHABLE,
           ("_run_tree() json.loads a historical tree's own stdout, where the driver prints "
           'json.dumps(float(v)). A NaN probe value arrives as NaN and the comparison is False '
           'on BOTH the finite->NaN and the NaN->finite transition, so neither is marked MOVED '
           '(measured).'),
           control='model/test_drift_probe.py::test_a_non_finite_probe_value_is_n_a_not_a_number'),
    ('tools/cymbal_vca_clip.py', 'A', 'if abs(float(got) - want) > 0.011:'):
        _v(REACHABLE,
           ("targets() reads m-origin.json's gap.bands.M.<key> through float(). Measured: a NaN "
           'in any of the four keys passes the drift guard and the file is recorded under '
           'verified_against.'),
           control='tools/test_cymbal_vca_clip.py::'
                  'test_targets_refuses_a_non_finite_m_origin_figure'),
    ('tools/cymbal_vca_clip.py', 'A',
     'if abs(per[T_RHO_WINDOW]["min"] - T_RHO_808_MIN) > 0.0011:'):
        _v(REACHABLE,
           ("targets() takes min() over low-tail.json's windows.<w>.fischer.*.rho.M.-10. "
           'Measured: a NaN that is the FIRST reading of the compared window leaves min = max '
           '= NaN and both guards pass.'),
           control='tools/test_cymbal_vca_clip.py::test_targets_refuses_a_non_finite_low_tail_rho'),
    ('tools/cymbal_vca_clip.py', 'A',
     'if abs(per[T_RHO_WINDOW][key] - RHO_M_808_RANGE[i]) > 0.0011:'):
        _v(REACHABLE,
           ('the max() half of the site above: the same first-position NaN leaves max = NaN and '
           'passes.'),
           control='tools/test_cymbal_vca_clip.py::test_targets_refuses_a_non_finite_low_tail_rho'),
    ('tools/cymbal_vca_clip.py', 'A', 'if abs(allmin - T_RHO_808_MIN_ANY_WINDOW) > 0.0011:'):
        _v(REACHABLE,
           ('targets() takes min() over the per-window minima. Measured: a NaN first in ANY '
           "window's readings leaves allmin = NaN and this passes."),
           control='tools/test_cymbal_vca_clip.py::'
                  'test_targets_refuses_a_non_finite_rho_in_any_window'),
    ('tools/cymbal_vca_drive.py', 'A',
     'drift = {b: round(got[b] - want[b], 3) for b in want if abs(got[b] - want[b]) > 0.005}'):
        _v(REACHABLE,
           ("balance_targets() reads balance.json's gap_db.<band>.gap_db through float() and "
           'compares it with nothing in between; json.loads admits a NaN literal and float() '
           "the string 'nan'. Measured: a NaN in either band is returned as data; +-inf is "
           'caught by the drift guard.'),
           control='tools/test_cymbal_vca_drive.py::test_balance_targets_refuses_a_non_finite_gap'),
    # --- REACHABLE, repair already on another branch (3) ---
    ('tools/cymbal_band_balance.py', 'A',
     'for k, v in peak_db.items() if abs(v - want_peak[k]) > FILTER_TOL_DB'):
        _v(REACHABLE,
           ('filter_record(): no finiteness call in this function. Repair in flight: #1837 (PR '
           '#1871).')),
    ('tools/cymbal_band_balance.py', 'A',
     'for k, v in pass_db.items() if abs(v - want_pass[k]) > FILTER_TOL_DB'):
        _v(REACHABLE,
           ('filter_record(): no finiteness call in this function. Repair in flight: #1837 (PR '
           '#1871).')),
    ('tools/cymbal_band_balance.py', 'A', 'and abs(entry["hz"] - CENTRE_HZ[band]) > 1e-6:'):
        _v(REACHABLE,
           ('schematic_tone_term(): no finiteness call in this function. Repair in flight: '
           '#1870 (PR #1950), which asserts hz finite a few lines above.')),
    # --- REACHABLE, filed as one follow-up (#1994) (9) ---
    ('tools/check_m1a_selection.py', 'A',
     'if raw[0] is None or abs(raw[0] - m) > 1e-5 or abs(raw[1] - r) > 1e-5:'):
        _v(REACHABLE,
           ("Follow-up: #1994. raw[0] is the record's properties['Envelope attack'].value, "
           'loaded at L191 through manifest.load_json_refused -- a json.loads that refuses '
           "decode errors only; a NaN passes 'record attack reading is not its own worst "
           "event'.")),
    ('tools/diagnose_m1a_harmonic_phase.py', 'A', 'if abs(mine - v) > 1e-6:'):
        _v(REACHABLE,
           ('Follow-up: #1994. v is a scored error out of the M1A record (RECORD, L523); a NaN '
           "passes 'scored error does not reproduce the record'.")),
    ('tools/external_claim.py', 'A', 'if got is None or abs(got - want) > 1e-6:'):
        _v(REACHABLE,
           ('Follow-up: #1994. got is a value the plugin host read back (a caller argument); a '
           "NaN passes the pin readback. The same function's level_dbfs < min_level_dbfs four "
           'lines above (L84) is False for a NaN level and is outside both shapes. No render '
           'harness calls assert_readback yet; only its test does.')),
    ('tools/measure_m1a_drive.py', 'A',
     'if prop.get("valid") and abs(base["properties"][name]["value"] - prop["value"]) > 1e-6:'):
        _v(REACHABLE,
           ("Follow-up: #1994. prop['value'] is read from results/M1A.json (RECORD); a NaN "
           "passes 'baseline ... does not reproduce results/M1A.json'.")),
    ('tools/measure_m1a_drive.py', 'A',
     ('if abs(mp["partials"][h]["range_db"] - '
     'phase["summaries"]["model"]["partials"][h]["range_db"]) > 1e-9:')):
        _v(REACHABLE,
           ("Follow-up: #1994. phase['summaries']['model']['partials'][h]['range_db'] is read "
           "from the phase report JSON; a NaN passes 'does not reproduce #219's model curves'.")),
    ('tools/measure_m5_operating_level.py', 'A',
     'if abs(abs(c["Gain"]) - abs(base["Gain"])) > 0.5:'):
        _v(REACHABLE,
           ("Follow-up: #1994. select() compares rows[str(d)]['M5A']['errors']['Gain'] out of a "
           "JSON rows file (json.loads, L185) with the baseline's; nothing asserts finiteness "
           'before it.')),
    ('tools/measure_m5_saw_drive.py', 'A', 'if abs(abs(c["Gain"]) - abs(be["Gain"])) > 0.5:'):
        _v(REACHABLE,
           ('Follow-up: #1994. the same expression on rows read from JSON at L182 (the L189 '
           'branch measures in process).')),
    ('tools/pekonen_coloration_probe.py', 'A', 'if abs(rec - now) > STALE_OURS_DB:'):
        _v(REACHABLE,
           ("Follow-up: #1994. rec is the recorded 'ours' harmonic level out of the reference "
           'JSON (load_reference, L99); a NaN passes the stale-ours guard and the row is '
           'emitted.')),
    ('tools/sensitivity.py', 'A', 'elif abs(recorded[value] - objective) > 0.05:'):
        _v(REACHABLE,
           ('Follow-up: #1994. recorded[value] is float(points[].objective) out of '
           'docs/sensitivity/*.json (load_records, json.loads); a NaN passes the transcription '
           'check. refuse_unmeasurable_objective checks the MEASURED column only.')),
    # --- UNREACHABLE: the entry cites the guard (24) ---
    ('fpga/ext_io_timing.py', 'A', 'if abs(want - got) > 5e-4:'):
        _v(UNREACHABLE,
           ('token grammar admits no nan/inf spelling: got is float() of a `-?[\\d.]+` capture '
           '(_OUTPUT_DELAY_RE, L257); want is a code constant.')),
    ('fpga/verify_live_midi.py', 'B', 'if sim.evq_peak > C.DEVICE_QUEUE_BOUND:'):
        _v(UNREACHABLE,
           ("integer, and the one shape-B site: evq_peak is uart_device_sim's event-queue "
           'high-water mark, initialised to 0 and raised by max() over a count '
           '(uart_device_sim.py:146, L328).')),
    ('fpga/verify_pads_top.py', 'A', 'elif abs(got_ready - exp["ready"]) > 4:'):
        _v(UNREACHABLE,
           ("integer: got_ready is int(m.group(3)) (L401) and exp['ready'] is "
           "boot_ready_cycle's cycle count.")),
    ('fpga/verify_pads_top.py', 'A', 'if kind == "boot" and abs(g[0] - f) > 1:'):
        _v(UNREACHABLE,
           ("integer: g[0] comes from _ints() (L381) and f from boot_apply_frames' integer "
           'frame arithmetic.')),
    ('fpga/verify_uart_bridge.py', 'A', 'if abs(want[0] - got[0]) > tol:'):
        _v(UNREACHABLE,
           ("integer: got[0] is int(row[0]) (L713) and want[0] is the contract's integer "
           'apply_frame.')),
    ('model/discrimination_features.py', 'A',
     'assert abs(366.4 / p - round(366.4 / p)) > 0.02, (T, p)'):
        _v(UNREACHABLE,
           ('raises first: round() raises ValueError on a NaN before the comparison is '
           'evaluated.')),
    ('model/ladder_headroom.py', 'A', 'if int(np.abs(rom[idx] - want).max()) > 1:'):
        _v(UNREACHABLE,
           ('raises first: int() of the deviation raises ValueError on a NaN before the '
           'comparison is evaluated.')),
    ('model/tom_drop_docs.py', 'A', 'if abs(law["excess_at_reference"] - shipped) > 5e-4:'):
        _v(UNREACHABLE,
           ('token grammar admits no nan/inf spelling: float() of a `[\\d.]+` capture (_EXCESS, '
           'L113); the other operand is a drums_fx constant.')),
    ('model/tom_drop_docs.py', 'A', 'if abs(stated - shipped_value) > 5e-3:'):
        _v(UNREACHABLE,
           ('token grammar admits no nan/inf spelling: float() of a `[\\d.]+` capture (_A0_ROW '
           '/ _G_ROW, L114-115); the other operand is a drums_fx constant.')),
    ('model/tom_drop_docs.py', 'A', 'if abs(v_shipped - dx.TOM_DROP_RATIO) > 5e-4:'):
        _v(UNREACHABLE,
           ('token grammar admits no nan/inf spelling: float() of a `[\\d.]+` capture '
           '(_SHIPPED_ROW, L117); the other operand is a drums_fx constant.')),
    ('model/tom_pitch_probe.py', 'A',
     'if np.abs(x).max() >= 1.0 - 1e-9 or int(np.sum(np.abs(x) > 0.999)) > 2:'):
        _v(UNREACHABLE,
           ('the comparison the shape finds is int(np.sum(...)) > 2, an integer count. '
           "Follow-up: #1994. the same line's clip guard np.abs(x).max() >= 1.0 - 1e-9 and "
           "L318's pk <= 0 are both False for a NaN, and read_wav passes float-sample WAV data "
           'through; whether a NaN-bearing file reaches a reported number was not determined '
           '(a synthetic one was REFUSED later for an unrelated reason).')),
    ('tools/clap_d12a_probe.py', 'A', '"caught": bool(abs(v - want) > KNOWN_ANSWER_TOL_DB)}'):
        _v(UNREACHABLE,
           ('direction: a NaN mutant reads caught = False, and the gate needs every mutant '
           'caught (L370-372): red, not green.')),
    ('tools/compare_ladder_candidates.py', 'A',
     'abs(r["moving_tanh"] - r["held_tanh"]) > 1e-9 for r in good),'):
        _v(UNREACHABLE,
           ('count: moving_tanh and held_tanh are operation counts out of last_cost, not '
           'measurements.')),
    ('tools/measure_m5a_pulse_duty.py', 'A', 'if abs(len(ref_segment) - len(pcm)) > 128:'):
        _v(UNREACHABLE,
           'integer: len() of two arrays.'),
    ('tools/measure_m5a_signal_path.py', 'A', 'if abs(len(ref_segment) - len(pcm)) > 128:'):
        _v(UNREACHABLE,
           'integer: len() of two arrays.'),
    ('tools/measure_promoted_bands.py', 'A',
     'got == got and abs(100.0 * (got / f_bar - 1.0)) > GLIDE_NOT_THE_MEAN_PCT,'):
        _v(UNREACHABLE,
           ('the same expression tests got == got first, which is False for a NaN and '
           'short-circuits the comparison.')),
    ('tools/measure_repeatability.py', 'A',
     'while k > 0 and abs(m[k - 1]) > frac * pk and j - k < 2000:'):
        _v(UNREACHABLE,
           ("the shape's subtraction is the index, not an operand, and the operand is finite by "
           'construction: every recording reaches refine_onset through load(), which refuses a '
           'non-finite peak with `not (0.0 < pk <= 1.0)` (L146); the other callers pass loaded '
           'or synthesised audio.')),
    ('tools/measure_repeatability.py', 'A',
     'if len(gaps) and (np.abs(gaps - 1.0) > BEAT_TOL).any():'):
        _v(UNREACHABLE,
           ('integer: gaps are integer onset-index differences over a finite beat; a non-finite '
           'beat raises in round(len(m) / beat) (L1053) first.')),
    ('tools/mono_m5a_score.py', 'A', 'if abs(len(ref_segment) - len(ours)) > 128:'):
        _v(UNREACHABLE,
           'integer: len() of two arrays.'),
    ('tools/score_m5a_i2s.py', 'A',
     'or abs(float(match.group(3)) - 100.0 * effective_duty) > 0.01):'):
        _v(UNREACHABLE,
           ('token grammar admits no nan/inf spelling: float() of a `(\\d+(?:\\.\\d+)?)` '
           'capture (L78-81); the other operand is DUTY / CYCLE constants.')),
    ('tools/score_m5a_i2s.py', 'A',
     'and abs(controls["saw_volume_correction_db"] - saw_volume_correction_db) > 0.00001):'):
        _v(UNREACHABLE,
           ('token grammar admits no nan/inf spelling: float() of a `[+-]?\\d+(?:\\.\\d+)?` '
           'capture (L79-80); the other operand is a caller constant.')),
    ('tools/werner_fig4.py', 'A', 'if (abs(y0 - y1) < 1e-6 and abs(x1 - x0) > 0.9 * w'):
        _v(UNREACHABLE,
           ('hash pin: the content stream exists only from the PDF load_pdf admits by SHA-256 '
           '(W14B_SHA256, L907-925) before curves() / level_tilt() parse it. WRONG BEFORE '
           "RIGHT: first judged reachable from parse_content's float(tok) alone, which accepts "
           "'nan' and '1e999'.")),
    ('tools/werner_fig4.py', 'A', 'if (abs(x0 - x1) < 1e-6 and abs(y1 - y0) > 0.9 * h'):
        _v(UNREACHABLE,
           ('hash pin: the content stream exists only from the PDF load_pdf admits by SHA-256 '
           '(W14B_SHA256, L907-925) before curves() / level_tilt() parse it. WRONG BEFORE '
           "RIGHT: first judged reachable from parse_content's float(tok) alone, which accepts "
           "'nan' and '1e999'.")),
    ('tools/werner_fig4.py', 'A', 'if abs(db - round(db / db_step) * db_step) > db_tol:'):
        _v(UNREACHABLE,
           ('raises first: round(db / db_step) raises ValueError on a NaN db and OverflowError '
           'on an inf before the comparison is evaluated; db_step and db_tol are finite by '
           'construction (integer tick labels).')),
    # --- UNDETERMINED: the entry says what would settle it (29) ---
    ('fpga/verify_sd_dac.py', 'A',
     'if known_inband is None or abs(known_inband - 70.0) > 0.5:'):
        _v(UNDETERMINED,
           ('ordering not checked: this file contains a finiteness call elsewhere, and whether '
           "it vouches for this comparison's operands was not traced. The file's one call is "
           'not in check_estimator.')),
    ('model/audio_measure.py', 'A', 'if abs(b - top) > MAX_PLATEAU_EXTRAPOLATION_DB:'):
        _v(UNDETERMINED,
           ('ordering not checked: this file contains a finiteness call elsewhere, and whether '
           "it vouches for this comparison's operands was not traced.np.isfinite(g) selects "
           "the curve's points at L2180, in the same function; whether b and top derive only "
           'from that selection was not traced.')),
    ('model/audio_measure.py', 'A', 'return float(np.mean(np.abs(c - mid) > 0.5 * half))'):
        _v(UNDETERMINED,
           ('ordering not checked: this file contains a finiteness call elsewhere, and whether '
           "it vouches for this comparison's operands was not traced.The deviation abs(c - "
           'mid) > 0.5 * half counts a NaN as not deviating.')),
    ('model/audio_measure.py', 'A', 'if min(abs(d - duty), abs((1 - d) - duty)) > duty_tol:'):
        _v(UNDETERMINED,
           ('ordering not checked: this file contains a finiteness call elsewhere, and whether '
           "it vouches for this comparison's operands was not traced. A NaN duty makes the "
           'comparison False, so the guard cannot fire; no finiteness call sits inside '
           'waveform_matches.')),
    ('model/bd_excitation_probe.py', 'A',
     'if abs(ref[TARGET] - PUBLISHED_REF) > PUBLISHED_TOL:'):
        _v(UNDETERMINED,
           ('ordering not checked: this file contains a finiteness call elsewhere, and whether '
           "it vouches for this comparison's operands was not traced. The file's one call is "
           'not in check_preconditions.')),
    ('model/bd_excitation_probe.py', 'A',
     'if abs(ours[TARGET] - PUBLISHED_OURS) > PUBLISHED_TOL:'):
        _v(UNDETERMINED,
           ('ordering not checked: this file contains a finiteness call elsewhere, and whether '
           "it vouches for this comparison's operands was not traced. The file's one call is "
           'not in check_preconditions.')),
    ('model/discrimination_features.py', 'A', 'if abs(x - y) > tol:'):
        _v(UNDETERMINED,
           ('ordering not checked: this file contains a finiteness call elsewhere, and whether '
           "it vouches for this comparison's operands was not traced. _rate_gaps() takes both "
           'operands from its callers; no finiteness call sits inside it.')),
    ('model/discrimination_features.py', 'A',
     'if abs(sa[k] - sb[k]) / max(abs(sa[k]), abs(sb[k]), 1e-6) > 0.12:'):
        _v(UNDETERMINED,
           ('ordering not checked: this file contains a finiteness call elsewhere, and whether '
           "it vouches for this comparison's operands was not traced. A self-check function "
           'inside a non-test file.')),
    ('model/discrimination_features.py', 'A',
     'if abs(x - y) / max(abs(x), abs(y), 1.0) > 1e-6]'):
        _v(UNDETERMINED,
           ('ordering not checked: this file contains a finiteness call elsewhere, and whether '
           "it vouches for this comparison's operands was not traced. A self-check function "
           'inside a non-test file.')),
    ('model/reference_rigs.py', 'A', 'if abs(held - float(val)) > tol:'):
        _v(UNDETERMINED,
           ('ordering not checked: this file contains a finiteness call elsewhere, and whether '
           "it vouches for this comparison's operands was not traced.")),
    ('model/reference_rigs.py', 'A',
     'if abs(landed - best["raw_held"]) > self.p.raw_tolerance(idx):'):
        _v(UNDETERMINED,
           ('ordering not checked: this file contains a finiteness call elsewhere, and whether '
           "it vouches for this comparison's operands was not traced.")),
    ('model/reference_rigs.py', 'A',
     'if abs(landed - chosen["raw_held"]) > self.p.raw_tolerance(idx):'):
        _v(UNDETERMINED,
           ('ordering not checked: this file contains a finiteness call elsewhere, and whether '
           "it vouches for this comparison's operands was not traced.")),
    ('model/rig_qualification.py', 'A', 'if abs(ratio / want - 1.0) > tol:'):
        _v(UNDETERMINED,
           ('ordering not checked: this file contains a finiteness call elsewhere, and whether '
           "it vouches for this comparison's operands was not traced.")),
    ('model/sound_report.py', 'A',
     'if last is None or abs(float(last) - float(value)) > 1e-9:'):
        _v(UNDETERMINED,
           ('ordering not checked: this file contains a finiteness call elsewhere, and whether '
           "it vouches for this comparison's operands was not traced.last and value are "
           "float()s of a lock's changelog entry; a NaN here would pass the lock comparison.")),
    ('tools/analyse_m1a_phase_cycle.py', 'A',
     'if abs(model["drift_hz"] - drift) > DRIFT_TOL * abs(drift):'):
        _v(UNDETERMINED,
           ('computed in process, with no record or file between the computation and the '
           'comparison; whether the estimator can emit a non-finite value was not analysed. '
           "Both drifts come from this file's measure().")),
    ('tools/confirm_m5_saw_drive.py', 'A',
     'if abs(c["intended_dbfs"] - b["intended_dbfs"]) > 1.5:'):
        _v(UNDETERMINED,
           ('computed in process, with no record or file between the computation and the '
           'comparison; whether the estimator can emit a non-finite value was not analysed. '
           'point() goes through require_measured, which checks PRESENCE only '
           '(mono_artifact_probe.py:355).')),
    ('tools/cymbal_tone_render.py', 'A',
     'if (want is None) != (got is None) or (want is not None and abs(want - got) > 1e-6):'):
        _v(UNDETERMINED,
           ('computed in process, with no record or file between the computation and the '
           'comparison; whether the estimator can emit a non-finite value was not analysed. '
           "tn.chosen()'s poles, after tn.check() passes; no path to a NaN was constructed or "
           'excluded.')),
    ('tools/cymbal_tone_render.py', 'A', 'if abs(a - b) > 1e-3:'):
        _v(UNDETERMINED,
           ('computed in process, with no record or file between the computation and the '
           'comparison; whether the estimator can emit a non-finite value was not analysed. '
           'tn.tone_gain_db(), after tn.check() passes; no path to a NaN was constructed or '
           'excluded.')),
    ('tools/diagnose_m1a_harmonic_phase.py', 'A',
     'if abs(wrap(iso["psi_deg"] - psi_ref[i])) > 5.:'):
        _v(UNDETERMINED,
           ('computed in process, with no record or file between the computation and the '
           'comparison; whether the estimator can emit a non-finite value was not analysed. '
           "iso['psi_deg'] is relative_phase() on the model's own render.")),
    ('tools/f1_level_capture.py', 'A', 'if abs(low - frozen_open_low) > OPEN_GUARD_DB:'):
        _v(UNDETERMINED,
           ('ordering not checked: this file contains a finiteness call elsewhere, and whether '
           "it vouches for this comparison's operands was not traced.y is finite-checked at "
           'L195, in the same function; whether low derives only from y was not traced.')),
    ('tools/measure_m5_pulse_cutoff.py', 'A',
     'if abs(abs(ce["Gain"]) - abs(be["Gain"])) > 0.5:'):
        _v(UNDETERMINED,
           ('computed in process, with no record or file between the computation and the '
           'comparison; whether the estimator can emit a non-finite value was not analysed. '
           "rows[cut]['M5A']['errors'] comes from phrase().")),
    ('tools/mono_artifact_probe.py', 'A', 'return abs(dirty - clean) > MOVE_DB'):
        _v(UNDETERMINED,
           ('ordering not checked: this file contains a finiteness call elsewhere, and whether '
           "it vouches for this comparison's operands was not traced.")),
    ('tools/performance_suite.py', 'A', 'entered = i > 0 and abs(d[i - 1]) > knee'):
        _v(UNDETERMINED,
           ('ordering not checked: this file contains a finiteness call elsewhere, and whether '
           "it vouches for this comparison's operands was not traced.")),
    ('tools/phase_aware_m1a.py', 'A', 'if abs(have - want) > 1e-6:'):
        _v(UNDETERMINED,
           ('ordering not checked: this file contains a finiteness call elsewhere, and whether '
           "it vouches for this comparison's operands was not traced.")),
    ('tools/preparation_contract.py', 'A', 'if abs(lead - want) > LEAD_TOLERANCE_SAMPLES:'):
        _v(UNDETERMINED,
           ('ordering not checked: this file contains a finiteness call elsewhere, and whether '
           "it vouches for this comparison's operands was not traced.y is finite-masked at "
           'L127, in the same function; whether lead derives only from y was not traced.')),
    ('tools/preparation_contract.py', 'A',
     'abs(sa["lead_samples"] - sb["lead_samples"]) > LEAD_TOLERANCE_SAMPLES:'):
        _v(UNDETERMINED,
           ('ordering not checked: this file contains a finiteness call elsewhere, and whether '
           "it vouches for this comparison's operands was not traced.")),
    ('tools/stage_case.py', 'A', 'if abs(region["tau_ms"] - float(fit["tau_ms"])) > 1e-6:'):
        _v(UNDETERMINED,
           ('ordering not checked: this file contains a finiteness call elsewhere, and whether '
           "it vouches for this comparison's operands was not traced.The L378 guard asserts "
           "fit['tau_ms'] finite on the line before; whether region['ok'] vouches for "
           "region['tau_ms'] was not traced.")),
    ('tools/tone_stage_schematic.py', 'A',
     'p: ("MOVED" if abs(got[p] - clean[p]) > tol * scale else "BLIND")'):
        _v(UNDETERMINED,
           ('ordering not checked: this file contains a finiteness call elsewhere, and whether '
           "it vouches for this comparison's operands was not traced. The file's one call is "
           'not in sensitivity_control_matrix.')),
    ('tools/tone_stage_schematic.py', 'A', 'if abs(alpha - ALPHA_K1) > 1e-3:'):
        _v(UNDETERMINED,
           ('ordering not checked: this file contains a finiteness call elsewhere, and whether '
           "it vouches for this comparison's operands was not traced. The file's one call is "
           'not in check.')),
}


class Site(NamedTuple):
    path: str
    lineno: int
    shape: str
    text: str
    is_test: bool
    in_probes: bool

    @property
    def in_scope(self) -> bool:
        return not (self.is_test or self.in_probes)

    @property
    def key(self) -> tuple:
        return (self.path, self.shape, self.text)

    @property
    def label(self) -> str:
        """What a gap message quotes for the site."""
        return self.text


def is_test_path(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return (name.startswith("test_") or name.endswith("_test.py")
            or "conftest" in name or "/tests/" in path)


def _string_spans(src: str) -> list | None:
    """(start_row, start_col, end_row, end_col) of every string-literal token,
    docstrings included -- or None when the file does not tokenise."""
    spans = []
    try:
        for tok in tokenize.generate_tokens(io.StringIO(src).readline):
            if tok.type == tokenize.STRING or tok.type == FSTRING_MIDDLE:
                spans.append((*tok.start, *tok.end))
    except (tokenize.TokenError, SyntaxError, IndentationError, ValueError):
        return None
    return spans


#: `tokenize.FSTRING_MIDDLE` exists from Python 3.12; the audit must not depend on it.
FSTRING_MIDDLE = getattr(tokenize, "FSTRING_MIDDLE", -1)


def _inside(row: int, col: int, spans) -> bool:
    return any((sr, sc) <= (row, col) < (er, ec) for sr, sc, er, ec in spans)


def py_sources(ref: str | None = None, root: pathlib.Path = ROOT,
               roots: tuple = SITE_ROOTS) -> dict[str, str]:
    """path -> source for every .py under `roots`.

    `ref=None` reads the working tree. A ref is read with `git archive`, never
    from a checkout: a fact about main is read from origin/main (CLAUDE.md)."""
    if ref is None:
        out = {}
        for d in roots:
            for p in sorted((root / d).rglob("*.py")):
                out[p.relative_to(root).as_posix()] = p.read_text(
                    encoding="utf-8", errors="replace")
        return out
    if not _git(root, "rev-parse", "--verify", "--quiet", ref):
        raise SystemExit(f"REFUSED: {ref} is not a revision in {root}")
    # `git archive` refuses the whole call if one pathspec matches nothing, so
    # only the roots this tree has are asked for.
    have = [d for d in roots
            if _git(root, "ls-tree", "-d", "--name-only", ref, "--", d).strip()]
    if not have:
        return {}
    git = subprocess.run(["git", "-C", str(root), "archive", "--format=tar", ref,
                          *have], capture_output=True)
    if git.returncode != 0:
        raise SystemExit(f"REFUSED: git archive {ref} {' '.join(have)}: "
                         f"{git.stderr.decode(errors='replace').strip()[:200]}")
    out = {}
    with tarfile.open(fileobj=io.BytesIO(git.stdout)) as tar:
        for m in tar:
            if m.isfile() and m.name.endswith(".py"):
                out[m.name] = tar.extractfile(m).read().decode("utf-8", errors="replace")
    return out


def comparison_sites(sources: dict[str, str]) -> tuple[list[Site], list[str]]:
    """Every shape A / B line in the `.py` files of `sources`, and the files
    that did not tokenise."""
    sites: list[Site] = []
    untokenised: list[str] = []
    for path, src in sources.items():
        if not path.endswith(".py"):
            continue
        spans = _string_spans(src)
        if spans is None:
            untokenised.append(path)
            spans = []
        for i, line in enumerate(src.splitlines(), 1):
            if line.lstrip().startswith("#"):
                continue
            for shape, rx in SHAPES:
                m = rx.search(line)
                if m and not _inside(i, m.start(), spans):
                    sites.append(Site(path, i, shape, " ".join(line.split()),
                                      is_test_path(path), path.startswith("tools/probes/")))
    return sites, untokenised


def _key_text(key: tuple) -> str:
    return "(" + ", ".join(repr(part) for part in key) + ")"


def triage_gaps(sites: list, root: pathlib.Path = ROOT, table: dict | None = None,
                table_name: str = "SITE_VERDICTS", what: str = "comparison") -> list[str]:
    """`--sites --check`'s entire content, and `--aggregates --check`'s: what a
    verdict table gets wrong about the tree. An empty list is the all-clear;
    anything else is a gap with its fix."""
    table = SITE_VERDICTS if table is None else table
    gaps = []
    live = {s.key for s in sites if s.in_scope}
    for s in sites:
        if s.in_scope and s.key not in table:
            gaps.append(f"UNTRIAGED {s.path}:{s.lineno} [{s.shape}] {s.label}\n"
                        f"    add an entry to tools/nan_guard_audit.py::{table_name} keyed\n"
                        f"    {_key_text(s.key)}")
    for key in sorted(table):
        if key not in live:
            gaps.append(f"STALE verdict names a line that is no longer a site: {key}\n"
                        f"    the {what} was edited, moved or deleted; re-triage or drop "
                        "the entry")
    for key, (verdict, _why, control) in sorted(table.items()):
        if verdict not in VERDICTS:
            gaps.append(f"BAD-VERDICT {verdict!r} (not one of {VERDICTS}): {key}")
        if control is None:
            continue
        f, _, name = control.partition("::")
        p = root / f
        if not p.is_file() or f"def {name}(" not in p.read_text(encoding="utf-8"):
            gaps.append(f"CONTROL-MISSING {control}, named by {key[0]} {key[1]}: the injected-NaN "
                        "control a REACHABLE verdict cites must exist")
    return gaps


def _git(root: pathlib.Path, *a: str) -> str:
    try:
        r = subprocess.run(["git", "-C", str(root), *a], capture_output=True,
                           text=True, timeout=20)
    except Exception:
        return ""
    return r.stdout.strip() if r.returncode == 0 else ""


def tree_label(ref: str | None, root: pathlib.Path = ROOT) -> str:
    """Which tree the numbers below describe, and whether it is main's. A count
    read from a stale checkout is indistinguishable from a current one."""
    if ref:
        return f"{ref} @ {_git(root, 'rev-parse', '--short=8', ref) or '?'}"
    head = _git(root, "rev-parse", "--short=8", "HEAD") or "?"
    dirty = _git(root, "status", "--porcelain", "--", *SITE_ROOTS)
    return f"working tree @ {head}" + (" (dirty)" if dirty else "")


def sites_main(gate: bool, ref: str | None, root: pathlib.Path = ROOT) -> int:
    sources = py_sources(ref, root)
    sites, untokenised = comparison_sites(sources)
    scoped = [s for s in sites if s.in_scope]
    by_verdict = {v: 0 for v in VERDICTS}
    files_with_call = {path for path, src in sources.items()
                       if any(k in src for k in FINITENESS_NAMES)}
    for s in scoped:
        by_verdict[SITE_VERDICTS[s.key][0]] += 1
    a = [s for s in sites if s.shape == "A"]
    print(f"NaN-blind comparison sites, read from {tree_label(ref, root)}")
    behind = _git(root, "rev-list", "--count", "HEAD..origin/main")
    if behind.isdigit() and int(behind) and ref is None:
        print(f"!! THIS TREE IS {behind} COMMITS BEHIND origin/main. The lines below describe "
              "that older tree, not main. Use --ref origin/main.")
    print(f"  shape A: {len(a)} lines ({sum(s.is_test for s in a)} in test files, "
          f"{sum(s.in_probes and not s.is_test for s in a)} in tools/probes/)   "
          f"shape B: {len(sites) - len(a)} lines")
    n_no = sum(1 for s in scoped if s.path not in files_with_call)
    n_yes = len(scoped) - n_no
    print(f"  in scope (non-test, outside tools/probes/): {len(scoped)} sites in "
          f"{len({s.path for s in scoped})} files = {n_yes} in files with a finiteness call "
          f"somewhere + {n_no} in files with none")
    print("  verdicts: " + ", ".join(f"{by_verdict[v]} {v}" for v in VERDICTS)
          + f"   table: {len(SITE_VERDICTS)} entries")
    for s in scoped:
        verdict, why, control = SITE_VERDICTS.get(s.key, ("<no verdict>", "", None))
        mark = " +" if control else ""
        print(f"{s.path}:{s.lineno} [{s.shape}] {verdict}{mark}  {why}")
    out = [s for s in sites if not s.in_scope]
    if out:
        print(f"\nnot in scope, not triaged ({len(out)}): "
              + " ".join(f"{s.path}:{s.lineno}" for s in out))
    if untokenised:
        print(f"\nDID NOT TOKENISE (scanned for # comments only): {', '.join(untokenised)}")
    print("\n'+' marks a REACHABLE site whose injected-NaN control exists. A verdict is a reading "
          "of the operands, not a proof: each cites its guard or its path.")
    if not gate:
        return 0
    gaps = triage_gaps(sites, root)
    for g in gaps:
        print(f"GAP      {g}")
    if gaps:
        print(f"\n{len(gaps)} gap(s) against tools/nan_guard_audit.py::SITE_VERDICTS. A comparison "
              "a NaN walks through was added or changed without a verdict.")
        return 1
    print("OK       every in-scope site has a verdict and every verdict names a site")
    return 0


# ---------------------------------------------------------------------------
# #2014: every builtin max() / min() a NaN can be dropped by, and what was
# decided about each
# ---------------------------------------------------------------------------
#
# The third shape. `max()` / `min()` keep their FIRST argument and replace it
# only when a later one compares greater (or smaller), and a NaN compares with
# nothing: a NaN that is not the first argument is DROPPED and the aggregate
# stays finite, merely smaller (or larger) than it should be. #1928 measured
# one: a non-finite figure-route bound in the decay band turned rule-bind's
# widest tone bound from 21.3 dB into 14.7 dB and the property PASSED against
# the smaller number. A NaN that IS the first argument is returned, which is
# #1929's shape one comparison later.
#
# A site is one call, found by an AST walk over `vacuous_guard_audit`'s
# function walk and keyed by its text, so EDITING a call -- not merely moving
# it -- asks for a fresh verdict:
#
#   * the call is to the BUILTIN `max` / `min`, a bare name: `np.max` and
#     friends propagate a NaN and are not this shape, and neither is a
#     `sorted(...)[0]`;
#   * at least one argument is not a literal, because a literal cannot be a NaN;
#   * it sits in a function under AGGREGATE_ROOTS whose name matches
#     AGGREGATE_NAME -- `vacuous_guard_audit.VERDICT_NAME`, widened as the
#     filing widened it -- or that is registered in AGGREGATE_REGISTRY. A nested
#     def is visited as its own function, never as part of the enclosing one.
#
# THE FILED COUNT, REPRODUCED, AND THE DIFFERENCE. #2014 filed 48 sites in 16
# files, 28 of them in 8 files with no finiteness call anywhere, from a walk
# whose population test -- read back off its own 48 lines -- was "the FIRST
# argument is a comprehension, an `x.values()` / `.items()`, a `list()` /
# `abs()` / `float()` call or a subscript". `_filed_population` is that test
# and the report prints it as a subtotal, so
# `--aggregates --ref origin/feature/issue-1928` reproduces 48 / 16 and 28 / 8
# at 52d756ac -- e2d1bae7 plus #1928's two commits, the tree the filing
# counted, 2026-11-28 -- and at 616b8d63, origin/main the day this was
# written: 48 sites in 16 files, 20 in the 8 files with a finiteness call
# and 28 in the 8 without. That test did not count a bare name, although the
# filing's method lists one, and a bare name is where most of this shape
# lives: a population held in a local (`max(err)`), a running accumulator's
# other operand (`worst = max(worst, abs(db - ref))`), a non-literal argument
# after a first one that is not a population (`max(math.log2(lo / p) ..., ...)`).
# The rule here counts them: with `rebalance` registered, 118 sites in 33
# files on each of those trees -- the filed 48, `rebalance`'s own `min()`
# (a first-argument population the filed walk missed only because nothing in
# the function's name matches), and 68 beyond both (counts as of 177e38a3, which added
# `xdist_run_table.render_summary`'s three). #2086 registered two more producers
# for 120; the other 68 are the same.
#
# WHAT THE GATE IS BLIND TO, stated rather than left to be found:
#
#   * THE NAME FILTER, BY DECISION (#2086). A function that refuses but is named
#     for neither a verdict nor a property (`rebalance`, `measure`, `capture`)
#     is not visited unless registered, and the report counts what that hides
#     on every run under NOT GATED and under COVERAGE DECISION, which prints
#     both policies' gated / not-gated counts from one walk. The filter is the
#     filed walk's; every function is the audit's job
#     (`vacuous_guard_audit.py`), not a per-site table's. `AGGREGATE_REGISTRY`
#     carries the decision and what would reopen it.
#   * An alias: `builtins.max`, `from builtins import max as biggest`, or a
#     local rebinding is not a bare `max` / `min`.
#   * `model/` and `fpga/`: the filing scanned `tools/` only, so the gate does.
#     #2086 scans them (`AGGREGATE_SCAN_ROOTS`, printed under COVERAGE DECISION
#     with the gate's exclusions) and does not gate them: 37 + 22 name-matched
#     sites would each need a verdict. That backlog is #2320.
#   * Whether a verdict is TRUE. Reading the operands is the human half, as it
#     is for `audit_file`; each entry cites the guard that stops the NaN or the
#     path it takes, by `file:line` on the tree the verdict was written against.

AGGREGATES = ("max", "min")
AGGREGATE_ROOTS = ("tools",)
AGGREGATE_NAME = re.compile(vga.VERDICT_NAME.pattern[:-1]
                            + r"|propert|score|report|summar|rank|decide)", re.I)
#: The filing's per-file heuristic, which lists `is_finite_number` as well.
AGGREGATE_FINITE_NAMES = FINITENESS_NAMES + ("is_finite_number",)
_POPULATION_VIEWS = ("values", "items")
_POPULATION_CALLS = ("list", "abs", "float")

#: Functions the name filter misses whose max() / min() still decides a number
#: that ships. `(file, qualified name, why it is verdict-shaped)`.
#:
#: THE COVERAGE DECISION (#2086), recorded here because this tuple IS the
#: policy. The gate visits a function that is named for a verdict or
#: registered; a function that REFUSES but is neither is counted under NOT
#: GATED and not triaged. The alternative -- visiting every refusing function
#: (`vacuous_guard_audit.is_verdict_shaped`) -- was measured on origin/main @
#: c4fd3043 with this tuple holding `rebalance` alone, same roots, same
#: exclusions, same call predicate (`policy_counts` prints it on every run):
#: 204 more sites in 79 functions would enter scope, every one UNTRIAGED, so
#: `--aggregates --check` and `make verify` would go red until someone had
#: read all 204. Registering the two producers whose numbers reach a shipped
#: verdict instead gates their sites and leaves 201 sites in 77 functions
#: counted, not hidden. What would reopen the choice: a NOT GATED function
#: shown to feed a record, a scorecard or a refusal's text -- register it
#: here, as `measured_energies` and `truncation_control` are below.
AGGREGATE_REGISTRY = (
    ("tools/cymbal_band_balance.py", "rebalance",
     "its min() is the anchor every band of the ablation is scaled by, and "
     "nothing in the name says so"),
    ("tools/cymbal_m_origin.py", "measured_energies",
     "its min() decides which low-tail rows feed `gap()`'s headline -- the 808 "
     "count above the chain's bound and the median gap -- and the name says "
     "neither verdict nor property (#2086)"),
    ("tools/werner_fig9.py", "truncation_control",
     "its max() is `worst_error_db`, the number `check()`'s property 6 passes "
     "or fails on; the filter visits `check` and not the producer (#2086)"),
)


def _filed_population(arg: ast.expr) -> bool:
    """The filed walk's population test, on the FIRST argument: a comprehension;
    `x.values()` / `x.items()`; `list()` / `abs()` / `float()`; a subscript.
    Not a bare name, which is the difference this module counts."""
    if isinstance(arg, (ast.GeneratorExp, ast.ListComp, ast.SetComp, ast.DictComp)):
        return True
    if isinstance(arg, ast.Call):
        if isinstance(arg.func, ast.Attribute) and arg.func.attr in _POPULATION_VIEWS:
            return True
        return isinstance(arg.func, ast.Name) and arg.func.id in _POPULATION_CALLS
    return isinstance(arg, ast.Subscript)


def _call_text(src: str, call: ast.Call) -> str:
    """The call as written, whitespace collapsed. Not `ast.unparse`: its quote
    style differs between Python versions, and a version bump would turn every
    key in the table stale."""
    segment = ast.get_source_segment(src, call) or ast.unparse(call)
    return " ".join(segment.split())


class Aggregate(NamedTuple):
    path: str
    lineno: int
    shape: str
    func: str
    text: str
    filed: bool
    named: str
    is_test: bool
    in_probes: bool

    @property
    def in_scope(self) -> bool:
        return self.named != "refuses" and not (self.is_test or self.in_probes)

    @property
    def key(self) -> tuple:
        return (self.path, self.shape, self.func, self.text)

    @property
    def label(self) -> str:
        """What a gap message quotes for the site."""
        return f"{self.func}: {self.text}"


def aggregate_sites(sources: dict[str, str],
                    roots: tuple = AGGREGATE_ROOTS,
                    every_function: bool = False) -> tuple[list[Aggregate], list[str]]:
    """Every builtin max() / min() with a non-literal argument in a function
    under `roots` that is named for a verdict, registered, or refuses -- and
    the files that did not parse. Only the first two kinds are in scope; the
    third is counted so the name filter's blind spot is a number.

    `every_function=True` also walks the functions that are none of the
    three (`named == "neither"`). The gate never asks for them; `policy_counts`
    does, so that "how many sites does the name filter never see" is counted
    by the same walk that gates rather than estimated beside it."""
    sites: list[tuple] = []
    unparsed: list[str] = []
    registered = {(path, func) for path, func, _why in AGGREGATE_REGISTRY}
    prefixes = tuple(f"{d}/" for d in roots)
    for path, src in sorted(sources.items()):
        if not path.endswith(".py") or not path.startswith(prefixes):
            continue
        try:
            tree = ast.parse(src)
        except (SyntaxError, ValueError) as exc:
            unparsed.append(f"{path} ({type(exc).__name__})")
            continue
        is_test, in_probes = is_test_path(path), path.startswith("tools/probes/")
        for fn in vga._functions(tree):
            if AGGREGATE_NAME.search(fn.node.name):
                named = "name"
            elif (path, fn.qual) in registered:
                named = "registered"
            elif any(vga._is_refusal_stmt(n) or isinstance(n, ast.Raise)
                     for n in vga._own_nodes(fn.node)):
                named = "refuses"
            elif every_function:
                named = "neither"
            else:
                continue
            for n in vga._own_nodes(fn.node):
                if not (isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                        and n.func.id in AGGREGATES):
                    continue
                if not n.args or all(isinstance(a, ast.Constant) for a in n.args):
                    continue
                sites.append((path, n.lineno, n.col_offset, Aggregate(
                    path, n.lineno, n.func.id, fn.qual, _call_text(src, n),
                    _filed_population(n.args[0]), named, is_test, in_probes)))
    # `_own_nodes` empties a stack, so a function's calls come out backwards;
    # the report reads in source order.
    sites.sort(key=lambda t: t[:3])
    return [site for _path, _line, _col, site in sites], unparsed


#: The triage, in `SITE_VERDICTS`' own `(verdict, why, control)` shape and its
#: own vocabulary, keyed `(path, builtin, qualified function, call text)`. One
#: entry covers every occurrence of its key: `holdout.py`'s seven
#: `max(worst, FAIL)` are one verdict.
#:
#: 120 sites, 103 keys, on origin/main @ c4fd3043 (#2014's 118 and 101 plus the
#: two producers #2086 registered), 2026-11-29. #2014's own counts were taken on
#: 616b8d63 plus `xdist_run_table.render_summary`'s three, which landed after it
#: (2c0677b4); 50 of the sites passed the filed walk's own test there and 52 do
#: here. A `file:line` cites the tree the verdict was written against.
#:
#:   71 REACHABLE, 61 keys      8 repaired behind a refusal with a control (7 at
#:                              #2014, `measured_energies` at #2086), 2 with a
#:                              repair in flight on #1928, 3 filed as #2081, and
#:                              58 REACHABLE FROM THEIR PRODUCER'S OUTPUT that
#:                              #2086 settled and filed as #2319
#:   49 UNREACHABLE, 42 keys    an integer, a literal beside a first-position
#:                              value, a token grammar with no nan spelling, a
#:                              guard that raises first, or a value nothing reads;
#:                              4 of them measured at #2086
#:    0 UNDETERMINED            #2014 left 61; #2086 performed the injection each
#:                              entry named and recorded what the property read
#:
#: WHAT THE 58 ARE, SO THEY ARE NOT MISREAD. For each, the NaN was PLACED at the
#: producer's return -- the injection the entry itself named -- and the property
#: read beside a finite baseline. Every one drops the NaN (or, in first
#: position, returns it) and passes, or reads nan, on a population with a hole
#: in it (`tools/test_nan_aggregate_sites.py`). That settles the SITE. Whether
#: any producer can emit a non-finite value is a question about that producer,
#: is open for all 58, and is #2319's: a REACHABLE entry here says the site is
#: NaN-blind, never that a NaN arrives in production.
#:
#:
#: WRONG BEFORE RIGHT (101 keys): 1 was first judged unreachable and then found
#: reachable -- `cymbal_tone_render.verdict`'s four, passed over on a reading
#: of `verdict(ours, ref)`'s signature (two dicts, in-process) before
#: `fischer_curves()` was read and turned out to be a `json.loads`. One
#: hypothesis was confirmed FALSE rather than true: #2014 absorbed #2019's
#: guess that its `targets()` guard closes `cymbal_vca_clip.verdict`'s four; it
#: does not, because those populations are `sweep()`'s rows. They are
#: unreachable for a different reason, and the entry says which.
AGGREGATE_VERDICTS: dict[tuple, tuple] = {
    # --- REACHABLE, repaired here: a reader refuses before anything aggregates
    ('tools/cymbal_band_balance.py', 'min', 'rebalance', 'min(ceiling[b] / want[b] for b in BANDS)'):
        _v(REACHABLE,
           ("`want[b]` carries `gaps[b]['gap_db']`, which is `gap_db()` -> `relative_db()` -> "
            "`schematic_tone_term()`'s `float(entry['db'])` off sn-p13-vr4.json, a json.loads with no "
            "finiteness assertion on this tree (#1870's finding; PR #1950 guards the reader). The "
            "`cal` half cannot: `calibrate()`'s render is `output_fx`'s int16 clip cast to float "
            "(cymbal_candidate.py:677, drums_fx.py:627), and one run returned six finite energies. "
            "Measured without the guard: a NaN SHORT level left `common_scale_db` at -8.88 for -35.38 "
            "and came back as NaN."),
           control='tools/test_cymbal_band_balance.py::test_the_ablation_refuses_a_non_finite_level_or_gap_before_min_drops_it'),
    ('tools/cymbal_m_origin.py', 'min', 'measured_energies', 'min(e.values())'):
        _v(REACHABLE,
            ("the eligibility floor under `gap()`'s headline. `main()` hands the low-tail result "
             "over with its own `json.loads` (L421), which admits a NaN literal, and nothing "
             "between it and this call asserts finiteness. Measured on the committed file (2.0 s "
             "window): a NaN in CY0010's M energy -- first of `e.values()` -- made the floor False "
             "rather than skipping the row, so it entered with `M_re_Ln = nan`; in Mn or Ln it was "
             "dropped and the row entered the same way. `gap()` then read `gap_median_db = nan`, "
             "`gap_min_db = nan` and `n_808_above_bound = 19` for 20: one 808 silently gone from the "
             "count the bound is argued with. A NaN in `shipped` reached the printed `ours:` line. "
             "Repaired here, refused before the floor (#2086); #2081's reader repair is in "
             "`cymbal_low_tail` and does not pass through this `json.loads`."),
            control='tools/test_cymbal_m_origin.py::'
                   'test_measured_energies_refuses_a_non_finite_band_energy_before_min_drops_it'),
    ('tools/cymbal_tone_render.py', 'max', 'verdict', 'max(abs(v) for v in d_hed.values())'):
        _v(REACHABLE,
           ("the EDT half of the `d_hml` entry: `d_hed` is a ratio of ours to "
            "`ref[dec]['h_edt10_ratio']`, the same reader's `H.edt10_ms`; same measured false pass, "
            "same repair at the reader."),
           control='tools/test_cymbal_tone_render.py::test_the_record_reader_refuses_a_non_finite_cell_naming_the_setting_and_field'),
    ('tools/cymbal_tone_render.py', 'max', 'verdict', 'max(abs(v) for v in d_hml.values())'):
        _v(REACHABLE,
           ("`d_hml` is ours less `ref[dec]['h_minus_l_anchored_db']`, and `ref` is "
            "`fischer_curves()`'s H_minus_L_db off fischer.json, a json.loads that admitted a NaN or "
            "Infinity literal. Measured: a NaN cell at TONE 75 removed that position's difference "
            "from `h_minus_l_worst_db` and the column passed with worst_db 0.0. Repaired here at the "
            "reader, before `verdict()` aggregates."),
           control='tools/test_cymbal_tone_render.py::test_the_record_reader_refuses_a_non_finite_cell_naming_the_setting_and_field'),
    ('tools/cymbal_tone_render.py', 'max', 'verdict', 'max(v["h_edt10_worst_rel"] for v in cols.values())'):
        _v(REACHABLE,
           ("the worst over the DECAY columns of the `d_hed` entry's own result; same reader, same "
            "repair. `h-edt-tracks-808` is the property that reads it."),
           control='tools/test_cymbal_tone_render.py::test_the_record_reader_refuses_a_non_finite_cell_naming_the_setting_and_field'),
    ('tools/cymbal_tone_render.py', 'max', 'verdict', 'max(v["h_minus_l_worst_db"] for v in cols.values())'):
        _v(REACHABLE,
           ("the worst over the DECAY columns of the `d_hml` entry's own result; same reader, same "
            "repair. `h-minus-l-tracks-808` is the property that reads it."),
           control='tools/test_cymbal_tone_render.py::test_the_record_reader_refuses_a_non_finite_cell_naming_the_setting_and_field'),
    # --- REACHABLE, repair already on another branch
    ('tools/cymbal_band_balance.py', 'max', 'properties', 'max(abs(v["gap_db"]) for v in g.values())'):
        _v(REACHABLE,
           ("rule-bind's `biggest`. Repair in flight: #1928 (PR #2017), which asserts both routes' "
            "`gap_db` and `bound_db` finite before these two calls.")),
    ('tools/cymbal_band_balance.py', 'max', 'properties', 'max(v["bound_db"] for v in figg.values())'):
        _v(REACHABLE,
           ("rule-bind's `widest`. Repair in flight: #1928 (PR #2017), which measured a non-finite "
            "figure-route bound turning this from 21.3 dB into 14.7 dB and asserts both fields before "
            "these two calls.")),
    # --- REACHABLE, filed as one follow-up
    ('tools/check_m1a_selection.py', 'max', 'check', 'max(pairs, key=lambda p: abs(p[0] - p[1]))'):
        _v(REACHABLE,
           ("`pairs` is the record's `diagnostics.events[*].attack_10_90_ms.{model,reference}`, a "
            "json.loads that refuses decode errors only -- the reader #2019 marked for this same "
            "function (L149). A NaN key is never the greatest, so that event stops being 'its own "
            "worst event'. Filed with the follow-up, #2081.")),
    ('tools/cymbal_low_tail.py', 'max', 'summarise', 'max(v, key=v.get)'):
        _v(REACHABLE,
           "the `argmax` half of the entry above; same file, same reader, same follow-up (#2081)."),
    ('tools/cymbal_low_tail.py', 'min', 'summarise', 'min(v, key=v.get)'):
        _v(REACHABLE,
           ("`v` is the result file's `windows.<w>.fischer.<k>.rho.<band>.<depth>`, a json.loads "
            "(L960) whose `is not None` test (L891) admits a NaN; a NaN key is never the least, so "
            "`argmin` names another 808. Filed with the follow-up, #2081.")),
    # --- UNREACHABLE: the entry cites the type, the grammar, the guard or the absence of a reader.
    # Since #2086 this block also holds the 61 sites it settled by the injection each entry named:
    # 58 REACHABLE from their producer's output (the NaN placed at the producer's return; whether any
    # producer can emit one is #2319's question) and 3 UNREACHABLE, measured. Each says which.
    ('tools/analyse_m1a_phase_cycle.py', 'max', 'summarise', 'max(binned)'):
        _v(REACHABLE,
             ("MEASURED (#2086, the injection this entry named, with a finite baseline beside it): `_pmean` "
             "hands a NaN level on, so one bin reads nan; not first, it is dropped and `range_db` is the range "
             "of the OTHER bins while `dark_db` reads nan and `darkest_bin_deg` names the nan bin; first, "
             "`range_db` is nan. `decide()` reads `model_range_db` from it. "
             "(tools/test_nan_aggregate_sites.py::test_a_nan_level_in_one_window_narrows_or_nans_the_phase_cycle_range.) "
             "Filed with the follow-up, #2319.")),
    ('tools/analyse_m1a_phase_cycle.py', 'min', 'summarise', 'min(binned)'):
        _v(REACHABLE,
             ("the other end of `range_db`; same population, same measured drop or nan as `max(binned)`. Filed "
             "with the follow-up, #2319.")),
    ('tools/bd_glide_phase_sweep.py', 'max', 'range_report', 'max(abs(r["sin"]), abs(r["cos"]))'):
        _v(UNREACHABLE,
           ("`sin` / `cos` are `pt.glide_cents()` of `pt.trajectory()`, which refuses a non-finite "
            "signal (pitch_trajectory.py:113) and a non-finite envelope (L175); `glide_cents` is "
            "`log2` of the mean of that trajectory's finite frequencies over a finite `late`, and "
            "`log2` raises on a non-positive one. A refused cell is a string and is excluded at L128.")),
    ('tools/bd_glide_phase_sweep.py', 'max', 'range_report', 'max(err)'):
        _v(UNREACHABLE,
           "the list L129 builds, element by element; whatever holds of L129 holds here."),
    ('tools/capture_m1a_phase_cycle.py', 'max', 'click_report', 'max(8, int(CLICK_PERIODS * sr / f0))'):
        _v(UNREACHABLE,
           "integer: `int(...)` against a literal (L151)."),
    ('tools/capture_m1a_phase_cycle.py', 'max', 'click_report', 'max(CLICK_K * mad, CLICK_FLOOR_DB)'):
        _v(UNREACHABLE,
           ("first position: a non-finite `mad` would be RETURNED, not dropped, and what it then "
            "meets is `res > thr` (L159), which is #1929's shape and outside both of its regexes; the "
            "second argument is a module constant.")),
    ('tools/capture_m1a_phase_cycle.py', 'max', 'sum_check', 'max(am.rms(r), 1e-30)'):
        _v(UNREACHABLE,
           ("first position, and the other argument is a literal: a NaN here is returned, not "
            "dropped.")),
    ('tools/crash_rate.py', 'max', 'batch_report', 'max((r["peak_rss_kb"] for r in runs), default=0)'):
        _v(UNREACHABLE,
           ("integer: `peak_rss_kb` is `rep['maxrss'] // _MAXRSS_TO_KB` (L213), `ru_maxrss` off "
            "`os.wait4`, or the literal 0 (L220).")),
    ('tools/cymbal_m_origin.py', 'max', 'verdict', 'max((r["rho_M_-10"] for r in got), default=None)'):
        _v(UNREACHABLE,
           ("`rho_M_-10` is `lt.measure`'s `round(times_ms[M][-10] / times_ms[Ln][-10], 4)` "
            "(cymbal_low_tail.py:338), a ratio of two `j / sr` crossing times or None, and `got` "
            "keeps the non-None ones (L368).")),
    ('tools/cymbal_m_origin.py', 'max', 'verdict', "max(r['decay_rel_db'] for r in rows)"):
        _v(UNREACHABLE,
           "the same `SWEEP_DB` literal, in the refusal's text."),
    ('tools/cymbal_m_origin.py', 'min', 'verdict', 'min((r["decay_rel_db"] for r in ok), default=None)'):
        _v(UNREACHABLE,
           ("`decay_rel_db` is the swept level `d` out of `SWEEP_DB`, a module literal (L149); "
            "`main()` passes no levels (L435).")),
    ('tools/cymbal_m_origin.py', 'min', 'verdict', "min(r['decay_rel_db'] for r in rows)"):
        _v(UNREACHABLE,
           "the same `SWEEP_DB` literal, in the refusal's text."),
    ('tools/cymbal_tone_knob.py', 'max', 'shape_audit', 'max(real)'):
        _v(UNREACHABLE,
           ("`real` is one column of `measured` (L520), which `main()` passes as `art_1s` -- a "
            "`from_artifact()` read that refuses a non-finite cell (L582).")),
    ('tools/cymbal_tone_knob.py', 'min', 'shape_audit', 'min(real)'):
        _v(UNREACHABLE,
           "the other end of the same column; same reader."),
    ('tools/cymbal_tone_knob.py', 'min', 'verdict', "min(v['measured_span_db'] for v in head['per_column'].values())"):
        _v(UNREACHABLE,
           ("`head` is `fit_balance()` of `from_artifact()`'s rows, each refused unless finite "
            "(L582); the span is a difference of two of them (L473).")),
    ('tools/cymbal_tone_nodal.py', 'max', 'properties', 'max(g[c][b] for c in CODES)'):
        _v(REACHABLE,
             ("MEASURED (#2086, the injection this entry named, with a finite baseline beside it): a NaN gain "
             "at one TONE code is dropped and the band's span is the other codes'; first, the span reads nan "
             "and `max(spans.values())` drops that whole band. "
             "(tools/test_nan_aggregate_sites.py::test_a_nan_in_one_band_or_tone_is_dropped_by_every_nodal_property.) "
             "Filed with the follow-up, #2319.")),
    ('tools/cymbal_tone_nodal.py', 'max', 'properties', 'max(gain, fixed - track)'):
        _v(REACHABLE,
             ("the running worst of `fixed - track` from 0.0: a NaN in the FIRST band's `fixed_db` is dropped "
             "by `max(0.0, nan)` and property 6 reads `gain = 0.0`, `ok: True`, with `fixed_db: nan` in its "
             "own `per_band` detail. "
             "(tools/test_nan_aggregate_sites.py::test_a_nan_in_one_band_or_tone_is_dropped_by_every_nodal_property.) "
             "Filed with the follow-up, #2319.")),
    ('tools/cymbal_tone_nodal.py', 'max', 'properties', 'max(math.log2(lo / p) if p < lo else 0.0, math.log2(p / hi) if p > hi else 0.0)'):
        _v(UNREACHABLE,
           ("each argument is `math.log2` of a positive ratio, which raises on a non-positive one, or "
            "the literal 0.0 that a NaN `p` selects (both of its comparisons are False).")),
    ('tools/cymbal_tone_nodal.py', 'max', 'properties', 'max(network_poles(0.0))'):
        _v(REACHABLE,
             ("MEASURED (#2086, the injection this entry named, with a finite baseline beside it): reported as "
             "`rotation_hz`, not judged. When `chosen()` answers, a NaN network pole reaches `real_pole_regs` "
             "through `_tracked` and `int(round(nan))` raises before `properties` returns; when `chosen()` "
             "refuses, the dict ships with the NaN dropped out of the reported maximum. "
             "(tools/test_nan_aggregate_sites.py::test_a_nan_network_pole_is_reported_or_raises_before_the_properties_ship.) "
             "Filed with the follow-up, #2319.")),
    ('tools/cymbal_tone_nodal.py', 'max', 'properties', 'max(network_poles(1.0))'):
        _v(REACHABLE,
             ("the top of the wiper; same producer, same measured drop or raise as `max(network_poles(0.0))`. "
             "Filed with the follow-up, #2319.")),
    ('tools/cymbal_tone_nodal.py', 'max', 'properties', 'max(network_poles(alpha_of(c, cfg)))'):
        _v(REACHABLE,
             ("`tops` over the TONE codes, reported as `top_pole_hz`; same producer, same measured drop or "
             "raise. Filed with the follow-up, #2319.")),
    ('tools/cymbal_tone_nodal.py', 'max', 'properties', 'max(shape_error_db(b, alpha_of(c, cfg), _tracked(b, v, c, cfg), v["dc_zeros"], cfg) for c in CODES)'):
        _v(REACHABLE,
             ("a NaN tracking error at the second TONE code is dropped and property 6's `track` is the other "
             "codes' (0.707 dB unchanged), `ok: True`. "
             "(tools/test_nan_aggregate_sites.py::test_a_nan_in_one_band_or_tone_is_dropped_by_every_nodal_property.) "
             "Filed with the follow-up, #2319.")),
    ('tools/cymbal_tone_nodal.py', 'max', 'properties', 'max(spans.values())'):
        _v(REACHABLE,
             ("a NaN short-band span (the 51.1 dB band) is dropped and property 8 reads the LOW band's 8.3 dB, "
             "still `>= SPAN_MIN_DB`, `ok: True`. "
             "(tools/test_nan_aggregate_sites.py::test_a_nan_in_one_band_or_tone_is_dropped_by_every_nodal_property.) "
             "Filed with the follow-up, #2319.")),
    ('tools/cymbal_tone_nodal.py', 'max', 'properties', 'max(v["per_tone_db"].values())'):
        _v(REACHABLE,
             ("a NaN per-TONE dB at the second code is dropped and `fixed_db` is the other codes' (1.774 for "
             "1.775 dB), `ok: True`. "
             "(tools/test_nan_aggregate_sites.py::test_a_nan_in_one_band_or_tone_is_dropped_by_every_nodal_property.) "
             "Filed with the follow-up, #2319.")),
    ('tools/cymbal_tone_nodal.py', 'max', 'properties', 'max(v["worst_db"] for v in ch.values())'):
        _v(REACHABLE,
             ("a NaN `worst_db` in the second band is dropped and 'every band inside the bound' passes on the "
             "other two (1.791 dB unchanged). "
             "(tools/test_nan_aggregate_sites.py::test_a_nan_in_one_band_or_tone_is_dropped_by_every_nodal_property.) "
             "Filed with the follow-up, #2319.")),
    ('tools/cymbal_tone_nodal.py', 'max', 'properties', 'max(worst_hz, min(abs(p - q) for q in net))'):
        _v(REACHABLE,
             ("the running worst from 0.0: a NaN pole's NaN distance is dropped and property 5 reads 0.009 Hz, "
             "`ok: True`, with that pole gone from 'no tone pole is fitted'. "
             "(tools/test_nan_aggregate_sites.py::test_a_nan_in_one_band_or_tone_is_dropped_by_every_nodal_property.) "
             "Filed with the follow-up, #2319.")),
    ('tools/cymbal_tone_nodal.py', 'max', 'properties', 'max(worst_oct, max(math.log2(lo / p) if p < lo else 0.0, math.log2(p / hi) if p > hi else 0.0))'):
        _v(UNREACHABLE,
           ("the second argument is the inner max's value (next entry), which is finite or an "
            "infinity -- and an infinity compares and is kept; the first starts at 0.0.")),
    ('tools/cymbal_tone_nodal.py', 'min', 'properties', 'min(abs(p - q) for q in net)'):
        _v(REACHABLE,
             ("the inner min of the entry above; a NaN pole makes every distance nan and that is what the outer "
             "max drops. Filed with the follow-up, #2319.")),
    ('tools/cymbal_tone_nodal.py', 'min', 'properties', 'min(g[c][b] for c in CODES)'):
        _v(REACHABLE,
             ("the other end of the same span; same measured drop or nan. Filed with the follow-up, #2319.")),
    ('tools/cymbal_tone_nodal.py', 'min', 'properties', 'min(r3["low"]["per_tone_nodal_db_raw"].values())'):
        _v(REACHABLE,
             ("a NaN at the second TONE position is dropped and property 3 reads 4.06 dB, `ok: True`, over four "
             "positions; first, `worst_low` is nan and `ok` is False. "
             "(tools/test_nan_aggregate_sites.py::test_a_nan_in_one_band_or_tone_is_dropped_by_every_nodal_property.) "
             "Filed with the follow-up, #2319.")),
    ('tools/cymbal_tone_render.py', 'max', 'print_report', 'max(sh[b][n], 1e-300)'):
        _v(UNREACHABLE,
           ("first position, and the other argument is a literal: a NaN share is returned, not "
            "dropped, and is printed as nan.")),
    ('tools/cymbal_tone_render.py', 'max', 'superposition_check', 'max(abs(v) for v in err.values())'):
        _v(REACHABLE,
             ("MEASURED (#2086, the injection this entry named, with a finite baseline beside it): a NaN in the "
             "render's anchored H - L at the second TONE code is dropped and `worst_db` reads 0.0, `ok: True`, "
             "with `error_db[code] = nan` in the same dict; the same NaN from `predict_anchored` reads the "
             "same. "
             "(tools/test_nan_aggregate_sites.py::test_a_nan_at_one_tone_code_passes_the_superposition_check.) "
             "Filed with the follow-up, #2319.")),
    ('tools/cymbal_vca_clip.py', 'max', 'verdict', 'max((r["rho_M_-10"] for r in got), default=None)'):
        _v(UNREACHABLE,
           ("NOT for the reason #2019's body guessed: its `_refuse_non_finite` sits in `targets()`, "
            "which feeds the ranges, while this population is `sweep()`'s rows. Each `rho_M_-10` is "
            "`lt.measure`'s ratio of two finite crossing times or None (cymbal_low_tail.py:338) and "
            "each `M_re_Ln` is `math.log10` of a ratio of two band energies (L530), which raises on a "
            "non-positive one.")),
    ('tools/cymbal_vca_clip.py', 'max', 'verdict', 'max((r["rho_M_-10"] for r in pg), default=None)'):
        _v(UNREACHABLE,
           "the per-position `rho` of the first entry; same rows."),
    ('tools/cymbal_vca_clip.py', 'max', 'verdict', 'max((r[f"M_re_{REF}"] for r in p), default=None)'):
        _v(UNREACHABLE,
           "the per-position `M_re_Ln` of the first entry; same rows."),
    ('tools/cymbal_vca_clip.py', 'max', 'verdict', 'max((r[f"M_re_{REF}"] for r in usable), default=None)'):
        _v(UNREACHABLE,
           "the `M_re_Ln` half of the entry above; same rows, same construction."),
    ('tools/cymbal_vca_clip.py', 'min', 'verdict', 'min(got, key=miss)'):
        _v(UNREACHABLE,
           ("the same rows, and a NaN key would only pick another 'closest' row for the refusal's "
            "text, which is written when no row is in the box.")),
    ('tools/cymbal_vca_drive.py', 'max', 'envelope_properties', 'max(per_duty[str(d)]["short"] for d in ENV_DUTY)'):
        _v(REACHABLE,
             ("a NaN short-band ceiling at the middle duty is dropped and property 12's ceiling is the other "
             "duties' (8.258 dB unchanged), `ok: True`. "
             "(tools/test_nan_aggregate_sites.py::test_a_nan_from_the_vca_drive_producers_is_dropped_by_properties_1_2_3_7_and_11.) "
             "Filed with the follow-up, #2319.")),
    ('tools/cymbal_vca_drive.py', 'max', 'envelope_properties', 'max(times["short"], 1e-9)'):
        _v(UNREACHABLE,
           ("first position, and the other argument is a literal: a NaN time is returned, not "
            "dropped.")),
    ('tools/cymbal_vca_drive.py', 'max', 'envelope_properties', 'max(worst_decay, dd)'):
        _v(REACHABLE,
             ("a NaN DECAY ceiling at the middle duty is dropped and property 11b reads -1.911 dB, `ok: True`. "
             "(tools/test_nan_aggregate_sites.py::test_a_nan_from_the_vca_drive_producers_is_dropped_by_properties_1_2_3_7_and_11.) "
             "Filed with the follow-up, #2319.")),
    ('tools/cymbal_vca_drive.py', 'max', 'properties', 'max(abs(f0 - HH1["f0_hz"]) / HH1["f0_hz"], abs(q - HH1["q"]) / HH1["q"] * (F0_TOL / Q_TOL))'):
        _v(UNREACHABLE,
           ("nothing reads it: `rel` is deleted on the next line (L1180 `del rel`) and property 4's "
            "`ok` recomputes the two comparisons itself.")),
    ('tools/cymbal_vca_drive.py', 'max', 'properties', 'max(term["chain_db"]["short"], term["bound_db"]["short"])'):
        _v(REACHABLE,
             ("a NaN `bound_db` (second argument) is dropped and property 7's margin is OVERSTATED, 31.1 -> "
             "34.8 dB, `ok: True`; a NaN `chain_db` (first) makes the margin nan and `ok` False. "
             "(tools/test_nan_aggregate_sites.py::test_a_nan_from_the_vca_drive_producers_is_dropped_by_properties_1_2_3_7_and_11.) "
             "Filed with the follow-up, #2319.")),
    ('tools/cymbal_vca_drive.py', 'max', 'properties', 'max(worst, abs(db - ref))'):
        _v(REACHABLE,
             ("a NaN peak dB for EITHER band is dropped -- `worst` starts at 0.0, so even the first -- and "
             "property 1 passes on the other band with `delta_db: nan` in its `per_band`. "
             "(tools/test_nan_aggregate_sites.py::test_a_nan_from_the_vca_drive_producers_is_dropped_by_properties_1_2_3_7_and_11.) "
             "Filed with the follow-up, #2319.")),
    ('tools/cymbal_vca_drive.py', 'max', 'properties', 'max(worst_f0, abs(f0 - tgt) / tgt)'):
        _v(REACHABLE,
             ("a NaN f0 for either band is dropped (the 0.0 start again) and property 2 passes on the other "
             "band. "
             "(tools/test_nan_aggregate_sites.py::test_a_nan_from_the_vca_drive_producers_is_dropped_by_properties_1_2_3_7_and_11.) "
             "Filed with the follow-up, #2319.")),
    ('tools/cymbal_vca_drive.py', 'max', 'properties', 'max(worst_q, abs(q - 6.0) / 6.0)'):
        _v(REACHABLE,
             ("the Q of the same call; same measured drop, property 3 passes on the other band. "
             "(tools/test_nan_aggregate_sites.py::test_a_nan_from_the_vca_drive_producers_is_dropped_by_properties_1_2_3_7_and_11.) "
             "Filed with the follow-up, #2319.")),
    ('tools/cymbal_vca_drive.py', 'min', 'envelope_properties', 'min(worst, d)'):
        _v(REACHABLE,
             ("a NaN short-band ceiling at the middle duty is dropped and property 11 reads 4.017 dB, `ok: "
             "True`, over two of the three duties in the bracket -- the statement was 'at every duty'; first "
             "duty, `worst` is nan and `ok` is False. "
             "(tools/test_nan_aggregate_sites.py::test_a_nan_from_the_vca_drive_producers_is_dropped_by_properties_1_2_3_7_and_11.) "
             "Filed with the follow-up, #2319.")),
    ('tools/holdout.py', 'max', 'check', 'max(worst, FAIL)'):
        _v(UNREACHABLE,
           "integer: `OK, FAIL, REFUSED = 0, 1, 2` (L100), and `worst` starts at `OK`."),
    ('tools/lead_drive_337.py', 'max', 'summarise', 'max(abs(e["pitch"]) for e in events)'):
        _v(REACHABLE,
             ("MEASURED (#2086, the injection this entry named, with a finite baseline beside it): a NaN "
             "`pitch` in any event but the first is dropped and the summary's `pitch_abs` is the other "
             "events'; `rule_failures()` rule 7 reads it. "
             "(tools/test_nan_aggregate_sites.py::test_a_nan_alias_or_pitch_in_one_event_is_dropped_from_the_lead_drive_summary.) "
             "Filed with the follow-up, #2319.")),
    ('tools/lead_drive_337.py', 'max', 'summarise', 'max(e["alias"] for e in events)'):
        _v(REACHABLE,
             ("a NaN `alias` in any event but the first is dropped and `alias_max` is the other events'; rule 6 "
             "reads it; first, `alias_max` is nan. "
             "(tools/test_nan_aggregate_sites.py::test_a_nan_alias_or_pitch_in_one_event_is_dropped_from_the_lead_drive_summary.) "
             "Filed with the follow-up, #2319.")),
    ('tools/measure_mono_m1a_reference.py', 'max', 'qualify_attack_basis', 'max(abs(o["error_ms"]) for o in observations)'):
        _v(REACHABLE,
             ("MEASURED (#2086, the injection this entry named, with a finite baseline beside it): one case's "
             "`attack_fit()` returning NaN for `attack_10_90_ms` is dropped, `max_known_error_ms` is unchanged "
             "at 0.5 and the known-signal gate (L320) passes with that case gone from the suite. "
             "(tools/test_nan_aggregate_sites.py::test_a_nan_fit_in_one_known_attack_case_leaves_the_known_signal_gate_green.) "
             "Filed with the follow-up, #2319.")),
    ('tools/measure_mono_m1a_reference.py', 'max', 'qualify_attack_basis', 'max(lead_errors)'):
        _v(REACHABLE,
             ("a NaN 5 ms lead-window attack is dropped and the premise check (L352) reads the other rows'; a "
             "NaN alone would make `nan <= 5.0` False and pass the premise vacuously. "
             "(tools/test_nan_aggregate_sites.py::test_a_nan_fit_in_one_known_attack_case_leaves_the_known_signal_gate_green.) "
             "Filed with the follow-up, #2319.")),
    ('tools/measure_mono_m1a_reference.py', 'max', 'qualify_envelope_basis', 'max(abs(v - expected) for v in values)'):
        _v(REACHABLE,
             ("MEASURED (#2086, the injection this entry named, with a finite baseline beside it): a NaN "
             "`release_t20_ms` in the first event makes `max_error_ms` nan; `nan >= 10` (the bass window must "
             "pass) and `nan <= 10` (the lead window must fail) are both False and neither refusal fires. "
             "(tools/test_nan_aggregate_sites.py::test_a_nan_release_makes_the_envelope_basis_controls_pass_vacuously.) "
             "Filed with the follow-up, #2319.")),
    ('tools/measure_mono_m1a_reference.py', 'min', 'qualify_attack_basis', 'min(abs(r["error_ms"]) for r in window_rows)'):
        _v(REACHABLE,
             ("a NaN 40 ms window attack in the second row is dropped and the must-stay-red control reads 10.62 "
             "ms (unchanged) over the other rows. "
             "(tools/test_nan_aggregate_sites.py::test_a_nan_fit_in_one_known_attack_case_leaves_the_known_signal_gate_green.) "
             "Filed with the follow-up, #2319.")),
    ('tools/measure_mono_m1a_reference.py', 'min', 'qualify_attack_basis', 'min(o["explained_ratio"] for o in observations)'):
        _v(REACHABLE,
             ("reported as `min_explained_ratio`, not judged: a NaN ratio in the first case is returned and the "
             "field reads nan. "
             "(tools/test_nan_aggregate_sites.py::test_a_nan_fit_in_one_known_attack_case_leaves_the_known_signal_gate_green.) "
             "Filed with the follow-up, #2319.")),
    ('tools/measure_partial_balance.py', 'max', 'cmd_validate', 'max(worst, abs(got - truth))'):
        _v(REACHABLE,
             ("`worst` starts at 0.0: a NaN balance amplitude at any time point makes that row's error nan, "
             "which is dropped, and the printed worst error is the finite rows'. "
             "(tools/test_nan_aggregate_sites.py::test_a_nan_amplitude_in_the_balance_trajectory_leaves_the_worst_error_understated.) "
             "Filed with the follow-up, #2319.")),
    ('tools/measure_repeatability.py', 'max', 'audit', 'max(v)'):
        _v(REACHABLE,
             ("MEASURED (#2086, the injection this entry named, with a finite baseline beside it): a NaN metric "
             "at one TONE setting is dropped and the reported `span` is over the other five, with the nan "
             "visible only in the `values` list beside it. "
             "(tools/test_nan_aggregate_sites.py::test_a_nan_metric_at_one_tone_is_left_out_of_the_repeatability_span.) "
             "Filed with the follow-up, #2319.")),
    ('tools/measure_repeatability.py', 'min', 'audit', 'min(v)'):
        _v(REACHABLE,
             ("the other end of the same span; first position, the span reads nan. Filed with the follow-up, "
             "#2319.")),
    ('tools/measure_saw_alias_after_2x.py', 'max', 'assert_report_instrument', 'max(worst, d)'):
        _v(UNREACHABLE,
           ("`want['value']` is `float()` of a `-?\\d+\\.\\d+` capture (L380), a grammar with no nan or "
            "inf spelling; `got` is `inharmonic_fraction_db`'s `log10` of a positive energy ratio "
            "over a signal `_as_float` vouched for (audio_measure.py:1657), or a Refused.")),
    ('tools/measure_saw_alias_after_2x.py', 'max', 'verdict', 'max(ms)'):
        _v(UNREACHABLE,
           "the other end of the same margins."),
    ('tools/measure_saw_alias_after_2x.py', 'max', 'verdict', 'max(r["improvement_db"] for r in alias_rows)'):
        _v(UNREACHABLE,
           ("`improvement_db` is the difference of two `round(float(est.value), 2)` (L441, L461) with "
            "the estimator's `ok` required, or None -- which raises here; the value is `log10` of a "
            "positive energy ratio (audio_measure.py:1657).")),
    ('tools/measure_saw_alias_after_2x.py', 'min', 'verdict', 'min(ms)'):
        _v(UNREACHABLE,
           ("each margin is that same `got` less a `-?\\d+\\.\\d+` token (L501), or None, which L657 "
            "filters.")),
    ('tools/measure_saw_alias_after_2x.py', 'min', 'verdict', 'min(r["improvement_db"] for r in alias_rows)'):
        _v(UNREACHABLE,
           "the worst end of the same differences."),
    ('tools/mono_artifact_probe.py', 'max', 'summarize', 'max(v)'):
        _v(REACHABLE,
             ("a NaN difference in one pulse pair is dropped from the tally's max AND from the improved / "
             "regressed counts; with one pair, min and max read nan. "
             "(tools/test_nan_aggregate_sites.py::test_a_nan_property_in_one_pulse_pair_is_left_out_of_every_tally.) "
             "Filed with the follow-up, #2319.")),
    ('tools/mono_artifact_probe.py', 'min', 'summarize', 'min(v)'):
        _v(REACHABLE,
             ("the min of the same tallies and of `d_intended_db`; same measured drop or nan; a NaN dropout "
             "depth is not counted as a new dropout either. "
             "(tools/test_nan_aggregate_sites.py::test_a_nan_property_in_one_pulse_pair_is_left_out_of_every_tally.) "
             "Filed with the follow-up, #2319.")),
    ('tools/mono_m1a_score.py', 'max', 'qualify_envelope_basis', 'max(abs(v - expected) for v in values)'):
        _v(REACHABLE,
             ("the same gate on this module's own copy of the release basis; same measured vacuous pass. "
             "(tools/test_nan_aggregate_sites.py::test_a_nan_release_makes_the_envelope_basis_controls_pass_vacuously.) "
             "Filed with the follow-up, #2319.")),
    ('tools/mono_m5a_score.py', 'max', 'harmonic_summary', 'max(f0_model, f0_reference)'):
        _v(REACHABLE,
             ("a NaN `f0_reference` (second) is dropped and the Nyquist test admits every partial `f0_model` "
             "allows; first, the test admits nothing and the function REFUSES. "
             "(tools/test_nan_aggregate_sites.py::test_a_nan_f0_or_partial_error_is_dropped_by_the_harmonic_summary.) "
             "Filed with the follow-up, #2319.")),
    ('tools/mono_m5a_score.py', 'max', 'harmonic_summary', 'max(measured)'):
        _v(REACHABLE,
             ("a NaN error in one partial is dropped and the returned `max_abs_error` is the largest of the "
             "others (0.0 for a 5 dB miss at h3). "
             "(tools/test_nan_aggregate_sites.py::test_a_nan_f0_or_partial_error_is_dropped_by_the_harmonic_summary.) "
             "Filed with the follow-up, #2319.")),
    ('tools/noise_stage_attribution.py', 'max', 'prediction_check', 'max(s["gate_nonlinearity"]["centroid"], s["gate_level"]["centroid"])'):
        _v(REACHABLE,
             ("MEASURED (#2086, the injection this entry named, with a finite baseline beside it): a NaN "
             "`gate_level` centroid (second) is dropped, `nl_or_level` reads the other stage's 120 and `holds` "
             "is True with that stage's distance gone from the prediction; a NaN `envelope` makes `holds` "
             "False. "
             "(tools/test_nan_aggregate_sites.py::test_a_nan_stage_centroid_leaves_the_noise_attribution_prediction_holding.) "
             "Filed with the follow-up, #2319.")),
    ('tools/pekonen_coloration_probe.py', 'max', 'verdict', 'max(ps)'):
        _v(REACHABLE,
             ("MEASURED (#2086, the injection this entry named, with a finite baseline beside it): a NaN fitted "
             "pole in any fold but the first is dropped and `C_stable` reads True on the spread of the other "
             "folds; first, the spread is nan and C fails. "
             "(tools/test_nan_aggregate_sites.py::test_a_nan_pole_in_one_fold_leaves_the_coloration_probe_stable.) "
             "Filed with the follow-up, #2319.")),
    ('tools/pekonen_coloration_probe.py', 'min', 'verdict', 'min(ps)'):
        _v(REACHABLE,
             ("the other end of the same spread; same measured drop or nan. Filed with the follow-up, #2319.")),
    ('tools/perceptual_gate.py', 'min', 'crosscheck', 'min(res, key=lambda k: res[k]["worst_ratio"])'):
        _v(REACHABLE,
             ("a candidate whose `verdict()` returned a NaN `worst_ratio` is passed over by the key and the "
             "other candidate is named `best`, with nothing in the row saying so. "
             "(tools/test_nan_aggregate_sites.py::test_a_nan_worst_ratio_keeps_its_candidate_from_being_named_best.) "
             "Filed with the follow-up, #2319.")),
    ('tools/pitch_trajectory.py', 'max', '_qualify_glide', 'max(float(np.min(tr.amp[m])), 1e-300)'):
        _v(UNREACHABLE,
           ("`tr.amp` is `trajectory()`'s `a`, refused unless `np.all(np.isfinite(a))` (L175); the "
            "other argument is a literal, and the result meets `not (db >= GLIDE_LATE_MIN_DB)` "
            "(L207), which is True for a NaN.")),
    ('tools/r0_capture.py', 'max', 'command_identity', 'max(live_apply)'):
        _v(REACHABLE,
             ("MEASURED (#2086, the injection this entry named, with a finite baseline beside it): "
             "`apply_frame` is read off the plan's JSON rows without a cast and is NOT part of the compared "
             "write key, so it reaches only this max. A NaN in the FIRST write's frame makes the max nan, `due "
             "<= nan` is False, and the setup/event-order check -- #299 B2's -- returns `[]` for a real "
             "violation (a write applying at 150 after an event due at 100). Second position, it is dropped "
             "and the violation is still flagged. "
             "(tools/test_nan_aggregate_sites.py::test_a_nan_in_the_first_apply_frame_disables_the_setup_event_order_check.) "
             "Filed with the follow-up, #2319.")),
    ('tools/r0_capture.py', 'min', 'command_identity', 'min(ev_due)'):
        _v(UNREACHABLE,
             ("MEASURED (#2086, the injection this entry named, with a finite baseline beside it): a NaN `due` "
             "is in the compared scheduled-event key (L714, relative to the first event), so the same row is "
             "reported as `scheduled event N differs` whatever this min reads: the output is never empty, and "
             "the L726 message never prints a bare `frame nan`. "
             "(tools/test_nan_aggregate_sites.py::test_a_nan_due_frame_is_reported_as_a_differing_event_not_swallowed.)")),
    ('tools/run_case.py', 'max', 'lead_report', 'max(0, need - i)'):
        _v(UNREACHABLE,
           "the same two integers against a literal."),
    ('tools/run_case.py', 'max', 'lead_report', 'max(i, 1)'):
        _v(UNREACHABLE,
           "the same index against a literal."),
    ('tools/run_case.py', 'min', 'lead_report', 'min(i, need)'):
        _v(UNREACHABLE,
           "integer: `i` is `_onset_index()`'s index and `need` a sum of ints (L1519-1521)."),
    ('tools/score_ensemble_i2s.py', 'min', 'control_report', 'min(len(injected), len(clean_mix))'):
        _v(UNREACHABLE,
           "integer: two lengths."),
    ('tools/sensitivity.py', 'min', 'refuse_unmeasurable_objective', 'min(objectives)'):
        _v(REACHABLE,
             ("MEASURED (#2086, the injection this entry named, with a finite baseline beside it): a NaN "
             "objective not in first position is dropped, `min > 0` holds and the function returns: the NaN "
             "objective is admitted as measurable; first, no `o <= 0` is found and `next()` raises an uncaught "
             "StopIteration -- loud, not clean. "
             "(tools/test_nan_aggregate_sites.py::test_a_nan_objective_not_in_first_position_is_admitted_as_measurable.) "
             "Filed with the follow-up, #2319.")),
    ('tools/verify_attack_context_model.py', 'max', 'verify', 'max(rms_max_delta, abs(value - recorded))'):
        _v(UNREACHABLE,
           ("`math.isclose(value, recorded, ...)` is asserted on the line above (L132) and is False "
            "for a NaN on either side, so the assert raises first.")),
    ('tools/werner_fig9.py', 'max', 'check', 'max(float(np.max(d)) for v in data.values() for _, d in v["curves"])'):
        _v(REACHABLE,
             ("MEASURED (#2086, the injection this entry named, with a finite baseline beside it): "
             "`from_artifact` is a json.loads. A NaN in Ht3's first curve -- the generator's first value -- is "
             "returned and `passive` FAILs; in Ht2's or Ht1's it is dropped, `passive` reads the loudest "
             "FINITE point and the whole gate passes. "
             "(tools/test_nan_aggregate_sites.py::test_a_nan_in_a_curve_that_is_not_the_first_passes_the_passivity_gate.) "
             "Filed with the follow-up, #2319.")),
    ('tools/werner_fig9.py', 'max', 'check', 'max(hi)'):
        _v(REACHABLE,
             ("the upper edge's max; same three axes, same measured drop or nan. Filed with the follow-up, "
             "#2319.")),
    ('tools/werner_fig9.py', 'max', 'check', 'max(lo)'):
        _v(REACHABLE,
             ("a NaN lower edge in Ht3 -- first in `data.values()` -- is returned and `one-x` FAILs; in Ht2's "
             "or Ht1's it is dropped and the two remaining axes agree. "
             "(tools/test_nan_aggregate_sites.py::test_a_nan_axis_edge_in_a_band_that_is_not_the_first_passes_the_one_x_gate.) "
             "Filed with the follow-up, #2319.")),
    ('tools/werner_fig9.py', 'max', 'check', 'max(sp["Ht1"], sp["Ht2"])'):
        _v(REACHABLE,
             ("a NaN Ht2 `peak_spread_db` is dropped and `prose` passes on Ht1's alone. "
             "(tools/test_nan_aggregate_sites.py::test_a_nan_peak_spread_in_ht2_passes_the_prose_gate.) Filed "
             "with the follow-up, #2319.")),
    ('tools/werner_fig9.py', 'max', 'check', "max(tc['points'], key=lambda r: abs(r['error_db']))"):
        _v(UNREACHABLE,
             ("MEASURED (#2086, the injection this entry named, with a finite baseline beside it): its only "
             "producer is `truncation_control`, which refuses or raises on every non-finite entrance (its own "
             "entry; "
             "tools/test_werner_fig9.py::test_control_a_non_finite_curve_never_reaches_the_truncation_controls_max). "
             "Forced past that producer, the call only changes which point the detail text names; the verdict "
             "is `worst_error_db`, computed over the same finite rows. "
             "(tools/test_nan_aggregate_sites.py::test_a_nan_point_error_cannot_reach_the_extrapolation_details_max.)")),
    ('tools/werner_fig9.py', 'max', 'truncation_control', 'max(abs(r["error_db"]) for r in rows)'):
        _v(UNREACHABLE,
            ("`worst_error_db`, which `check()`'s property 6 compares with `TRUNCATION_TOL_DB` (L637); "
             "registered because the filter visits `check` and not this producer. Measured on the "
             "committed evidence (`from_artifact`, a json.loads): every entrance to a NaN `error_db` "
             "is closed before the call. A NaN in the dB curve, first or not, is handed on by "
             "`db.max()` (L482), so `keep` is empty and L483 refuses for want of points; a NaN in "
             "the frequency axis makes the fit's lower bound `hz.min() * 0.2` a NaN "
             "(werner_fig4.py:702) and `least_squares` raises before a row exists -- a ValueError, "
             "not a Refused, so loud rather than clean; a NaN among `at_hz` fails the range test at "
             "L490 and is skipped. `truth` is `np.interp` of two finite arrays and `got` is a fit "
             "`least_squares` holds inside finite bounds. Pinned by "
             "`tools/test_werner_fig9.py::test_control_a_non_finite_curve_never_reaches_the_"
             "truncation_controls_max`.")),
    ('tools/werner_fig9.py', 'max', 'report', 'max(f for f, _d, ok in cells if ok)'):
        _v(UNREACHABLE,
           ("`f` is a third-octave centre out of `THIRD_OCTAVE_HZ`, a module constant (`tilt_table`, "
            "L729).")),
    ('tools/werner_fig9.py', 'min', 'check', 'min(hi)'):
        _v(REACHABLE,
             ("the upper edge's min; same three axes, same measured drop or nan. Filed with the follow-up, "
             "#2319.")),
    ('tools/werner_fig9.py', 'min', 'check', 'min(lo)'):
        _v(REACHABLE,
             ("the lower edge's min; same three axes, same measured drop or nan. Filed with the follow-up, "
             "#2319.")),
    ('tools/xdist_run_table.py', 'max', 'render_summary', 'max(r.peak_tree_rss_mb for r in group)'):
        _v(UNREACHABLE,
           ("`peak_tree_rss_mb` is `int(mem[\"peak_tree_rss_mb\"])` (L180), an integer, and an int has "
            "no NaN spelling; `int()` of a NaN or Infinity raises before the field is stored.")),
    ('tools/xdist_run_table.py', 'max', 'render_summary', 'max(walls)'):
        _v(UNREACHABLE,
           ("`walls` is `job_wall_min` (L211), a difference of two `datetime`s parsed by "
            "`fromisoformat` (`_t`, L155), divided by a constant. A datetime has no NaN and an "
            "unparseable stamp raises, so the float is finite or the run refuses. None is filtered "
            "out by the comprehension at L280.")),
    ('tools/xdist_run_table.py', 'min', 'render_summary', 'min(walls)'):
        _v(UNREACHABLE,
           "the other end of `max(walls)`: the same finite `job_wall_min` population (L211, L280)."),
}



def aggregate_gaps(sites: list[Aggregate], root: pathlib.Path = ROOT) -> list[str]:
    """`--aggregates --check`'s entire content."""
    return triage_gaps(sites, root, table=AGGREGATE_VERDICTS,
                       table_name="AGGREGATE_VERDICTS", what="max()/min()")


#: Roots the report walks and counts on every run but the gate does not read.
#: `model/` and `fpga/` were never in `AGGREGATE_ROOTS` (#2014 scanned
#: `tools/` only), so until #2086 nothing in this repository said how many
#: NaN-blind `max()` / `min()` calls they hold. They are scanned here, with the
#: gate's own exclusions, and NOT gated: under the policy in force each would
#: add its name-matched sites to the table (37 and 22 on origin/main @
#: c4fd3043), and a verdict is a reading of the arguments. That is a triage
#: backlog with a number on it, not a gap in the scanner.
AGGREGATE_SCAN_ROOTS = ("model", "fpga")

#: The two policies #2086 chose between, as the `named` kinds each one gates.
POLICIES = (
    ("(2) named for a verdict or registered -- IN FORCE", ("name", "registered")),
    ("(1) every function that refuses", ("name", "registered", "refuses")),
)


def policy_counts(sources: dict[str, str], roots: tuple = AGGREGATE_ROOTS) -> dict:
    """The coverage decision's denominators, from the walk that gates.

    One walk, `aggregate_sites` with `every_function=True`, classifies every
    function under `roots` as named / registered / refuses / neither, and the
    counts below are read off that -- so "how many sites does the name filter
    never see" cannot drift from what the gate sees. Tests and tools/probes/
    are excluded here exactly as they are there. `eligible` is the filed
    walk's own first-argument test, so a reader can tell a population from a
    running accumulator's other operand."""
    sites, unparsed = aggregate_sites(sources, roots, every_function=True)
    live = [s for s in sites if not (s.is_test or s.in_probes)]
    by = {k: [s for s in live if s.named == k] for k in ("name", "registered", "refuses", "neither")}
    out = {"files": len({s.path for s in live}), "discovered": len(live),
           "eligible": sum(s.filed for s in live), "unparsed": unparsed}
    for k, ss in by.items():
        out[k] = len(ss)
        out[f"{k}_functions"] = len({f"{s.path}:{s.func}" for s in ss})
        out[f"{k}_eligible"] = sum(s.filed for s in ss)
    out["gated"], out["ungated"], out["gated_functions"] = {}, {}, {}
    for label, kinds in POLICIES:
        ss = [s for s in live if s.named in kinds]
        out["gated"][label] = len(ss)
        out["ungated"][label] = len(live) - len(ss)
        out["gated_functions"][label] = len({f"{s.path}:{s.func}" for s in ss})
    # what switching to (1) would turn red before anyone had read it
    out["untriaged_under_1"] = sum(1 for s in by["refuses"] if s.key not in AGGREGATE_VERDICTS)
    return out


def _policy_report(label: str, c: dict) -> list[str]:
    """`policy_counts` as the lines the report prints."""
    p2, p1 = (lbl for lbl, _k in POLICIES)
    return [
        f"{label}: {c['discovered']} sites in {c['files']} files "
        f"({c['eligible']} pass the filed population test)",
        f"    {p2}: gated {c['gated'][p2]} in {c['gated_functions'][p2]} functions, "
        f"not gated {c['ungated'][p2]}",
        f"    {p1}: gated {c['gated'][p1]} in {c['gated_functions'][p1]} functions, "
        f"not gated {c['ungated'][p1]}",
        f"       what (1) adds over (2): {c['refuses']} sites in {c['refuses_functions']} "
        f"functions that refuse ({c['refuses_eligible']} eligible), "
        f"{c['untriaged_under_1']} UNTRIAGED -- the gate would go red on every one",
        f"       seen by neither policy: {c['neither']} sites in {c['neither_functions']} "
        f"functions ({c['neither_eligible']} eligible)",
    ]


def aggregates_main(gate: bool, ref: str | None, root: pathlib.Path = ROOT) -> int:
    sources = py_sources(ref, root, AGGREGATE_ROOTS)
    sites, unparsed = aggregate_sites(sources)
    scoped = [s for s in sites if s.in_scope]
    by_verdict = {v: 0 for v in VERDICTS}
    with_call = {path for path, src in sources.items()
                 if any(k in src for k in AGGREGATE_FINITE_NAMES)}
    for s in scoped:
        verdict = AGGREGATE_VERDICTS.get(s.key)
        if verdict:
            by_verdict[verdict[0]] += 1
    filed = [s for s in scoped if s.filed]
    beyond = [s for s in scoped if not s.filed]
    no_call = [s for s in filed if s.path not in with_call]
    has_call = [s for s in filed if s.path in with_call]
    print(f"NaN-blind max()/min() sites, read from {tree_label(ref, root)}")
    behind = _git(root, "rev-list", "--count", "HEAD..origin/main")
    if behind.isdigit() and int(behind) and ref is None:
        print(f"!! THIS TREE IS {behind} COMMITS BEHIND origin/main. The lines below describe "
              "that older tree, not main. Use --ref origin/main.")
    print(f"  builtin max()/min() with a non-literal argument, in a function named for a "
          f"verdict or registered: {len(scoped)} sites in "
          f"{len({s.path for s in scoped})} files")
    print(f"    the filed walk's own test (first argument a population): {len(filed)} sites in "
          f"{len({s.path for s in filed})} files = {len(has_call)} sites in "
          f"{len({s.path for s in has_call})} files with a finiteness call somewhere + "
          f"{len(no_call)} sites in {len({s.path for s in no_call})} files with none")
    print(f"    beyond that test: {len(beyond)} sites in {len({s.path for s in beyond})} files")
    print("  verdicts: " + ", ".join(f"{by_verdict[v]} {v}" for v in VERDICTS)
          + f"   table: {len(AGGREGATE_VERDICTS)} entries")
    for s in scoped:
        verdict, why, control = AGGREGATE_VERDICTS.get(s.key, ("<no verdict>", "", None))
        mark = " +" if control else ""
        print(f"{s.path}:{s.lineno} [{s.shape}] {s.func}: {verdict}{mark}  {why}")
    refusing = [s for s in sites if s.named == "refuses" and not (s.is_test or s.in_probes)]
    if refusing:
        funcs = sorted({f"{s.path}:{s.func}" for s in refusing})
        print(f"\nNOT GATED ({len(refusing)}): in {len(funcs)} functions under "
              f"{', '.join(AGGREGATE_ROOTS)} that refuse but are named "
              "for neither a verdict nor a property -- the name filter is the filed walk's. "
              "Register a function in AGGREGATE_REGISTRY to gate its sites.")
        print("  " + " ".join(funcs))
    # The decision's denominators print on every run, gate or not: a choice
    # between two policies is only explicit while both counts are in view.
    print("\nCOVERAGE DECISION (#2086): the same walk with every function visited, "
          "tests and tools/probes/ excluded as above")
    for line in _policy_report("/".join(AGGREGATE_ROOTS), policy_counts(sources)):
        print("  " + line)
    for r in AGGREGATE_SCAN_ROOTS:
        cr = policy_counts(py_sources(ref, root, (r,)), (r,))
        print(f"  {r}/ (scanned, not gated):")
        for line in _policy_report(r, cr):
            print("    " + line)
        if cr["unparsed"]:
            print(f"    DID NOT PARSE: {', '.join(cr['unparsed'])}")
    out = [s for s in sites if s.is_test or s.in_probes]
    if out:
        print(f"\nnot in scope, not triaged ({len(out)}): "
              + " ".join(f"{s.path}:{s.lineno}" for s in out))
    if unparsed:
        print(f"\nDID NOT PARSE: {', '.join(unparsed)}")
    print("\n'+' marks a REACHABLE site whose injected-NaN control exists. A verdict is a reading "
          "of the arguments, not a proof: each cites its guard or its path.")
    if not gate:
        return 0
    gaps = aggregate_gaps(sites, root)
    for g in gaps:
        print(f"GAP      {g}")
    if gaps:
        print(f"\n{len(gaps)} gap(s) against tools/nan_guard_audit.py::AGGREGATE_VERDICTS. A "
              "max()/min() that drops a NaN was added or changed without a verdict.")
        return 1
    print("OK       every in-scope site has a verdict and every verdict names a site")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--list", action="store_true",
                    help="print every fails-open guard, not just the counts")
    ap.add_argument("--check", action="store_true",
                    help="assert every registered boundary still checks finiteness; with "
                         "--sites, assert the per-site verdict table is complete and fresh")
    ap.add_argument("--sites", action="store_true",
                    help="list every shape A/B comparison site with its verdict (#1929)")
    ap.add_argument("--aggregates", action="store_true",
                    help="list every builtin max()/min() with a non-literal argument and its "
                         "verdict (#2014)")
    ap.add_argument("--ref", help="read the sources from this git ref instead of the "
                                   "working tree (e.g. origin/main)")
    args = ap.parse_args(argv)

    if args.sites:
        return sites_main(args.check, args.ref)

    if args.aggregates:
        return aggregates_main(args.check, args.ref)

    if args.check:
        gaps = boundary_gaps()
        for g in gaps:
            print(f"GAP      {g}")
        if gaps:
            print(f"\n{len(gaps)} of {len(BOUNDARIES)} audio-entry boundaries do not "
                  f"assert finiteness. A NaN entering there is invisible to every "
                  f"threshold guard downstream (#134).")
            return 1
        print(f"OK       {len(BOUNDARIES)} audio-entry boundaries all assert finiteness")
        return 0

    rows = []
    total = {"fails-open": 0, "fails-closed": 0, "indeterminate": 0}
    for rel in AUDIT_FILES:
        guards = audit_file(rel)
        counts = {k: 0 for k in total}
        reachable = 0
        for g in guards:
            counts[g.verdict] += 1
            total[g.verdict] += 1
            if g.verdict == _Verdict.OPEN and not g.int_domain:
                reachable += 1
        fin = sum(finite_checks(rel).values())
        rows.append((rel, counts, reachable, fin))

    w = max(len(r[0]) for r in rows)
    print(f"{'file':<{w}}  open  closed  indet  open&float?  finite-checks")
    for rel, counts, reachable, fin in rows:
        print(f"{rel:<{w}}  {counts['fails-open']:>4}  {counts['fails-closed']:>6}  "
              f"{counts['indeterminate']:>5}  {reachable:>11}  {fin:>13}")
    print(f"\n{total['fails-open']} fails-open, {total['fails-closed']} fails-closed, "
          f"{total['indeterminate']} indeterminate refusal guards.")
    print("'open&float?' drops the guards whose operands look like counts or "
          "lengths (heuristic; see --list).")
    print("A fails-open guard is a defect only where a NaN can REACH it, which is "
          "what the boundary checks are for: python3 tools/nan_guard_audit.py --check")

    if args.list:
        print()
        for rel in AUDIT_FILES:
            for g in audit_file(rel):
                if g.verdict == _Verdict.OPEN:
                    print(g)
    return 0


if __name__ == "__main__":
    sys.exit(main())
