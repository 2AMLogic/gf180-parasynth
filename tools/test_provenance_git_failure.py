"""#615: a provenance helper whose `git` returned "" on failure reported
`dirty=False` -- an unanswered git rendered as a clean tree."""
import hashlib
import pathlib
import subprocess
import sys

import pytest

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


# ---- #2299: the `git diff HEAD` half of the same two functions -----------
# The diff went through the same text pipe as the `--others` list in #2246.
# Content that is not UTF-8 and holds no NUL (so git still calls it text)
# raised in the decode; `except Exception` returned "" and a modified tree
# read as clean, hashing like a clean one.
SITES = ("provenance", "refprofile")
NON_UTF8 = (b"caf\xe9\n", b"a\xffb\n")


def _state(tmp_path, monkeypatch, site) -> dict:
    monkeypatch.setattr(rp, "ROOT", tmp_path)
    if site == "provenance":
        return provenance.worktree_state(root=tmp_path)
    return rp.worktree_state()


def _git(tmp_path, *args, text=False) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(tmp_path), *args], capture_output=True, text=text)


@pytest.mark.parametrize("site", SITES)
@pytest.mark.parametrize("content", NON_UTF8)
def test_non_utf8_content_reads_dirty(tmp_path, monkeypatch, site, content):
    _repo(tmp_path)
    clean = _state(tmp_path, monkeypatch, site)["uncommitted_sha256"]
    (tmp_path / "f").write_bytes(content)
    raw = _git(tmp_path, "diff", "HEAD").stdout
    # the apparatus, asserted: a real textual diff whose bytes are not UTF-8,
    # else this never reaches the decode that failed
    assert raw and b"Binary files" not in raw
    with pytest.raises(UnicodeDecodeError):
        raw.decode()
    w = _state(tmp_path, monkeypatch, site)
    assert w["dirty"] is True
    assert w["uncommitted_sha256"] != clean


@pytest.mark.parametrize("site", SITES)
def test_ascii_content_control_reads_dirty(tmp_path, monkeypatch, site):
    """The same mutation with ASCII content: the control that says the tests
    above turn on the content bytes and not on the tree."""
    _repo(tmp_path)
    clean = _state(tmp_path, monkeypatch, site)["uncommitted_sha256"]
    (tmp_path / "f").write_bytes(b"ascii text\n")
    w = _state(tmp_path, monkeypatch, site)
    assert w["dirty"] is True
    assert w["uncommitted_sha256"] != clean


@pytest.mark.parametrize("site", SITES)
@pytest.mark.parametrize("content", (b"ascii text\n", "héllo ✓ wörld\n".encode(), b"a\x00b\n",
                                     b"l1\nl2\nl3\n"))
def test_hash_is_unchanged_for_a_diff_without_cr(tmp_path, monkeypatch, site, content):
    """No record changes value: where the text pipe was byte-transparent the
    hash is what the pre-fix code computed. The expected value is re-derived
    by that mechanism -- `text=True`, then `.encode()` -- so it pins the value
    rather than the code under test's own reading."""
    _repo(tmp_path)
    (tmp_path / "f").write_bytes(content)
    pre_fix = _git(tmp_path, "diff", "HEAD", text=True).stdout
    assert pre_fix.encode() == _git(tmp_path, "diff", "HEAD").stdout
    assert _state(tmp_path, monkeypatch, site)["uncommitted_sha256"] == \
        hashlib.sha256(pre_fix.encode()).hexdigest()[:16]


@pytest.mark.parametrize("site", SITES)
def test_a_cr_in_the_diff_is_hashed_as_git_emitted_it(tmp_path, monkeypatch, site):
    """The one place the hash moves. The text pipe rewrote CRLF and a lone CR
    to LF, so a line ending in CRLF hashed as though it ended in LF. The bytes
    git emitted are hashed now; this is disclosed in #2299, not reproduced on
    purpose. Four tracked CSVs on main carry CRLF, so the input is not made
    up. `core.autocrlf` is pinned off so the CR reaches the diff on any host."""
    for k, v in (("GIT_CONFIG_COUNT", "1"), ("GIT_CONFIG_KEY_0", "core.autocrlf"),
                 ("GIT_CONFIG_VALUE_0", "false")):
        monkeypatch.setenv(k, v)
    _repo(tmp_path)
    (tmp_path / "f").write_bytes(b"y\r\n")
    raw = _git(tmp_path, "diff", "HEAD").stdout
    assert b"\r" in raw and raw != _git(tmp_path, "diff", "HEAD", text=True).stdout.encode()
    assert _state(tmp_path, monkeypatch, site)["uncommitted_sha256"] == \
        hashlib.sha256(raw).hexdigest()[:16]


@pytest.mark.parametrize("site", SITES)
def test_not_clean_when_only_the_diff_cannot_answer(tmp_path, monkeypatch, site):
    """The input that walked past the #615 guard: HEAD resolves, so the commit
    is known, while `git diff HEAD` itself fails -- here on an index git
    cannot read, which takes `ls-files` with it. That read as an empty diff
    with no untracked files, i.e. clean, on a tree with a modified file."""
    _repo(tmp_path)
    (tmp_path / "f").write_text("changed\n")
    (tmp_path / ".git" / "index").write_bytes(b"garbage" * 64)
    assert _git(tmp_path, "rev-parse", "HEAD").returncode == 0
    assert _git(tmp_path, "diff", "HEAD").returncode != 0
    assert _state(tmp_path, monkeypatch, site)["dirty"] is True


@pytest.mark.parametrize("site", SITES)
def test_not_clean_when_git_is_missing(tmp_path, monkeypatch, site):
    _repo(tmp_path)
    (tmp_path / "f").write_text("changed\n")
    empty = tmp_path / "no-git-here"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    with pytest.raises(FileNotFoundError):
        subprocess.run(["git", "--version"], capture_output=True)
    assert _state(tmp_path, monkeypatch, site)["dirty"] is True
