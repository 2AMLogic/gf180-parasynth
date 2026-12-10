#!/usr/bin/env python3
"""The origin/main pin on THIS repository's own shape (issue #2305).

`tools/test_ci_pin_origin_main.py` is the durable control: a throwaway repo
in the #2305 shape, driving the real `run_case.base_check()`. This probe asks
the same question of the real repository, because the miniature can be wrong
about the real one in ways a miniature cannot see -- it is a stand-in for PR
#2229's checkout, and this is a stand-in for PR #2229's repository.

WHAT IT DOES. A `--shared` clone (objects shared, nothing copied) gets a
merge ref built on a commit `--back` behind the checkout's HEAD, the live
`origin/main` at that HEAD, and the real `tools/run_case.py` `base_check` is
asked before the pin, after a `pull_request` pin, and after a `push` event on
the same stale tree.

MEASURED 2026-11-29, origin/main @ edb777a5, --back 60 (the merge ref 204
commits behind the tip):

    before the pin           StaleBase: these inputs differ from origin/main:
                                 model/drum_verify.py -- rebase onto origin/main ...
    pull_request pin         exit 0, both SHAs printed, origin/main -> HEAD^1
    after the pin            {'checked': True, 'behind_commits': 0,
                              'stale_dependencies': {}, 'problems': []}
    push event               NOTE, origin/main left at the live tip
    after the push event     StaleBase: ... model/drum_verify.py ...

The first line is the text of PR #2229's red `m5a-fast`. Its own wrong-before-
right: the first run invoked the pin from the clone's 60-commit-old tree,
where the script did not exist yet, so this probe runs the checkout's copy
with `--root`.

    python3 tools/probes/ci_pin_origin_main_smoke.py            # this checkout
    python3 tools/probes/ci_pin_origin_main_smoke.py --back 120 --python .venv/bin/python
"""
from __future__ import annotations

import argparse
import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
PIN = ROOT / "tools" / "ci_pin_origin_main.py"

#: Asks the clone's own `tools/run_case.py` -- the tree under test, not this
#: checkout's copy of it.
BASE_CHECK = (
    "import sys\n"
    "sys.path[:0] = ['tools', 'model']\n"
    "import run_case as rc\n"
    "try:\n"
    "    st = rc.base_check()\n"
    "    print({k: st[k] for k in ('checked', 'origin_main', 'behind_commits',\n"
    "                             'stale_dependencies', 'problems')})\n"
    "except rc.StaleBase as e:\n"
    "    print('StaleBase:', str(e)[:90])\n")


def git(root: pathlib.Path, *args: str) -> str:
    got = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)
    if got.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} in {root}: {got.stderr.strip()}")
    return got.stdout.strip()


def base_check(root: pathlib.Path, python: str, when: str) -> str:
    got = subprocess.run([python, "-c", BASE_CHECK], cwd=root, capture_output=True, text=True)
    text = (got.stdout + got.stderr).strip()
    out = text.splitlines()[-1] if text else f"(no output, exit {got.returncode})"
    print(f"--- base_check {when}\n    {out}")
    return out


def pin(root: pathlib.Path, python: str, event: str) -> int:
    got = subprocess.run([python, str(PIN), "--root", str(root), "--event", event],
                         cwd=root, capture_output=True, text=True)
    print(f"--- pin --event {event}: exit {got.returncode}")
    for line in (got.stdout + got.stderr).strip().splitlines():
        print(f"    {line}")
    return got.returncode


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--root", type=pathlib.Path, default=ROOT,
                    help="the checkout whose history to clone (default: this repository)")
    ap.add_argument("--back", type=int, default=60,
                    help="how far behind HEAD the merge ref's base is (default: %(default)s)")
    ap.add_argument("--python", default=sys.executable,
                    help="interpreter with numpy/scipy for the clone's run_case.py")
    a = ap.parse_args(argv)
    src = a.root.resolve()
    tip = git(src, "rev-parse", "HEAD")
    old = git(src, "rev-parse", f"{tip}~{a.back}")

    with tempfile.TemporaryDirectory(prefix="pin-smoke-") as tmp:
        repo = pathlib.Path(tmp) / "repo"
        subprocess.run(["git", "clone", "-q", "--shared", "--no-checkout",
                        f"file://{src}", str(repo)], check=True)
        git(repo, "checkout", "-q", "--detach", tip)
        for key, value in (("user.email", "smoke@example.invalid"), ("user.name", "pin smoke")):
            git(repo, "config", key, value)
        git(repo, "update-ref", "refs/remotes/origin/main", tip)

        git(repo, "checkout", "-q", "-b", "pr", old)
        (repo / "tools" / "pin_smoke_pr_change.py").write_text("a = 1\n")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "pr change")
        pr_head = git(repo, "rev-parse", "HEAD")
        git(repo, "checkout", "-q", "--detach", old)
        git(repo, "merge", "-q", "--no-ff", "--no-edit", "pr")        # GitHub's merge ref
        head, base, merged = git(repo, "rev-list", "--parents", "-n", "1", "HEAD").split()
        assert merged == pr_head and base == old, (base, merged)
        print(f"origin/main {tip[:12]}; merge ref {head[:12]} = PR {pr_head[:12]} onto "
              f"{base[:12]}, {git(repo, 'rev-list', '--count', f'{head}..origin/main')} behind")

        before = base_check(repo, a.python, "BEFORE the pin")
        assert "StaleBase" in before and "model/drum_verify.py" in before, before
        assert pin(repo, a.python, "pull_request") == 0
        assert git(repo, "rev-parse", "refs/remotes/origin/main") == base, "not pinned to HEAD^1"
        after = base_check(repo, a.python, "AFTER the pin")
        assert "'problems': []" in after and "'behind_commits': 0" in after, after

        git(repo, "update-ref", "refs/remotes/origin/main", tip)
        assert pin(repo, a.python, "push") == 0
        assert git(repo, "rev-parse", "refs/remotes/origin/main") == tip, "a push must not pin"
        stale = base_check(repo, a.python, "after a push event on the stale merge ref")
        assert "StaleBase" in stale, stale
    print("PIN SMOKE OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
