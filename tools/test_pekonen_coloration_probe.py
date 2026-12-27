"""Tests for tools/pekonen_coloration_probe.py (issue #243)."""
import copy
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(__file__))
import pekonen_coloration_probe as pk  # noqa: E402


def test_every_injected_control_behaves():
    c = pk.controls()
    assert all(c.values()), c


def test_known_pole_is_adopted_and_recovered_but_reference_is_not():
    f0s = {n: 440.0 * 2 ** ((n - 69) / 12) for n in (33, 45, 57, 69, 81)}
    rows = [(n, k, f0s[n], pk.stage_db(0.55, k, f0s[n])) for n in f0s for k in range(2, 13)]
    assert pk.verdict(rows)["adopt"]
    mini, ours = pk.load_reference()
    rows, excl = pk.build_residuals(mini, ours)
    assert excl == [93]
    assert not pk.verdict(rows)["adopt"]


def test_stale_reference_is_refused():
    mini, ours = pk.load_reference()
    bad = {n: dict(r, h4=r["h4"] - 1.0) for n, r in ours.items()}
    try:
        pk.build_residuals(mini, bad)
    except pk.Refused:
        return
    raise AssertionError("stale ours was scored")


def _saw_row_twice(tmp_path, device, at, tweak=None):
    """The committed reference results with one of `device`'s saw rows held
    twice: the copy goes before the original (`first`), after it (`second`) or
    at the end (`last`), optionally `tweak`ed. Returns (path, note)."""
    with open(pk.RESULTS) as fh:
        doc = json.load(fh)
    rows = doc["osc"]
    src = next(i for i, r in enumerate(rows) if r["device"] == device and r["wave"] == "saw")
    twin = copy.deepcopy(rows[src])
    if tweak:
        tweak(twin)
    rows.insert({"first": src, "second": src + 1, "last": len(rows)}[at], twin)
    p = tmp_path / "reference-voice-results.json"
    p.write_text(json.dumps(doc))
    return str(p), rows[src]["note"]


@pytest.mark.parametrize("device", ["miniv3", "ours"])
@pytest.mark.parametrize("at", ["first", "second", "last"])
def test_load_reference_refuses_a_note_held_in_two_saw_rows(tmp_path, device, at):
    """#2222. `load_reference` keyed each device's saw rows by note blind, so of
    two rows for one note only the later was read -- and the pitch count the
    "fewer than 5 pitches" gate counts moved with it, silently. The refusal
    names the note and its count."""
    path, note = _saw_row_twice(tmp_path, device, at)
    with pytest.raises(pk.Refused, match=rf"note {note}\b.*\b2\b"):
        pk.load_reference(path)


def test_control_the_dropped_row_is_the_one_that_is_not_a_saw(tmp_path):
    """The consequence, as a control: the FIRST copy says the note is not a saw
    (its h6 sits well off the ideal, `not_a_saw`) and the later copy is the
    committed saw row. The unfixed loader read the later and took the pitch for
    a qualifying saw (measured on origin/main, 88954f94: loaded, and the note
    is in the table); with the two reversed the same file leaves it out."""
    def not_a_saw(row):
        row["h6"] = pk.ideal_saw_db(6) - 10.0

    path, note = _saw_row_twice(tmp_path, "miniv3", "first", not_a_saw)
    with pytest.raises(pk.Refused, match=rf"note {note}\b"):
        pk.load_reference(path)


def test_committed_reference_loads_over_distinct_notes():
    """Disjoint control: the committed file holds one saw row per (device,
    note), so the guard refuses nothing on it."""
    mini, ours = pk.load_reference()
    with open(pk.RESULTS) as fh:
        rows = json.load(fh)["osc"]
    for device, table in (("miniv3", mini), ("ours", ours)):
        held = [r["note"] for r in rows if r["device"] == device and r["wave"] == "saw"]
        assert len(held) == len(set(held)) == len(table)
