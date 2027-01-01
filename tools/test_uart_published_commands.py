"""tools/test_uart_published_commands.py -- the published-command comparison
(#2411), as its own controls.

The tool's only failure that matters is a false green: "every published
command reproduces" printed for a host that no longer emits them, or with
nothing compared. So: the clean run on this tree is green on all three
families and COUNTS what it compared; each injection reddens exactly the rows
it declares and leaves the family it is blind to green; an injection that
reddens nothing, or a row outside its declaration, is NOT CAUGHT; and a record
that stops publishing what is compared is REFUSED, never passed.

The three full runs (clean, and one per injection) are made once and shared.
"""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import exit_contract  # noqa: E402
import uart_published_commands as upc  # noqa: E402


@pytest.fixture(scope="module")
def runs():
    return {inject: upc.compare(inject) for inject in (None, *sorted(upc.INJECTIONS))}


def _red(results, family):
    return [(r["record"], r["name"]) for r in results if r["family"] == family and r["differs"]]


def _rows(results, family):
    return [(r["record"], r["name"]) for r in results if r["family"] == family]


def test_this_tree_reproduces_every_published_command_and_counts_them(runs, capsys):
    clean = runs[None]
    assert [len(_rows(clean, f)) for f in ("published", "device", "legacy")] == [18, 9, 1]
    assert not [r for r in clean if r["differs"]]
    # the device rows compared something: the image, three increments, the
    # track, the gate on and the gate off, executed in the dry run's order
    for r in clean:
        if r["family"] == "device":
            assert r["emitted"]["rc"] == 0 and len(r["emitted"]["writes"]) >= 30, r["name"]
            assert r["emitted"]["writes"] == [
                w for pub in clean if pub["family"] == "published"
                and (pub["record"], pub["name"]) == (r["record"], r["name"])
                for w in pub["emitted"]["writes"]]
    assert upc.main([]) == exit_contract.PASS
    assert "18 of 18 published commands reproduce" in capsys.readouterr().out


def test_the_argv_comes_out_of_the_record_not_out_of_this_tree():
    """The comparison is held against the release records: the commands it
    runs are the `command` strings the records publish, image flag included."""
    rows = upc.published()
    assert [(record, name) for record, name, _argv, _entry in rows][6] == \
        ("r1-2025.1.json", "held-default")
    for record, name, argv, entry in rows:
        assert upc.PREFIX + " ".join(argv) == entry["command"]
        assert ("--image" in argv) == (record != "baseline-2025.1.json"), (record, name)


def test_vol_lsb_reddens_every_image_sending_record_and_is_invisible_on_the_device(runs):
    moved = runs["vol-lsb"]
    sends_none = [("baseline-2025.1.json", "phrase-m5a")]          # `play`: no patch image
    assert sorted(_red(moved, "published")) == sorted(
        set(_rows(moved, "published")) - set(sends_none))
    assert _red(moved, "legacy") == _rows(moved, "legacy")
    assert _red(moved, "device") == []                             # BLIND, as declared
    lines, caught = upc.matrix(moved, "vol-lsb")
    assert caught and "BLIND" in lines[1] and "17 of 18" in lines[0]


def test_live_vol_lsb_reddens_every_device_row_and_no_record(runs):
    """The family the records cannot see: the live run delivers a write the
    dry run did not plan, and every published hash still matches."""
    moved = runs["live-vol-lsb"]
    assert _red(moved, "device") == _rows(moved, "device") and len(_rows(moved, "device")) == 9
    assert _red(moved, "published") == [] and _red(moved, "legacy") == []
    assert all(r["differs"] == ["writes"] for r in moved if r["family"] == "device")
    assert upc.matrix(moved, "live-vol-lsb")[1]


@pytest.mark.parametrize("inject", sorted(upc.INJECTIONS))
def test_an_injection_that_reddens_nothing_is_not_caught(runs, inject):
    """The clean rows, offered as the injection's result: the control did not
    activate, and that is NOT CAUGHT -- never a pass."""
    assert not upc.matrix(runs[None], inject)[1]


@pytest.mark.parametrize("inject", sorted(upc.INJECTIONS))
def test_an_injection_that_reddens_a_row_outside_its_declaration_is_not_caught(runs, inject):
    blind = {"vol-lsb": "device", "live-vol-lsb": "published"}[inject]
    spilled = copy.deepcopy(runs[inject])
    next(r for r in spilled if r["family"] == blind)["differs"] = ["writes"]
    assert upc.matrix(runs[inject], inject)[1]
    assert not upc.matrix(spilled, inject)[1]


def test_the_phrase_row_going_red_under_vol_lsb_is_not_caught(runs):
    """`play --fixture m5a` sends no image: red there is not this injection."""
    spilled = copy.deepcopy(runs["vol-lsb"])
    next(r for r in spilled if r["name"] == "phrase-m5a")["differs"] = ["cmds_sha256"]
    assert not upc.matrix(spilled, "vol-lsb")[1]


def _records_in(tmp_path, monkeypatch, edit):
    for record in upc.EXPECTED:
        doc = json.loads((upc.RELEASE / record).read_bytes())
        edit(record, doc)
        (tmp_path / record).write_text(json.dumps(doc))
    monkeypatch.setattr(upc, "RELEASE", tmp_path)


def _strip_one_hash(record, doc):
    if record == "r1-2025.1.json":
        del doc["host"]["commands"]["demo"]["cmds_sha256"]


def _strip_every_hash(record, doc):
    table = doc["commands"] if record == "baseline-2025.1.json" else doc["host"]["commands"]
    for entry in table.values():
        entry.pop("cmds_sha256", None)


def _rename_a_held_note(record, doc):
    if record == "r2-2025.1.json":
        table = doc["host"]["commands"]
        table["held-m5a-square"] = table.pop("held-m5a-pulse")


def _reword_a_command(record, doc):
    if record == "baseline-2025.1.json":
        doc["commands"]["demo"]["command"] = "python3 fpga/uart_host.py run --fixture demo"


@pytest.mark.parametrize("edit, reason", [
    (_strip_one_hash, "r1-2025.1.json publishes 5 byte-pinned commands, not the 6"),
    (_strip_every_hash, "baseline-2025.1.json publishes 0 byte-pinned commands, not the 6"),
    (_rename_a_held_note, "r2-2025.1.json does not publish the held notes"),
    (_reword_a_command, "baseline-2025.1.json demo: command does not start with"),
])
def test_a_record_that_no_longer_publishes_what_is_compared_is_refused(
        tmp_path, monkeypatch, capsys, edit, reason):
    """Each of these would otherwise pass with fewer rows compared -- with
    every hash stripped, with none. REFUSED, exit 2, the reason on stderr and
    no row printed."""
    _records_in(tmp_path, monkeypatch, edit)
    assert upc.main([]) == exit_contract.REFUSED
    said = capsys.readouterr()
    assert f"uart_published_commands: REFUSED -- {reason}" in said.err
    assert said.out == ""


def test_a_missing_record_is_refused(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(upc, "RELEASE", tmp_path)
    assert upc.main([]) == exit_contract.REFUSED
    assert "REFUSED -- cannot read the published record baseline-2025.1.json" in capsys.readouterr().err


def test_a_refusal_raised_inside_the_cli_is_refused_not_a_traceback(monkeypatch, capsys):
    """A named preset whose reference fails its hash check leaves
    `uart_host.main` as `selected_preset.Refused` -- a sibling of this tool's
    class. The comparison could not run: REFUSED, exit 2, with that reason."""
    sys.path.insert(0, str(ROOT / "fpga"))
    import selected_preset

    def damaged(name):
        raise selected_preset.Refused("selected preset reference audio differs from frozen manifest")

    monkeypatch.setattr(selected_preset, "definition", damaged)
    assert upc.main([]) == exit_contract.REFUSED
    said = capsys.readouterr()
    assert ("uart_published_commands: REFUSED -- selected preset reference audio differs "
            "from frozen manifest") in said.err
    assert "MATCH" not in said.out and "reproduce" not in said.out


def test_control_an_implementation_error_inside_the_cli_is_not_relabelled_a_refusal(monkeypatch):
    """The handler catches refusals by class and nothing wider: a KeyError at
    the same read is an execution error and leaves as itself."""
    sys.path.insert(0, str(ROOT / "fpga"))
    import selected_preset

    def broke(name):
        raise KeyError("engine profile")

    monkeypatch.setattr(selected_preset, "definition", broke)
    with pytest.raises(KeyError, match="engine profile"):
        upc.main([])


def test_a_command_the_cli_declines_is_a_row_that_differs(monkeypatch, tmp_path):
    """The record says the command plays. A CLI that answers it with exit 2
    disagrees with the record: the row DIFFERS on `rc` and keeps the reason."""
    sys.path.insert(0, str(ROOT / "fpga"))
    import uart_host as uh
    # at 300 baud the default 1920-frame hold is shorter than the upload itself
    monkeypatch.setattr(uh, "DEFAULT_BAUD", 300)
    got = upc.emitted(["run", "--note", "45", "--fixture", "none"], tmp_path)
    assert got["rc"] == 2 and "REFUSED -- hold_frames 1920 is shorter" in got["stderr"]
    assert "cmds_sha256" not in got


def test_expect_fail_needs_an_injection():
    with pytest.raises(SystemExit) as stop:
        upc.main(["--expect-fail"])
    assert stop.value.code == 2


@pytest.mark.parametrize("inject", sorted(upc.INJECTIONS))
def test_the_cli_exit_codes_for_an_injection(monkeypatch, capsys, runs, inject):
    """An injected run is a disagreement (1); `--expect-fail` makes the caught
    control the pass (0) and a control that reddened nothing the failure (1)."""
    monkeypatch.setattr(upc, "compare", lambda name=None: runs[name])
    assert upc.main(["--inject", inject]) == exit_contract.FAIL
    assert upc.main(["--inject", inject, "--expect-fail"]) == exit_contract.PASS
    assert f"control {inject} -- CAUGHT" in capsys.readouterr().out
    monkeypatch.setattr(upc, "compare", lambda name=None: runs[None])
    assert upc.main(["--inject", inject, "--expect-fail"]) == exit_contract.FAIL
    assert f"control {inject} -- NOT CAUGHT" in capsys.readouterr().out
