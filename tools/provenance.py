#!/usr/bin/env python3
"""Shared provenance primitives: commit identity, uncommitted-tree hashing,
and content hashes.

This is `tools/run_case.py`'s own provenance block (see its module docstring,
"PROVENANCE, AND THE EXIT CODE"), extracted so a second consumer -- the
render/analyse/accept manifest scheme in `tools/manifest.py` -- can produce
provenance blocks in the *same* shape instead of re-deriving a second,
competing format (issue #68's Implementation Guidance: "reuse
`tools/run_case.py`'s provenance block as the starting schema rather than
inventing a second one"). `tools/run_case.py` imports these same functions
under their old names, so this is a pure extraction: no result this repository
has already written changes shape or value.
"""
from __future__ import annotations

import datetime
import hashlib
import pathlib
import subprocess

ROOT = pathlib.Path(__file__).resolve().parent.parent


def git(*args: str, root: pathlib.Path = ROOT) -> str:
    """Run a git command against `root`. Empty string on any failure -- a
    provenance field that cannot be determined is recorded as absent, never
    guessed at."""
    try:
        return subprocess.check_output(["git", "-C", str(root), *args], text=True,
                                        stderr=subprocess.DEVNULL)
    except Exception:
        return ""


def diff_bytes(root: pathlib.Path = ROOT) -> bytes | None:
    """`git diff HEAD` as the bytes git emitted, or `None` when git could not
    answer (#2299). Not through `git()`: that pipe decodes as text, a tracked
    file holding a byte that is not UTF-8 raised there, and `git()` hands any
    failure back as "" -- so a modified tree read as clean and hashed like a
    clean one. The diff is only ever hashed, so it is never decoded."""
    try:
        return subprocess.check_output(["git", "-C", str(root), "diff", "HEAD"],
                                       stderr=subprocess.DEVNULL)
    except Exception:
        return None


def sha_of(*paths) -> str:
    """A short content hash over one or more files, read in the given order.

    No `root`: the paths are used as given. An unused `root=` parameter that
    call sites nonetheless passed was worse than none -- it read as though the
    hash were relative to a worktree when it never was."""
    h = hashlib.sha256()
    for p in paths:
        h.update(pathlib.Path(p).read_bytes())
    return h.hexdigest()[:12]


def file_sha(path) -> str:
    """A content hash for one file, tagged with its algorithm and safe to
    write directly into a provenance record. `"missing"` (not an exception)
    when the file is not there -- a hash a reader can act on either way.

    No `root`: as with `sha_of`, the path is used as given."""
    try:
        return "sha256:" + hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()[:16]
    except OSError:
        return "missing"


def source_commit(root: pathlib.Path = ROOT) -> str:
    return (git("rev-parse", "--short", "HEAD", root=root).strip() or "?")


def worktree_state(root: pathlib.Path = ROOT) -> dict:
    """The commit is not enough. Fourteen worktrees are live on this repository
    at once, and a clean SHA that silently means "plus
    whatever was in the working tree" is worse than no SHA: a stale result is
    indistinguishable from a current one. So the uncommitted diff is hashed
    too -- tracked modifications from `git diff HEAD`, and every untracked
    file git would not ignore, by content. `dirty` says which of the two
    kinds of record this is."""
    commit_ok = bool(git("rev-parse", "HEAD", root=root).strip())
    h = hashlib.sha256()
    diff = diff_bytes(root)
    diff_ok = diff is not None
    h.update(diff or b"")
    untracked = [f for f in git("ls-files", "--others", "--exclude-standard",
                                 root=root).split("\n") if f]
    for rel in sorted(untracked):
        f = root / rel
        try:
            h.update(rel.encode())
            h.update(hashlib.sha256(f.read_bytes()).digest())
        except OSError:
            h.update(b"?")
    return {"commit": source_commit(root=root),
            "described": git("describe", "--always", "--dirty", root=root).strip() or "?",
            "branch": git("rev-parse", "--abbrev-ref", "HEAD", root=root).strip() or "?",
            # `git` returns "" and `diff_bytes` None on failure, so an
            # unanswered git must not read as an empty diff: no commit or no
            # diff means "cannot say", i.e. dirty (#615, #2299)
            "dirty": bool((diff or b"").strip() or untracked) or not commit_ok or not diff_ok,
            "uncommitted_sha256": h.hexdigest()[:16],
            "untracked_files": len(untracked)}


def now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
