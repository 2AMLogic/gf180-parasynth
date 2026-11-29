"""Tests for summarize.py's duplicate-metric guard (issue #835, OpenROAD#12303).

The grounding distinction `docs/failure-modes.md` is about: the committed
artifact is the fixture, not a file invented here.
`pnr/orfs/evidence/synth_top/joined-d1e5068/6_report.json` really does carry
`finish__design__instance__area` twice with differing values (the fill-
inclusive census total, then the filler-excluded active area), and
`5_2_route.json` in the same archived run carries
`detailedroute__route__drc_errors` twice (the klayout-tools#2089 family). A
guard that cannot be shown to fire on the real artifact does not count
(`docs/verification-rules.md` rule 8) -- so the first test asserts the
artifact itself, and the order-swapped variant is derived from it, never
hand-written.
"""
from __future__ import annotations

import json
import pathlib
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import area_provenance as ap  # noqa: E402
import summarize as sm  # noqa: E402

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent.parent

#: The committed evidence the issue is about. If this file is absent the
#: apparatus is in the wrong state and these tests must say so, not pass.
JOINED = ROOT / "pnr/orfs/evidence/synth_top/joined-d1e5068"
JOINED_6_REPORT = JOINED / "6_report.json"

AREA_KEY = "finish__design__instance__area"
#: The two serialised meanings, in emission order: fill-inclusive census
#: total first, filler-excluded active area second. From the file, not from
#: the issue text -- this assertion is what makes the guard's fire real.
JOINED_AREA_VALUES = [3382070.0, 2033110.0]


# ---------------------------------------------------------------- apparatus

def test_the_committed_artifact_is_in_the_asserted_state():
    """Precondition of every other test here (asserted, not assumed)."""
    assert JOINED_6_REPORT.is_file(), f"{JOINED_6_REPORT} is missing"
    _, dups = sm.load_metrics(JOINED_6_REPORT)
    assert dups[AREA_KEY] == JOINED_AREA_VALUES
    log = (JOINED / "6_report.log").read_text()
    assert "Total" in log and "report_design_area" in log


# ------------------------------------------------------------ the strict read

def test_the_committed_artifact_makes_the_guard_fire():
    """The differing duplicate is a metric the report presents -> refusal."""
    _, dups = sm.load_metrics(JOINED_6_REPORT)
    refusals = dict(sm.duplicate_refusals(dups))
    assert refusals[AREA_KEY] == JOINED_AREA_VALUES
    # The benign twin: same key name, identical values -- recorded, not refused.
    assert dups["finish__design__instance__count"] == [154246, 154246]
    assert "finish__design__instance__count" not in refusals


def test_the_order_swapped_variant_does_not_silently_pass():
    """The whole point: the guard must not depend on the accident of order.

    Built from the committed artifact by transposing the two textual
    occurrences -- a last-wins reader of this file would get the OTHER value,
    and the guard must refuse it exactly the same.
    """
    raw = JOINED_6_REPORT.read_text()
    first = f'"{AREA_KEY}": 3.38207e+06'
    second = f'"{AREA_KEY}": 2.03311e+06'
    assert raw.count(first) == 1 and raw.count(second) == 1, "artifact format moved"
    swapped = raw.replace(first, "@@A@@").replace(second, first).replace("@@A@@", second)
    with tempfile.TemporaryDirectory() as tmp:
        p = pathlib.Path(tmp) / "6_report.json"
        p.write_text(swapped)
        _, dups = sm.load_metrics(p)
        refusals = dict(sm.duplicate_refusals(dups))
    assert refusals[AREA_KEY] == list(reversed(JOINED_AREA_VALUES))


def test_a_nested_object_does_not_hide_the_roots_duplicates():
    """Rule 8 form 1: the defeating input, committed.

    `object_pairs_hook` fires innermost-first, so the document root is the
    hook's LAST call. A reader that builds the duplicate map from the first
    call reads this input's nested object and reports zero duplicates for
    the root -- exit 0, last-wins 2.0 published, no duplicate block (the
    failure the Judge measured on #849's first pass). The nested duplicate
    here is deliberately identical (9.0, 9.0) so a first-call reader finds
    `dups` non-empty yet nothing to refuse: the check passes, the intent
    fails. MetricsEntry::assembleJSON emits flat documents today, so the
    shape is latent, not live -- exactly what rule 8 commits an input for.
    """
    raw = (f'{{"nest": {{"{AREA_KEY}": 9.0, "{AREA_KEY}": 9.0}},'
           f' "{AREA_KEY}": 1.0, "{AREA_KEY}": 2.0}}')
    with tempfile.TemporaryDirectory() as tmp:
        p = pathlib.Path(tmp) / "6_report.json"
        p.write_text(raw)
        data, dups = sm.load_metrics(p)
        refusals = dict(sm.duplicate_refusals(dups))
    assert data["nest"] == {AREA_KEY: 9.0}, "the nested read is intact"
    assert dups[AREA_KEY] == [1.0, 2.0], \
        "the duplicate map is the root's, not the nested object's"
    assert refusals[AREA_KEY] == [1.0, 2.0], \
        "the root's differing duplicate is refused"


def test_a_duplicated_required_key_with_identical_values_is_not_a_refusal():
    dups = {"finish__design__instance__count": [154246, 154246]}
    assert sm.duplicate_refusals(dups) == []


def test_a_differing_non_presented_key_is_recorded_not_refused():
    # A per-class key pick() can never return (the ':' rule), and a stage key
    # this report does not present: neither is this report's number to refuse.
    assert sm.duplicate_refusals({
        "finish__design__instance__area__class:fill": [1.0, 2.0],
        "cts__design__instance__displacement__max": [3.0, 9.0],
    }) == []
    assert sm.duplicate_refusals({"finish__design__instance__area": [1.0, 2.0]})


def test_a_file_with_no_duplicates_behaves_exactly_as_today():
    data, dups = sm.load_metrics(JOINED_6_REPORT)
    assert dups.keys(), "the committed artifact must carry duplicates for this control"
    with tempfile.TemporaryDirectory() as tmp:
        p = pathlib.Path(tmp) / "clean.json"
        json.dump(data, open(p, "w"))  # the last-wins view is duplicate-free
        data2, dups2 = sm.load_metrics(p)
    assert dups2 == {}
    assert data2 == data


# ----------------------------------------------------------------- the CLI

def _stage(tmp_path, source_6_report=None, dedup_all=False):
    """An ORFS-shaped work tree from the archived fixed-die run (never the
    live tree -- `make controls` runs these in parallel)."""
    work = ap.stage(tmp_path / "work", None)
    logs = work / "logs/gf180/synth_top/base"
    if source_6_report is not None:
        shutil.copyfile(source_6_report, logs / "6_report.json")
    if dedup_all:
        for f in logs.glob("*.json"):
            data, _ = sm.load_metrics(f)
            if data:
                json.dump(data, open(f, "w"))  # the last-wins view, deduplicated
    return work


def _run(work):
    return subprocess.run([sys.executable, str(HERE / "summarize.py"),
                           "synth_top", "base", "--work", str(work)],
                          capture_output=True, text=True)


def test_the_shipped_cli_refuses_on_the_committed_artifact_and_keeps_numbers(tmp_path):
    """Test-plan check 1: the guard fires on the real artifact, and the
    published std-cell area it prints is the same number it printed before
    the guard existed -- refusal moves no published number."""
    work = _stage(tmp_path, JOINED_6_REPORT)
    done = _run(work)
    assert done.returncode == 2
    assert "duplicate-metric" in done.stdout
    assert f"`{AREA_KEY}`" in done.stdout
    assert "2,033,110" in done.stdout, "the last-wins std-cell area must still print, unchanged"


def test_the_shipped_cli_refuses_on_the_order_swapped_artifact(tmp_path):
    """Test-plan check 2: transposed occurrences must refuse, not silently
    publish the other value."""
    raw = JOINED_6_REPORT.read_text()
    first = f'"{AREA_KEY}": 3.38207e+06'
    second = f'"{AREA_KEY}": 2.03311e+06'
    swapped = raw.replace(first, "@@A@@").replace(second, first).replace("@@A@@", second)
    work = _stage(tmp_path)
    (work / "logs/gf180/synth_top/base/6_report.json").write_text(swapped)
    done = _run(work)
    assert done.returncode == 2
    assert "duplicate-metric" in done.stdout
    assert str(list(reversed(JOINED_AREA_VALUES))).replace("'", "") in done.stdout


def test_the_shipped_cli_is_green_on_a_duplicate_free_tree(tmp_path):
    """A run whose metrics carry no duplicates must behave exactly as before
    the guard: exit 0, ratio printed, no duplicate block at all. This is what
    a fixed OpenROAD's output looks like."""
    work = _stage(tmp_path, dedup_all=True)
    done = _run(work)
    out = done.stdout + done.stderr
    assert done.returncode == 0, out[-800:]
    assert "duplicate-metric" not in out
    assert "duplicate metric keys" not in out
    assert ap.RATIO_CLAIM.search(out), "the die ratio is still attributed"


# ---- two keys naming one cell class (#2332) ------------------------------------
TAP = "finish__design__instance__count__class:tap_cell"
TAP_BARE = "design__instance__count__class:tap_cell"


def _with_a_bare_twin(tmp_path):
    """The archived run, deduplicated, plus the same tap-cell count under the
    bare name ORFS also writes (it writes some metrics bare and some under a
    step prefix; the #835 duplicate is of that kind)."""
    work = _stage(tmp_path, dedup_all=True)
    f = work / "logs/gf180/synth_top/base/6_report.json"
    data = json.loads(f.read_text())
    assert TAP in data and TAP_BARE not in data, "the archived tap-cell key is where the control expects"
    data[TAP_BARE] = 1
    f.write_text(json.dumps(data))
    return work


def test_the_shipped_cli_refuses_two_keys_naming_one_cell_class(tmp_path):
    """`cls`/`cla` keyed the finish metrics' per-class rows by the text after
    `class:`, blind, so of two keys naming one class only the later was read
    and the earlier never mentioned. Measured on the unfixed tree: with the
    bare twin (count 1) after `finish__...tap_cell` (4239) the class table
    printed `tap_cell | 1` and the CLI exited 0. Now REFUSED (exit 2), the
    class and its key count named, the rest of the report still printed."""
    done = _run(_with_a_bare_twin(tmp_path))
    out = done.stdout + done.stderr
    assert done.returncode == 2, out[-800:]
    assert "duplicate-class" in out and "`tap_cell`" in out and "2 keys" in out
    assert "design__instance__count__class:tap_cell" in out      # both keys are named
    assert "finish__design__instance__count__class:tap_cell" in out
    assert ap.RATIO_CLAIM.search(out), "the die ratio is still attributed"


def test_the_shipped_cli_is_green_on_the_archived_class_keys(tmp_path):
    """Disjoint control: on the archived run the eighteen class keys name
    eighteen classes -- nine of counts, nine of areas -- so by_class refuses
    none of them, and the tree the duplicate-free control runs on stays at
    exit 0 (test_the_shipped_cli_is_green_on_a_duplicate_free_tree)."""
    fin = json.loads(JOINED_6_REPORT.read_text())
    cls, cls_dups = sm.by_class(fin, "instance__count__class:")
    cla, cla_dups = sm.by_class(fin, "instance__area__class:")
    assert (cls_dups, cla_dups) == ([], [])
    assert len(cls) == len(cla) == 9 and sorted(cls) == sorted(cla)
