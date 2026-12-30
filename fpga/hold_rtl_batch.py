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
KEYS = ("held-default", "held-m5a-saw", "held-m5a-pulse")
RECORD = ROOT / "fpga" / "reports" / "hold-rtl-306.json"
LIVE_REFS = ROOT / "fpga" / "release" / "evidence" / "r0-reference-live"
DISPLACED = ROOT / "fpga" / "reports" / "hold-rtl-306-displaced"
VERDICTS = ("model", "hold", "release_identity", "queue_and_errors", "order")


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


def displaced(key: str, frames: int, out: Path) -> int:
    """The host's bytes with the gate-off's due moved `frames`, replayed
    through the image's RTL: a REAL displaced release, not a spliced wav."""
    import hold_timing as ht
    import r0_reference as rr
    import uart_host as uh
    import verify_uart_bridge as vub
    m = ht.measure(ht.HELD_COMMANDS[key])
    if ht.hold_verdict(m)[0] != ht.PASS:
        print("REFUSED: the scripted-device run is not clean")
        return 3
    out = out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    prefix = out / "capture"
    ht.write_held_rtl_capture(m["_harness"], prefix)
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
    man = rr.load_manifest()
    with vub.image_config("release"):
        run = vub.simulate_replay(str(prefix), out / "replay", tail_frames=rr.SR,
                                  timeout_s=4 * 3600)
    if run is None:
        print("REFUSED: the replay did not run")
        return 3
    probs = rr.identity_problems(
        json.loads((out / "replay" / "run_identity.json").read_text()), man)
    if probs:
        print(f"REFUSED: not the image's sources: {probs[:4]}")
        return 3
    ok, comp, _ = vub.analyze(run)
    hold = ht.rtl_hold_verdict(vub._rows(run["files"]["wrs"]), m["requested_hold"],
                               m["host_record"]["hold_bound_frames"])
    wav = out / "displaced.wav"
    rr.write_wav(wav, rr.read_i2s(run["files"]["i2s"])[:, 0])
    (out / "displaced.json").write_text(json.dumps(
        {"key": key, "displaced_frames": frames, "model_ok": bool(ok),
         "rtl_hold": hold, "live_cmds_sha256": sha256(f"{prefix}.cmds"),
         "wav_sha256": sha256(wav)}, indent=1) + "\n")
    # the control: the model agrees with the RTL, and the HOLD assertion fails
    good = ok and hold["verdict"] == ht.FAIL and hold["hold"] - hold["requested"] == frames
    print(f"displaced {key} {frames:+d}: model ok {ok}, {hold['reason']}")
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
        "late": [py, me, "displaced", "--key", key, "--frames", str(DISPLACE),
                 "--out", str(out / "late")],
        "early": [py, me, "displaced", "--key", key, "--frames", str(-DISPLACE),
                  "--out", str(out / "early")],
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


def assemble(results: Path) -> int:
    """<results>/sNN/files/hold-rtl-out/<key> -> the committed record, the live
    reference set and the displaced-release captures."""
    record = {"what": "#306: the three held commands through the R0 image's UART RTL",
              "keys": {}}
    worst = 0
    LIVE_REFS.mkdir(parents=True, exist_ok=True)
    DISPLACED.mkdir(parents=True, exist_ok=True)
    for key in KEYS:
        found = sorted(results.glob(f"*/files/hold-rtl-out/{key}"))
        if len(found) != 1 or not (found[0] / "jobs.json").is_file():
            record["keys"][key] = {"state": "NO VERDICT", "reason": "the job did not complete"}
            worst = 3
            continue
        d = found[0]
        jobs = json.loads((d / "jobs.json").read_text())
        if any(jobs["exit"].values()):
            record["keys"][key] = {"state": "NO VERDICT", "jobs": jobs}
            worst = 3
            continue
        rtl = json.loads((d / "rtl" / f"{key}.hold-rtl.json").read_text())
        ref = json.loads((d / "live" / f"{key}.json").read_text())
        rid = json.loads((d / "live" / "work" / key / "replay"
                          / "run_identity.json").read_text())
        same = rtl["live_cmds_sha256"] == ref["schedule"]["live_cmds_sha256"]
        if not same or any(rtl[n]["verdict"] != "PASS" for n in VERDICTS) \
                or ref["verdict"] != "PASS":
            worst = max(worst, 1)
        record["keys"][key] = {
            "state": rtl["state"], "tree": jobs["source"]["tree"],
            "image_source_commit": jobs["source"]["image_source_commit"],
            "taken_from_image_commit": jobs["source"]["taken_from_image_commit"],
            "simulator": rid["identity"]["simulator"],
            "live_cmds_sha256": rtl["live_cmds_sha256"],
            "reference_render_replayed_the_same_bytes": same,
            **{n: rtl[n] for n in VERDICTS},
            "host_record": rtl["host_record"],
            "displaced": {w: json.loads((d / w / "displaced.json").read_text())
                          for w in ("early", "late")},
            "jobs": jobs["exit"]}
        for suffix in (".json", ".plan.json", ".wav"):
            shutil.copyfile(d / "live" / f"{key}{suffix}", LIVE_REFS / f"{key}{suffix}")
        for w in ("early", "late"):
            shutil.copyfile(d / w / "displaced.wav", DISPLACED / f"{key}-{w}.wav")
    RECORD.write_text(json.dumps(record, indent=1) + "\n")
    for key, k in record["keys"].items():
        print(key, {n: k[n]["verdict"] for n in VERDICTS} if "model" in k else k["state"])
    return worst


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
