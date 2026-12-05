"""#615: a provenance helper whose `git` returned "" on failure reported
`dirty=False` -- an unanswered git rendered as a clean tree."""
import pathlib
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import provenance                                                     # noqa: E402
import refprofile as rp                                               # noqa: E402


def _repo(path: pathlib.Path) -> None:
    env = ["-c", "user.email=t@t", "-c", "user.name=t"]
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    (path / "f").write_text("x")
    subprocess.run(["git", "-C", str(path), "add", "f"], check=True)
    subprocess.run(["git", "-C", str(path), *env, "commit", "-qm", "c"], check=True)


def test_provenance_worktree_state_is_not_clean_when_git_cannot_answer(tmp_path):
    w = provenance.worktree_state(root=tmp_path)          # not a repository
    assert w["commit"] == "?"
    assert w["dirty"] is True


def test_provenance_worktree_state_still_reports_a_real_clean_repo_clean(tmp_path):
    """The defeating input for the guard above: a guard that said dirty always
    would pass the first test."""
    _repo(tmp_path)
    assert provenance.worktree_state(root=tmp_path)["dirty"] is False
    (tmp_path / "g").write_text("y")
    assert provenance.worktree_state(root=tmp_path)["dirty"] is True


def test_refprofile_worktree_state_is_not_clean_when_git_cannot_answer(tmp_path, monkeypatch):
    monkeypatch.setattr(rp, "ROOT", tmp_path)
    assert rp.worktree_state()["dirty"] is True


def test_refprofile_worktree_state_still_reports_a_real_clean_repo_clean(tmp_path, monkeypatch):
    _repo(tmp_path)
    monkeypatch.setattr(rp, "ROOT", tmp_path)
    assert rp.worktree_state()["dirty"] is False


def test_conga_provenance_is_not_clean_when_git_cannot_answer(tmp_path, monkeypatch):
    import measure_conga_body_spread as conga
    monkeypatch.setattr(conga, "ROOT", tmp_path)
    assert conga.provenance(tmp_path)["dirty"] is True


def test_conga_provenance_still_reports_a_real_clean_repo_clean(tmp_path, monkeypatch):
    import measure_conga_body_spread as conga
    _repo(tmp_path)
    monkeypatch.setattr(conga, "ROOT", tmp_path)
    assert conga.provenance(tmp_path)["dirty"] is False


def _tom_drop_compare(tmp_path, monkeypatch):
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "model"))
    import tom_drop_compare as tdc
    (tmp_path / "model").mkdir(exist_ok=True)
    (tmp_path / "model" / "drums_fx.py").write_text("x = 1\n")
    monkeypatch.setattr(tdc, "REPO", tmp_path)
    return tdc


def test_tom_drop_compare_provenance_is_not_clean_when_git_cannot_answer(tmp_path, monkeypatch):
    tdc = _tom_drop_compare(tmp_path, monkeypatch)
    assert tdc.provenance()["dirty"] is True


def test_tom_drop_compare_provenance_still_reports_a_real_clean_repo_clean(tmp_path, monkeypatch):
    tdc = _tom_drop_compare(tmp_path, monkeypatch)
    _repo(tmp_path)
    subprocess.run(["git", "-C", str(tmp_path), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "-c", "user.email=t@t", "-c", "user.name=t",
                    "commit", "-qm", "m"], check=True)
    assert tdc.provenance()["dirty"] is False


# ---- #2313: the two `git diff HEAD` readers outside the worktree_state ---
# `measure_saw_alias_after_2x.provenance` and `alias_probe.provenance` read
# `dirty` from the text of `git diff HEAD` through a `_git` that passed no
# `check=True`: a non-zero git exit raised nothing, stdout was empty because
# git writes to stderr, `_git` returned "" and a modified tree read as clean.
# The `<unavailable: ...>` sentinel only ever covered exceptions (#615 shape).
def _corrupt_index(path: pathlib.Path) -> None:
    """One tracked file modified, then an index git cannot read: HEAD still
    resolves, so the commit is known, while `git diff HEAD` itself fails."""
    _repo(path)
    (path / "f").write_text("changed\n")
    (path / ".git" / "index").write_bytes(b"garbage" * 64)


def _assert_only_the_diff_cannot_answer(path: pathlib.Path) -> None:
    """The input's two preconditions, asserted rather than assumed: either one
    drifting would leave the row testing something other than its title."""
    head = subprocess.run(["git", "-C", str(path), "rev-parse", "HEAD"], capture_output=True)
    diff = subprocess.run(["git", "-C", str(path), "diff", "HEAD"], capture_output=True)
    assert head.returncode == 0, head.stderr
    assert diff.returncode != 0, diff.stdout
    assert diff.stdout == b""


def _saw_after_2x(tmp_path, monkeypatch):
    import measure_saw_alias_after_2x as saw
    monkeypatch.setattr(saw, "ROOT", tmp_path)
    return saw


def _alias_probe(tmp_path, monkeypatch):
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "model"))
    import alias_probe as ap
    # Its `_git` takes its cwd from `__file__` on every call; there is no
    # module constant to point at the temporary repository.
    monkeypatch.setattr(ap, "__file__", str(tmp_path / "alias_probe.py"))
    return ap


def test_saw_alias_after_2x_provenance_is_not_clean_when_only_the_diff_cannot_answer(tmp_path, monkeypatch):
    saw = _saw_after_2x(tmp_path, monkeypatch)
    _corrupt_index(tmp_path)
    _assert_only_the_diff_cannot_answer(tmp_path)
    assert saw.provenance()["dirty"] is True


def test_saw_alias_after_2x_provenance_still_reports_a_real_clean_repo_clean(tmp_path, monkeypatch):
    """The defeating input for the row above: a guard that said dirty always
    would pass it."""
    saw = _saw_after_2x(tmp_path, monkeypatch)
    _repo(tmp_path)
    assert saw.provenance()["dirty"] is False


def test_alias_probe_provenance_is_not_clean_when_only_the_diff_cannot_answer(tmp_path, monkeypatch):
    ap = _alias_probe(tmp_path, monkeypatch)
    _corrupt_index(tmp_path)
    _assert_only_the_diff_cannot_answer(tmp_path)
    assert ap.provenance()["dirty"] is True


def test_alias_probe_provenance_still_reports_a_real_clean_repo_clean(tmp_path, monkeypatch):
    ap = _alias_probe(tmp_path, monkeypatch)
    _repo(tmp_path)
    assert ap.provenance()["dirty"] is False
