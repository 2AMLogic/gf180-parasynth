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
    assert "0 unclassified ValueError-derived class(es) (1 allow-listed" in out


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
    # the typo is STALE, both red
    p = _write(tmp_path, "fix_typo.py", "class NotARefusal(ValueError):\n    pass\n")
    monkeypatch.setattr(cb, "NON_REFUSAL_ALLOWLIST", {"fix_typo.py:NotARefusa": "typo"})
    assert cb.main(["--paths", str(p)]) == 1
    out = capsys.readouterr().out
    assert "UNCLASSIFIED: " + cb.class_key(str(p), "NotARefusal", cb.repo_root()) + \
        " <- [ValueError]" in out
    assert "STALE ALLOW-LIST ENTRY: fix_typo.py:NotARefusa" in out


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
