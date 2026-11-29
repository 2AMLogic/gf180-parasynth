#!/usr/bin/env python3
"""Extract per-instance DSP48E1 evidence for the 13 DPREG-4 cells.

Runs on the remote Vivado box (repo-remote-wt-arty-bringup) against the
PUBLISHED routed checkpoint, strictly READ-ONLY: open_checkpoint is used to
query the netlist; no write_checkpoint, no report writes outside this
session's own directory (/home/ubuntu/dsp-review).

REFUSED is a first-class outcome:
  * the DCP SHA-256 is asserted ON THE BOX before Vivado opens it, and
    RECORDED there as routed_dcp.sha256 ("<sha256>  <path>", manifest-
    pinned) -- the digest binding fpga/publish_arty.dsp_disposition()
    requires; an extraction that names its checkpoint by path only cannot
    be bound to the routed.dcp a publication names;
  * the DCP is re-hashed after Vivado exits and must be unchanged;
  * the dump must record (DCP line) the path the digest record names;
  * the Vivado version is asserted inside the Tcl;
  * every one of the 13 instance names must be found exactly once;
  * the pulled artifacts are re-hashed locally against the box manifest.

Anything else reports REFUSED with the exact evidence and exits REFUSED
(tools/exit_contract.py: 2), which tools/run_all.py reports as NO-VERDICT.
1 is reserved for a measurement that disagreed, and this tool measures
nothing -- it extracts; a refusal here means no evidence exists (#1807).

Output: fpga/reports/arty/vivado-2025.1/dsp-dpreg-evidence/
  dsp_cells_dump.txt   per-cell properties, pins, drivers, OPMODE control cone
  vivado_extract.log   full Vivado batch log
  drc_dpreg_names.txt  DPREG-4 section of the BOX's drc.rpt (name cross-check)
  drc_rpt.sha256       box-side digest of the drc.rpt the targets came from
  routed_dcp.sha256    box-side digest + path of the checkpoint opened
  MANIFEST.sha256      sha256 of the above, computed on the box

The defaults below name the HISTORICAL (vivado-2025.1, attempt02) build and
are refused: every run must name its box, checkpoint, digest, drc.rpt and
evidence directory explicitly, so a stale default can never be extracted
and mistaken for the current image.
"""

import argparse
import pathlib
import re
import subprocess
import sys

_TOOLS = str(pathlib.Path(__file__).resolve().parent)
if _TOOLS not in sys.path:
    sys.path.append(_TOOLS)
import dsp_dpreg_analyse  # noqa: E402
import exit_contract  # noqa: E402


def refuse(message):
    """Report a precondition that was not met and exit REFUSED.

    Every refusal in this tool is a precondition: the box could not be
    reached, a step failed, the pulled bytes are not the box's, the evidence
    does not name the checkpoint. Nothing was measured, so the status is
    tools/exit_contract.py's REFUSED (2), which tools/run_all.py reports as
    NO-VERDICT. These sites used to leave with 1 -- nine through a print and
    `return 1`, eight through a SystemExit carrying the message, which prints
    it and exits 1 -- the status reserved for a measurement that disagreed,
    so run_all.py rendered every refusal as a RESULT (#1807)."""
    print(f"REFUSED: {message}", file=sys.stderr, flush=True)
    raise SystemExit(exit_contract.REFUSED)

BOX = "repo-remote-wt-arty-bringup"
DCP = "/home/ubuntu/parasynth-arty-attempt02/build/arty/routed.dcp"
DCP_SHA256 = "fdb3b45d7d7b108bf3246a5013f7ac6171f126956a4d0fcc2af1a20e499945fe"
DRC_RPT = "/home/ubuntu/parasynth-arty-attempt02/build/arty/drc.rpt"
REMOTE_DIR = "/home/ubuntu/dsp-review"
EVIDENCE = pathlib.Path(__file__).resolve().parents[1] / (
    "fpga/reports/arty/vivado-2025.1/dsp-dpreg-evidence")

# The DPREG-4 instances exactly as printed by the bound drc.rpt are the
# required targets; since the 96aa987 hardening the list is DERIVED from
# that report at run time (see cell_targets) -- a hardcoded list could dump
# the wrong build's cells. The historical 5533d2b-era list is kept here as
# the shape reference the derivation must reproduce:
#   u_synth/u_voice/osc2_path/p{0,1,2}/pair/dec/prod0__0   (flagged)
#   u_synth/u_voice/osc2_path/p{0,1,2}/pair/dec/prod0      (sibling)
#   u_synth/u_voice/osc2_path/p{0,1,2}/pair/dec/acc0       (sibling)
#   u_synth/u_voice/voice_rate_converter/p_1_out__{0..8}   (flagged)

# The un-flagged siblings of the same decimator product stage (prod0,
# acc0) are dumped as context: acc0's P is the C-port feedback of every
# prod0__0, so acc0's PREG is load-bearing for the no-combinational-loop
# argument. CELLS is derived at run time; this constant stays empty.

# Historical 5533d2b-era target list, kept for the derivation test:
HISTORICAL_CELLS = [
    "u_synth/u_voice/osc2_path/p0/pair/dec/prod0__0",
    "u_synth/u_voice/osc2_path/p1/pair/dec/prod0__0",
    "u_synth/u_voice/osc2_path/p2/pair/dec/prod0__0",
    "u_synth/u_voice/osc2_path/p0/pair/dec/prod0",
    "u_synth/u_voice/osc2_path/p1/pair/dec/prod0",
    "u_synth/u_voice/osc2_path/p2/pair/dec/prod0",
    "u_synth/u_voice/osc2_path/p0/pair/dec/acc0",
    "u_synth/u_voice/osc2_path/p1/pair/dec/acc0",
    "u_synth/u_voice/osc2_path/p2/pair/dec/acc0",
    "u_synth/u_voice/voice_rate_converter/p_1_out",
    "u_synth/u_voice/voice_rate_converter/p_1_out__0",
    "u_synth/u_voice/voice_rate_converter/p_1_out__1",
    "u_synth/u_voice/voice_rate_converter/p_1_out__2",
    "u_synth/u_voice/voice_rate_converter/p_1_out__3",
    "u_synth/u_voice/voice_rate_converter/p_1_out__4",
    "u_synth/u_voice/voice_rate_converter/p_1_out__5",
    "u_synth/u_voice/voice_rate_converter/p_1_out__6",
    "u_synth/u_voice/voice_rate_converter/p_1_out__7",
    "u_synth/u_voice/voice_rate_converter/p_1_out__8",
]

TCL_TEMPLATE = r"""
# dsp_dpreg_extract.tcl -- READ-ONLY interrogation of the published routed
# checkpoint. No write_checkpoint, no generated reports, nothing written
# outside the session's remote directory.

if {![string match "2025.1*" [version -short]]} {
    puts "REFUSED: expected Vivado 2025.1, got [version -short]"
    exit 42
}

set dcp "%DCP%"
set cells {
%CELLS%
}

open_checkpoint $dcp

set out [open "%REMOTE_DIR%/dsp_cells_dump.txt" w]
proc emit {s} { global out; puts $out $s }

emit "VIVADO [version -short]"
emit "DCP $dcp"

set all_dsp [get_cells -hier -quiet -filter {REF_NAME == DSP48E1}]
emit "TOTAL_DSP48E1 [llength $all_dsp]"
emit "==== DSP SIBLINGS (osc2_path / voice_rate_converter) ===="
foreach d $all_dsp {
    set dn [get_property NAME $d]
    if {[string match "*osc2_path*" $dn] || [string match "*voice_rate_converter*" $dn]} {
        emit "DSP $dn"
    }
}

array unset ::seen
proc trace_cone {pins label} {
    array unset ::seen
    set work {}
    foreach p $pins {
        foreach n [get_nets -quiet -of_objects $p] { lappend work $n }
    }
    set count 0
    while {[llength $work] && $count < 3000} {
        set n [lindex $work 0]
        set work [lrange $work 1 end]
        incr count
        set nn [get_property NAME $n]
        if {[info exists ::seen($nn)]} { continue }
        set ::seen($nn) 1
        emit "CONE $label NET $nn type=[get_property TYPE $n]"
        set drvs [get_pins -quiet -leaf -of_objects $n -filter {DIRECTION == OUT}]
        if {![llength $drvs]} { emit "  driver NONE (constant or tied net)" }
        foreach d $drvs {
            set dc [get_cells -quiet -of_objects $d]
            if {![llength $dc]} { emit "  driver [get_property NAME $d] (no cell)"; continue }
            set cell [lindex $dc 0]
            set cn [get_property NAME $cell]
            set rt [get_property REF_NAME $cell]
            if {[info exists ::seen(cell:$cn)]} {
                emit "  driver $cn REF=$rt (seen)"
                continue
            }
            set ::seen(cell:$cn) 1
            emit "  driver $cn REF=$rt"
            if {[string match "LUT*" $rt]} {
                if {[catch {set init [get_property INIT $cell]}] == 0} { emit "    INIT=$init" }
                if {[catch {set eqn [get_property EQN $cell]}] == 0} { emit "    EQN=$eqn" }
                foreach ip [get_pins -quiet -of_objects $cell -filter {DIRECTION == IN}] {
                    set ipn [get_property REF_PIN_NAME $ip]
                    foreach in [get_nets -quiet -of_objects $ip] {
                        emit "    in $ipn net [get_property NAME $in]"
                        lappend work $in
                    }
                }
            } elseif {[string match "FD*" $rt] || [string match "LD*" $rt]} {
                if {[catch {set init [get_property INIT $cell]}] == 0} { emit "    FF_INIT=$init" }
                foreach ip [get_pins -quiet -of_objects $cell -filter {REF_PIN_NAME == D}] {
                    foreach in [get_nets -quiet -of_objects $ip] {
                        emit "    FF $cn D net [get_property NAME $in]"
                    }
                }
            } elseif {[string match "BUFG*" $rt] || [string match "IBUF*" $rt] \
                      || [string match "PLLE2*" $rt] || [string match "MMCME2*" $rt] \
                      || [string match "BUFH*" $rt] || [string match "BUFR*" $rt]} {
                emit "    (clock tree source, stop)"
            } else {
                foreach ip [get_pins -quiet -of_objects $cell -filter {DIRECTION == IN}] {
                    set ipn [get_property REF_PIN_NAME $ip]
                    foreach in [get_nets -quiet -of_objects $ip] {
                        emit "    in $ipn net [get_property NAME $in]"
                        lappend work $in
                    }
                }
            }
        }
    }
    if {[llength $work]} { emit "CONE $label TRUNCATED at 3000 nets" }
    emit "CONE $label END nets=$count"
}

set missing 0
foreach c $cells {
    set objs [get_cells -quiet $c]
    if {[llength $objs] != 1} {
        emit "MISSING $c count=[llength $objs]"
        incr missing
        continue
    }
    set cell [lindex $objs 0]
    emit "=================================================="
    emit "==== CELL $c ===="
    emit "---- properties ----"
    foreach p [lsort [list_property $cell]] {
        if {[catch {set v [get_property $p $cell]} err]} { set v "ERR:$err" }
        emit "$p = $v"
    }
    emit "---- pins ----"
    foreach pin [get_pins -quiet -of_objects $cell] {
        set pn [get_property REF_PIN_NAME $pin]
        set dir [get_property DIRECTION $pin]
        set netname "-"
        set drv "-"
        set nets [get_nets -quiet -of_objects $pin]
        if {[llength $nets]} {
            set n [lindex $nets 0]
            set netname [get_property NAME $n]
            set drvs [get_pins -quiet -leaf -of_objects $n -filter {DIRECTION == OUT}]
            if {[llength $drvs]} {
                set d [lindex $drvs 0]
                set dc [get_cells -quiet -of_objects $d]
                set dref "-"
                if {[llength $dc]} { set dref [get_property REF_NAME [lindex $dc 0]] }
                set drv "[get_property NAME $d] ($dref)"
            } else {
                set drv "NO-DRIVER (nettype=[get_property TYPE $n])"
            }
        }
        emit "PIN $pn dir=$dir net=$netname driver=$drv"
    }
    emit "---- P/PCOUT fanout ----"
    # Vivado -filter =~ is glob, not regex, and indexed bus pins defeat ==
    # matching; select by string match on the enumerated pin names instead.
    foreach p [get_pins -quiet -of_objects $cell] {
        set pn [get_property REF_PIN_NAME $p]
        if {![string match "P\\\[*" $pn] && ![string match "PCOUT\\\[*" $pn]} { continue }
        foreach n [get_nets -quiet -of_objects $p] {
            set loads [get_pins -quiet -leaf -of_objects $n -filter {DIRECTION == IN}]
            emit "FANOUT $pn net [get_property NAME $n] loads=[llength $loads]"
            foreach l [lrange $loads 0 7] {
                set lc [get_cells -quiet -of_objects $l]
                set lref "-"
                if {[llength $lc]} { set lref [get_property REF_NAME [lindex $lc 0]] }
                emit "  load [get_property NAME $l] ($lref)"
            }
        }
    }
    emit "---- control cones (OPMODE/ALUMODE/CARRYINSEL/CARRYIN/CE/RST) ----"
    set cone_pins {}
    foreach p [get_pins -quiet -of_objects $cell] {
        set pn [get_property REF_PIN_NAME $p]
        if {[string match "OPMODE\\\[*" $pn] || [string match "ALUMODE\\\[*" $pn] \
             || [string match "CARRYINSEL\\\[*" $pn] \
             || [lsearch -exact {CARRYIN CEA1 CEA2 CEB1 CEB2 CEC CED CEM CEP CECARRYIN CECTRL CEOPMODE RSTA RSTB RSTC RSTD RSTM RSTP RSTCARRYIN RSTCTRL RSTOPMODE} $pn] >= 0} {
            lappend cone_pins $p
        }
    }
    trace_cone $cone_pins $c
    emit "==== END CELL $c ===="
}
emit "MISSING_COUNT $missing"
close $out
if {$missing > 0} { puts "REFUSED: $missing of [llength $cells] cells not found"; exit 43 }
puts "EXTRACT_OK"
"""


def make_tcl(dcp, remote_dir, cells):
    return TCL_TEMPLATE.replace("%DCP%", dcp).replace(
        "%REMOTE_DIR%", remote_dir).replace(
        "%CELLS%", "\n".join("    " + c for c in cells))


def flagged_from_drc(drc_text):
    """DPREG-4 instance names from the DRC body, in report order, as the
    analyser's parse_drc_targets derives them: the same regex and the same
    refusals because it IS that parser, not a copy of it. A refusal keeps
    this tool's contract and exits REFUSED."""
    try:
        return dsp_dpreg_analyse.parse_drc_targets(drc_text)
    except dsp_dpreg_analyse.Refused as exc:
        refuse(str(exc))


def cell_targets(flagged):
    """Flagged instances plus the dumped siblings, refusing unknown shapes.

    A drc.rpt that flags instances outside the two known families means
    the netlist mapping changed in a way this tool cannot assume: STOP,
    never guess."""
    cells = list(flagged)
    for name in flagged:
        if name.endswith("/prod0__0"):
            base = name[:-len("prod0__0")]
            cells += [base + "prod0", base + "acc0"]
        elif re.search(r"/p_1_out(__\d+)?$", name):
            pass
        else:
            refuse("drc.rpt flags an instance shape this derivation "
                   "does not know: " + name)
    return cells


# every file the box manifest pins; publish_arty.DSP_MANIFEST_PINNED must be
# a subset (regression-tested)
MANIFEST_FILES = ("dsp_cells_dump.txt", "vivado_extract.log",
                  "drc_dpreg_names.txt", "drc_rpt.sha256", "routed_dcp.sha256")


def stage_script(dcp, dcp_sha256, drc_rpt, remote_dir):
    """Box-side preconditions: assert the checkpoint digest BEFORE Vivado
    opens it and record it (with the path) as routed_dcp.sha256. Nothing is
    recorded when the assertion fails (exit 42)."""
    return (
        "set -euo pipefail\n"
        f"actual=$(sha256sum '{dcp}' | awk '{{print $1}}')\n"
        f'if [ "$actual" != "{dcp_sha256}" ]; then '
        'echo "REFUSED: DCP hash mismatch: $actual"; exit 42; fi\n'
        f"mkdir -p '{remote_dir}'\n"
        f"sha256sum '{dcp}' > '{remote_dir}/routed_dcp.sha256'\n"
        f"sha256sum '{drc_rpt}' | tee '{remote_dir}/drc_rpt.sha256'\n"
        f"grep -n 'DPREG-4' '{drc_rpt}' > '{remote_dir}/drc_dpreg_names.txt' || true\n"
        "echo PRECONDITIONS_OK\n"
    )


def recheck_script(dcp, dcp_sha256):
    """Box-side postcondition: the read-only run left the checkpoint
    byte-identical (exit 44 otherwise)."""
    return (
        "set -euo pipefail\n"
        f"after=$(sha256sum '{dcp}' | awk '{{print $1}}')\n"
        f'if [ "$after" != "{dcp_sha256}" ]; then '
        'echo "REFUSED: DCP changed during extraction: $after"; exit 44; fi\n'
        'echo "DCP_UNCHANGED $after"\n'
    )


def dump_cell_problems(dump, cells):
    """Require analysable properties and pins for every requested DSP cell."""
    want = set(cells)
    if not want:
        return ["the DRC yielded no target cells, so nothing could be verified"]
    try:
        parsed = dsp_dpreg_analyse.parse_cells(dump)
        missing = sorted(want - parsed.keys())
        if missing:
            return [f"{len(missing)} of {len(want)} cell sections absent, e.g. {missing[:3]}"]
        extra = sorted(parsed.keys() - want)
        if extra:
            return [f"unrequested cell sections {extra[:3]}"]
        for name, cell in parsed.items():
            dsp_dpreg_analyse.validate_required_cell(name, cell)
    except dsp_dpreg_analyse.Refused as e:
        return [str(e)]
    return []


def verify_dcp_binding(evidence, dcp, dcp_sha256):
    """The pulled evidence names, by digest, the checkpoint asserted, and
    the dump opened that same path. Returns the digest; REFUSED otherwise."""
    rec = evidence / "routed_dcp.sha256"
    if not rec.is_file():
        refuse("no routed_dcp.sha256 in the pulled evidence")
    words = rec.read_text().split()
    if len(words) != 2 or not re.fullmatch(r"[0-9a-f]{64}", words[0]):
        refuse(f"malformed routed_dcp.sha256: {words}")
    if words[0] != dcp_sha256:
        refuse(f"routed_dcp.sha256 digest {words[0]} != asserted {dcp_sha256}")
    if words[1] != dcp:
        refuse(f"routed_dcp.sha256 names {words[1]}, "
               f"not the checkpoint asserted ({dcp})")
    head = (evidence / "dsp_cells_dump.txt").read_text().splitlines()[:3]
    if f"DCP {dcp}" not in head:
        refuse(f"the dump opened {head[1:2]}, not {dcp}")
    return words[0]


def write_fetched_drc(dst, text):
    """Land the fetched box drc.rpt, refusing to replace a DIFFERENT local
    report (e.g. a committed, host-scrubbed publication's)."""
    if dst.exists() and dst.read_text() != text:
        refuse(f"{dst} exists with different content; "
               "extract into a fresh evidence directory")
    dst.write_text(text)


def sh(cmd, **kw):
    print("+", " ".join(str(c) for c in cmd), flush=True)
    return subprocess.run(cmd, text=True, **kw)


# --box local (#316): run ON the Vivado host itself, with no ssh to self. The
# same scripts, the same preconditions, the same stdout/stderr handling, exit
# status and post-run digest checks; only the transport differs:
#   remote   ssh BOX CMD           scp SRC BOX:DST / scp BOX:SRC DST
#   local    bash -c CMD           cp SRC DST
LOCAL = "local"


def on_box(box, command):
    """argv that runs `command` (a shell command line) on the box."""
    return ["bash", "-c", command] if box == LOCAL else ["ssh", box, command]


def to_box(box, src, dst):
    return ["cp", str(src), dst] if box == LOCAL else ["scp", str(src), f"{box}:{dst}"]


def from_box(box, src, dst):
    return ["cp", src, str(dst)] if box == LOCAL else ["scp", f"{box}:{src}", str(dst)]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    # no defaults: the constants above are the historical build's, and a
    # silent default once pointed a re-extraction at the wrong checkpoint
    ap.add_argument("--box", required=True,
                    help=f"remote Vivado host (historical: {BOX}), or `{LOCAL}` to run on "
                         "this machine without ssh (#316)")
    ap.add_argument("--dcp", required=True,
                    help=f"routed checkpoint on the box (historical: {DCP})")
    ap.add_argument("--dcp-sha256", required=True,
                    help="expected SHA-256 of the DCP, asserted on the box")
    ap.add_argument("--drc-rpt", required=True,
                    help=f"drc.rpt on the box (historical: {DRC_RPT})")
    ap.add_argument("--remote-dir", default=REMOTE_DIR,
                    help="session directory on the box")
    ap.add_argument("--evidence", type=pathlib.Path, required=True,
                    help=f"local evidence output directory (historical: {EVIDENCE})")
    a = ap.parse_args(argv)
    evidence = a.evidence
    evidence.mkdir(parents=True, exist_ok=True)

    # ---- phase 1: assert preconditions on the box ----
    stage = stage_script(a.dcp, a.dcp_sha256, a.drc_rpt, a.remote_dir)
    r = sh(on_box(a.box, "bash -s"), input=stage)
    if r.returncode != 0:
        refuse("box preconditions failed")

    # ---- phase 1.5: bind the targets to THIS build's drc.rpt ----
    # the DRC body is fetched and kept as evidence: the analyser re-parses
    # it and hash-binds it through the box manifest's drc_rpt.sha256 plus
    # the grep-identity check (report_drc embeds a timestamp, so the bytes
    # are bound box-side, the DPREG body both sides)
    r = sh(on_box(a.box, f"cat {a.drc_rpt}"),
           capture_output=True)
    if r.returncode != 0:
        refuse("could not fetch drc.rpt")
    write_fetched_drc(evidence.parent / "drc.rpt", r.stdout)
    # the bytes just fetched must be the bytes the box hashed in phase 1
    # (re-checked against drc_rpt.sha256 after the pull in phase 4)
    import hashlib
    fetched = hashlib.sha256(r.stdout.encode()).hexdigest()
    # derive the target cells from THIS report, refusing unknown shapes
    flagged = flagged_from_drc(r.stdout)
    cells = cell_targets(flagged)
    print(f"DPREG-4 flagged  : {len(flagged)}")
    print(f"cells to dump    : {len(cells)} (flagged + siblings)")

    tcl_local = evidence / "dsp_dpreg_extract.tcl"
    tcl_local.write_text(make_tcl(a.dcp, a.remote_dir, cells))
    r = sh(to_box(a.box, tcl_local, f"{a.remote_dir}/dsp_dpreg_extract.tcl"))
    if r.returncode != 0:
        refuse("could not stage Tcl")

    # ---- phase 2: run under the shared vivado lock ----
    run = (
        "set -euo pipefail\n"
        "source /tools/Xilinx/2025.1/Vivado/settings64.sh >/dev/null 2>&1\n"
        f"cd {a.remote_dir}\n"
        "rm -f dsp_cells_dump.txt vivado_extract.log vivado_extract.jou\n"
        "flock -w 7200 /home/ubuntu/vivado.lock "
        "vivado -mode batch -source dsp_dpreg_extract.tcl "
        "-log vivado_extract.log -journal vivado_extract.jou\n"
    )
    r = sh(on_box(a.box, "bash -s"), input=run)
    if r.returncode != 0:
        print(f"REFUSED: vivado batch failed rc={r.returncode}", file=sys.stderr, flush=True)
        sh(on_box(a.box, f"tail -40 {a.remote_dir}/vivado_extract.log || true"))
        raise SystemExit(exit_contract.REFUSED)
    # read-only means the checkpoint is byte-identical afterwards
    r = sh(on_box(a.box, "bash -s"), input=recheck_script(a.dcp, a.dcp_sha256))
    if r.returncode != 0:
        refuse("checkpoint digest changed or could not be re-checked")

    # ---- phase 3: manifest + pull back ----
    r = sh(on_box(a.box,
                  f"cd {a.remote_dir} && sha256sum {' '.join(MANIFEST_FILES)} "
                  "> MANIFEST.sha256 && cat MANIFEST.sha256 && "
                  "(grep -c '^ERROR' vivado_extract.log || true)"))
    if r.returncode != 0:
        refuse("manifest failed")

    for f in MANIFEST_FILES + ("MANIFEST.sha256",):
        r = sh(from_box(a.box, f"{a.remote_dir}/{f}", evidence / f))
        if r.returncode != 0:
            refuse(f"could not pull {f}")

    # ---- phase 4: verify locally against the box manifest ----
    manifest_lines = [ln for ln in (evidence / "MANIFEST.sha256").read_text().splitlines()
                      if ln.strip()]
    if not manifest_lines:
        print("REFUSED: box manifest MANIFEST.sha256 is empty; no pulled file was verified")
        return exit_contract.REFUSED
    members = []
    for line in manifest_lines:
        parts = line.split(None, 1)
        if len(parts) != 2:
            print(f"REFUSED: malformed MANIFEST.sha256 line: {line!r}")
            return exit_contract.REFUSED
        digest, name = parts
        members.append((digest, name.strip().removeprefix("*")))
    names = sorted(name for _, name in members)
    if names != sorted(MANIFEST_FILES):
        print(f"REFUSED: box manifest covers {names}, expected {list(MANIFEST_FILES)}")
        return exit_contract.REFUSED
    bad = []
    for h, name in members:
        local = evidence / name
        got = hashlib.sha256(local.read_bytes()).hexdigest()
        status = "OK" if got == h else "MISMATCH"
        print(f"{status} {name} {got}")
        if got != h:
            bad.append(name)
    if bad:
        refuse(f"local copies differ from box manifest: {bad}")
    # and the drc.rpt the targets were derived from is the box's bytes
    box_hash = next((l.split()[0]
                     for l in (evidence / "drc_rpt.sha256").read_text().splitlines()
                     if l.endswith("drc.rpt")), None)
    if box_hash != fetched:
        refuse(f"fetched drc.rpt {fetched} != box drc.rpt {box_hash}")

    # the evidence names, by digest, the checkpoint the dump opened
    bound = verify_dcp_binding(evidence, a.dcp, a.dcp_sha256)
    print(f"routed.dcp bound  : {bound} {a.dcp}")

    dump = (evidence / "dsp_cells_dump.txt").read_text()
    problems = dump_cell_problems(dump, cells)
    if problems:
        print("REFUSED: dsp_cells_dump.txt does not cover the cells derived from "
              "the DRC: " + "; ".join(problems))
        return exit_contract.REFUSED
    print(f"cells dumped      : {len(set(cells))}")
    print(f"missing instances : {dump.count('MISSING ')}")
    print(f"extraction OK, evidence in {evidence}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
