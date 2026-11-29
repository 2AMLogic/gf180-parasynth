#!/usr/bin/env python3
"""Pin `origin/main` to the base a `pull_request` merge ref was built from.

WHY. On a `pull_request` event, `actions/checkout` with no `ref:` checks out
`refs/pull/<N>/merge` -- GitHub's merge of the PR head into main AS MAIN STOOD
when GitHub last computed that merge -- while `fetch-depth: 0` fills
`origin/main` at the LIVE tip. The two have different bases, and GitHub does
not recompute the merge ref when main moves, so the gap grows with every
commit main gains. Issue #2305 measured it at 49 commits, hours old, on a PR
that touched one test file.

`run_case.base_check()` compares the checked-out tree's DEPENDENCIES against
`origin/main` and against `merge-base(HEAD, origin/main)`, which on a merge
ref is HEAD's own first parent. A dependency that main changed after that
parent therefore reads as "this checkout is stale", and the whole batch is
REFUSED -- for a commit the PR cannot see and no author can durably fix. A
gate that reds on what the branch cannot observe trains everyone to ignore
gates (docs/failure-modes.md), which is how an unsatisfiable gate is worse
than no gate.

The tree under test IS built on that first parent. Judging it against its own
base asks "is this tree stale against what it was built from?". Judging it
against a tip fetched later asks when CI happened to fetch.

WHAT THIS DOES. On `pull_request`, and only when HEAD is a two-parent merge
whose first parent is on `origin/main`, it moves `refs/remotes/origin/main`
to that first parent and prints both SHAs -- the pinned base and the live tip
it replaced. A pin that hid the distance would be the "gate that answers when
it should not" failure this exists to repair.

WHEN IT DOES NOT PIN, on purpose (each is a control in
tools/test_ci_pin_origin_main.py):

  * any other event (`push`, `workflow_dispatch`): HEAD is a branch tip, not a
    merge ref, so `HEAD^1` is the previous commit, not a base. `origin/main`
    stays the live tip and a genuinely stale tree still refuses.
  * a `pull_request` run whose HEAD is not a two-parent merge (a `ref:`
    override, a checkout that fell back to the head): `HEAD^1` is the PR's
    previous commit, and pinning there would make every PR pass.
  * a merge whose first parent is not on `origin/main` (a PR into another
    branch): the tree is not built on main.

In each of those the gate keeps its conservative comparison and this prints a
NOTE saying so (exit 0).

REFUSES (exit 2, stderr) only when the pin cannot be trusted: the base ref is
not in the clone, git cannot answer, or `update-ref` did not take. A step that
left the live tip in place and said nothing would be #2305 again, invisibly.

    python3 tools/ci_pin_origin_main.py          # the CI step, after checkout
    python3 tools/ci_pin_origin_main.py --event push --root /path --ref refs/remotes/origin/main
"""
from __future__ import annotations

import argparse
import os
import pathlib
import subprocess
import sys

BASE_REF = "refs/remotes/origin/main"
EVENT = "pull_request"


def _git(root: pathlib.Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)


def _ref_sha(root: pathlib.Path, ref: str) -> str:
    got = _git(root, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
    return got.stdout.strip() if got.returncode == 0 else ""


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Pin origin/main to the first parent of a pull_request merge ref.")
    ap.add_argument("--event", default=os.environ.get("GITHUB_EVENT_NAME", ""),
                    help="the workflow event name (default: $GITHUB_EVENT_NAME)")
    ap.add_argument("--root", type=pathlib.Path, default=pathlib.Path.cwd(),
                    help="the checked-out repository (default: the working directory)")
    ap.add_argument("--ref", default=BASE_REF,
                    help="the base branch's remote-tracking ref (default: %(default)s)")
    a = ap.parse_args(argv)
    name = a.ref.removeprefix("refs/remotes/")       # as base_check spells it

    def refused(why: str) -> int:
        print(f"REFUSED: {why}", file=sys.stderr)
        return 2

    def left(why: str) -> int:
        print(f"NOTE: {why}: {name} left at the live tip {tip}")
        return 0

    tip = _ref_sha(a.root, a.ref)
    if not tip:
        why = _git(a.root, "rev-parse", "--verify", f"{a.ref}^{{commit}}").stderr.strip()
        return refused(f"{a.ref} is not in this clone ({why or 'git did not answer'}); "
                       f"a job that pins it needs actions/checkout with fetch-depth: 0")

    if a.event != EVENT:
        return left(f"event is {a.event!r}, not {EVENT!r}: HEAD is a branch tip, not a merge ref")

    got = _git(a.root, "rev-list", "--parents", "-n", "1", "HEAD")
    parts = got.stdout.split()
    if got.returncode != 0 or not parts:
        return refused(f"HEAD is not a commit in {a.root}: {got.stderr.strip()}")
    head, parents = parts[0], parts[1:]
    if len(parents) != 2:
        return left(f"HEAD {head} has {len(parents)} parent(s), "
                    f"so it is not a two-parent merge ref")
    base, pr_head = parents

    on_main = _git(a.root, "merge-base", "--is-ancestor", base, a.ref)
    if on_main.returncode == 1:
        return left(f"HEAD^1 {base} is not on {name}, so it is not this tree's main base")
    if on_main.returncode != 0:
        return refused(f"git could not say whether {base} is on {a.ref}: {on_main.stderr.strip()}")

    count = _git(a.root, "rev-list", "--count", f"{base}..{a.ref}")
    behind = f"{count.stdout.strip()} commit(s)" if count.returncode == 0 else "an unknown distance"

    moved = _git(a.root, "update-ref", a.ref, base)
    if moved.returncode != 0:
        return refused(f"git update-ref {a.ref} {base} failed: {moved.stderr.strip()}")
    now = _ref_sha(a.root, a.ref)
    if now != base:
        return refused(f"{a.ref} reads {now or '(nothing)'} after update-ref, expected {base}")

    print(f"{name} live tip:    {tip}")
    print(f"HEAD (merge ref): {head}  = PR head {pr_head} onto {base}")
    print(f"{name} pinned to:  {base}  "
          f"(the merge ref's first parent, {behind} behind the live tip)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
