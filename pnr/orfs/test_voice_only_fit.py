#!/usr/bin/env python3
"""voice_only_fit.py's own controls (issue #1049): every refusal and every mismatch,
each from an input that defeats a weaker version of the same check.

docs/verification-rules.md rule 8 asked, for each guard here, what satisfies it
while violating its intent. The answers are the tests:

  control       two files that agree with each other but are not the archive
                (the check would otherwise pass on any self-consistent pair);
  hierarchy     a script that aborts on its first assertion -- yosys echoes the
                whole command line, so "is the end marker in the output" is
                satisfied by a run that never reached it; a parameterised drum
                module, which yosys 0.67 names `$paramod\\drum_kit\\...` and a
                selector written `t:*drum_kit` does not see;
  report        a die that is not the quarter slot, an [ERROR] line beside a
                clean metrics file, a placement that finished with violations.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tarfile

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import blockarea
import collect_voice_only as collector
import voice_only_fit as vf  # noqa: E402

ARCHIVED = os.path.join(HERE, "evidence", "synth_top", "quarterslot-does-not-fit", "1_synth.json")
FIXTURE = os.path.join(HERE, "fixtures", "voice_only_top")
SOURCES = [os.path.join(FIXTURE, n) for n in ("synth_top.v", "voice_dp.v", "ladder_dp_n.v",
                                              "spi_ctl.v", "i2s_tx.v", "drum_regs.v", "drum_kit.v")]
EVIDENCE = Path(HERE) / "evidence/voice_only"
needs_yosys = pytest.mark.skipif(shutil.which("yosys") is None, reason="yosys is not on PATH")


def _captured(fn, *a, **k):
    import io, contextlib
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = fn(*a, **k)
    return rc, buf.getvalue()


# ---------------------------------------------------------------- control ----
def test_control_accepts_the_archive_against_itself():
    rc, out = _captured(vf.control, ARCHIVED, ARCHIVED)
    assert rc == 0 and "control PASSED" in out and "59,289" in out and "1,979,380" in out


def _variant(tmp_path, **changes):
    d = json.load(open(ARCHIVED))
    d.update(changes)
    p = tmp_path / "1_synth.json"
    p.write_text(json.dumps(d))
    return str(p)


def test_control_rejects_a_changed_count(tmp_path):
    key = vf.METRIC["stdcell_count"]
    rc, out = _captured(vf.control, ARCHIVED, _variant(tmp_path, **{key: 59290}))
    assert rc == 1 and "CONTROL FAILED" in out and "stdcell_count" in out


def test_control_rejects_a_changed_area(tmp_path):
    key = vf.METRIC["stdcell_area_um2"]
    rc, out = _captured(vf.control, ARCHIVED, _variant(tmp_path, **{key: 1.97939e6}))
    assert rc == 1 and "stdcell_area_um2" in out


def test_control_accepts_the_published_precision(tmp_path):
    # the archive is published to 1 um2; a replay 3 um2 away at that scale is the same number
    key = vf.METRIC["stdcell_area_um2"]
    rc, _ = _captured(vf.control, ARCHIVED, _variant(tmp_path, **{key: 1979383.0}))
    assert rc == 0


def test_control_refuses_a_floorplan_metrics_file():
    fp = os.path.join(HERE, "evidence", "synth_top", "quarterslot-does-not-fit", "2_1_floorplan.json")
    rc, out = _captured(vf.control, ARCHIVED, fp)
    assert rc == 2 and "REFUSED" in out and "missing" in out


def test_control_refuses_a_replay_with_flow_errors(tmp_path):
    rc, out = _captured(vf.control, ARCHIVED, _variant(tmp_path, synth__flow__errors__count=1))
    assert rc == 2 and "flow error" in out


def test_control_refuses_two_files_that_agree_but_are_not_the_archive(tmp_path):
    other = _variant(tmp_path, **{vf.METRIC["stdcell_count"]: 37187,
                                  vf.METRIC["stdcell_area_um2"]: 1.13296e6,
                                  vf.METRIC["nets"]: 40003, vf.METRIC["io"]: 11})
    rc, out = _captured(vf.control, other, other)
    assert rc == 2 and "not the published" in out


def test_control_refuses_a_missing_file(tmp_path):
    rc, out = _captured(vf.control, str(tmp_path / "nope.json"), ARCHIVED)
    assert rc == 2 and "unreadable" in out


# ------------------------------------------------------------- hierarchy ----
def _hier(*args, **kw):
    return _captured(vf.hierarchy, top="synth_top", sources=SOURCES, *args, **kw)


@needs_yosys
def test_hierarchy_control_rejects_exactly_the_two_drum_instances():
    rc, out = _hier(drums=True)
    assert rc == 0, out
    assert "rejected exactly synth_top/g_drums.u_drums, synth_top/g_drums.u_dregs" in out


@needs_yosys
def test_hierarchy_no_drums_fails_on_the_joined_design():
    rc, out = _hier(drums=False)
    assert rc == 1 and "drum cells are in the no-drums selection" in out


@needs_yosys
def test_hierarchy_no_drums_passes_with_the_parameter():
    rc, out = _hier(drums=False, chparam="WITH_DRUMS=0")
    assert rc == 0 and "no drum_regs or drum_kit cell" in out


@needs_yosys
def test_hierarchy_drums_control_fails_on_the_voice_alone():
    rc, out = _hier(drums=True, chparam="WITH_DRUMS=0")
    assert rc == 1 and "--drums was asked of a design without" in out


@needs_yosys
def test_hierarchy_no_drums_fails_when_a_voice_block_is_missing(tmp_path):
    # i2s_tx is gone from the top: the four presence assertions are the guard.
    for n in os.listdir(FIXTURE):
        shutil.copy(os.path.join(FIXTURE, n), tmp_path / n)
    top = tmp_path / "synth_top.v"
    t = top.read_text()
    assert "    i2s_tx u_i2s " in t
    top.write_text(t.replace("    i2s_tx u_i2s (.clk(clk), .sample(sample), .bclk(bclk), .lrclk(lrclk), .sdata(sdata));",
                             "    assign bclk = clk; assign lrclk = 1'b0; assign sdata = 1'b0;"))
    srcs = [str(tmp_path / n) for n in sorted(os.listdir(tmp_path))]
    rc, out = _captured(vf.hierarchy, drums=False, chparam="WITH_DRUMS=0", top="synth_top", sources=srcs)
    assert rc == 1 and "a block the voice needs is not present" in out and "t:i2s_tx" in out


@needs_yosys
def test_hierarchy_completion_is_not_read_from_the_command_echo():
    # yosys prints the whole command line before running it. A completion test
    # done with `in` is satisfied by a script that died on its first assertion.
    srcs = [str(tmp) for tmp in SOURCES[:1]]           # the top alone: its submodules are missing
    rc, out = _captured(vf.hierarchy, drums=False, chparam="WITH_DRUMS=0", top="synth_top", sources=srcs)
    assert rc == 2 and "REFUSED" in out


@needs_yosys
def test_hierarchy_sees_a_parameterised_drum_module_whatever_yosys_calls_it():
    # The documentation's yosys-level selector, `t:*drum_kit`, matches yosys 0.68's
    # `$paramod$<hash>\\drum_kit` and not 0.67's `$paramod\\drum_kit\\STOPS=...`.
    # This tool's selector must see the drum under both namings.
    version = subprocess.run(["yosys", "-V"], capture_output=True, text=True).stdout
    doc = subprocess.run(["yosys", "-q", "-p", "read_verilog " + " ".join(SOURCES)
                          + "; hierarchy -check -top synth_top; select -assert-none t:*drum_regs t:*drum_kit"],
                         capture_output=True, text=True)
    rc, out = _hier(drums=True)
    assert rc == 0, out
    if version.startswith("Yosys 0.67"):
        assert doc.returncode == 0, "0.67 was measured to accept the joined design here; if it no " \
                                    "longer does, update the note in voice_only_fit.py"
    else:
        assert doc.returncode != 0


def test_hierarchy_refuses_a_missing_checkpoint(tmp_path):
    rc, out = _captured(vf.hierarchy, drums=False, rtlil=str(tmp_path / "nope.rtlil"))
    assert rc == 2 and "does not exist" in out


def test_hierarchy_refuses_sources_without_a_top():
    rc, out = _captured(vf.hierarchy, drums=False, top=None, sources=SOURCES)
    assert rc == 2


# ---------------------------------------------------------------- report ----
REPLAY = EVIDENCE / "control-replay-d1e5068"
LEGACY = EVIDENCE / "voice-legacy-afe54f98"
SHIP = EVIDENCE / "voice-ship-afe54f98"


def _cli(*args):
    return subprocess.run([sys.executable, Path(HERE) / "voice_only_fit.py", *args],
                          capture_output=True, text=True)


def test_published_verdicts_match_the_committed_control_and_both_reports():
    archive = _cli("control", ARCHIVED, REPLAY / "1_synth.json")
    assert archive.returncode in (0, 1), archive.stdout + archive.stderr
    status = {0: "PASSED", 1: "FAILED"}[archive.returncode]
    writeup = (Path(vf.ROOT) / "docs/pnr-voice-only.md").read_text()
    for page in (writeup, (EVIDENCE / "README.md").read_text()):
        assert f"**The archived synthesis control {status}.**" in page, archive.stdout

    for selection in (LEGACY, SHIP):
        assert (selection / "1_synth.json").is_file()
        result = _cli("report", selection)
        if archive.returncode == 1:
            assert result.returncode == 2 and "CONTROL FAILED" in result.stdout, result.stdout
            assert "place_stdcell_area_um2" not in result.stdout
            assert "FITS AT PLACEMENT" not in result.stdout
        verdicts = {0: "FITS AT PLACEMENT", 1: "DOES NOT FIT", 2: "REFUSED"}
        verdict = verdicts[result.returncode]
        assert verdict in result.stdout, result.stdout + result.stderr
        assert f"| `{selection.name}` | **{verdict}** |" in writeup


def _copy_evidence(tmp_path):
    # A synthetic matching replay exercises the downstream stage checks. Only
    # the tests above use the shipped control to decide what can be published.
    replay = tmp_path / REPLAY.name
    shutil.copytree(REPLAY, replay)
    metrics = replay / "1_synth.json"
    shutil.copyfile(ARCHIVED, metrics)
    run_file = replay / "run.json"
    meta = dict(image=json.loads((LEGACY / "run.json").read_text())["image"],
                flow_variant="archived", state="PASS", exit_code=0, files_sha256={})
    tree = tmp_path / "staged"
    work = tmp_path / "control-work"
    meta.update(source_commit="2c7e3b53eea082d12c1b7801555759e283ba8537",
                source_tree=f"git archive of the commit, staged at {tree}",
                command=f"env ORFS_IMAGE={collector.IMAGE} ORFS_WORK={work} {tree}/pnr/orfs/run-orfs.sh "
                        "synth_top FLOW_VARIANT=archived synth")
    log = replay / "1_2_yosys.log"
    log.write_text(f"Extracting clock period from SDC file: {work}/results/gf180/synth_top/archived/clock_period.txt\n"
                   + "".join(f"7.1. Executing Verilog-2005 frontend: {tree}/pnr/orfs/gf180_7t/{name}\n"
                             for name in ("cells_adders.v", "cells_latch.v")))
    for file in (log, metrics):
        meta["files_sha256"][file.name] = hashlib.sha256(file.read_bytes()).hexdigest()
    run_file.write_text(json.dumps(meta))
    dst = tmp_path / LEGACY.name
    shutil.copytree(LEGACY, dst)
    _pin_image(dst)
    return dst


def _pin_image(arm):
    # The historical receipts predate the image pin; only the synthetic copies gain it.
    path = arm / "run.json"
    meta = json.loads(path.read_text())
    meta["command"] = f"env ORFS_IMAGE={collector.IMAGE} {meta['command']}"
    path.write_text(json.dumps(meta))


def _rehash(arm, name):
    path = arm / "run.json"
    meta = json.loads(path.read_text())
    meta["files_sha256"][name] = hashlib.sha256((arm / name).read_bytes()).hexdigest()
    path.write_text(json.dumps(meta))


def test_report_rejects_joined_metrics_beside_a_clean_placement(tmp_path):
    selection = _copy_evidence(tmp_path)
    joined = EVIDENCE / "joined-legacy-afe54f98" / "1_synth.json"
    shutil.copyfile(joined, tmp_path / REPLAY.name / "1_synth.json")
    result = _cli("report", selection)
    assert result.returncode == 2 and "CONTROL FAILED" in result.stdout
    assert "stdcell_count: archived 59289, replay 86224" in result.stdout
    assert "place_stdcell_area_um2" not in result.stdout


def test_collector_refuses_wrong_tree_before_replacing_existing_evidence(tmp_path, monkeypatch):
    # Collection only probes Docker for metadata. Keep the red control runnable
    # on hosts without it and git checkouts with only the tip available.
    (tmp_path / "docker").symlink_to(shutil.which("true"))
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])
    tree = tmp_path / "staged"
    tree.mkdir()
    batch = tmp_path / "batch.json"
    historic = json.loads((REPLAY / "run.json").read_text())
    command = historic["command"].replace("env ", f"env ORFS_IMAGE={collector.IMAGE} ", 1)
    batch.write_text(json.dumps([dict(cmd=command, rc=0, state="PASS")]))
    destination = tmp_path / "evidence"
    destination.mkdir()
    prior = destination / "previous.txt"
    prior.write_text("previous collection")
    args = ["--out", str(destination), "--run", f"replay={REPLAY}:1_synth.json",
            "--variant", "replay=archived", "--source", f"replay=HEAD:{tree}",
            "--batch", str(batch)]
    rc, output = _captured(collector.main, args)
    assert rc == 2 and "staged launcher" in output, output
    assert prior.read_text() == "previous collection"


@pytest.mark.parametrize("change_source", [False, True], ids=["same-variant", "changed-rom"])
def test_collector_binds_a_staged_archive_to_its_run(tmp_path, monkeypatch, change_source):
    tree = tmp_path / "staged"
    tree.mkdir()
    archive = tmp_path / "inputs.tar"
    subprocess.run(["git", "archive", "-o", archive, "HEAD", "--", "rtl-sketch", "spec/reference/tables",
                    "pnr/orfs/synth_top", "pnr/orfs/gf180_7t"], cwd=vf.ROOT, check=True)
    with tarfile.open(archive) as files:
        files.extractall(tree, filter="data")
    if change_source:
        (tree / "spec/reference/tables/g_rom128.hex").write_text("corrupted ROM")

    work = tmp_path / "work"
    variant = "gf180/synth_top/archived"
    logs = work / "logs" / variant
    logs.mkdir(parents=True)
    (logs / "1_2_yosys.log").write_text(
        f"Extracting clock period from SDC file: {work}/results/{variant}/clock_period.txt\n"
        + "".join(f"7.1. Executing Verilog-2005 frontend: {tree}/pnr/orfs/gf180_7t/{name}\n"
                  for name in ("cells_adders.v", "cells_latch.v")))
    shutil.copyfile(ARCHIVED, logs / "1_synth.json")
    command = (f"env ORFS_IMAGE={collector.IMAGE} ORFS_WORK={work} {tree}/pnr/orfs/run-orfs.sh "
               "synth_top FLOW_VARIANT=archived synth")
    wrong = json.loads((REPLAY / "run.json").read_text())["command"]
    batch = tmp_path / "batch.json"
    commands = [command] if change_source else [command, wrong]
    batch.write_text(json.dumps([dict(cmd=cmd, rc=0, state="PASS", secs=1) for cmd in commands]))
    (tmp_path / "docker").symlink_to(shutil.which("true"))
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])
    out = tmp_path / "collection"
    args = ["--out", str(out), "--run", f"test={logs}:1_synth.json,1_2_yosys.log",
            "--source", f"test=HEAD:{tree}", "--variant", "test=archived", "--batch", str(batch),
            "--keep-bytes", "1"]
    rc, message = _captured(collector.main, args)
    if change_source:
        assert rc == 2 and "g_rom128.hex" in message, message
    else:
        assert rc == 0, message
        receipt = json.loads((out / "test/run.json").read_text())
        assert receipt["command"] == command
        collector.check_run(tree, "archived", command, out / "test/1_2_yosys.log")


@pytest.mark.parametrize("keep_clock", [False, True], ids=["wrong-workdir", "wrong-tech-maps"])
def test_matching_metrics_cannot_certify_a_wrong_tree(tmp_path, keep_clock):
    selection = _copy_evidence(tmp_path)
    replay = tmp_path / REPLAY.name
    # Original wrong-tree Yosys log and a matching checksum in the receipt.
    log = replay / "1_2_yosys.log"
    historic_log = (REPLAY / log.name).read_text()
    if keep_clock:
        clock = log.read_text().splitlines()[0]
        historic_log = "\n".join(clock if line.startswith("Extracting clock period from SDC file:") else line
                                 for line in historic_log.splitlines())
    log.write_text(historic_log)
    meta_file = replay / "run.json"
    meta = json.loads(meta_file.read_text())
    meta["files_sha256"][log.name] = hashlib.sha256(log.read_bytes()).hexdigest()
    meta_file.write_text(json.dumps(meta))
    result = _cli("report", selection)
    reason = "adder and latch maps" if keep_clock else "different work directory"
    assert result.returncode == 2 and reason in result.stdout, result.stdout
    assert "FITS AT PLACEMENT" not in result.stdout


@pytest.mark.parametrize(("field", "replacement", "reason"), [
    ("state", "FAIL", "successful run"),
    ("source_commit", "0" * 40, "archived source"),
    ("image", "openroad/orfs:latest", "pinned ORFS image"),
    ("files_sha256", {"1_synth.json": "0" * 64}, "differs from the replay receipt"),
])
def test_matching_metrics_require_a_successful_bound_replay(tmp_path, field, replacement, reason):
    selection = _copy_evidence(tmp_path)
    receipt = tmp_path / REPLAY.name / "run.json"
    meta = json.loads(receipt.read_text())
    meta[field] = replacement
    receipt.write_text(json.dumps(meta))
    result = _cli("report", selection)
    assert result.returncode == 2 and reason in result.stdout, result.stdout
    assert "FITS AT PLACEMENT" not in result.stdout


def test_shipping_arm_has_no_detailed_placement_even_with_a_matching_control(tmp_path):
    _copy_evidence(tmp_path)
    selection = tmp_path / SHIP.name
    shutil.copytree(SHIP, selection)
    result = _cli("report", selection)
    assert result.returncode == 2 and "lacks 3_5_place_dp.json" in result.stdout


@pytest.mark.parametrize("instance", ["u_drums.mix_q", "u_drums.src.env_q",
                                      "u_drums.bank.y", "u_dregs.ready"])
def test_blockarea_groups_drum_registers_with_and_without_generate_scope(instance):
    expected = blockarea.hier_bucket(instance)
    assert expected.split()[0] == instance.rsplit(".", 1)[0]
    scoped = "g_drums." + instance
    assert blockarea.hier_bucket(scoped) == blockarea.bucket(scoped, "DFF") == expected


def test_committed_legacy_placement_stages_with_a_matching_control(tmp_path):
    d = _copy_evidence(tmp_path)
    buf = __import__("io").StringIO()
    rc = vf.report(d, out=buf)
    out = buf.getvalue()
    assert rc == 0 and "FITS AT PLACEMENT" in out
    res = json.loads(out[:out.index("}\n") + 2])
    assert res["verdict"] == "fits_at_placement" and res["detailedplace_violations"] == 0
    assert (res["synth_stdcell_count"], res["place_stdcell_count"]) == (37187, 38283)
    assert res["place_stdcell_area_um2"] == 1120280
    assert abs(res["achieved_core_utilization"] - res["place_stdcell_area_um2"] / vf.CORE_AREA) < 1e-6
    assert abs(res["remaining_core_area_um2"] - (vf.CORE_AREA - res["place_stdcell_area_um2"])) < 0.1
    assert res["die_um"] == list(vf.DIE) and res["core_um"] == list(vf.CORE)


def _mutate(tmp_path, name, fn):
    d = _copy_evidence(tmp_path)
    p = os.path.join(d, name)
    fn(p)
    if os.path.exists(p):
        _rehash(d, name)                 # so the check under test is the one that answers
    rc, out = _captured(vf.report, d)
    assert rc == 2 and "REFUSED" in out, out
    return out


def test_report_refuses_a_missing_stage_file(tmp_path):
    out = _mutate(tmp_path, "3_5_place_dp.json", lambda p: os.remove(p))
    assert "lacks" in out and "3_5_place_dp.json" in out


def test_report_refuses_a_die_that_is_not_the_quarter_slot(tmp_path):
    def two_slot(p):
        t = open(p).read().replace("1314.880 1317.120", "1860.880 1862.000")
        open(p, "w").write(t)
    out = _mutate(tmp_path, "2_1_floorplan.log", two_slot)
    assert "not the fixed quarter-slot" in out


@pytest.mark.parametrize("line", ["[ERROR DPL-9999] an injected OpenROAD error",
                                   "ERROR: an injected yosys error"])
def test_report_refuses_an_error_line_beside_clean_metrics(tmp_path, line):
    # OpenROAD's bracket closes after the code: `[ERROR DPL-9999] ...`. A guard written
    # `"[ERROR]" in line` is satisfied by every real error line; this one was, once.
    def add_error(p):
        with open(p, "a") as fh:
            fh.write(line + "\n")
    out = _mutate(tmp_path, "3_5_place_dp.log", add_error)
    assert "tool error line" in out


def test_report_refuses_a_placement_with_violations(tmp_path):
    def violate(p):
        d = json.load(open(p)); d["detailedplace__design__violations"] = 12
        open(p, "w").write(json.dumps(d))
    out = _mutate(tmp_path, "3_5_place_dp.json", violate)
    assert "12 violation(s)" in out


def test_report_refuses_flow_errors_recorded_in_metrics(tmp_path):
    def err(p):
        d = json.load(open(p)); d["synth__flow__errors__count"] = 1
        open(p, "w").write(json.dumps(d))
    out = _mutate(tmp_path, "1_synth.json", err)
    assert "flow error" in out


def test_report_refuses_a_log_without_a_completed_placement(tmp_path):
    def truncate(p):
        lines = [ln for ln in open(p).read().splitlines()
                 if not vf.PLACED_OK.search(ln) and "check_placement" not in ln]
        open(p, "w").write("\n".join(lines) + "\n")
    out = _mutate(tmp_path, "3_5_place_dp.log", truncate)
    assert "does not record a completed placement" in out


# ---------------------------------------------------- arm and run binding ----
STAGES = ("3_3_place_gp.log", "3_5_place_dp.json", "3_5_place_dp.log")


@pytest.mark.parametrize("forge_receipt", [False, True], ids=["files-only", "digests-added"])
def test_the_shipping_arm_cannot_inherit_the_legacy_placement(tmp_path, forge_receipt):
    _copy_evidence(tmp_path)
    ship = tmp_path / SHIP.name
    shutil.copytree(SHIP, ship)
    _pin_image(ship)
    for name in STAGES:
        shutil.copyfile(LEGACY / name, ship / name)
        if forge_receipt:                # the command still stops at floorplan
            _rehash(ship, name)
    result = _cli("report", ship)
    assert result.returncode == 2 and "voice run provenance" in result.stdout, result.stdout
    assert "FITS AT PLACEMENT" not in result.stdout


def test_report_refuses_a_stage_file_that_is_not_in_the_arm_receipt(tmp_path):
    selection = _copy_evidence(tmp_path)
    with open(selection / "3_3_place_gp.log", "a") as fh:
        fh.write("\n")
    result = _cli("report", selection)
    assert result.returncode == 2 and "not the file in this arm's receipt" in result.stdout


@pytest.mark.parametrize("arm", [REPLAY.name, LEGACY.name])
@pytest.mark.parametrize("override", ["openroad/orfs:latest", None], ids=["other-image", "unpinned"])
def test_report_refuses_conflicting_or_missing_image_evidence(tmp_path, arm, override):
    selection = _copy_evidence(tmp_path)
    path = tmp_path / arm / "run.json"
    meta = json.loads(path.read_text())
    pin = f"ORFS_IMAGE={collector.IMAGE}"
    meta["command"] = meta["command"].replace(pin, f"ORFS_IMAGE={override}" if override else "")
    path.write_text(json.dumps(meta))
    result = _cli("report", selection)
    assert result.returncode == 2 and "must pin ORFS_IMAGE" in result.stdout, result.stdout


@pytest.mark.parametrize("edit", [
    ("3_5_place_dp.json", '"detailedplace__design__instance__area__stdcell": 1.12028e+06',
     '"detailedplace__design__instance__area__stdcell": 2e+06', "not possible"),
    ("3_5_place_dp.json", '"detailedplace__design__instance__area__stdcell": 1.12028e+06',
     '"detailedplace__design__instance__area__stdcell": NaN', "not possible"),
    ("3_5_place_dp.json", '"detailedplace__design__instance__area__stdcell": 1.12028e+06',
     '"detailedplace__design__instance__area__stdcell": 1.0e+06', "disagrees"),
    ("3_5_place_dp.log", "Design area 1120276 um^2 67%", "Design area 1120276 um^2 60%", "disagrees"),
    ("3_5_place_dp.log", "Found 0 edge spacing violations and 0 padding",
     "Found 1 edge spacing violations and 0 padding", "not all zero"),
    ("3_5_place_dp.log", "Found 0 edge spacing violations and 0 padding",
     "Found 0 edge spacing violations and 2 padding", "not all zero"),
], ids=["over-core", "nan", "wrong-area", "wrong-log", "edge-spacing", "padding"])
def test_report_refuses_contradictory_placement_evidence(tmp_path, edit):
    name, old, new, reason = edit

    def change(path):
        text = Path(path).read_text()
        head, sep, tail = text.rpartition(old)          # the FINAL count is the verdict's
        assert sep, old
        Path(path).write_text(head + new + tail)
    assert reason in _mutate(tmp_path, name, change)


def _checkout_run(tmp_path, monkeypatch, work_name):
    """Logs and a batch command for a run from this checkout (no staged tree)."""
    (tmp_path / "docker").symlink_to(shutil.which("true"))
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])
    # The inputs-equal-HEAD precondition is not under test (and a work in progress fails it).
    real = subprocess.run
    monkeypatch.setattr(collector.subprocess, "run", lambda cmd, **kw: real(
        ["true"] if cmd[:2] in (["git", "diff"], ["git", "status"]) else cmd, **kw))
    work = tmp_path / work_name
    logs = work / "logs/gf180/synth_top/voice_ship"
    logs.mkdir(parents=True)
    (logs / "1_2_yosys.log").write_text(
        f"Extracting clock period from SDC file: {work}/results/gf180/synth_top/voice_ship/clock_period.txt\n"
        + "".join(f"7.1. Executing Verilog-2005 frontend: {vf.ROOT}/pnr/orfs/gf180_7t/{name}\n"
                  for name in ("cells_adders.v", "cells_latch.v")))
    shutil.copyfile(SHIP / "1_synth.json", logs / "1_synth.json")
    command = (f"env ORFS_IMAGE={collector.IMAGE} ORFS_WORK={work} pnr/orfs/run-orfs.sh "
               "synth_top FLOW_VARIANT=voice_ship synth")
    return logs, command


def _collect(tmp_path, logs, commands, files="1_synth.json"):
    batch = tmp_path / "batch.json"
    batch.write_text(json.dumps([dict(cmd=c, rc=0, state="PASS", secs=1) for c in commands]))
    return _captured(collector.main, ["--out", str(tmp_path / "collection"), "--batch", str(batch),
                                      "--run", f"test={logs}:{files}", "--source", "test=HEAD",
                                      "--variant", "test=voice_ship"])


def test_collector_credits_the_run_that_owns_the_work_directory(tmp_path, monkeypatch):
    logs, command = _checkout_run(tmp_path, monkeypatch, "first")
    retry = command.replace(f"ORFS_WORK={tmp_path}/first", f"ORFS_WORK={tmp_path}/second")
    rc, out = _collect(tmp_path, logs, [command, retry])
    assert rc == 0, out
    assert json.loads((tmp_path / "collection/test/run.json").read_text())["command"] == command


@pytest.mark.parametrize(("case", "reason"), [
    ("twice", "ambiguous"), ("other-image", "must pin ORFS_IMAGE"),
    ("unpinned", "must pin ORFS_IMAGE"), ("none", "no batch record"),
])
def test_collector_refuses_an_unattributable_checkout_run(tmp_path, monkeypatch, case, reason):
    logs, command = _checkout_run(tmp_path, monkeypatch, "work")
    pin = f"ORFS_IMAGE={collector.IMAGE}"
    commands = {"twice": [command, command], "none": [],
                "other-image": [command.replace(pin, "ORFS_IMAGE=openroad/orfs:latest")],
                "unpinned": [command.replace(pin + " ", "")]}[case]
    rc, out = _collect(tmp_path, logs, commands)
    assert rc == 2 and reason in out, out
    assert not (tmp_path / "collection").exists()


def test_a_refused_collection_keeps_the_previous_one(tmp_path, monkeypatch):
    logs, command = _checkout_run(tmp_path, monkeypatch, "work")
    previous = tmp_path / "collection/run.json"
    previous.parent.mkdir()
    previous.write_text("previous receipt")
    rc, out = _collect(tmp_path, logs, [command], files="1_synth.json,3_5_place_dp.json")
    assert rc == 2 and "3_5_place_dp.json is missing" in out, out
    assert previous.read_text() == "previous receipt"
    assert [p.name for p in previous.parent.iterdir()] == ["run.json"]
    assert not list(tmp_path.glob(".collect-*"))
    rc, out = _collect(tmp_path, logs, [command])
    assert rc == 0, out
    assert not previous.exists() and (tmp_path / "collection/test/1_synth.json").is_file()


# ----------------------------------------------- selection, writers, empty ----
def _claim(tmp_path, name, edit):
    """Legacy's placement under NAME, with its command edited and consistent otherwise."""
    selection = _copy_evidence(tmp_path)
    arm = selection.rename(tmp_path / name)
    path = arm / "run.json"
    meta = json.loads(path.read_text())
    meta["name"] = name
    meta["command"], meta["flow_variant"] = edit(meta["command"])
    path.write_text(json.dumps(meta))
    return _cli("report", arm)


SHIP_ARG = "VERILOG_DEFINES=-DVOICE_OSC_2X\\ -DVOICE_FILTER_2X"


def _as_ship(command, extra=SHIP_ARG):
    return command.replace("voice_legacy", "voice_ship") + " " + extra, "voice_ship"


@pytest.mark.parametrize(("name", "edit", "reason"), [
    ("voice-ship-afe54f98", lambda c: (c, "voice_legacy"), "needs flow variant voice_ship"),
    ("voice-ship-afe54f98", lambda c: _as_ship(c, ""), "needs VERILOG_DEFINES"),
    ("voice-ship-afe54f98", lambda c: _as_ship(c, "VERILOG_DEFINES=-DVOICE_OSC_2X"), "needs VERILOG_DEFINES"),
    ("voice-legacy-afe54f98", lambda c: (c + " " + SHIP_ARG, "voice_legacy"), "needs VERILOG_DEFINES"),
    ("voice-legacy-afe54f98", lambda c: (c.replace("WITH_DRUMS\\ 0", "WITH_DRUMS\\ 1"), "voice_legacy"),
     "WITH_DRUMS 0"),
    ("voice-legacy-afe54f98", lambda c: (c + " SYNTH_HIERARCHICAL=1", "voice_legacy"), "may change"),
    ("joined-legacy-afe54f98", lambda c: (c, "voice_legacy"), "does not name"),
], ids=["mislabeled", "defines-omitted", "one-define", "legacy-with-2x", "drums", "extra-var", "not-voice"])
def test_report_binds_the_arm_name_to_the_synthesised_voice(tmp_path, name, edit, reason):
    result = _claim(tmp_path, name, edit)
    assert result.returncode == 2 and reason in result.stdout, result.stdout
    assert "FITS AT PLACEMENT" not in result.stdout


def test_report_accepts_a_shipping_command_with_both_defines(tmp_path):
    result = _claim(tmp_path, "voice-ship-afe54f98", _as_ship)
    assert result.returncode == 0, result.stdout


@pytest.mark.parametrize("second", [
    lambda c: c.replace(collector.IMAGE, "openroad/orfs:latest"),
    lambda c: c.replace(f"ORFS_IMAGE={collector.IMAGE} ", ""),
    lambda c: c + " && true",
], ids=["other-image", "unpinned", "compound"])
def test_collector_counts_every_writer_before_qualifying_any(tmp_path, monkeypatch, second):
    logs, command = _checkout_run(tmp_path, monkeypatch, "work")
    rc, out = _collect(tmp_path, logs, [command, second(command)])
    assert rc == 2 and "ambiguous" in out, out
    assert not (tmp_path / "collection").exists()


def test_an_empty_collection_keeps_the_previous_receipt(tmp_path):
    previous = tmp_path / "collection/run.json"
    previous.parent.mkdir()
    previous.write_text("previous receipt")
    result = subprocess.run([sys.executable, Path(HERE) / "collect_voice_only.py", "--out", previous.parent],
                            capture_output=True, text=True)
    assert result.returncode == 2 and "no --run" in result.stdout, result.stdout
    assert previous.read_text() == "previous receipt"
