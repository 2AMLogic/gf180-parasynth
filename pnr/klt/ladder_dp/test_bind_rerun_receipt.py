"""Tests for the #1085 route re-run receipt binder.

The batch collector reports a declared output as ``found`` whenever the
path exists in the job's source tree (2AMLogic/2am#10454), and four of the
route re-run's twelve declared outputs are committed files. The part of the
binder that decides is therefore the origin of each collected file, and
the rule that only a manifest the job *wrote* may bind a report. Both are
pinned here against a throwaway git repository, and the committed receipt
is checked against the files it claims to keep.
"""
from __future__ import annotations

import hashlib
import json
import pathlib
import subprocess
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import bind_rerun_receipt as binder  # noqa: E402

HERE = pathlib.Path(__file__).resolve().parent


def _sha(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _git(repo: pathlib.Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t", *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _origin_repo(tmp_path: pathlib.Path) -> tuple[pathlib.Path, str]:
    """A repo whose one commit holds ``run.log``; returns ``(root, commit)``."""
    repo = tmp_path / "repo"
    (repo / "pnr/klt/ladder_dp").mkdir(parents=True)
    committed = repo / "pnr/klt/ladder_dp/run.log"
    committed.write_bytes(b"committed\n")
    _git(repo, "init", "-q")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "one")
    return repo, _git(repo, "rev-parse", "HEAD")


# ------------------------------------------------------------- the origin test

def test_a_collected_file_is_stale_rewritten_or_new_by_hash(tmp_path):
    repo, commit = _origin_repo(tmp_path)
    run_log = "pnr/klt/ladder_dp/run.log"
    stale = tmp_path / "a" / run_log
    stale.parent.mkdir(parents=True)
    stale.write_bytes(b"committed\n")
    rewritten = tmp_path / "b" / run_log
    rewritten.parent.mkdir(parents=True)
    rewritten.write_bytes(b"the job's own log\n")
    new = tmp_path / "c" / run_log.replace("run.log", "route.tcl")
    new.parent.mkdir(parents=True)
    new.write_bytes(b"read_db ...\n")

    assert binder.classify(stale, run_log, commit, repo) == "stale_from_source_tarball"
    assert binder.classify(rewritten, run_log, commit, repo) == "rewritten_by_job"
    assert binder.classify(new, run_log.replace("run.log", "route.tcl"), commit, repo) == "new_in_job"


def test_a_same_length_rewrite_is_still_a_rewrite(tmp_path):
    # One byte of difference in a same-length file: a size check would call
    # this stale.
    repo, commit = _origin_repo(tmp_path)
    run_log = "pnr/klt/ladder_dp/run.log"
    f = tmp_path / run_log
    f.parent.mkdir(parents=True)
    f.write_bytes(b"COMMitted\n")
    assert binder.classify(f, run_log, commit, repo) == "rewritten_by_job"


# ------------------------------------------------------- the report binding

def _files(tmp_path: pathlib.Path) -> pathlib.Path:
    files = tmp_path / "s00" / "files"
    (files / "pnr/klt/ladder_dp/.klt/place-and-route").mkdir(parents=True)
    return files


def _report_files(tmp_path: pathlib.Path, report: bytes, recorded: str | None = None) -> pathlib.Path:
    files = _files(tmp_path)
    (files / binder.REPORT).write_bytes(report)
    manifest = {
        "source_commit": "c" * 40,
        "written_at": "2026-12-27T00:00:00Z",
        "nproc": 32,
        "artefacts": {".klt/place-and-route/ladder_dp_route_drc.rpt": {"sha256": recorded or _sha(report)}},
    }
    (files / binder.MANIFEST).write_text(json.dumps(manifest))
    return files


def test_a_stale_manifest_binds_nothing_and_refuses_every_probe(tmp_path):
    files = _files(tmp_path)
    origins = {binder.MANIFEST: "stale_from_source_tarball"}
    binding = binder.report_binding(files, origins)
    assert binding == {
        "bound": False,
        "sha256": None,
        "note": "route_def_manifest.json was not rewritten by this job; the file at that "
        "path is the committed one and binds a different run",
    }
    probes = binder.probe_status(binding)
    assert set(probes) == {"drc", "lvs", "erc"}
    assert all(v.startswith("REFUSED: no route packet") for v in probes.values())


def test_a_rewritten_manifest_binds_the_report_it_hashes(tmp_path):
    report = b"a routed report that is not the original\n"
    files = _report_files(tmp_path, report)
    binding = binder.report_binding(files, {binder.MANIFEST: "rewritten_by_job"})
    assert binding["bound"] is True
    assert binding["sha256"] == _sha(report)
    assert binding["matches_original"] is False
    assert binding["manifest_nproc"] == 32
    probes = binder.probe_status(binding)
    assert all(v == f"REFUSED: report is {_sha(report)}, not the original {binder.ORIGINAL_REPORT}"
               for v in probes.values())


def test_a_manifest_that_records_another_hash_than_its_report_is_a_refusal(tmp_path):
    # Even when the recorded hash is the original's: a manifest may bind only
    # the bytes that were collected.
    for recorded in ("sha256:" + "0" * 64, binder.ORIGINAL_REPORT):
        files = _report_files(tmp_path / recorded[-6:], b"report", recorded=recorded)
        with pytest.raises(ValueError, match="manifest says"):
            binder.report_binding(files, {binder.MANIFEST: "rewritten_by_job"})


def test_only_a_report_equal_to_the_original_leaves_the_probes_pending():
    # The original report's bytes are not in git, so the equal case is pinned
    # at the mapping rather than through a hash.
    pending = binder.probe_status({"bound": True, "sha256": binder.ORIGINAL_REPORT, "matches_original": True})
    assert pending == {"drc": "pending", "lvs": "pending", "erc": "pending"}


def test_a_rewritten_manifest_without_its_report_does_not_bind(tmp_path):
    files = _report_files(tmp_path, b"report")
    (files / binder.REPORT).unlink()
    binding = binder.report_binding(files, {binder.MANIFEST: "rewritten_by_job"})
    assert binding["bound"] is False
    assert "was not collected" in binding["note"]


# ------------------------------------------------- what the job records of itself

def test_the_route_step_is_read_only_from_a_run_log_the_job_wrote():
    assert binder.route_step(None)["recorded"] is False
    assert binder.route_step("klt 9.9.9\n[place-and-route] klt place-and-route …\n")["recorded"] is False
    step = binder.route_step("[place-and-route] exit=timeout seconds=10800 response_bytes=0 verdict=NO-VERDICT (timeout)\n")
    assert step == {"recorded": True, "exit": "timeout", "seconds": 10800}


def test_the_klt_identity_comes_from_the_harness_line_and_the_synth_provenance(tmp_path):
    files = tmp_path / "files"
    (files / "pnr/klt/ladder_dp").mkdir(parents=True)
    (files / binder.SYNTH).write_text(json.dumps({"provenance": {"klt_version": "0.10.0", "klt_git_commit": "9" * 40}}))
    identity = binder.klt_identity("[harness] start\nklt 0.10.0\nsynthes…\n", files)
    assert identity == {"version": "0.10.0", "klt_version": "0.10.0", "klt_git_commit": "9" * 40}
    assert binder.klt_identity("no version line\n", tmp_path / "nowhere") == {"version": None}


# --------------------------------------------------------------- main, end to end

def _shard(tmp_path: pathlib.Path, commit: str, *, manifest_origin: str = "stale") -> pathlib.Path:
    shard = tmp_path / "collected" / "s00"
    (shard / "files" / "pnr/klt/ladder_dp/.klt/place-and-route").mkdir(parents=True)
    job = "rs-test-s00"
    (shard / "run.json").write_text(json.dumps({
        "kind": "repo-script", "repo": "o/r", "commit": commit, "script": "pnr/klt/ladder_dp/route_rerun.py",
        "shard": "s00", "exit_code": 1, "wall_seconds": 10,
        "outputs": {"found": ["pnr/klt/ladder_dp/run.log"], "missing": []},
    }))
    (shard / "status.json").write_text(json.dumps({
        "job_id": job, "state": "failed", "detail": "job command exited 1", "ami_id": "ami-x",
        "instance_id": "i-x", "instance_type": "m6i.4xlarge", "vcpus": "16", "physical_cores": "8",
        "lifecycle": "spot", "started_at": "2026-12-27T17:25:32Z", "updated_at": "2026-12-27T19:12:39Z",
        "cpu_busy_fraction": "0.0623",
    }))
    (shard / "harness.log").write_text(
        "[harness] start\nklt 0.10.0\nSubprocess.TimeoutExpired: Command '['klt', 'place-and-route']' "
        "timed out after 6300.0 seconds\n"
    )
    files = shard / "files" / "pnr/klt/ladder_dp"
    (files / "run.log").write_bytes(b"committed\n")
    (files / ".klt/place-and-route/pnr_ladder_dp_route.tcl").write_bytes(b"read_db ...\n")
    if manifest_origin == "rewritten":
        (shard / "files" / binder.MANIFEST).write_text("{}")
    return shard


@pytest.fixture
def binder_home(tmp_path, monkeypatch):
    here = tmp_path / "here"
    here.mkdir()
    (here / "run.log").write_text("klt fixture\n[place-and-route] exit=0 seconds=123\n")
    monkeypatch.setattr(binder, "HERE", here)
    return here


def _bind(shard, commit, here):
    return binder.main([
        "--shard-dir", str(shard), "--source-commit", commit, "--submitted-by", "test",
        "--image-profile", "heavy", "--receipts", str(here / binder.RECEIPTS_NAME),
        "--keep-dir", str(here / binder.KEEP_DIR_NAME),
    ])


def test_main_binds_a_failed_job_and_names_its_stale_outputs(tmp_path, monkeypatch, binder_home):
    repo, commit = _origin_repo(tmp_path)
    monkeypatch.setattr(binder, "REPO_ROOT", repo)
    shard = _shard(tmp_path, commit)

    rc = _bind(shard, commit, binder_home)
    assert rc == binder.EXIT_OK
    doc = json.loads((binder_home / binder.RECEIPTS_NAME).read_text())
    assert len(doc["receipts"]) == 1
    receipt = doc["receipts"][0]
    assert receipt["job"] == "rs-test-s00"
    assert receipt["stale_found_outputs"] == ["pnr/klt/ladder_dp/run.log"]
    assert receipt["collected"]["pnr/klt/ladder_dp/run.log"]["origin"] == "stale_from_source_tarball"
    assert receipt["place_and_route"]["timed_out"] is True
    assert receipt["place_and_route"]["step_cap_seconds"] == 6300.0
    assert receipt["place_and_route"]["recorded"] is False
    assert receipt["place_and_route"]["committed_run_log"] == {
        "klt_version": "klt fixture", "recorded": True, "exit": "0", "seconds": 123,
    }
    assert receipt["klt"]["version"] == "0.10.0"
    assert receipt["report"]["bound"] is False
    assert set(receipt["probes"].values()) == {"REFUSED: no route packet: the re-run produced no report to probe"}
    kept = {e["source_path"]: e["kept_as"] for e in receipt["kept_verbatim"]}
    assert kept["harness.log"] == "rerun_receipts/rs-test-s00.harness.log"
    assert kept["pnr/klt/ladder_dp/.klt/place-and-route/pnr_ladder_dp_route.tcl"] == (
        "rerun_receipts/rs-test-s00.pnr_ladder_dp_route.tcl"
    )
    assert kept["pnr/klt/ladder_dp/run.log"] is None
    assert (binder_home / kept["harness.log"]).is_file()


@pytest.mark.parametrize("collected", [True, False], ids=["stale-packet", "empty-packet"])
def test_main_refuses_an_unavailable_source_commit(
    tmp_path, monkeypatch, capsys, binder_home, collected,
):
    source, _ = _origin_repo(tmp_path / "source")
    report = b"original route report\n"
    packet = _report_files(tmp_path / "packet", report)
    for rel in (binder.MANIFEST, binder.REPORT):
        path = source / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes((packet / rel).read_bytes())
    _git(source, "add", "-A")
    _git(source, "commit", "-qm", "add the original route packet")
    commit = _git(source, "rev-parse", "HEAD")
    receiver, _ = _origin_repo(tmp_path / "receiver")
    monkeypatch.setattr(binder, "REPO_ROOT", receiver)
    monkeypatch.setattr(binder, "ORIGINAL_REPORT", _sha(report))
    shard = _shard(tmp_path, commit)
    if collected:
        for rel in (binder.MANIFEST, binder.REPORT):
            (shard / "files" / rel).write_bytes((source / rel).read_bytes())
    else:
        for file in (shard / "files").rglob("*"):
            if file.is_file():
                file.unlink()

    assert _bind(shard, commit, binder_home) == binder.EXIT_REFUSED
    assert f"REFUSED: cannot read source commit {commit}" in capsys.readouterr().err
    assert not (binder_home / binder.RECEIPTS_NAME).exists()
    assert not (binder_home / binder.KEEP_DIR_NAME).exists()


@pytest.mark.parametrize(("path", "subject"), [
    (binder.LADDER.rstrip("/"), "tree for"),
    (binder.RUN_LOG, "blob"),
], ids=["tree", "blob"])
def test_main_refuses_an_unreadable_source_object(
    tmp_path, monkeypatch, capsys, binder_home, path, subject,
):
    repo, commit = _origin_repo(tmp_path)
    monkeypatch.setattr(binder, "REPO_ROOT", repo)
    shard = _shard(tmp_path, commit)
    object_id = _git(repo, "rev-parse", f"{commit}:{path}")
    (repo / ".git" / "objects" / object_id[:2] / object_id[2:]).unlink()

    assert _bind(shard, commit, binder_home) == binder.EXIT_REFUSED
    assert f"REFUSED: cannot read source {subject} {commit}:" in capsys.readouterr().err
    assert not (binder_home / binder.RECEIPTS_NAME).exists()
    assert not (binder_home / binder.KEEP_DIR_NAME).exists()


def test_main_refuses_colliding_keep_names_before_writing(tmp_path, monkeypatch, capsys, binder_home):
    repo, commit = _origin_repo(tmp_path)
    monkeypatch.setattr(binder, "REPO_ROOT", repo)
    shard = _shard(tmp_path, commit)
    for stage in ("cts", "route"):
        report = shard / "files" / stage / "report.rpt"
        report.parent.mkdir()
        report.write_text(stage)
    keep_dir = binder_home / binder.KEEP_DIR_NAME
    keep_dir.mkdir()
    kept = keep_dir / "rs-test-s00.report.rpt"
    kept.write_bytes(b"previous receipt evidence\n")

    assert _bind(shard, commit, binder_home) == binder.EXIT_REFUSED
    assert "two collected files would be kept as rs-test-s00.report.rpt" in capsys.readouterr().err
    assert not (binder_home / binder.RECEIPTS_NAME).exists()
    assert list(keep_dir.iterdir()) == [kept]
    assert kept.read_bytes() == b"previous receipt evidence\n"


def test_main_refuses_a_shard_from_another_commit_and_writes_nothing(tmp_path, monkeypatch):
    repo, _ = _origin_repo(tmp_path)
    monkeypatch.setattr(binder, "REPO_ROOT", repo)
    monkeypatch.setattr(binder, "HERE", tmp_path / "here")
    shard = _shard(tmp_path, "0" * 40)
    receipts = tmp_path / "here" / "route_rerun_receipts.json"
    rc = binder.main([
        "--shard-dir", str(shard), "--source-commit", "1" * 40, "--submitted-by", "test",
        "--image-profile", "heavy", "--receipts", str(receipts),
    ])
    assert rc == binder.EXIT_REFUSED
    assert not receipts.exists()


def test_main_refuses_a_directory_that_is_not_a_collected_shard(tmp_path, monkeypatch):
    monkeypatch.setattr(binder, "HERE", tmp_path / "here")
    (tmp_path / "empty").mkdir()
    rc = binder.main([
        "--shard-dir", str(tmp_path / "empty"), "--source-commit", "1" * 40, "--submitted-by", "test",
        "--image-profile", "heavy", "--receipts", str(tmp_path / "r.json"),
    ])
    assert rc == binder.EXIT_REFUSED
    assert not (tmp_path / "r.json").exists()


def test_a_rewritten_manifest_that_is_not_a_manifest_is_a_refusal(tmp_path, monkeypatch):
    # "{}" has no artefacts: the packet contradicts itself and nothing is bound.
    repo, commit = _origin_repo(tmp_path)
    monkeypatch.setattr(binder, "REPO_ROOT", repo)
    monkeypatch.setattr(binder, "HERE", tmp_path / "here")
    shard = _shard(tmp_path, commit, manifest_origin="rewritten")
    rc = binder.main([
        "--shard-dir", str(shard), "--source-commit", commit, "--submitted-by", "test",
        "--image-profile", "heavy", "--receipts", str(tmp_path / "r.json"),
    ])
    assert rc == binder.EXIT_REFUSED
    assert not (tmp_path / "r.json").exists()


def test_upsert_replaces_the_same_job_and_orders_by_start(tmp_path):
    path = tmp_path / "r.json"
    assert binder.upsert(path, {"job": "b", "started_at": "2026-12-27T20:00:00Z"}) == 1
    assert binder.upsert(path, {"job": "a", "started_at": "2026-12-27T17:00:00Z"}) == 2
    assert binder.upsert(path, {"job": "b", "started_at": "2026-12-27T20:00:00Z", "new": 1}) == 2
    doc = json.loads(path.read_text())
    assert [r["job"] for r in doc["receipts"]] == ["a", "b"]
    assert doc["receipts"][1].get("new") == 1


# ------------------------------------------------- the committed receipt

def test_the_committed_receipt_binds_the_files_it_keeps():
    doc = json.loads((HERE / binder.RECEIPTS_NAME).read_text())
    assert doc["schema_version"] == 1
    assert doc["receipts"], "no receipt has been bound yet"
    extract = json.loads((HERE / "route_drc_extract.json").read_text())
    assert binder.ORIGINAL_REPORT == extract["inputs"]["drc_report"]["sha256"]
    for receipt in doc["receipts"]:
        assert receipt["original_run_report_sha256"] == binder.ORIGINAL_REPORT
        for entry in receipt["kept_verbatim"]:
            if entry["origin"] == "stale_from_source_tarball":
                assert entry["kept_as"] is None
                continue
            kept = HERE / entry["kept_as"]
            assert kept.is_file(), kept
            assert binder.sha256_file(kept) == entry["sha256"]
            assert kept.stat().st_size == entry["bytes"]
        bound = receipt["report"]["bound"]
        if not bound:
            assert receipt["report"]["sha256"] is None
            assert all(v.startswith("REFUSED: ") for v in receipt["probes"].values())
        else:
            assert receipt["report"]["sha256"] == binder.sha256_file(
                HERE.parent.parent / binder.REPORT
            ) or not (HERE.parent.parent / binder.REPORT).is_file()
