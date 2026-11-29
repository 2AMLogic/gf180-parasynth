#!/usr/bin/env python3
"""Re-derive prose claims from evidence. A claim in a document is not a fact.

WHY THIS EXISTS. `docs/failure-modes.md` mechanism 4 -- "claims outliving their
evidence" -- asks for exactly this tool, and then demonstrated the need itself.
Its own "What is already mechanical, and what is not" section was written on
2026-09-18 15:55 (`693b4e6`) and listed five items as **"Not yet"**. Two of them
were delivered LATER THE SAME DAY (the implementation-versus-fidelity
classification, in `tools/compile_dag.py`, citing "Issue #45" in its own
comment; and report staleness, closed via #69/#93). The document `CLAUDE.md`
tells every session to read FIRST understated what the project had, for a week,
and nothing could notice because nothing was checking.

`tools/compile_dag.py` already does this for DAG *nodes*: status is derived from
evidence, never asserted. This does the same thing one level down, for a
sentence in a Markdown file.

THE MARKER. See `docs/claim-markers.md` for the full convention. In brief, an
HTML comment on the line after the claim it backs:

    <!-- claim: test=model/test_audio_measure.py::test_t20_is_ln10_times_tau -->
    <!-- claim: test=tools/test_x.py::test_known_defect expect=fail issue=123 -->
    <!-- claim: grep="^srccheck:" in=fpga/Makefile covers=fpga/Makefile -->
    <!-- claim: absent="thing_not_built_yet" in=tools/*.py -->
    <!-- claim: commit=693b4e6 -->
    <!-- claim: grep="the wall-clock story" in=docs/x.md mechanism=unverified issue=135 -->

A MEASURED EFFECT AND ITS MECHANISM ARE SEPARATE CLAIMS (issue #135). The
`mechanism=<status>` modifier above declares, from a closed vocabulary
(`measured`, `derived`, `inferred`, `fitted`, `unverified`), how a claim's
*explanation* -- not the effect it explains -- came to be believed. A missing
or unrecognised status is REFUSED exactly like any other malformed marker; see
docs/verification-rules.md rule 7 and docs/claim-markers.md for the vocabulary
and the worked example.

THREE OUTCOMES, AND THE THIRD IS THE POINT.

    OK        the evidence was found and says what the claim says
    STALE     the evidence was found and CONTRADICTS the claim
    REFUSED   the evidence could not be evaluated at all

REFUSED is not a soft failure and it is not a pass. A test that was skipped
does not back a claim -- a skipped check looks exactly like a passing one, which
is the failure mode this repository keeps re-discovering (docs/failure-modes.md,
"preconditions assumed rather than asserted"). So a claim whose backing test
did not run comes back REFUSED, never OK.

EXIT CODES follow this repository's convention, where 2 means no evidence
rather than no problem:

    0   every claim OK
    1   at least one STALE   (a genuine finding: prose contradicts the tree)
    2   no STALE, but at least one REFUSED (the run could not answer)

STALE outranks REFUSED because it is the more actionable of the two, but both
are non-zero: `make claims` is red either way, deliberately.

WHICH DOCUMENTS ARE SCANNED, AND WHY THAT IS A THIRD THING TO GET WRONG (#435).
The default set was `docs/*.md` -- one directory, not even recursive -- so a
marker anywhere else was parsed by nothing, reported by nothing, and looked
EXACTLY like one that passed. That is weaker than a skipped test: a skip at
least produces a REFUSED. Eleven markers sat outside it (`docs/scorecard/
README.md`, `docs/scorecard/ensemble-e1a/rtl/README.md`, and decision record
0018) with nothing evaluating them, under a green "51 ok" summary.

So the default set is now an EXPLICIT include list (`DEFAULT_INCLUDES`) with an
explicit exclude list (`EXCLUDED_PREFIXES`) for vendored and generated trees --
not a bare `**/*.md` sweep, which would also pick up `.loom/worktrees/`, i.e.
whole second copies of this repository.

And the include list is backed by its own check, because an include list is
just another thing that can silently fail to cover something: in default mode
the tool reads every git-tracked Markdown file OUTSIDE the scanned set and
REFUSES, by name, on any that carries a marker. Adding a claim to a new corner
of the tree is then a red run that tells you to widen the list, rather than
silence. The exclude list is the one remaining silencer, which is why it is
short, enumerated, and restricted to trees this project does not author.
"""
from __future__ import annotations

import argparse
import pathlib
import re
import shlex
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from dataclasses import dataclass, field

ROOT = pathlib.Path(__file__).resolve().parent.parent

MARKER = re.compile(r"<!--\s*claim:\s*(?P<body>.*?)\s*-->")
# Same opener, but a closer on the SAME line is optional (#1044): an opener whose
# `-->` is on a later line is a marker the one-line grammar cannot read, and it
# must be SEEN so find_claims can refuse it rather than drop it silently.
MARKER_OR_OPENER = re.compile(r"<!--\s*claim:\s*(?P<body>.*?)\s*(?:-->|$)")
# A marker inside a fenced block or inline backticks is an EXAMPLE, not a claim.
# docs/claim-markers.md documents the syntax and so is full of them; without
# this the convention's own documentation would be checked as assertions -- and
# a checker that cannot read its own specification is not one to trust.
FENCE = re.compile(r"^\s*(```|~~~)")

# Paragraph-splitting placement (#1033): a marker standing ALONE between two
# prose lines of one paragraph is a CommonMark HTML-block start condition, and
# HTML blocks can interrupt a paragraph, so the prose above and below render
# as two <p> elements where the author wrote one. These recognise the
# neighbours that were already separate blocks, where the same placement
# changes nothing visible.
LIST_ITEM_START = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s")
ATX_HEADING = re.compile(r"^\s*#{1,6}\s")

KINDS = ("test", "grep", "absent", "commit")
# Keys that are documentation for a human and carry no check of their own. They
# are listed so that a TYPO in a real key cannot hide as free-form prose --
# every unrecognised key is REFUSED, not ignored.
ANNOTATION_KEYS = ("issue", "why", "note")
MODIFIER_KEYS = ("in", "expect", "covers", "mechanism")

# Closed vocabulary for `mechanism=<status>` (issue #135). A measured EFFECT
# and its proposed MECHANISM are separate claims, and the mechanism's half must
# say where it stands -- this checker cannot re-derive "was this mechanism
# really measured", only that the marker DECLARES a status from a fixed set,
# exactly the way #114's constant-provenance registry (model/drums_fx.py)
# requires a status for a numeric constant rather than leaving it implicit.
#
# The first four are #114's own vocabulary, carried over unchanged because
# issue #135 asks for that explicitly ("mark the mechanism's evidence ...
# exactly as #114 asks for constants"). `unverified` is new: #114's domain
# assumes SOME computation produced the value (even a bad one); #135's
# motivating case -- "the cause is an artefact inserted on a wall-clock
# timer" -- was asserted with ZERO measurement of any kind, which is weaker
# than `inferred` (a reading of indirect evidence that does exist) and needs
# its own word rather than being folded into it.
MECHANISM_STATUSES = ("measured", "derived", "inferred", "fitted", "unverified")

OK, STALE, REFUSED = "OK", "STALE", "REFUSED"


def _rel(p: pathlib.Path) -> str:
    """Repo-relative if it is under the repo; absolute otherwise (fixtures)."""
    try:
        return p.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return p.as_posix()


# --------------------------------------------------------------------------
# parsing
# --------------------------------------------------------------------------

@dataclass(eq=False)
class Claim:
    doc: pathlib.Path
    line: int
    raw: str
    prose: str
    attrs: dict[str, str] = field(default_factory=dict)
    kind: str = ""
    value: str = ""
    status: str = REFUSED
    detail: str = "not checked"
    # A marker after the first on its line (#1041): refused by construction,
    # never validated, so validate() cannot overwrite the refusal.
    extra_on_line: bool = False
    # An opener with no `-->` on its line (#1044): same refusal discipline.
    unclosed: bool = False
    # A standalone marker line between two prose lines (#1033): the placement
    # splits the paragraph when rendered, so it is refused by construction and
    # validate() must not overwrite the refusal either. Set only on `.md`
    # documents -- the rationale is a CommonMark property (see find_claims).
    splits_paragraph: bool = False

    @property
    def where(self) -> str:
        return f"{_rel(self.doc)}:{self.line}"

    def refuse(self, why: str) -> None:
        self.status, self.detail = REFUSED, why

    def stale(self, why: str) -> None:
        self.status, self.detail = STALE, why

    def ok(self, why: str) -> None:
        self.status, self.detail = OK, why


def parse_attrs(body: str) -> tuple[dict[str, str], str | None]:
    """`key=value key="value with spaces"` -> dict. Returns (attrs, error)."""
    try:
        tokens = shlex.split(body)
    except ValueError as exc:
        return {}, f"unparseable marker ({exc})"
    attrs: dict[str, str] = {}
    for tok in tokens:
        if "=" not in tok:
            return {}, f"token {tok!r} is not key=value"
        k, _, v = tok.partition("=")
        if k in attrs:
            return {}, f"duplicate key {k!r}"
        attrs[k] = v
    return attrs, None


def iter_claim_markers(
        lines: list[str]) -> Iterator[tuple[int, str, re.Match[str]]]:
    """Yield (1-based lineno, line, MARKER match) for each marker that is a
    claim, applying the two example-skip rules exactly once (#962).

    A marker is an example rather than an assertion when it sits inside a
    fenced code block (``` or ~~~) or inside inline `backticks`. Two readers
    walk documents with this grammar -- `find_claims` here and the #789
    probe's `injected_state`, which until #962 re-implemented the fence rule
    by hand and lacked the backtick rule, so its view of which markers exist
    in a staged document could diverge from this checker's by one class of
    line. The grammar lives here so the two readers cannot disagree.
    """
    fenced = False
    for i, line in enumerate(lines, start=1):
        if FENCE.match(line):
            fenced = not fenced
            continue
        if fenced:
            continue                       # a marker in a code block is an example
        # finditer, not search (#1041): a second marker on the line must be
        # SEEN so find_claims can refuse it, not silently dropped.
        for m in MARKER_OR_OPENER.finditer(line):
            if line.count("`", 0, m.start()) % 2:
                continue                   # ...and so is one inside `backticks`
            yield i, line, m


def _split_paragraph_reason(lines: list[str], i: int, start: int) -> str | None:
    """Why a standalone marker at line `i` (1-based) splits its paragraph.

    Returns the refusal text, or None when the placement cannot split
    anything. `start` is the offset of `<!--` on the marker's line: prose
    before it means the marker trails the claim inline, which is inline HTML
    and can never start a block. Stacked markers are walked past in both
    directions, so m1 of a prose/m1/m2/blank stack is judged by what follows
    m2, not by m2 itself.

    The CALLER scopes this to `.md` documents: the reason below is a
    CommonMark rendering property, and a Python docstring is never rendered
    as CommonMark, so asserting it there would be a refusal whose reason
    cannot be true (see find_claims).

    ADJACENT FORM ONLY. A blank line between the marker and the prose below
    escapes this check -- the blank already ended the paragraph -- and the
    checker never re-renders the document. That is the input that defeats
    this guard (docs/verification-rules.md rule 8), which is why the refusal
    text says so instead of implying the paragraph is proven intact.
    """
    if lines[i - 1][:start].strip():
        return None                        # trailing form: inline, cannot split
    j = i - 1
    while j >= 1 and lines[j - 1].lstrip().startswith("<!--"):
        j -= 1                             # stacked marker above
    k = i + 1
    while k <= len(lines) and lines[k - 1].lstrip().startswith("<!--"):
        k += 1                             # stacked marker below
    prev_raw = lines[j - 1] if j >= 1 else ""
    next_raw = lines[k - 1] if k <= len(lines) else ""
    prev, nxt = prev_raw.strip(), next_raw.strip()
    if not prev or not nxt:
        return None                        # paragraph start/end: nothing to split
    # Neighbours that were already separate blocks -- a heading, a fence, a
    # new list item. An interrupt between such blocks changes nothing visible.
    if (ATX_HEADING.match(prev_raw) or FENCE.match(prev_raw)
            or LIST_ITEM_START.match(next_raw) or FENCE.match(next_raw)
            or ATX_HEADING.match(next_raw)):
        return None
    return (f"claim marker on its own line splits its paragraph: non-blank "
            f"prose above ({prev[-60:]}) and below ({nxt[:60]}); a standalone "
            "<!-- line is a CommonMark HTML-block start that can interrupt a "
            "paragraph, so the prose renders as two <p> elements. Trail the "
            "marker on the claim's own line or move it to a paragraph "
            "boundary (docs/claim-markers.md). Adjacent-form source check "
            "only: a blank line between the marker and the prose below "
            "escapes it")


def find_claims(doc: pathlib.Path) -> list[Claim]:
    """Every marker in one document, with the nearest prose line above it.

    The prose is only ever used for reporting -- it is what a reader needs to
    see next to a STALE verdict. Nothing is inferred from it -- except the
    one placement property #1033 adds: a marker standing alone between two
    prose lines REFUSES here, before any evidence is consulted, because the
    placement itself makes the rendered claim misleading.
    """
    out: list[Claim] = []
    lines = doc.read_text(encoding="utf-8").splitlines()
    last_line = 0
    for i, line, m in iter_claim_markers(lines):
        if not m.group(0).endswith("-->"):
            # #1044: the closer is not on this line. One-line-per-marker is
            # the contract, so refuse (naming the opener) rather than let a
            # multi-line marker vanish from the report.
            c = Claim(doc=doc, line=i, raw=m.group("body"),
                      prose=line[: m.start()].strip()[:100],
                      extra_on_line=True, unclosed=True)
            c.refuse("claim marker opener has no `-->` on its line; a marker "
                     "must be closed on the line it opens (one line per "
                     "marker, docs/claim-markers.md)")
            out.append(c)
            continue
        if i == last_line:
            c = Claim(doc=doc, line=i, raw=m.group("body"),
                      prose=MARKER.sub("", line[: m.start()]).strip()[:100],
                      extra_on_line=True)
            c.refuse("second claim marker on one line; put each marker on "
                     "its own line (one marker per line is the contract, "
                     "docs/claim-markers.md)")
            out.append(c)
            continue
        last_line = i
        prose = ""
        for back in range(i - 1, max(0, i - 6), -1):
            cand = lines[back - 1].strip()
            if cand and not MARKER.search(cand):
                prose = cand.lstrip("-*> ").strip()
                break
        # The marker may trail the claim on the same line.
        same = line[: m.start()].strip().lstrip("-*> ").strip()
        if same:
            prose = same
        # Scoped to Markdown (#1033): the refusal's rationale is a CommonMark
        # HTML-block property, and nothing renders a Python docstring as
        # CommonMark -- firing on a .py source file would assert a rendering
        # consequence that cannot occur. A docstring marker therefore stays
        # outside this placement check and is hand-covered where deliberate
        # (tools/test_promoted_bands.py covers the one in
        # model/promoted_measures.py).
        split = (_split_paragraph_reason(lines, i, m.start())
                 if doc.suffix == ".md" else None)
        c = Claim(doc=doc, line=i, raw=m.group("body"), prose=prose[:100],
                  splits_paragraph=bool(split))
        if split:
            c.refuse(split)                # #1033: the placement, not the evidence
        out.append(c)
    return out


def validate(c: Claim) -> None:
    """Syntax only. A marker that cannot be understood is REFUSED, not skipped."""
    if c.extra_on_line or c.unclosed or c.splits_paragraph:
        return                             # already REFUSED by find_claims
    attrs, err = parse_attrs(c.raw)
    if err:
        c.refuse(err)
        return
    c.attrs = attrs
    kinds = [k for k in KINDS if k in attrs]
    if not kinds:
        c.refuse(f"no claim kind; expected one of {', '.join(KINDS)}")
        return
    if len(kinds) > 1:
        c.refuse(f"more than one claim kind: {', '.join(kinds)}")
        return
    c.kind, c.value = kinds[0], attrs[kinds[0]]
    if not c.value:
        c.refuse(f"{c.kind}= is empty")
        return
    allowed = set(KINDS) | set(MODIFIER_KEYS) | set(ANNOTATION_KEYS)
    unknown = sorted(set(attrs) - allowed)
    if unknown:
        c.refuse(f"unknown key(s): {', '.join(unknown)}")
        return
    if c.kind in ("grep", "absent") and "in" not in attrs:
        c.refuse(f"{c.kind}= needs in=<glob[,glob...]>")
        return
    if "expect" in attrs:
        if c.kind != "test":
            c.refuse("expect= applies only to test= claims")
            return
        if attrs["expect"] not in ("pass", "fail"):
            c.refuse(f"expect={attrs['expect']!r} is not pass or fail")
            return
    if "mechanism" in attrs:
        status = attrs["mechanism"]
        # A mechanism claim with no status, or one outside the closed set, is
        # REFUSED rather than silently accepted -- the same rule this file
        # already applies to every other key. This is a REQUIRED-PRESENCE
        # check, not a re-derivation: the checker confirms a status was
        # DECLARED, not that the declared status is itself true (see
        # docs/claim-markers.md, "What this cannot catch").
        if not status:
            c.refuse(f"mechanism= is empty; expected one of "
                     f"{', '.join(MECHANISM_STATUSES)}")
            return
        if status not in MECHANISM_STATUSES:
            c.refuse(f"mechanism={status!r} is not one of "
                     f"{', '.join(MECHANISM_STATUSES)}")
            return
    c.status, c.detail = "", "pending"


# --------------------------------------------------------------------------
# git helpers -- the ancestor/ordering pattern from tools/compile_dag.py
# --------------------------------------------------------------------------

def git(*a: str) -> str:
    try:
        r = subprocess.run(["git", *a], cwd=ROOT, capture_output=True,
                           text=True, timeout=30)
    except Exception:
        return ""
    return r.stdout.strip() if r.returncode == 0 else ""


def commit_time(rel: str) -> int:
    """Commit time of a path's last change; 0 if untracked or absent.

    A path with uncommitted modifications counts as changed NOW -- otherwise
    editing a document would make its own fresh claims read as older than the
    files they describe, and the gate would be unsatisfiable in exactly the
    working tree where it is being fixed.
    """
    if git("status", "--porcelain", "--", rel):
        return int(time.time())
    out = git("log", "-1", "--format=%ct", "--", rel)
    return int(out) if out.isdigit() else 0


def is_ancestor(rev: str) -> bool:
    sha = git("rev-list", "-n1", rev)
    if not sha:
        return False
    try:
        r = subprocess.run(["git", "merge-base", "--is-ancestor", sha, "HEAD"],
                           cwd=ROOT, capture_output=True, timeout=30)
    except subprocess.TimeoutExpired:
        return False
    return r.returncode == 0


# --------------------------------------------------------------------------
# globbing
# --------------------------------------------------------------------------

def static_prefix(pattern: str) -> pathlib.Path:
    """The deepest directory of a glob that contains no wildcard."""
    parts: list[str] = []
    for part in pathlib.PurePosixPath(pattern).parts[:-1]:
        if any(ch in part for ch in "*?["):
            break
        parts.append(part)
    return ROOT.joinpath(*parts)


def expand(spec: str) -> tuple[list[pathlib.Path], str | None]:
    """Comma-separated globs -> files. Error if a glob's base dir is absent.

    The base-directory check is the guard against a silent false green on an
    `absent=` claim: a typo'd path matches nothing, and "nothing matched" is
    indistinguishable from "the thing really is absent" unless the directory
    the pattern points into is known to exist.
    """
    files: list[pathlib.Path] = []
    for pattern in [p.strip() for p in spec.split(",") if p.strip()]:
        if pattern.startswith("/") or ".." in pathlib.PurePosixPath(pattern).parts:
            return [], f"glob {pattern!r} must be repo-relative"
        base = static_prefix(pattern)
        if not base.is_dir():
            return [], f"glob {pattern!r} points into {base.relative_to(ROOT) if base != ROOT else '.'}/ which does not exist"
        files += [p for p in sorted(ROOT.glob(pattern)) if p.is_file()]
    return sorted(set(files)), None


# --------------------------------------------------------------------------
# pytest: collect, then run, then map junit back onto the markers
# --------------------------------------------------------------------------

def junit_key(nodeid: str) -> tuple[str, str]:
    """`a/b.py::Cls::test_f` -> ('a.b.Cls', 'test_f'), junit-xml's identity."""
    path, _, rest = nodeid.partition("::")
    mod = path[:-3] if path.endswith(".py") else path
    mod = mod.replace("/", ".")
    parts = [p for p in rest.split("::") if p]
    name = parts[-1] if parts else ""
    cls = ".".join([mod] + parts[:-1])
    return cls, name


def collect(files: list[str], python: str) -> tuple[set[str], str | None]:
    """Every nodeid pytest can actually see in these files.

    Collected FIRST, separately, because pytest resolves its arguments before
    running anything: one unresolvable nodeid makes the whole invocation a
    usage error and NOTHING runs. Without this pass a single typo'd marker
    would turn every other claim REFUSED and look like a broken repository.
    """
    try:
        r = subprocess.run([python, "-m", "pytest", "--collect-only", "-q",
                            "--no-header", "-p", "no:cacheprovider", *files],
                           cwd=ROOT, capture_output=True, text=True, timeout=900)
    except subprocess.TimeoutExpired:
        # A timeout is "could not answer", not "the prose is contradicted".
        # Uncaught it would exit 1 -- the STALE code -- and be read as the
        # tree disagreeing with the docs. Return the refusal channel instead.
        return set(), "pytest collection timed out after 900s"
    ids = {ln.strip() for ln in r.stdout.splitlines()
           if "::" in ln and not ln.startswith(("ERROR", "E  ", " "))}
    if not ids:
        tail = (r.stdout + r.stderr).strip().splitlines()
        return set(), f"pytest collected nothing: {tail[-1][:120] if tail else 'no output'}"
    return ids, None


def outcome_of(case: ET.Element) -> str:
    if case.find("failure") is not None:
        return "failed"
    if case.find("error") is not None:
        return "error"
    sk = case.find("skipped")
    if sk is not None:
        return "xfailed" if (sk.get("type") or "").endswith("xfail") else "skipped"
    return "passed"


def run_tests(nodeids: list[str], python: str) -> tuple[dict[str, str], str | None]:
    """Run the given nodeids once and return {(class,name) joined: outcome}."""
    if not nodeids:
        return {}, None
    with tempfile.TemporaryDirectory() as td:
        xml = pathlib.Path(td) / "claims.xml"
        try:
            subprocess.run([python, "-m", "pytest", "-q", "--no-header", "--tb=no",
                            "-p", "no:cacheprovider", f"--junit-xml={xml}", *nodeids],
                           cwd=ROOT, capture_output=True, text=True, timeout=3600)
        except subprocess.TimeoutExpired:
            # Same misattribution as collect(): exit 1 means "contradicted",
            # and a run that never finished contradicts nothing.
            return {}, "pytest run timed out after 3600s"
        if not xml.exists():
            return {}, "pytest wrote no junit-xml report"
        try:
            tree = ET.parse(xml)
        except ET.ParseError as exc:
            return {}, f"junit-xml is unreadable: {exc}"
    out: dict[str, str] = {}
    for case in tree.iter("testcase"):
        out[f"{case.get('classname', '')}::{case.get('name', '')}"] = outcome_of(case)
    return out, None


# The decision the issue asked to be made EXPLICITLY rather than left ambiguous.
#
# A claim is backed only by a test that RAN. `skipped` is therefore never OK
# for either polarity -- a skipped test is the absence of evidence, and the
# whole point of REFUSED is that the absence of evidence must not be reported
# in the same voice as evidence.
#
# `xfailed` means the test ran and failed, in a file that already knew it would.
# That backs a tracked-defect claim (expect=fail) exactly as a plain failure
# does, and contradicts a plain claim exactly as a plain failure does.
#
# junit-xml records a non-strict XPASS as `passed` and a strict XPASS as a
# failure; the checker reports what the report says. Cite a specific nodeid
# rather than an xfail-marked family if that distinction matters to the claim.
VERDICT = {
    #  outcome    expect=pass   expect=fail
    "passed":   (OK,            STALE),
    "failed":   (STALE,         OK),
    "error":    (STALE,         OK),
    "xfailed":  (STALE,         OK),
    "skipped":  (REFUSED,       REFUSED),
    "mixed":    (REFUSED,       REFUSED),
}


# --------------------------------------------------------------------------
# the checks
# --------------------------------------------------------------------------

def check_covers(c: Claim) -> bool:
    """Does this claim predate the file it describes? Returns False if stale.

    The ancestor/ordering idea is `tools/compile_dag.py`'s STALE state, applied
    to a sentence instead of a node: evidence that passed before the code it
    covers changed no longer describes that code.
    """
    covers = c.attrs.get("covers")
    if not covers:
        return True
    rel = covers.strip()
    if not (ROOT / rel).exists():
        c.refuse(f"covers={rel} does not exist")
        return False
    doc_rel = _rel(c.doc)
    doc_t, cov_t = commit_time(doc_rel), commit_time(rel)
    if doc_t == 0 or cov_t == 0:
        c.refuse(f"cannot order {doc_rel} against {rel} (untracked, or no git history)")
        return False
    if cov_t > doc_t:
        c.stale(f"{rel} changed after this claim was last touched "
                f"({_when(cov_t)} vs {_when(doc_t)}) -- re-read the claim")
        return False
    return True


def _when(ts: int) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(ts))


def check_grep(c: Claim) -> None:
    files, err = expand(c.attrs["in"])
    if err:
        c.refuse(err)
        return
    try:
        rx = re.compile(c.value, re.MULTILINE)
    except re.error as exc:
        c.refuse(f"bad regex {c.value!r}: {exc}")
        return
    # Before the kind split, because it is the ABSENT polarity that needs this
    # most: an empty file set makes "nothing matched" and "nothing was
    # examined" indistinguishable, and reporting the second in the voice of the
    # first is a green verdict derived from no evidence. `expand()` already
    # rejects a glob whose base directory is missing; this catches the typo one
    # level down -- a real directory with a filename pattern that matches
    # nothing (`tools/*.pyy`).
    if not files:
        c.refuse(f"in={c.attrs['in']} matched no files")
        return
    hits: list[str] = []
    unreadable: list[str] = []
    for f in files:
        try:
            body = f.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            unreadable.append(f.relative_to(ROOT).as_posix())
            continue
        for n, line in enumerate(body.splitlines(), start=1):
            if rx.search(line):
                hits.append(f"{f.relative_to(ROOT).as_posix()}:{n}")
    if c.kind == "grep":
        if unreadable and not hits:
            c.refuse(f"could not read {len(unreadable)} of {len(files)} file(s)")
            return
        if len(hits) > 1:
            # Issue #904: this loop used to stop at each file's first hit, so
            # a pattern matching many lines graded OK on whichever the scan
            # reached first -- the cited figure could move onto the unrelated
            # line and the marker stayed green by construction, and no
            # marker's uniqueness was ever re-derived. A marker that cannot
            # say WHICH line it guards guards nothing: that is REFUSED, and
            # the author makes the pattern unique. The input that defeats the
            # tightened authoring is the marker's own line when in= names the
            # marker's own document: the pattern appears verbatim inside it,
            # punctuation included, so quoting a comma does not defuse the
            # self-match. A regex's own source text never matches itself, so
            # deferring one letter into a class (`erro[r]`) matches the prose
            # while the marker quoting it stays unmatched. `absent=` below is
            # deliberately unchanged -- for a "not yet" claim, ANY hit means
            # done, however many.
            c.refuse(f"{c.value!r} matches {len(hits)} lines, not one -- first "
                     f"at {hits[0]} (+{len(hits) - 1} more); a grep= that "
                     "cannot say which line it guards guards nothing, so "
                     "make the pattern unique")
            return
        if hits:
            c.ok(f"{c.value!r} found at {hits[0]}")
        else:
            c.stale(f"{c.value!r} is in none of the {len(files)} file(s) matching "
                    f"{c.attrs['in']}")
        return
    # absent=
    if unreadable:
        c.refuse(f"could not read {len(unreadable)} file(s) under {c.attrs['in']}; "
                 "cannot assert absence")
        return
    if hits:
        c.stale(f"{c.value!r} now EXISTS at {hits[0]} -- this 'not yet' claim is done")
    else:
        c.ok(f"{c.value!r} matches nothing in the {len(files)} file(s) under "
             f"{c.attrs['in']}")


def check_commit(c: Claim) -> None:
    if not git("rev-parse", "--git-dir"):
        c.refuse("not a git checkout, or git is unavailable")
        return
    if not git("rev-parse", "--verify", "--quiet", f"{c.value}^{{commit}}"):
        c.stale(f"commit {c.value} is not in this repository")
        return
    if is_ancestor(c.value):
        c.ok(f"{c.value} is an ancestor of HEAD")
    else:
        c.stale(f"{c.value} exists but is not an ancestor of HEAD -- "
                "the claim rests on history this branch does not have")


def check(docs: list[pathlib.Path], python: str) -> list[Claim]:
    claims: list[Claim] = []
    for d in docs:
        claims += find_claims(d)
    for c in claims:
        validate(c)

    live = [c for c in claims if c.status == ""]

    # test= claims, in one batch: collect first so a bad nodeid refuses alone.
    tests = [c for c in live if c.kind == "test"]
    if tests:
        wanted_files = sorted({c.value.partition("::")[0] for c in tests})
        missing = [f for f in wanted_files if not (ROOT / f).is_file()]
        present = [f for f in wanted_files if f not in missing]
        for c in tests:
            if c.value.partition("::")[0] in missing:
                c.refuse(f"{c.value.partition('::')[0]} does not exist -- "
                         "cannot tell whether this claim still holds")
        ids, err = (set(), None)
        if present:
            ids, err = collect(present, python)
        runnable: dict[Claim, list[str]] = {}
        for c in tests:
            if c.status:
                continue
            if err:
                c.refuse(err)
                continue
            matched = [i for i in ids
                       if i == c.value or i.startswith(c.value + "[")]
            if not matched:
                c.refuse(f"pytest does not collect {c.value}")
                continue
            runnable[c] = sorted(matched)
        results, rerr = run_tests(sorted({i for v in runnable.values() for i in v}),
                                  python)
        for c, nodes in runnable.items():
            if rerr:
                c.refuse(rerr)
                continue
            got = []
            for n in nodes:
                cls, name = junit_key(n)
                got.append(results.get(f"{cls}::{name}"))
            if any(g is None for g in got):
                c.refuse(f"{c.value} did not appear in the junit report")
                continue
            if "failed" in got or "error" in got:
                outcome = "failed"
            elif "skipped" in got:
                outcome = "skipped" if len(set(got)) == 1 else "mixed"
            elif "xfailed" in got:
                outcome = "xfailed"
            else:
                outcome = "passed"
            expect = c.attrs.get("expect", "pass")
            verdict = VERDICT[outcome][0 if expect == "pass" else 1]
            n_desc = c.value if len(nodes) == 1 else f"{c.value} ({len(nodes)} cases)"
            if verdict is OK:
                c.ok(f"{n_desc} {outcome}, as claimed")
            elif verdict is STALE:
                c.stale(f"{n_desc} {outcome} but the claim expects it to "
                        f"{expect}")
            else:
                c.refuse(f"{n_desc} {outcome} -- a test that did not run "
                         "backs nothing")

    for c in live:
        if c.status:
            continue
        if c.kind in ("grep", "absent"):
            check_grep(c)
        elif c.kind == "commit":
            check_commit(c)

    # covers= is a modifier on every kind, and can only downgrade.
    for c in live:
        if c.status == OK:
            check_covers(c)

    # mechanism= never changes the verdict -- it is a required-presence check
    # already enforced in validate() -- but an OK claim's detail should say
    # which status was declared, so a reader scanning `make claims` output can
    # see it without opening the document (issue #135).
    for c in live:
        if c.status == OK and "mechanism" in c.attrs:
            c.detail += f" [mechanism={c.attrs['mechanism']}]"
    return claims


# --------------------------------------------------------------------------
# the default document set -- stated, not glob-shaped (#435)
# --------------------------------------------------------------------------

# The prose this project authors. Each entry is a repo-relative glob; a
# directory appears here because someone writes claims in it, and the list is
# meant to be edited when that becomes true of a new directory. It is not
# `**/*.md` because that sweep also reaches `.loom/worktrees/`, which holds
# whole second checkouts of this repository -- every claim would be counted
# once per live worktree, and a stale one would be reported against a path that
# is not the tree you are looking at.
DEFAULT_INCLUDES = (
    "CLAUDE.md",             # the file every session is told to read first,
    "AGENTS.md",             # and its runtime-neutral twin
    "README.md",
    "docs/**/*.md",          # including docs/scorecard/**, one level too deep
    "fpga/**/*.md",          # ARTY.md, release/RELEASE.md, release/R1.md,
                             # reports/**/README.md
    "model/**/*.md",
    "pnr/**/*.md",
    "refaudio/**/*.md",
    "refprofile/**/*.md",
    "rtl-sketch/**/*.md",
    "spec/**/*.md",          # including spec/decision-records/**
    "tools/**/*.md",
)

# The only trees whose markers are deliberately NOT evaluated, because this
# project does not author them. Everything here is either vendored (installed
# by another tool and replaced wholesale on update) or generated. This list is
# the one remaining way a marker can be silent, so keep it short and say why.
EXCLUDED_PREFIXES = (
    ".git/",
    ".github/",         # workflow prose, vendored templates
    ".claude/",         # vendored agent surface
    ".loom/",           # vendored Loom surface, and .loom/worktrees/ holds
                        # whole second copies of this repository
    ".venv/",
    "build/",           # generated; also where this tool's own test fixtures go
    "node_modules/",
)


def is_excluded(rel: str) -> bool:
    return any(rel == p.rstrip("/") or rel.startswith(p) for p in EXCLUDED_PREFIXES)


def default_docs() -> list[pathlib.Path]:
    """`DEFAULT_INCLUDES` expanded against this tree, minus the excludes.

    Deduplicated by RESOLVED path, because `AGENTS.md` is a symlink to
    `CLAUDE.md`: scanning both would count every claim in the project's most-read
    document twice, and report a stale one against a path that is not where
    anyone would go to fix it.
    """
    by_target: dict[pathlib.Path, pathlib.Path] = {}
    for pattern in DEFAULT_INCLUDES:
        for p in ROOT.glob(pattern):
            if not p.is_file() or is_excluded(_rel(p)):
                continue
            target = p.resolve()
            kept = by_target.get(target)
            if kept is None or (kept.is_symlink() and not p.is_symlink()):
                by_target[target] = p
    return sorted(by_target.values())


def tracked_markdown() -> tuple[list[str], str | None]:
    """Every git-tracked `.md` path, or a reason the question cannot be asked."""
    if not git("rev-parse", "--git-dir"):
        return [], "not a git checkout, or git is unavailable"
    out = git("ls-files", "-z", "--", "*.md", "**/*.md")
    if not out:
        return [], "git ls-files listed no Markdown files"
    return [p for p in out.split("\0") if p], None


def out_of_scope_claims(scanned: list[pathlib.Path]) -> tuple[list[Claim], str | None]:
    """Markers in tracked Markdown the default set does not reach.

    This is the check that makes the include list honest. Without it, widening
    the scope only moves the boundary -- the next document written outside it is
    unchecked in exactly the same silent way, and #435's whole finding was that
    silence is indistinguishable from a pass.

    Returns REFUSED claims (never OK, never STALE: the point is that these were
    never evaluated) and, separately, a reason the audit itself could not run.

    The listing is the index, not the disk, and that is a precondition of the
    audit's own (#2263; the #2251 shape, for Markdown). A tracked file that is
    not on disk -- an `rm` without `git rm`, or a sparse checkout -- or that
    cannot be read is that second return value, each such file named. Until
    #2263 both were skipped, so the result read as "the only unchecked markers
    are in <the files that are left>" with no reason attached, and whether the
    missing file carried a marker could not be known either way. No tree is
    exempt: an excluded prefix says which markers are evaluated, not that a
    partial checkout is the tree being audited.
    """
    tracked, err = tracked_markdown()
    if err:
        return [], err
    inside = {_rel(p) for p in scanned}
    strays: list[Claim] = []
    missing: list[str] = []
    unreadable: list[str] = []
    for rel in sorted(tracked):
        path = ROOT / rel
        if not path.is_file():
            missing.append(rel)             # tracked but not on disk
            continue
        # `_rel` resolves, so a symlink into the scanned set (AGENTS.md ->
        # CLAUDE.md) is recognised as already covered rather than reported as
        # an unchecked second copy.
        if _rel(path) in inside or is_excluded(rel):
            continue
        try:
            found = find_claims(path)
        except OSError as exc:
            unreadable.append(f"{rel} ({type(exc).__name__})")
            continue
        except UnicodeDecodeError:
            unreadable.append(f"{rel} (not UTF-8)")
            continue
        for c in found:
            c.refuse("this file is outside the default document set, so this "
                     "marker was checked by nothing -- add its directory to "
                     "DEFAULT_INCLUDES (or EXCLUDED_PREFIXES) in "
                     "tools/check_doc_claims.py")
            strays.append(c)
    if missing or unreadable:
        why = []
        if missing:
            why.append("tracked Markdown missing from the worktree (an rm without "
                       "git rm, or a sparse checkout): " + ", ".join(missing))
        if unreadable:
            why.append("tracked Markdown that cannot be read: " + ", ".join(unreadable))
        return [], ("; ".join(why) + "; a scope audit over the files that are present "
                     "reads exactly like one over the whole tree")
    return strays, None


# --------------------------------------------------------------------------

def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("paths", nargs="*", default=None,
                    help="documents to check (default: the DEFAULT_INCLUDES set "
                         "-- CLAUDE.md and docs/, fpga/, model/, pnr/, refaudio/, "
                         "refprofile/, rtl-sketch/, spec/, tools/ recursively, "
                         "minus the vendored and generated trees in "
                         "EXCLUDED_PREFIXES. With no paths the run also REFUSES "
                         "on any marker found outside that set.)")
    ap.add_argument("--python", default=sys.executable,
                    help="interpreter used to run backing tests")
    ap.add_argument("--quiet", action="store_true",
                    help="print only claims that are not OK, plus the summary")
    a = ap.parse_args()

    if a.paths:
        docs = [pathlib.Path(p) if pathlib.Path(p).is_absolute() else ROOT / p
                for p in a.paths]
        absent = [d for d in docs if not d.is_file()]
        if absent:
            for d in absent:
                print(f"REFUSED  {d}: no such file", file=sys.stderr)
            return 2
    else:
        docs = default_docs()

    claims = check(docs, a.python)

    # The scope audit runs only in default mode: naming a document explicitly is
    # a deliberate narrowing (that is how the fixtures and one-off runs work),
    # whereas the no-argument run is the one `make verify` reads, and the one
    # whose silence #435 was about.
    scope_err = None
    if not a.paths:
        strays, scope_err = out_of_scope_claims(docs)
        claims += strays

    if not claims:
        print("check_doc_claims: REFUSED -- no claim markers found in "
              f"{len(docs)} document(s); see docs/claim-markers.md", file=sys.stderr)
        return 2

    width = max(len(c.where) for c in claims)
    for c in claims:
        if a.quiet and c.status == OK:
            continue
        print(f"{c.status:<8}{c.where:<{width}}  {c.detail}")
        if c.status != OK and c.prose:
            print(f"{'':<8}{'':<{width}}  claim: {c.prose}")

    n = {s: sum(1 for c in claims if c.status == s) for s in (OK, STALE, REFUSED)}
    print(f"\n{len(claims)} claim(s) in {len(docs)} document(s): "
          f"{n[OK]} ok, {n[STALE]} stale, {n[REFUSED]} refused")
    if scope_err:
        # The audit is an apparatus with a precondition, so it says so rather
        # than reporting "no strays found" from a question it never asked.
        print(f"REFUSED  cannot audit for markers outside the scanned set: "
              f"{scope_err}", file=sys.stderr)
    if n[STALE]:
        return 1
    if n[REFUSED] or scope_err:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
