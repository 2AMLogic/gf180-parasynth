"""`tools/scorecard_delta.py` reads cases.csv by case_id (#2222).

The delta has no refusal path of its own: every problem it can have with its
inputs used to surface as a KeyError or as a silent collapse. This file pins
the one #2222 adds -- a case id the table holds more than once -- and the
disjoint fact that a table of distinct ids is still reported over.
"""
import copy
import csv
import pathlib
import re
import sys

import pytest

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import scorecard_delta as sd                                        # noqa: E402

CASES = ROOT / "docs" / "scorecard" / "cases.csv"


def _box(tmp_path: pathlib.Path, times: int) -> str:
    """A private docs/scorecard/cases.csv under `tmp_path`: the committed rows
    with the first held `times` times in all. Returns the first case id."""
    with open(CASES) as fh:
        rows = list(csv.DictReader(fh))
    rows += [copy.deepcopy(rows[0]) for _ in range(times - 1)]
    (tmp_path / "docs" / "scorecard").mkdir(parents=True)
    with open(tmp_path / "docs" / "scorecard" / "cases.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    return rows[0]["case_id"]


def _delta(tmp_path: pathlib.Path, monkeypatch) -> int:
    """`main()` reads `sys.argv` (no parameter): the two empty result
    directories are given to it that way."""
    monkeypatch.setattr(sd, "ROOT", tmp_path)
    before, after = tmp_path / "before", tmp_path / "after"
    before.mkdir()
    after.mkdir()
    monkeypatch.setattr(sys, "argv", ["scorecard_delta.py", str(before), str(after)])
    return sd.main()


@pytest.mark.parametrize("times", [2, 3])
def test_delta_refuses_a_repeated_case_id(tmp_path, monkeypatch, capsys, times):
    """#2222. `_cases` keyed the rows of cases.csv by case_id blind, so of n rows
    of one id only the later was evaluated against both directories and the
    earlier rows never seen. REFUSED (2), naming the id and its count, before
    any verdict is compared."""
    cid = _box(tmp_path, times)
    assert _delta(tmp_path, monkeypatch) == 2
    out = capsys.readouterr().out
    assert re.search(rf"REFUSED: cases.csv holds case {cid!r} {times} times", out), out
    assert "VERDICTS" not in out and "METRIC" not in out, out


def test_delta_reports_over_a_cases_csv_whose_ids_are_distinct(tmp_path, monkeypatch, capsys):
    """Disjoint control: the committed table, whose 100 ids are distinct, is read
    and the (empty) comparison reported -- the guard refuses the repeat, not
    the table."""
    _box(tmp_path, 1)
    assert _delta(tmp_path, monkeypatch) == 0
    out = capsys.readouterr().out
    assert "REFUSED" not in out and "VERDICTS THAT MOVED" in out and "EVERY METRIC" in out, out
