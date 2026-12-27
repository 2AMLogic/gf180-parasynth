#!/usr/bin/env python3
"""#2244 controls: a git path-list reader that split its output on whitespace
must return a spaced name whole.

Seven readers listed the tree with `str.split()`.  Without `-z` git prints a
path with a space as it is, so `tools/probes/a b.py` came back as
`tools/probes/a` and `b.py`: the file left the list and two names that are not
files took its place.  A quote, a tab or a newline in a name was C-quoted
instead (`"e\\nf.py"`, trailing quote), so a reader keeping `.endswith(".py")`
dropped that too.  Nothing tracked today has such a name (0 spaced paths among
the 804 tracked `.py` at 21fb54af), so every site was latent: a reader that is
wrong only on an input the tree never holds passes every test written against
the tree.  The same shape as #1999 and the same repair, one local edit per
site -- `-z`, a NUL split over BYTES and `os.fsdecode`:

    reader                                                spaced input
    tools/refusal_sibling_scan.py tracked_files()         tools/probes/a b.py
    tools/refusal_exit_census.py tracked_python()         tools/probes/a b.py
    tools/prose_literal_audit.py probe_files()            tools/probes/a b.py
    tools/probes/absorbing_aggregate_audit.py             tools/probes/a b.py
        tracked_python()
    tools/check_reference_freeze.py tracked_entries()     <frozen>/a b.wav
    tools/test_reference_freeze.py                        <frozen>/a b.wav
        test_the_freeze_manifest_covers_the_declared_scope
    fpga/release/r2_candidate.py _frozen_paths()          rtl-sketch/a b.hex

Each control builds a throwaway repository whose names ARE the inputs, so the
readers meet them from git itself rather than from a mock of it, and asserts
the reader returns every name once, whole, compared AS BYTES against what the
filesystem holds -- which is asserted before any reader runs, because a
filesystem that cannot hold a name would make its control vacuous, not green.
The scope test is driven as it ships: its own function, with its ROOT and
MANIFEST pointed at the throwaway tree.

Two further names keep the repair honest (rule 8, the input that defeats the
fix that looks sufficient): `a\\rb.py` and `a\\xffb.py` defeat `-z` +
`text=True` + `split("\\0")`, because universal newlines rewrite CR to LF and
the strict UTF-8 decode raises.  Only bytes + `-z` + a NUL split +
`os.fsdecode` passes.  `test_the_fixture_defeats_a_text_mode_nul_split` is the
controls' own control: it keeps those two inputs in the fixture, so trimming
them until a regression to `text=True` goes green turns this file red instead.

WRONG-THEN-RIGHT (2026-11-29, against 21fb54af, git 2.43.0): 7 of 7 RED on
the unfixed readers, 8 of 8 green after the seven edits.  The own control
passes both times, as it must: it measures git and the fixture, not a reader.
A tree of eight `.py` files, and what each unfixed reader returned:

  rss.tracked_files(), aaa.tracked_python()   10 names, one of them real.
      `tools/probes/a b.py` came back as `tools/probes/a` + `b.py` and
      `tools/probes/sub dir/inner.py` as `tools/probes/sub` +
      `dir/inner.py`; the quote/tab/newline/CR/0xff names came back as
      git's C-quoted strings, paths nothing on disk holds
  rec.tracked_python(), pla.probe_files()     3 names -- `b.py`,
      `dir/inner.py`, `plain.py`.  The `.py` filter dropped every left
      fragment and every quoted name; one real file had become one phantom,
      so neither MIN floor moved
  cf.tracked_entries()                        the left fragment hashed
      twice, the right one hashed too (a file OUTSIDE the frozen
      directory), the spaced file never; nothing raised
  test_the_freeze_manifest_covers_the_declared_scope()
                                             AssertionError naming
      `.../mono-m1a-miniv3/a`, a file that does not exist, as "frozen
      scope but not covered"
  r2._frozen_paths()                          roms == ['b.hex',
      'rtl-sketch/plain.hex']

Wrong before it was right, inside this file: the own control's expected
count was copied from #2246's fixture (two CR names) into this one (one
CR name), and the freeze control's expected list held `b.wav`, which the
fixed reader correctly leaves out because that file sits outside the frozen
directory.  Both were the controls' expectations, not the readers, and both
went red on the fixed code and were re-derived before anything above was
written down.

Named apart from `tools/test_git_path_lists.py`, the controls for the
`splitlines()` readers (#2246): the two files must not collide in a merge.
"""
from __future__ import annotations

import codecs
import hashlib
import json
import locale
import os
import pathlib
import subprocess
import sys

import pytest

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
for _p in (HERE, HERE / "probes", ROOT / "fpga" / "release"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))
import refusal_sibling_scan as rss                       # noqa: E402
import refusal_exit_census as rec                        # noqa: E402
import prose_literal_audit as pla                        # noqa: E402
import absorbing_aggregate_audit as aaa                  # noqa: E402
import check_reference_freeze as cf                      # noqa: E402
import reference_suites as rs                            # noqa: E402
import test_reference_freeze as trf                      # noqa: E402
import r2_candidate as r2                                # noqa: E402

PY = b"x = 1\n"
SPACED_PY = b"tools/probes/a b.py"
SPACED_DIR_PY = b"tools/probes/sub dir/inner.py"
#: Names git C-quotes without `-z`; a space survives even a line reader.
QUOTE_LIKE_PY = [b"tools/probes/plain.py", SPACED_PY, SPACED_DIR_PY,
                 b'tools/probes/c"d.py', b"tools/probes/e\nf.py", b"tools/probes/g\th.py"]
#: Names that defeat `-z` + `text=True` + `split("\\0")`: CR is rewritten to
#: LF by universal newlines, and the strict UTF-8 decode raises on `\\xff`.
TEXT_MODE_DEFEATS_PY = [b"tools/probes/a\rb.py", b"tools/probes/a\xffb.py"]
ODD_PY = QUOTE_LIKE_PY + TEXT_MODE_DEFEATS_PY

FROZEN_DIR = os.fsencode(rs.SUITE_RECORDS[rs.SUITE_V3_FROZEN][0])


def _git(repo: pathlib.Path, *a: str) -> bytes:
    return subprocess.run(["git", "-C", str(repo), *a], capture_output=True, check=True).stdout


def _write(repo: pathlib.Path, rel: bytes, data: bytes) -> None:
    path = os.path.join(os.fsencode(repo), rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


def _on_disk(repo: pathlib.Path) -> set[bytes]:
    """Every file under `repo` but `.git`, as bytes, read from the filesystem
    rather than from git: the ground truth every reader must return."""
    found: set[bytes] = set()
    root = os.fsencode(repo)
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d != b".git"]
        found |= {os.path.relpath(os.path.join(dirpath, n), root) for n in filenames}
    return found


def _repo(path: pathlib.Path, files: dict[bytes, bytes]) -> str:
    """A throwaway repository at `path` holding exactly `files` (name ->
    content), every one tracked and committed, so the readers meet these names
    from git itself.  Returns the commit's rev."""
    path.mkdir(parents=True)
    _git(path, "init", "-q", "-b", "main")
    for k, v in (("user.email", "control@example.com"), ("user.name", "control"),
                 ("commit.gpgsign", "false")):
        _git(path, "config", k, v)
    for rel, data in files.items():
        _write(path, rel, data)
    _git(path, "add", "-f", "-A")
    _git(path, "commit", "-q", "-m", "odd names")
    assert _on_disk(path) == set(files), "the filesystem did not hold the odd names"
    return _git(path, "rev-parse", "HEAD").decode().strip()


def _odd_repo(path: pathlib.Path) -> pathlib.Path:
    _repo(path, {n: PY for n in ODD_PY})
    return path


def _frozen_repo(path: pathlib.Path, frozen: dict[bytes, bytes],
                 extra: dict[bytes, bytes] | None = None) -> pathlib.Path:
    """A throwaway tree laid out like the freeze's scope: `frozen` are files
    inside the first frozen record directory, plus the two documents and the
    corpus manifest key that `tracked_entries` reads unconditionally."""
    files = {FROZEN_DIR + b"/" + n: d for n, d in frozen.items()}
    files.update(extra or {})
    files.update({os.fsencode(d): b"# document\n" for d in cf.FREEZE_DOCS})
    files[os.fsencode(cf.CORPUS_MANIFEST)] = json.dumps(
        {"plugin_reference_suites": {"suites": {
            rs.SUITE_V3_FROZEN: {"state": "frozen"}}}}).encode()
    _repo(path, files)
    return path


# ------------------------------------------------------ the four .py listers

def test_refusal_sibling_scan_tracked_files_lists_each_py_once_whole(tmp_path, monkeypatch):
    """THE control (#2244). `git ls-files` prints `a b.py` as it is and
    `str.split()` tore it into `tools/probes/a` and `b.py`; both then went to
    `build_index` as paths, the right one a name nothing on disk holds."""
    repo = _odd_repo(tmp_path / "odd")
    monkeypatch.setattr(rss, "ROOT", repo)
    got = sorted(os.fsencode(p.relative_to(repo)) for p in rss.tracked_files())
    assert got == sorted(ODD_PY), got


def test_refusal_exit_census_tracked_python_lists_each_py_once_whole(tmp_path, monkeypatch):
    """The census's `MIN_PY_FILES` floor did not notice: one real file became
    one phantom `b.py`, counted, unread and skipped by `parse_sources`."""
    repo = _odd_repo(tmp_path / "odd")
    monkeypatch.setattr(rec, "ROOT", repo)
    monkeypatch.setattr(rec, "MIN_PY_FILES", 1)
    got = sorted(os.fsencode(f) for f in rec.tracked_python())
    assert got == sorted(ODD_PY), got


def test_prose_literal_audit_probe_files_lists_each_py_once_whole(tmp_path, monkeypatch):
    repo = _odd_repo(tmp_path / "odd")
    monkeypatch.setattr(pla, "ROOT", repo)
    monkeypatch.setattr(pla, "MIN_PROBE_FILES", 1)
    got = sorted(os.fsencode(f) for f in pla.probe_files())
    assert got == sorted(ODD_PY), got


def test_absorbing_aggregate_audit_tracked_python_lists_each_py_once_whole(tmp_path):
    """`scan_tree` skips a file it cannot read, so each fragment left the scan
    silently and the spaced file was never scanned."""
    repo = _odd_repo(tmp_path / "odd")
    files, how = aaa.tracked_python(repo)
    assert how == "git ls-files"
    got = sorted(os.fsencode(f) for f in files)
    assert got == sorted(ODD_PY), got


# -------------------------------------------------------- the freeze, both sides

def test_check_reference_freeze_tracked_entries_hashes_a_spaced_name_once_whole(tmp_path):
    """The input that satisfies `--generate` while violating its intent: a
    spaced name whose two fragments are THEMSELVES tracked files.  The
    unfixed reader hashed the left fragment twice, hashed the right one --
    a file at the repository root, outside the frozen directory -- and never
    the spaced file, and nothing raised: a freeze record that silently did
    not cover a file in its own scope.  Without the fragments it crashed on
    the first one (FileNotFoundError) instead, which is loud; this shape is
    the one that is not."""
    spaced = FROZEN_DIR + b"/a b.wav"
    repo = _frozen_repo(
        tmp_path / "frozen",
        {b"a b.wav": b"the spaced record\n", b"a": b"the left fragment\n"},
        {b"b.wav": b"the right fragment\n"})
    got = cf.tracked_entries(repo)
    subjects = sorted(os.fsencode(s) for k, _d, s in got if k == "file")
    assert subjects == sorted([spaced, FROZEN_DIR + b"/a",
                               *(os.fsencode(d) for d in cf.FREEZE_DOCS)]), subjects
    digest = {s: d for k, d, s in got if k == "file"}
    assert digest[os.fsdecode(spaced)] == hashlib.sha256(b"the spaced record\n").hexdigest()
    assert digest[os.fsdecode(FROZEN_DIR + b"/a")] == hashlib.sha256(
        b"the left fragment\n").hexdigest()
    assert [k for k, _d, _s in got].count("canon") == len(cf.FREEZE_CANON_KEYS)


def test_the_freeze_scope_test_passes_a_spaced_frozen_file_its_manifest_covers(
        tmp_path, monkeypatch):
    """The scope test as it ships, on a tree holding a spaced frozen file and
    a manifest that covers it.  Unfixed, it tore the name and asserted the two
    fragments were subjects -- a red that named `b.wav`, a file that does not
    exist, as 'frozen scope but not covered'."""
    repo = _frozen_repo(tmp_path / "frozen", {b"a b.wav": b"record\n", b"plain.wav": b"p\n"})
    manifest = tmp_path / "freeze.sha256"
    subjects = [FROZEN_DIR + b"/a b.wav", FROZEN_DIR + b"/plain.wav",
                *(os.fsencode(d) for d in cf.FREEZE_DOCS)]
    lines = [f"file  {'0' * 64}  {os.fsdecode(s)}" for s in subjects]
    lines.append(f"canon  {'0' * 64}  {cf.FREEZE_CANON_KEYS[0]}")
    manifest.write_text("\n".join(lines) + "\n")
    monkeypatch.setattr(trf, "ROOT", repo)
    monkeypatch.setattr(trf, "MANIFEST", manifest)
    trf.test_the_freeze_manifest_covers_the_declared_scope()


# ----------------------------------------------------------------- the R2 freeze

def test_r2_candidate_frozen_paths_lists_a_spaced_rom_once_whole(tmp_path, monkeypatch):
    """`ls-tree --name-only <rev> rtl-sketch/` torn `rtl-sketch/a b.hex` into
    `rtl-sketch/a` (not a `.hex`, dropped) and `b.hex` (kept): a ROM path at
    the repository root that `rtl()` would then refuse to read, naming a file
    that does not exist, while the real ROM sat outside the set."""
    rev = _repo(tmp_path / "r2", {
        b"rtl-sketch/verify_synth_top.py": b'SRCS = ["a.v"]\n',
        b"rtl-sketch/a.v": b"module a; endmodule\n",
        b"rtl-sketch/uart_bridge.v": b"module uart_bridge; endmodule\n",
        b"fpga/rtl/arty_a7_top.v": b"module top; endmodule\n",
        b"rtl-sketch/a b.hex": b"00\n",
        b"rtl-sketch/plain.hex": b"00\n",
    })
    monkeypatch.setattr(r2, "ROOT", tmp_path / "r2")
    monkeypatch.setattr(r2, "_frozen_at", lambda: rev)
    _srcs, roms = r2._frozen_paths()
    assert sorted(os.fsencode(r) for r in roms) == [b"rtl-sketch/a b.hex",
                                                    b"rtl-sketch/plain.hex"], roms


# ------------------------------------------------------- the controls' own control

def test_the_fixture_defeats_a_text_mode_nul_split(tmp_path):
    """`-z` + `text=True` + `split("\\0")` passes a quote/newline fixture, so
    without this test the CR and non-UTF-8 inputs above could be trimmed
    until a regression to `text=True` read green.  CR: rewritten to LF, so
    `a\\rb.py` comes back as `a\\nb.py`, a name the tree also holds.
    Non-UTF-8: the decode raises."""
    cr_only = tmp_path / "cr"
    names = QUOTE_LIKE_PY + TEXT_MODE_DEFEATS_PY[:1]
    _repo(cr_only, {n: PY for n in names})
    assert b"tools/probes/a\nb.py" not in names
    seen = [os.fsencode(p) for p in subprocess.run(
        ["git", "-C", str(cr_only), "ls-files", "-z"],
        capture_output=True, text=True, check=True).stdout.split("\0") if p]
    assert b"tools/probes/a\rb.py" not in seen, seen
    assert seen.count(b"tools/probes/a\nb.py") == 1, seen
    if codecs.lookup(locale.getpreferredencoding(False)).name != "utf-8":
        pytest.skip("the text pipe is not UTF-8 here, so the \\xff input does not raise")
    with pytest.raises(UnicodeDecodeError):
        subprocess.run(["git", "-C", str(_odd_repo(tmp_path / "odd")), "ls-files", "-z"],
                       capture_output=True, text=True, check=True)
