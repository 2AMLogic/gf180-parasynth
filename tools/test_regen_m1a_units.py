import copy
import json
import shutil
from pathlib import Path

import exit_contract
import regen_m1a_units as regen

RECORD = Path(__file__).resolve().parent.parent / "docs" / "scorecard" / "results" / "M1A.json"


def _new():
    return {"provenance": {"command": "tools/run_case.py"}}


def test_null_provenance_in_published_record_skips_outcome_code_carry():
    new = _new()
    old = {"provenance": None}
    regen.carry_scoring_stamps(new, old)
    assert "outcome_code" not in new["provenance"]
    assert new["provenance"]["command"] == "tools/regen_m1a_units.py (cached-audio reanalysis)"


def test_absent_provenance_in_published_record_skips_outcome_code_carry():
    new = _new()
    old = {}
    regen.carry_scoring_stamps(new, old)
    assert "outcome_code" not in new["provenance"]
    assert new["provenance"]["command"] == "tools/regen_m1a_units.py (cached-audio reanalysis)"


def test_outcome_code_is_carried_from_a_well_formed_published_record():
    new = _new()
    old = {"provenance": {"outcome_code": 0, "command": "tools/run_case.py"}}
    regen.carry_scoring_stamps(new, old)
    assert new["provenance"]["outcome_code"] == 0
    assert new["provenance"]["command"] == "tools/regen_m1a_units.py (cached-audio reanalysis)"


def _published(tmp_path, monkeypatch, record=None):
    """A private copy of the published M1A record as RECORD, rewritten to
    `record` when given; returns (path, the bytes on disk)."""
    path = tmp_path / "M1A.json"
    shutil.copy2(RECORD, path)
    if record is not None:
        path.write_text(json.dumps(record))
    monkeypatch.setattr(regen, "RECORD", path)
    return path, path.read_bytes()


def test_a_moved_published_number_is_a_result_labelled_fail(tmp_path, monkeypatch, capsys):
    """The two gates are MEASURED disagreements: exit FAIL (1), labelled FAIL
    (issue #2325).

    Each is reached only after the cached-audio reanalysis RAN and its output
    was COMPARED with the published record, so something was measured and it
    disagreed -- a RESULT, and 1 is the right status for it. On origin/main @
    32b75b7f both printed "regen_m1a_units: REFUSED -- ..." beside that status
    (red-first on the label, 2026-11-29). The reanalysis is replaced at
    `bass.run` because its cached WAV is not tracked; the comparison, both
    gates and the write are the real main()."""
    committed = json.loads(RECORD.read_text())
    moved = copy.deepcopy(committed)
    moved["metrics"]["bass level"]["value"] += 0.25
    path, _ = _published(tmp_path, monkeypatch, moved)
    monkeypatch.setattr(regen.bass, "run", lambda *a, **k: copy.deepcopy(committed))
    before = path.read_bytes()
    assert regen.main() == exit_contract.FAIL
    err = capsys.readouterr().err
    assert "regen_m1a_units: FAIL -- published numbers moved (1)" in err
    assert "REFUSED" not in err
    assert path.read_bytes() == before, "no write"


def test_a_reanalysed_audio_hash_that_differs_is_a_result_labelled_fail(tmp_path, monkeypatch, capsys):
    """The second gate (see the test above): the reanalysis returns a hash
    for the rewritten WAV that is not the published one."""
    reanalysed = copy.deepcopy(json.loads(RECORD.read_text()))
    reanalysed["diagnostics"]["model_audio_sha256"] = "0" * 64
    path, before = _published(tmp_path, monkeypatch)
    monkeypatch.setattr(regen.bass, "run", lambda *a, **k: reanalysed)
    assert regen.main() == exit_contract.FAIL
    err = capsys.readouterr().err
    assert "regen_m1a_units: FAIL -- reanalysed audio hash differs from the published one" in err
    assert "REFUSED" not in err
    assert path.read_bytes() == before, "no write"


def test_a_refused_reanalysis_keeps_the_refused_status_and_label(tmp_path, monkeypatch, capsys):
    """The contrast the two gates are read against: the true precondition --
    the reanalysis cannot run at all -- is REFUSED (2), from the same main()."""
    path, before = _published(tmp_path, monkeypatch)

    def refuse(*_a, **_k):
        raise regen.refusal.Refused("cached model audio hash mismatch")
    monkeypatch.setattr(regen.bass, "run", refuse)
    assert regen.main() == exit_contract.REFUSED
    assert "REFUSED: cached model audio hash mismatch" in capsys.readouterr().out
    assert path.read_bytes() == before, "no write"
