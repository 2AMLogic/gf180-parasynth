#!/usr/bin/env python3
"""#2250 controls: the three whitespace-split git path-list readers that
#2244's closing same-shape search found behind `git diff --name-only` and
`git grep -l`.

`git grep -nE 'ls-files|ls-tree'` does not find them, because their path
lists arrive through other git commands.  Each tore its list with
`str.split()` on `text=True` output.  Without `-z` git prints a path with a
space as it is and C-quotes one with a quote, a tab, a newline, a CR or any
non-ASCII byte, so `model/a b.py` came back as `model/a` and `b.py`, and
`model/caf\\u00e9.py` as a quoted string.  Nothing tracked today has such a
name, so every site was latent: a reader that is wrong only on an input the
tree never holds passes every test written against the tree.  The same repair
as #1999, #2244 and #2246 -- `-z`, a NUL split over BYTES and `os.fsdecode`:

    reader                                    command
    model/sound_report.py cmd_changed()       git diff --name-only -z
    tools/test_i2s_transcript.py              git grep -lz -e
        _committed_files_containing()
    tools/test_score_m5a_i2s.py               git grep -lzF
        _committed_files_containing()

`cmd_changed()` is the one with a verdict behind it.  Its `model/` + `.py`
filter dropped both fragments of a spaced name and every quoted name, so a
commit that changed the sound model printed "(none -- this commit does not
change the sound; no report needed)" and exited 0.  Unfixed, on the fixture
below -- nine sound-model files changed -- it listed one, `model/plain.py`.
Its listing is also the one place a name reaches `print`, and the repair
carries a line for that: `os.fsdecode` keeps a byte that is not UTF-8 as a
lone surrogate, which `print` refuses on a strict stdout
(`UnicodeEncodeError`; measured on a pipe and under capsys, 2026-11-29).  That
crash was unreachable before, because the quoted name never passed the filter;
the name is now shown as `\\xNN`, the form git C-quotes it in.

Each control builds ONE throwaway repository whose names ARE the inputs, so
every reader meets them from git itself rather than from a mock of it, and
asserts the reader returns every name once, whole, compared AS BYTES against
what the filesystem holds -- which is asserted before any reader runs, because
a filesystem that cannot hold a name would make its control vacuous, not green.
(A filesystem that refuses non-UTF-8 names fails here loudly rather than
skipping: measured 2026-11-29, a ZFS dataset refused `a\\xffb.py` with
`OSError` errno 84, and tmpfs held it.)

Two further names keep the repair honest (rule 8, the input that defeats the
fix that looks sufficient): `a\\rb.py` and `a\\xffb.py` defeat `-z` +
`text=True` + `split("\\0")`, because universal newlines rewrite CR to LF and
the strict UTF-8 decode raises.  Only bytes + `-z` + a NUL split +
`os.fsdecode` passes.  `test_the_fixture_defeats_a_text_mode_nul_split` is the
controls' own control, measured on all three commands: it keeps those two
inputs in the fixture, so trimming them until a regression to `text=True` goes
green turns this file red instead.  (`-lz` keeps `-l` on purpose: `-z` alone
does not imply it for `git grep` -- measured, the output is then
`line\\0path\\0` pairs.)

WRONG-THEN-RIGHT (2026-11-29, against fb0dbc22, git 2.43.0): 3 of 3 RED on
the unfixed readers, 4 of 4 green after the three edits.  The own control
passes both times, as it must: it measures git and the fixture, not a reader.
What each unfixed reader returned on the fixture:

  cmd_changed()                     nine sound-model files changed, one
                                    listed, `model/plain.py`; with the spaced
                                    file alone, "(none -- this commit does not
                                    change the sound; no report needed)", exit 0
  both _committed_files_containing  14 tokens for 11 files, two of them files
                                    on disk: `docs/a` + `b.py`, `docs/sub` +
                                    `dir/inner.py`, six C-quoted strings

Wrong before it was right, inside this file: this docstring counted eight
sound-model files; the fixture holds nine (two torn, six C-quoted, one plain),
counted by running it.  And the listing line in `cmd_changed()` is guarded,
not assumed: with the reader fixed and `print("   ", f)` put back, the
control above is RED with `UnicodeEncodeError` at that line.

THE REFUSAL OF THE SAME READER (#2254) is controlled here too, because it is
the same harness.  `cmd_changed()` read only stdout, and `git diff` exits
non-zero with EMPTY stdout for a ref it cannot resolve, so `--changed
nosuchref` printed "(none -- this commit does not change the sound; no report
needed)" and exited 0 -- an unknown in the place where a result belongs.  Now
git's stderr is printed, a REFUSED line follows, exit 2.  START RED
(2026-11-29, against a69a4299, git 2.43.0): 5 refusal controls RED -- four at
`assert 0 == 2` with "(none --" in the captured output (`nosuchref`, the
empty ref, outside a repository, `--cached`), the fifth with
`UnicodeEncodeError` at the header's `print` of a non-UTF-8 ref -- and the
two positive controls plus the #2250 control green both times.  Each refusal
control asserts the REASON, not merely a non-zero: git's own line must be in
the output and the directory is asserted to be (or not to be) a repository
first, so a control cannot pass for another control's reason.

The input that defeats a returncode check alone (rule 8) is a ref git reads
as an OPTION: `--cached` exits 0 with empty stdout and would still have said
"(none --".  `--end-of-options` is in the command for it, and its control
asserts against git that the adversary is real.  Wrong before it was right,
twice: #2254 supposed a non-git directory gives exit 128 and `fatal: not a
git repository`; measured, it is 129 with `warning: Not a git repository`
and the whole usage text, and 1 with `error: Could not access '<ref>'` once
`--end-of-options` is in the command -- so that control was re-anchored to
git's own line rather than a message text.  And `--changed --cached` never
reaches the function: argparse refuses the space form itself; `--changed=--cached`
does.

Named apart from `tools/test_git_path_lists.py` (#2246, the `splitlines()`
readers) and `tools/test_git_path_lists_split.py` (#2244, the `ls-files` /
`ls-tree` `.split()` readers): the three files must not collide in a merge.
"""
from __future__ import annotations

import codecs
import locale
import os
import pathlib
import subprocess
import sys

import pytest

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
for _p in (HERE, ROOT / "model"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))
import sound_report as sr                               # noqa: E402
import test_i2s_transcript as tit                       # noqa: E402
import test_score_m5a_i2s as tm5a                       # noqa: E402

PLAIN = b"plain.py"
SPACED = b"a b.py"
SPACED_DIR = b"sub dir/inner.py"
#: Names git C-quotes without `-z`; a space survives even a line reader.
QUOTE_LIKE = [PLAIN, SPACED, SPACED_DIR, b'c"d.py', b"e\nf.py", b"g\th.py",
              "caf\u00e9.py".encode()]
#: Names that defeat `-z` + `text=True` + `split("\0")`: CR is rewritten to LF
#: by universal newlines, and the strict UTF-8 decode raises on `\xff`.
TEXT_MODE_DEFEATS = [b"a\rb.py", b"a\xffb.py"]
NON_UTF8 = b"a\xffb.py"
ODD = QUOTE_LIKE + TEXT_MODE_DEFEATS

BASE = b"x = 1\n"
#: Changed content: holds the line each grep reader looks for.
CHANGED = ("verify_synth_top: M5A path verified from SPI pins through the "
           "production voice and I2S pins\n"
           "verify_synth_top: simulator backend verilator\n"
           "x = 2\n").encode()
#: Changed too, and listed by `git diff`: no reader may keep them.
OUTSIDE = [b"README", b"tools/plain.py"]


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


def _names(odd: list[bytes]) -> tuple[list[bytes], list[bytes]]:
    """The same odd names under each reader's scope: `cmd_changed()` reads
    `model/`, the two grep readers `docs` and `fpga/reports`."""
    model = [b"model/" + n for n in odd]
    committed = [b"docs/" + n for n in odd] + [b"fpga/reports/" + n for n in (PLAIN, SPACED)]
    return model, committed


def _odd_repo(path: pathlib.Path, odd: list[bytes] = ODD) -> tuple[pathlib.Path, str]:
    """A throwaway repository at `path`: every name under `odd` in both scopes,
    plus `OUTSIDE`, tracked and committed as BASE, then every one changed in
    the working tree to CHANGED -- so `git diff --name-only <base>` lists
    exactly these files, and `git grep` finds its line in every committed one.
    Returns the repository and the base rev."""
    path.mkdir(parents=True)
    _git(path, "init", "-q", "-b", "main")
    for k, v in (("user.email", "control@example.com"), ("user.name", "control"),
                 ("commit.gpgsign", "false"), ("core.quotePath", "true")):
        _git(path, "config", k, v)
    model, committed = _names(odd)
    files = model + committed + OUTSIDE
    for rel in files:
        _write(path, rel, BASE)
    _git(path, "add", "-f", "-A")
    _git(path, "commit", "-q", "-m", "odd names")
    base = _git(path, "rev-parse", "HEAD").decode().strip()
    for rel in files:
        _write(path, rel, CHANGED)
    assert _on_disk(path) == set(files), "the filesystem did not hold the odd names"
    return path, base


def _diff(base: str) -> list[str]:
    return ["diff", "--name-only", "-z", base, "--"]


def _grep(*match: str) -> list[str]:
    return ["grep", "-lz", *match, "--", "docs", "fpga/reports"]


# ------------------------------------------------------ model/sound_report.py

def test_sound_report_cmd_changed_lists_every_changed_model_file_once_whole(
        tmp_path, monkeypatch, capsys):
    """THE control (#2250).  Unfixed, `git diff --name-only` + `.split()` tore
    `model/a b.py` and `model/sub dir/inner.py` into four fragments and
    C-quoted six more; the `model/` + `.py` filter dropped every one, so one
    of nine sound-model files was listed -- and with a spaced file alone,
    "(none -- this commit does not change the sound; no report needed)",
    exit 0."""
    repo, base = _odd_repo(tmp_path / "odd")
    monkeypatch.chdir(repo)
    assert sr.cmd_changed(base) == 0
    out = capsys.readouterr().out
    for rel in _names(ODD)[0]:
        shown = r"model/a\xffb.py" if rel == b"model/" + NON_UTF8 else os.fsdecode(rel)
        assert out.count(shown) == 1, (rel, shown, out)
    assert "(none --" not in out, out
    for rel in OUTSIDE:
        assert os.fsdecode(rel) not in out, (rel, out)


# ------------------------------- model/sound_report.py, the refusal (#2254)

def _plain_repo(path: pathlib.Path) -> str:
    """A throwaway repository at `path` with one commit and no odd names:
    `model/fixed.py`, a sound-model file the report maps to LADDER, and
    `README`, which is not one.  Returns the base rev.  `git diff <base> --`
    compares the base to the working tree, so a caller changes what it needs
    and does not commit."""
    path.mkdir(parents=True)
    _git(path, "init", "-q", "-b", "main")
    for k, v in (("user.email", "control@example.com"), ("user.name", "control"),
                 ("commit.gpgsign", "false")):
        _git(path, "config", k, v)
    for rel in (b"model/fixed.py", b"README"):
        _write(path, rel, BASE)
    _git(path, "add", "-f", "-A")
    _git(path, "commit", "-q", "-m", "base")
    return _git(path, "rev-parse", "HEAD").decode().strip()


def _is_git_repo(path: pathlib.Path) -> bool:
    r = subprocess.run(["git", "-C", str(path), "rev-parse", "--is-inside-work-tree"],
                       capture_output=True)
    return r.returncode == 0 and r.stdout.strip() == b"true"


def _assert_refused(out: str, rc: int) -> None:
    """A refusal and nothing else: exit 2 (this module's REFUSED code), git's
    message, and neither half of the false verdict nor the header that
    promises a list."""
    assert rc == 2, (rc, out)
    assert "REFUSED" in out, out
    assert "(none --" not in out, out
    assert "no report needed" not in out, out
    assert "sound-model files changed against" not in out, out


@pytest.mark.parametrize("ref", ["nosuchref", ""])
def test_cmd_changed_refuses_a_ref_git_cannot_resolve(tmp_path, monkeypatch, capsys, ref):
    """THE control (#2254).  Unfixed, `git diff --name-only <ref> --` exited
    128 with EMPTY stdout for a ref it cannot resolve and `cmd_changed` read
    only stdout, so `--changed nosuchref` printed "(none -- this commit does
    not change the sound; no report needed)" and returned 0.  An empty ref is
    the same exit.  The control asserts the REASON, not merely a non-zero:
    git's own `fatal: bad revision` line must be in the output, so a refusal
    for another reason (a directory that is not a repository) cannot pass it.
    The first two asserts are git, not this repository's code: the exit
    status and the empty stdout the issue is about."""
    repo = tmp_path / "repo"
    _plain_repo(repo)
    monkeypatch.chdir(repo)
    assert _is_git_repo(repo), "not a repository: this control would pass for the wrong reason"
    git = subprocess.run(["git", "diff", "--name-only", "-z", "--end-of-options", ref, "--"],
                         capture_output=True)
    assert (git.returncode, git.stdout) == (128, b""), (git.returncode, git.stdout, git.stderr)
    assert b"bad revision" in git.stderr, git.stderr
    rc = sr.cmd_changed(ref)
    out = capsys.readouterr().out
    _assert_refused(out, rc)
    assert git.stderr.decode().strip() in out, out


def test_cmd_changed_refuses_outside_a_git_repository(tmp_path, monkeypatch, capsys):
    """Measured on git 2.43.0, and different from what #2254 supposed (exit
    128, `fatal: not a git repository`): outside a repository `git diff` exits
    129 with `warning: Not a git repository` and its whole usage text, and
    with `--end-of-options` in the command it exits 1 with `error: Could not
    access '<ref>'` -- for every ref tried.  All are non-zero with EMPTY
    stdout, so all refuse.  The control asserts THAT, and that git's own line
    is carried, not a message text that depends on git's mode (wrong before
    it was right: this first asserted the warning, measured without
    `--end-of-options`, and went red on the shipped command).  The ref is
    HEAD, which resolves anywhere there IS a repository, and the directory is
    asserted not to be one before `cmd_changed` runs, so this cannot pass for
    the bad-revision reason."""
    nongit = tmp_path / "nongit"
    nongit.mkdir()
    monkeypatch.chdir(nongit)
    assert not _is_git_repo(nongit), ("inside a repository: the non-git "
                                      "control would test nothing")
    git = subprocess.run(["git", "diff", "--name-only", "-z",
                          "--end-of-options", "HEAD", "--"],
                         capture_output=True)
    assert git.returncode != 0 and git.stdout == b"" and git.stderr, (
        git.returncode, git.stdout, git.stderr)
    rc = sr.cmd_changed("HEAD")
    out = capsys.readouterr().out
    _assert_refused(out, rc)
    assert git.stderr.decode().strip() in out, out
    assert f"exited {git.returncode}" in out, out


def test_cmd_changed_refuses_a_ref_git_would_read_as_an_option(tmp_path, monkeypatch, capsys):
    """The input that defeats a returncode check alone (rule 8), measured on
    git 2.43.0: `git diff --name-only -z --cached --` never resolves a ref.
    It exits 0 with EMPTY stdout when nothing is staged, so a fix that only
    checked the exit status would still print "(none -- this commit does not
    change the sound)" here; with a sound-model file staged it lists that
    file -- the index against HEAD, a different question -- under the header
    "changed against --cached".  `--end-of-options` makes git read the next
    argument as a revision, and it then refuses.  From the command line this
    reaches the function as `--changed=--cached` or `--changed=--stat`;
    argparse itself refuses the space form, `--changed --cached`.  The first
    asserts keep the adversary real: they check git, not this repository's
    code, and go red if a git stops treating `--cached` as an option here."""
    repo = tmp_path / "repo"
    _plain_repo(repo)
    monkeypatch.chdir(repo)
    assert _is_git_repo(repo)
    plain = subprocess.run(["git", "diff", "--name-only", "-z", "--cached", "--"],
                           capture_output=True)
    assert (plain.returncode, plain.stdout) == (0, b""), (
        plain.returncode, plain.stdout, plain.stderr)
    rc = sr.cmd_changed("--cached")
    out = capsys.readouterr().out
    _assert_refused(out, rc)
    assert "bad revision" in out and "--cached" in out, out


def test_cmd_changed_refusal_survives_a_ref_that_is_not_utf8(tmp_path, monkeypatch, capsys):
    """A ref that reached argv as a byte that is not UTF-8 is a lone surrogate
    (`\\udcff` for `\\xff`) and git echoes it raw in `fatal: bad revision`.  A
    strict decode of that stderr raises at the `print`, which is the traceback
    #2254 rejected in place of git's message.  The refusal must print, with
    the byte shown as `\\xff`."""
    repo = tmp_path / "repo"
    _plain_repo(repo)
    monkeypatch.chdir(repo)
    assert _is_git_repo(repo)
    rc = sr.cmd_changed("\udcff")
    out = capsys.readouterr().out
    _assert_refused(out, rc)
    assert "bad revision" in out, out
    assert "\\xff" in out, out


def test_cmd_changed_still_reports_a_valid_ref_with_no_sound_change(
        tmp_path, monkeypatch, capsys):
    """Positive control: the refusal must not turn a real "nothing changed"
    into one.  Only `README` differs from the base.  The range form is here
    because `--end-of-options` must not break a ref git reads as two."""
    repo = tmp_path / "repo"
    base = _plain_repo(repo)
    _write(repo, b"README", CHANGED)
    monkeypatch.chdir(repo)
    assert _is_git_repo(repo)
    for ref in (base, f"{base}..HEAD"):
        rc = sr.cmd_changed(ref)
        out = capsys.readouterr().out
        assert rc == 0, (ref, rc, out)
        assert "(none --" in out and "no report needed" in out, (ref, out)
        assert "REFUSED" not in out, (ref, out)


def test_cmd_changed_still_lists_a_changed_sound_model_file(tmp_path, monkeypatch, capsys):
    """Positive control: a changed `model/*.py` is still listed, with the
    voice it could move."""
    repo = tmp_path / "repo"
    base = _plain_repo(repo)
    _write(repo, b"model/fixed.py", CHANGED)
    monkeypatch.chdir(repo)
    assert _is_git_repo(repo)
    rc = sr.cmd_changed(base)
    out = capsys.readouterr().out
    assert rc == 0, (rc, out)
    assert out.count("model/fixed.py") == 1, out
    assert "(none --" not in out, out
    assert "REFUSED" not in out, out
    assert "LADDER" in out, out


# ------------------------------------------- the two `git grep -l` test readers

def test_i2s_transcript_reader_lists_each_committed_file_once_whole(tmp_path):
    """`git grep -l -e SIMULATOR_LINE -- docs fpga/reports` + `.split()`
    returned fourteen tokens for eleven files, two of them files on disk:
    `docs/a` and `b.py` for `docs/a b.py`, and git's C-quoted strings for the
    rest.  Every transcript left the set, and the first name that was not a
    file raised FileNotFoundError in `read_text` before any transcript was
    validated."""
    repo, _base = _odd_repo(tmp_path / "odd")
    got = sorted(os.fsencode(rel) for rel in
                 tit._committed_files_containing(repo, "-e", tit.SIMULATOR_LINE))
    assert got == sorted(_names(ODD)[1]), got


def test_score_m5a_i2s_reader_lists_each_committed_file_once_whole(tmp_path):
    """The same reader behind a fixed string: `git grep -lF VERIFIED_LINE --
    docs fpga/reports` + `.split()`, feeding a loop that binds each run to
    its own WAV digest."""
    repo, _base = _odd_repo(tmp_path / "odd")
    got = sorted(os.fsencode(rel) for rel in
                 tm5a._committed_files_containing(repo, "-F", tm5a.VERIFIED_LINE))
    assert got == sorted(_names(ODD)[1]), got


# ------------------------------------------------------- the controls' own control

def test_the_fixture_defeats_a_text_mode_nul_split(tmp_path):
    """`-z` + `text=True` + `split("\\0")` passes the space and quote names, so
    without this test the CR and `\\xff` inputs above could be trimmed until a
    regression to `text=True` read green.  Measured on all three commands.
    CR: rewritten to LF, so `a\\rb.py` comes back as `a\\nb.py`, a name the
    repository does not hold.  `\\xff`: the decode raises."""
    commands = [_diff, lambda base: _grep("-e", tit.SIMULATOR_LINE),
                lambda base: _grep("-F", tm5a.VERIFIED_LINE)]
    cr_only, base = _odd_repo(tmp_path / "cr", QUOTE_LIKE + TEXT_MODE_DEFEATS[:1])
    assert b"docs/a\nb.py" not in _on_disk(cr_only)
    for command in commands:
        seen = [os.fsencode(p) for p in subprocess.run(
            ["git", "-C", str(cr_only), *command(base)],
            capture_output=True, text=True, check=True).stdout.split("\0") if p]
        assert b"docs/a\rb.py" not in seen, seen
        assert seen.count(b"docs/a\nb.py") == 1, seen
    if codecs.lookup(locale.getpreferredencoding(False)).name != "utf-8":
        pytest.skip("the text pipe is not UTF-8 here, so the \\xff input does not raise")
    odd, base = _odd_repo(tmp_path / "odd")
    for command in commands:
        with pytest.raises(UnicodeDecodeError):
            subprocess.run(["git", "-C", str(odd), *command(base)],
                           capture_output=True, text=True, check=True)
