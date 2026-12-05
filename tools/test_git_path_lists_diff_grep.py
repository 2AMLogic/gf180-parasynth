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
(A filesystem that refuses non-UTF-8 names -- measured 2026-11-29: a
`utf8only=on` ZFS dataset refused `a\\xffb.py` with `OSError` errno 84, as
macOS APFS does with EILSEQ, and tmpfs held it -- is PROBED once per run by
`_fs_holds_non_utf8`.  Where it cannot hold the name the fixture drops that
one name, the controls still run on every valid-UTF-8 odd name, and the
`\\xff` assertions SKIP visibly rather than fail at fixture setup or pass
vacuously.)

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

Named apart from `tools/test_git_path_lists.py` (#2246, the `splitlines()`
readers) and `tools/test_git_path_lists_split.py` (#2244, the `ls-files` /
`ls-tree` `.split()` readers): the three files must not collide in a merge.
"""
from __future__ import annotations

import codecs
import errno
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
CR_NAME = b"a\rb.py"


def _fs_holds_non_utf8(directory: pathlib.Path) -> bool:
    """Whether the filesystem under `directory` can create `NON_UTF8`.  Only
    the refusals a UTF-8-enforcing filesystem gives (EILSEQ, EINVAL) answer
    False; any other OSError is a real fault and propagates."""
    directory.mkdir(parents=True, exist_ok=True)
    probe = os.path.join(os.fsencode(directory), NON_UTF8)
    try:
        with open(probe, "wb") as f:
            f.write(b"")
    except OSError as e:
        if e.errno in (errno.EILSEQ, errno.EINVAL):
            return False
        raise
    os.unlink(probe)
    return True


def _odd_names(tmp_path: pathlib.Path) -> list[bytes]:
    """The odd names this filesystem can hold: always `QUOTE_LIKE` + CR, and
    `NON_UTF8` too where `tmp_path` accepts it."""
    odd = QUOTE_LIKE + [CR_NAME]
    return odd + [NON_UTF8] if _fs_holds_non_utf8(tmp_path / "probe") else odd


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


def _odd_repo(path: pathlib.Path, odd: list[bytes]) -> tuple[pathlib.Path, str]:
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
    odd = _odd_names(tmp_path)
    repo, base = _odd_repo(tmp_path / "odd", odd)
    monkeypatch.chdir(repo)
    assert sr.cmd_changed(base) == 0
    out = capsys.readouterr().out
    for rel in _names(odd)[0]:
        shown = r"model/a\xffb.py" if rel == b"model/" + NON_UTF8 else os.fsdecode(rel)
        assert out.count(shown) == 1, (rel, shown, out)
    assert "(none --" not in out, out
    for rel in OUTSIDE:
        assert os.fsdecode(rel) not in out, (rel, out)


# ------------------------------------------- the two `git grep -l` test readers

def test_i2s_transcript_reader_lists_each_committed_file_once_whole(tmp_path):
    """`git grep -l -e SIMULATOR_LINE -- docs fpga/reports` + `.split()`
    returned fourteen tokens for eleven files, two of them files on disk:
    `docs/a` and `b.py` for `docs/a b.py`, and git's C-quoted strings for the
    rest.  Every transcript left the set, and the first name that was not a
    file raised FileNotFoundError in `read_text` before any transcript was
    validated."""
    odd = _odd_names(tmp_path)
    repo, _base = _odd_repo(tmp_path / "odd", odd)
    got = sorted(os.fsencode(rel) for rel in
                 tit._committed_files_containing(repo, "-e", tit.SIMULATOR_LINE))
    assert got == sorted(_names(odd)[1]), got


def test_score_m5a_i2s_reader_lists_each_committed_file_once_whole(tmp_path):
    """The same reader behind a fixed string: `git grep -lF VERIFIED_LINE --
    docs fpga/reports` + `.split()`, feeding a loop that binds each run to
    its own WAV digest."""
    odd = _odd_names(tmp_path)
    repo, _base = _odd_repo(tmp_path / "odd", odd)
    got = sorted(os.fsencode(rel) for rel in
                 tm5a._committed_files_containing(repo, "-F", tm5a.VERIFIED_LINE))
    assert got == sorted(_names(odd)[1]), got


def test_non_utf8_name_is_exercised(tmp_path):
    """The `\\xff` name is in the fixture wherever the filesystem can hold
    it, and its absence is a visible skip, never a silent drop."""
    if not _fs_holds_non_utf8(tmp_path / "probe"):
        pytest.skip("this filesystem refuses non-UTF-8 names (utf8only ZFS / APFS)")
    assert NON_UTF8 in _odd_names(tmp_path)


# ------------------------------------------------------- the controls' own control

def test_the_fixture_defeats_a_text_mode_nul_split(tmp_path):
    """`-z` + `text=True` + `split("\\0")` passes the space and quote names, so
    without this test the CR and `\\xff` inputs above could be trimmed until a
    regression to `text=True` read green.  Measured on all three commands.
    CR: rewritten to LF, so `a\\rb.py` comes back as `a\\nb.py`, a name the
    repository does not hold.  `\\xff`: the decode raises."""
    commands = [_diff, lambda base: _grep("-e", tit.SIMULATOR_LINE),
                lambda base: _grep("-F", tm5a.VERIFIED_LINE)]
    cr_only, base = _odd_repo(tmp_path / "cr", QUOTE_LIKE + [CR_NAME])
    assert b"docs/a\nb.py" not in _on_disk(cr_only)
    for command in commands:
        seen = [os.fsencode(p) for p in subprocess.run(
            ["git", "-C", str(cr_only), *command(base)],
            capture_output=True, text=True, check=True).stdout.split("\0") if p]
        assert b"docs/a\rb.py" not in seen, seen
        assert seen.count(b"docs/a\nb.py") == 1, seen
    if codecs.lookup(locale.getpreferredencoding(False)).name != "utf-8":
        pytest.skip("the text pipe is not UTF-8 here, so the \\xff input does not raise")
    if not _fs_holds_non_utf8(tmp_path / "probe"):
        pytest.skip("this filesystem refuses non-UTF-8 names, so the \\xff half cannot run")
    odd, base = _odd_repo(tmp_path / "odd", QUOTE_LIKE + TEXT_MODE_DEFEATS)
    for command in commands:
        with pytest.raises(UnicodeDecodeError):
            subprocess.run(["git", "-C", str(odd), *command(base)],
                           capture_output=True, text=True, check=True)
