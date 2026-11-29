#!/usr/bin/env python3
"""#2246 controls: a git path-list reader must return the exact name.

Seven readers in tools/ parsed `git ls-files`/`git ls-tree` output by line
(`splitlines()` / `split("\\n")`). Without `-z` git C-quotes every name holding
a quote, tab, CR, newline or non-ASCII byte, so the reader then parsed, stat'ed
or hashed a path that does not exist. Nothing tracked today has such a name,
so the defect was latent: a reader that is wrong only on an input the tree
never holds passes every test written against the tree.

Each control builds a throwaway repository whose names are exactly the inputs
that defeat the cheap fixes, and asserts the reader returns them as named:

    a"b.py  a\\tb.py  a\\nb.py    C-quoted by git unless `-z` is given
    a\\rb.py  a\\r\\nb.py        defeat `-z` + `text=True` + `split("\\0")`, the fix
                                 that looks sufficient (four readers in tools/
                                 already do it): universal newlines rewrite CR
                                 to LF, so two distinct names collide
    a\\xffb.py                   defeats it again: the strict UTF-8 decode raises
                                 inside `subprocess`, which an `except Exception:
                                 return ""` wrapper renders as "no untracked
                                 files" -- a dirty tree reported clean
    sub/c d.py                   a space survives even without `-z`; must still

so only bytes + `-z` + a NUL split + `os.fsdecode` passes. Names are compared
AS BYTES against what the filesystem holds, and that is asserted before any
reader runs: a filesystem that cannot hold the name would make a control
vacuous, not green.

Wrong-then-right record (2026-11-29, against 78874bcc), 7 of 7 RED twice:

  1. unfixed readers -- four tracked-list readers returned the C-quoted strings
     (`"a\\"b.py"`, `"a\\377b.py"`); `_tracked_py` DROPPED the six odd-named
     files through its `.exists()` filter; both `--others` readers counted 8
     but hashed the quoted names (7aa648bf34a7184a, not b7708099ae4bacd0).
  2. `-z` + `text=True` + `split("\\0")`, the fix that looks sufficient -- the
     five tracked-list readers raised `UnicodeDecodeError` on `\\xff` (with
     `-z` git emits the raw byte); both `--others` readers answered
     `dirty=False`, because `except Exception: return ""` swallowed the raise.

`test_the_fixture_defeats_a_text_mode_nul_split` is the controls' own control:
it keeps the CR and non-UTF-8 inputs honest, so a regression to `text=True`
turns the controls red rather than green.
"""
from __future__ import annotations

import codecs
import errno
import hashlib
import locale
import os
import pathlib
import subprocess
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

QUOTE_LIKE = [b'plain.py', b"sub/c d.py", b'a"b.py', b"a\tb.py", b"a\nb.py"]
CR_LIKE = [b"a\rb.py", b"a\r\nb.py"]
NON_UTF8 = [b"a\xffb.py"]
TRACKED = QUOTE_LIKE + CR_LIKE + NON_UTF8


def _fs_holds_non_utf8(directory: pathlib.Path) -> bool:
    """Can `directory`'s filesystem hold a non-UTF-8 filename? ZFS `utf8only=on`
    (the Loom crew hosts) and APFS (developer laptops) refuse with EILSEQ, which
    must not turn every control in this file into a setup error."""
    directory.mkdir(parents=True, exist_ok=True)
    probe = os.path.join(os.fsencode(directory), NON_UTF8[0])
    try:
        with open(probe, "wb"):
            pass
    except OSError as e:
        if e.errno in (errno.EILSEQ, errno.EINVAL):
            return False
        raise
    os.unlink(probe)
    return True


def _git(repo: pathlib.Path, *a: str) -> bytes:
    r = subprocess.run(["git", "-C", str(repo), *a], capture_output=True, check=True)
    return r.stdout


def _write(repo: pathlib.Path, rel: bytes, content: bytes) -> None:
    path = os.path.join(os.fsencode(repo), rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(content)


def _on_disk(repo: pathlib.Path) -> set[bytes]:
    """Every file under `repo` but `.git`, as bytes, read from the filesystem
    rather than from git: the ground truth every reader must return."""
    found: set[bytes] = set()
    root = os.fsencode(repo)
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d != b".git"]
        found |= {os.path.relpath(os.path.join(dirpath, n), root) for n in filenames}
    return found


def _repo(repo: pathlib.Path, tracked: list[bytes], untracked: list[bytes] = ()) -> pathlib.Path:
    repo.mkdir()
    _git(repo, "init", "-q")
    for rel in tracked:
        _write(repo, rel, b"def test_x():\n    pass\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty",
         "-m", "odd names")
    for rel in untracked:
        _write(repo, rel, b"untracked\n")
    assert _on_disk(repo) == set(tracked) | set(untracked), "filesystem mangled the odd names"
    return repo


def _assert_exact(returned: list[str], expected: list[bytes]) -> None:
    assert sorted(os.fsencode(p) for p in returned) == sorted(expected)


def _uncommitted_hash(repo: pathlib.Path, untracked: list[bytes]) -> str:
    """What `uncommitted_sha256` must be when every name is exact: each name's
    own bytes, then its content hash, over the sorted names."""
    h = hashlib.sha256()
    for rel in sorted(os.fsdecode(n) for n in untracked):
        h.update(os.fsencode(rel))
        h.update(hashlib.sha256((repo / rel).read_bytes()).digest())
    return h.hexdigest()[:16]


@pytest.fixture
def names(tmp_path):
    """Every odd name this filesystem can hold. The non-UTF-8 name is dropped
    (and `test_non_utf8_name_is_exercised` skips visibly) where it cannot."""
    if _fs_holds_non_utf8(tmp_path / "probe"):
        return TRACKED
    return QUOTE_LIKE + CR_LIKE


@pytest.fixture
def odd_repo(tmp_path, names):
    return _repo(tmp_path / "odd", names)


@pytest.fixture
def odd_untracked(tmp_path, names):
    return _repo(tmp_path / "odd", [b"committed.py"], names)


def test_non_utf8_name_is_exercised(names):
    if NON_UTF8[0] not in names:
        pytest.skip("this filesystem rejects non-UTF-8 filenames (EILSEQ): the \\xff "
                    "control is NOT exercised here; it runs on ext4/tmpfs/CI")


def test_history_tree_files_returns_exact_names(odd_repo, names, monkeypatch):
    import history
    monkeypatch.setattr(history, "ROOT", odd_repo)
    _assert_exact(history.tree_files("HEAD"), names)


def test_check_stale_base_tree_paths_returns_exact_names(odd_repo, names, monkeypatch):
    import check_stale_base
    monkeypatch.chdir(odd_repo)
    _assert_exact(list(check_stale_base.tree_paths("HEAD")), names)


def test_check_refused_base_collect_returns_exact_names(odd_repo, names):
    import check_refused_base as cb
    listed = cb._collect(odd_repo, None)
    _assert_exact([str(p.relative_to(odd_repo)) for p in listed], names)


def test_check_workflows_tracked_files_returns_exact_names(odd_repo, names):
    import check_workflows as cw
    _assert_exact(cw.tracked_files(odd_repo), names)


def test_corpus_path_single_source_tracked_py_returns_exact_names(odd_repo, names, monkeypatch):
    import test_corpus_path_single_source as tcs
    monkeypatch.setattr(tcs, "ROOT", odd_repo)
    _assert_exact(tcs._tracked_py(), names)


def test_refprofile_untracked_names_reach_the_hash_exactly(odd_untracked, names, monkeypatch):
    import refprofile as rp
    monkeypatch.setattr(rp, "ROOT", odd_untracked)
    w = rp.worktree_state()
    assert w["dirty"] is True
    assert w["untracked_files"] == len(names)
    assert w["uncommitted_sha256"] == _uncommitted_hash(odd_untracked, names)


def test_provenance_untracked_names_reach_the_hash_exactly(odd_untracked, names):
    import provenance
    w = provenance.worktree_state(root=odd_untracked)
    assert w["dirty"] is True
    assert w["untracked_files"] == len(names)
    assert w["uncommitted_sha256"] == _uncommitted_hash(odd_untracked, names)


def test_the_fixture_defeats_a_text_mode_nul_split(odd_repo, names, tmp_path):
    """The controls' own control. `-z` + `text=True` + `split("\\0")` passes a
    quote/newline fixture, so without this test the inputs above could be
    trimmed until that regression went green. CR: rewritten to LF, so
    `a\\rb.py` and `a\\r\\nb.py` both come back as `a\\nb.py`. Non-UTF-8: the
    decode raises."""
    cr_only = _repo(tmp_path / "cr", QUOTE_LIKE + CR_LIKE)
    r = subprocess.run(["git", "-C", str(cr_only), "ls-files", "-z"],
                       capture_output=True, text=True, check=True)
    seen = [os.fsencode(p) for p in r.stdout.split("\0") if p]
    assert b"a\rb.py" not in seen and b"a\r\nb.py" not in seen, seen
    assert seen.count(b"a\nb.py") == 3, seen
    if NON_UTF8[0] not in names:
        pytest.skip("filesystem rejects non-UTF-8 names, so the \\xff half is not exercised")
    if codecs.lookup(locale.getpreferredencoding(False)).name != "utf-8":
        pytest.skip("the text pipe is not UTF-8 here, so the \\xff input does not raise")
    with pytest.raises(UnicodeDecodeError):
        subprocess.run(["git", "-C", str(odd_repo), "ls-files", "-z"],
                       capture_output=True, text=True, check=True)
