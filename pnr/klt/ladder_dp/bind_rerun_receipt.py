#!/usr/bin/env python3
"""Bind one collected route re-run job into ``route_rerun_receipts.json`` (#1085).

The batch collector reports a declared output as ``found`` when the path
exists in the job's source tree, whether or not the job wrote it
(2AMLogic/2am#10454). Four of the twelve declared outputs of the route
re-run are committed files, so a failed job hands back the committed
``run.log``, ``par_response.json``, ``synth_response.json`` and
``route_def_manifest.json`` as if they were its own. This binder is what
tells them apart, and it does so by hashing: every collected file is compared
with the blob at the same path in the job's source commit.

    stale_from_source_tarball  identical to the source commit: the job did
                               not write it, and nothing in it describes
                               the job
    rewritten_by_job           differs from the source commit
    new_in_job                 the path is not in the source commit

A receipt is built only from the collected shard directory (``run.json``,
``status.json``, ``harness.log`` and ``files/``) and from those hashes. The
route report is bound to the job only when the manifest itself was rewritten;
a stale manifest binds nothing. Small files are copied verbatim beside the
receipt under ``rerun_receipts/<job>.<name>`` and hashed there, so the
record travels without the batch bucket (its objects expire).

Exit codes: ``0`` bound; ``3`` REFUSED, the binder cannot answer and writes
nothing: the directory is not a collected ``repo-script`` shard, its
``run.json`` names another commit, the source commit or its files cannot be
read, or the packet has conflicting evidence or duplicate keep names.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]

EXIT_OK = 0
EXIT_REFUSED = 3

RECEIPTS_NAME = "route_rerun_receipts.json"
KEEP_DIR_NAME = "rerun_receipts"
#: Route artefacts are megabytes and stay in the batch artifact store; only
#: the reports and logs that a reader needs to check a claim travel in git.
KEEP_MAX_BYTES = 64 * 1024

ORIGINAL_REPORT = "sha256:be35b9d9bc4ec0ea6cc4525afa5e4ce37abbb4410b2f4e912cae8903ca8e3bbe"
UPSTREAM = (
    "https://github.com/2AMLogic/klayout-tools/issues/11564",
    "https://github.com/2AMLogic/2am/issues/10454",
)
LADDER = "pnr/klt/ladder_dp/"
REPORT = LADDER + ".klt/place-and-route/ladder_dp_route_drc.rpt"
MANIFEST = LADDER + "route_def_manifest.json"
RUN_LOG = LADDER + "run.log"
SYNTH = LADDER + "synth_response.json"
VERBS = ("drc", "lvs", "erc")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return f"sha256:{h.hexdigest()}"


def read_source_git(repo_root: Path, subject: str, *args: str) -> bytes:
    got = subprocess.run(
        ["git", "--no-replace-objects", "--literal-pathspecs", "-C", str(repo_root), *args],
        capture_output=True,
        check=False,
    )
    if got.returncode != 0:
        detail = got.stderr.decode(errors="replace").strip() or f"git {args[0]} exited {got.returncode}"
        raise ValueError(f"cannot read {subject}: {detail}")
    return got.stdout


def source_blob_sha256(rel: str, commit: str, repo_root: Path = REPO_ROOT) -> str | None:
    """``sha256:<hex>`` of ``rel`` at ``commit``, or ``None`` if absent there."""
    # A successful tree lookup with no entry establishes absence. A failed
    # tree lookup or a tracked blob Git cannot read means we cannot classify it.
    entry = read_source_git(
        repo_root, f"source tree for {commit}:{rel}", "ls-tree", "--full-tree",
        "-z", f"{commit}^{{commit}}", "--", rel,
    )
    if not entry:
        return None
    spec = f"{commit}:{rel}"
    blob = read_source_git(repo_root, f"source blob {spec}", "cat-file", "blob", "--", spec)
    return "sha256:" + hashlib.sha256(blob).hexdigest()


def classify(collected: Path, rel: str, commit: str, repo_root: Path = REPO_ROOT) -> str:
    origin = source_blob_sha256(rel, commit, repo_root)
    if origin is None:
        return "new_in_job"
    return "stale_from_source_tarball" if origin == sha256_file(collected) else "rewritten_by_job"


def load_shard(shard_dir: Path) -> tuple[dict, dict, str]:
    run = json.loads((shard_dir / "run.json").read_text())
    status = json.loads((shard_dir / "status.json").read_text())
    harness = (shard_dir / "harness.log").read_text(errors="replace")
    if run.get("kind") != "repo-script" or not run.get("commit"):
        raise ValueError(f"{shard_dir} is not a collected repo-script shard")
    return run, status, harness


def klt_identity(harness: str, files: Path) -> dict:
    """The job's own ``klt version`` line, plus the build its synth response records."""
    seen = re.findall(r"^klt (\S+)$", harness, flags=re.MULTILINE)
    identity: dict = {"version": seen[-1] if seen else None}
    synth = files / SYNTH
    if synth.is_file():
        try:
            prov = json.loads(synth.read_text()).get("provenance", {})
        except json.JSONDecodeError:
            prov = {}
        for key in ("klt_version", "klt_git_commit", "klt_reinstall_spec", "klayout_version"):
            if prov.get(key) is not None:
                identity[key] = prov[key]
    return identity


def route_step(run_log: str | None) -> dict:
    """The driver's own line for ``place-and-route``, when the job wrote one."""
    if run_log is None:
        return {"recorded": False, "note": "run.log was not written by this job"}
    match = re.search(r"^\[place-and-route\] exit=(\S+) seconds=(\d+)", run_log, flags=re.MULTILINE)
    if match is None:
        return {"recorded": False, "note": "no [place-and-route] exit line in the job's run.log"}
    return {"recorded": True, "exit": match.group(1), "seconds": int(match.group(2))}


def committed_run_log() -> dict:
    """What the committed ``run.log`` records for its own ``place-and-route``.

    Read at bind time rather than repeated as a number, so a comparison
    against the committed run is against the file, not against memory.
    """
    text = (HERE / "run.log").read_text(errors="replace")
    version = text.splitlines()[0] if text else None
    return {"klt_version": version, **route_step(text)}


def report_binding(files: Path, origins: dict[str, str]) -> dict:
    """Bind the route report to this job only through a manifest this job wrote."""
    if origins.get(MANIFEST) == "stale_from_source_tarball":
        return {
            "bound": False,
            "sha256": None,
            "note": (
                "route_def_manifest.json was not rewritten by this job; the file at that "
                "path is the committed one and binds a different run"
            ),
        }
    if origins.get(MANIFEST) is None:
        return {"bound": False, "sha256": None, "note": "route_def_manifest.json was not collected"}
    manifest = json.loads((files / MANIFEST).read_text())
    recorded = manifest["artefacts"][REPORT.split(LADDER, 1)[1]]["sha256"]
    report = files / REPORT
    if not report.is_file():
        return {"bound": False, "sha256": None, "note": f"{REPORT} was not collected"}
    actual = sha256_file(report)
    if actual != recorded:
        raise ValueError(f"{REPORT}: manifest says {recorded}, file hashes {actual}")
    return {
        "bound": True,
        "sha256": actual,
        "matches_original": actual == ORIGINAL_REPORT,
        "manifest_source_commit": manifest.get("source_commit"),
        "manifest_written_at": manifest.get("written_at"),
        "manifest_nproc": manifest.get("nproc"),
    }


def probe_status(binding: dict) -> dict[str, str]:
    if not binding["bound"]:
        reason = "no route packet: the re-run produced no report to probe"
    elif binding["matches_original"]:
        return {verb: "pending" for verb in VERBS}
    else:
        reason = f"report is {binding['sha256']}, not the original {ORIGINAL_REPORT}"
    return {verb: f"REFUSED: {reason}" for verb in VERBS}


def keep_verbatim(shard_dir: Path, job: str, keep_dir: Path, files: Path, origins: dict[str, str]) -> list[dict]:
    kept: list[dict] = []
    copies: dict[Path, Path] = {}
    sources = [(shard_dir / "harness.log", "harness.log", "new_in_job")]
    sources.extend((files / rel, rel, origin) for rel, origin in origins.items())
    for src, rel, origin in sources:
        entry = {
            "source_path": rel, "origin": origin, "bytes": src.stat().st_size,
            "sha256": sha256_file(src), "kept_as": None,
        }
        if origin != "stale_from_source_tarball" and entry["bytes"] <= KEEP_MAX_BYTES:
            dest = keep_dir / f"{job}.{src.name}"
            if dest in copies:
                raise ValueError(f"two collected files would be kept as {dest.name}")
            copies[dest] = src
            entry["kept_as"] = dest.relative_to(HERE).as_posix()
        kept.append(entry)
    # Validate the entire keep plan before a copy can overwrite existing evidence.
    keep_dir.mkdir(parents=True, exist_ok=True)
    for dest, src in copies.items():
        shutil.copyfile(src, dest)
    return kept


def build_receipt(shard_dir: Path, commit: str, submitted_by: str, image_profile: str, keep_dir: Path) -> dict:
    run, status, harness = load_shard(shard_dir)
    files = shard_dir / "files"
    if run["commit"] != commit:
        raise ValueError(f"run.json says commit {run['commit']}, given {commit}")
    read_source_git(REPO_ROOT, f"source commit {commit}", "cat-file", "-e", "--", f"{commit}^{{commit}}")
    collected = sorted(p.relative_to(files).as_posix() for p in files.rglob("*") if p.is_file())
    origins = {rel: classify(files / rel, rel, commit, REPO_ROOT) for rel in collected}
    run_log_text = (files / RUN_LOG).read_text(errors="replace") if origins.get(RUN_LOG) == "rewritten_by_job" else None
    binding = report_binding(files, origins)
    step_cap = re.search(r"timed out after ([\d.]+) seconds", harness)
    return {
        "job": status["job_id"],
        "group": run.get("group") or status["job_id"].rsplit("-s", 1)[0],
        "kind": "route",
        "repo": run.get("repo"),
        "source_commit": commit,
        "script": run.get("script"),
        "submitted_by": submitted_by,
        "image_profile": image_profile,
        "image_id": status.get("ami_id"),
        "instance": {
            "id": status.get("instance_id"),
            "type": status.get("instance_type"),
            "vcpus": status.get("vcpus"),
            "physical_cores": status.get("physical_cores"),
            "lifecycle": status.get("lifecycle"),
        },
        "started_at": status.get("started_at"),
        "finished_at": status.get("updated_at"),
        "wall_seconds": run.get("wall_seconds"),
        "state": status.get("state"),
        "detail": status.get("detail"),
        "exit_code": run.get("exit_code"),
        "retry_count": run.get("retry_count"),
        "cpu_busy_fraction": status.get("cpu_busy_fraction"),
        "klt": klt_identity(harness, files),
        "place_and_route": {
            **route_step(run_log_text),
            "step_cap_seconds": float(step_cap.group(1)) if step_cap else None,
            "timed_out": step_cap is not None,
            "committed_run_log": committed_run_log(),
        },
        "declared_outputs": {
            "found": run.get("outputs", {}).get("found", []),
            "missing": run.get("outputs", {}).get("missing", []),
        },
        "collected": {rel: {"origin": origins[rel], "sha256": sha256_file(files / rel), "bytes": (files / rel).stat().st_size} for rel in collected},
        "stale_found_outputs": sorted(rel for rel in collected if origins[rel] == "stale_from_source_tarball"),
        "report": binding,
        "original_run_report_sha256": ORIGINAL_REPORT,
        "probes": probe_status(binding),
        "kept_verbatim": keep_verbatim(shard_dir, status["job_id"], keep_dir, files, origins),
        "upstream": list(UPSTREAM),
    }


def upsert(receipts_path: Path, receipt: dict) -> int:
    doc = json.loads(receipts_path.read_text()) if receipts_path.is_file() else {
        "schema_version": 1,
        "what": "Collected batch receipts for the #1085 ladder_dp route re-runs, oldest first. Each entry is built by bind_rerun_receipt.py from the job's own run.json, status.json, harness.log and collected files; a number here without the binder is a claim.",
        "receipts": [],
    }
    doc["receipts"] = [r for r in doc["receipts"] if r["job"] != receipt["job"]] + [receipt]
    doc["receipts"].sort(key=lambda r: r["started_at"] or "")
    receipts_path.write_text(json.dumps(doc, indent=2) + "\n")
    return len(doc["receipts"])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--shard-dir", required=True, type=Path)
    parser.add_argument("--source-commit", required=True, help="commit named in run.json, available in this checkout")
    parser.add_argument("--submitted-by", required=True)
    parser.add_argument("--image-profile", required=True)
    parser.add_argument("--receipts", type=Path, default=HERE / RECEIPTS_NAME)
    parser.add_argument("--keep-dir", type=Path, default=HERE / KEEP_DIR_NAME)
    args = parser.parse_args(argv)
    try:
        receipt = build_receipt(args.shard_dir, args.source_commit, args.submitted_by, args.image_profile, args.keep_dir)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return EXIT_REFUSED
    count = upsert(args.receipts, receipt)
    print(f"[bind] {receipt['job']}: state={receipt['state']} exit={receipt['exit_code']} "
          f"klt={receipt['klt']['version']} report_bound={receipt['report']['bound']} "
          f"stale_found={len(receipt['stale_found_outputs'])} probes={sorted(set(receipt['probes'].values()))}")
    print(f"[bind] {count} receipt(s) in {args.receipts.name}; verbatim files in {args.keep_dir.name}/")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
