"""Controls for the claim-to-evidence checker.

A checker's only failure mode that matters is a false green -- `tools/run_all.py`
has its own suite for the same reason. So these are mostly injected defects: a
claim pointing at a test that does not exist, a claim whose backing test fails,
a tracked-defect claim whose defect has been fixed. Each must turn something
red, and the three colours must stay distinct.

THE FIXTURES ARE REAL. The backing tests are a real module that a real pytest
subprocess really collects and runs, written under `build/` (gitignored) so the
nodeids are repo-relative exactly as a marker's would be. Asserting against a
mocked pytest would test our idea of pytest rather than pytest -- which is
mechanism 3 in docs/failure-modes.md, the verified artefact not being the
shipped one.
"""
from __future__ import annotations

import os
import pathlib
import shutil
import sys
import tempfile

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import check_doc_claims as cdc                                      # noqa: E402

ROOT = cdc.ROOT

# Backing tests for the fixture documents. One of each outcome the verdict
# table in docs/claim-markers.md has a row for.
FIXTURE_MODULE = '''\
import pytest


def test_fixture_passes():
    assert True


def test_fixture_fails():
    assert False, "this fixture fails on purpose -- it is a control"


@pytest.mark.skip(reason="fixture: apparatus deliberately unavailable")
def test_fixture_is_skipped():
    assert True


@pytest.mark.xfail(reason="fixture: a tracked defect", strict=False)
def test_fixture_xfails():
    assert False


@pytest.mark.parametrize("n", [1, 2, 3])
def test_fixture_is_parametrised(n):
    assert n > 0
'''


@pytest.fixture(scope="module")
def fixtures():
    """A directory under the repo root holding the backing test module.

    Under the ROOT because a marker's nodeid is repo-relative and pytest is
    invoked from the ROOT; a tmp_path outside the tree could not be named by
    one. Under `build/`, which is gitignored, so it cannot be committed by
    accident.
    """
    base = ROOT / "build"
    base.mkdir(exist_ok=True)
    d = pathlib.Path(tempfile.mkdtemp(prefix="claim-fixtures-", dir=base))
    (d / "test_claim_fixture_backing.py").write_text(FIXTURE_MODULE)
    try:
        yield d
    finally:
        shutil.rmtree(d, ignore_errors=True)


def write_doc(d: pathlib.Path, markers: dict[str, str]) -> pathlib.Path:
    """A fixture document: one prose line plus one marker per entry."""
    lines: list[str] = ["# fixture document", ""]
    for label, body in markers.items():
        lines += [f"The claim called {label}.", f"<!-- claim: {body} note={label} -->", ""]
    p = d / "doc.md"
    p.write_text("\n".join(lines))
    return p


def verdicts(doc: pathlib.Path) -> dict[str, cdc.Claim]:
    """Run the real checker over one document, keyed by each claim's note=."""
    out: dict[str, cdc.Claim] = {}
    for c in cdc.check([doc], sys.executable):
        key = c.attrs.get("note") or f"unlabelled-{c.line}"
        out[key] = c
    return out


# --------------------------------------------------------------------------
# test= claims. One checker run covers every row of the verdict table; each
# named case below asserts one row, so a regression names itself.
# --------------------------------------------------------------------------

@pytest.fixture(scope="module")
def claim_verdicts(fixtures):
    rel = (fixtures / "test_claim_fixture_backing.py").relative_to(ROOT).as_posix()
    doc = write_doc(fixtures, {
        "passing":        f"test={rel}::test_fixture_passes",
        "failing":        f"test={rel}::test_fixture_fails",
        "missing-file":   "test=tools/test_no_such_file_exists.py::test_x",
        "missing-node":   f"test={rel}::test_fixture_does_not_exist",
        "skipped":        f"test={rel}::test_fixture_is_skipped",
        "xfailed":        f"test={rel}::test_fixture_xfails",
        "parametrised":   f"test={rel}::test_fixture_is_parametrised",
        "defect-firing":  f"test={rel}::test_fixture_fails expect=fail",
        "defect-fixed":   f"test={rel}::test_fixture_passes expect=fail",
        "defect-xfailed": f"test={rel}::test_fixture_xfails expect=fail",
        "defect-skipped": f"test={rel}::test_fixture_is_skipped expect=fail",
    })
    return verdicts(doc)


def test_a_claim_backed_by_a_passing_test_is_ok(claim_verdicts):
    c = claim_verdicts["passing"]
    assert c.status == cdc.OK, c.detail
    assert "passed" in c.detail


def test_a_claim_whose_backing_test_fails_is_stale(claim_verdicts):
    """The headline case: the prose says a thing works and the tree disagrees."""
    c = claim_verdicts["failing"]
    assert c.status == cdc.STALE, c.detail
    assert "expects it to pass" in c.detail


def test_a_claim_naming_a_test_that_does_not_exist_is_refused(claim_verdicts):
    """REFUSED, not STALE. A deleted test file is not evidence the claim is
    false -- it is the absence of any evidence, and the two must not be
    reported in the same voice."""
    c = claim_verdicts["missing-file"]
    assert c.status == cdc.REFUSED, c.detail
    assert "does not exist" in c.detail


def test_a_nodeid_pytest_cannot_collect_is_refused_and_does_not_poison_the_rest(
        claim_verdicts):
    """pytest resolves every argument before running ANY of them, so one bad
    nodeid would make the whole invocation a usage error. The checker collects
    first for exactly this reason; if it stopped doing so, the claims below
    would all go REFUSED together and the repository would look broken."""
    assert claim_verdicts["missing-node"].status == cdc.REFUSED
    assert "does not collect" in claim_verdicts["missing-node"].detail
    assert claim_verdicts["passing"].status == cdc.OK


def test_a_skipped_test_backs_nothing(claim_verdicts):
    """The decision the issue asked to be made explicitly, both polarities.

    A skipped check looks exactly like a passing one. If a skip could back a
    claim, an apparatus that refused to run would silently certify every
    sentence citing it.
    """
    for key in ("skipped", "defect-skipped"):
        c = claim_verdicts[key]
        assert c.status == cdc.REFUSED, (key, c.detail)
        assert "did not run" in c.detail


def test_an_xfailed_test_backs_a_tracked_defect_and_contradicts_a_plain_claim(
        claim_verdicts):
    assert claim_verdicts["xfailed"].status == cdc.STALE
    assert claim_verdicts["defect-xfailed"].status == cdc.OK


def test_a_tracked_defect_claim_is_backed_by_a_failing_test(claim_verdicts):
    c = claim_verdicts["defect-firing"]
    assert c.status == cdc.OK, c.detail
    assert "failed" in c.detail


def test_a_tracked_defect_that_now_passes_is_stale(claim_verdicts):
    """"Passing-when-cited-as-failing" -- the case in this issue's title, and
    the one a checker that only ran tests for green would miss entirely."""
    c = claim_verdicts["defect-fixed"]
    assert c.status == cdc.STALE, c.detail
    assert "expects it to fail" in c.detail


def test_a_parametrised_nodeid_is_backed_only_if_every_case_ran(claim_verdicts):
    c = claim_verdicts["parametrised"]
    assert c.status == cdc.OK, c.detail
    assert "3 cases" in c.detail


# --------------------------------------------------------------------------
# grep= / absent=
# --------------------------------------------------------------------------

def test_grep_and_absent_claims_read_the_real_tree(fixtures):
    v = verdicts(write_doc(fixtures, {
        "present":  'grep="^srccheck:" in=fpga/Makefile',
        "gone":     'grep="a string that is certainly not in this makefile" in=fpga/Makefile',
        "still-absent": 'absent="zzz[q]qq_absent_symbol" in=tools/*.py',
        "now-done": 'absent="^def main" in=tools/check_doc_claims.py',
    }))
    assert v["present"].status == cdc.OK, v["present"].detail
    assert v["gone"].status == cdc.STALE, v["gone"].detail
    assert v["still-absent"].status == cdc.OK, v["still-absent"].detail
    # The motivating case: a "not yet" line whose thing now exists.
    assert v["now-done"].status == cdc.STALE, v["now-done"].detail
    assert "now EXISTS" in v["now-done"].detail


def test_a_glob_into_a_directory_that_does_not_exist_is_refused(fixtures):
    """The guard against the false green an `absent=` claim invites: a typo'd
    path matches nothing, and "nothing matched" is indistinguishable from a
    genuine absence unless the directory is known to exist."""
    v = verdicts(write_doc(fixtures, {
        "typo-absent": 'absent="anything" in=tolos/*.py',
        "typo-grep":   'grep="anything" in=tolos/*.py',
        "escape":      'grep="anything" in=/etc/*.conf',
    }))
    assert all(c.status == cdc.REFUSED for c in v.values()), {k: c.detail for k, c in v.items()}
    assert "does not exist" in v["typo-absent"].detail
    assert "repo-relative" in v["escape"].detail


def test_a_glob_matching_zero_files_is_refused_for_both_polarities(fixtures):
    """The directory check above is not enough: the typo can be in the FILENAME
    pattern rather than the directory, and then the base dir exists while the
    glob still matches nothing.

    `absent=` reported OK here -- a green verdict derived from reading zero
    files, which is the one outcome this tool exists to make impossible, and the
    polarity where it is least detectable: for an absence claim "nothing
    matched" and "nothing was examined" produce identical output. Both kinds
    must REFUSE identically on an empty file set.
    """
    v = verdicts(write_doc(fixtures, {
        "zero-absent": 'absent="anything" in=tools/*.pyy',
        "zero-grep":   'grep="anything" in=tools/*.pyy',
        "zero-multi":  'absent="anything" in=tools/*.pyy,docs/*.mdd',
    }))
    assert all(c.status == cdc.REFUSED for c in v.values()), {k: c.detail for k, c in v.items()}
    for k in v:
        assert "matched no files" in v[k].detail, v[k].detail


# --------------------------------------------------------------------------
# grep= uniqueness (issue #904): a pattern matching several lines cannot say
# which one it guards, and a marker that cannot say that guards nothing.
# --------------------------------------------------------------------------

def test_a_grep_pattern_matching_several_lines_is_refused(fixtures):
    """Issue #904. `check_grep()` used to stop at each file's first hit, so a
    pattern matching 40 lines of one file graded OK identically to one
    matching a single line -- the cited figure could drift onto the unrelated
    line and the marker stayed green by construction. One match in total is
    still exactly the OK case it always was, including under a glob spanning
    several files."""
    (fixtures / "u_multi_one_file.txt").write_text(
        "first\nneedle here\nneedle again\nlast\n")
    (fixtures / "u_multi_a.txt").write_text("needle in a\n")
    (fixtures / "u_multi_b.txt").write_text("needle in b\n")
    (fixtures / "u_single_c.txt").write_text("nothing to see\n")
    rel = fixtures.relative_to(ROOT).as_posix()
    v = verdicts(write_doc(fixtures, {
        "two-in-one-file":
            f'grep="needle" in={rel}/u_multi_one_file.txt',
        "one-in-each-of-two-files":
            f'grep="needle" in={rel}/u_multi_[ab].txt',
        "unique-under-a-glob":
            f'grep="needle in a" in={rel}/u_multi_[ab].txt,{rel}/u_single_c.txt',
    }))
    two = v["two-in-one-file"]
    assert two.status == cdc.REFUSED, two.detail
    assert "2 lines" in two.detail and "(+1 more)" in two.detail
    spread = v["one-in-each-of-two-files"]
    assert spread.status == cdc.REFUSED, spread.detail
    assert "(+1 more)" in spread.detail
    ok = v["unique-under-a-glob"]
    assert ok.status == cdc.OK, ok.detail
    assert "u_multi_a.txt:1" in ok.detail


def test_absent_with_several_hits_is_stale_exactly_as_before(fixtures):
    """The other polarity reads the same collected hits and keeps its old
    semantics: for a 'not yet' claim ANY hit means done, so a multi-hit
    absence stays STALE, never REFUSED -- issue #904 changed only the grep=
    grade."""
    (fixtures / "u_absent_hits.txt").write_text(
        "gone? not yet:\nstill here\nstill here too\n")
    rel = fixtures.relative_to(ROOT).as_posix()
    v = verdicts(write_doc(fixtures, {
        "absent-two-hits": f'absent="still here" in={rel}/u_absent_hits.txt',
    }))
    c = v["absent-two-hits"]
    assert c.status == cdc.STALE, c.detail
    assert "now EXISTS" in c.detail


def test_an_unreadable_target_file_is_refused(fixtures):
    """Test-plan edge: an unreadable target is 'could not examine', never
    evidence -- for grep= when nothing else matched, and for absent=
    unconditionally, since the unreadable file could be hiding exactly the
    thing claimed absent."""
    f = fixtures / "u_unreadable.txt"
    f.write_text("needle\n")
    f.chmod(0)
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        f.chmod(0o644)
        pytest.skip("running as root: file permissions are not enforceable")
    rel = fixtures.relative_to(ROOT).as_posix()
    v = verdicts(write_doc(fixtures, {
        "grep-unreadable": f'grep="needle" in={rel}/u_unreadable.txt',
        "absent-unreadable": f'absent="needle" in={rel}/u_unreadable.txt',
    }))
    assert v["grep-unreadable"].status == cdc.REFUSED, v["grep-unreadable"].detail
    assert "could not read" in v["grep-unreadable"].detail
    assert v["absent-unreadable"].status == cdc.REFUSED, v["absent-unreadable"].detail


# --------------------------------------------------------------------------
# commit=
# --------------------------------------------------------------------------

def test_a_commit_claim_checks_ancestry_not_mere_existence(fixtures):
    head = cdc.git("rev-parse", "HEAD")
    assert head, "this control needs a git checkout"
    v = verdicts(write_doc(fixtures, {
        "ancestor": f"commit={head}",
        "nonesuch": "commit=0000000000000000000000000000000000000000",
    }))
    assert v["ancestor"].status == cdc.OK
    assert "ancestor" in v["ancestor"].detail
    assert v["nonesuch"].status == cdc.STALE
    assert "not in this repository" in v["nonesuch"].detail


# --------------------------------------------------------------------------
# covers= -- "does the claim predate the file it describes"
# --------------------------------------------------------------------------

def test_a_claim_older_than_the_file_it_covers_is_stale(monkeypatch):
    """Commit-time ordering, both directions, without depending on this
    repository's actual history: the ordering is the behaviour under test."""
    times = {}
    monkeypatch.setattr(cdc, "commit_time", lambda rel: times[rel])

    def verdict(doc_t: int, cov_t: int) -> cdc.Claim:
        c = cdc.Claim(doc=ROOT / "docs" / "failure-modes.md", line=1,
                      raw="", prose="")
        c.attrs = {"covers": "Makefile"}
        times["docs/failure-modes.md"], times["Makefile"] = doc_t, cov_t
        c.ok("evidence found")
        cdc.check_covers(c)
        return c

    fresh = verdict(doc_t=2000, cov_t=1000)
    assert fresh.status == cdc.OK

    stale = verdict(doc_t=1000, cov_t=2000)
    assert stale.status == cdc.STALE
    assert "changed after this claim" in stale.detail


def test_covers_refuses_rather_than_guesses_when_it_cannot_order(monkeypatch):
    monkeypatch.setattr(cdc, "commit_time", lambda rel: 0)
    c = cdc.Claim(doc=ROOT / "docs" / "failure-modes.md", line=1, raw="", prose="")
    c.attrs = {"covers": "Makefile"}
    c.ok("evidence found")
    cdc.check_covers(c)
    assert c.status == cdc.REFUSED and "cannot order" in c.detail


def test_covers_naming_a_path_that_does_not_exist_is_refused():
    c = cdc.Claim(doc=ROOT / "docs" / "failure-modes.md", line=1, raw="", prose="")
    c.attrs = {"covers": "no/such/file.txt"}
    c.ok("evidence found")
    cdc.check_covers(c)
    assert c.status == cdc.REFUSED


def test_an_edited_document_counts_as_changed_now(monkeypatch):
    """Otherwise the gate is unsatisfiable in exactly the working tree where
    someone is fixing a stale claim: the fresh edit is uncommitted, so the
    document reads as older than everything it covers. Three unsatisfiable
    gates were written here in one day; this is the check against a fourth."""
    monkeypatch.setattr(cdc, "git",
                        lambda *a: " M docs/x.md" if a[0] == "status" else "1")
    assert cdc.commit_time("docs/x.md") > 1_700_000_000


# --------------------------------------------------------------------------
# marker syntax -- an unreadable marker is REFUSED, never silently skipped
# --------------------------------------------------------------------------

@pytest.mark.parametrize("body,fragment", [
    ("",                                   "no claim kind"),
    ("issue=42",                           "no claim kind"),
    ("test=a.py::b grep=x in=Makefile",    "more than one claim kind"),
    ("test=",                              "is empty"),
    ("tset=a.py::b",                       "no claim kind"),
    ("test=a.py::b tset=1",                "unknown key"),
    ("grep=x",                             "needs in="),
    ("absent=x",                           "needs in="),
    ("grep=x in=Makefile expect=fail",     "applies only to test="),
    ("test=a.py::b expect=maybe",          "is not pass or fail"),
    ('test="unbalanced',                   "unparseable"),
    # mechanism= (issue #135): a required-presence check, not a
    # re-derivation -- missing or unrecognised status is REFUSED exactly
    # like any other key on this marker, never silently accepted.
    ("commit=abc mechanism",               "is not key=value"),
    ("commit=abc mechanism=",              "is empty"),
    ("commit=abc mechanism=guessed",       "is not one of"),
    ("commit=abc mechanism=Measured",      "is not one of"),  # case-sensitive
])
def test_a_marker_that_cannot_be_understood_is_refused(body, fragment):
    c = cdc.Claim(doc=ROOT / "x.md", line=1, raw=body, prose="")
    cdc.validate(c)
    assert c.status == cdc.REFUSED, (body, c.detail)
    assert fragment in c.detail, (body, c.detail)


# --------------------------------------------------------------------------
# mechanism=<status> -- a measured effect and its mechanism are different
# claims (issue #135). The modifier never changes test=/grep=/absent=/commit='s
# own verdict; it only adds a required-presence check on its own value.
# --------------------------------------------------------------------------

@pytest.mark.parametrize("status", cdc.MECHANISM_STATUSES)
def test_every_closed_vocabulary_status_validates(status):
    """One case per status value, so a future edit to the closed set names
    the regression rather than silently losing coverage of one entry."""
    c = cdc.Claim(doc=ROOT / "x.md", line=1, raw=f"commit=abc mechanism={status}",
                  prose="")
    cdc.validate(c)
    assert c.status == "", c.detail
    assert c.attrs["mechanism"] == status


def test_a_mechanism_claim_with_no_status_is_refused_not_silently_accepted(fixtures):
    """The REFUSED-over-silent-pass case the issue asks for by name: a
    marker that declares `mechanism` but supplies no status must not pass
    as if the modifier were simply absent."""
    v = verdicts(write_doc(fixtures, {
        "no-status": "commit=HEAD mechanism=",
        "bad-status": "commit=HEAD mechanism=hunch",
    }))
    assert v["no-status"].status == cdc.REFUSED, v["no-status"].detail
    assert "mechanism=" in v["no-status"].detail and "empty" in v["no-status"].detail
    assert v["bad-status"].status == cdc.REFUSED, v["bad-status"].detail
    assert "hunch" in v["bad-status"].detail


def test_a_mechanism_claim_with_a_valid_status_is_checked_like_any_other_claim(fixtures):
    """mechanism= rides alongside a real kind -- here grep= -- and never
    changes that kind's own verdict; it only annotates an OK claim's detail
    with the declared status, so a reviewer reading `make claims` output
    does not have to open the document to see it."""
    v = verdicts(write_doc(fixtures, {
        "measured-and-true": 'grep="^srccheck:" in=fpga/Makefile mechanism=measured',
        "unverified-and-true": 'grep="^srccheck:" in=fpga/Makefile mechanism=unverified',
        "measured-and-false": 'grep="not in this makefile at all" in=fpga/Makefile '
                               'mechanism=measured',
    }))
    assert v["measured-and-true"].status == cdc.OK
    assert "[mechanism=measured]" in v["measured-and-true"].detail
    assert v["unverified-and-true"].status == cdc.OK
    assert "[mechanism=unverified]" in v["unverified-and-true"].detail
    # mechanism= does not rescue or interfere with the kind's own verdict: a
    # valid status on a claim whose grep= does not find its string is still
    # STALE, and the mechanism annotation is only appended to OK details.
    assert v["measured-and-false"].status == cdc.STALE
    assert "[mechanism=" not in v["measured-and-false"].detail


def test_a_marker_can_carry_a_value_with_spaces():
    c = cdc.Claim(doc=ROOT / "x.md", line=1, raw='grep="--inject SPI_ADDR7" in=Makefile',
                  prose="")
    cdc.validate(c)
    assert c.status == "" and c.value == "--inject SPI_ADDR7"


def test_a_marker_in_a_code_block_or_backticks_is_an_example_not_a_claim(tmp_path):
    """docs/claim-markers.md is nothing but examples. Without this the
    convention's own documentation would be checked as a list of assertions --
    and a checker that cannot read its own specification is not one to trust."""
    doc = tmp_path / "d.md"
    doc.write_text("\n".join([
        "A real claim.",
        "<!-- claim: commit=abc -->",
        "",
        "```markdown",
        "<!-- claim: test=not/a/real/file.py::nope -->",
        "```",
        "",
        "Inline: `<!-- claim: grep=x -->` is documentation.",
        "",
    ]))
    found = cdc.find_claims(doc)
    assert [c.raw for c in found] == ["commit=abc"]


def test_iter_claim_markers_applies_both_skip_rules_once():
    """#962: the fence and inline-backtick skip grammar exists exactly once,
    in `iter_claim_markers`, because two readers walk documents with it --
    `find_claims` and the #789 probe's `injected_state` -- and a hand copy
    in the probe had drifted (it lacked the backtick rule). Edge cases from
    the issue's test plan: a ~~~ fence, an odd backtick count before a
    marker on its own line, and an unterminated fence (everything after it
    is inside the fence, so nothing further yields)."""
    lines = [
        "<!-- claim: commit=abc -->",        # 1: a plain claim
        "~~~",                                # 2: tilde fence opens
        "<!-- claim: grep=x -->",             # 3: inside the fence
        "~~~",                                # 4: fence closes
        "`odd <!-- claim: grep=y -->",        # 5: odd backticks before the marker
        "`even` <!-- claim: grep=z -->",      # 6: balanced, so a claim
        "```",                                # 7: fence opens, never closed
        "<!-- claim: grep=w -->",             # 8: inside the unterminated fence
    ]
    found = [(i, m.group("body")) for i, _, m in cdc.iter_claim_markers(lines)]
    assert found == [(1, "commit=abc"), (6, "grep=z")]


def test_second_marker_on_one_line_is_refused_not_dropped(tmp_path):
    """#1041 control: a satisfiable marker followed by an unsatisfiable one on
    the SAME line. Before the fix the second was never parsed (`search`, not
    `finditer`): rc 0, one claim counted. It must now be counted and REFUSED,
    and the iterator both readers share must yield both."""
    doc = tmp_path / "d.md"
    doc.write_text(
        "A <!-- claim: commit=HEAD --> and B "
        "<!-- claim: grep='NO_SUCH_KEY' in=nope.json -->\n")
    assert [m.group("body") for _, _, m in
            cdc.iter_claim_markers(doc.read_text().splitlines())] == \
        ["commit=HEAD", "grep='NO_SUCH_KEY' in=nope.json"]
    got = cdc.check([doc], sys.executable)
    assert len(got) == 2
    assert got[0].status != cdc.REFUSED or "second claim marker" not in got[0].detail
    assert got[1].status == cdc.REFUSED
    assert "second claim marker" in got[1].detail
    assert got[1].where.endswith("d.md:1")


def test_second_marker_in_backticks_is_still_an_example(tmp_path):
    doc = tmp_path / "d.md"
    doc.write_text("A <!-- claim: commit=HEAD --> and `<!-- claim: grep=x -->`\n"
                   "```\nB <!-- claim: grep=y --> <!-- claim: grep=z -->\n```\n")
    assert [c.raw for c in cdc.find_claims(doc)] == ["commit=HEAD"]


def test_unclosed_opener_is_refused_not_dropped(tmp_path):
    """#1044 control: a marker whose `-->` is on a later line. Before the fix
    MARKER needed both ends on one line, so the opener matched nothing: the
    claim vanished, rc 0, beside a valid claim. It must be REFUSED, naming the
    opener's file:line, and the run must exit non-zero."""
    doc = tmp_path / "d.md"
    doc.write_text("ok <!-- claim: commit=HEAD -->\n"
                   "<!-- claim: grep='NO_SUCH_KEY'\n"
                   "     in=nope.json -->\n")
    got = cdc.check([doc], sys.executable)
    assert len(got) == 2
    assert got[1].status == cdc.REFUSED
    assert "no `-->` on its line" in got[1].detail
    assert got[1].where.endswith("d.md:2")


def test_unclosed_opener_in_fence_or_backticks_is_an_example(tmp_path):
    doc = tmp_path / "d.md"
    doc.write_text("A <!-- claim: commit=HEAD -->\n"
                   "see `<!-- claim: grep=x` here\n"
                   "```\n<!-- claim: grep=y\n```\n")
    assert [c.raw for c in cdc.find_claims(doc)] == ["commit=HEAD"]


def test_unclosed_opener_on_last_line_is_refused(tmp_path):
    doc = tmp_path / "d.md"
    doc.write_text("text\n<!-- claim: grep=x")
    got = cdc.find_claims(doc)
    assert len(got) == 1 and got[0].unclosed and got[0].line == 2


def test_markers_are_found_with_the_prose_they_back(tmp_path):
    doc = tmp_path / "d.md"
    doc.write_text("\n".join([
        "Some heading",
        "",
        "- The estimator suite exists.",
        "  <!-- claim: test=a.py::b -->",
        "Trailing form.  <!-- claim: commit=abc -->",
        "",
    ]))
    found = cdc.find_claims(doc)
    assert [c.line for c in found] == [4, 5]
    assert found[0].prose == "The estimator suite exists."
    assert found[1].prose == "Trailing form."


# --------------------------------------------------------------------------
# paragraph-splitting placement (#1033). A marker standing ALONE between two
# prose lines of one paragraph is a CommonMark HTML-block start condition and
# interrupts the paragraph, so the prose renders as two <p> elements where
# the author wrote one (measured on GitHub's renderer; the two instances were
# docs/tr808-reference.md:254 and :921). The checker refuses that placement.
# These are the guard's controls: the injected defect (mid-paragraph, bare and
# inside a list item) must turn red, and every placement the renderer measured
# safe -- trailing form, paragraph end, list-item boundaries, stacked markers
# at a paragraph end -- must stay green.
# --------------------------------------------------------------------------

def test_a_marker_between_two_prose_lines_is_refused(tmp_path):
    """The injected defect, red by construction: remove the guard and this
    claim validates as though its placement were fine."""
    doc = tmp_path / "d.md"
    doc.write_text("\n".join([
        "The paragraph's first sentence stands here.",
        "<!-- claim: commit=HEAD -->",
        "The sentence after the marker continues the same paragraph.",
    ]))
    got = cdc.check([doc], sys.executable)
    assert len(got) == 1
    assert got[0].status == cdc.REFUSED
    assert "splits its paragraph" in got[0].detail
    assert got[0].where.endswith("d.md:2")


def test_the_refusal_carries_the_rule8_disclosure(tmp_path):
    """The guard catches only the adjacent form; it must say so where the
    finding is read, not just in the documentation."""
    doc = tmp_path / "d.md"
    doc.write_text("Prose above.\n<!-- claim: commit=HEAD -->\nProse below.\n")
    got = cdc.check([doc], sys.executable)
    assert "blank line" in got[0].detail and "escapes" in got[0].detail


def test_trailing_form_is_not_a_paragraph_split(tmp_path):
    doc = tmp_path / "d.md"
    doc.write_text("\n".join([
        "The claim trails on the claim's own line. <!-- claim: commit=HEAD -->",
        "",
        "Next paragraph.",
    ]))
    got = cdc.check([doc], sys.executable)
    assert [c.status for c in got] == [cdc.OK], [c.detail for c in got]


def test_marker_at_paragraph_end_is_not_a_paragraph_split(tmp_path):
    doc = tmp_path / "d.md"
    doc.write_text("\n".join([
        "The paragraph's last sentence stands here.",
        "<!-- claim: commit=HEAD -->",
        "",
        "A later paragraph.",
    ]))
    got = cdc.check([doc], sys.executable)
    assert [c.status for c in got] == [cdc.OK], [c.detail for c in got]


def test_marker_between_prose_lines_within_one_list_item_is_refused(tmp_path):
    """The input that defeats 'exempt every indented marker': this marker is
    indented exactly like a list-item boundary one, but the prose below
    belongs to the SAME item, so the item's paragraph really is split."""
    doc = tmp_path / "d.md"
    doc.write_text("\n".join([
        "- an item whose text runs to here",
        "  <!-- claim: commit=HEAD -->",
        "  and continues on an indented line of the same item.",
    ]))
    got = cdc.check([doc], sys.executable)
    assert len(got) == 1
    assert got[0].status == cdc.REFUSED
    assert "splits its paragraph" in got[0].detail


def test_list_item_boundary_markers_are_not_a_paragraph_split(tmp_path):
    """The measured boundaries (docs/ci-segfault-2026-09-28.md:178,
    docs/pedalboard-rig.md:237 and :257): a marker at the end of one item's
    content with the next ITEM starting below it. There is no paragraph
    spanning that boundary, so there is nothing to split."""
    doc = tmp_path / "d.md"
    doc.write_text("\n".join([
        "1. **First item.** Its content ends on this line.",
        "   <!-- claim: commit=HEAD -->",
        "2. **Second item.** A numbered next item must not flag the marker.",
        "",
        "- **Bullet item.** Content again.",
        "  <!-- claim: commit=HEAD -->",
        "- **Next bullet.** Same shape, bullet flavour.",
    ]))
    got = cdc.check([doc], sys.executable)
    assert [c.status for c in got] == [cdc.OK, cdc.OK], [c.detail for c in got]


def test_stacked_markers_at_paragraph_end_are_not_a_paragraph_split(tmp_path):
    """docs/pedalboard-rig.md:28-29: two markers one after the other, then a
    blank line. The walk past the stack must judge the first marker by what
    follows the last one, or this shape false-positives."""
    doc = tmp_path / "d.md"
    doc.write_text("\n".join([
        "A paragraph's final line stands here.",
        "<!-- claim: commit=HEAD -->",
        "<!-- claim: commit=HEAD -->",
        "",
        "A later paragraph.",
    ]))
    got = cdc.check([doc], sys.executable)
    assert [c.status for c in got] == [cdc.OK, cdc.OK], [c.detail for c in got]


def test_stacked_markers_between_prose_lines_are_refused(tmp_path):
    """Two stacked markers mid-paragraph split it exactly as one does, so
    both refuse."""
    doc = tmp_path / "d.md"
    doc.write_text("\n".join([
        "First half of the paragraph stands here.",
        "<!-- claim: commit=HEAD -->",
        "<!-- claim: commit=HEAD -->",
        "Second half of the same paragraph.",
    ]))
    got = cdc.check([doc], sys.executable)
    assert [c.status for c in got] == [cdc.REFUSED, cdc.REFUSED]


def test_the_paragraph_split_refusal_is_scoped_to_markdown(tmp_path):
    """The refusal's rationale is a CommonMark HTML-block property: a
    standalone `<!--` line can interrupt a *rendered* paragraph. Nothing
    renders a Python docstring as CommonMark, so the same placement on a
    `.py` source file would make the guard refuse with a reason that cannot
    be true -- a refusal that answers where it cannot. Scoping it to `.md`
    leaves docstring markers placement-unchecked by the machine; where one
    is deliberate it is hand-covered (tools/test_promoted_bands.py covers
    the marker in model/promoted_measures.py, whose grep backer still has to
    match). PR #1065's review found the unscoped guard refusing exactly that
    docstring marker."""
    doc = tmp_path / "d.py"
    doc.write_text("\n".join([
        "The docstring's first sentence stands here.",
        "<!-- claim: commit=HEAD -->",
        "The sentence after the marker continues it.",
    ]))
    got = cdc.check([doc], sys.executable)
    assert len(got) == 1
    assert not got[0].splits_paragraph
    assert got[0].status == cdc.OK, got[0].detail


# --------------------------------------------------------------------------
# the exit-code contract, which is what `make verify` actually reads
# --------------------------------------------------------------------------

def test_exit_codes_keep_stale_refused_and_clean_distinct(fixtures):
    """0 / 1 / 2, and 2 means no evidence rather than no problem."""
    import subprocess
    rel = (fixtures / "test_claim_fixture_backing.py").relative_to(ROOT).as_posix()

    def run(markers: dict[str, str]) -> int:
        doc = write_doc(fixtures, markers)
        return subprocess.run([sys.executable, str(ROOT / "tools" / "check_doc_claims.py"),
                               str(doc), "--quiet"],
                              cwd=ROOT, capture_output=True, text=True).returncode

    assert run({"a": f"test={rel}::test_fixture_passes"}) == 0
    assert run({"a": f"test={rel}::test_fixture_fails"}) == 1
    assert run({"a": f"test={rel}::test_fixture_is_skipped"}) == 2
    # A stale finding outranks a refusal: it is the actionable one. Both red.
    assert run({"a": f"test={rel}::test_fixture_fails",
                "b": f"test={rel}::test_fixture_is_skipped"}) == 1


def test_a_document_with_no_markers_at_all_is_refused_not_passed(fixtures):
    """A checker with nothing to check must not report a clean bill of health.
    That is the same shape as a check that cannot run looking like one that
    passed, which `tools/check_workflows.py` exists to prevent one level up."""
    import subprocess
    doc = fixtures / "empty.md"
    doc.write_text("# nothing to see here\n")
    r = subprocess.run([sys.executable, str(ROOT / "tools" / "check_doc_claims.py"),
                        str(doc)], cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 2
    assert "REFUSED" in r.stderr


# --------------------------------------------------------------------------
# the default document set, and the audit that keeps it honest (#435)
#
# The bug these cover: the default set was `docs/*.md`, so a marker anywhere
# else was parsed by nothing and looked EXACTLY like one that passed. Eleven
# real markers were in that position under a green "51 ok" summary.
# --------------------------------------------------------------------------

def run_default(monkeypatch, capsys, includes=None, tracked=None,
                excludes=None, argv=()):
    """`main()` in default mode, with the scope knobs under the test's control.

    In-process rather than via subprocess so a control can narrow the document
    set to its own fixture: the real one is 168 files and about two minutes,
    which is not a unit test. Everything under test -- resolution, the scope
    audit, the summary, the exit code -- is still the shipped code path.
    """
    if includes is not None:
        monkeypatch.setattr(cdc, "DEFAULT_INCLUDES", tuple(includes))
    if excludes is not None:
        monkeypatch.setattr(cdc, "EXCLUDED_PREFIXES", tuple(excludes))
    if tracked is not None:
        monkeypatch.setattr(cdc, "tracked_markdown", lambda: (list(tracked), None))
    monkeypatch.setattr(sys, "argv", ["check_doc_claims.py", *argv])
    code = cdc.main()
    cap = capsys.readouterr()
    return code, cap.out, cap.err


def test_the_default_set_reaches_every_directory_that_carries_claims():
    """The document-set decision, asserted rather than described.

    Each path below is a real claim-bearing document; three of them
    (`docs/scorecard/README.md`, `docs/scorecard/ensemble-e1a/rtl/README.md`
    and decision record 0018) were evaluated by NOTHING before this change.
    """
    inside = {cdc._rel(p) for p in cdc.default_docs()}
    for rel in (
            "CLAUDE.md",
            "docs/failure-modes.md",
            "docs/scorecard/README.md",
            "docs/scorecard/ensemble-e1a/rtl/README.md",
            "docs/scorecard/cymbal-369/tone-render/README.md",
            "fpga/ARTY.md",
            "spec/decision-records/0018-the-half-sample-delay-is-load-bearing.md",
    ):
        assert (ROOT / rel).is_file(), f"{rel} moved; update this control"
        assert rel in inside, f"{rel} is not in the default document set"
    # And the directories the widening was specified over, whether or not they
    # carry a marker today -- the point is that the next one written there is
    # checked rather than silent.
    for prefix in ("fpga/release/", "fpga/reports/", "pnr/"):
        assert any(r.startswith(prefix) for r in inside), \
            f"nothing under {prefix} is scanned"


def test_the_default_set_excludes_vendored_and_generated_trees():
    """`.loom/worktrees/` holds whole second copies of this repository: a bare
    `**/*.md` sweep would count every claim once per live worktree and report a
    stale one against a path that is not the tree you are looking at."""
    inside = {cdc._rel(p) for p in cdc.default_docs()}
    for rel in inside:
        assert not cdc.is_excluded(rel), rel
        assert not rel.startswith((".loom/", ".claude/", ".github/", "build/")), rel


def test_claude_md_is_scanned_once_despite_the_agents_md_symlink():
    """`AGENTS.md` is a symlink to `CLAUDE.md`. Scanning both would count every
    claim in the project's most-read document twice and, on a stale one, name a
    path nobody would go to in order to fix it."""
    assert (ROOT / "AGENTS.md").is_symlink(), "the symlink went away; re-read this"
    rels = [cdc._rel(p) for p in cdc.default_docs()]
    assert rels.count("CLAUDE.md") == 1
    assert "AGENTS.md" not in rels
    # ...and the scope audit must not then report the symlink as unchecked.
    strays, err = cdc.out_of_scope_claims(cdc.default_docs())
    assert err is None, err
    assert not any(c.where.startswith("AGENTS.md") for c in strays)


def test_no_claim_marker_in_this_tree_is_outside_the_scanned_set():
    """The live assertion, in the fast suite: today, nothing is silent.

    This costs no pytest subprocess -- it only parses Markdown -- so it can sit
    in the broad suite and fail the moment someone writes a claim in a corner
    the include list does not reach.
    """
    strays, err = cdc.out_of_scope_claims(cdc.default_docs())
    assert err is None, err
    assert not [(c.where, c.prose) for c in strays]


def test_a_stale_marker_in_a_newly_scanned_file_turns_the_run_red_and_names_it(
        monkeypatch, capsys, fixtures):
    """THE RED-FIRST CONTROL for the widening (#435's Test Plan).

    Verified red before the fix: with the old `docs/*.md` resolution this
    document is not in the set at all, so the run reported `51 ok, 0 stale` and
    exited 0 -- the injected defect produced no output whatsoever. The two
    assertions below are what that run could not make: the file is resolved into
    the default set, and its contradicted claim is reported BY NAME with exit 1.
    """
    rel_backing = (fixtures / "test_claim_fixture_backing.py").relative_to(ROOT).as_posix()
    doc = write_doc(fixtures, {"injected": f"test={rel_backing}::test_fixture_fails"})
    rel_doc = doc.relative_to(ROOT).as_posix()

    # The old resolution: this file is not even a candidate.
    assert doc not in sorted((ROOT / "docs").glob("*.md"))

    code, out, _ = run_default(
        monkeypatch, capsys,
        includes=(rel_doc,),
        # `build/` is excluded in the shipped list precisely so fixtures cannot
        # pollute a real run; lift it for this one file so the control can use a
        # directory outside `docs/` without writing into the working tree.
        excludes=tuple(p for p in cdc.EXCLUDED_PREFIXES if p != "build/"),
        tracked=(rel_doc,),
    )
    assert code == 1, out
    assert "STALE" in out
    assert rel_doc in out, "a red run that does not name the file is not actionable"


def test_a_marker_outside_the_scanned_set_is_refused_rather_than_silent(
        monkeypatch, capsys, fixtures):
    """The behaviour #435 asked for: converting silence into REFUSED.

    Widening the set only moves the boundary. Without this, the next document
    written outside it is unchecked in exactly the same invisible way -- and a
    marker the scanner never reaches is weaker than a skipped test, which at
    least produces a refusal.
    """
    rel_backing = (fixtures / "test_claim_fixture_backing.py").relative_to(ROOT).as_posix()
    stray = fixtures / "stray.md"
    stray.write_text("A claim nobody scans.\n"
                     f"<!-- claim: test={rel_backing}::test_fixture_passes -->\n")
    inside = write_doc(fixtures, {"scanned": f"test={rel_backing}::test_fixture_passes"})
    rel_stray = stray.relative_to(ROOT).as_posix()
    rel_inside = inside.relative_to(ROOT).as_posix()

    code, out, _ = run_default(
        monkeypatch, capsys,
        includes=(rel_inside,),
        excludes=tuple(p for p in cdc.EXCLUDED_PREFIXES if p != "build/"),
        tracked=(rel_inside, rel_stray),
    )
    # Its backing test PASSES. It is still red, because it was never evaluated
    # by the run that matters -- that is the whole distinction.
    assert code == 2, out
    assert "REFUSED" in out and rel_stray in out
    assert "outside the default document set" in out
    assert "DEFAULT_INCLUDES" in out, "a refusal must say how to satisfy it"


def test_naming_documents_explicitly_does_not_drag_in_the_scope_audit(
        monkeypatch, capsys, fixtures):
    """Narrowing by argument is deliberate -- a fixture run, a one-off check.
    Only the no-argument run, which is the one `make verify` reads, audits."""
    rel_backing = (fixtures / "test_claim_fixture_backing.py").relative_to(ROOT).as_posix()
    stray = fixtures / "stray2.md"
    stray.write_text("Unscanned.\n"
                     f"<!-- claim: test={rel_backing}::test_fixture_passes -->\n")
    inside = write_doc(fixtures, {"scanned": f"test={rel_backing}::test_fixture_passes"})

    code, out, _ = run_default(
        monkeypatch, capsys,
        tracked=(stray.relative_to(ROOT).as_posix(),),
        argv=(str(inside),),
    )
    assert code == 0, out
    assert "stray2.md" not in out


def test_the_scope_audit_refuses_rather_than_reporting_clean_when_it_cannot_run(
        monkeypatch, capsys, fixtures):
    """An apparatus with an unmet precondition must say so. "git is unavailable"
    reported as "no unscanned markers found" is an answer to a question that was
    never asked, which is the failure this whole tool is about."""
    rel_backing = (fixtures / "test_claim_fixture_backing.py").relative_to(ROOT).as_posix()
    inside = write_doc(fixtures, {"scanned": f"test={rel_backing}::test_fixture_passes"})
    monkeypatch.setattr(cdc, "tracked_markdown",
                        lambda: ([], "not a git checkout, or git is unavailable"))
    code, out, err = run_default(
        monkeypatch, capsys,
        includes=(inside.relative_to(ROOT).as_posix(),),
        excludes=tuple(p for p in cdc.EXCLUDED_PREFIXES if p != "build/"),
    )
    assert code == 2, out                      # every claim OK, and still red
    assert "0 stale, 0 refused" in out
    assert "cannot audit for markers outside the scanned set" in err


def test_a_marker_in_an_excluded_tree_stays_out_of_both_the_set_and_the_audit(
        tmp_path, monkeypatch, capsys):
    """The exclude list is the one remaining silencer, so it is deliberate and
    enumerated: a vendored `.loom/` document is neither scanned nor refused.

    The vendored document is a real file on disk, in a throwaway repo (#2263).
    Until then this control named `.loom/docs/vendored.md` in a mocked listing
    with nothing on disk, and the checker skipped it as MISSING -- before it
    ever reached the exclude test. Verified on origin/main @ 146cf719: with
    `.loom/` removed from the excludes the audit still returned no stray and
    no reason, so the control passed with or without the list entry it exists
    to pin. The skip it depended on is the one #2263 turns into a refusal, and
    the last block below is the half that could not fail before."""
    repo, _git = tracked_md_repo(tmp_path, monkeypatch, {
        "CLAUDE.md": ("# fixture\n\nThe head commit is an ancestor of itself.\n"
                      "<!-- claim: commit=HEAD -->\n"),
        ".loom/docs/vendored.md": _one_claim("vendored"),
    })
    assert (repo / ".loom" / "docs" / "vendored.md").is_file()
    assert cdc.is_excluded(".loom/docs/vendored.md")
    code, out, err = run_default(monkeypatch, capsys)
    assert code == 0, (out, err)
    assert "vendored.md" not in out + err
    assert "1 ok" in out

    # The same file with the prefix lifted is a stray: the control can fail.
    monkeypatch.setattr(cdc, "EXCLUDED_PREFIXES",
                        tuple(p for p in cdc.EXCLUDED_PREFIXES if p != ".loom/"))
    code, out, err = run_default(monkeypatch, capsys)
    assert code == 2, (out, err)
    assert ".loom/docs/vendored.md" in out


# --------------------------------------------------------------------------
# the scope audit's own precondition (#2263): a tracked `.md` that is not on
# disk must REFUSE the audit, not drop out of it
#
# `out_of_scope_claims()` walks `git ls-files` -- the index, not the disk --
# and until #2263 skipped a listed file that was not on disk, twice over:
# `if not path.is_file(): continue`, then `except (OSError, UnicodeDecodeError):
# continue`. A document deleted from the worktree therefore left the audit
# without a word, and the result read as "the only unchecked markers are in
# <the files that are left>", with `err=None`. Same shape as #2251, for
# Markdown rather than Python.
#
# Each control builds a throwaway `git init` repo and repoints `cdc.ROOT` at
# it, so the listing, the path joins and the exclude test all read the fixture
# and nothing in the real tree. Every control that names `origin/main` was run
# RED there first; the positive control says that it is green on both trees.
# --------------------------------------------------------------------------

def _one_claim(label: str) -> str:
    """A document holding one marker, `note=label`: prose, then its marker."""
    return (f"# fixture document\n\n"
            f"The claim called {label}.\n"
            f"<!-- claim: commit=HEAD note={label} -->\n")


def _own_git_dir(monkeypatch):
    """A throwaway repo must be THE repo: a GIT_DIR/GIT_WORK_TREE inherited
    from the harness would make `git init` and `ls-files` answer about ours."""
    for k in ("GIT_DIR", "GIT_INDEX_FILE", "GIT_WORK_TREE", "GIT_OBJECT_DIRECTORY"):
        monkeypatch.delenv(k, raising=False)


def tracked_md_repo(tmp_path, monkeypatch, docs: dict[str, str]):
    """A throwaway `git init` repo with `docs` committed, and `cdc.ROOT` repointed at it.

    Returns (repo, `git(*args, check=True)` runner). Asserts the apparatus
    before any control relies on it: the listing `tracked_markdown()` reads
    must hold exactly `docs`, or a control that passes below proves nothing."""
    import subprocess
    _own_git_dir(monkeypatch)
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*a: str, check: bool = True):
        return subprocess.run(
            ["git", "-C", str(repo), "-c", "init.defaultBranch=main",
             "-c", "user.name=t", "-c", "user.email=t@example.invalid",
             "-c", "commit.gpgsign=false", *a],
            capture_output=True, text=True, check=check)

    git("init", "-q")
    for rel, text in docs.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    git("add", "-A")
    git("commit", "-q", "-m", "fixture")
    listed = git("ls-files", "--", "*.md", "**/*.md").stdout.split()
    assert sorted(listed) == sorted(docs), \
        f"apparatus: git ls-files holds {listed}, not {sorted(docs)}"
    monkeypatch.setattr(cdc, "ROOT", repo.resolve())
    return repo, git


def test_control_2263_a_tracked_md_deleted_from_the_worktree_refuses_the_scope_audit(
        tmp_path, monkeypatch):
    """`rm gone.md` without `git rm`: the index still lists it, the disk has
    not. RED on origin/main @ 146cf719 -- `out_of_scope_claims([])` returned
    `kept.md`'s one claim with `err=None`, so the result read as "the only
    unchecked markers are in kept.md" while `gone.md`'s was evaluated by
    nothing."""
    repo, _git = tracked_md_repo(
        tmp_path, monkeypatch, {"gone.md": _one_claim("gone"), "kept.md": _one_claim("kept")})
    (repo / "gone.md").unlink()
    strays, err = cdc.out_of_scope_claims([])
    assert err is not None, [(c.where, c.detail) for c in strays]
    assert "gone.md" in err, err
    assert strays == [], \
        "the audit's answer is the refusal, not a list over the files that are left"


def test_2263_a_tree_whose_tracked_md_are_all_on_disk_still_reports_every_stray(
        tmp_path, monkeypatch):
    """GREEN on both trees. The guard does not fire on a whole tree, and the
    audit keeps its power: a marker in each of two unscanned documents is
    still reported by name, with no reason attached."""
    tracked_md_repo(tmp_path, monkeypatch,
                    {"gone.md": _one_claim("gone"), "kept.md": _one_claim("kept")})
    strays, err = cdc.out_of_scope_claims([])
    assert err is None, err
    assert {cdc._rel(c.doc) for c in strays} == {"gone.md", "kept.md"}
    assert all(c.status == cdc.REFUSED for c in strays)


def test_control_2263_a_sparse_checkout_is_refused_the_same_way(tmp_path, monkeypatch):
    """The same state with nobody running `rm`: `git sparse-checkout` keeps
    the index whole and takes the file off disk. RED on origin/main @
    146cf719 (err was None)."""
    repo, git = tracked_md_repo(
        tmp_path, monkeypatch, {"gone.md": _one_claim("gone"), "kept.md": _one_claim("kept")})
    r = git("sparse-checkout", "set", "--no-cone", "/kept.md", check=False)
    if r.returncode != 0:
        pytest.skip(f"git sparse-checkout unavailable here: {r.stderr.strip()}")
    assert not (repo / "gone.md").exists(), "apparatus: the file is still on disk"
    assert git("ls-files").stdout.split() == ["gone.md", "kept.md"], \
        "apparatus: the index no longer lists the missing file"
    strays, err = cdc.out_of_scope_claims([])
    assert err is not None and "gone.md" in err, (strays, err)


def test_control_2263_a_tracked_md_on_disk_but_unreadable_is_named_not_swallowed(
        tmp_path, monkeypatch):
    """The arm the `is_file()` check cannot reach: the file EXISTS, so the
    listing check passes it, and only the read fails (`PermissionError`, an
    `OSError`). The old `except` swallowed it and said nothing. RED on
    origin/main @ 146cf719 (err was None, with `kept.md`'s claim the whole
    answer)."""
    repo, _git = tracked_md_repo(
        tmp_path, monkeypatch, {"locked.md": _one_claim("locked"), "kept.md": _one_claim("kept")})
    locked = repo / "locked.md"
    locked.chmod(0)
    if os.access(locked, os.R_OK):
        locked.chmod(0o644)
        pytest.skip("this platform reads a mode-000 file (root, or no mode enforcement)")
    try:
        strays, err = cdc.out_of_scope_claims([])
    finally:
        locked.chmod(0o644)
    assert err is not None and "locked.md" in err, (strays, err)


def test_control_2263_a_tracked_md_that_is_not_utf8_is_named_not_swallowed(
        tmp_path, monkeypatch):
    """Present, readable, not UTF-8. The old `except` named this very error
    and swallowed it anyway. RED on origin/main @ 146cf719 (err was None)."""
    repo, _git = tracked_md_repo(
        tmp_path, monkeypatch, {"bad.md": _one_claim("bad"), "kept.md": _one_claim("kept")})
    (repo / "bad.md").write_bytes(b"<!-- claim: commit=HEAD -->\n\xff\xfe\n")
    strays, err = cdc.out_of_scope_claims([])
    assert err is not None and "bad.md" in err, (strays, err)


def test_control_2263_every_missing_tracked_md_is_named_and_no_tree_is_exempt(
        tmp_path, monkeypatch):
    """Two missing files are both named, in one reason; and a missing file
    under an EXCLUDED prefix is named too. The rejected alternative was to keep
    skipping a missing file whose path is excluded or in scope, on the ground
    that its markers are not evaluated anyway -- but a tree with a listed file
    missing is not the tree the audit is for, and the simpler rule is the one
    a reader can check. RED on origin/main @ 146cf719 (err was None)."""
    gone = ("gone-a.md", "gone-b.md", ".claude/vendored-gone.md")
    repo, _git = tracked_md_repo(
        tmp_path, monkeypatch,
        {**{rel: _one_claim(rel) for rel in gone}, "kept.md": _one_claim("kept")})
    for rel in gone:
        (repo / rel).unlink()
    strays, err = cdc.out_of_scope_claims([])
    assert err is not None, [(c.where, c.detail) for c in strays]
    for name in ("gone-a.md", "gone-b.md", "vendored-gone.md"):
        assert name in err, f"{name} is missing and not named: {err}"
    assert "kept.md" not in err, err


def test_control_2263_the_cli_refuses_rather_than_passing_when_a_tracked_md_is_deleted(
        tmp_path, monkeypatch):
    """Through the shipped entry point -- a real process, the real argv, the
    real exit status -- because `main()` in default mode is the thing `make
    verify` reads. `docs/gone.md` is IN the scanned set, so deleting it takes
    its claim out of the run altogether. RED on origin/main @ 146cf719: exit 0
    with `1 ok`, and the file named nowhere. The same repo with the file
    restored is the control: the red is the deletion's doing, not the
    fixture's."""
    import subprocess
    _own_git_dir(monkeypatch)
    (tmp_path / "tools").mkdir()
    shutil.copyfile(ROOT / "tools" / "check_doc_claims.py",
                    tmp_path / "tools" / "check_doc_claims.py")
    (tmp_path / "docs").mkdir()
    (tmp_path / "CLAUDE.md").write_text(
        "# fixture\n\nThe head commit is an ancestor of itself.\n<!-- claim: commit=HEAD -->\n")
    (tmp_path / "docs" / "gone.md").write_text(_one_claim("gone"))
    for cmd in (
        ["git", "init", "-q", "-b", "main"],
        ["git", "config", "user.email", "control@example.com"],
        ["git", "config", "user.name", "control"],
        ["git", "config", "commit.gpgsign", "false"],
        ["git", "add", "."],
        ["git", "commit", "-qm", "fixture"],
    ):
        subprocess.run(cmd, cwd=tmp_path, check=True, capture_output=True)

    def run() -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(tmp_path / "tools" / "check_doc_claims.py")],
            cwd=tmp_path, capture_output=True, text=True, check=False)

    whole = run()
    assert whole.returncode == 0 and "2 ok" in whole.stdout, (whole.stdout, whole.stderr)
    gone = tmp_path / "docs" / "gone.md"
    text = gone.read_text()
    gone.unlink()
    r = run()
    assert r.returncode == 2, (r.returncode, r.stdout, r.stderr)
    assert "REFUSED" in r.stderr and "docs/gone.md" in r.stderr, (r.stdout, r.stderr)
    assert "1 ok" in r.stdout, r.stdout        # the scanned claim passed; the run is still red
    gone.write_text(text)
    assert run().returncode == 0


# --------------------------------------------------------------------------
# and the document this was commissioned for
# --------------------------------------------------------------------------

def test_failure_modes_carries_markers_and_they_all_hold():
    """The concrete case from issue #223. If this goes red, either the tree
    moved or docs/failure-modes.md is stale again -- both are findings."""
    doc = ROOT / "docs" / "failure-modes.md"
    claims = cdc.check([doc], sys.executable)
    assert len(claims) >= 10, "the status list lost its markers"
    bad = [(c.where, c.status, c.detail) for c in claims if c.status != cdc.OK]
    assert not bad, bad


# --------------------------------------------------------------------------
# scope-control probe restoration (#1518): exact entry bytes survive injection
# --------------------------------------------------------------------------

@pytest.mark.parametrize("entry_bytes", [
    pytest.param(b"one\ntwo\n", id="LF"),
    pytest.param(b"one\r\ntwo\r\n", id="CRLF"),
])
def test_scope_control_probe_restores_exact_document_bytes(tmp_path, entry_bytes):
    """Issue #1518: `tools/probes/check_doc_claims_scope_control.py` saved its
    target document with `read_text()`, which folds CRLF to LF, so `finally`
    rewrote a 10-byte CRLF README as 8-byte LF after running both checker arms.
    Assert both STALE findings and the expected REFUSED exit first so an early
    exit cannot satisfy the final byte comparison."""
    import subprocess

    probe_rel = pathlib.Path("tools/probes/check_doc_claims_scope_control.py")
    checker_rel = pathlib.Path("tools/check_doc_claims.py")
    for rel in (probe_rel, checker_rel):
        dst = tmp_path / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / rel, dst)
    (tmp_path / "Makefile").write_bytes(b"all:\n")
    readme = tmp_path / "pnr" / "orfs" / "README.md"
    readme.parent.mkdir(parents=True, exist_ok=True)
    readme.write_bytes(b"one\ntwo\n")

    for cmd in (
        ["git", "init", "-q", "-b", "main"],
        ["git", "config", "user.email", "control@example.com"],
        ["git", "config", "user.name", "control"],
        ["git", "config", "commit.gpgsign", "false"],
        ["git", "config", "core.autocrlf", "false"],
        ["git", "add", "."],
        ["git", "commit", "-qm", "fixture"],
    ):
        subprocess.run(cmd, cwd=tmp_path, check=True, capture_output=True)

    readme.write_bytes(entry_bytes)
    r = subprocess.run(
        [sys.executable, str(tmp_path / probe_rel), "--before", "HEAD"],
        cwd=tmp_path, capture_output=True, text=True, check=False,
    )
    out = r.stdout + r.stderr

    assert r.returncode == 2, out
    assert "--- before (HEAD," in out and "--- after (working tree," in out, out
    assert out.count(", exit 1) ---") == 2, out
    assert out.count("STALE   pnr/orfs/README.md:6") == 2, out
    assert (
        "REFUSED: the 'before' arm was already red (exit 1) with the defect injected"
        in out
    ), out
    assert readme.read_bytes() == entry_bytes
