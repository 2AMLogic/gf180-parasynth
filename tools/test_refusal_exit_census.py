"""CI wiring for `tools/refusal_exit_census.py --check` (issue #804, review).

The census shipped wired to nothing: no test collected it, it was absent from
`make verify`'s gate list and from `make verify-fast` (which is what CI runs),
so its --check sat RED on a PR whose CI was green -- the exact shape of the
"gate wired to nothing" failure the review round documented.  This file is
the wiring: it calls the census in-process on the real tree and through the
CLI exit path `make verify` invokes, and carries controls proving the gate
CAN fail -- a doctored contract set, a site refusing with an undeclared
status, or a pin emptied to accept such a site must each turn check() red.
A gate that cannot fail is not a gate.

Issue #868 re-keyed sites_outside_set from (file, line) pairs -- which reds
on any unrelated edit above the pinned lines -- to
(file, enclosing function, status) counts.  The #868 controls live here too:
Control A (a line shift above the sites stays green) was run RED against the
old pin before the re-key landed; Controls B (a new undeclared site, a third
refusal in the pinned function) prove the re-key opened no hole.

Issue #1790 added the third detector, the label/status pass, for a refusal
carried in prose -- `print("REFUSED: ...")` beside a bare `return 1` outside
any handler -- which the handler pass cannot see.  It is reported, never
pinned; its controls live here, and were run RED against a stub that saw
nothing before the detector landed.

Issue #1789 emptied sites_outside_set: the two exit-1 refusal handlers it
held -- both in tools/cymbal_vca_drive.py's main() -- now refuse with the
declared status, so nothing outside the declared set is accepted any more.
The #868 controls are about a pin's KEYING, which outlives its contents, so
they now state the one-exception pin they test against
(`documented_exception_pin`) instead of borrowing whatever the tree holds;
the removed sites are fed to the REAL pin, where they must be RED.

Issue #2162 added the fourth pass, subclass completeness.  REFUSAL_CLASSES is
a set of NAMES, and both passes that read it are blind to a refusal class
defined as a SUBCLASS under a name it does not hold: `ToleranceUncited`
(tools/tone_stage_schematic.py; raised, caught nowhere) and the eleven
modules' `class Refusal(refusal.Refused, Exception)`, whose eight handlers --
four exit-2 and four exit-3 sites -- handler_census did not count.  The pass
turns --check red when a scanned file defines a family subclass the set does
not name.  Its controls were run RED before the pass and the two names landed
(docs/verification-rules.md rule 1): against the unpatched set it reported
exactly those twelve (file, class) pairs, and the tree controls reinstate the
under-count it repairs.

Issue #2362.  That command then found two more on 9693b33a and main was red:
`NotQualified` (tools/refprofile.py) and `Traced`
(tools/probes/mono_attack_context_refusal_trace.py).  Decided from source,
NEITHER is listed in REFUSAL_CLASSES; both are entered in
EXCLUDED_HOMONYMS, which had shipped empty.  `NotQualified` is a VERDICT --
its two handlers in tools/capability_pack.py print GATE FAIL and return FAIL
-- so listing it is the `Rejected` category error; `Traced` is a probe-local
tracing wrapper no `except` clause names.  The tree controls below are
parametrized over every decision now, listed or excluded: undoing any one
turns --check red naming only that class.  Each exclusion also carries the
tree fact it rests on, so it is revisited when the fact changes.

Issue #2383.  #2375 listed five family subclasses in REFUSAL_CLASSES --
`TooShort` (tools/cymbal_low_tail.py), `Unbindable`
(tools/f1_level_capture.py), `Unverifiable` (tools/holdout.py),
`ScanRefused` (model/moog_probe.py) and `SourceUnavailable` (two modules)
-- with no DECISIONS entry, so no tree control ran for any of them: taking
one out of the set turned only the standing --check red, which is the gate
the controls exist to characterise.  Each is entered below as LISTED; the
four single-file names are pinned to their file in ONLY_IN, and
`SourceUnavailable` takes the derived path `Refusal` does.
"""
from __future__ import annotations

import ast
import collections
import pathlib
import sys
import textwrap

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import refusal_exit_census as census_mod                     # noqa: E402

# The two exit-1 refusal handlers in tools/cymbal_vca_drive.py's main() that
# #804 pinned as documented exceptions and #1789 moved to the declared REFUSED
# status, as (file, enclosing function, line) -- the shape handler_census
# produces.  A pin is keyed on (file, function, status, count) since #868, so
# the line here is informational; the function is what a pin reads.
VCA_SITES = [("tools/cymbal_vca_drive.py", "main", 1525),
             ("tools/cymbal_vca_drive.py", "main", 1531)]
# #804's pin for them, as sites_outside_set held it until #1789: one entry.
DOCUMENTED_EXCEPTION_PIN = [["tools/cymbal_vca_drive.py", "main", 1, 2]]


@pytest.fixture
def documented_exception_pin(monkeypatch):
    """Restore #804's one-exception pin for one test.  The real pin is empty
    since #1789, and the controls on the pin MECHANISM below are about its
    keying, not its contents -- so they name the pin they test against."""
    monkeypatch.setattr(census_mod, "EXPECTED",
                        {**census_mod.EXPECTED,
                         "sites_outside_set": DOCUMENTED_EXCEPTION_PIN})


def _result(no_evidence, handler_sites=None, constant_sites=None) -> dict:
    """A minimal census()-shaped result for the comparison logic.  Sites are
    (file, function, line) triples as handler_census/constant_census
    produce them (constant sites are module-level by construction)."""
    codes: dict[int, dict] = {}
    for c, sites in (handler_sites or {}).items():
        codes[c] = {"handler_sites": sites,
                    "handler_files": sorted({f for f, _, _ in sites}),
                    "constant_sites": []}
    for c, sites in (constant_sites or {}).items():
        codes.setdefault(c, {"handler_sites": [], "handler_files": [],
                             "constant_sites": sites})
    return {"n_python_files": 300, "no_evidence": list(no_evidence),
            "unlisted_subclasses": [], "codes": codes}


def test_check_is_green_on_this_tree():
    """The real gate: the shipped tree must satisfy its own census."""
    ok, lines = census_mod.check()
    assert ok, "\n".join(lines)


def test_main_dash_check_exits_zero():
    """The exact command `make verify` runs, through the CLI exit wiring."""
    assert census_mod.main(["--check"]) == 0


def test_an_edited_contract_set_turns_check_red(monkeypatch):
    """An accidental edit to tools/exit_contract.py's NO_EVIDENCE must fail
    the gate (here: 126 dropped from the set)."""
    monkeypatch.setattr(census_mod, "census", lambda: _result([2, 3]))
    ok, lines = census_mod.check()
    assert not ok, "\n".join(lines)
    assert any("NO-VERDICT set" in ln for ln in lines)


def test_an_undeclared_refusal_status_turns_check_red(monkeypatch):
    """The defect this census exists to catch: a site refusing with a status
    outside the declared set (a future exit 4, say)."""
    monkeypatch.setattr(census_mod, "census",
                        lambda: _result([2, 3, 126],
                                        handler_sites={4: [VCA_SITES[0]]}))
    ok, lines = census_mod.check()
    assert not ok, "\n".join(lines)
    assert any("outside the declared set" in ln for ln in lines)


def test_emptying_the_pin_does_not_accept_an_undeclared_site(monkeypatch):
    """Control on the pin itself: the same undeclared site with
    sites_outside_set emptied must ALSO be red -- the pin constrains; editing
    it to accept the defect is visible, not silent (and the census's own
    sources carry the documented reasons for each pinned exception)."""
    monkeypatch.setattr(census_mod, "census",
                        lambda: _result([2, 3, 126],
                                        handler_sites={4: [VCA_SITES[0]]}))
    monkeypatch.setattr(census_mod, "EXPECTED",
                        {**census_mod.EXPECTED, "sites_outside_set": []})
    ok, _ = census_mod.check()
    assert not ok


def test_the_exit_one_refusals_1789_removed_turn_check_red(monkeypatch):
    """#1789. The two exit-1 refusal handlers in cymbal_vca_drive.py's main()
    were #804's pinned, documented exceptions; they now refuse with the
    declared status and the pin is empty, so the census they made -- fed back
    in -- must be RED.  GREEN against the old pin before it was emptied
    (docs/verification-rules.md rule 1): this is what says the gate notices a
    refusal rendered as FAIL coming back."""
    monkeypatch.setattr(census_mod, "census",
                        lambda: _result([2, 3, 126], handler_sites={1: VCA_SITES}))
    ok, lines = census_mod.check()
    assert not ok
    assert any("outside the declared set" in ln for ln in lines)


def test_control_a_listed_exception_is_still_admitted(documented_exception_pin,
                                                     monkeypatch):
    """Control for the one above: with #804's one-exception pin restored, the
    same two sites are green -- the red comes from the pin being empty, not
    from a census that rejects every exception.  A pin still admits exactly
    what it lists; an exception is a decision recorded in one place."""
    monkeypatch.setattr(census_mod, "census",
                        lambda: _result([2, 3, 126], handler_sites={1: VCA_SITES}))
    ok, lines = census_mod.check()
    assert ok, "\n".join(lines)


# ---------------------------------------------------------------- issue #868
# The sites_outside_set pin was keyed on (file, line) pairs, so an unrelated
# edit ABOVE the pinned lines in tools/cymbal_vca_drive.py reds --check with
# the exit contract intact.  These controls pin the behaviour the re-keyed
# pin must have; Control A was run RED against the line-keyed pin first
# (docs/verification-rules.md rule 1).  Since #1789 the real pin is empty, so
# these controls state #804's one-exception pin through the fixture.

def test_control_a_line_shift_above_the_sites_stays_green(documented_exception_pin,
                                                         monkeypatch):
    """Control A (issue #868): an unrelated edit above the pinned sites --
    one inserted comment line shifts both down one -- must leave --check
    green.  On the line-keyed pin this exact census was RED while the exit
    contract was untouched: the defect this issue repairs.  The pin under
    test is #804's, supplied by the fixture: this control is about a pin's
    keying, not its contents."""
    shifted = [("tools/cymbal_vca_drive.py", "main", 1526),
               ("tools/cymbal_vca_drive.py", "main", 1532)]
    monkeypatch.setattr(census_mod, "census",
                        lambda: _result([2, 3, 126], handler_sites={1: shifted}))
    ok, lines = census_mod.check()
    assert ok, "\n".join(lines)


def test_control_b_new_undeclared_site_elsewhere_turns_check_red(documented_exception_pin,
                                                               monkeypatch):
    """Control B (issue #868): a new undeclared exit-4 refusal in another
    function and file must still turn --check red -- re-keying the pin must
    not open a hole the old pin did not have.  The two listed sites are
    admitted by the fixture's pin, so it is the exit-4 alone that reds."""
    monkeypatch.setattr(census_mod, "census",
                        lambda: _result([2, 3, 126],
                                        handler_sites={1: VCA_SITES,
                                                       4: [("tools/exit_probe_other.py", "run", 40)]}))
    ok, lines = census_mod.check()
    assert not ok, "\n".join(lines)
    assert any("outside the declared set" in ln for ln in lines)


def test_control_b_third_refusal_in_the_pinned_function_turns_check_red(
        documented_exception_pin, monkeypatch):
    """Control B (issue #868): a THIRD exit-1 refusal inside the same pinned
    function must turn --check red -- the count is part of the pin."""
    monkeypatch.setattr(census_mod, "census",
                        lambda: _result([2, 3, 126],
                                        handler_sites={1: VCA_SITES + [("tools/cymbal_vca_drive.py", "main", 1600)]}))
    ok, lines = census_mod.check()
    assert not ok, "\n".join(lines)


def test_module_level_handler_keys_as_module_not_crash():
    """Edge case (issue #868): a refusal handler with no enclosing def keys
    as "<module>", a distinct key that cannot collide with a function name."""
    tree = ast.parse(textwrap.dedent("""
        try:
            risky()
        except Refused:
            pass
    """))
    found = census_mod._handlers_in_scope(tree)
    assert [func for func, _ in found] == [census_mod.MODULE_LEVEL]


def test_nested_function_handler_keys_on_the_innermost_def():
    """Edge case (issue #868): a handler inside a nested def keys on the
    innermost function, not the outer one."""
    tree = ast.parse(textwrap.dedent("""
        def outer():
            def inner():
                try:
                    risky()
                except Refused:
                    return 4
            return inner
    """))
    found = census_mod._handlers_in_scope(tree)
    assert [func for func, _ in found] == ["inner"]


# --------------------------------------------------------------- issue #1790
# The handler pass counts `except <refusal>: ... return <status>` sites.  A
# refusal carried in PROSE -- a function that prints a string starting
# REFUSED and also `return 1`s outside any handler -- has no handler to read,
# so the census was green on a tree where tools printed REFUSED and exited 1,
# which run_all.py renders FAIL: the #804 label/status inversion.  The
# label/status pass is the third detector.  It is REPORTED, never pinned: the
# sites belong to the tools that print them (#1769, #1786, #1789), and a pin
# that reds on their merges gets trained away.  These controls were run RED
# against a stub whose label_sites had the right signature and returned
# nothing (docs/verification-rules.md rule 1).

# The injected bug: REFUSED printed, a bare `return 1` beside it, no handler.
# Line 7 is the `return 1`; a site is named by the statement that carries the
# status, never by the print.
INJECTED = """
    REFUSED = 2

    def run(a):
        if not a:
            print("REFUSED: x")
            return 1
        return 0
"""


def _label(src, no_evidence=(2, 3, 126)):
    """label_sites over synthetic source, with the module's own constants and
    the contract's outcome names resolved the way label_census resolves them."""
    tree = ast.parse(textwrap.dedent(src))
    return census_mod.label_sites(
        tree, census_mod._module_int_assigns(tree), census_mod._exit_contract_imports(tree),
        {"PASS": 0, "FAIL": 1, "REFUSED": 2}, frozenset(no_evidence))


def test_control_1790_refused_label_beside_bare_return_1_is_reported():
    """The injected bug turns the pass non-empty: one site, exit 1."""
    assert _label(INJECTED) == [(1, "run", 7)]


def test_control_1790_the_handler_pass_is_blind_to_the_injected_bug():
    """Wrong before it was right, recorded: on the same source the handler
    pass's detector finds no handler at all, which is how --check stayed green
    while tools printed REFUSED and exited 1."""
    assert census_mod._handlers_in_scope(ast.parse(textwrap.dedent(INJECTED))) == []


def test_control_1790_same_function_returning_refused_2_is_silent():
    """The compliant shape: the function prints REFUSED and returns REFUSED
    (2, in NO_EVIDENCE) -- no site."""
    src = INJECTED.replace("return 1", "return REFUSED")
    assert _label(src) == []


def test_label_pass_reports_an_undeclared_status_under_its_own_exit():
    """A `return 4` beside the label is listed under exit 4.  Only the
    handler pass's sites_outside_set pin reds on an undeclared status; this
    pass shows the label was there."""
    src = INJECTED.replace("return 1", "return 4")
    assert _label(src) == [(4, "run", 7)]


def test_label_pass_trailing_success_return_is_not_reached_by_the_label():
    """The `return 0` at the end of the function is not listed: the `return 1`
    above it ended the label.  (Every one of the functions on the current
    tree ends in one.)"""
    assert 0 not in {status for status, _, _ in _label(INJECTED)}


def test_label_pass_lists_a_refused_label_beside_return_0():
    """Rendered PASS, the worst inversion, and inside the issue's
    `<int not in NO_EVIDENCE>`.  Listing it is safe only because the label
    must sit beside the return; under function granularity it would have
    listed every function's success return."""
    src = INJECTED.replace("return 1", "return 0")
    assert _label(src) == [(0, "run", 7)]


# ---- the BESIDE walk.  "The function prints REFUSED somewhere" was the first
# rule: on the tree of 03148399 it listed 50 sites, at least 14 of them a
# main() whose REFUSED paths all `return 2` inside handlers, beside a
# correctly-labelled FAIL return.  The controls below discriminate the two
# rules and were run RED against the function-granularity code.

def test_label_pass_sees_through_a_transparent_statement():
    """tools/dsp_dpreg_extract.py:466-468: a diagnostic line sits between the
    label and the return.  This is the input that defeats the issue's
    `grep -A1`, which is why that grep counted 12 and not 14."""
    src = """
        def run(a):
            if not a:
                print(f"REFUSED: vivado batch failed rc={a}")
                tail_log()
                return 1
            return 0
    """
    assert _label(src) == [(1, "run", 6)]


def test_label_pass_an_earlier_return_ends_the_label():
    """The common compliant main(): REFUSED printed inside a handler that
    returns 2, and a separate FAIL path returning 1.  Not an inversion, with
    or without a FAIL message of its own -- the handler's return ended the
    label.  Function granularity listed both."""
    src = """
        REFUSED = 2

        def run(a):
            try:
                risky()
            except Refused as exc:
                print(f"REFUSED: {exc}")
                return REFUSED
            if not a:
                print("FAIL: controls did not pass")
                return 1
            return 0
    """
    assert _label(src) == []
    silent = src.replace('                print("FAIL: controls did not pass")\n', "")
    assert _label(silent) == []


def test_label_pass_a_differently_labelled_print_relabels():
    """A REFUSED print with no return after it, then a FAIL print, then the
    return: the return's label is FAIL."""
    src = """
        def run(a):
            if a:
                print("REFUSED: x")
            print(f"FAIL: {a}")
            return 1
    """
    assert _label(src) == []


def test_label_pass_a_raise_ends_the_label():
    """A raise after the print ends that path exactly as a return does."""
    src = """
        def run(a):
            if a:
                print("REFUSED: x")
                raise Refused("x")
            return 1
    """
    assert _label(src) == []


def test_label_pass_sees_a_handler_that_prints_and_falls_through():
    """A refusal handler that prints REFUSED and does NOT return falls through
    to a `return 1`: the handler pass counts nothing (no Return inside), so
    the label pass must.  The handler's print is a label like any other."""
    src = """
        def run(a):
            try:
                risky()
            except Refused as exc:
                print(f"REFUSED: {exc}")
            return 1
    """
    assert _label(src) == [(1, "run", 7)]


def test_label_pass_sees_the_newline_prefixed_label():
    """Two of the three sites the issue named print `"\\nREFUSED: ..."`.  A
    startswith() on the raw literal is the input that defeats the check."""
    src = INJECTED.replace('print("REFUSED: x")', 'print("\\nREFUSED: x")')
    assert _label(src) == [(1, "run", 7)]


def test_label_pass_reads_an_f_string_with_a_literal_prefix():
    """Six of the sites print `f"REFUSED: ... {x}"`.  An f-string that opens
    on a formatted value has no label this pass can read."""
    src = INJECTED.replace('print("REFUSED: x")', 'print(f"REFUSED: {a}")')
    assert _label(src) == [(1, "run", 7)]
    blind = INJECTED.replace('print("REFUSED: x")', 'print(f"{a} REFUSED")')
    assert _label(blind) == []


def test_label_pass_ignores_a_label_that_only_contains_refused():
    """`MISSED: ... expected REFUSED` (tools/check_iverilog_generate_case_string.py)
    is a control miss, not a refusal; neither is a word that merely begins
    with the seven letters."""
    src = INJECTED.replace('print("REFUSED: x")', 'print(f"MISSED: expected REFUSED, got {a}")')
    assert _label(src) == []
    src = INJECTED.replace('print("REFUSED: x")', 'print("REFUSED_TYPES = ()")')
    assert _label(src) == []


def test_label_pass_is_silent_without_the_label():
    """A `return 1` in a function that never prints REFUSED is an ordinary
    FAIL exit, correctly rendered."""
    src = INJECTED.replace('print("REFUSED: x")', 'print(f"FAIL: {a}")')
    assert _label(src) == []


def test_label_pass_defers_to_the_handler_pass_inside_a_refusal_handler():
    """Inside a refusal handler the handler pass owns the site: it counts it
    and, for exit 1, sites_outside_set pins it (tools/cymbal_vca_drive.py).
    The label pass lists only what that pass cannot see, so the pinned
    in-handler `return 1` is not listed a second time."""
    pinned = """
        def run(a):
            try:
                risky()
            except SourceUnavailable as exc:
                print(f"REFUSED (--require-source): {exc}")
                return 1
            return 0
    """
    assert _label(pinned) == []
    assert [func for func, _ in
            census_mod._handlers_in_scope(ast.parse(textwrap.dedent(pinned)))] == ["run"]


def test_label_pass_sees_a_non_refusal_handler():
    """`except OSError:` is not in REFUSAL_CLASSES, so the handler pass is
    blind to a REFUSED + `return 1` inside it; the label pass is not."""
    src = """
        def run(a):
            try:
                risky()
            except OSError as exc:
                print(f"REFUSED: {exc}")
                return 1
            return 0
    """
    assert _label(src) == [(1, "run", 7)]


def test_label_pass_nested_function_keys_on_the_innermost_def():
    """Edge case (issue #1790, the #868 test shape): a print and a return in
    a nested def belong to the nested def, not the enclosing one."""
    nested = """
        def outer():
            def inner(a):
                print("REFUSED: x")
                return 1
            return inner
    """
    assert _label(nested) == [(1, "inner", 5)]


def test_label_pass_is_blind_to_a_refusal_printed_in_a_helper():
    """The documented blind spot, pinned so it stays true: the caller returns
    1 but never prints; the callee prints but returns no status."""
    helper = """
        def _refuse(msg):
            print(f"REFUSED: {msg}")

        def run(a):
            if not a:
                _refuse("x")
                return 1
            return 0
    """
    assert _label(helper) == []


def test_render_lists_label_sites_as_file_line():
    """The census output names each label/status site as file:line."""
    res = _result([2, 3, 126], handler_sites={1: []})
    res["codes"][1]["run_all_state"] = "FAIL"
    res["codes"][1]["label_sites"] = [("tools/x.py", "main", 12)]
    assert "exit 1  tools/x.py:12  (in main)" in census_mod.render(res)


def test_check_reports_label_sites_without_pinning_them(monkeypatch):
    """Reported, not pinned: label/status sites leave --check green, and
    their count prints so drift is visible in every run."""
    res = _result([2, 3, 126], handler_sites={1: []})
    res["codes"][1]["label_sites"] = [("tools/x.py", "main", 12), ("tools/y.py", "main", 3)]
    monkeypatch.setattr(census_mod, "census", lambda: res)
    ok, lines = census_mod.check()
    assert ok, "\n".join(lines)
    assert any("2 label/status sites" in ln for ln in lines)


def test_shared_trees_parse_each_file_once_and_change_no_result(tmp_path, monkeypatch):
    """The three passes share one read+parse per file (the census's runtime is
    nearly all parsing, #1827 review).  Control: counting `ast.parse` calls
    fails if a pass re-parses; comparing against the standalone call fails if
    sharing changes a result."""
    src = textwrap.dedent('''
        import sys
        REFUSED = 2
        def main():
            try:
                pass
            except Refused:
                return 2
            print("REFUSED: no evidence")
            return 1
    ''')
    (tmp_path / "a.py").write_text(src)
    (tmp_path / "test_skip.py").write_text(src)
    (tmp_path / "bad.py").write_text("def (:\n")
    monkeypatch.setattr(census_mod, "ROOT", tmp_path)
    files = ["a.py", "test_skip.py", "bad.py"]
    contract = {"REFUSED": 2}

    real_parse, calls = ast.parse, []
    monkeypatch.setattr(census_mod.ast, "parse",
                        lambda text, *a, **k: calls.append(text) or real_parse(text, *a, **k))
    trees = census_mod.parse_sources(files)
    shared = (census_mod.handler_census(files, contract, trees),
              census_mod.constant_census(files, trees),
              census_mod.label_census(files, contract, frozenset({2}), trees))
    assert len(calls) == 2, "a.py and bad.py are parsed once each; test_ files never"
    assert set(trees) == {"a.py"}

    alone = (census_mod.handler_census(files, contract),
             census_mod.constant_census(files),
             census_mod.label_census(files, contract, frozenset({2})))
    assert shared == alone
    assert shared[0] and shared[1], "the fixture must exercise handler and constant passes"


def test_leaf_skipping_walkers_equal_the_full_walk_on_deeply_nested_input():
    """The walkers skip leaf node types (`_LEAF_TYPES`) for speed (#1827
    review).  The input that would defeat that is a site or an import buried
    under every statement/expression nesting: an `exit_contract` import inside
    a def's `if`/`try`, a handler under `with`/`for`, a REFUSED print inside a
    conditional expression's call.  The skip must find each one, i.e. agree
    with an unpruned ast.walk reference."""
    src = textwrap.dedent('''
        def outer():
            if True:
                try:
                    from exit_contract import REFUSED as R, PASS
                except ImportError:
                    pass
            def inner():
                with open("x") as f:
                    for _ in range(1):
                        try:
                            pass
                        except refusal.Refused:
                            return 2
                x = (print("REFUSED: nested") if f else None)
                return 2
    ''')
    tree = ast.parse(src)
    ref = {}
    for n in ast.walk(tree):
        if isinstance(n, ast.ImportFrom) and n.module == "exit_contract":
            for a in n.names:
                ref[a.asname or a.name] = a.name
    assert census_mod._exit_contract_imports(tree) == ref == {"R": "REFUSED", "PASS": "PASS"}
    handlers = census_mod._handlers_in_scope(tree)
    ref_handlers = [n for n in ast.walk(tree) if isinstance(n, ast.ExceptHandler)]
    assert {id(h) for _, h in handlers} == {id(h) for h in ref_handlers}
    sites = census_mod.label_sites(tree, {}, {}, {"REFUSED": 2}, frozenset())
    assert [(s[0], s[1]) for s in sites] == [(2, "inner")], sites


# --------------------------------------------------------------- issue #2162
# REFUSAL_CLASSES is a hand-maintained set of NAMES, and both passes that read
# it are blind to a refusal class defined as a SUBCLASS under a name it does
# not hold.  On the tree of fc382a59 that was `ToleranceUncited`
# (tools/tone_stage_schematic.py; raised, caught nowhere) and the eleven
# modules' `class Refusal(refusal.Refused, Exception)`, whose eight handlers
# -- four exit-2 sites and four exit-3 sites -- handler_census did not count.
# The fourth pass, unlisted_refusal_subclasses, turns --check red when a
# scanned file defines a family subclass the set does not name.
#
# Every control below was run RED before the pass and the two names landed
# (docs/verification-rules.md rule 1).  The one exception says so in its
# docstring: it is an invariant, not a control.

HANDLER_CONTRACT = {"PASS": 0, "FAIL": 1, "REFUSED": 2}
# The two names #2162 added, bare and attribute-qualified as the tree writes
# them (`except cr.Refusal:`, pnr/shuttle/report_halfslot.py).
NEWLY_LISTED = ["ToleranceUncited", "ts.ToleranceUncited", "Refusal", "cr.Refusal"]


def _unlisted(src):
    """The subclass pass over synthetic source, parsed here (never by the
    pass), against the shipped REFUSAL_CLASSES."""
    return census_mod.unlisted_refusal_subclasses(
        ["x.py"], {"x.py": ast.parse(textwrap.dedent(src))})


def _handled(src):
    """handler_census over synthetic source, as (exit status, function)."""
    tree = ast.parse(textwrap.dedent(src))
    by = census_mod.handler_census(["x.py"], HANDLER_CONTRACT, {"x.py": tree})
    return sorted((c, func) for c, sites in by.items() for _, func, _ in sites)


def _labelled(src):
    """label_sites over synthetic source, as (exit status, function)."""
    return [(status, func) for status, func, _ in _label(src)]


@pytest.fixture(scope="module")
def scanned_tree():
    """The repository's scanned files, parsed once for the tree controls; the
    contract's outcome names read the way census() reads them; and the
    handler census of the unmodified tree, taken once with the shipped set."""
    files = census_mod.tracked_python()
    contract = census_mod._contract_ints(
        ast.parse((census_mod.ROOT / census_mod.CONTRACT).read_text()))
    trees = census_mod.parse_sources(files)
    return files, trees, contract, census_mod.handler_census(files, contract, trees)


# ---- the handler and label passes, on the two newly listed names.

@pytest.mark.parametrize("status", [1, 4])
@pytest.mark.parametrize("clause", NEWLY_LISTED)
def test_handler_pass_counts_a_newly_listed_name_returning_an_undeclared_status(
        clause, status, monkeypatch):
    """With the name in the set the handler is the handler pass's: counted
    under its status, and deferred by the label pass.  The control is inside:
    with the name out -- the tree before #2162 -- the same handler is counted
    by nobody, and only the label pass sees it; that pass reports and never
    pins, so an undeclared status here could not turn --check red."""
    src = f"""
        import tools.tone_stage_schematic as ts
        import pnr.shuttle.check_route as cr

        def run():
            try:
                risky()
            except {clause}:
                print("REFUSED: x")
                return {status}
            return 0
    """
    assert _handled(src) == [(status, "run")]
    assert _labelled(src) == []
    name = clause.rsplit(".", 1)[-1]
    monkeypatch.setattr(census_mod, "REFUSAL_CLASSES",
                        census_mod.REFUSAL_CLASSES - {name})
    assert _handled(src) == []
    assert _labelled(src) == [(status, "run")]


@pytest.mark.parametrize("clause", NEWLY_LISTED)
def test_check_goes_red_on_an_undeclared_status_in_a_newly_listed_handler(clause,
                                                                         monkeypatch):
    """End to end through the comparison logic: `return 4` inside the handler
    is a site outside the declared set."""
    src = f"""
        def run():
            try:
                risky()
            except {clause}:
                return 4
            return 0
    """
    by = census_mod.handler_census(["x.py"], HANDLER_CONTRACT,
                                   {"x.py": ast.parse(textwrap.dedent(src))})
    assert [(c, f, func) for c, sites in by.items() for f, func, _ in sites] == \
        [(4, "x.py", "run")]
    monkeypatch.setattr(census_mod, "census",
                        lambda: _result([2, 3, 126], handler_sites=by))
    ok, lines = census_mod.check()
    assert not ok, "\n".join(lines)
    assert any("outside the declared set" in ln for ln in lines)


# ---- the subclass pass over synthetic source: every base shape the tree
# writes, and the shapes that would defeat a narrower resolver (rule 8).

def test_subclass_pass_flags_a_direct_subclass():
    """tools/cymbal_vca_drive.py and tools/tone_stage_schematic.py
    (`class SourceUnavailable(Refused)`) are this shape, listed."""
    src = """
        class Refused(refusal.Refused, Exception):
            pass

        class Sub(Refused):
            pass
    """
    assert _unlisted(src) == [("x.py", "Sub")]


def test_subclass_pass_reads_a_dotted_base_by_its_last_attribute():
    """`refusal.Refused`; a module alias (`bass.Refused`,
    tools/diagnose_m1a_harmonic_phase.py); a package path
    (`pkg.mod.SourceUnavailable`); a sibling's subclass (`cr.Refusal`)."""
    src = """
        import pkg.mod as m
        import check_route as cr

        class Sub(m.SourceUnavailable):
            pass

        class Also(refusal.Refused):
            pass

        class Deeper(cr.Refusal):
            pass
    """
    assert _unlisted(src) == [("x.py", "Also"), ("x.py", "Deeper"), ("x.py", "Sub")]


def test_subclass_pass_follows_a_chain_to_a_fixed_point():
    """`class B(A)` after `class A(Refused)`, to a fixed point rather than in
    one sweep.  The input is built to defeat a ONE-sweep pass whatever order
    it walks in: chain P (`Zed`, `Mid`, `Abe`) resolves in source order and
    by name descending, chain Q (`A3`, `B3`, `C3`) in reverse source order
    and by name ascending -- so no walk that follows source order, reverse
    source order or the names either way resolves both in one sweep.
    WRONG BEFORE IT WAS RIGHT: the first control held chain Q alone, which
    the pass's reverse-source walk resolves in a single sweep, and a
    one-sweep mutant passed it."""
    src = """
        class Refused(refusal.Refused, Exception):
            pass

        class Zed(Refused):
            pass

        class Mid(Zed):
            pass

        class Abe(Mid):
            pass

        class C3(B3):
            pass

        class B3(A3):
            pass

        class A3(Refused):
            pass
    """
    assert _unlisted(src) == [("x.py", "A3"), ("x.py", "Abe"), ("x.py", "B3"),
                              ("x.py", "C3"), ("x.py", "Mid"), ("x.py", "Zed")]


def test_subclass_pass_flags_an_aliased_base():
    """`from refusal import Refused as R; class Sub(R)`, at module level and
    written inside a def."""
    src = """
        from refusal import Refused as R

        class Sub(R):
            pass
    """
    assert _unlisted(src) == [("x.py", "Sub")]
    nested = """
        def make():
            from refusal import Refused as R

            class Sub(R):
                pass
            return Sub
    """
    assert _unlisted(nested) == [("x.py", "Sub")]


def test_subclass_pass_flags_a_class_nested_in_a_function():
    src = """
        class Refused(refusal.Refused, Exception):
            pass

        def make():
            class Sub(Refused):
                pass
            return Sub
    """
    assert _unlisted(src) == [("x.py", "Sub")]


def test_subclass_pass_follows_a_module_level_name_alias_and_stops_on_a_cycle():
    """`Alias = ts.ToleranceUncited`, through a second alias; and a ring of
    aliases that never reaches the family is not a family, and does not
    hang."""
    src = """
        import tools.tone_stage_schematic as ts

        Base = ts.ToleranceUncited
        Alias = Base

        class Sub(Alias):
            pass
    """
    assert _unlisted(src) == [("x.py", "Sub")]
    ring = """
        class Refused(refusal.Refused, Exception):
            pass

        A = B
        B = A

        class Sub(A):
            pass
    """
    assert _unlisted(ring) == []


def test_subclass_pass_ignores_a_bare_dataclass_record():
    """fpga/midi_session.py: `@dataclass class Refusal:` with no bases is a
    log record, not an exception.  It is not a refusal base, and it is not
    itself an unlisted subclass."""
    src = """
        from dataclasses import dataclass

        @dataclass
        class Refusal:
            t: float
            raw: bytes
            category: str
    """
    assert _unlisted(src) == []


def test_subclass_pass_names_nothing_the_set_already_names():
    """The tree's own listed shapes, and two classes outside the family."""
    src = """
        import refusal
        import bass

        class Refused(bass.Refused, RuntimeError):
            pass

        class Refusal(refusal.Refused, Exception):
            pass

        class SourceUnavailable(Refused):
            pass

        class ToleranceUncited(Refused):
            pass

        class Unrelated(Exception):
            pass

        class Wrapper(Unrelated):
            pass
    """
    assert _unlisted(src) == []


def test_subclass_pass_honours_a_documented_homonym_exclusion_per_file(monkeypatch):
    """EXCLUDED_HOMONYMS admits exactly the (file, class) pairs it lists.  The
    same class name in another file is still reported: the exclusion is
    keyed on the finding, never on the bare name, so it cannot hide a real
    subclass of that name elsewhere."""
    src = """
        class Refused(refusal.Refused, Exception):
            pass

        class Rejected(Refused):
            pass
    """
    assert _unlisted(src) == [("x.py", "Rejected")]
    monkeypatch.setattr(census_mod, "EXCLUDED_HOMONYMS", frozenset({("x.py", "Rejected")}))
    assert _unlisted(src) == []
    monkeypatch.setattr(census_mod, "EXCLUDED_HOMONYMS", frozenset({("y.py", "Rejected")}))
    assert _unlisted(src) == [("x.py", "Rejected")]


def test_the_homonym_exclusion_ships_exactly_the_documented_pairs():
    """Pinned exactly, not "non-empty": a pair is a documented decision in
    the module, with its reason above it, visible in review like an entry in
    sites_outside_set -- so nothing slips in beside the two #2362 decided."""
    assert census_mod.EXCLUDED_HOMONYMS == frozenset(EXCLUDED_DECISIONS.values())


# ---- issue #2362: the decisions, and the controls that undo each one.

# The pairs EXCLUDED_HOMONYMS held none of from #2162 until #2362 recorded a
# decision for each: `NotQualified` is a VERDICT (its handlers return FAIL),
# `Traced` an instrument no handler names.  Reasons: above the constant.
EXCLUDED_DECISIONS = {
    "NotQualified": ("tools/refprofile.py", "NotQualified"),
    "Traced": ("tools/probes/mono_attack_context_refusal_trace.py", "Traced"),
}

# Every decision the completeness pass rests on, by the class name it is
# about, as (how it is recorded, what to undo).  A LISTED name sits in
# REFUSAL_CLASSES; an EXCLUDED pair in EXCLUDED_HOMONYMS.  The tree controls
# below run once per entry, so a decision absent from here has no control.
LISTED, EXCLUDED = "listed", "excluded"
DECISIONS = {
    "ToleranceUncited": (LISTED, "ToleranceUncited"),
    "Refusal": (LISTED, "Refusal"),
    "TooShort": (LISTED, "TooShort"),
    "Unbindable": (LISTED, "Unbindable"),
    "Unverifiable": (LISTED, "Unverifiable"),
    "ScanRefused": (LISTED, "ScanRefused"),
    "SourceUnavailable": (LISTED, "SourceUnavailable"),
    **{name: (EXCLUDED, pair) for name, pair in EXCLUDED_DECISIONS.items()},
}
# The one file each single-file LISTED decision is defined in; `Refusal` and
# `SourceUnavailable` (tools/cymbal_vca_drive.py, tools/tone_stage_schematic.py)
# are each defined in several modules and their lists are derived from the trees.
ONLY_IN = {
    "ToleranceUncited": "tools/tone_stage_schematic.py",
    "TooShort": "tools/cymbal_low_tail.py",
    "Unbindable": "tools/f1_level_capture.py",
    "Unverifiable": "tools/holdout.py",
    "ScanRefused": "model/moog_probe.py",
}


def _revert(monkeypatch, name):
    """Undo one decision in the shipped constants, as an edit that drops it
    would: the name out of the set, or the pair out of the exclusion.
    Asserts the decision was there to undo, so a control cannot pass
    vacuously against a tree that never held it."""
    kind, key = DECISIONS[name]
    if kind == LISTED:
        assert key in census_mod.REFUSAL_CLASSES
        monkeypatch.setattr(census_mod, "REFUSAL_CLASSES",
                            census_mod.REFUSAL_CLASSES - {key})
    else:
        assert key in census_mod.EXCLUDED_HOMONYMS
        monkeypatch.setattr(census_mod, "EXCLUDED_HOMONYMS",
                            census_mod.EXCLUDED_HOMONYMS - {key})


def test_control_2362_listing_not_qualified_would_count_a_verdict_as_a_refusal(monkeypatch):
    """Why `NotQualified` is excluded rather than listed (rule 8: the input
    that defeats the OTHER decision).  tools/capability_pack.py catches it
    to return FAIL -- a verdict run_all.py renders correctly -- so with the
    name in REFUSAL_CLASSES the handler pass counts that `return FAIL` as a
    refusal reported as exit 1, the #804 inversion, and sites_outside_set
    pins it as a defect: the `Rejected` category error, again.  Excluded, no
    pass sees a site: the handler is not the handler pass's, and the label
    pass reads GATE FAIL, not REFUSED.  On the real tree that false count is
    hidden today only because capability_pack.py declares FAIL in a tuple
    assignment the pass cannot read (the invariant below); this source
    declares it the readable way, which is that tree the day the blind spot
    is repaired."""
    src = """
        FAIL = 1

        def run(pack):
            try:
                gate(pack)
            except rp.NotQualified as why:
                print(f"GATE FAIL  {why}")
                return FAIL
            return 0
    """
    assert "NotQualified" not in census_mod.REFUSAL_CLASSES
    assert _handled(src) == []
    assert _labelled(src) == []
    monkeypatch.setattr(census_mod, "REFUSAL_CLASSES",
                        census_mod.REFUSAL_CLASSES | {"NotQualified"})
    assert _handled(src) == [(1, "run")]
    assert _labelled(src) == []


def test_subclass_pass_ignores_scope_toward_reporting():
    """Rule 8: the pass has no scope walk, on purpose.  A def that rebinds an
    aliased family name shadows it THERE only, so the module-level class is
    still of the family -- and is reported.  Both binding orders are
    asserted, because a last-binding-wins map loses that class in one of
    them whichever way it walks: family-first loses under source order,
    family-last under reverse source order.  WRONG BEFORE IT WAS RIGHT: the
    control held family-first alone, which the pass's reverse-source walk
    answered correctly by traversal luck, and a last-binding-wins mutant
    passed it.  The price of the bias is the last source: the class inside
    the def is NOT of the family (its R is x.Other) and is reported anyway.
    A false report is a visible name to exclude with a reason; the opposite
    bias would be the silence this pass exists to prevent."""
    family_first = """
        from refusal import Refused as R

        def f():
            from x import Other as R

        class Sub(R):
            pass
    """
    assert _unlisted(family_first) == [("x.py", "Sub")]
    family_last = """
        def g():
            from x import Other as R

        from refusal import Refused as R

        class Sub(R):
            pass
    """
    assert _unlisted(family_last) == [("x.py", "Sub")]
    shadowed = """
        from refusal import Refused as R

        def g():
            from x import Other as R

            class Sub(R):
                pass
    """
    assert _unlisted(shadowed) == [("x.py", "Sub")]


def test_subclass_pass_is_blind_to_an_aliased_except_that_defines_no_class():
    """Rule 8, the input that defeats the census: `from refusal import
    Refused as R; except R:` with no class statement anywhere.  The handler
    pass reads the names in the clause and `R` is not one it knows; the
    subclass pass has no class to read.  No scanned file has this shape
    (test_no_scanned_file_catches_a_family_class_through_an_alias below
    reds when one does).  If the handler pass ever resolves the alias, this
    pin is the test that says so -- retire it and the blind spot it pins in
    the module docstring together."""
    src = """
        from refusal import Refused as R

        def run():
            try:
                risky()
            except R:
                return 4
            return 0
    """
    trees = {"x.py": ast.parse(textwrap.dedent(src))}
    assert census_mod.unlisted_refusal_subclasses(["x.py"], trees) == []
    assert census_mod.handler_census(["x.py"], HANDLER_CONTRACT, trees) == {}


def test_subclass_pass_is_blind_to_a_class_built_without_a_class_statement():
    """Rule 8: `Sub = type("Sub", (Refused,), {})` leaves nothing for the
    pass to read, and neither does a base that is a call or a subscript."""
    dynamic = """
        class Refused(refusal.Refused, Exception):
            pass

        Sub = type("Sub", (Refused,), {})
    """
    assert _unlisted(dynamic) == []
    unreadable_base = """
        class Refused(refusal.Refused, Exception):
            pass

        class ViaCall(base_factory()):
            pass

        class ViaSubscript(Family[Refused]):
            pass
    """
    assert _unlisted(unreadable_base) == []


def test_subclass_pass_alone_equals_shared_and_skips_the_same_files(tmp_path, monkeypatch):
    """Called without trees the pass parses for itself, and reaches the same
    answer as on the shared trees; and it scans what the other passes scan --
    a test_ file and tools/exit_contract.py are not read (module docstring)."""
    src = """
        class Refused(refusal.Refused, Exception):
            pass

        class Sub(Refused):
            pass
    """
    (tmp_path / "a.py").write_text(textwrap.dedent(src))
    (tmp_path / "test_skip.py").write_text(textwrap.dedent(src))
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools" / "exit_contract.py").write_text(textwrap.dedent(src))
    monkeypatch.setattr(census_mod, "ROOT", tmp_path)
    files = ["a.py", "test_skip.py", "tools/exit_contract.py"]
    assert census_mod.unlisted_refusal_subclasses(files, census_mod.parse_sources(files)) \
        == [("a.py", "Sub")]
    assert census_mod.unlisted_refusal_subclasses(files) == [("a.py", "Sub")]


def test_subclass_pass_sees_another_modules_subclass_once_that_class_is_listed(monkeypatch):
    """Rule 8.  The pass resolves within one file, so `from b import B;
    class Sub(B)` is seen exactly when `B` itself is in REFUSAL_CLASSES --
    which, for a family subclass, this pass has already forced: b.py's
    `class B(Refused)` was reported until it was listed.  What stays
    invisible is a base that is another module's ALIAS of the family (b.py:
    `B = refusal.Refused`), which gives no pass a class statement to force
    into the set."""
    src = """
        from b import B

        class Sub(B):
            pass
    """
    assert _unlisted(src) == []
    monkeypatch.setattr(census_mod, "REFUSAL_CLASSES", census_mod.REFUSAL_CLASSES | {"B"})
    assert _unlisted(src) == [("x.py", "Sub")]


def test_subclass_pass_shares_the_parsed_trees_and_never_reparses(monkeypatch):
    """The pass reads the trees census() already parsed: zero ast.parse
    calls of its own (parsing is the census's whole runtime, #1827)."""
    src = """
        class Refused(refusal.Refused, Exception):
            pass

        class Sub(Refused):
            pass
    """
    real_parse, calls = ast.parse, []
    monkeypatch.setattr(census_mod.ast, "parse",
                        lambda text, *a, **k: calls.append(text) or real_parse(text, *a, **k))
    tree = real_parse(textwrap.dedent(src))
    assert census_mod.unlisted_refusal_subclasses(["x.py"], {"x.py": tree}) == [("x.py", "Sub")]
    assert calls == []


def test_subclass_pass_skips_leaves_and_finds_a_class_buried_under_every_nesting():
    """The pass makes one walk per file and skips the leaf node types
    (`_LEAF_TYPES`, #1827).  The input that would defeat the skip: an aliased
    import and a class statement under every statement and expression
    nesting there is.  The walk must find both, i.e. agree with an unpruned
    ast.walk reference."""
    tree = ast.parse(textwrap.dedent('''
        def outer():
            if True:
                try:
                    pass
                except ImportError:
                    pass
                else:
                    from refusal import Refused as R
            def inner():
                with open("x") as f:
                    for _ in range(1):
                        class Sub(R):
                            pass
            return inner
    '''))
    imported, classes = census_mod._imports_and_classes(tree)
    assert imported == {"R": {"Refused"}}
    ref = [n for n in ast.walk(tree) if isinstance(n, ast.ClassDef) and n.bases]
    assert [c.name for c in classes] == ["Sub"] == [c.name for c in ref]
    assert census_mod.unlisted_refusal_subclasses(["x.py"], {"x.py": tree}) == [("x.py", "Sub")]


# ---- the repository tree: the under-count #2162 repairs, reinstated.

def test_control_removing_refusal_from_the_set_reinstates_the_undercount(scanned_tree,
                                                                        monkeypatch):
    """Rule 5: the tree before #2162, fed back in -- `"Refusal"` out of the
    set.  Exactly nine handlers vanish, five under exit 2 and four under
    exit 3, and nothing appears.  The exit-3 four are the pnr/shuttle/
    handlers the module docstring cites for `return REFUSED` resolution.
    Eight until 2026-12-19 (#2375): a second `except (Refusal, ...)` handler
    in tools/xdist_run_table.py's main arrived with the merged backlog."""
    files, trees, contract, full = scanned_tree
    monkeypatch.setattr(census_mod, "REFUSAL_CLASSES", census_mod.REFUSAL_CLASSES - {"Refusal"})
    without = census_mod.handler_census(files, contract, trees)
    full_sites = {(c, site) for c, sites in full.items() for site in sites}
    old_sites = {(c, site) for c, sites in without.items() for site in sites}
    assert not old_sites - full_sites, "taking a name out can only take sites out"
    gone = collections.Counter(c for c, _ in full_sites - old_sites)
    assert gone == {2: 5, 3: 4}, gone


def test_invariant_removing_tolerance_uncited_from_the_set_loses_no_handler_yet(
        scanned_tree, monkeypatch):
    """NOT a start-red control: an invariant, true before #2162 and after.
    `ToleranceUncited` is raised twice and caught nowhere, so with the name
    out of the set the handler census does not change -- the issue's
    "nothing is under-counted today", and the reason only the subclass pass
    can carry this name.  When this reds, the first `except
    ToleranceUncited:` handler exists: this control has become an
    under-count control like the one above, and its docstring should say
    so."""
    files, trees, contract, full = scanned_tree
    monkeypatch.setattr(census_mod, "REFUSAL_CLASSES",
                        census_mod.REFUSAL_CLASSES - {"ToleranceUncited"})
    assert census_mod.handler_census(files, contract, trees) == full


@pytest.mark.parametrize("name", sorted(DECISIONS))
def test_control_removing_either_new_name_reinstates_an_unlisted_subclass(scanned_tree,
                                                                         monkeypatch, name):
    """The pass on the repository tree with one decision undone.  For
    `Refusal` and `SourceUnavailable`, every module that defines the class
    is reported -- the list is derived from the trees, not pinned, so a new
    definition needs no edit here.  Every other decision is about one class
    in one file, and exactly that pair is reported: nothing else moves."""
    files, trees, _, _ = scanned_tree
    _revert(monkeypatch, name)
    unlisted = census_mod.unlisted_refusal_subclasses(files, trees)
    defining = sorted(f for f, tree in census_mod._scanned_trees(files, trees)
                      if any(isinstance(n, ast.ClassDef) and n.name == name and n.bases
                             for n in ast.walk(tree)))
    assert sorted(f for f, _ in unlisted) == defining
    assert {cls for _, cls in unlisted} == {name}
    only_in = (DECISIONS[name][1][0] if DECISIONS[name][0] == EXCLUDED
               else ONLY_IN.get(name))
    if only_in is not None:
        assert unlisted == [(only_in, name)]


@pytest.mark.parametrize("name", sorted(DECISIONS))
def test_control_removing_either_new_name_turns_check_red_on_the_tree(name, monkeypatch):
    """The acceptance criterion: --check on the repository tree with one
    decision undone.  The completeness line is the ONLY red one -- every
    handler the #2162 names carry sits inside the declared set, and an
    excluded class has none the pass counts, so no other pin notices the
    loss, which is why the pass needed its own.  The red block names only
    the undone class."""
    _revert(monkeypatch, name)
    ok, lines = census_mod.check()
    assert not ok, "\n".join(lines)
    red = [ln for ln in lines if ln.lstrip().startswith("RED")]
    assert len(red) == 1 and "REFUSAL_CLASSES" in red[0], "\n".join(lines)
    named = [ln.strip().split("  --")[0] for ln in lines
             if "its handlers are not counted above" in ln]
    assert named and all(n.endswith(f": {name}") for n in named), "\n".join(lines)
    if DECISIONS[name][0] == EXCLUDED:
        assert named == [f"{DECISIONS[name][1][0]}: {name}"]


def test_invariant_on_the_tree_listing_not_qualified_moves_no_handler_site(scanned_tree,
                                                                          monkeypatch):
    """NOT a start-red control: an invariant, true today, that explains the
    #2362 dry run -- listing `NotQualified` left exit 2 at 157 sites.
    tools/capability_pack.py, the only file that catches it, declares
    `OK, FAIL, REFUSED = 0, 1, 2` as one tuple assignment, which
    _module_int_assigns does not read, and imports nothing from
    exit_contract; so every `return` in it is unresolvable and the file has
    no handler site at all, whichever way the class is decided.  When this
    reds the blind spot is repaired: the two `return FAIL` verdicts become
    exit-1 sites, and only the exclusion keeps --check green -- the control
    above is that tree in miniature."""
    files, trees, contract, full = scanned_tree
    assert census_mod._module_int_assigns(trees["tools/capability_pack.py"]) == {}
    monkeypatch.setattr(census_mod, "REFUSAL_CLASSES",
                        census_mod.REFUSAL_CLASSES | {"NotQualified"})
    assert census_mod.handler_census(files, contract, trees) == full


def test_the_tree_fact_the_not_qualified_exclusion_rests_on(scanned_tree):
    """Rule 8.  `NotQualified` is excluded because every handler of it books
    a VERDICT: the clause is in tools/capability_pack.py, and what it
    returns is FAIL.  Reds when a handler appears elsewhere or returns
    something else -- a handler returning REFUSED would book a measured
    verdict as no evidence, and either is the moment to revisit the
    exclusion.  Keyed on (file, function, returned name), never a line
    (#868)."""
    sites = []
    files, trees, _, _ = scanned_tree
    for f, tree in census_mod._scanned_trees(files, trees):
        for func, node in census_mod._handlers_in_scope(tree):
            if "NotQualified" in census_mod._handled_classes(node):
                sites.append((f, func, [ast.unparse(r.value) for r in ast.walk(node)
                                        if isinstance(r, ast.Return)]))
    assert sites == [("tools/capability_pack.py", "cmd_gate", ["FAIL"]),
                     ("tools/capability_pack.py", "cmd_run", ["FAIL"])], sites


def test_the_tree_fact_the_traced_exclusion_rests_on(scanned_tree):
    """Rule 8.  `Traced` is excluded because no handler names it: it is
    patched over measure_mono_m5a_reference.Refused to record raise sites,
    and that module's `except Refused:` clauses -- which the handler pass
    counts -- are what catch it.  Reds when an `except Traced` appears: the
    class then has handlers of its own and the exclusion is hiding them."""
    files, trees, _, _ = scanned_tree
    caught = [(f, func) for f, tree in census_mod._scanned_trees(files, trees)
              for func, node in census_mod._handlers_in_scope(tree)
              if "Traced" in census_mod._handled_classes(node)]
    assert caught == [], caught


def test_no_scanned_file_catches_a_family_class_through_an_alias(scanned_tree):
    """The blind spot pinned above is harmless only while no scanned file has
    its shape: an `except` clause naming an alias -- a local name the set
    does not hold, bound by an import or a module-level assignment to a class
    it does.  None did when #2162 landed.  If this reds, the handler pass is
    not counting that handler: catch the class under its own name, or
    resolve the alias there and retire the pin above with it."""
    files, trees, _, _ = scanned_tree
    caught = []
    for f, tree in census_mod._scanned_trees(files, trees):
        imported = census_mod._imports_and_classes(tree)[0]
        assigned = census_mod._assigned_exprs(tree)
        for func, node in census_mod._handlers_in_scope(tree):
            for name in census_mod._handled_classes(node):
                if name in census_mod.REFUSAL_CLASSES:
                    continue
                binds = census_mod._denoted_names(ast.Name(id=name, ctx=ast.Load()),
                                                  imported, assigned)
                if binds & census_mod.REFUSAL_CLASSES:
                    caught.append((f, func, name))
    assert caught == [], caught


# ---- check(): the pass's verdict, and the refusal that keeps it from
# answering without one.

def test_check_goes_red_when_the_census_reports_an_unlisted_subclass(monkeypatch):
    res = _result([2, 3, 126])
    res["unlisted_subclasses"] = [("tools/x.py", "Sub"), ("model/y.py", "Refusal")]
    monkeypatch.setattr(census_mod, "census", lambda: res)
    ok, lines = census_mod.check()
    assert not ok
    assert any(ln.lstrip().startswith("RED") and "REFUSAL_CLASSES" in ln for ln in lines)
    assert any("tools/x.py: Sub" in ln for ln in lines), "\n".join(lines)
    assert any("model/y.py: Refusal" in ln for ln in lines), "\n".join(lines)


def test_check_refuses_rather_than_pass_a_census_that_skipped_the_pass(monkeypatch):
    """Rule 8 on the wiring: a census result with no `unlisted_subclasses`
    key must not read as "none".  Defaulting the key to [] is the input that
    satisfies the check while the pass is switched off -- a refactor that
    drops the key would pass in silence.  REFUSED is the answer."""
    res = _result([2, 3, 126])
    del res["unlisted_subclasses"]
    monkeypatch.setattr(census_mod, "census", lambda: res)
    with pytest.raises(census_mod.Refused):
        census_mod.check()


def test_the_green_line_states_that_the_pass_ran(monkeypatch):
    monkeypatch.setattr(census_mod, "census", lambda: _result([2, 3, 126]))
    ok, lines = census_mod.check()
    assert ok, "\n".join(lines)
    assert any(ln.lstrip().startswith("ok") and "REFUSAL_CLASSES" in ln for ln in lines)


def test_render_names_unlisted_subclasses_and_says_so_when_there_are_none():
    res = _result([2, 3, 126])
    assert "none -- every refusal subclass" in census_mod.render(res)
    res["unlisted_subclasses"] = [("tools/x.py", "Sub")]
    out = census_mod.render(res)
    assert "tools/x.py: Sub" in out
    assert "none -- every refusal subclass" not in out
