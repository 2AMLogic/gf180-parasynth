"""Controls for `absorbing_aggregate_audit`'s listing (#2251): a tracked `.py`
that is not on disk must REFUSE the scan, not drop out of it.

The audit lists tracked `.py` files with `git ls-files` and then read each one
inside a `try` whose `except (OSError, UnicodeDecodeError): continue` said
nothing.  A tracked file that is not on disk (an `rm` without `git rm`, or a
sparse checkout) therefore vanished: the scan reported a clean result over a
smaller tree while still printing `scanned N .py files` with N counting it.
That is the shape this audit exists to find ("an unknown rendered in the
place where a result belongs", CLAUDE.md), in the instrument.

Each control below builds a throwaway `git init` repo, takes one tracked file
off disk (or makes it undecodable or unreadable) and requires `REFUSED: ...`
NAMING that file.  Every control that names `origin/main` was run RED there
first; the one control that must be green on both trees says so in its
docstring.
"""
from __future__ import annotations

import os
import pathlib
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "probes"))

import absorbing_aggregate_audit as aaa                          # noqa: E402


def _tracked_py_repo(tmp_path: pathlib.Path, *names: str):
    """A throwaway `git init` repo under `tmp_path` with `names` in the index,
    which is all `git ls-files` reads (no commit needed).  Returns
    (repo, `git(*args)` runner).  Asserts the apparatus before any control
    relies on it: git must list exactly `names`, in order, or a control that
    passes below proves nothing."""
    repo = tmp_path / "repo"
    repo.mkdir()
    env = {k: v for k, v in os.environ.items()
           if k not in ("GIT_DIR", "GIT_INDEX_FILE", "GIT_WORK_TREE",
                        "GIT_OBJECT_DIRECTORY")}

    def git(*args: str, check: bool = True):
        return subprocess.run(["git", "-C", str(repo), "-c", "init.defaultBranch=main",
                               "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                               *args], capture_output=True, text=True, env=env, check=check)

    git("init", "-q")
    for n in names:
        (repo / n).write_text("x = 1\n")
    git("add", "-A")
    listed = git("ls-files").stdout.split()
    assert listed == sorted(names), f"apparatus: git ls-files holds {listed}, not {names}"
    return repo, git


def test_control_2251_a_tracked_py_removed_from_disk_is_refused_not_dropped(tmp_path):
    """`rm gone.py` without `git rm`: the index still lists it, the disk has
    not.  RED on origin/main @ e49d7f45 -- `scan_tree()` returned
    (0 rows, ['gone.py', 'kept.py'], 'git ls-files') and said nothing."""
    repo, _git = _tracked_py_repo(tmp_path, "gone.py", "kept.py")
    (repo / "gone.py").unlink()
    with pytest.raises(SystemExit) as ei:
        aaa.scan_tree(repo)
    msg = str(ei.value)
    assert msg.startswith("REFUSED:"), msg
    assert "gone.py" in msg, msg
    assert "kept.py" not in msg, f"names a file that IS on disk: {msg}"


def test_control_2251_a_sparse_checkout_is_refused_the_same_way(tmp_path):
    """The same state with nobody running `rm`: `git sparse-checkout` keeps the
    index whole and takes the file off disk.  RED on origin/main @ e49d7f45
    (DID NOT RAISE)."""
    repo, git = _tracked_py_repo(tmp_path, "gone.py", "kept.py")
    git("commit", "-q", "-m", "init")
    r = git("sparse-checkout", "set", "--no-cone", "/kept.py", check=False)
    if r.returncode != 0:
        pytest.skip(f"git sparse-checkout unavailable here: {r.stderr.strip()}")
    assert not (repo / "gone.py").exists(), "apparatus: the file is still on disk"
    assert git("ls-files").stdout.split() == ["gone.py", "kept.py"], \
        "apparatus: the index no longer lists the missing file"
    with pytest.raises(SystemExit) as ei:
        aaa.scan_tree(repo)
    assert "gone.py" in str(ei.value), str(ei.value)


def test_control_2251_the_cli_refuses_naming_the_missing_file(tmp_path):
    """Through the shipped entry point, `main(<root>)`.  RED on origin/main
    @ e49d7f45: it printed `scanned 2 .py files` and `0 site(s)`."""
    repo, _git = _tracked_py_repo(tmp_path, "gone.py", "kept.py")
    (repo / "gone.py").unlink()
    with pytest.raises(SystemExit) as ei:
        aaa.main([str(repo)])
    assert "gone.py" in str(ei.value), str(ei.value)


def test_control_2251_a_non_utf8_tracked_py_is_refused_by_name_not_dropped(tmp_path):
    """Present but not UTF-8.  The old `except` swallowed `UnicodeDecodeError`
    by name and said nothing.  RED on origin/main @ e49d7f45 (DID NOT RAISE)."""
    repo, _git = _tracked_py_repo(tmp_path, "bad.py", "kept.py")
    (repo / "bad.py").write_bytes(b"x = '\xff\xfe'\n")
    with pytest.raises(SystemExit) as ei:
        aaa.scan_tree(repo)
    assert "bad.py" in str(ei.value), str(ei.value)


def test_2251_a_tree_whose_tracked_py_are_all_present_is_scanned_whole(tmp_path):
    """The guard does not fire spuriously, and the scan keeps its power: every
    listed file is returned, and a site in the last one is still found.  An
    UNTRACKED `.py` that is present stays out of scope -- the listing is the
    index, not the disk.  GREEN on both trees."""
    repo, _git = _tracked_py_repo(tmp_path, "a.py", "b.py")
    (repo / "a.py").write_text("def f(e):\n    return max(e.value, 0)\n")
    (repo / "untracked.py").write_text("x = 1\n")
    rows, files, how = aaa.scan_tree(repo)
    assert files == ["a.py", "b.py"] and how == "git ls-files"
    assert [(r[0], r[3], r[4]) for r in rows] == [("a.py", "max", "e")], rows


def _make_unreadable(path: pathlib.Path) -> bool:
    """chmod 000; False (and the mode restored) when this platform still lets
    the owner read it -- root, or a filesystem that does not enforce mode."""
    path.chmod(0)
    if os.access(path, os.R_OK):
        path.chmod(0o644)
        return False
    return True


def test_control_2251_a_file_on_disk_but_unreadable_refuses_in_scan_tree(tmp_path):
    """The arm `tracked_python()` cannot reach: the file EXISTS, so the
    listing check passes it, and only the read fails.  `scan_tree` used to
    `continue` here.  RED on origin/main @ e49d7f45 -- DID NOT RAISE, with
    the scan then clean over the one readable file."""
    repo, _git = _tracked_py_repo(tmp_path, "locked.py", "kept.py")
    if not _make_unreadable(repo / "locked.py"):
        pytest.skip("this platform reads a mode-000 file (root, or no mode enforcement)")
    assert aaa.tracked_python(repo)[0] == ["kept.py", "locked.py"], \
        "apparatus: the listing check must pass a file that exists"
    with pytest.raises(SystemExit) as ei:
        aaa.scan_tree(repo)
    assert "locked.py" in str(ei.value), str(ei.value)
