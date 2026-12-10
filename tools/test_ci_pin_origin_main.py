"""Controls for `tools/ci_pin_origin_main.py` (issue #2305).

The pin moves `refs/remotes/origin/main` to the first parent of a
`pull_request` merge ref, so that `run_case.base_check()` judges the tree
against the base it was BUILT from rather than against a tip fetched hours
later. A step that rewrites the ref a gate compares against is exactly the
shape verification rule 8 warns about, so each control here is an input that
would satisfy the step while defeating its intent, and the pin must decline it.

Every control builds a throwaway git project shaped like the CI checkout the
issue measured -- a merge ref whose first parent is BEHIND a
`refs/remotes/origin/main` that has since moved a `run_case.DEPENDENCIES`
member -- and drives the REAL `run_case.base_check()` against it, so the
refusal and the pass are the gate's own answers, not this file's model of
them. Measured 2026-11-29, before the pin existed: that tree refuses with
`these inputs differ from origin/main: model/drum_verify.py`, the text of PR
#2229's red `m5a-fast`.
"""
from __future__ import annotations

import pathlib
import re
import subprocess
import sys

import pytest
import yaml

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "model"))

import check_workflows as cw                                   # noqa: E402
import ci_pin_origin_main as pin                               # noqa: E402
import drums_fx as dx                                          # noqa: E402
import run_case as rc                                          # noqa: E402

#: Captured once, at import: the real `provenance.git`, before any control
#: redirects it. A control that read `rc._git` at call time would capture the
#: previous control's redirect (measured: the second `base_check` in one test
#: recursed into the first one's lambda).
REAL_GIT = rc._git

SCRIPT = "tools/ci_pin_origin_main.py"
BASE_REF = "refs/remotes/origin/main"
RUNGS = ROOT / ".github" / "workflows" / "rungs.yml"
#: A run_case.DEPENDENCIES member, and the one main moved under PR #2229.
DEP = "model/drum_verify.py"
DEP_AT_BASE, DEP_ON_MAIN = "# kit as the merge ref's base has it\n", "# kit as main has it now\n"

#: Every step text that reaches `base_check` in rungs.yml: the two tests that
#: call it on the real checkout (`make verify-fast` runs `pytest
#: tools/test_run_case.py`; the tools job runs every `tools/` test by
#: directory), the runner itself, and its second caller. `pytest tools/` is
#: anchored on what follows it, so a single named file does not count.
GATE = re.compile(r"tools/test_run_case\.py|\bpytest tools/(\s|$)|make verify-fast"
                  r"|tools/run_case\.py|score_f1_rtl\.py")
#: The rungs.yml jobs that reach the gate, and so carry the pin. #2305 named
#: the first two; the third runs `run_case.py` itself, and `--inject` does not
#: skip `base_check` (tools/run_case.py, the `base_check` block in `main`).
PINNED_JOBS = ("reference-controls", "m5a-fast", "tools")


# ---------------------------------------------------------------------------
# the throwaway checkout
# ---------------------------------------------------------------------------
def _git(root: pathlib.Path, *args: str) -> subprocess.CompletedProcess:
    got = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)
    if got.returncode != 0:
        raise AssertionError(f"git {' '.join(args)}: {got.stderr.strip()}")
    return got


def _write(root: pathlib.Path, rel: str, text: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)


def _commit(root: pathlib.Path, message: str) -> None:
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", message)


def _sha(root: pathlib.Path, rev: str) -> str:
    return _git(root, "rev-parse", rev).stdout.strip()


@pytest.fixture
def ci_repo(tmp_path):
    r"""PR #2229's CI checkout, in miniature.

        root -- base ---------------- M (HEAD: GitHub's merge ref)
          |        \                 /\
          |         pr1 -- pr2 -----   (the PR head: no dependency touched)
          |        \
          |         +-- tip           (main moved a DEPENDENCY after the base)
          |
        refs/remotes/origin/main = tip   (fetch-depth: 0, hours later)
    """
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    for key, value in (("user.email", "ci@example.invalid"), ("user.name", "ci control"),
                       ("commit.gpgsign", "false")):
        _git(root, "config", key, value)
    _write(root, "README.md", "# repo\n")
    _commit(root, "root")
    _write(root, DEP, DEP_AT_BASE)
    _write(root, "model/drums_fx.py",
           f"N_STOPS, N_ENV, N_PATH, N_MODES, N_NUMS, N_OSC = {dx.N_STOPS}, 18, 23, 16, 11, 6\n")
    _write(root, "tools/x.py", "x = 1\n")
    _commit(root, "base: the kit")
    base = _sha(root, "HEAD")

    _git(root, "checkout", "-q", "-b", "pr")
    _write(root, "tools/pr1.py", "a = 1\n")
    _commit(root, "pr change 1")
    _write(root, "tools/pr2.py", "b = 1\n")
    _commit(root, "pr change 2")
    head = _sha(root, "HEAD")

    _git(root, "checkout", "-q", "main")
    _write(root, DEP, DEP_ON_MAIN)
    _commit(root, "main moves: model/drum_verify.py")
    tip = _sha(root, "HEAD")

    # GitHub's merge ref: the PR head merged onto main AS IT STOOD AT THE BASE.
    _git(root, "checkout", "-q", "--detach", base)
    _git(root, "merge", "-q", "--no-ff", "--no-edit", "pr")
    merge = _sha(root, "HEAD")
    assert _git(root, "rev-list", "--parents", "-n", "1", "HEAD").stdout.split() == [
        merge, base, head], "not a two-parent merge ref"

    # The deep fetch: origin/main at the live tip, hours after the merge ref.
    _git(root, "update-ref", BASE_REF, tip)
    return {"root": root, "base": base, "head": head, "tip": tip, "merge": merge}


def _base_check_here(monkeypatch, root: pathlib.Path, allow_stale: bool = False) -> dict:
    """The REAL `run_case.base_check()`, reading the throwaway repo: `_git`
    with its root redirected, and `ROOT` / `DEPENDENCIES` pointed at the same
    tree. Nothing else is faked, so the answer is the gate's."""
    monkeypatch.setattr(rc, "_git", lambda *args: REAL_GIT(*args, root=root))
    monkeypatch.setattr(rc, "ROOT", root)
    monkeypatch.setattr(rc, "DEPENDENCIES", (DEP,))
    return rc.base_check(allow_stale)


def _origin_main(root: pathlib.Path) -> str:
    return _sha(root, BASE_REF)


def _pin(ci_repo: dict, event: str, *more: str) -> int:
    return pin.main(["--event", event, "--root", str(ci_repo["root"]), *more])


# ---------------------------------------------------------------------------
# the control, and the pin
# ---------------------------------------------------------------------------
def test_control_without_the_pin_the_merge_ref_is_refused_for_a_commit_it_cannot_see(
        ci_repo, monkeypatch):
    """START RED. The tree is built on `base`; main moved a dependency after
    `base`; `origin/main` is the live tip. `base_check` finds the dependency
    differing from `origin/main` AND changed since `merge-base(HEAD,
    origin/main)` -- which on a merge ref is HEAD's own first parent -- and
    refuses the whole batch. Nothing about the PR is stale."""
    with pytest.raises(rc.StaleBase,
                       match="these inputs differ from origin/main: " + re.escape(DEP)):
        _base_check_here(monkeypatch, ci_repo["root"])
    st = _base_check_here(monkeypatch, ci_repo["root"], allow_stale=True)
    assert st["behind_commits"] == 1 and DEP in st["stale_dependencies"]
    assert DEP not in st["ahead_dependencies"]


def test_the_pull_request_pin_makes_the_same_tree_pass_and_prints_both_shas(
        ci_repo, monkeypatch, capsys):
    """The pin moves ONE ref. The tree under test is unchanged, and it is
    compared against the base it was built from, where nothing is missing.
    Both SHAs print: what `origin/main` was pinned to, and the live tip it
    replaced -- a pin that hid the distance would be the gate answering when
    it should not."""
    root = ci_repo["root"]
    assert _pin(ci_repo, "pull_request") == 0
    out = capsys.readouterr().out
    assert _origin_main(root) == ci_repo["base"]
    for sha in (ci_repo["base"], ci_repo["tip"], ci_repo["merge"]):
        assert sha in out, (sha, out)
    assert "1 commit(s) behind" in out, out

    st = _base_check_here(monkeypatch, root)
    assert st["checked"] is True and st["problems"] == []
    assert st["origin_main"] == ci_repo["base"][:12] and st["behind_commits"] == 0
    assert st["stale_dependencies"] == {} and st["ahead_dependencies"] == {}
    assert _sha(root, "HEAD") == ci_repo["merge"]
    assert (root / DEP).read_text() == DEP_AT_BASE


def test_the_event_defaults_to_the_github_event_name(ci_repo, monkeypatch):
    """The workflow step passes no `--event`: the runner's variable is what
    the guard reads, so a misread default would pin on every push."""
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")
    assert pin.main(["--root", str(ci_repo["root"])]) == 0
    assert _origin_main(ci_repo["root"]) == ci_repo["base"]
    monkeypatch.setenv("GITHUB_EVENT_NAME", "workflow_dispatch")
    _git(ci_repo["root"], "update-ref", BASE_REF, ci_repo["tip"])
    assert pin.main(["--root", str(ci_repo["root"])]) == 0
    assert _origin_main(ci_repo["root"]) == ci_repo["tip"]


# ---------------------------------------------------------------------------
# the inputs that would defeat the pin, each declined
# ---------------------------------------------------------------------------
def test_a_push_event_never_pins_so_a_genuinely_stale_tree_still_refuses(
        ci_repo, monkeypatch, capsys):
    """At a push HEAD is a branch tip, not a merge ref, so `HEAD^1` is just
    the previous commit -- not a base. A checkout that is really behind main
    must still be refused there: this is the tree the gate was written for."""
    root = ci_repo["root"]
    _git(root, "checkout", "-q", "--detach", ci_repo["base"])        # a stale checkout at a push
    assert _pin(ci_repo, "push") == 0
    out = capsys.readouterr().out
    assert _origin_main(root) == ci_repo["tip"] and ci_repo["tip"] in out
    with pytest.raises(rc.StaleBase, match="these inputs differ from origin/main"):
        _base_check_here(monkeypatch, root)
    # Load-bearing: the same tree with an unguarded `HEAD^1` pin passes.
    _git(root, "update-ref", BASE_REF, ci_repo["base"] + "^")
    assert _base_check_here(monkeypatch, root)["problems"] == []


def test_a_pull_request_run_that_is_not_a_merge_ref_is_not_pinned(ci_repo, monkeypatch, capsys):
    """A checkout with `ref:`, or one that fell back to the PR head, has HEAD
    on the PR branch, where `HEAD^1` is the PR's previous commit. Pinned
    there, every PR would compare against its own history and pass."""
    root = ci_repo["root"]
    _git(root, "checkout", "-q", "--detach", ci_repo["head"])
    assert _pin(ci_repo, "pull_request") == 0
    assert "not a two-parent merge" in capsys.readouterr().out
    assert _origin_main(root) == ci_repo["tip"]
    with pytest.raises(rc.StaleBase, match="these inputs differ from origin/main"):
        _base_check_here(monkeypatch, root)
    # Load-bearing.
    _git(root, "update-ref", BASE_REF, ci_repo["head"] + "^")
    assert _base_check_here(monkeypatch, root)["problems"] == []


def test_a_merge_ref_whose_first_parent_is_not_on_main_is_not_pinned(ci_repo, monkeypatch, capsys):
    """A PR into another branch merges onto THAT branch's tip. Pinning
    `origin/main` to it would compare the tree against a base it does not
    have, so the gate keeps its conservative comparison and refuses."""
    root = ci_repo["root"]
    _git(root, "checkout", "-q", "-b", "release", ci_repo["base"])
    _write(root, "tools/rel.py", "r = 1\n")
    _commit(root, "release branch")
    _git(root, "merge", "-q", "--no-ff", "--no-edit", "pr")
    first_parent = _git(root, "rev-list", "--parents", "-n", "1", "HEAD").stdout.split()[1]
    assert first_parent != ci_repo["base"]
    assert _pin(ci_repo, "pull_request") == 0
    assert "not on origin/main" in capsys.readouterr().out
    assert _origin_main(root) == ci_repo["tip"]
    with pytest.raises(rc.StaleBase, match="these inputs differ from origin/main"):
        _base_check_here(monkeypatch, root)


# ---------------------------------------------------------------------------
# what refuses, rather than answer
# ---------------------------------------------------------------------------
def test_a_pin_that_does_not_take_is_refused(ci_repo, monkeypatch, capsys):
    """A step that says nothing, leaves the live tip in place and exits 0 is
    the #2305 failure again, invisibly. `update-ref` is read back."""
    real_git = pin._git
    changes_nothing = subprocess.CompletedProcess(["git", "update-ref"], 0, "", "")
    monkeypatch.setattr(pin, "_git", lambda root, *args:
                        changes_nothing if args[:1] == ("update-ref",) else real_git(root, *args))
    assert _pin(ci_repo, "pull_request") == 2
    err = capsys.readouterr().err
    assert "REFUSED" in err and ci_repo["base"] in err, err
    assert _origin_main(ci_repo["root"]) == ci_repo["tip"]


def test_a_pull_request_with_no_base_ref_in_the_clone_is_refused(ci_repo, capsys):
    """Without `origin/main`, `base_check` records `checked: False` and the
    batch runs unchecked -- so a missing ref is not "nothing to pin" but a
    precondition of the job that fetch-depth: 0 exists to supply."""
    _git(ci_repo["root"], "update-ref", "-d", BASE_REF)
    assert _pin(ci_repo, "pull_request") == 2
    err = capsys.readouterr().err
    assert "REFUSED" in err and "fetch-depth" in err, err


# ---------------------------------------------------------------------------
# the wiring reads what ships
# ---------------------------------------------------------------------------
def _pin_wiring(steps: list) -> tuple[bool, str]:
    """(ok, reason): exactly one step runs the script, directly after the
    checkout, with no gate step before it. Read from the parsed workflow, so
    a pin renamed, moved after the gate, or deleted is a finding."""
    runs = [str(s.get("run", "")) for s in steps if isinstance(s, dict)]
    pins = [i for i, r in enumerate(runs) if SCRIPT in r]
    checkouts = [i for i, s in enumerate(steps)
                 if isinstance(s, dict) and str(s.get("uses", "")).startswith("actions/checkout")]
    if not pins:
        return False, f"no step runs {SCRIPT}"
    if len(pins) > 1:
        return False, f"{len(pins)} steps run {SCRIPT}, at {pins}"
    if len(checkouts) != 1:
        return False, f"{len(checkouts)} actions/checkout steps, expected 1"
    if pins[0] != checkouts[0] + 1:
        return False, (f"the pin is step {pins[0]}, the checkout step {checkouts[0]}: "
                       f"the pin must directly follow the checkout")
    early = [i for i in range(pins[0]) if GATE.search(runs[i])]
    if early:
        return False, f"a gate step ({early}) runs before the pin"
    return True, f"step {pins[0]} pins origin/main directly after the checkout"


def test_the_gate_reaches_exactly_the_pinned_jobs():
    """The same-shape search, made mechanical: every rungs.yml job that runs
    `base_check` -- through either test file, the runner, or its second
    caller -- is one of the three that carry the pin, and none other is."""
    jobs = yaml.safe_load(RUNGS.read_text())["jobs"]
    reaching = {name for name, job in jobs.items()
                if any(GATE.search(str(s.get("run", ""))) for s in job["steps"])}
    assert reaching == set(PINNED_JOBS), reaching ^ set(PINNED_JOBS)


@pytest.mark.parametrize("job", PINNED_JOBS)
def test_each_pinned_job_pins_first_and_the_pin_can_fail_the_run(job):
    """Reads the shipped workflow: the pin is there, is not neutralised by an
    `if:` or `continue-on-error`, runs before any gate, and follows a deep
    checkout (it needs the first parent's history AND the live tip)."""
    workflow = yaml.safe_load(RUNGS.read_text())
    steps = workflow["jobs"][job]["steps"]
    blocks, reason = cw.step_would_block_pull_request(workflow, job, SCRIPT)
    assert blocks, reason
    ok, reason = _pin_wiring(steps)
    assert ok, reason
    checkout = next(s for s in steps if str(s.get("uses", "")).startswith("actions/checkout"))
    assert str(checkout["with"]["fetch-depth"]) == "0", job


def test_the_wiring_check_is_red_on_a_pin_moved_after_the_gate_or_neutralised():
    """Each mutation of the real `m5a-fast` steps is the shape that would
    satisfy "the step exists" while running the gate on the live tip."""
    steps = yaml.safe_load(RUNGS.read_text())["jobs"]["m5a-fast"]["steps"]
    assert _pin_wiring(steps)[0]
    pin_at = next(i for i, s in enumerate(steps) if SCRIPT in str(s.get("run", "")))

    moved = [dict(s) for s in steps if SCRIPT not in str(s.get("run", ""))]
    moved.append(dict(steps[pin_at]))
    ok, reason = _pin_wiring(moved)
    assert not ok and "directly follow" in reason, reason

    dropped = [s for s in steps if SCRIPT not in str(s.get("run", ""))]
    assert _pin_wiring(dropped) == (False, f"no step runs {SCRIPT}")

    for neutralised in ({"if": "${{ github.event_name == 'push' }}"}, {"continue-on-error": True}):
        steps = [dict(s, **neutralised) if SCRIPT in str(s.get("run", "")) else dict(s)
                 for s in steps]
        wf = {"jobs": {"m5a-fast": {"steps": steps}}}
        blocks, why = cw.step_would_block_pull_request(wf, "m5a-fast", SCRIPT)
        assert not blocks, (neutralised, why)
