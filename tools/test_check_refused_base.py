"""tools/check_refused_base.py: the guard bites on a non-conforming
definition, passes a sibling-chained conforming one, ignores alias and
from-import reuse, exempts a bare @dataclass record but not a bare exception
class keyed on its name, REFUSES (exit 3) on a parse failure, and ENFORCES:
a non-conforming definition exits 1 (#815)."""
from __future__ import annotations

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import check_refused_base as cb                # noqa: E402


def _write(tmp_path, name, src):
    p = tmp_path / name
    p.write_text(src)
    return p


def test_a_nonconforming_definition_is_reported(tmp_path):
    p = _write(tmp_path, "fix_bare.py",
               "class Refused(RuntimeError):\n    pass\n")
    bad, total, exempt = cb.nonconforming([p], cb.repo_root())
    assert len(bad) == 1 and total == 1 and exempt == []
    key, line, name, bases = bad[0]
    assert name == "Refused" and bases == "RuntimeError" and line == 1
    assert "fix_bare.py" in key


def test_a_sibling_chained_conforming_definition_is_not_reported(tmp_path):
    root = _write(tmp_path, "fix_root.py",
                  "import refusal\n\n\nclass Refused(refusal.Refused):\n    pass\n")
    child = _write(tmp_path, "fix_child.py",
                   "import fix_root\n\n\nclass Refused(fix_root.Refused):\n    pass\n")
    grand = _write(tmp_path, "fix_grand.py",
                   "from fix_child import Refused as base\n\n\nclass Refused(base):\n"
                   "    pass\n")
    bad, total, exempt = cb.nonconforming([root, child, grand], cb.repo_root())
    assert bad == [], bad
    assert total == 3 and exempt == []


def test_alias_and_from_import_reuse_is_never_flagged(tmp_path):
    base = _write(tmp_path, "fix_base.py",
                  "import refusal\n\n\nclass Refused(refusal.Refused):\n    pass\n")
    aliaser = _write(tmp_path, "fix_alias.py",
                     "import fix_base\n\nRefused = fix_base.Refused\n")
    reimporter = _write(tmp_path, "fix_reimport.py",
                        "from fix_base import Refused\n")
    bad, total, exempt = cb.nonconforming([base, aliaser, reimporter], cb.repo_root())
    assert bad == []
    assert total == 1                          # only fix_base defines a class
    assert exempt == []


def test_a_chained_definition_still_bites_when_the_root_does_not_conform(tmp_path):
    root = _write(tmp_path, "fix_low.py",
                  "class Refused(Exception):\n    pass\n")
    child = _write(tmp_path, "fix_high.py",
                   "import fix_low\n\n\nclass Refused(fix_low.Refused):\n    pass\n")
    bad, _, _ = cb.nonconforming([root, child], cb.repo_root())
    assert len(bad) == 2                       # both the root and the chain


def test_a_parse_failure_refuses_exit_3(tmp_path, capsys):
    p = _write(tmp_path, "broken.py", "class Refused(RuntimeError\n")
    assert cb.main(["--paths", str(p)]) == 3
    assert "broken.py" in capsys.readouterr().err


def test_a_direct_base_on_the_canonical_module_conforms(tmp_path):
    p = _write(tmp_path, "fix_direct.py",
               "import refusal\n\n\nclass Refused(refusal.Refused):\n"
               "    pass\n\n\nclass Refusal(refusal.Refused):\n    pass\n")
    bad, total, exempt = cb.nonconforming([p], cb.repo_root())
    assert bad == [] and total == 2 and exempt == []


def test_the_canonical_base_itself_is_not_reported():
    bad, total, exempt = cb.nonconforming([cb.repo_root() / "tools/refusal.py"],
                                          cb.repo_root())
    # the file's one definition is the exempt base itself: nothing is reportable
    assert bad == [] and total == 0 and exempt == []


# ---- enforcing mode (#815) ---------------------------------------------------

def test_enforcing_mode_exits_1_on_a_nonconforming_definition(tmp_path, capsys):
    p1 = _write(tmp_path, "fix_one.py",
                "class Refused(RuntimeError):\n    pass\n")
    p2 = _write(tmp_path, "fix_two.py",
                "class Refused(ValueError):\n    pass\n")
    assert cb.main(["--paths", str(p1), str(p2)]) == 1
    out = capsys.readouterr().out
    assert "NON-CONFORMING" in out
    assert "fix_one.py:Refused(RuntimeError)" in out
    assert "fix_two.py:Refused(ValueError)" in out
    assert "2 of 2 definition(s) do not resolve" in out


def test_enforcing_mode_exits_0_when_everything_conforms(tmp_path, capsys):
    p = _write(tmp_path, "fix_ok.py",
               "import refusal\n\n\nclass Refused(refusal.Refused, RuntimeError):\n"
               "    pass\n")
    assert cb.main(["--paths", str(p)]) == 0
    assert "0 of 1 definition(s) do not resolve" in capsys.readouterr().out


# ---- the dataclass-record carve-out (#815; fpga/midi_session.py Refusal) ------

def test_a_bare_dataclass_record_is_exempt(tmp_path):
    p = _write(tmp_path, "fix_record.py",
               "from dataclasses import dataclass\n\n\n@dataclass\n"
               "class Refusal:\n    t: float\n    raw: bytes\n")
    bad, total, exempt = cb.nonconforming([p], cb.repo_root())
    assert bad == [] and total == 1 and len(exempt) == 1
    assert "fix_record.py:Refusal()" in exempt[0]


def test_the_exemption_is_keyed_on_dataclass_not_on_the_name(tmp_path):
    # rule 8: the defeating input for a name-keyed carve-out is an exception
    # class that merely calls itself Refusal. A bare, non-dataclass class is
    # NOT exempt: it is a plain object subclass, and if it were ever raised
    # the raise itself would TypeError -- the guard still flags it.
    p = _write(tmp_path, "fix_named.py", "class Refusal:\n    pass\n")
    bad, total, exempt = cb.nonconforming([p], cb.repo_root())
    assert len(bad) == 1 and exempt == [] and total == 1


def test_a_dataclass_with_bases_is_still_checked(tmp_path):
    # the carve-out is no-bases + dataclass: a decorated class that DOES have
    # a base is an exception hierarchy member and must conform like any other
    p = _write(tmp_path, "fix_dc_base.py",
               "from dataclasses import dataclass\n\n\n@dataclass\n"
               "class Refusal(RuntimeError):\n    code: int\n")
    bad, total, exempt = cb.nonconforming([p], cb.repo_root())
    assert len(bad) == 1 and exempt == [] and total == 1


def test_the_qualified_dataclasses_dataclass_decorator_is_recognised(tmp_path):
    p = _write(tmp_path, "fix_qualified.py",
               "import dataclasses\n\n\n@dataclasses.dataclass\n"
               "class Refused:\n    t: float\n")
    bad, total, exempt = cb.nonconforming([p], cb.repo_root())
    assert bad == [] and total == 1 and len(exempt) == 1


def test_the_midi_session_record_is_exempt_in_the_real_tree():
    bad, total, exempt = cb.nonconforming(
        [cb.repo_root() / "fpga/midi_session.py"], cb.repo_root())
    assert bad == [] and total == 1
    assert exempt == ["fpga/midi_session.py:Refusal()"]


def test_the_committed_tree_is_clean():
    # the #815 acceptance gate, re-run on every pytest pass: after the re-base
    # the whole tracked tree resolves to refusal.Refused (one exempt dataclass
    # record), so enforcing mode exits 0 -- an unsatisfiable gate is worse
    # than no gate.
    assert cb.main([]) == 0


# ---- the base-keyed term (#2311) ----------------------------------------------
# Red first on origin/main @ edb777a5: the term listed Infeasible, Rejected,
# CalibrationError, Unverified and RegistryError -- five refusals, each a bare
# `ValueError` under a name the family term does not read -- and exited 1.
# Each was then re-based on refusal.Refused; the tree is clean again. These
# controls plant the shapes so the term cannot be satisfied by a rename.

def test_an_unclassified_value_error_refusal_under_any_name_is_listed(tmp_path, capsys):
    # the rename defeat: the family term reads the NAME, this one reads the base
    for name in ("Rejected", "Bad", "RegistryError"):
        p = _write(tmp_path, f"fix_{name}.py", f"class {name}(ValueError):\n    pass\n")
        bad, total, exempt = cb.nonconforming([p], cb.repo_root())
        assert bad == [] and total == 0                   # invisible to the family term
        ix = cb.build_index([p], cb.repo_root())
        rows, allowed, stale = cb.unclassified(ix)
        # a fixture outside the tree is keyed by its absolute path, as given
        assert [(r[0].rsplit("/", 1)[-1], r[2], r[3]) for r in rows] == [
            (f"fix_{name}.py:{name}", name, "ValueError")], rows
        assert allowed == [] and stale == []
        (tmp_path / f"fix_{name}.py").unlink()


def test_a_value_error_refusal_on_the_base_is_not_listed(tmp_path):
    p = _write(tmp_path, "fix_on_base.py",
               "import refusal\n\n\nclass Rejected(refusal.Refused, ValueError):\n    pass\n")
    ix = cb.build_index([p], cb.repo_root())
    assert cb.unclassified(ix) == ([], [], [])


def test_a_subclass_of_an_unclassified_value_error_class_is_listed_with_it(tmp_path):
    # resolution is transitive through repo classes, as the family term's is
    p = _write(tmp_path, "fix_chain.py",
               "class Rejected(ValueError):\n    pass\n\n\n"
               "class Deeper(Rejected):\n    pass\n")
    ix = cb.build_index([p], cb.repo_root())
    rows, _, _ = cb.unclassified(ix)
    assert [r[0].rsplit("/", 1)[-1] for r in rows] == ["fix_chain.py:Rejected", "fix_chain.py:Deeper"], rows


def test_a_nested_value_error_class_is_listed(tmp_path):
    # rule 8: defining the class inside a def must not be the way around the term
    p = _write(tmp_path, "fix_nested.py",
               "def main():\n    class Bad(ValueError):\n        pass\n\n    raise Bad('x')\n")
    ix = cb.build_index([p], cb.repo_root())
    rows, _, _ = cb.unclassified(ix)
    assert [(r[0].rsplit("/", 1)[-1], r[1]) for r in rows] == [("fix_nested.py:Bad", 2)], rows


def test_a_non_refusal_value_error_class_in_the_allow_list_is_not_listed(tmp_path, capsys, monkeypatch):
    # the edge case the issue's test plan names: a ValueError subclass that is
    # NOT a refusal, pinned with a reason, is classified and passes
    p = _write(tmp_path, "fix_plain.py", "class NotARefusal(ValueError):\n    pass\n")
    key = cb.class_key(str(p), "NotARefusal", cb.repo_root())
    monkeypatch.setattr(cb, "NON_REFUSAL_ALLOWLIST", {key: "a parse error of a config file, "
                                                          "rendered FAIL by its CLI"})
    assert cb.main(["--paths", str(p)]) == 0
    out = capsys.readouterr().out
    assert f"allow-listed (not a refusal): {key} -- a parse error" in out
    assert "0 unclassified class(es) (1 allow-listed as non-refusals, 0 deferred, 0 stale" in out


def test_a_stale_allow_list_entry_is_reported_and_fails(tmp_path, capsys, monkeypatch):
    # the class was re-based; its entry is a hole the next class of that name
    # could fall into, so the entry itself goes red
    p = _write(tmp_path, "fix_rebased.py",
               "import refusal\n\n\nclass Rejected(refusal.Refused, ValueError):\n    pass\n")
    key = cb.class_key(str(p), "Rejected", cb.repo_root())
    monkeypatch.setattr(cb, "NON_REFUSAL_ALLOWLIST", {key: "was judged a non-refusal once"})
    assert cb.main(["--paths", str(p)]) == 1
    out = capsys.readouterr().out
    assert f"STALE ALLOW-LIST ENTRY: {key} -- no unclassified class matches it; remove it" in out
    assert "UNCLASSIFIED" not in out


def test_an_allow_list_entry_without_a_reason_is_reported_and_fails(tmp_path, capsys, monkeypatch):
    p = _write(tmp_path, "fix_noreason.py", "class NotARefusal(ValueError):\n    pass\n")
    key = cb.class_key(str(p), "NotARefusal", cb.repo_root())
    monkeypatch.setattr(cb, "NON_REFUSAL_ALLOWLIST", {key: "   "})
    assert cb.main(["--paths", str(p)]) == 1
    assert f"STALE ALLOW-LIST ENTRY: {key} -- no reason given; remove it" in capsys.readouterr().out


def test_an_allow_list_key_that_names_nothing_leaves_the_class_listed(tmp_path, capsys, monkeypatch):
    # a typo in the key exempts nothing: the class is still UNCLASSIFIED and
    # the typo is STALE, both red. #2337: a --paths run judges an entry whose
    # FILE it indexed, so the typo is in the class name; a typo'd PATH is
    # judged on the full tree (every entry is), never on a fixture run.
    p = _write(tmp_path, "fix_typo.py", "class NotARefusal(ValueError):\n    pass\n")
    monkeypatch.setattr(cb, "DEFERRED_REBASE", {})
    monkeypatch.setattr(cb, "NON_REFUSAL_ALLOWLIST",
                        {cb.class_key(str(p), "NotARefusa", cb.repo_root()): "typo"})
    assert cb.main(["--paths", str(p)]) == 1
    out = capsys.readouterr().out
    assert "UNCLASSIFIED: " + cb.class_key(str(p), "NotARefusal", cb.repo_root()) + \
        " <- [ValueError]" in out
    assert "STALE ALLOW-LIST ENTRY: " + cb.class_key(str(p), "NotARefusa", cb.repo_root()) in out


def test_the_family_term_alone_owns_a_nonconforming_refused_value_error(tmp_path, capsys):
    # `class Refused(ValueError)` is the family term's NON-CONFORMING row; the
    # base-keyed term does not print it a second time
    p = _write(tmp_path, "fix_family.py", "class Refused(ValueError):\n    pass\n")
    assert cb.main(["--paths", str(p)]) == 1
    out = capsys.readouterr().out
    assert "NON-CONFORMING: " + str(p) + ":Refused(ValueError)" in out
    assert "UNCLASSIFIED" not in out


def test_a_family_class_through_a_rebased_value_error_refusal_conforms(tmp_path):
    # a base now resolves through ANY repo class: `class Refused(Rejected)`
    # after the re-base is a chain to the base, not a false NON-CONFORMING
    p = _write(tmp_path, "fix_through.py",
               "import refusal\n\n\n"
               "class Rejected(refusal.Refused, ValueError):\n    pass\n\n\n"
               "class Refused(Rejected):\n    pass\n")
    bad, total, exempt = cb.nonconforming([p], cb.repo_root())
    assert bad == [] and total == 1 and exempt == []


def test_every_value_error_refusal_on_the_tree_is_both_at_runtime():
    # the static term's verdict on the five re-based classes, held to the
    # interpreter: each imports ALONE from its own directory (so the module
    # itself made tools/ importable) and is on both bases
    import importlib
    import refusal
    root = cb.repo_root()
    for d in ("tools", "model", "fpga", "fpga/release"):
        sys.path.insert(0, str(root / d))
    for mod, cls, args in (("qualified_domain", "Rejected", ("WAVES", "probe")),
                           ("ext_io_timing", "Infeasible", ("probe",)),
                           ("voice_fx", "CalibrationError", ("probe",)),
                           ("external_claim", "Unverified", ("probe",)),
                           ("trial", "RegistryError", ("probe",))):
        C = getattr(importlib.import_module(mod), cls)
        assert issubclass(C, refusal.Refused) and issubclass(C, ValueError), (mod, cls, C.__mro__)
        try:
            raise C(*args)
        except refusal.Refused as exc:
            assert isinstance(exc, ValueError)


# ---- the name / docstring / census-listed term (#2337) ------------------------
# Red first on the #2339 branch @ 9e653a14: the base-keyed term above nets
# ValueError only, so ten refusals on Exception / RuntimeError / AssertionError
# -- MidiPortRefused, UnwrapRefused, KitRefused, ScanRefused, RigRefusal, two
# ControlRefused, InventoryRefused, PreconditionRefused, ProseNeedsRefused --
# were on no census and on no `except refusal.Refused` boundary. The family
# term reads a definition only when it is CALLED `Refused`/`Refusal`; these
# controls plant the shapes so the wider term cannot be satisfied by a rename,
# a quiet docstring, a record, or a test file.

def test_an_exception_class_named_refused_under_any_base_is_listed(tmp_path):
    # the injected bug: a fresh refusal on a base no term netted before #2337
    for base in ("Exception", "RuntimeError", "AssertionError", "LookupError"):
        p = _write(tmp_path, "fix_foo.py", f"class FooRefused({base}):\n    pass\n")
        bad, total, _ = cb.nonconforming([p], cb.repo_root())
        assert bad == [] and total == 0                   # invisible to the family term
        ix = cb.build_index([p], cb.repo_root())
        rows, allowed, stale = cb.unclassified(ix)
        assert [(r[2], r[3], r[4]) for r in rows] == [("FooRefused", base, ["name"])], rows
        assert allowed == [] and stale == []
        p.unlink()


def test_a_refusal_named_refusal_nested_in_a_def_is_listed(tmp_path):
    # rule 8: defining it inside a function must not be the way around the term
    p = _write(tmp_path, "fix_nested_name.py",
               "def main():\n    class QuietRefusal(RuntimeError):\n        pass\n    return QuietRefusal\n")
    ix = cb.build_index([p], cb.repo_root())
    rows, _, _ = cb.unclassified(ix)
    assert [(r[0].rsplit("/", 1)[-1], r[1], r[4]) for r in rows] == [("fix_nested_name.py:QuietRefusal", 2, ["name"])]


def test_an_innocently_named_refusal_is_listed_by_its_docstring(tmp_path):
    # rule 8's defeating input for a NAME-only key: `Halt` says of itself that
    # it refuses. The docstring key reads that, on any exception base.
    for base in ("RuntimeError", "Exception", "AssertionError"):
        p = _write(tmp_path, "fix_halt.py",
                   f'class Halt({base}):\n    """Refuses to continue once the rig is unqualified."""\n')
        ix = cb.build_index([p], cb.repo_root())
        rows, _, _ = cb.unclassified(ix)
        assert [(r[2], r[3], r[4]) for r in rows] == [("Halt", base, ["docstring"])], rows
        p.unlink()


def test_the_docstring_key_reads_the_label_in_any_case(tmp_path):
    # the repository's refusal label is REFUSED; prose also says "a refusal",
    # "refuses", "REFUSED, not a default". All three are read.
    for doc in ("REFUSED, not a default: the record is absent.",
                "A refusal, not a failure.",
                "The premise of the batch is false. Not a per-case refusal."):
        p = _write(tmp_path, "fix_label.py", f"class Odd(Exception):\n    \"\"\"{doc}\"\"\"\n")
        rows, _, _ = cb.unclassified(cb.build_index([p], cb.repo_root()))
        assert [(r[2], r[4]) for r in rows] == [("Odd", ["docstring"])], (doc, rows)
        p.unlink()


def test_an_innocently_named_silent_refusal_is_not_listed_and_that_is_the_stated_residual(tmp_path):
    # what no source-keyed guard can see: neither the name nor the docstring
    # says refusal. Stated in the module docstring (rule 8) and pinned here,
    # so the residual is a fact and not a hope.
    for src in ("class Halt(RuntimeError):\n    pass\n",
                "class Halt(RuntimeError):\n    \"\"\"The rig must not be used.\"\"\"\n",
                "class Prefused(RuntimeError):\n    \"\"\"prefused, not a word the key reads\"\"\"\n"):
        p = _write(tmp_path, "fix_quiet.py", src)
        assert cb.unclassified(cb.build_index([p], cb.repo_root())) == ([], [], []), src
        p.unlink()


def test_the_docstring_key_reads_only_exception_classes(tmp_path):
    # prose about refusal is everywhere in records and rigs (eight non-exception
    # classes in the tree say "refuse" in their docstring); a class that cannot
    # be raised cannot be a refusal. The name key has no such precondition --
    # the family term flags a bare `class Refused:` too.
    p = _write(tmp_path, "fix_record.py",
               "from typing import NamedTuple\n\n\n"
               "class Side(NamedTuple):\n    \"\"\"What it is called in a refusal.\"\"\"\n    name: str\n\n\n"
               "class Rig:\n    \"\"\"Every stage must REFUSE or score it worse.\"\"\"\n\n"
               "    def run(self):\n        return 0\n\n\n"
               "class Plain:\n    \"\"\"Refuses.\"\"\"\n")
    ix = cb.build_index([p], cb.repo_root())
    assert cb.unclassified(ix) == ([], [], [])


def test_a_class_through_a_non_exception_repo_base_is_not_listed_by_its_docstring(tmp_path):
    # is-exception is resolved THROUGH repo classes, like every other key:
    # `Rig` has no bases, so `Stage(Rig)` cannot be raised either
    p = _write(tmp_path, "fix_rig.py",
               "class Rig:\n    pass\n\n\nclass Stage(Rig):\n    \"\"\"Refuses.\"\"\"\n")
    assert cb.unclassified(cb.build_index([p], cb.repo_root())) == ([], [], [])


def test_a_test_harness_refusal_is_outside_the_term(tmp_path):
    # test harnesses name refusal-shaped stubs on purpose (HarnessRefused,
    # _NotAKitRefusal, a scorer's `_Refused`); refusal_exit_census excludes
    # test_*.py the same way. The base key is unchanged: it reads tests.
    p = _write(tmp_path, "test_fix.py",
               "class HarnessRefused(Exception):\n    pass\n\n\n"
               "class _NotAKitRefusal(RuntimeError):\n    pass\n\n\n"
               "class SaysRefuses(RuntimeError):\n    \"\"\"Refuses.\"\"\"\n")
    assert cb.unclassified(cb.build_index([p], cb.repo_root())) == ([], [], [])


def test_a_class_the_census_lists_by_hand_is_listed(tmp_path, monkeypatch):
    # the third key: REFUSAL_CLASSES is READ, so a name added there by hand is
    # a refusal to the census and never again nothing to the guard
    p = _write(tmp_path, "fix_hand.py", "class SomethingOdd(Exception):\n    pass\n")
    monkeypatch.setattr(cb.census, "REFUSAL_CLASSES", frozenset({"SomethingOdd"}))
    rows, _, _ = cb.unclassified(cb.build_index([p], cb.repo_root()))
    assert [(r[2], r[4]) for r in rows] == [("SomethingOdd", ["census"])], rows


def test_the_census_key_reads_the_committed_census_not_a_copy(tmp_path):
    # the key is the census's own set, imported: the two cannot drift apart
    import refusal_exit_census
    assert cb.census is refusal_exit_census
    assert "Refused" in cb.census.REFUSAL_CLASSES


def test_a_refusal_named_or_documented_on_the_base_is_not_listed(tmp_path):
    p = _write(tmp_path, "fix_on_base.py",
               "import refusal\n\n\n"
               "class FooRefused(refusal.Refused, Exception):\n    pass\n\n\n"
               "class Halt(refusal.Refused, RuntimeError):\n    \"\"\"Refuses.\"\"\"\n\n\n"
               "class Deeper(Halt):\n    pass\n")
    assert cb.unclassified(cb.build_index([p], cb.repo_root())) == ([], [], [])


def test_a_pinned_non_refusal_passes_and_prints_its_reason(tmp_path, capsys, monkeypatch):
    # StaleBase's shape: in the census set by hand, says "not a per-case
    # refusal" -- listed, then classified as not a refusal with a reason
    p = _write(tmp_path, "fix_stale.py",
               "class StaleBase(Exception):\n    \"\"\"The premise of the whole batch is false. Not a per-case refusal.\"\"\"\n")
    key = cb.class_key(str(p), "StaleBase", cb.repo_root())
    monkeypatch.setattr(cb, "NON_REFUSAL_ALLOWLIST", {key: "a batch-level abort, never a per-case outcome"})
    monkeypatch.setattr(cb, "DEFERRED_REBASE", {})
    assert cb.main(["--paths", str(p)]) == 0
    out = capsys.readouterr().out
    assert f"allow-listed (not a refusal): {key} -- a batch-level abort" in out
    assert "UNCLASSIFIED" not in out
    assert "0 unclassified class(es)" in out and "1 allow-listed as non-refusals" in out


def test_a_deferred_refusal_passes_cites_its_issue_and_prints_as_a_refusal(tmp_path, capsys, monkeypatch):
    # RenderRefusal's shape: a refusal by name whose re-base belongs to a
    # family with its own census (#1751 class). It is NOT pinned as a
    # non-refusal -- the line says it IS one, and names the issue it waits on
    p = _write(tmp_path, "fix_render.py", "class RenderRefusal(Exception):\n    pass\n")
    key = cb.class_key(str(p), "RenderRefusal", cb.repo_root())
    monkeypatch.setattr(cb, "NON_REFUSAL_ALLOWLIST", {})
    monkeypatch.setattr(cb, "DEFERRED_REBASE", {key: "IS a refusal; re-based with its family -- tracked in #9999"})
    assert cb.main(["--paths", str(p)]) == 0
    out = capsys.readouterr().out
    assert f"deferred (a refusal; re-base tracked in #9999): {key} -- IS a refusal" in out
    assert "not a refusal" not in out
    assert "0 unclassified class(es)" in out and "1 deferred" in out


def test_a_deferred_entry_without_an_issue_reference_is_reported_and_fails(tmp_path, capsys, monkeypatch):
    # a deferral that names no issue is a refusal quietly left off the base;
    # a bare `#N` somewhere in the prose is not the phrase that names it
    p = _write(tmp_path, "fix_render.py", "class RenderRefusal(Exception):\n    pass\n")
    key = cb.class_key(str(p), "RenderRefusal", cb.repo_root())
    monkeypatch.setattr(cb, "NON_REFUSAL_ALLOWLIST", {})
    monkeypatch.setattr(cb, "DEFERRED_REBASE", {key: "IS a refusal; relates to #9999, done eventually"})
    assert cb.main(["--paths", str(p)]) == 1
    out = capsys.readouterr().out
    assert f"STALE DEFERRED ENTRY: {key} -- cites no issue (#N); name the issue the re-base waits on; cite the issue" in out
    assert "deferred (a refusal" not in out


def test_a_deferred_entry_without_a_reason_is_reported_and_fails(tmp_path, capsys, monkeypatch):
    p = _write(tmp_path, "fix_render.py", "class RenderRefusal(Exception):\n    pass\n")
    key = cb.class_key(str(p), "RenderRefusal", cb.repo_root())
    monkeypatch.setattr(cb, "NON_REFUSAL_ALLOWLIST", {})
    monkeypatch.setattr(cb, "DEFERRED_REBASE", {key: "   "})
    assert cb.main(["--paths", str(p)]) == 1
    assert f"STALE DEFERRED ENTRY: {key} -- no reason given; remove it" in capsys.readouterr().out


def test_a_stale_deferred_entry_is_reported_and_fails(tmp_path, capsys, monkeypatch):
    # the family was re-based; the deferral is a hole and goes red until removed
    p = _write(tmp_path, "fix_rebased.py",
               "import refusal\n\n\nclass RenderRefusal(refusal.Refused, Exception):\n    pass\n")
    key = cb.class_key(str(p), "RenderRefusal", cb.repo_root())
    monkeypatch.setattr(cb, "NON_REFUSAL_ALLOWLIST", {})
    monkeypatch.setattr(cb, "DEFERRED_REBASE", {key: "IS a refusal; tracked in #9999"})
    assert cb.main(["--paths", str(p)]) == 1
    out = capsys.readouterr().out
    assert f"STALE DEFERRED ENTRY: {key} -- no unclassified class matches it; remove it" in out
    assert "UNCLASSIFIED" not in out
    assert "deferred (a refusal" not in out                 # a stale entry is not also a live deferral


def test_a_list_entry_naming_a_file_a_paths_run_did_not_index_is_not_judged(tmp_path, capsys, monkeypatch):
    # staleness is judged against the files this run indexed. The committed
    # lists name tree files; a --paths run on a fixture says nothing about
    # them (the full-tree run judges every entry -- test_the_committed_tree_is_clean)
    p = _write(tmp_path, "fix_ok.py", "class Plain:\n    pass\n")
    monkeypatch.setattr(cb, "NON_REFUSAL_ALLOWLIST", {"tools/not_indexed.py:Foo": "a reason"})
    monkeypatch.setattr(cb, "DEFERRED_REBASE", {"model/not_indexed.py:Bar": "tracked in #9999"})
    assert cb.main(["--paths", str(p)]) == 0
    assert "STALE" not in capsys.readouterr().out
    # ... and an entry naming a file that WAS indexed, whose class is gone, is stale
    monkeypatch.setattr(cb, "DEFERRED_REBASE", {})
    monkeypatch.setattr(cb, "NON_REFUSAL_ALLOWLIST", {cb.class_key(str(p), "Gone", cb.repo_root()): "a reason"})
    assert cb.main(["--paths", str(p)]) == 1
    assert "STALE ALLOW-LIST ENTRY: " + cb.class_key(str(p), "Gone", cb.repo_root()) in capsys.readouterr().out


def test_a_refusal_misfiled_as_a_non_refusal_is_visible_in_the_line(tmp_path, capsys, monkeypatch):
    # the two lists answer different questions; the guard cannot tell a
    # misfiled reason, so the line says which list answered, every run
    p = _write(tmp_path, "fix_render.py", "class RenderRefusal(Exception):\n    pass\n")
    key = cb.class_key(str(p), "RenderRefusal", cb.repo_root())
    monkeypatch.setattr(cb, "DEFERRED_REBASE", {})
    monkeypatch.setattr(cb, "NON_REFUSAL_ALLOWLIST", {key: "a reason a reviewer must read"})
    assert cb.main(["--paths", str(p)]) == 0
    out = capsys.readouterr().out
    assert f"allow-listed (not a refusal): {key} -- a reason a reviewer must read" in out
    assert "deferred (a refusal" not in out


def test_every_row_says_which_key_listed_it(tmp_path, capsys):
    # a reader who wants to rename around the term must see which key to
    # rename around; the row names every key that matched
    p = _write(tmp_path, "fix_both.py",
               "class Bad(ValueError):\n    \"\"\"Refuses.\"\"\"\n")
    assert cb.main(["--paths", str(p)]) == 1
    assert "[listed by: base:ValueError, docstring]" in capsys.readouterr().out


def test_each_rebased_refusal_on_the_tree_is_on_both_bases_at_runtime():
    # the static term's verdict on the eleven re-based classes, held to the
    # interpreter in a subprocess of its own (these modules set sys.path on
    # import and several share a stem): each is on refusal.Refused AND on the
    # base it kept, a raise is caught by a handler for either, and -- for the
    # AssertionError-based one -- the MRO is the one Python accepts.
    import subprocess
    root = cb.repo_root()
    script = r'''
import builtins, importlib, sys
for d in %(dirs)r:
    sys.path.insert(0, d)
import refusal
for mod, cls, base, args in %(cases)r:
    C = getattr(importlib.import_module(mod), cls)
    B = getattr(builtins, base)
    assert issubclass(C, refusal.Refused), (mod, cls, C.__mro__)
    assert issubclass(C, B), (mod, cls, C.__mro__)
    try:
        raise C(*args)
    except B as exc:
        assert isinstance(exc, refusal.Refused)
    try:
        raise C(*args)
    except refusal.Refused as exc:
        assert isinstance(exc, B)
print("RUNTIME-OK")
'''
    # (module, class, the base it kept, constructor args): two carry a payload
    # their __init__ requires, so the raise is built the way their sites build it
    cases = [("coremidi_input", "MidiPortRefused", "Exception", ("probe",)),
             ("verify_rolling_playback", "UnwrapRefused", "RuntimeError", ("probe",)),
             ("drums_fx", "KitRefused", "RuntimeError", ("probe",)),
             ("drums_fx", "UntaggedConstant", "LookupError", ("probe",)),
             ("moog_probe", "ScanRefused", "Exception", ("probe", [])),
             ("rig_qualification", "RigRefusal", "AssertionError", ("probe",)),
             ("area_provenance", "ControlRefused", "Exception", ("probe",)),
             ("inject_manifest_defects", "ControlRefused", "Exception", ("probe",)),
             ("measure_conga_body_spread", "InventoryRefused", "Exception", (["a.wav"],)),
             ("estimator_refusal_census", "PreconditionRefused", "Exception", ("probe",)),
             ("estimator_defects", "ProseNeedsRefused", "Exception", ("probe",))]
    dirs = [str(root / d) for d in ("fpga", "model", "pnr/orfs", "tools", "tools/probes")]
    r = subprocess.run([sys.executable, "-c", script % {"cases": cases, "dirs": dirs}], cwd=root,
                       capture_output=True, text=True, timeout=600)
    assert r.returncode == 0 and "RUNTIME-OK" in r.stdout, (r.stdout, r.stderr)


def test_the_committed_deferrals_and_pins_are_the_ones_the_issue_decided():
    # the lists are small on purpose and each entry is a recorded decision:
    # a class may be added here only with a reason a reader can check
    assert sorted(cb.NON_REFUSAL_ALLOWLIST) == ["tools/run_case.py:StaleBase"]
    assert sorted(cb.DEFERRED_REBASE) == ["model/audio_measure.py:NonFiniteAudio",
                                          "model/reference_rigs.py:RenderRefusal"]
    for key, why in cb.DEFERRED_REBASE.items():
        assert "IS a refusal" in why and "tracked in #2347" in why, (key, why)
    assert "Not a per-case refusal" in cb.NON_REFUSAL_ALLOWLIST["tools/run_case.py:StaleBase"]


def test_the_two_refusals_deferred_are_the_insufficient_evidence_family():
    # the deferral is a family, not a pair: both leaves derive from
    # audio_measure.InsufficientEvidence, whose re-base is the #1751 defect
    # class with its own census, so neither leaf is re-based alone here
    import audio_measure as am
    import reference_rigs
    import refusal
    assert issubclass(am.NonFiniteAudio, am.InsufficientEvidence)
    assert issubclass(reference_rigs.RenderRefusal, am.InsufficientEvidence)
    assert not issubclass(am.InsufficientEvidence, refusal.Refused)
