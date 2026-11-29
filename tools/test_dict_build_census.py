"""tools/dict_build_census.py -- the census as an instrument, and the gate.

The census is #2243's AST pass committed as a tool (#2332): every
`ast.DictComp` keyed by a subscript, an attribute or a `.get(...)`, in
non-test `.py` under the eight roots. This file shows the instrument finds
what it claims and refuses what it must, each on a tree built here rather
than on the repository's, so the control's input is the one thing that varies:

  * the filter: each key kind is found or skipped as the docstring says;
  * UNDISPOSED: a site with no disposition fails --check;
  * COUNT: a second build of the same (path, key) does not inherit the first
    one's disposition -- the count is part of the entry;
  * STALE: a disposition whose site is gone fails --check, so a guarded build
    (no longer a comprehension) cannot leave its entry behind;
  * the loop form is not a comprehension and is not in the census: the stated
    boundary, pinned so it is not mistaken for a gap.

The last test is the gate itself, on the real tree: `make verify` runs it.
"""
from __future__ import annotations

import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import dict_build_census as dbc  # noqa: E402

# one file per key kind, under a census root; the name is the kind
KINDS = {
    "subscript": "t = [{'id': 1}]\nb = {r['id']: r for r in t}\n",
    "attribute": "b = {p.name: p for p in ps}\n",
    "get": "b = {c.get('id'): c for c in cs}\n",
    "call": "b = {key(c): c for c in cs}\n",          # a bare call: NOT a subscript
    "name": "b = {k: v for k, v in d.items()}\n",
    "joinedstr": "b = {f'{a}-{b}': v for a, b in ps}\n",
    "tuple": "c = {(a, b): v for a, b in ps}\n",        # only a Tuple key: a multi-key build
}


def _tree(tmp_path, files: dict[str, str]) -> pathlib.Path:
    for rel, text in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    return tmp_path


def _sites(root):
    return {k: v for k, v in dbc.census(root)[0].items()}


def test_the_census_finds_a_subscript_an_attribute_and_a_get_and_nothing_else(tmp_path):
    root = _tree(tmp_path, {f"tools/{k}.py": v for k, v in KINDS.items()})
    got = _sites(root)
    assert sorted(k[1] for k in got) == ["c.get('id')", "p.name", "r['id']"], got
    assert got[("tools/subscript.py", "r['id']")] == [2]      # the line of the comprehension


def test_a_test_file_is_not_censused_even_under_a_root(tmp_path):
    root = _tree(tmp_path, {"tools/test_x.py": KINDS["subscript"],
                            "tools/tests/deep/x.py": KINDS["subscript"],
                            "model/x.py": KINDS["subscript"]})
    assert [k[0] for k in _sites(root)] == ["model/x.py"]


def test_a_file_outside_the_eight_roots_is_not_censused(tmp_path):
    root = _tree(tmp_path, {"elsewhere/x.py": KINDS["subscript"]})
    assert _sites(root) == {}


def test_the_wide_pass_reports_every_other_key_kind_so_the_boundary_is_a_number(tmp_path):
    root = _tree(tmp_path, {f"tools/{k}.py": v for k, v in KINDS.items()})
    _, kinds = dbc.census(root)
    assert kinds == {"subscript": 1, "attribute": 1, "get": 1, "call": 1, "name": 1,
                     "joinedstr": 1, "tuple": 1}
    wide = dbc.census(root, wide=True)[0]
    assert ("tools/call.py", "key(c)") in wide and ("tools/name.py", "k") in wide
    assert not any(k[0] == "tools/tuple.py" for k in wide), "a Tuple key is a multi-key build"


def test_a_subscript_of_a_call_is_in_the_census_like_any_subscript(tmp_path):
    """`k.split()[0]` (reference_movement, summarize, report_halfslot) and
    `f.__name__[5:]` (tom_distortion) are subscripts of a call: the census
    reads them, as it did on the tree (#2332's sites 6-9). A wrong first
    fixture here filed `k.split()[0]` as a bare call and went red."""
    root = _tree(tmp_path, {"tools/x.py": "b = {k.split()[0]: v for k, v in d.items()}\n"})
    assert [k for k in _sites(root)] == [("tools/x.py", "k.split()[0]")]


def test_a_file_that_does_not_parse_refuses_rather_than_being_skipped(tmp_path, capsys):
    root = _tree(tmp_path, {"tools/x.py": "def f(:\n"})
    with pytest.raises(SystemExit) as exc:
        dbc.census(root)
    # exit 2 is the declared REFUSED status; 1 would read as a measured FAIL
    assert exc.value.code == 2
    assert "REFUSED:" in capsys.readouterr().err


# ---- the gate -----------------------------------------------------------------
ONE = {"tools/x.py": KINDS["subscript"]}
TWICE = {"tools/x.py": "t = []\nb = {r['id']: r for r in t}\nc = {r['id']: r for r in t}\n"}
KEY = ("tools/x.py", "r['id']")


def test_check_is_quiet_when_the_site_has_its_disposition(tmp_path):
    assert dbc.check(_tree(tmp_path, ONE), {KEY: ("annotated", 1, "why")}) == []


def test_check_names_a_site_nobody_disposed_of(tmp_path):
    """The gate's purpose: a new keyed build lands, nobody decides about it,
    and the tree says so instead of carrying it."""
    [line] = dbc.check(_tree(tmp_path, ONE), {})
    assert line.startswith("UNDISPOSED tools/x.py:2 {r['id']: ...} x1")


def test_check_names_a_second_build_that_would_inherit_the_first_disposition(tmp_path):
    """The input that would defeat a (path, key) table: a second
    `{r['id']: ...}` in the same file, silently covered by the first one's
    entry. The count is part of the entry, so it is COUNT, not quiet."""
    [line] = dbc.check(_tree(tmp_path, TWICE), {KEY: ("annotated", 1, "why")})
    assert line.startswith("COUNT tools/x.py:2 {r['id']: ...} occurs 2x; DISPOSITIONS says 1")


def test_check_names_a_disposition_whose_site_is_gone(tmp_path):
    """What a guard does to the census: the comprehension becomes a loop and
    leaves it, so its entry is STALE until removed -- the table cannot carry
    a decision about a build that no longer exists."""
    [line] = dbc.check(_tree(tmp_path, {"tools/y.py": "x = 1\n"}), {KEY: ("guarded", 1, "why")})
    assert line.startswith("STALE tools/x.py {r['id']: ...} is in DISPOSITIONS as guarded")


def test_the_loop_form_is_not_in_the_census_and_that_is_the_stated_boundary(tmp_path):
    root = _tree(tmp_path, {"tools/x.py": "b = {}\nfor r in t:\n    b[r['id']] = r\n"})
    assert _sites(root) == {}, "the loop form is #2237's stated exclusion, not a census miss"


def test_repeated_names_each_repeated_key_with_its_count():
    """The instrument the producers' pins read through."""
    assert dbc.repeated([]) == [] and dbc.repeated(["a"]) == []
    assert dbc.repeated(["a", "b", "a", "a"]) == [("a", 3)]
    assert dbc.repeated([36, 43, 36]) == [(36, 2)]
    assert dbc.repeated([1, 1.0, True]) == [(1, 3)]        # one dict key, as the build sees it


def test_every_disposition_in_the_table_names_a_known_disposition():
    for (path, key), (what, n, why) in dbc.DISPOSITIONS.items():
        assert what in ("guarded", "annotated", "owned", "unique"), (path, key, what)
        assert isinstance(n, int) and n >= 1 and why.startswith("#"), (path, key)


def test_the_gate_on_this_tree():
    """`make verify` carries this: every census site is disposed of."""
    assert dbc.check() == []
