#!/usr/bin/env python3
"""Does each scorecard result record name a source tree a reader can check out? (#1940, #2027)

    python tools/check_cymbal_source_provenance.py             # the cymbal-369 gate (#1940)
    python tools/check_cymbal_source_provenance.py --all       # the gate over every scorecard record (#2027)
    python tools/check_cymbal_source_provenance.py --scan      # a census, not a gate
    python tools/check_cymbal_source_provenance.py --scan --ask-origin   # ...and what origin holds

A result record's `commit` with `sources_dirty: false` is read as "these numbers
came from exactly that tree". The four cymbal-369 records that carry
`controls_pass` all say so, and on 2026-11-28 three of the four cited a commit
that is on no ref of this repository: `low-tail.json` (e3c565ce),
`m-origin.json` (2d4abdb1) and `vca-clip.json` (ac9bf865). The fourth,
`tone-knob.json` (1916d361), resolved, and is the positive control. No test had
resolved those three: the one that resolves a record's commit covers
`tone-render.json` only, and the suite-wide dirty-tree test says in its own
docstring why it stops short of reachability.

WHAT THE GATE ASKS, per record under docs/scorecard/cymbal-369/ that carries a
top-level `controls_pass`:  is `<commit>` an ancestor of the canonical main
ref (origin/main)?

    RESOLVED            yes. The source tree is recoverable from main's history.
    HISTORICAL-UNKNOWN  no, and the record is named in HISTORICAL_UNKNOWN
                        below, carrying a matching `source_provenance`
                        annotation. ACCEPTED, and reported as an unknown: this
                        verdict never says the source was found. It says the
                        lookup failed and the record says so.
    UNRESOLVED          no, and nothing accounts for it. FAIL. This is the state
                        the three records were in before the annotation, and the
                        state of any new record whose commit never reached main.
    DEFECT              the record contradicts itself: dirty sources, a malformed
                        SHA, an annotation that claims a status this tool does
                        not recognise, an annotation on a record whose commit
                        resolves, or one that disagrees with the lookup. FAIL.
    UNAVAILABLE         the question cannot be answered from this checkout: no
                        main ref, or a shallow clone. REFUSED, exit 2.

WHY A SHALLOW CLONE REFUSES INSTEAD OF FAILING. `git merge-base --is-ancestor`
walks parents. In a shallow clone the walk stops at the boundary, so a commit
that IS on main can come back "not an ancestor" (a true ancestor fetched as its
own shallow tip does exactly that; tools/test_check_cymbal_source_provenance.py
reproduces it). A positive is sound at any depth; every other answer is
unavailable, never a failure.

WHY THE EXCEPTIONS LIVE HERE AND NOT IN THE RECORDS. An annotation is data, and
data can be copied. A new record with a new unknown SHA and the annotation block
pasted in must not pass, so the recognised exceptions are keyed by path AND full
SHA in this file, and a record is HISTORICAL-UNKNOWN only when its (path, sha)
is in that table and its annotation agrees with it. Pasted elsewhere, the same
block is UNRESOLVED.

WHAT THE LOOKUP IS BASED ON. This clone, only. No network: the gate has to run
in an ordinary test. So UNRESOLVED means "not reachable from <main ref>@<sha>
in this clone, which is not shallow". A clone that has not been fetched can be
behind a commit that has since merged; the basis is printed with every verdict,
and `git fetch` and a re-run settles a doubt. The three historical unknowns
were also looked up through the GitHub commits API on 2026-11-28 (422 for each,
200 for the control); that is what their annotations record.

WHY THEY ARE UNKNOWN IS NOT ESTABLISHED. All three records landed through
two-parent merge commits (#418, #423) whose branch commits are on main -- the
same landing put the control's `1916d361` there -- so a squash merge did not
discard these commits. They were never part of a pushed branch as pushed.
Whether each was amended, rebased away, or made in a worktree that was never
pushed is not recorded anywhere in this repository.

FOR NEW RECORDS IN THIS FAMILY. No annotation: measure on a clean tree at a
commit that is already on main, and let the plain `commit` field resolve. Run
this check on the record before publishing it, from a checkout with full
history and a main ref.

--scan is the census the issue asked for at closing: every JSON under
docs/scorecard that states a source commit (a top-level `commit`, or
`provenance.commit`), resolved the same way and reported without judging. It
exists so the search for the same assumption elsewhere is reproducible rather
than a claim. Exit 0 means the census ran; 2 means it could not.

--all IS THE SAME QUESTION ASKED OF EVERY RECORD (#2027). The census found the
assumption in 41 more records than the four above: 38 resolved, 41 did not, 7
were too short to look up. `--all` judges every JSON object under
docs/scorecard/ that states a commit wherever it states it, and sorts each
claim by what a reader can do about it:

    RESOLVED             an ancestor of the main ref.
    HISTORICAL-UNKNOWN   on no ref of origin (the GitHub commits API answered
                         422); annotated, and keyed by path and SHA above.
    ON-ORIGIN-NOT-MAIN   not on main; the GitHub commits API answered 200 on
                         the recorded date, so origin still holds the object.
                         Keyed by path and SHA in HELD_ON_ORIGIN. Reported.
    NOT-ON-MAIN          a ref of THIS clone reaches it and main does not: a
                         record written on a branch that has not merged.
                         Reported.
    UNRESOLVABLE         an abbreviated SHA ("1f8e267d-dirty") at one of the
                         paths in ABBREVIATED. Reported; never guessed at.
    UNRESOLVED / DEFECT  nothing accounts for the claim, or it contradicts
                         itself. FAIL.
    UNAVAILABLE          this checkout cannot say. REFUSED, exit 2.

WHY 33 RECORDS AND 7 ARE REPORTED AND NOT FAILED. The 33 commits behind
ON-ORIGIN-NOT-MAIN exist on origin but are not on main; regenerating them needs
the Fischer corpus and a render box and retunes nothing -- the values are not
in question, only whether their source tree can be named. Failing them is an
unsatisfiable gate, and an unsatisfiable gate trains everyone to ignore the
ones that work. The 7 abbreviated SHAs cannot be expanded without guessing.
So both are reported, by name and count, on every run. Neither class admits a
new record by itself: a record is in one only by being keyed by path AND SHA
in this file, and the eighth abbreviated SHA, or the thirty-fourth held one,
arrives as UNRESOLVED and fails.

WHAT "ON ORIGIN" DOES AND DOES NOT MEAN. The commits API answering 200 says the
object exists on origin. It does not say a ref reaches it, and on 2026-11-28
none did. In a repository holding every ref origin advertised that day (431
heads, 5 tags, 1092 pull-request heads, 142 loom refs), all 38 records that
resolve stood on commits reachable from hundreds of refs; the 14 distinct
commits behind the 33 ON-ORIGIN-NOT-MAIN records were in the object store and
`git fsck --unreachable` named every one; the 6 behind the 8 historical
unknowns were absent altogether. They are objects GitHub has not yet collected.
Whether they stay fetchable is up to GitHub's garbage collection, not to this
repository, and `--scan --ask-origin` is how that is re-asked.

THE AMENDED COMMIT IS THE CASE TO KEEP. `git cat-file -e` finds a commit that
was amended away: the object stays in the store until `git gc` runs, and no
ref reaches it. That is the pathology behind every HISTORICAL-UNKNOWN here.
Presence is not reachability, so a full SHA that is present is asked which refs
reach it (`refs/heads`, `refs/remotes`, `refs/tags`) and is NOT-ON-MAIN only if
one does. A record written on an unmerged branch is in that state legitimately
-- and once the branch merges by merge commit, or is deleted, the next run on a
clean clone says RESOLVED or UNRESOLVED. The narrow gate above holds its four
records to main either way.

WHAT THIS DOES NOT READ. A commit stated under any other key -- `source_commit`,
`head`, `measured_at_commit`, `provenance.commit_at_end` and the like. The
census the issue was filed with counted a top-level `commit` and
`provenance.commit`, so the gate reads those two, and every run prints how many
files under the scan root state a full SHA somewhere else and went unjudged.
That number is the size of the blind spot, not a verdict on it.

--ask-origin IS THE ONLY NETWORK PATH, and the gate never takes it. With --scan
it asks GET api.github.com/repos/<owner/repo>/commits/<sha> for each distinct
commit not on the main ref and prints the split: 422 is "No commit found for
SHA", 200 is that the object exists. Any other status, or no response, is
UNANSWERED, never 422, and makes the census exit 2. The token is whatever
GH_TOKEN / GITHUB_TOKEN already name in the environment; none is sought.
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import pathlib
import re
import subprocess
import sys
import urllib.error
import urllib.request

import exit_contract as ec
import refusal

ROOT = pathlib.Path(__file__).resolve().parents[1]
FAMILY = "docs/scorecard/cymbal-369"
SCAN_ROOT = "docs/scorecard"
DEFAULT_MAIN_REF = "origin/main"
ISSUE = 1940
RECORDED = "2026-11-28"
ANNOTATION = "source_provenance"
API = "https://api.github.com"

#: The recognised historical unknowns, keyed by path under SCAN_ROOT and
#: carrying the full SHA, so an annotation copied to another record does not
#: match. Three from #1940, five from #2027.
HISTORICAL_UNKNOWN = {
    "cymbal-369/low-tail/low-tail.json": {
        "commit": "e3c565ce138320c667f11092884b0cd5727eefa0",
        "landed_by": "1c8a941a", "pull": 418, "issue": 1940,
    },
    "cymbal-369/low-tail/m-origin.json": {
        "commit": "2d4abdb11d92414fd8f702b453161d1e0eb2ae41",
        "landed_by": "1c8a941a", "pull": 418, "issue": 1940,
    },
    "cymbal-369/vca-clip/vca-clip.json": {
        "commit": "ac9bf86526b1ebb64b632d8a2e024d0c265590ee",
        "landed_by": "cfc38fdd", "pull": 423, "issue": 1940,
    },
    "cymbal-369/candidate3/candidate3.json": {
        "commit": "0eb7719dc443ecedf72a0a60d2f1f22691889f3e",
        "landed_by": "b3a91221", "pull": 402, "issue": 2027,
    },
    "cymbal-369/mid-band/mid-band.json": {
        "commit": "cf057cef6450b9732d3f94bbae300ba7d4fd6545",
        "landed_by": "1bc76b2f", "pull": 410, "issue": 2027,
    },
    "gate-379/mars-calibration/calibration.json": {
        "commit": "cdeaa197f871d00082774755fb24ee7554cfad90",
        "landed_by": "231f3117", "pull": 544, "issue": 2027,
    },
    "gate-379/mars-calibration/calibrationforcek12.json": {
        "commit": "cdeaa197f871d00082774755fb24ee7554cfad90",
        "landed_by": "231f3117", "pull": 544, "issue": 2027,
    },
    "gate-379/mars-calibration/calibrationforcek5.json": {
        "commit": "cdeaa197f871d00082774755fb24ee7554cfad90",
        "landed_by": "231f3117", "pull": 544, "issue": 2027,
    },
}

#: Records whose commit exists on origin and is not on main, keyed by path
#: under SCAN_ROOT with the full SHA. Reported by `--all`, never failed.
#:
#: The census of #2027, as the GitHub commits API answered on 2026-11-28 (200
#: for each). 14 distinct commits behind 33 records. Not one is on a ref origin
#: advertised that day: in a repository holding all of them, `git fsck
#: --unreachable` named each of the 14, while every commit behind the 38
#: records that resolve was reachable from hundreds of refs.
#: They are held, not filed: GitHub's garbage collection decides how long. If
#: `--scan --ask-origin` ever answers 422 for one, it moves to
#: HISTORICAL_UNKNOWN and its record is annotated like the eight there.
HELD_ON_ORIGIN = {
    # cymbal-369 (2)
    "cymbal-369/candidate/candidate-notilt.json": {"commit": "0c788a9f110e25eb2fc1f7f8866179fe11ae6641"},
    "cymbal-369/candidate/candidate.json": {"commit": "0c788a9f110e25eb2fc1f7f8866179fe11ae6641"},
    # gate-379 (4)
    "gate-379/mars-calibration-v2/between-p0.75.json": {"commit": "3bdb7e9b4e1dc588a97c47b20faf0f12a75eebb4"},
    "gate-379/mars-calibration-v2/between-p1.0.json": {"commit": "3bdb7e9b4e1dc588a97c47b20faf0f12a75eebb4"},
    "gate-379/mars-calibration-v2/between.json": {"commit": "3bdb7e9b4e1dc588a97c47b20faf0f12a75eebb4"},
    "gate-379/rank-current/rank.json": {"commit": "3bdb7e9b4e1dc588a97c47b20faf0f12a75eebb4"},
    # m5-artifacts-333 (24)
    "m5-artifacts-333/operating-level/p2x-d0.25.json": {"commit": "db59dcc2a9a7d661945408938e486556f0c45e2d"},
    "m5-artifacts-333/operating-level/p2x-d0.35.json": {"commit": "6d8bf4d6343c4ca703357f54f059b110749c0d67"},
    "m5-artifacts-333/operating-level/p2x-d0.5.json": {"commit": "6d8bf4d6343c4ca703357f54f059b110749c0d67"},
    "m5-artifacts-333/operating-level/p2x-d0.75.json": {"commit": "6d8bf4d6343c4ca703357f54f059b110749c0d67"},
    "m5-artifacts-333/operating-level/p2x-selection.json": {"commit": "db59dcc2a9a7d661945408938e486556f0c45e2d"},
    "m5-artifacts-333/probe/controls-r1-84-saw.json": {"commit": "792df7a414c95dcfd1de3061596ab9ac5ce9b37e"},
    "m5-artifacts-333/probe/controls-r1-96-pulse.json": {"commit": "792df7a414c95dcfd1de3061596ab9ac5ce9b37e"},
    "m5-artifacts-333/probe/drive.json": {"commit": "3d8bcb648b56a9894e4450894171710e23c662df"},
    "m5-artifacts-333/probe/summary.json": {"commit": "d1fe01354c30a1000e4befe8494a074ddbcd9476"},
    "m5-artifacts-333/pulse2x-headroom/decimator.json": {"commit": "a4e2f0a8f21635202764f8e897e443e98d2d9099"},
    "m5-artifacts-333/pulse2x-headroom/fine-a.json": {"commit": "97a707817e51ea34026dc13d72198cd64cfb8df7"},
    "m5-artifacts-333/pulse2x-headroom/fine-b.json": {"commit": "97a707817e51ea34026dc13d72198cd64cfb8df7"},
    "m5-artifacts-333/pulse2x-headroom/fine-c.json": {"commit": "97a707817e51ea34026dc13d72198cd64cfb8df7"},
    "m5-artifacts-333/pulse2x-headroom/mix-074.json": {"commit": "cd18464bb6c1bd61611008f7d80b087a9f46d3cc"},
    "m5-artifacts-333/pulse2x-headroom/mix.json": {"commit": "a4e2f0a8f21635202764f8e897e443e98d2d9099"},
    "m5-artifacts-333/pulse2x-headroom/phrases-074.json": {"commit": "cd18464bb6c1bd61611008f7d80b087a9f46d3cc"},
    "m5-artifacts-333/pulse2x-headroom/phrases.json": {"commit": "a4e2f0a8f21635202764f8e897e443e98d2d9099"},
    "m5-artifacts-333/pulse2x-headroom/probe-074.json": {"commit": "cd18464bb6c1bd61611008f7d80b087a9f46d3cc"},
    "m5-artifacts-333/saw-drive/confirm/confirm.json": {"commit": "f5545ba5d3c3ec45067f39ec83c96cfce70cd823"},
    "m5-artifacts-333/saw-drive/d0.3.json": {"commit": "69523c3d11711a8d23c8ed3a79635bfad5f9ca2b"},
    "m5-artifacts-333/saw-drive/d0.35.json": {"commit": "69523c3d11711a8d23c8ed3a79635bfad5f9ca2b"},
    "m5-artifacts-333/saw-drive/d0.5.json": {"commit": "69523c3d11711a8d23c8ed3a79635bfad5f9ca2b"},
    "m5-artifacts-333/saw-drive/d0.75.json": {"commit": "69523c3d11711a8d23c8ed3a79635bfad5f9ca2b"},
    "m5-artifacts-333/saw-drive/selection.json": {"commit": "69523c3d11711a8d23c8ed3a79635bfad5f9ca2b"},
    # pulse-cutoff-347 (1)
    "pulse-cutoff-347/sweep.json": {"commit": "f5545ba5d3c3ec45067f39ec83c96cfce70cd823"},
    # tom-body-334 (2)
    "tom-body-334/decompose.json": {"commit": "9526bf86e27f3f376c1ab3084806eaa75624b29e"},
    "tom-body-334/numerator.json": {"commit": "15d94aab8d40902c878b55f88d1ef61be9a2c2fa"},
}
#: Records whose `commit` is abbreviated, keyed by path under SCAN_ROOT with
#: the value exactly as written. Reported by `--all`, never failed: the full
#: SHA cannot be recovered without guessing, and a guess would be a record
#: citing a tree it was not measured from.
ABBREVIATED = {
    # clap-l2 (7)
    "clap-l2/clap-phrase.json": "1f8e267d-dirty",
    "clap-l2/deadline-arty-uart-pre.json": "a4388816",
    "clap-l2/deadline-arty-uart.json": "5124f48d-dirty",
    "clap-l2/deadline-stress-saw-pre.json": "a4388816",
    "clap-l2/deadline-stress-saw.json": "5124f48d-dirty",
    "clap-l2/headroom/headroom-bar808-full.json": "3886191",
    "clap-l2/headroom/headroom-demo.json": "3886191",
}
RESOLVED = "RESOLVED"
HISTORICAL = "HISTORICAL-UNKNOWN"
HELD = "ON-ORIGIN-NOT-MAIN"
LOCAL = "NOT-ON-MAIN"
UNRESOLVABLE = "UNRESOLVABLE"
UNRESOLVED = "UNRESOLVED"
DEFECT = "DEFECT"
UNAVAILABLE = "UNAVAILABLE"

HEX40 = frozenset("0123456789abcdef")
REF_NAMESPACES = ("refs/heads", "refs/remotes", "refs/tags")
#: A key anywhere in a record whose value is a full SHA and whose name says
#: commit or head: a source-commit claim this gate does not read.
OTHER_COMMIT_KEY = re.compile(r"commit|head", re.I)

LIMIT = ("NOTE: a resolvable commit says the source tree can be checked out. It does not "
         "say the measurement was right. A HISTORICAL-UNKNOWN is accepted and is NOT a "
         "verified source; its tree cannot be recovered from main's history.")
OUTCOME = {ec.PASS: "PASS: every claim resolves or is a recorded historical unknown",
           ec.FAIL: "FAIL: a claim is unresolved or self-contradictory (see above)",
           ec.REFUSED: "REFUSED: this checkout cannot answer; no verdict was reached"}
LIMIT_ALL = ("NOTE: a resolvable commit says the source tree can be checked out. It does not "
             "say the measurement was right. HISTORICAL-UNKNOWN, ON-ORIGIN-NOT-MAIN and "
             "UNRESOLVABLE rows are reported and are NOT verified sources: each passes only by "
             "being keyed by path and SHA in this file, and a new record in the same state fails.")
OUTCOME_ALL = {ec.PASS: "PASS: every claim resolves or is accounted for (see above)",
               ec.FAIL: OUTCOME[ec.FAIL],
               ec.REFUSED: OUTCOME[ec.REFUSED]}


class Refused(refusal.Refused, Exception):
    """A precondition of the lookup failed; nothing was judged."""


def _git(repo, *args):
    """(rc, stdout, stderr) of `git -C repo ...`. GIT_DIR and GIT_WORK_TREE are
    dropped from the environment: either one overrides `-C` and would silently
    point the lookup at a repository other than the one named."""
    env = {k: v for k, v in os.environ.items() if k not in ("GIT_DIR", "GIT_WORK_TREE")}
    p = subprocess.run(["git", "-C", str(repo), *args], capture_output=True,
                       text=True, env=env, timeout=120)
    return p.returncode, p.stdout.strip(), p.stderr.strip()


def is_sha40(sha) -> bool:
    return isinstance(sha, str) and len(sha) == 40 and set(sha) <= HEX40


def repo_state(repo, main_ref) -> dict:
    """What this checkout can answer: `git` (is a repository), `shallow`, and
    `main`, the full SHA of the main ref or None when it is absent."""
    rc, shallow, err = _git(repo, "rev-parse", "--is-shallow-repository")
    if rc != 0:
        return {"git": False, "shallow": None, "main": None,
                "why": f"not a git repository ({err or f'git exit {rc}'})"}
    rc, head, _ = _git(repo, "rev-parse", "--verify", "--quiet", f"{main_ref}^{{commit}}")
    main = head if rc == 0 and is_sha40(head) else None
    return {"git": True, "shallow": shallow == "true", "main": main,
            "why": None if main else f"no {main_ref} in this clone"}


def lookup(repo, sha, main_ref, state) -> str:
    """Where `<sha>^{commit}` stands relative to the main ref: `ancestor`,
    `outside-main`, `absent`, `shallow` (not reachable, and the history is cut
    so that proves nothing) or `no-main`. `outside-main` says the object is in
    the clone; it does not say a ref reaches it -- see refs_reaching."""
    if state["main"] is None:
        return "no-main"
    rc, _, err = _git(repo, "merge-base", "--is-ancestor", f"{sha}^{{commit}}", main_ref)
    if rc == 0:
        return "ancestor"                      # sound at any depth
    if rc not in (1, 128):
        raise Refused(f"git merge-base failed on {sha[:8]} against {main_ref}: {err or rc}")
    if state["shallow"]:
        return "shallow"                       # the walk stopped at the boundary
    present, _, _ = _git(repo, "cat-file", "-e", f"{sha}^{{commit}}")
    return "outside-main" if present == 0 else "absent"


def refs_reaching(repo, sha) -> list:
    """The refs under REF_NAMESPACES whose tip has `<sha>` as an ancestor, by
    refname. An object that is present but in none of them -- an amended-away
    commit, before `git gc` -- is on no ref of this clone."""
    rc, out, err = _git(repo, "for-each-ref", f"--contains={sha}", "--format=%(refname)",
                        *REF_NAMESPACES)
    if rc != 0:
        raise Refused(f"git for-each-ref --contains failed on {sha[:8]}: {err or rc}")
    return out.splitlines() if out else []


def _json_object(path: pathlib.Path):
    try:
        d = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) else None


def scoped_records(repo, family) -> list:
    """(path, record) for every JSON under `family` carrying a top-level
    `controls_pass`. REFUSES on an unreadable file or an empty population: both
    would otherwise read as 'nothing wrong here'."""
    base = pathlib.Path(repo) / family
    out = []
    for p in (sorted(base.rglob("*.json")) if base.is_dir() else []):
        rel = p.relative_to(repo).as_posix()
        try:
            d = json.loads(p.read_text())
        except (OSError, ValueError) as exc:
            raise Refused(f"{rel}: not readable as JSON ({exc})") from exc
        if isinstance(d, dict) and "controls_pass" in d:
            out.append((rel, d))
    if not out:
        raise Refused(f"no JSON with a top-level controls_pass under {family}/")
    return out


def _other_commit_keys(d, depth=0) -> list:
    """Keys anywhere in `d`, four levels down, that state a full SHA under a
    name this gate does not read."""
    found = []
    if isinstance(d, dict):
        for k, v in d.items():
            if isinstance(v, str) and is_sha40(v) and OTHER_COMMIT_KEY.search(k) \
                    and "sha256" not in k.lower():
                found.append(k)
            elif isinstance(v, (dict, list)) and depth < 4:
                found += _other_commit_keys(v, depth + 1)
    elif isinstance(d, list):
        for v in d:
            if isinstance(v, (dict, list)) and depth < 4:
                found += _other_commit_keys(v, depth + 1)
    return found


def claims(repo, scan_root) -> tuple:
    """(claims, blind) over every JSON under `scan_root`. A claim is (path,
    where, record) for each place a JSON object states a commit: `where` is
    "top" for a top-level `commit` and "provenance" for `provenance.commit`.
    `blind` counts the files no claim comes from: `skipped` are not objects,
    `files` state a full SHA under another key (`keys`, by name). REFUSES on an
    unreadable file or an empty population: both would otherwise read as
    'nothing wrong here'."""
    base = pathlib.Path(repo) / scan_root
    out = []
    blind = {"skipped": 0, "files": 0, "keys": collections.Counter()}
    for p in (sorted(base.rglob("*.json")) if base.is_dir() else []):
        rel = p.relative_to(repo).as_posix()
        try:
            d = json.loads(p.read_text())
        except (OSError, ValueError) as exc:
            raise Refused(f"{rel}: not readable as JSON ({exc})") from exc
        if not isinstance(d, dict):
            blind["skipped"] += 1
            continue
        prov = d.get("provenance")
        places = [w for w, holder in (("top", d), ("provenance", prov))
                  if isinstance(holder, dict) and "commit" in holder]
        if places:
            out += [(rel, w, d) for w in places]
            continue
        keys = _other_commit_keys(d)
        if keys:
            blind["files"] += 1
            blind["keys"].update(set(keys))
    if not out:
        raise Refused(f"no JSON object under {scan_root}/ states a commit "
                      "(a top-level `commit`, or `provenance.commit`)")
    return out, blind


def annotation_defect(record, entry) -> str | None:
    """Why the record's annotation does not stand for the table entry, or None.
    An annotation may state a failed lookup with its date and the issue that
    recorded it; nothing else."""
    a = record.get(ANNOTATION)
    if not isinstance(a, dict):
        return f"{ANNOTATION} is not an object"
    want = {"status": "unresolved", "recorded": RECORDED, "issue": entry["issue"],
            "recorded_commit": entry["commit"]}
    for k, v in want.items():
        if a.get(k) != v:
            return f"{ANNOTATION}.{k} is {a.get(k)!r}; a historical unknown here must say {v!r}"
    lk = a.get("lookup")
    if not isinstance(lk, dict) or lk.get("date") != RECORDED or lk.get("is_ancestor") is not False:
        return (f"{ANNOTATION}.lookup must record date {RECORDED} and is_ancestor false; "
                "an annotation may state a failed lookup, never a verified source")
    return None


def _key(path, root) -> str | None:
    """`path` relative to `root`, the form both tables are keyed by; None when
    the record is not under it."""
    return path[len(root) + 1:] if path.startswith(root + "/") else None


def _annotated_unresolved(record) -> bool:
    a = record.get(ANNOTATION)
    return isinstance(a, dict) and a.get("status") == "unresolved"


def _off_main(repo, record, key, sha, place, main_ref) -> tuple:
    """(verdict, detail) for a full SHA that lookup() says is not an ancestor of
    `main_ref`, shared by both gates: HISTORICAL, HELD or LOCAL when a table or
    a ref of this clone accounts for it, UNRESOLVED or DEFECT otherwise."""
    entry = HISTORICAL_UNKNOWN.get(key) if key else None
    if entry is not None and entry["commit"] == sha:
        if ANNOTATION not in record:
            return UNRESOLVED, f"not on {main_ref}, and no {ANNOTATION} annotation accounts for it"
        defect = annotation_defect(record, entry)
        if defect:
            return DEFECT, defect
        return HISTORICAL, (f"not on {main_ref}; annotated #{entry['issue']}, recorded {RECORDED} "
                            "-- an unknown, not a verified source")
    note = (f"; its {ANNOTATION} annotation is not a recognised historical exception"
            if ANNOTATION in record else
            f"; no {ANNOTATION} annotation accounts for it (--scan --ask-origin says which: "
            "422, annotate it as a historical unknown; 200, key it in HELD_ON_ORIGIN)")
    if place == "outside-main":
        reaching = refs_reaching(repo, sha)
        how = (f"on {len(reaching)} ref(s) of this clone ({', '.join(reaching[:2])}), "
               if reaching else "its object is in this clone but no ref of this clone reaches it, ")
    else:
        reaching = []
        how = "in no ref of this clone, "
    held = HELD_ON_ORIGIN.get(key) if key else None
    if reaching:
        return LOCAL, f"{how}not on {main_ref}: not on main yet -- reported, not failed"
    if held is not None and held["commit"] == sha:
        return HELD, (f"not an ancestor of {main_ref}; the GitHub commits API answered 200 on "
                      f"{RECORDED}, so origin still holds the object, on no ref a fetch reaches "
                      "-- reported, not failed, and not a verified source")
    return UNRESOLVED, f"{how}not on {main_ref}{note}"


def judge(repo, path, record, main_ref, state) -> dict:
    """One cymbal-369 record carrying `controls_pass` -> {path, sha, verdict, detail}.
    This family is held to main: a commit another table or a local ref can
    account for is still UNRESOLVED here."""
    sha = record.get("commit")
    if not is_sha40(sha):
        return {"path": path, "sha": sha, "verdict": DEFECT,
                "detail": "commit is not a full 40-hex SHA"}
    if record.get("sources_dirty") is not False:
        return {"path": path, "sha": sha, "verdict": DEFECT,
                "detail": "sources_dirty is not false: the tree is not the commit's"}
    where = lookup(repo, sha, main_ref, state)
    if where == "ancestor":
        if _annotated_unresolved(record):
            return {"path": path, "sha": sha, "verdict": DEFECT,
                    "detail": f"annotated unresolved, but {sha[:8]} is an ancestor of {main_ref}: update the record"}
        return {"path": path, "sha": sha, "verdict": RESOLVED,
                "detail": f"ancestor of {main_ref}"}
    if where in ("no-main", "shallow"):
        detail = (f"{state['why']}: cannot say whether {sha[:8]} is on main" if where == "no-main" else
                  f"shallow clone: {sha[:8]} not reachable within the fetched history, "
                  "which does not show it is off main (need full history)")
        return {"path": path, "sha": sha, "verdict": UNAVAILABLE, "detail": detail}
    verdict, detail = _off_main(repo, record, _key(path, SCAN_ROOT), sha, where, main_ref)
    if verdict in (HELD, LOCAL):
        verdict = UNRESOLVED
    return {"path": path, "sha": sha, "verdict": verdict, "detail": detail}


def judge_all(repo, path, where, record, scan_root, main_ref, state) -> dict:
    """One claim from claims() -> {path, where, sha, verdict, detail}."""
    holder = record if where == "top" else record["provenance"]
    sha = holder.get("commit")

    def out(verdict, detail):
        return {"path": path, "where": where, "sha": sha, "verdict": verdict, "detail": detail}

    key = _key(path, scan_root)
    if not is_sha40(sha):
        if key and ABBREVIATED.get(key) == sha:
            return out(UNRESOLVABLE, f"commit is {sha!r}, not a full 40-hex SHA: it cannot be looked up, "
                                     "and this tool does not guess one -- reported, not failed, and not a verified source")
        return out(UNRESOLVED, f"commit is {sha!r}, not a full 40-hex SHA: cite the full SHA that "
                               "`git rev-parse HEAD` gives")
    place = lookup(repo, sha, main_ref, state)
    if place == "ancestor":
        if _annotated_unresolved(record):
            return out(DEFECT, f"annotated unresolved, but {sha[:8]} is an ancestor of {main_ref}: update the record")
        return out(RESOLVED, f"ancestor of {main_ref}")
    if place == "no-main":
        return out(UNAVAILABLE, f"{state['why']}: cannot say whether {sha[:8]} is on main")
    if place == "shallow":
        return out(UNAVAILABLE, f"shallow clone: {sha[:8]} not reachable within the fetched history, "
                                "which does not show it is off main (need full history)")
    verdict, detail = _off_main(repo, record, key, sha, place, main_ref)
    return out(verdict, detail)


def basis(state, main_ref) -> str:
    if not state["git"]:
        return state["why"]
    at = f"@{state['main']}" if state["main"] else " ABSENT"
    depth = "" if state["shallow"] is None else (" shallow" if state["shallow"] else " full history")
    return f"{main_ref}{at}{depth}"


class Report:
    def __init__(self, rows, state, main_ref):
        self.rows, self.state, self.main_ref = rows, state, main_ref

    def counts(self) -> collections.Counter:
        return collections.Counter(r["verdict"] for r in self.rows)

    @property
    def exit_code(self) -> int:
        c = self.counts()
        if c[UNRESOLVED] or c[DEFECT]:
            return ec.FAIL
        return ec.REFUSED if c[UNAVAILABLE] else ec.PASS

    def lines(self) -> list:
        c = self.counts()
        head = (f"{c[HISTORICAL]} historical unknowns (annotated, never verified), "
                f"{c[RESOLVED]} resolvable, {c[UNRESOLVED]} unresolved, "
                f"{c[DEFECT]} defect, {c[UNAVAILABLE]} unavailable")
        return [head] + [f"  {r['verdict']:<19} {r['path']}  {r['sha']}  {r['detail']}"
                         for r in self.rows]


class AllReport(Report):
    def __init__(self, rows, state, main_ref, blind, scan_root):
        super().__init__(rows, state, main_ref)
        self.blind, self.scan_root = blind, scan_root

    @property
    def notes(self) -> list:
        """Table entries whose record is under the scan root and no longer in
        the class the entry puts it in: the commit moved, or reached main.
        Reported; the gate does not fail. An entry whose record is not here
        says nothing -- the scan root may be a subset (the committed-tree test
        pins the key sets for the tree that ships)."""
        rows = {_key(r["path"], self.scan_root): r for r in self.rows}
        notes = []
        for name, table, want in (("HISTORICAL_UNKNOWN", HISTORICAL_UNKNOWN, lambda e: e["commit"]),
                                  ("HELD_ON_ORIGIN", HELD_ON_ORIGIN, lambda e: e["commit"])):
            for key in sorted(table):
                r = rows.get(key)
                if r is not None and (r["sha"] != want(table[key]) or r["verdict"] == RESOLVED):
                    notes.append(f"stale {name} entry: {key} is tabled at {want(table[key])}, and the record "
                                 f"now {r['detail']}: remove the entry")
        for key in sorted(ABBREVIATED):
            r = rows.get(key)
            if r is not None and r["sha"] != ABBREVIATED[key]:
                notes.append(f"stale ABBREVIATED entry: {key} is tabled at {ABBREVIATED[key]!r}, the record "
                             f"states {r['sha']!r}: remove the entry")
        return notes

    @property
    def blind_note(self) -> str | None:
        """The files under the scan root that state no commit this gate reads,
        or None when there are none. The size of the blind spot, not a verdict."""
        b = self.blind
        if not (b["skipped"] or b["files"]):
            return None
        keys = ", ".join(k for k, _ in b["keys"].most_common(4))
        return (f"{b['skipped'] + b['files']} JSON files under {self.scan_root}/ state no commit this gate "
                f"reads (a top-level `commit`, or `provenance.commit`): "
                f"{b['skipped']} {'is' if b['skipped'] == 1 else 'are'} not an object; "
                f"{b['files']} under another key ({keys}) {'is' if b['files'] == 1 else 'are'} NOT judged "
                "-- the same question, unasked")

    def lines(self) -> list:
        c = self.counts()
        head = (f"{c[RESOLVED]} resolvable, {c[HISTORICAL]} historical unknowns (annotated, never verified), "
                f"{c[HELD]} on origin but not on main (recorded {RECORDED}, never verified), "
                f"{c[LOCAL]} on a ref of this clone only, "
                f"{c[UNRESOLVABLE]} unresolvable as written (abbreviated SHA), "
                f"{c[UNRESOLVED]} unresolved, {c[DEFECT]} defect, {c[UNAVAILABLE]} unavailable")
        rows = [f"  {r['verdict']:<19} {r['path']}  {r['where']}  {r['sha']}  {r['detail']}" for r in self.rows]
        notes = self.notes + ([self.blind_note] if self.blind_note else [])
        return [head] + rows + [f"  NOTE  {n}" for n in notes]


def evaluate(repo, family, main_ref) -> Report:
    state = repo_state(repo, main_ref)
    rows = [judge(repo, path, rec, main_ref, state) for path, rec in scoped_records(repo, family)]
    return Report(rows, state, main_ref)


def evaluate_all(repo, scan_root, main_ref) -> AllReport:
    state = repo_state(repo, main_ref)
    found, blind = claims(repo, scan_root)
    rows = [judge_all(repo, path, where, rec, scan_root, main_ref, state) for path, where, rec in found]
    return AllReport(rows, state, main_ref, blind, scan_root)


def census(repo, scan_root, main_ref) -> tuple:
    """Every JSON under `scan_root` that states a source commit, resolved the
    same way. Returns (rows, state); each row is (path, where, sha, dirty,
    has_controls_pass, answer). Judges nothing."""
    state = repo_state(repo, main_ref)
    rows = []
    base = pathlib.Path(repo) / scan_root
    for p in (sorted(base.rglob("*.json")) if base.is_dir() else []):
        d = _json_object(p)
        if d is None:
            continue
        prov = d.get("provenance")
        claims_ = [("top", d.get("commit"), d.get("sources_dirty"))] if "commit" in d else []
        if isinstance(prov, dict) and "commit" in prov:
            claims_.append(("provenance", prov.get("commit"), prov.get("sources_dirty")))
        for where, sha, dirty in claims_:
            if not is_sha40(sha):
                answer = "short-sha"
            elif state["main"] is None:
                answer = "no-main"
            else:
                answer = lookup(repo, sha, main_ref, state)
            rows.append((p.relative_to(repo).as_posix(), where, sha, dirty, "controls_pass" in d, answer))
    return rows, state


def repo_slug(repo) -> str | None:
    """`owner/repo` of the `origin` remote when it is on github.com, else None."""
    rc, url, _ = _git(repo, "remote", "get-url", "origin")
    m = re.search(r"github\.com[:/]([^/]+)/([^/]+?)(?:\.git)?/?$", url) if rc == 0 else None
    return f"{m[1]}/{m[2]}" if m else None


def github_commit_status(slug, sha, timeout=30) -> int | None:
    """The HTTP status of GET /repos/<slug>/commits/<sha>, or None when no
    response arrived. 200: the commit exists on origin. 422: "No commit found
    for SHA". Anything else is not an answer to that question, and the caller
    counts it as unanswered rather than as a 422."""
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "check_cymbal_source_provenance",
               "X-GitHub-Api-Version": "2022-11-28"}
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(f"{API}/repos/{slug}/commits/{sha}", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status
    except urllib.error.HTTPError as exc:
        return exc.code
    except (urllib.error.URLError, OSError, ValueError):
        return None


def ask_origin(shas, slug, ask=None) -> dict:
    """{sha: status or None} for each distinct sha, asked once."""
    ask = ask or github_commit_status
    return {sha: ask(slug, sha) for sha in sorted(shas)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--repo", default=str(ROOT))
    ap.add_argument("--family", default=FAMILY)
    ap.add_argument("--main-ref", default=DEFAULT_MAIN_REF,
                    help="the canonical main ref (default origin/main)")
    ap.add_argument("--scan", action="store_true",
                    help="census every source-commit claim under --scan-root; not a gate")
    ap.add_argument("--scan-root", default=SCAN_ROOT)
    ap.add_argument("--all", action="store_true",
                    help="gate every JSON object under --scan-root that states a commit, wherever it "
                         "states it (#2027), not only the --family records carrying controls_pass")
    ap.add_argument("--ask-origin", action="store_true",
                    help="with --scan: ask the GitHub commits API for each distinct commit not on the "
                         "main ref and print how many origin holds (200) against how many it does not "
                         "(422). Uses the network; the gate never does")
    ap.add_argument("--slug", default=None,
                    help="owner/repo for --ask-origin (default: the origin remote)")
    a = ap.parse_args(argv)
    if a.ask_origin and not (a.scan and not a.all):
        ap.error("--ask-origin applies to --scan")
    try:
        if a.all:
            rep = evaluate_all(a.repo, a.scan_root, a.main_ref)
            print(f"source provenance of every record under {a.scan_root}/ that states a commit, "
                  f"against {basis(rep.state, a.main_ref)}")
            for line in rep.lines():
                print(line)
            print(LIMIT_ALL)
            print(OUTCOME_ALL[rep.exit_code])
            return rep.exit_code
        if a.scan:
            rows, state = census(a.repo, a.scan_root, a.main_ref)
            answers = slug = None
            if a.ask_origin:
                slug = a.slug or repo_slug(a.repo)
                if not slug:
                    raise Refused("--ask-origin needs owner/repo and the origin remote does not name "
                                  "github.com: pass --slug")
                answers = ask_origin(sorted({r[2] for r in rows if r[-1] in ("outside-main", "absent")}), slug)
            return _print_census(rows, state, a.scan_root, a.main_ref, answers, slug)
        rep = evaluate(a.repo, a.family, a.main_ref)
    except Refused as exc:
        print(f"REFUSED: {exc}")
        return ec.REFUSED
    print(f"source provenance of {a.family}/ records carrying controls_pass, against {basis(rep.state, a.main_ref)}")
    for line in rep.lines():
        print(line)
    print(LIMIT)
    print(OUTCOME[rep.exit_code])
    return rep.exit_code


def _print_census(rows, state, scan_root, main_ref, answers=None, slug=None) -> int:
    print(f"census of source-commit claims under {scan_root}/ against {basis(state, main_ref)} "
          "-- NOT A GATE: it reports, it does not judge")
    for path, where, sha, dirty, ctrl, ans in rows:
        print(f"  {ans:<12} {where:<9} controls_pass={str(ctrl):<5} dirty={str(dirty):<5} "
              f"{str(sha):<40} {path}")
    by = collections.Counter(r[-1] for r in rows)
    print(f"  {len(rows)} claims in {len({r[0] for r in rows})} files: "
          + ", ".join(f"{n} {k}" for k, n in sorted(by.items())))
    off = [r for r in rows if r[-1] in ("outside-main", "absent")]
    fam = collections.Counter(_under(r[0], scan_root).split("/")[0] for r in off)
    print(f"  not on {main_ref} (outside-main or absent): {len(off)} in {len(fam)} directories under {scan_root}/: "
          + ", ".join(f"{k} {v}" for k, v in sorted(fam.items())))
    rc = ec.PASS if state["main"] is not None and not state["shallow"] else ec.REFUSED
    if answers is None:
        return rc
    print(f"  origin ({slug}), GitHub commits API, asked about {len(answers)} distinct commits not on {main_ref}:")
    for sha, status in answers.items():
        n = sum(1 for r in off if r[2] == sha)
        print(f"    {str(status if status is not None else 'NO ANSWER'):<10} {sha}  ({n} record{'s' if n != 1 else ''})")
    held = sum(1 for r in off if answers.get(r[2]) == 200)
    gone = sum(1 for r in off if answers.get(r[2]) == 422)
    print(f"  of the {len(off)} claims not on {main_ref} -- origin does not hold the commit (422): {gone}; "
          f"exists on origin (200): {held}; unanswered: {len(off) - held - gone}")
    return ec.REFUSED if len(off) - held - gone or rc == ec.REFUSED else ec.PASS


def _under(path, root):
    return path[len(root):].lstrip("/") if path.startswith(root) else path


if __name__ == "__main__":
    sys.exit(main())
