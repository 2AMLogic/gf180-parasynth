#!/usr/bin/env python3
"""Collect the voice-only fit runs into compact, self-describing evidence (issue #1049).

    collect_voice_only.py --out pnr/orfs/evidence/voice_only \
        --run voice-legacy-afe54f98=pnr/orfs/work/logs/gf180/synth_top/voice_legacy:1_synth.json,... \
             --source voice-legacy-afe54f98=afe54f98 \
        --run control-replay-d1e5068=/tmp/x/control-work/logs/gf180/synth_top/archived:1_synth.json,1_synth.log,1_2_yosys.log \
             --source control-replay-d1e5068=2c7e3b53:/tmp/x/control --variant control-replay-d1e5068=archived \
        --variant voice-legacy-afe54f98=voice_legacy --batch /tmp/orfs-batch2.json

For each --run NAME=LOGDIR:FILES it copies the named stage files out of an ORFS log
directory into OUT/NAME/, and writes OUT/NAME/run.json beside them: the command
line (read from the run_all.py batch records, matched on the run's FLOW_VARIANT),
its exit status and seconds, the image digest, the tool versions from inside the
image, and the sha256 of every RTL and config file the run read.

--source NAME=COMMIT[:TREE] names the commit whose tree the run read. Without
TREE, the files are read from this checkout and REFUSED unless they are byte-identical
to COMMIT's (so evidence cannot be collected for a run whose inputs have since moved);
with TREE, collection requires the staged launcher, its work directory and the
tech-map paths read by Yosys to agree with the recorded invocation. The staged
inputs, including ROMs, must match COMMIT. A log larger than --keep-bytes is
replaced by a receipt of its tool and input-path lines with the full file's sha256 and line count recorded, so a
reader can tell a receipt from the log.

OUT/MANIFEST.json lists every file with its sha256. Nothing here computes a
verdict: that is voice_only_fit.py report, which reads what this writes.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
IMAGE = ("openroad/orfs:26Q3-296-gda37dce1c@sha256:ebc8142da6d65d1a1e9a528aa2cedcde356243465dd859af8d3ade51075f8cb2")
RTL_FILES = ("synth_top.v", "spi_ctl.v", "drum_regs.v", "drum_kit.v", "drum_dp.v", "modal_dp.v", "voice_dp.v",
             "recip_div.v", "ladder_dp_n.v", "i2s_tx.v", "osc_2x_saw_bank.v", "osc_2x_saw_path.v",
             "polyblep_saw_pair.v", "osc_substep_pair.v", "decimate_2x_tm_sym.v", "rate_conv_2x.v")
RECEIPT = re.compile(r"\[(INFO|WARNING|ERROR) [A-Z]+-\d+\]|Executing Verilog-2005 frontend:"
                     r"|^Extracting clock period from SDC file:|^Elapsed time|^\d_\S+\s+\.\S+\s+\d+\s+\d+")


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def git(*args, cwd=ROOT):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True).stdout.strip()


def tool_versions(image):
    r = subprocess.run(["docker", "run", "--rm", "--platform", "linux/amd64", image, "bash", "-lc",
                        "source /OpenROAD-flow-scripts/env.sh >/dev/null 2>&1; yosys -V; openroad -version"],
                       capture_output=True, text=True, timeout=600)
    return dict(yosys=r.stdout.splitlines()[0] if r.stdout else None,
                openroad=r.stdout.splitlines()[-1] if r.stdout else None, rc=r.returncode)


def batch_records(paths):
    recs = []
    for p in paths:
        if os.path.exists(p):
            recs += json.load(open(p))
    return recs


def find_cmd(recs, variant, tree, logdir):
    """For a staged source, match the run that produced these logs, even on a retry."""
    hits = [r for r in recs if f"FLOW_VARIANT={variant}" in shlex.split(r["cmd"])]
    if not tree:
        return hits[-1] if hits else None
    reason = "staged source requires a matching batch record"
    for rec in reversed(hits):
        try:
            check_staged_run(tree, variant, rec["cmd"], Path(logdir) / "1_2_yosys.log", logdir)
        except ValueError as exc:
            reason = str(exc)
            continue
        if rec.get("state") != "PASS" or rec.get("rc") != 0:
            raise ValueError("the matching staged run did not complete successfully")
        return rec
    raise ValueError(reason)


def check_staged_run(tree, variant, command, yosys_log, logdir=None):
    """Bind the claimed source and work directory to the launcher and Yosys readback."""
    tree = Path(tree)
    args = shlex.split(command)
    if args[:1] == ["env"]:
        args.pop(0)
    work = tree / "pnr/orfs/work"
    while args and "=" in args[0]:
        key, value = args.pop(0).split("=", 1)
        if key == "ORFS_WORK":
            work = Path(value)
    launcher = tree / "pnr/orfs/run-orfs.sh"
    if args[:2] != [str(launcher), "synth_top"]:
        raise ValueError(f"the command did not use the staged launcher {launcher}")
    if not work.is_absolute() or f"FLOW_VARIANT={variant}" not in args[2:]:
        raise ValueError("the staged run needs its absolute work path and recorded flow variant")
    run = Path("gf180/synth_top") / variant
    if logdir is not None and Path(logdir).resolve() != (work / "logs" / run).resolve():
        raise ValueError("the collected logs are outside the recorded run's log directory")

    lines = Path(yosys_log).read_text().splitlines()
    clock = work / "results" / run / "clock_period.txt"
    clock_prefix = "Extracting clock period from SDC file: "
    clocks = {line.removeprefix(clock_prefix) for line in lines if line.startswith(clock_prefix)}
    if clocks != {str(clock)}:
        raise ValueError("the staged run's Yosys log names a different work directory")
    maps = set()
    for line in lines:
        match = re.match(r"^\d+(?:\.\d+)*\. Executing Verilog-2005 frontend: (.+)$", line)
        if match and Path(match[1]).name in ("cells_adders.v", "cells_latch.v"):
            maps.add(Path(os.path.normpath(match[1])))
    expected = {tree / "pnr/orfs/gf180_7t" / name for name in ("cells_adders.v", "cells_latch.v")}
    if maps != expected:
        raise ValueError("Yosys did not read the adder and latch maps from the staged source tree")


def input_hashes(tree=None):
    base = tree or ROOT
    out = {}
    for n in RTL_FILES:
        p = os.path.join(base, "rtl-sketch", n)
        out[f"rtl-sketch/{n}"] = sha256(p) if os.path.exists(p) else None
    for n in ("pnr/orfs/synth_top/config.mk", "pnr/orfs/synth_top/constraint.sdc",
              "pnr/orfs/gf180_7t/cells_adders.v", "pnr/orfs/gf180_7t/cells_latch.v",
              "pnr/orfs/gf180_7t/synth_unsigned.tcl"):
        p = os.path.join(base, n)
        out[n] = sha256(p) if os.path.exists(p) else None
    return out


INPUT_PATHS = ["rtl-sketch", "spec/reference/tables", "pnr/orfs/synth_top", "pnr/orfs/gf180_7t"]


def check_staged_tree(tree, commit):
    """Check staged input bytes against Git, including ROMs and include files."""
    tree = Path(tree)
    remaining = {str(p.relative_to(tree)) for directory in INPUT_PATHS
                 for p in (tree / directory).rglob("*") if p.is_file()}
    archive = subprocess.check_output(["git", "archive", "--format=tar", commit, "--", *INPUT_PATHS], cwd=ROOT)
    with tarfile.open(fileobj=io.BytesIO(archive)) as contents:
        for member in contents:
            if not member.isfile():
                continue
            file = tree / member.name
            if member.name not in remaining or file.read_bytes() != contents.extractfile(member).read():
                raise ValueError(f"staged {member.name} differs from {commit}")
            remaining.remove(member.name)
    if remaining:
        raise ValueError(f"unexpected staged input outside {commit}: {min(remaining)}")


def write_json(path, obj):
    with open(path, "w") as fh:
        json.dump(obj, fh, indent=1, sort_keys=True)
        fh.write("\n")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", required=True)
    ap.add_argument("--run", action="append", default=[], metavar="NAME=LOGDIR:FILES")
    ap.add_argument("--source", action="append", default=[], metavar="NAME=COMMIT[:TREE]")
    ap.add_argument("--batch", action="append", default=[], help="run_all.py --json record holding the command")
    ap.add_argument("--variant", action="append", default=[], metavar="NAME=FLOW_VARIANT")
    ap.add_argument("--keep-bytes", type=int, default=250_000)
    ap.add_argument("--image", default=IMAGE)
    a = ap.parse_args(argv)
    sources = {}
    for spec in a.source:
        name, _, rest = spec.partition("=")
        commit, _, tree = rest.partition(":")
        full = git("rev-parse", "--verify", commit + "^{commit}")
        if not full:
            print(f"collect_voice_only: REFUSED -- {commit} is not a commit"); return 2
        if tree:
            if not os.path.isdir(tree):
                print(f"collect_voice_only: REFUSED -- {tree} is not a directory"); return 2
        else:
            # the inputs in this checkout must still be the ones at COMMIT
            d = subprocess.run(["git", "diff", "--quiet", full, "--", *INPUT_PATHS], cwd=ROOT)
            u = subprocess.run(["git", "status", "--porcelain", "--", *INPUT_PATHS], cwd=ROOT,
                               capture_output=True, text=True).stdout.strip()
            if d.returncode != 0 or u:
                print(f"collect_voice_only: REFUSED -- RTL, ROMs or ORFS inputs "
                      f"differ from {commit} (diff rc {d.returncode}; untracked/modified: {u or 'none'})")
                return 2
        sources[name] = dict(commit=full, tree=(os.path.abspath(tree) if tree else None))
    recs = batch_records(a.batch)
    variants = dict(v.split("=", 1) for v in a.variant)
    runs = []
    for spec in a.run:
        name, _, rest = spec.partition("=")
        logdir, _, files = rest.partition(":")
        if not os.path.isdir(logdir):
            print(f"collect_voice_only: REFUSED -- {logdir} is not a directory"); return 2
        if name not in sources:
            print(f"collect_voice_only: REFUSED -- no --source for {name}"); return 2
        src = sources[name]
        variant = variants.get(name)
        try:
            rec = find_cmd(recs, variant, src["tree"], logdir)
            if src["tree"]:
                check_staged_tree(src["tree"], src["commit"])
        except (OSError, ValueError, subprocess.CalledProcessError) as exc:
            print(f"collect_voice_only: REFUSED -- {name}: {exc}")
            return 2
        runs.append((name, logdir, files, src, variant, rec))

    versions = tool_versions(a.image)
    digest = subprocess.run(["docker", "image", "inspect", a.image, "--format", "{{.Id}}"],
                            capture_output=True, text=True).stdout.strip()
    if os.path.isdir(a.out):
        shutil.rmtree(a.out)
    os.makedirs(a.out)
    for name, logdir, files, source, variant, rec in runs:
        dst = os.path.join(a.out, name)
        os.makedirs(dst)
        copied, receipts = {}, {}
        for n in files.split(","):
            src = os.path.join(logdir, n)
            if not os.path.exists(src):
                print(f"collect_voice_only: REFUSED -- {src} is missing"); return 2
            if n.endswith(".log") and os.path.getsize(src) > a.keep_bytes:
                with open(src, errors="replace") as fh:
                    lines = fh.read().splitlines()
                keep = [ln for ln in lines if RECEIPT.search(ln)]
                with open(os.path.join(dst, n), "w") as fh:
                    fh.write(f"# receipt of {n}: {len(keep)} of {len(lines)} lines kept (tool messages, "
                             f"input paths and stage timings); full file sha256 {sha256(src)}\n")
                    fh.write("\n".join(keep) + "\n")
                receipts[n] = dict(full_sha256=sha256(src), full_lines=len(lines), kept_lines=len(keep),
                                   full_bytes=os.path.getsize(src))
                copied[n] = sha256(os.path.join(dst, n))
            else:
                shutil.copy2(src, os.path.join(dst, n))
                copied[n] = sha256(os.path.join(dst, n))
        meta = dict(name=name, flow_variant=variant, command=(rec["cmd"] if rec else None),
                    state=(rec["state"] if rec else None), exit_code=(rec["rc"] if rec else None),
                    seconds=(round(rec["secs"], 1) if rec and rec.get("secs") else None),
                    source_commit=source["commit"],
                    source_tree=("git archive of the commit, staged at " + source["tree"]) if source["tree"]
                                else "this checkout, verified byte-identical to the commit",
                    image=a.image, image_id=digest, tools=versions, inputs_sha256=input_hashes(source["tree"]),
                    files_sha256=copied, log_receipts=receipts,
                    host=dict(platform=platform.platform(), machine=platform.machine(),
                              nproc=os.cpu_count()),
                    collected_utc=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
        write_json(os.path.join(dst, "run.json"), meta)
        print(f"collect_voice_only: {name}: {len(copied)} file(s) from {logdir}"
              + (f", {len(receipts)} as receipts" if receipts else "")
              + (f", exit {meta['exit_code']} in {meta['seconds']} s" if rec else ", NO batch record"))
    manifest = {}
    for dp, _, fns in os.walk(a.out):
        for fn in sorted(fns):
            p = os.path.join(dp, fn)
            manifest[os.path.relpath(p, a.out)] = dict(sha256=sha256(p), bytes=os.path.getsize(p))
    write_json(os.path.join(a.out, "MANIFEST.json"), manifest)
    print(f"collect_voice_only: wrote {len(manifest)} files under {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
