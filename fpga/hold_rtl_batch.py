#!/usr/bin/env python3
"""fpga/hold_rtl_batch.py -- the #306 UART-RTL replay on the Spot batch fleet.

    python fpga/hold_rtl_batch.py stage --out /tmp/hold-rtl.tar.gz      # local
    <2am>/infra/aws/repo-script-submit.py --tarball /tmp/hold-rtl.tar.gz \
        --script fpga/hold_rtl_batch.py --image-profile sim --issue 306 \
        --shard "run --key held-default" --shard-output 0:hold-rtl-out/held-default \
        ... --pip numpy --pip scipy --pip pyyaml --wait-for-capacity 600
    python fpga/hold_rtl_batch.py assemble --results <collected dir>    # local

`stage` cuts HEAD with the simulated sources replaced by the R0 image's
(baseline-2025.1.json `image.source_commit`), so the RTL replayed is the
TARGET image's and the host is the shipped one. `run` is one held command:
the hold_timing replay, the live-schedule reference render, and two
intentionally displaced releases (+-DISPLACE frames) through the same RTL.
`assemble` writes the committed record and the live reference set. A job that
did not complete is NO VERDICT, never a pass.

Exit: 0 every verdict as expected, 1 one was not, 3 NO VERDICT / REFUSED.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _p in ("fpga", "model", "rtl-sketch", "audition", "tools", "fpga/release"):
    sys.path.insert(0, str(ROOT / _p))

SOURCE_NAME = "hold_rtl_source.json"
DISPLACE = 96                       # frames (2 ms): the displaced releases
DISPLACEMENTS = {"early": -DISPLACE, "late": DISPLACE}
KEYS = ("held-default", "held-m5a-saw", "held-m5a-pulse")
RECORD = ROOT / "fpga" / "reports" / "hold-rtl-306.json"
LIVE_REFS = ROOT / "fpga" / "release" / "evidence" / "r0-reference-live"
DISPLACED = ROOT / "fpga" / "reports" / "hold-rtl-306-displaced"
VERDICTS = ("model", "hold", "release_identity", "queue_and_errors", "order")
JOBS = ("rtl", "render", *DISPLACEMENTS)


def sha256(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def git(*args) -> bytes:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, check=True).stdout


def stage(out: Path) -> int:
    import r0_reference as rr
    dirty = git("status", "--porcelain", "--untracked-files=no").decode().strip()
    if dirty:
        print(f"REFUSED: commit first; the record names HEAD\n{dirty}")
        return 3
    man = rr.load_manifest()
    commit = man["image"]["source_commit"]
    with tempfile.TemporaryDirectory() as td:
        tree = Path(td) / "tree"
        tree.mkdir()
        with tarfile.open(fileobj=__import__("io").BytesIO(git("archive", "HEAD"))) as tf:
            tf.extractall(tree, filter="data")
        moved = rr.stage_plan(man, tree)
        for rel in moved:
            (tree / rel).write_bytes(git("show", f"{commit}:{rel}"))
        left = rr.image_source_problems(man, tree)
        if left:
            print(f"REFUSED: staged tree is not the image's sources: {left[:4]}")
            return 3
        (tree / SOURCE_NAME).write_text(json.dumps(
            {"tree": git("rev-parse", "HEAD").decode().strip(),
             "image_source_commit": commit,
             "taken_from_image_commit": {rel: sha256(tree / rel) for rel in moved}},
            indent=1) + "\n")
        with tarfile.open(out, "w:gz") as tf:
            for p in sorted(tree.iterdir()):
                tf.add(p, arcname=p.name)
    print(f"staged {out}: HEAD + {len(moved)} image source(s) from {commit[:7]}")
    return 0


def displace_capture(prefix, frames: int) -> str:
    """Move the one scheduled event's (the gate-off's) due `frames` in the
    capture at `prefix`, in place. Returns the digest of the replayed bytes."""
    import uart_host as uh
    plan = json.loads(Path(f"{prefix}.plan.json").read_text())
    (ev,) = [r for r in plan["rows"] if r["kind"] == "event"]
    old = bytes.fromhex(ev["packet"])
    e = ev["expect"]
    due16 = ((old[1] | (old[2] << 8)) + frames) & 0xFFFF
    ev["packet"] = uh.pkt_event(due16, e["flag"], e["sec"], e["addr"], e["data"]).hex()
    ev["due"] += frames
    ev["apply_frame"] += frames
    Path(f"{prefix}.plan.json").write_text(json.dumps(plan, indent=1) + "\n")
    Path(f"{prefix}.cmds").write_text("".join(
        f"S {r['send_frame']} {bytes.fromhex(r['packet']).hex(' ')}\n" for r in plan["rows"]))
    return sha256(f"{prefix}.cmds")


def displaced(key: str, frames: int, out: Path) -> int:
    """The host's bytes with the gate-off's due moved `frames`, replayed
    through the image's RTL: a REAL displaced release, not a spliced wav."""
    import hold_timing as ht
    import r0_reference as rr
    import verify_uart_bridge as vub
    m = ht.measure(ht.HELD_COMMANDS[key])
    if ht.hold_verdict(m)[0] != ht.PASS:
        print("REFUSED: the scripted-device run is not clean")
        return 3
    out = out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    prefix = out / "capture"
    ht.write_held_rtl_capture(m["_harness"], prefix)
    stimulus = displace_capture(prefix, frames)
    man = rr.load_manifest()
    with vub.image_config("release"):
        run = vub.simulate_replay(str(prefix), out / "replay", tail_frames=rr.SR,
                                  timeout_s=4 * 3600)
    if run is None:
        print("REFUSED: the replay did not run")
        return 3
    probs = rr.identity_problems(
        json.loads((out / "replay" / "run_identity.json").read_text()), man)
    if run["identity"].get("stimulus") != stimulus:
        probs.append("the replay consumed a different stimulus from the displaced capture")
    if probs:
        print(f"REFUSED: not the image's sources: {probs[:4]}")
        return 3
    replay_ok, comp, _ = vub.analyze(run)
    model_ok = vub.model_equivalence(comp)
    hold = ht.rtl_hold_verdict(vub._rows(run["files"]["wrs"]), m["requested_hold"],
                               m["host_record"]["hold_bound_frames"])
    if model_ok is None or comp.get("report_missing") or hold["verdict"] == ht.REFUSED:
        print(f"REFUSED: incomplete replay or hold measurement: {hold['reason']}")
        return 3
    wav = out / "displaced.wav"
    rr.write_wav(wav, rr.read_i2s(run["files"]["i2s"])[:, 0])
    control = {"key": key, "displaced_frames": frames, "model_ok": model_ok, "replay_ok": replay_ok,
               "rtl_hold": hold, "live_cmds_sha256": sha256(f"{prefix}.cmds"),
               "wav_sha256": sha256(wav)}
    (out / "displaced.json").write_text(json.dumps(control, indent=1) + "\n")
    good = displacement_verdict(control, key, frames) == "PASS"
    print(f"displaced {key} {frames:+d}: model ok {model_ok}, replay ok {replay_ok}, {hold['reason']}")
    return 0 if good else 1


def install_toolchain() -> dict:
    paths = ROOT / "oss-path.txt"
    subprocess.run([sys.executable, str(ROOT / "tools/setup_ci_oss_cad.py")], check=True,
                   env={**os.environ, "GITHUB_PATH": str(paths)})
    env = dict(os.environ)
    env["PATH"] = paths.read_text().strip() + os.pathsep + env["PATH"]
    return env


def run(key: str, out: Path, *, toolchain: bool = True) -> int:
    out = out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    env = install_toolchain() if toolchain else dict(os.environ)
    py = sys.executable
    me = str(Path(__file__).resolve())
    jobs = {
        "rtl": [py, "fpga/hold_timing.py", "rtl", "--key", key, "--outdir", str(out / "rtl")],
        "render": [py, "tools/r0_reference.py", "render", "--schedule", "live",
                   "--commands", key, "--out", str(out / "live")],
        **{direction: [py, me, "displaced", "--key", key, "--frames", str(frames),
                       "--out", str(out / direction)]
           for direction, frames in DISPLACEMENTS.items()},
    }
    procs, logs = {}, {}
    for name, cmd in jobs.items():
        logs[name] = (out / f"{name}.log").open("w")
        procs[name] = subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=logs[name],
                                       stderr=subprocess.STDOUT)
    status = {name: p.wait() for name, p in procs.items()}
    for f in logs.values():
        f.close()
    for name in jobs:
        print(f"--- {name}: exit {status[name]}")
        print((out / f"{name}.log").read_text()[-3000:])
    # the RTL trace dumps are large and reproducible; keep the records
    for p in out.rglob("uart_samp.txt"):
        p.unlink()
    for p in out.rglob("*.vvp"):
        p.unlink()
    (out / "jobs.json").write_text(json.dumps(
        {"key": key, "exit": status,
         "source": json.loads((ROOT / SOURCE_NAME).read_text())}, indent=1) + "\n")
    if any(s not in (0, 1) for s in status.values()):
        return 3
    return 1 if any(status.values()) else 0


def read_json(path: Path) -> dict:
    rec = json.loads(path.read_text())
    if not isinstance(rec, dict):
        raise ValueError(f"{path}: expected a JSON object")
    return rec


def displacement_verdict(control: dict, key: str, frames: int) -> str:
    """The control must exercise the requested displacement and fail the hold check."""
    if (control["key"] != key or type(control["displaced_frames"]) is not int
            or control["displaced_frames"] != frames):
        raise ValueError(f"expected {key} at {frames:+d} frames; got "
                         f"{control['key']} at {control['displaced_frames']} frames")
    hold = control["rtl_hold"]
    model_ok = control["model_ok"]
    # Historical control records used model_ok for the whole replay.
    replay_ok = control.get("replay_ok", model_ok)
    if (type(model_ok) is not bool or type(replay_ok) is not bool
            or hold["verdict"] not in ("PASS", "FAIL")
            or any(type(hold[k]) is not int for k in ("hold", "requested"))):
        raise ValueError("the displacement control did not complete its comparison")
    caught = (model_ok and replay_ok and hold["verdict"] == "FAIL"
              and hold["hold"] - hold["requested"] == frames)
    return "PASS" if caught else "FAIL"

def record_rtl(rtl_dir: Path, key: str, entry: dict) -> str:
    rtl = read_json(rtl_dir / f"{key}.hold-rtl.json")
    entry.update({n: rtl[n] for n in (*VERDICTS, "host_record") if n in rtl})
    if rtl["state"] != "COMPLETE":
        raise ValueError(f"RTL replay incomplete: {rtl.get('reason', rtl['state'])}")
    rtl_id = read_json(rtl_dir / "replay" / key / "run_identity.json")["identity"]
    captured = sha256(rtl_dir / f"{key}.cmds")
    entry["live_cmds_sha256"] = captured
    entry["simulator"] = rtl_id["simulator"]
    entry["rtl_stimulus_sha256"] = rtl_id["stimulus"]
    if rtl_id["stimulus"] != captured or rtl["live_cmds_sha256"] != captured:
        entry["reference_render_replayed_the_same_bytes"] = False
        raise ValueError("RTL stimulus digest differs from the captured host bytes")
    verdicts = {rtl[n]["verdict"] for n in VERDICTS}
    if not verdicts <= {"PASS", "FAIL", "REFUSED"}:
        raise ValueError(f"unrecognized RTL property verdicts: {sorted(verdicts)}")
    if "FAIL" in verdicts:
        return "FAIL"
    if verdicts == {"PASS"}:
        return "PASS"
    raise ValueError("an RTL property comparison refused")


def record_render(live: Path, key: str, entry: dict) -> str:
    ref = read_json(live / f"{key}.json")
    result = {n: ref[n] for n in ("verdict", "replay") if n in ref}
    if "rtl_hold" in ref["schedule"]:
        result["hold"] = ref["schedule"]["rtl_hold"]
    entry["reference_render"] = result
    render = live / "work" / key
    rid = read_json(render / "replay" / "run_identity.json")["identity"]
    stimulus = entry["render_stimulus_sha256"] = rid["stimulus"]
    if not (stimulus == sha256(render / "live.cmds") == ref["schedule"]["live_cmds_sha256"]
            == ref["replayed_stimulus_sha256"]):
        entry["reference_render_replayed_the_same_bytes"] = False
        raise ValueError("reference render stimulus digest differs from the captured host bytes")
    if ref["verdict"] == "FAIL" and not (
            result.get("replay", {}).get("state") == "FAIL"
            or result.get("hold", {}).get("verdict") == "FAIL"):
        raise ValueError("the render did not report a failed replay or hold comparison")
    return ref["verdict"]


def pinned_plan(key: str) -> dict:
    """The plan of the manifest's pinned command, regenerated here: the shard's
    own copy is what is being checked."""
    import r0_reference as rr
    with tempfile.TemporaryDirectory() as td:
        prefix = Path(td) / "capture"
        rr.dry_run_capture(key, rr.load_manifest()["commands"][key], prefix)
        return json.loads(Path(f"{prefix}.plan.json").read_text())


def shard_record(d: Path, key: str, entry: dict) -> dict[Path, bytes]:
    """Read each job's evidence before deciding whether the shard can publish."""
    jobs = read_json(d / "jobs.json")
    codes = jobs["exit"]
    entry["jobs"] = codes
    entry.update({n: jobs["source"][n] for n in
                  ("tree", "image_source_commit", "taken_from_image_commit")})
    if (jobs["key"] != key or not isinstance(codes, dict) or set(codes) != set(JOBS)
            or any(type(code) is not int for code in codes.values())):
        raise ValueError("shard key or job list differs from the requested replay")

    displaced = {}
    entry["displaced"] = displaced
    verdicts, gaps = {}, []
    for job in JOBS:
        label = job if job not in DISPLACEMENTS else f"{job} displacement"
        try:
            if job == "rtl":
                verdict = record_rtl(d / "rtl", key, entry)
            elif job == "render":
                verdict = record_render(d / "live", key, entry)
            else:
                control = displaced[job] = read_json(d / job / "displaced.json")
                verdict = displacement_verdict(control, key, DISPLACEMENTS[job])
            if codes[job] != {"PASS": 0, "FAIL": 1}.get(verdict):
                raise ValueError(f"exit {codes[job]} disagrees with recorded evidence ({verdict})")
            verdicts[job] = verdict
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            gaps.append(f"{label}: {exc}")

    if "rtl" in verdicts and "render" in verdicts:
        same = entry["rtl_stimulus_sha256"] == entry["render_stimulus_sha256"]
        entry["reference_render_replayed_the_same_bytes"] = same
        if not same:
            gaps.append("reference render and RTL stimulus digests differ")
    failed = [job for job, verdict in verdicts.items() if verdict == "FAIL"]
    if failed:
        entry["state"] = "FAIL"
        entry["reason"] = "; ".join([f"completed jobs failed: {', '.join(failed)}", *gaps])
        return {}
    if gaps:
        raise ValueError("; ".join(gaps))

    live = d / "live"
    files = {LIVE_REFS / f"{key}{suffix}": (live / f"{key}{suffix}").read_bytes()
             for suffix in (".json", ".plan.json", ".wav")}
    ref = json.loads(files[LIVE_REFS / f"{key}.json"])
    if json.loads(files[LIVE_REFS / f"{key}.plan.json"]) != pinned_plan(key):
        raise ValueError("the reference plan differs from the pinned command's dry-run capture")
    if hashlib.sha256(files[LIVE_REFS / f"{key}.wav"]).hexdigest() != ref["wav_sha256"]:
        raise ValueError("reference WAV differs from the render record")
    for direction in DISPLACEMENTS:
        wav = (d / direction / "displaced.wav").read_bytes()
        if hashlib.sha256(wav).hexdigest() != displaced[direction]["wav_sha256"]:
            raise ValueError(f"{direction} displacement WAV differs from its replay record")
        files[DISPLACED / f"{key}-{direction}.wav"] = wav
    entry["state"] = "PASS"
    return files


def assemble(results: Path) -> int:
    """Read and verify every shard before installing any of the references."""
    import refusal
    record = {"what": "#306: the three held commands through the R0 image's UART RTL",
              "keys": {}}
    payload = {}
    for key in KEYS:
        entry = {"state": "NO VERDICT", "reference_render_replayed_the_same_bytes": None}
        record["keys"][key] = entry
        found = sorted(results.glob(f"*/files/hold-rtl-out/{key}"))
        if len(found) != 1:
            entry["reason"] = f"expected one shard for {key}, found {len(found)}"
            continue
        try:
            payload.update(shard_record(found[0], key, entry))
        except (OSError, ValueError, KeyError, TypeError, refusal.Refused) as exc:
            entry["reason"] = f"incomplete or inconsistent shard: {exc}"

    states = {entry["state"] for entry in record["keys"].values()}
    if states == {"PASS"}:
        LIVE_REFS.mkdir(parents=True, exist_ok=True)
        DISPLACED.mkdir(parents=True, exist_ok=True)
        for path, data in payload.items():
            path.write_bytes(data)

    RECORD.write_text(json.dumps(record, indent=1) + "\n")
    for key, entry in record["keys"].items():
        verdicts = {n: entry[n].get("verdict") for n in VERDICTS
                    if isinstance(entry.get(n), dict)}
        print(key, entry["state"], verdicts, entry.get("reason", ""))
    return 1 if "FAIL" in states else 3 if "NO VERDICT" in states else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("stage")
    s.add_argument("--out", type=Path, required=True)
    r = sub.add_parser("run")
    r.add_argument("--key", choices=KEYS, required=True)
    r.add_argument("--out", type=Path, default=None)
    r.add_argument("--no-toolchain", action="store_true")
    d = sub.add_parser("displaced")
    d.add_argument("--key", choices=KEYS, required=True)
    d.add_argument("--frames", type=int, required=True)
    d.add_argument("--out", type=Path, required=True)
    a_ = sub.add_parser("assemble")
    a_.add_argument("--results", type=Path, required=True)
    a = ap.parse_args(argv)
    if a.cmd == "stage":
        return stage(a.out)
    if a.cmd == "run":
        return run(a.key, a.out or ROOT / "hold-rtl-out" / a.key,
                   toolchain=not a.no_toolchain)
    if a.cmd == "displaced":
        return displaced(a.key, a.frames, a.out)
    return assemble(a.results)


if __name__ == "__main__":
    raise SystemExit(main())
