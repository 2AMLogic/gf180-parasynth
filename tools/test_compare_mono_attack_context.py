"""`compare_mono_attack_context.py` keys its rows by condition, per wave (#2222).

`compare()` renders a voice per row, so this file does not run it. It pins the
construction the per-wave table rests on, and the committed report that
construction wrote.
"""
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import compare_mono_attack_context as producer                        # noqa: E402

REPORT = ROOT / "docs" / "scorecard" / "mono-attack-context" / "model" / "report.json"


def test_rows_are_keyed_once_per_wave_and_condition():
    """#2222 (b). `compare()` builds `{r["condition"]: r}` over the rows of one
    wave from a list it appended to once per `CONDITIONS.items()` entry, for
    each wave of `WAVE_SETTINGS`. Both are dicts, so neither a condition nor a
    wave can repeat, and nothing else keys the rows before that. This pins the
    two constructions the guarantee rests on, and the committed model report
    they wrote: one row per (wave, condition), for every wave."""
    conditions, waves = producer.context.CONDITIONS, producer.context.ref.WAVE_SETTINGS
    assert isinstance(conditions, dict) and isinstance(waves, dict)
    rows = json.loads(REPORT.read_text())["rows"]
    assert {(r["wave"], r["condition"]) for r in rows} == {
        (w, c) for w in waves for c in conditions}
    assert len(rows) == len(waves) * len(conditions)
