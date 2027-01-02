#!/usr/bin/env python3
"""tools/uart_published_commands.py -- does `fpga/uart_host.py` still emit the
bytes every published release record says it emits?

WHAT RUNS. For each command a release record publishes -- `commands` in
fpga/release/baseline-2025.1.json (R0), `host.commands` in r1-2025.1.json and
r2-2025.1.json -- the argv is read OUT OF THE RECORD's own `command` string,
the shipped CLI is run on it (`uart_host.main(["--dry-run", ..., "--capture",
PREFIX])`, validator included) and three things are compared with what the
record holds: the sha256 of the emitted `.cmds`, its packet count and the
validator's `release domain` line. Three families of row come out of that:

  published  the 18 commands above, dry-run bytes against the record;
  device     the nine held notes among them, run LIVE (`--port sim`) on the
             scripted device through `hold_timing.measure`: the register
             writes the device EXECUTED, in order, against the writes of the
             dry-run capture just compared with the record. The dry run and
             the live run share the command list and nothing after it, so
             bytes that match a record say nothing about what is delivered;
  legacy     the held note with its mixer writes removed, through
             `held_note_audible.capture(legacy=True)` -- the hook the release
             evidence itself uses -- byte for byte against
             fpga/release/evidence/held-note/default-legacy/capture.cmds.

The records are only read. A change to the host that is meant to keep the
frozen bytes (#2411: one preset resolution per command) shows it here, on all
of them at once, before and after.

PRECONDITIONS, refused (exit 2) rather than reported: each record exists and
publishes exactly the number of byte-pinned commands in EXPECTED, HELD held
notes among them (so a record that lost its `cmds_sha256` keys cannot pass
with nothing compared), each `command` string starts with the prefix the
argv is cut from, and each `validator` is the release validator's success
line: a record with none would match a command that skipped the validator. A
refusal raised inside the CLI (a named preset whose reference audio no longer
matches its manifest) is refused here too. A command the CLI itself declines,
or whose parser exits -- with ANY status, `--help`'s 0 included -- is NOT: the
record says that command plays, so that row DIFFERS on `rc` and the command
and the reason are printed under it.

CONTROLS, and what each family is BLIND to (docs/verification-rules.md rule
4). Both add one LSB to the VOL register the host's `preset_regs` returns:

  vol-lsb       in every run. Each published command that sends a patch image
                disagrees with its record (17 of 18: `play --fixture m5a`
                sends none and must stay green) and so does the legacy
                capture. `device` is BLIND: the live run and the dry run moved
                together, and that family compares them with each other.
  live-vol-lsb  in the live runs only. All nine `device` rows disagree;
                `published` and `legacy` are BLIND, which is the point of the
                device family -- the records cannot see the live path.

A control is judged by rule 5's three conditions:

  1. the clean comparison is run first and every row of it matches;
  2. every injected row EXECUTED: exit 0, no crash, no reset, writes sent;
  3. exactly the rows the injection declares are red, each on the one field
     it moves (INTENDED) and no other -- one LSB on a datum changes no count.

Without 1 or 2 there is NO VERDICT, exit 2: a mutant that crashed, or a host
that was already wrong, says nothing about this tool. Without 3 the control is
NOT CAUGHT. `--inject NAME` exits 1 like any disagreement; `--expect-fail`
inverts it, exit 0 only when CAUGHT and 1 when NOT CAUGHT.

    python tools/uart_published_commands.py
    python tools/uart_published_commands.py --inject vol-lsb --expect-fail
    python tools/uart_published_commands.py --inject live-vol-lsb --expect-fail

Exit: 0 every row matches, 1 a row disagrees, 2 REFUSED (nothing compared) or
NO VERDICT (a control that could not be judged).
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _p in ("fpga/release", "fpga", "model", "tools"):
    if str(ROOT / _p) not in sys.path:
        sys.path.insert(0, str(ROOT / _p))

import exit_contract  # noqa: E402
import refusal  # noqa: E402

RELEASE = ROOT / "fpga/release"
PREFIX = ".venv/bin/python fpga/uart_host.py --port /dev/cu.usbserial-XXXX "
#: record -> (path to its command table, how many byte-pinned commands it publishes)
EXPECTED = {
    "baseline-2025.1.json": (("commands",), 6),
    "r1-2025.1.json": (("host", "commands"), 6),
    "r2-2025.1.json": (("host", "commands"), 6),
}
LEGACY_CAPTURE = RELEASE / "evidence/held-note/default-legacy/capture.cmds"
#: the held notes each record publishes: the commands the device family runs live
HELD = ("held-default", "held-m5a-saw", "held-m5a-pulse")
#: injection -> the families it must turn red; every other family must stay green
INJECTIONS = {"vol-lsb": ("published", "legacy"), "live-vol-lsb": ("device",)}
#: family -> the one field an injection may move there; red on any other is not a catch
INTENDED = {"published": "cmds_sha256", "device": "writes", "legacy": "bytes"}
#: how the release validator's success line starts (`uart_host.main`)
VALIDATOR_OK = "uart_host: release domain OK -- "


class Refused(refusal.Refused, RuntimeError):
    """A published record is absent or is not shaped as this comparison needs."""


def published() -> list:
    """(record, name, argv, entry) for every byte-pinned command, in record order."""
    rows = []
    for record, (path, count) in EXPECTED.items():
        try:
            table = json.loads((RELEASE / record).read_bytes())
        except OSError as exc:
            raise Refused(f"cannot read the published record {record}: {exc}") from exc
        for key in path:
            table = table[key]
        pinned = {n: e for n, e in table.items() if "cmds_sha256" in e}
        if len(pinned) != count:
            raise Refused(f"{record} publishes {len(pinned)} byte-pinned commands, "
                          f"not the {count} this comparison covers")
        if [n for n in pinned if n in HELD] != list(HELD):
            raise Refused(f"{record} does not publish the held notes {HELD}")
        for name, entry in pinned.items():
            if not entry["command"].startswith(PREFIX):
                raise Refused(f"{record} {name}: command does not start with {PREFIX!r}")
            if not str(entry.get("validator")).startswith(VALIDATOR_OK):
                raise Refused(f"{record} {name}: validator is {entry.get('validator')!r}, not the "
                              f"release validator's success line ({VALIDATOR_OK!r}...)")
            rows.append((record, name, entry["command"][len(PREFIX):].split(), entry))
    return rows


def _cli(run):
    """`run()`'s exit status, with a parser exit as a status that is never 0.
    argparse leaves `uart_host.main` as SystemExit, and `--help`'s carries 0:
    uncaught, it ended this tool as a success with nothing compared."""
    try:
        return run()
    except SystemExit as exc:
        return f"exit {exc.code}"


def emitted(argv: list, workdir: Path) -> dict:
    """What the shipped CLI emits for `argv` now, in the record's own terms."""
    import uart_host as uh
    prefix = str(workdir / "cap")
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = _cli(lambda: uh.main(["--dry-run", *argv, "--capture", prefix]))
    if rc != 0:
        return {"rc": rc, "stderr": err.getvalue().strip()}
    cmds = Path(prefix + ".cmds").read_bytes()
    rows = json.loads(Path(prefix + ".plan.json").read_bytes())["rows"]
    applied = sorted((r for r in rows if r["kind"] in ("write", "event")),
                     key=lambda r: r["apply_frame"])
    return {"rc": 0, "cmds_sha256": hashlib.sha256(cmds).hexdigest(),
            "packets": len(cmds.splitlines()),
            "validator": next((line for line in out.getvalue().splitlines()
                               if line.startswith(VALIDATOR_OK)), None),
            "writes": [[r["expect"][k] for k in ("flag", "sec", "addr", "data")]
                       for r in applied]}


def executed(argv: list) -> dict:
    """The register writes the scripted device EXECUTED for the live command,
    in execution order (`hold_timing.measure`: the shipped CLI on `--port sim`)."""
    import hold_timing as ht
    m = ht.measure(argv)
    sim = m["_harness"].sim
    return {"rc": m["rc"], "crash": m["crash"], "stderr": m["stderr_tail"],
            "resets": sim.resets, "device_errors": m["device_errors"],
            "writes": [list(w[1:5]) for w in sim.writes]}


def sends_image(argv: list) -> bool:
    """`load`, `run` and the bare command send the patch image; `play` does not."""
    return "play" not in argv


@contextlib.contextmanager
def injected(armed: bool):
    """One LSB on the VOL register `uart_host.preset_regs` returns, while armed."""
    import uart_host as uh
    if not armed:
        yield
        return
    saved = uh.preset_regs

    def one_lsb_up(preset=None):
        regs = dict(saved(preset))
        regs["vol"] += 1
        return regs

    uh.preset_regs = one_lsb_up
    try:
        yield
    finally:
        uh.preset_regs = saved


def _digest(writes: list) -> str:
    return hashlib.sha256(json.dumps(writes).encode()).hexdigest()


def compare(inject: str | None = None) -> list:
    """One dict per row: its family, what it is held against, what ran, whether
    it `executed`, and the fields that differ (empty: the row matches; `["rc"]`:
    it did not execute, so there was nothing to compare)."""
    dry, live = inject == "vol-lsb", inject in ("vol-lsb", "live-vol-lsb")
    results = []
    with tempfile.TemporaryDirectory() as tmp:
        for index, (record, name, argv, entry) in enumerate(published()):
            work = Path(tmp) / str(index)
            work.mkdir()
            with injected(dry):
                got = emitted(argv, work)
            differs = [k for k in ("cmds_sha256", "packets", "validator")
                       if got.get(k) != entry.get(k)] if got["rc"] == 0 else ["rc"]
            results.append({"family": "published", "record": record, "name": name, "argv": argv,
                            "image": sends_image(argv), "differs": differs,
                            "executed": got["rc"] == 0, "published": entry, "emitted": got})
            if name not in HELD:
                continue
            with injected(live):
                ran = executed(argv)
            planned = got.get("writes")
            # `writes` too: `measure` reports a parser exit as its code, and
            # `--help`'s is 0 with nothing sent
            done = bool(ran["rc"] == 0 and not ran["crash"] and not ran["resets"]
                        and not ran["device_errors"] and ran["writes"] and planned)
            differs = (["rc"] if not done else
                       ["writes"] * (ran["writes"] != planned)
                       + ["packets"] * (len(ran["writes"]) != len(planned)))
            results.append({"family": "device", "record": record, "name": name, "argv": argv,
                            "image": True, "differs": differs, "executed": done,
                            "published": {"cmds_sha256": _digest(planned), "packets": len(planned)}
                            if planned is not None else {"cmds_sha256": "-", "packets": 0},
                            "emitted": {**ran, "cmds_sha256": _digest(ran["writes"]),
                                        "packets": len(ran["writes"])}})
        import held_note_audible as hna
        prefix = str(Path(tmp) / "legacy")
        with injected(dry):
            rc = _cli(lambda: hna.capture("default", hna.NOTES["default"], prefix, legacy=True))
        try:
            want = LEGACY_CAPTURE.read_bytes()
        except OSError as exc:
            raise Refused(f"cannot read the legacy capture {LEGACY_CAPTURE}: {exc}") from exc
        got = Path(prefix + ".cmds").read_bytes() if rc == 0 else None
        differs = (["rc"] if got is None else
                   ["bytes"] * (got != want)
                   + ["packets"] * (len(got.splitlines()) != len(want.splitlines())))
        results.append({"family": "legacy", "record": "evidence/held-note/default-legacy",
                        "name": "capture.cmds",
                        "argv": ["(held_note_audible.capture legacy=True)"], "image": True,
                        "differs": differs, "executed": got is not None,
                        "published": {"cmds_sha256": hashlib.sha256(want).hexdigest(),
                                      "packets": len(want.splitlines())},
                        "emitted": {"rc": rc, **({"cmds_sha256": hashlib.sha256(got).hexdigest(),
                                                  "packets": len(got.splitlines())} if got else {})}})
    return results


def render(results: list) -> str:
    lines = []
    for r in results:
        got = r["emitted"]
        want, have = (("dry-run", "executed") if r["family"] == "device" else
                      ("published", "emitted"))
        lines.append(f"{'MATCH' if not r['differs'] else 'DIFFERS':<8}{r['family']:<10}"
                     f"{r['record']:<34} {r['name']:<15} "
                     f"{want} {r['published']['cmds_sha256'][:12]} {r['published']['packets']:>4}  "
                     f"{have} {got.get('cmds_sha256', 'rc=' + str(got['rc']))[:12]} "
                     f"{got.get('packets', '-'):>4}"
                     + (f"  <- {', '.join(r['differs'])}" if r["differs"] else ""))
        if not r["executed"]:
            why = (got.get("crash") or (got.get("stderr") or "").strip()
                   or "no reason given on stderr")
            lines.append(f"        did not execute: {' '.join(r['argv'])} -- "
                         f"rc={got['rc']}, {why.splitlines()[-1]}")
    return "\n".join(lines)


def matrix(results: list, inject: str) -> tuple:
    """(lines, caught): per family, MOVED or BLIND under `inject`, against what
    the injection declares. Caught only if every row executed, every row it
    must redden is red on its family's INTENDED field and nothing else, and no
    other row is red. The clean comparison is the caller's to have passed."""
    lines, caught = [], True
    for family in ("published", "device", "legacy"):
        rows = [r for r in results if r["family"] == family]
        must = [r for r in rows if family in INJECTIONS[inject] and r["image"]]
        red = [r for r in rows if r["differs"]]
        ok = (bool(rows) and all(r["executed"] for r in rows)
              and [id(r) for r in red] == [id(r) for r in must]
              and all(r["differs"] == [INTENDED[family]] for r in must))
        caught = caught and ok
        lines.append(f"  {family:<10}{'MOVED' if red else 'BLIND':<6} {len(red)} of {len(rows)} rows "
                     f"red, {len(must)} declared{'' if ok else '  <- NOT AS DECLARED'}")
    return lines, caught


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--inject", choices=sorted(INJECTIONS), default=None)
    ap.add_argument("--expect-fail", action="store_true")
    ap.add_argument("--json", type=Path, default=None, help="also write the rows here")
    a = ap.parse_args(argv)
    if a.expect_fail and not a.inject:
        ap.error("--expect-fail is the control's verdict: it needs --inject")
    try:
        clean = compare() if a.inject else None
        already = [r for r in clean or () if r["differs"]]
        # not run on a host that is already wrong: its red would be that defect's
        results = clean if already else compare(a.inject)
    except refusal.Refused as exc:
        # the base, not this module's class: a refusal raised INSIDE the CLI --
        # a damaged reference leaves `uart_host.main` as
        # `selected_preset.Refused` -- is a comparison that could not run, and
        # naming only our own class would let it out as a traceback at exit 1
        print(f"uart_published_commands: REFUSED -- {exc}", file=sys.stderr)
        return exit_contract.REFUSED
    print(render(results))
    if a.json:
        a.json.write_text(json.dumps(results, indent=2) + "\n")
    if a.inject:
        dead = [r for r in results if not r["executed"]]
        if already or dead:
            print(f"uart_published_commands: control {a.inject} -- NO VERDICT: " + (
                f"the clean comparison (the rows above) already disagrees on {len(already)} "
                f"of {len(results)} rows, so the injection was not run" if already else
                f"{len(dead)} of {len(results)} injected rows did not execute"))
            return exit_contract.REFUSED
        lines, caught = matrix(results, a.inject)
        print(f"uart_published_commands: control {a.inject} -- "
              f"{'CAUGHT' if caught else 'NOT CAUGHT'}")
        print("\n".join(lines))
        if a.expect_fail:
            return exit_contract.PASS if caught else exit_contract.FAIL

    def count(family):
        rows = [r for r in results if r["family"] == family]
        return sum(not r["differs"] for r in rows), len(rows)

    print("uart_published_commands: {} of {} published commands reproduce (sha256, packets, "
          "validator line); {} of {} held notes execute their dry-run writes on the scripted "
          "device; {} of {} legacy capture reproduces".format(
              *count("published"), *count("device"), *count("legacy")))
    return exit_contract.FAIL if any(r["differs"] for r in results) else exit_contract.PASS


if __name__ == "__main__":
    raise SystemExit(main())
