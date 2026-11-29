"""Tests for tools/vacuous_guard_audit.py (#620).

The tool is an instrument, so it carries its own ground truth
(docs/verification-rules.md rule 8): a verdict function with an emptied
population that the audit MUST flag, its guarded twin that it MUST NOT, and a
mutant of each registered fixed function with its population assertion deleted
that `--check` MUST turn red -- on the population check specifically, i.e. with
exactly the one GAP line naming that function, not an import or parse error.
"""
from __future__ import annotations

import ast
import pathlib
import shutil
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import vacuous_guard_audit as vga  # noqa: E402


# ---------------------------------------------------------------------------
# the audit: the defeating input
# ---------------------------------------------------------------------------
VACUOUS = '''
def check_children(rec):
    for c in rec["children"]:
        if c["verdict"] != "PASS":
            raise Refused("child failed")
    return True

def check_all(rows):
    ok = all(r["ok"] for r in rows)
    if not ok:
        raise Refused("a row failed")
    return ok

def check_none_bad(rows):
    if any(r["bad"] for r in rows):
        raise Refused("bad")
    if not any(r["bad"] for r in rows):
        return True
'''

GUARDED = '''
def check_children(rec):
    if not rec["children"]:
        raise Refused("no children answered")
    for c in rec["children"]:
        if c["verdict"] != "PASS":
            raise Refused("child failed")
    return True

def check_all(rows):
    if len(rows) == 0:
        raise Refused("no rows")
    return all(r["ok"] for r in rows)
'''


def _hits(src):
    return vga.audit_source(src, "probe.py")


def test_an_emptied_population_is_flagged_for_each_construct():
    hits = _hits(VACUOUS)
    kinds = {(h.func, h.kind) for h in hits}
    assert ("check_children", "for-loop refuses") in kinds
    assert ("check_all", "all()") in kinds
    assert all(not h.mark for h in hits if h.func in ("check_children", "check_all"))


def test_the_same_functions_with_a_population_assertion_are_not_flagged():
    assert _hits(GUARDED) == []


def test_an_assertion_about_a_different_thing_does_not_excuse_the_loop():
    """#582's shape: the function checks `pub["configuration"]` and then loops
    over `pub["published_sha256"]`. Naming `pub` is not asserting the set."""
    src = (
        "def image_identity(pub):\n"
        "    if pub['configuration'] != CONFIG:\n"
        "        raise Refused('config')\n"
        "    for name, digest in pub['published_sha256'].items():\n"
        "        if sha(name) != digest:\n"
        "            raise Refused('hash')\n"
    )
    hits = _hits(src)
    assert [(h.func, h.text) for h in hits] == [
        ("image_identity", "over pub['published_sha256']")]


def test_a_population_assertion_after_the_loop_does_not_count():
    src = (
        "def check_x(items):\n"
        "    for i in items:\n"
        "        if i < 0:\n"
        "            raise Refused('neg')\n"
        "    if not items:\n"
        "        raise Refused('empty')\n"
    )
    assert len(_hits(src)) == 1


def test_constant_and_integer_populations_are_advisory_not_dropped():
    src = (
        "def check_k(x):\n"
        "    for k in ('a', 'b'):\n"
        "        if k not in x:\n"
        "            raise Refused(k)\n"
        "    for n in range(3):\n"
        "        if x[n] < 0:\n"
        "            raise Refused(n)\n"
        "    for k in KEYS:\n"
        "        if k not in x:\n"
        "            raise Refused(k)\n"
    )
    assert sorted(h.mark for h in _hits(src)) == ["const?", "const?", "int?"]


def test_a_sum_of_module_constants_is_marked_const_like_either_alone():
    """`DEFECTS + BLIND_BY_CONSTRUCTION` is one constant population, not an
    input-sized one: the advisory mark must survive the `+` (#1957 triage)."""
    src = (
        "def check_k(x):\n"
        "    for k in KEYS + MORE_KEYS:\n"
        "        if k not in x:\n"
        "            raise Refused(k)\n"
        "    for k in KEYS + x['more']:\n"
        "        if k not in x:\n"
        "            raise Refused(k)\n"
    )
    assert sorted(h.mark for h in _hits(src)) == ["", "const?"]


def test_a_loop_that_cannot_refuse_is_not_a_verdict_hole():
    src = (
        "def check_sum(xs):\n"
        "    t = 0\n"
        "    for x in xs:\n"
        "        t += x\n"
        "    if t < 0:\n"
        "        raise Refused('neg')\n"
    )
    assert _hits(src) == []


def test_helpers_that_are_not_verdict_shaped_are_skipped():
    src = "def render(xs):\n    for x in xs:\n        yield x\n"
    assert _hits(src) == []


# ---------------------------------------------------------------------------
# the audit: a verdict computed from counters a loop only increments (#1957)
# ---------------------------------------------------------------------------
# `tools/f1_level_capture.py::verify` on 85e2e835, reduced to its shape. The
# loop's body never refuses: it counts. With `"clips": {}` it printed
# `0 verified, 0 failed` and returned OK, and the audit never listed it.
COUNTING = '''
def verify():
    try:
        m = load_manifest()
    except Refused as e:
        print(f"REFUSED  {e}")
        return REFUSED
    bad = 0
    for key, meta in sorted(m["clips"].items()):
        try:
            load_capture(key, m)
            print(f"ok       {key}")
        except Refused as e:
            bad += 1
            print(f"FAIL     {e}")
    print(f"{len(m['clips']) - bad} verified, {bad} failed")
    return FAIL if bad else OK
'''

COUNTING_GUARDED = COUNTING.replace(
    "    bad = 0\n",
    '    if not m["clips"]:\n        raise Refused("no clips")\n    bad = 0\n')


def test_a_counter_loop_that_feeds_a_later_verdict_is_flagged():
    hits = _hits(COUNTING)
    assert [(h.func, h.kind, h.text, h.mark) for h in hits] == [
        ("verify", "for-loop counts", "over m['clips']", "")]


def test_a_counter_loop_with_a_population_assertion_is_not_flagged():
    assert _hits(COUNTING_GUARDED) == []


def test_a_counter_over_a_constant_domain_is_advisory_like_the_other_kinds():
    src = (
        "def verify_n(x):\n"
        "    n = 0\n"
        "    for k in KEYS:\n"
        "        if k not in x:\n"
        "            n += 1\n"
        "    return FAIL if n else OK\n"
    )
    assert [(h.kind, h.mark) for h in _hits(src)] == [("for-loop counts", "const?")]


def test_the_counter_control_is_red_against_an_audit_without_the_counter_rule(monkeypatch):
    """The control above is green because of the counter rule and nothing
    else: with the rule off -- the audit as it was before #1957 -- the same
    source is not listed at all."""
    monkeypatch.setattr(vga, "_counts_read_later", lambda loop, own: False)
    assert _hits(COUNTING) == []


def test_a_loop_that_refuses_and_counts_is_one_row_not_two():
    """Both kinds ask for the same population assertion, so a loop that
    already carries a refusal is not listed twice."""
    src = (
        "def check_rows(rows):\n"
        "    soft = 0\n"
        "    for r in rows:\n"
        "        if r['x'] is None:\n"
        "            raise Refused('malformed')\n"
        "        if r['x'] < 0:\n"
        "            soft += 1\n"
        "    return FAIL if soft else OK\n"
    )
    assert [(h.kind, h.text) for h in _hits(src)] == [("for-loop refuses", "over rows")]


def test_a_counter_nobody_reads_after_the_loop_is_not_a_verdict():
    src = (
        "def verify_count(m):\n"
        "    n = 0\n"
        "    for key in m['clips']:\n"
        "        n += 1\n"
        "        print(f'{n} seen')\n"
    )
    assert _hits(src) == []


def test_a_counter_loop_inside_a_nested_function_is_the_helpers_blind_spot():
    src = (
        "def verify_all(xs):\n"
        "    def count_bad(ys):\n"
        "        n = 0\n"
        "        for y in ys:\n"
        "            n += 1\n"
        "        return n\n"
        "    return FAIL if count_bad(xs) else OK\n"
    )
    assert _hits(src) == []


def test_own_nodes_does_not_descend_into_a_nested_def_that_is_a_body_statement():
    """`_own_nodes` feeds the gate's `assertion_sites` and the audit's
    `_population_tests`: an `if` inside a nested `def` was being read as the
    OUTER function's own population test, and that def's loop as its own."""
    tree = ast.parse(
        "def check_outer(xs):\n"
        "    def helper(ys):\n"
        "        if not ys:\n"
        "            raise Refused('empty')\n"
        "        return ys\n"
        "    for x in xs:\n"
        "        pass\n"
    )
    outer = next(f for f in vga._functions(tree) if f.qual == "check_outer")
    assert [ast.unparse(t) for t in vga._population_tests(outer.node, 99)] == []
    assert not any(isinstance(n, ast.For) and ast.unparse(n.iter) == "ys"
                   for n in vga._own_nodes(outer.node))


# ---------------------------------------------------------------------------
# the advisory marks (#1998): a display is constant only if an input cannot
# empty it
# ---------------------------------------------------------------------------
def _mark(expr: str) -> str:
    return vga._domain(ast.parse(expr, mode="eval").body)


def test_an_empty_or_all_unpacked_display_is_not_a_constant_population():
    """`[*a, *b]` is `a + b` spelled as a display, and `()` is nothing: both
    are empty whenever the input is, so neither may hide under `[const?]` --
    which is what `tools/mono_m1a_score.py::load_reference` did."""
    for display in ("[]", "()", "{}", "[*a, *b]", "(*a,)", "{*a}", "{**d}"):
        assert _mark(display) == "", display


def test_a_display_with_one_literal_element_is_constant():
    for display in ("[1, *xs]", "[*xs, 'silence']", "{'k': v, **d}", "('a',)"):
        assert _mark(display) == "const?", display


def test_an_all_unpacked_display_of_marked_operands_keeps_the_operands_mark():
    """The same rule as `KEYS + MORE_KEYS` (#1957), because `[*KEYS, *MORE]`
    is that sum: one constant operand makes the whole display non-empty."""
    assert _mark("[*KEYS, *MORE]") == "const?"
    assert _mark("[*KEYS, *range(n)]") == "const?"
    assert _mark("[*range(3), *range(n)]") == "int?"
    assert _mark("{**KEYS, **x['more']}") == ""


def test_numpy_spaces_are_integer_domains_like_range():
    for call in ("np.geomspace(a, b, 90)", "np.linspace(0, 1, 90)",
                 "np.logspace(-3, 2, 90)", "geomspace(a, b, 90)"):
        assert _mark(call) == "int?", call


def test_a_combinator_takes_the_weakest_of_its_operands():
    """`product` / `zip` are empty if ANY operand is, so an integer domain in
    any of them is `int?` however constant the others are; a starred
    comprehension contributes its element, so `*[range(len(f)) for f in fam]`
    is `range(len(f))` and not an unmarkable display."""
    for expr in ("itertools.product(*[range(len(f)) for f in families])",
                 "product(KEYS, range(n))", "zip(range(3), range(n))",
                 "combinations(range(5), 2)"):
        assert _mark(expr) == "int?", expr
    assert _mark("product(KEYS, MORE)") == "const?"
    assert _mark("zip(KEYS, xs)") == ""


def test_the_real_tree_rows_the_marks_were_wrong_for():
    """The three rows #1998 named, on the tree as it stands: the two integer
    grids are advisory, the all-unpacked display is open, and the repaired
    `check_tree` is no longer listed."""
    rows = {(h.path, h.func, h.kind): h.mark for h in vga.audit_tree()}
    assert rows[("tools/mono_m1a_score.py", "load_reference", "for-loop refuses")] == ""
    assert rows[("model/audio_measure.py", "glide_law", "for-loop counts")] == "int?"
    assert rows[("tools/werner_fig9.py", "identify_marked", "for-loop counts")] == "int?"
    assert ("tools/check_attested_hashes.py", "check_tree", "for-loop counts") not in rows


def test_the_audit_runs_over_the_real_tree_and_finds_something():
    """A scan that found nothing in 100+ files would be a broken scan."""
    hits = vga.audit_tree()
    assert len(hits) > 20
    assert any(h.mark == "const?" for h in hits) and any(not h.mark for h in hits)


# ---------------------------------------------------------------------------
# the gate: green on the real tree, red on each mutant
# ---------------------------------------------------------------------------
def test_check_is_green_on_the_current_tree_as_a_subprocess():
    r = subprocess.run([sys.executable, str(ROOT / "tools" / "vacuous_guard_audit.py"),
                        "--check"], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "population assertions all present" in r.stdout


def test_the_register_names_real_functions_and_the_issues_it_claims():
    assert len(vga.BOUNDARIES) >= 3
    issues = {b[3] for b in vga.BOUNDARIES}
    assert {"#118", "#283", "#431"} <= issues
    for rel, func, needles, _issue, why in vga.BOUNDARIES:
        sites = vga.assertion_sites((ROOT / rel).read_text())
        assert func in sites, f"{rel}::{func}"
        assert any(all(n in s for n in needles) for s in sites[func]), f"{rel}::{func}"
        assert len(why.split()) >= 6


class _DeleteAssertion(ast.NodeTransformer):
    """Replace the registered population assertion in one function with `pass`."""

    def __init__(self, func, needles):
        self.func, self.needles, self.done = func, needles, 0
        self._in = False

    def visit_FunctionDef(self, node):
        was, self._in = self._in, node.name == self.func
        self.generic_visit(node)
        self._in = was
        return node

    def _match(self, text):
        return all(n in text for n in self.needles)

    def visit_If(self, node):
        if self._in and self._match(ast.unparse(node.test)):
            self.done += 1
            return ast.Pass()
        return self.generic_visit(node)

    def visit_ExceptHandler(self, node):
        if self._in:
            node.body = [ast.Pass() if isinstance(s, ast.Raise) and self._match(ast.unparse(s))
                         and not setattr(self, "done", self.done + 1) else s
                         for s in node.body]
        return self.generic_visit(node)


def _mutant_root(tmp_path, rel, func, needles):
    for r in {b[0] for b in vga.BOUNDARIES}:
        dst = tmp_path / r
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / r, dst)
    tree = ast.parse((tmp_path / rel).read_text())
    tf = _DeleteAssertion(func, needles)
    tree = tf.visit(tree)
    assert tf.done >= 1, "the mutator found nothing to delete: the control is void"
    ast.fix_missing_locations(tree)
    (tmp_path / rel).write_text(ast.unparse(tree))
    ast.parse((tmp_path / rel).read_text())          # the mutant is valid Python
    return tmp_path


def test_the_unmutated_copy_is_clean(tmp_path):
    for r in {b[0] for b in vga.BOUNDARIES}:
        (tmp_path / r).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / r, tmp_path / r)
    assert vga.boundary_gaps(tmp_path) == []


@pytest.mark.parametrize("rel,func,needles,issue,why", vga.BOUNDARIES,
                         ids=[f"{b[3]}-{b[1]}-{'+'.join(b[2])}" for b in vga.BOUNDARIES])
def test_deleting_a_registered_population_assertion_turns_check_red(
        tmp_path, rel, func, needles, issue, why):
    root = _mutant_root(tmp_path, rel, func, needles)
    gaps = vga.boundary_gaps(root)
    # exactly this entry, and for the population reason -- not a missing file
    # or a parse error, which would also be "red".
    assert len(gaps) == 1, gaps
    assert f"{rel}::{func} ({issue}) has lost its population assertion" in gaps[0]
    r = subprocess.run([sys.executable, str(ROOT / "tools" / "vacuous_guard_audit.py"),
                        "--check", "--root", str(root)], capture_output=True, text=True)
    assert r.returncode == 1
    assert "lost its population assertion" in r.stdout
    assert "Traceback" not in r.stderr


def test_an_unrelated_deletion_does_not_turn_check_red(tmp_path):
    """The converse: the gate is red because of the assertion, not because any
    edit to the file would turn it red."""
    for r in {b[0] for b in vga.BOUNDARIES}:
        (tmp_path / r).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / r, tmp_path / r)
    p = tmp_path / "tools/trial.py"
    p.write_text(p.read_text().replace("def composite(", "X = 1\n\n\ndef composite(", 1))
    assert vga.boundary_gaps(tmp_path) == []


def test_a_renamed_function_is_a_gap_not_a_silent_pass(tmp_path):
    for r in {b[0] for b in vga.BOUNDARIES}:
        (tmp_path / r).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / r, tmp_path / r)
    p = tmp_path / "tools/trial.py"
    p.write_text(p.read_text().replace("def composite(", "def composite_v2(", 1))
    gaps = vga.boundary_gaps(tmp_path)
    assert any("composite" in g and "not a function" in g for g in gaps)
