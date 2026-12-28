#!/usr/bin/env python3
"""Voice-only quarter-slot fit (issue #1049): the controls and the verdict, from files.

    voice_only_fit.py control  ARCHIVED_1_synth.json REPLAY_1_synth.json
    voice_only_fit.py hierarchy --drums | --no-drums [--chparam NAME=VALUE] [-D DEFINE]...
                                 (--rtlil FILE | --top NAME SOURCES...) [--yosys BIN]
    voice_only_fit.py report   EVIDENCE_DIR

Three questions, each with its own refusal. Exit status is the repository's
convention: 0 the claim held, 1 it did not, 2 REFUSED (a precondition failed,
nothing was measured).

control   Replay of the archived synthesis against the archived metrics, at
          their published precision. The archived file says 59,289 standard
          cells and 1,979,380 um2; a replay that lands anywhere else means the
          instrument is not the one that produced the archive, and no voice
          area measured with it may be quoted.

hierarchy  What the design contains, read from the elaborated cells and not
          from the source text. --no-drums requires the voice, the ladder,
          spi_ctl and i2s_tx each exactly once and no drum_regs or drum_kit
          cell anywhere; it is asked of the voice-alone top, synth_top_voice
          (rtl-sketch/synth_top_voice.v, generated from synth_top.v; the ORFS
          flow builds it with VOICE_ONLY=1). --drums is the negative control,
          asked of synth_top: the same four present, and the absence assertion
          must REJECT, naming the two drum instances and nothing else. A control
          that rejects the wrong cells, or rejects for another reason, is not a
          control.

report    First qualify this batch's sibling control-replay-d1e5068 against the
          archive and its recorded source paths. Only then read the arm's own
          stage files (an evidence directory in the layout of
          pnr/orfs/evidence/voice_only/), each matching the digest in that
          arm's receipt of a successful run on the pinned image whose command
          selected the voice the arm is named for. Two verdicts, each re-derived:
          DOES NOT FIT (exit 1) when the synthesised standard cells alone exceed
          the fixed core -- a utilisation above 100 % is an impossibility, not a
          density, so no placement is consulted and no placement number is
          printed; FITS AT PLACEMENT (exit 0) only from a completed detailed
          placement with zero final violations, its rectangles read from the
          floorplan log, utilisation from the placed area over the fixed core and
          headroom as the difference. A die that is not the quarter slot, an
          unexplained tool error, a detailed placement that did not finish
          cleanly, or a missing input is REFUSED, never a verdict.
"""
from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys

if __package__:
    from .collect_voice_only import IMAGE, check_run, parse_invocation, sha256
else:
    from collect_voice_only import IMAGE, check_run, parse_invocation, sha256

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))

# The quarter slot, as fixed inputs (docs/pnr-synth-top.md section 2): the
# wafer.space gf180mcu quarter slot inside the default pad ring.
DIE = (0.0, 0.0, 1314.88, 1317.12)
CORE = (10.64, 11.76, 1304.24, 1305.36)
DIE_AREA = (DIE[2] - DIE[0]) * (DIE[3] - DIE[1])          # 1,731,850 um2
CORE_AREA = (CORE[2] - CORE[0]) * (CORE[3] - CORE[1])    # 1,673,401 um2

# The archived synthesis of the joined chip at d1e5068, at its published precision.
ARCHIVED = dict(stdcell_count=59289, stdcell_area_um2=1979380.0, nets=63319, io=9)
ARCHIVE_FILE = Path(HERE) / "evidence/synth_top/quarterslot-does-not-fit/1_synth.json"
# This commit contains the archived config and the same RTL and ROMs as d1e5068.
ARCHIVE_SOURCE = "2c7e3b53eea082d12c1b7801555759e283ba8537"
METRIC = {"stdcell_count": "synth__design__instance__count__stdcell",
          "stdcell_area_um2": "synth__design__instance__area__stdcell",
          "nets": "synth__design__nets", "io": "synth__design__io"}
# The archived JSON carries the area to six significant digits (1.97938e+06):
# its published precision is 1 um2 at that scale, which is +-5 on the stored value.
TOL = {"stdcell_count": 0, "stdcell_area_um2": 5.0, "nets": 0, "io": 0}

# The trailing `*` is load-bearing. A parameterised instance is elaborated under a
# derived name in one of two forms: `$paramod$<hash>\\drum_kit`, which yosys uses for
# the real drum modules (four parameters), or `$paramod\\drum_kit\\STOPS=...`, which a
# one-parameter module gets under plain `read_verilog` on yosys 0.67. `t:*drum_kit`
# matches the first and not the second, so there an assertion written that way is
# satisfied by the joined design. Both were measured on 2026-12-27
# (docs/pnr-voice-only.md; evidence/voice_only/hierarchy.txt sections D and E).
KEPT = ("t:voice_dp", "t:*ladder_dp_n*", "t:spi_ctl", "t:i2s_tx")
DRUMS = ("t:*drum_regs*", "t:*drum_kit*")


def refuse(msg: str) -> int:
    print(f"voice_only_fit: REFUSED -- {msg}")
    return 2


def _last_line(text: str) -> str:
    lines = [ln for ln in text.strip().splitlines() if ln.strip()]
    return lines[-1][:200] if lines else "(no output)"


def _assertion(text: str) -> str:
    """yosys's own statement of which assertion failed, else the last line."""
    hits = [ln.strip() for ln in text.splitlines() if "Assertion failed" in ln]
    return hits[-1][:200] if hits else _last_line(text)


def _eq(a, b, tol) -> bool:
    return abs(float(a) - float(b)) <= tol


# ---------------------------------------------------------------- control ----
def control(archived_path: str, replay_path: str, *, quiet_match=False) -> int:
    """0: the replay is the archive, at published precision. 1: it is not. 2: no verdict."""
    try:
        archived = json.load(open(archived_path))
        replay = json.load(open(replay_path))
    except (OSError, ValueError) as exc:
        return refuse(f"control metrics unreadable: {exc}")
    if not isinstance(archived, dict) or not isinstance(replay, dict):
        return refuse("control metrics must be JSON objects")
    for name, key in METRIC.items():
        if key not in archived or key not in replay:
            return refuse(f"metric {key} is missing from one of the two files")
        if any(type(row[key]) not in (int, float) for row in (archived, replay)):
            return refuse(f"metric {key} must be a number in both files")
        if not _eq(archived[key], ARCHIVED[name], TOL[name]):
            return refuse(f"the archived file's {name} is {archived[key]}, not the published "
                          f"{ARCHIVED[name]}: it is not the archive this control is for")
    if replay.get("synth__flow__errors__count") != 0:
        return refuse(f"the replay needs a zero flow error count, got {replay.get('synth__flow__errors__count')}")
    bad = [f"{name}: archived {archived[key]}, replay {replay[key]}"
           for name, key in METRIC.items() if not _eq(archived[key], replay[key], TOL[name])]
    if bad:
        print("voice_only_fit: CONTROL FAILED -- " + "; ".join(bad)
              + " -- the instrument did not reproduce the archive; no voice area from it may be quoted")
        return 1
    if quiet_match:
        return 0
    print(f"voice_only_fit: control PASSED -- the replay matches the archived synthesis at the "
          f"published precision: {int(replay[METRIC['stdcell_count']]):,} standard cells, "
          f"{int(replay[METRIC['stdcell_area_um2']]):,} um2, {replay[METRIC['nets']]:,} nets, "
          f"{replay[METRIC['io']]} IOs")
    return 0


# ------------------------------------------------------------- hierarchy ----
def _run(cmd, cwd=None, timeout=3600) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)


def hierarchy(*, drums: bool, yosys: str = "yosys", rtlil: str | None = None,
              top: str | None = None, sources=(), chparam: str | None = None,
              defines=()) -> int:
    """The elaborated cells, read by yosys. 0 held, 1 did not, 2 could not run.

    One yosys run lists every drum_regs and drum_kit cell by name, after asserting
    the four voice blocks present. A second, only for --drums, is the yosys-level
    absence assertion the documentation quotes: it must FAIL and name exactly the
    listed cells, which is what makes it a control rather than a query."""
    if rtlil:
        if not os.path.exists(rtlil):
            return refuse(f"checkpoint {rtlil} does not exist")
        if chparam:
            return refuse("--chparam applies to sources; a checkpoint is already elaborated")
        setup = f"read_rtlil {rtlil}; "
        what = f"ORFS checkpoint {os.path.basename(rtlil)}"
    else:
        if not top or not sources:
            return refuse("hierarchy needs --rtlil FILE, or --top NAME and SOURCES")
        missing = [s for s in sources if not os.path.exists(s)]
        if missing:
            return refuse(f"source(s) missing: {', '.join(missing)}")
        ch = ""
        if chparam:
            name, _, value = chparam.partition("=")
            if not name or not value:
                return refuse(f"--chparam {chparam!r} is not NAME=VALUE")
            ch = f" -chparam {name} {value}"
        defs = "".join(f"-D{d} " for d in defines)
        setup = f"read_verilog {defs}{' '.join(sources)}; hierarchy -check -top {top}{ch}; "
        what = ("sources" + (f" with {chparam}" if chparam else "") +
                (f", defines {' '.join(defines)}" if defines else ", no defines"))
    present = "".join(f"select -assert-count 1 {k}; " for k in KEPT)
    listing = "".join(f'select -clear; log "VFIT_BEGIN {t}"; select -list {t}; log "VFIT_END {t}"; '
                      for t in DRUMS)
    try:
        r = _run([yosys, "-p", setup + present + listing])
    except (OSError, subprocess.TimeoutExpired) as exc:
        return refuse(f"yosys could not be run: {exc}")
    out = r.stdout + r.stderr
    # Completion is read from a marker on a line of its own, never with `in`: yosys
    # echoes the whole command line first, so a substring test for the end marker is
    # satisfied by a script that aborted on its first assertion.
    last = DRUMS[-1]
    finished = any(ln.strip() in (f"VFIT_END {last}", f'"VFIT_END {last}"') for ln in out.splitlines())
    if r.returncode != 0 or not finished:
        msg = _last_line(out)
        if "Assertion failed" in out and not drums:
            print(f"voice_only_fit: HIERARCHY MISMATCH -- a block the voice needs is not present "
                  f"exactly once ({what}): {_assertion(out)}")
            return 1
        return refuse(f"yosys did not finish the selectors ({what}): {msg}")
    cells = {t: _listed(out, t) for t in DRUMS}
    total = sum(len(v) for v in cells.values())
    if not drums:
        if total:
            print("voice_only_fit: HIERARCHY MISMATCH -- drum cells are in the no-drums selection "
                  f"({what}): {cells}")
            return 1
        print(f"voice_only_fit: hierarchy OK -- voice_dp, ladder_dp_n, spi_ctl and i2s_tx present "
              f"exactly once, no drum_regs or drum_kit cell ({what})")
        return 0
    if sorted(len(v) for v in cells.values()) != [1, 1]:
        print("voice_only_fit: HIERARCHY MISMATCH -- --drums was asked of a design without exactly "
              f"one drum_regs and one drum_kit cell ({what}): {cells}")
        return 1
    try:
        r2 = _run([yosys, "-q", "-p", setup + present + f"select -assert-none {' '.join(DRUMS)}; "])
    except (OSError, subprocess.TimeoutExpired) as exc:
        return refuse(f"yosys could not be run: {exc}")
    out2 = r2.stdout + r2.stderr
    if r2.returncode == 0:
        print("voice_only_fit: HIERARCHY MISMATCH -- the absence assertion ACCEPTED the joined "
              f"design ({what})")
        return 1
    if r2.returncode != 1 and "Assertion failed" not in out2:
        return refuse(f"the absence assertion run did not complete: {_last_line(out2)}")
    if "Assertion failed: selection is not empty" not in out2:
        return refuse(f"the absence assertion failed for another reason: {_last_line(out2)}")
    named = _selected(out2)
    if sorted(named) != sorted(sum(cells.values(), [])):
        return refuse(f"the absence assertion named {named}, not the listed drum cells {cells}")
    print("voice_only_fit: hierarchy control OK -- the absence assertion rejected exactly "
          f"{', '.join(named)}; voice_dp, ladder_dp_n, spi_ctl and i2s_tx present ({what})")
    return 0


def _listed(out: str, sel: str) -> list[str]:
    """The cell names yosys printed for one selector, between its two markers."""
    lines, keep = [], False
    for ln in out.splitlines():
        if ln.strip() in (f"VFIT_BEGIN {sel}", f'"VFIT_BEGIN {sel}"'):
            keep = True
            continue
        if ln.strip() in (f"VFIT_END {sel}", f'"VFIT_END {sel}"'):
            break
        if keep and ln.strip() and "Executing SELECT pass" not in ln:
            lines.append(ln.strip())
    return lines


def _selected(out: str) -> list[str]:
    """The objects yosys lists after `Selection contains:` on a failed assert-none."""
    names, seen = [], False
    for ln in out.splitlines():
        if ln.startswith("Selection contains:"):
            seen = True
            continue
        if seen and ln.strip():
            names.append(ln.strip())
    return names


# ---------------------------------------------------------------- report ----
def _rects_from_log(path: str) -> dict:
    rects, tag = {}, None
    for line in open(path, errors="replace"):
        m = re.search(r"\[INFO IFP-\d+\]\s+(?i:(die|core))\b", line)
        if m:
            tag = m.group(1).lower()
            r = re.search(r"\(\s*([-\d.]+)\s+([-\d.]+)\s*\)\s*-?\s*\(\s*([-\d.]+)\s+([-\d.]+)\s*\)", line)
            if r:
                rects[tag] = tuple(float(x) for x in r.groups())
    return rects


# What each voice arm claims to have synthesised: its flow variant and its defines.
# Both select the voice alone, by VOICE_ONLY=1 (synth_top_voice.v, no drum source).
SHIP_DEFINES = ["-DVOICE_FILTER_2X", "-DVOICE_OSC_2X"]
ARMS = {"legacy": ("voice_legacy", []), "ship": ("voice_ship", SHIP_DEFINES)}
# The only make words a fit run may carry. Anything else (VERILOG_FILES,
# DESIGN_CONFIG, VERILOG_TOP_PARAMS, SYNTH_HIERARCHICAL, ...) could change what
# was synthesised.
MAKE_GOALS = {"synth", "floorplan", "place", "finish"}
MAKE_VARS = {"FLOW_VARIANT", "DIE_AREA", "CORE_AREA", "PLACE_DENSITY", "VERILOG_DEFINES", "VOICE_ONLY"}


def check_selection(name: str, flow_variant: str, make_args: list[str]) -> set:
    """The arm's NAME is what gets quoted, so its recorded run must have built that voice.
    Returns the make goals it ran; whether placement is among them is the verdict's call."""
    claim = re.fullmatch(r"voice-(legacy|ship)-[0-9a-f]+", name)
    if not claim:
        raise ValueError(f"{name} does not name a voice-legacy or voice-ship arm")
    variant, defines = ARMS[claim[1]]
    if flow_variant != variant:
        raise ValueError(f"{name} needs flow variant {variant}, not {flow_variant}")
    values, goals = {}, set()
    for arg in make_args:
        key, sep, value = arg.partition("=")
        if not sep and arg in MAKE_GOALS:
            goals.add(arg)
        elif sep and key in MAKE_VARS and key not in values:
            values[key] = value
        else:
            raise ValueError(f"the arm's command carries {arg!r}, which may change the selection")
    if values.get("VOICE_ONLY") != "1":
        raise ValueError(f"{name} needs VOICE_ONLY=1, the voice alone (synth_top_voice, no drum source)")
    got = sorted(values.get("VERILOG_DEFINES", "").split())
    if got != defines:
        raise ValueError(f"{name} needs VERILOG_DEFINES {defines}, the command has {got}")
    return goals


def _cells(metrics: dict, stage: str) -> tuple:
    """(count, area) of the standard cells a stage recorded, or REFUSED if it did not."""
    try:
        count = int(metrics[f"{stage}__design__instance__count__stdcell"])
        area = float(metrics[f"{stage}__design__instance__area__stdcell"])
    except (KeyError, TypeError, ValueError):
        raise ValueError(f"1_synth.json does not record a synthesised standard-cell count and area")
    if not (count > 0 and math.isfinite(area) and area > 0):
        raise ValueError(f"1_synth.json records {count} cells of {area} um2: not a synthesised design")
    return count, area


def _error_lines(*logs) -> str | None:
    for lp in logs:
        # OpenROAD writes `[ERROR DPL-0034] message` -- the bracket closes after the
        # code, so a test for the literal `[ERROR]` never fires on a real one. It did
        # not, on this tool's first version, and the injected-line control caught it.
        errs = [ln.rstrip() for ln in open(lp, errors="replace") if ERROR_LINE.search(ln)]
        if errs:
            return (f"{os.path.basename(lp)} carries {len(errs)} tool error line(s); first: "
                    f"{errs[0][:160]}")
    return None


def _floorplan_problem(floor: dict | None, fp_log: str, tap_log: str) -> str | None:
    """Why the recorded floorplan is not a clean floorplan of the quarter slot, or None."""
    missing = [os.path.basename(p) for p in (fp_log, tap_log) if not os.path.exists(p)]
    if floor is None:
        missing.insert(0, "2_1_floorplan.json")
    if missing:
        return f"the run floorplanned but lacks {', '.join(missing)}; nothing is concluded"
    why = _error_lines(fp_log, tap_log)
    if why:
        return why
    rects = _rects_from_log(fp_log)
    for tag, want in (("die", DIE), ("core", CORE)):
        got = rects.get(tag)
        if got is None:
            return f"the floorplan log does not print the {tag} rectangle"
        if any(abs(g - w) > 0.01 for g, w in zip(got, want)):
            return f"the floorplan used {tag} {got}, not the fixed quarter-slot {want}"
    for key, want in (("floorplan__design__die__area", DIE_AREA),
                      ("floorplan__design__core__area", CORE_AREA)):
        if key not in floor or not _eq(floor[key], want, 5.0):
            return f"floorplan reports {key} {floor.get(key)}, not the fixed {want:.0f}"
    return None


def report(evidence_dir: str, out=None) -> int:
    """Return a placement verdict only after this batch reproduces the archive."""
    run_dir = Path(evidence_dir)
    replay = run_dir.parent / "control-replay-d1e5068"
    metrics = replay / "1_synth.json"
    if control(ARCHIVE_FILE, metrics, quiet_match=True) != 0:
        return refuse("the archived synthesis control did not pass; voice fit is uncontrolled")

    # Matching the four numbers also holds if someone copies the archive. Tie
    # the replay to a successful run, its inputs as seen by Yosys, and this flow.
    try:
        meta = json.loads((replay / "run.json").read_text())
        measured = json.loads((run_dir / "run.json").read_text())
        if meta["state"] != "PASS" or meta["exit_code"] != 0 or meta["source_commit"] != ARCHIVE_SOURCE:
            raise ValueError("missing successful run of the archived source")
        if meta["image"] != IMAGE or measured["image"] != IMAGE:
            raise ValueError("the replay and voice run must use the pinned ORFS image")
        log = replay / "1_2_yosys.log"
        for file in (metrics, log):
            if sha256(file) != meta["files_sha256"][file.name]:
                raise ValueError(f"{file.name} differs from the replay receipt")
        prefix = "git archive of the commit, staged at "
        source = meta["source_tree"]
        if not isinstance(source, str) or not source.startswith(prefix):
            raise ValueError("the receipt does not identify a staged archive")
        check_run(source[len(prefix):], meta["flow_variant"], meta["command"], log)
    except (KeyError, OSError, TypeError, ValueError) as exc:
        return refuse(f"archive replay provenance: {exc}")

    out = out or sys.stdout
    def load(name):
        p = os.path.join(evidence_dir, name)
        if not os.path.exists(p):
            return None
        try:
            return json.load(open(p))
        except ValueError:
            return None
    synth, floor, place = load("1_synth.json"), load("2_1_floorplan.json"), load("3_5_place_dp.json")
    fp_log, dp_log, gp_log, tap_log = (os.path.join(evidence_dir, n) for n in (
        "2_1_floorplan.log", "3_5_place_dp.log", "3_3_place_gp.log", "2_3_floorplan_tapcell.log"))
    if synth is None:
        return refuse(f"{evidence_dir} lacks 1_synth.json; nothing is concluded")
    # The arm's receipt binds the synthesis stage whatever the verdict is going to
    # be. Stage files are picked up by name: 1_synth.json must be the one this
    # arm's own run wrote.
    try:
        if measured["name"] != run_dir.resolve().name:
            raise ValueError(f"the receipt is for {measured['name']}, not {run_dir.resolve().name}")
        if measured["state"] != "PASS" or measured["exit_code"] != 0:
            raise ValueError("the arm's run did not succeed")
        source, prefix = measured["source_tree"], "git archive of the commit, staged at "
        tree = source[len(prefix):] if source.startswith(prefix) else None
        _, targets = parse_invocation(measured["command"], tree, measured["flow_variant"], IMAGE)
        goals = check_selection(measured["name"], measured["flow_variant"], targets)
        # A run that recorded a floorplan promises its files: a missing one is a refusal.
        floorplanned = bool(goals & {"floorplan", "place", "finish"})
        floor_files = ("2_1_floorplan.json", "2_1_floorplan.log", "2_3_floorplan_tapcell.log")
        for name in ("1_synth.json",) + floor_files:
            if not (floorplanned and name in floor_files) and not os.path.exists(run_dir / name):
                continue
            if measured["files_sha256"].get(name) != sha256(run_dir / name):
                raise ValueError(f"{name} is not the file in this arm's receipt")
    except (AttributeError, KeyError, OSError, TypeError, ValueError) as exc:
        return refuse(f"voice run provenance: {exc}")
    for name, j in (("1_synth.json", synth), ("2_1_floorplan.json", floor)):
        errs = sum(v for k, v in j.items() if k.endswith("errors__count")) if j else 0
        if errs:
            return refuse(f"{name} records {errs} flow error(s)")

    # ---- the physical limit, read before any placement file ----
    # Standard cells that occupy more area than the core cannot be placed legally
    # whatever the placer does: a utilisation above 100 % is not a density, it is
    # an impossibility. This is the one outcome that needs no placement run, and
    # it withholds every placement number.
    try:
        synth_count, synth_area = _cells(synth, "synth")
    except ValueError as exc:
        return refuse(str(exc))
    # A recorded floorplan must be of the quarter slot before EITHER verdict cites it.
    if floorplanned:
        why = _floorplan_problem(floor, fp_log, tap_log)
        if why:
            return refuse(why)
    if synth_area > CORE_AREA:
        util = floor.get("floorplan__design__instance__utilization") if floor else None
        res = dict(verdict="does_not_fit",
                   die_um=DIE, core_um=CORE, die_area_um2=round(DIE_AREA, 1), core_area_um2=round(CORE_AREA, 1),
                   synth_stdcell_count=synth_count, synth_stdcell_area_um2=synth_area,
                   synth_core_utilization=round(synth_area / CORE_AREA, 6),
                   floorplan_utilization=util,
                   core_shortfall_um2=round(synth_area - CORE_AREA, 1))
        print(json.dumps(res, indent=1), file=out)
        print(f"voice_only_fit: DOES NOT FIT -- {synth_count:,} synthesised standard cells of "
              f"{synth_area:,.0f} um2 exceed the {CORE_AREA:,.0f} um2 quarter-slot core "
              f"({100 * synth_area / CORE_AREA:.1f} %); no legal placement exists and none was consulted"
              + (f"; the flow's own floorplan stage reports {100 * util:.1f} %" if util else "")
              + f"; the cells overrun the core by {synth_area - CORE_AREA:,.0f} um2", file=out)
        return 1

    # ---- placement evidence, for an arm whose cells fit at synthesis ----
    missing = [n for n, j in (("2_1_floorplan.json", floor), ("3_5_place_dp.json", place)) if j is None]
    missing += [os.path.basename(p) for p in (fp_log, dp_log, gp_log, tap_log) if not os.path.exists(p)]
    if missing:
        return refuse(f"{evidence_dir} lacks {', '.join(missing)}; nothing is concluded")
    try:
        if not goals & {"place", "finish"}:
            raise ValueError("the arm's command did not run detailed placement")
        for name in ("2_1_floorplan.json", "3_5_place_dp.json", "2_1_floorplan.log",
                     "3_5_place_dp.log", "3_3_place_gp.log", "2_3_floorplan_tapcell.log"):
            if measured["files_sha256"].get(name) != sha256(run_dir / name):
                raise ValueError(f"{name} is not the file in this arm's receipt")
    except (AttributeError, KeyError, OSError, TypeError, ValueError) as exc:
        return refuse(f"voice run provenance: {exc}")
    errs = sum(v for k, v in place.items() if k.endswith("errors__count"))
    if errs:
        return refuse(f"3_5_place_dp.json records {errs} flow error(s)")
    why = _error_lines(fp_log, dp_log, gp_log, tap_log)
    if why:
        return refuse(why)
    dp_text = open(dp_log, errors="replace").read()
    clean = _check_placement_clean(dp_text)
    if not PLACED_OK.search(dp_text) or clean is None:
        return refuse("the detailed-placement log does not record a completed placement and its "
                      "check_placement counts")
    if any(clean.values()):
        return refuse(f"check_placement's final counts are not all zero: {clean}")
    why = _floorplan_problem(floor, fp_log, tap_log)
    if why:
        return refuse(why)
    if place.get("detailedplace__design__violations") != 0:
        return refuse(f"detailed placement reports {place.get('detailedplace__design__violations')} "
                      f"violation(s): not a legal placement")
    for key in ("detailedplace__design__instance__count__stdcell",
                "detailedplace__design__instance__area__stdcell",
                "detailedplace__design__instance__utilization"):
        if key not in place:
            return refuse(f"3_5_place_dp.json lacks {key}")
    count = int(place["detailedplace__design__instance__count__stdcell"])
    area = float(place["detailedplace__design__instance__area__stdcell"])
    util = area / CORE_AREA
    reported = float(place["detailedplace__design__instance__utilization"])
    if not (count > 0 and math.isfinite(area) and 0 < area <= CORE_AREA):
        return refuse(f"a placed area of {area} um2 ({count} cells) is not possible in a "
                      f"{CORE_AREA:,.0f} um2 core")
    # The JSON carries six significant digits; the log's closing line whole um2 and percent.
    design = re.findall(r"^Design area (\d+) um\^2 (\d+)% utilization", dp_text, re.M)
    if not (abs(util - reported) <= 1e-5 and design
            and abs(int(design[-1][0]) - area) <= 6 and abs(int(design[-1][1]) - 100 * util) <= 0.5):
        return refuse(f"the placed area {area} um2 ({100 * util:.2f} %) disagrees with the stage's "
                      f"reported utilisation {reported} or its log's design area {design[-1:]}")
    # The density OpenROAD was ASKED for (GPL-0023) and the one it ended on after the
    # routability loop inflated it (the last GPL-0052). Neither is the utilisation.
    gp_text = open(gp_log, errors="replace").read()
    asked = re.search(r"GPL-0023\]\s*Placement target density:\s*([01]\.[0-9]+)", gp_text)
    final = re.findall(r"GPL-0052\]\s*Placement target density:\s*([01]\.[0-9]+)", gp_text)
    taps = re.search(r"TAP-0005\]\s*Inserted (\d+) tapcells", open(tap_log, errors="replace").read())
    ends = re.search(r"TAP-0004\]\s*Inserted (\d+) endcaps", open(tap_log, errors="replace").read())
    if not asked or not final or not taps or not ends:
        return refuse("the global-placement or tapcell log does not record the target density, the "
                      "final density, the tapcells and the endcaps")
    res = dict(verdict="fits_at_placement",
               die_um=DIE, core_um=CORE, die_area_um2=round(DIE_AREA, 1), core_area_um2=round(CORE_AREA, 1),
               synth_stdcell_count=synth_count, synth_stdcell_area_um2=synth_area,
               floorplan_stdcell_count=int(floor["floorplan__design__instance__count__stdcell"]),
               floorplan_stdcell_area_um2=float(floor["floorplan__design__instance__area__stdcell"]),
               floorplan_utilization=float(floor["floorplan__design__instance__utilization"]),
               place_stdcell_count=count, place_stdcell_area_um2=area,
               achieved_core_utilization=round(util, 6),
               openroad_place_utilization=float(place["detailedplace__design__instance__utilization"]),
               remaining_core_area_um2=round(CORE_AREA - area, 1),
               placement_density_asked=float(asked.group(1)),
               placement_density_final=float(final[-1]),
               tapcells=int(taps.group(1)), endcaps=int(ends.group(1)),
               detailedplace_violations=int(place["detailedplace__design__violations"]),
               check_placement_final_counts=clean,
               setup_wns_ns=float(place.get("detailedplace__timing__setup__ws", float("nan"))))
    print(json.dumps(res, indent=1), file=out)
    print(f"voice_only_fit: FITS AT PLACEMENT -- {count:,} cells of {area:,.0f} um2 in the "
          f"{CORE_AREA:,.0f} um2 core = {100 * util:.2f} % achieved utilisation, "
          f"{CORE_AREA - area:,.0f} um2 of core left; density asked {asked.group(1)}, ended "
          f"{final[-1]}; {taps.group(1)} tapcells, {ends.group(1)} endcaps; "
          f"{place['detailedplace__design__violations']} detailed-placement violations",
          file=out)
    return 0


# OpenROAD's 3_5_place_dp: `detailed_placement` prints its "Placement Analysis", the
# improvers run, and `check_placement` closes with one count per violation class. A
# placement that aborted has none of that; a log with an [ERROR line is refused above.
PLACED_OK = re.compile(r"^Placement Analysis\s*$", re.M)
ERROR_LINE = re.compile(r"^\s*\[ERROR\b|\[CRITICAL\b|^\s*ERROR:", re.M)
CHECK_ZERO = (r"Found (\d+) cells in wrong regions", r"Found (\d+) row alignment problems",
              r"Found (\d+) site alignment problems", r"Found (\d+) overlaps between adjacent cells",
              r"Found (\d+) edge spacing violations", r"and (\d+) padding violations")


def _check_placement_clean(text: str):
    """The LAST count check_placement printed for each class; None if a class is absent."""
    out = {}
    for pat in CHECK_ZERO:
        hits = re.findall(pat, text)
        if not hits:
            return None
        out[pat.split(" ", 2)[2]] = int(hits[-1])
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("control"); c.add_argument("archived"); c.add_argument("replay")
    h = sub.add_parser("hierarchy")
    g = h.add_mutually_exclusive_group(required=True)
    g.add_argument("--drums", action="store_true", help="the negative control: drums must be present")
    g.add_argument("--no-drums", action="store_true")
    h.add_argument("--rtlil"); h.add_argument("--top"); h.add_argument("sources", nargs="*")
    h.add_argument("--chparam", help="e.g. WITH_DRUMS=0")
    h.add_argument("-D", "--define", dest="defines", action="append", default=[])
    h.add_argument("--yosys", default="yosys")
    r = sub.add_parser("report"); r.add_argument("evidence_dir")
    a = ap.parse_args(argv)
    if a.cmd == "control":
        return control(a.archived, a.replay)
    if a.cmd == "hierarchy":
        return hierarchy(drums=a.drums, yosys=a.yosys, rtlil=a.rtlil, top=a.top, sources=a.sources,
                         chparam=a.chparam, defines=a.defines)
    return report(a.evidence_dir)


if __name__ == "__main__":
    sys.exit(main())
