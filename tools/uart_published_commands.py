#!/usr/bin/env python3
"""tools/uart_published_commands.py -- does `fpga/uart_host.py` still emit the
bytes every published release record says it emits?

WHAT RUNS. For each command a release record publishes -- `commands` in
fpga/release/baseline-2025.1.json (R0), `host.commands` in r1-2025.1.json and
r2-2025.1.json -- the argv is read OUT OF THE RECORD's own `command` string,
the shipped CLI is run on it (`uart_host.main(["--dry-run", ..., "--capture",
PREFIX])`, validator included) and three things are compared with what the
record holds: the sha256 of the emitted `.cmds`, its packet count and the
validator's `release domain` line. Then the legacy held note -- the CLI with
its mixer writes removed, through `held_note_audible.capture(legacy=True)`,
the hook the release evidence itself uses -- is compared byte for byte with
fpga/release/evidence/held-note/default-legacy/capture.cmds.

The records are only read. A change to the host that is meant to keep the
frozen bytes (#2411: one preset resolution per command) shows it here, on all
of them at once, before and after.

PRECONDITIONS, refused (exit 2) rather than reported: each record exists and
publishes exactly the number of byte-pinned commands in EXPECTED -- so a
record that lost its `cmds_sha256` keys cannot pass with nothing compared --
and each `command` string starts with the prefix the argv is cut from.

CONTROL. `--inject vol-lsb` adds one LSB to the VOL register the host's
`preset_regs` returns: every command that sends a patch image must then
disagree with its record, and the run exits 1. `--expect-fail` inverts that:
exit 0 only if every image-sending row went red and the rows that send no
image (`play --fixture m5a`) stayed green -- a control that turned nothing
red, or everything, is a FAIL. The legacy row is not part of the control.

    python tools/uart_published_commands.py
    python tools/uart_published_commands.py --inject vol-lsb --expect-fail

Exit: 0 every row matches, 1 a row disagrees, 2 REFUSED -- nothing compared.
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
INJECTIONS = ("vol-lsb",)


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
        for name, entry in pinned.items():
            if not entry["command"].startswith(PREFIX):
                raise Refused(f"{record} {name}: command does not start with {PREFIX!r}")
            rows.append((record, name, entry["command"][len(PREFIX):].split(), entry))
    return rows


def emitted(argv: list, workdir: Path) -> dict:
    """What the shipped CLI emits for `argv` now, in the record's own terms."""
    import uart_host as uh
    prefix = str(workdir / "cap")
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = uh.main(["--dry-run", *argv, "--capture", prefix])
    if rc != 0:
        return {"rc": rc, "stderr": err.getvalue().strip()}
    cmds = Path(prefix + ".cmds").read_bytes()
    return {"rc": 0, "cmds_sha256": hashlib.sha256(cmds).hexdigest(),
            "packets": len(cmds.splitlines()),
            "validator": next((line for line in out.getvalue().splitlines()
                               if "release domain" in line), None)}


def sends_image(argv: list) -> bool:
    """`load`, `run` and the bare command send the patch image; `play` does not."""
    return "play" not in argv


@contextlib.contextmanager
def injected(name: str | None):
    import uart_host as uh
    if name is None:
        yield
        return
    assert name == "vol-lsb", name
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


def compare(inject: str | None = None) -> list:
    """One dict per row: what the record holds, what the CLI emitted, the verdict."""
    results = []
    with tempfile.TemporaryDirectory() as tmp:
        with injected(inject):
            for index, (record, name, argv, entry) in enumerate(published()):
                work = Path(tmp) / str(index)
                work.mkdir()
                got = emitted(argv, work)
                differs = [k for k in ("cmds_sha256", "packets", "validator")
                           if got.get(k) != entry.get(k)] if got["rc"] == 0 else ["rc"]
                results.append({"record": record, "name": name, "argv": argv,
                                "image": sends_image(argv), "differs": differs,
                                "published": entry, "emitted": got})
        import held_note_audible as hna
        prefix = str(Path(tmp) / "legacy")
        rc = hna.capture("default", hna.NOTES["default"], prefix, legacy=True)
        try:
            want = LEGACY_CAPTURE.read_bytes()
        except OSError as exc:
            raise Refused(f"cannot read the legacy capture {LEGACY_CAPTURE}: {exc}") from exc
        got = Path(prefix + ".cmds").read_bytes() if rc == 0 else None
        results.append({"record": "evidence/held-note/default-legacy", "name": "capture.cmds",
                        "argv": ["(held_note_audible.capture legacy=True)"], "image": None,
                        "differs": [] if got == want else ["rc" if rc else "bytes"],
                        "published": {"cmds_sha256": hashlib.sha256(want).hexdigest(),
                                      "packets": len(want.splitlines())},
                        "emitted": {"rc": rc, **({"cmds_sha256": hashlib.sha256(got).hexdigest(),
                                                  "packets": len(got.splitlines())} if got else {})}})
    return results


def render(results: list) -> str:
    lines = []
    for r in results:
        got = r["emitted"]
        lines.append(f"{'MATCH' if not r['differs'] else 'DIFFERS':<8}"
                     f"{r['record']:<34} {r['name']:<15} "
                     f"published {r['published']['cmds_sha256'][:12]} {r['published']['packets']:>4}  "
                     f"emitted {got.get('cmds_sha256', 'rc=' + str(got['rc']))[:12]} "
                     f"{got.get('packets', '-'):>4}"
                     + (f"  <- {', '.join(r['differs'])}" if r["differs"] else ""))
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--inject", choices=INJECTIONS, default=None)
    ap.add_argument("--expect-fail", action="store_true")
    ap.add_argument("--json", type=Path, default=None, help="also write the rows here")
    a = ap.parse_args(argv)
    if a.expect_fail and not a.inject:
        ap.error("--expect-fail is the control's verdict: it needs --inject")
    try:
        results = compare(a.inject)
    except Refused as exc:
        print(f"uart_published_commands: REFUSED -- {exc}", file=sys.stderr)
        return exit_contract.REFUSED
    print(render(results))
    if a.json:
        a.json.write_text(json.dumps(results, indent=2) + "\n")
    rows = [r for r in results if r["image"] is not None]
    legacy = [r for r in results if r["image"] is None]
    red = [r for r in rows if r["differs"]]
    if a.expect_fail:
        missed = [r for r in rows if r["image"] and not r["differs"]]
        spilled = [r for r in rows if not r["image"] and r["differs"]]
        caught = not missed and not spilled and any(r["image"] for r in rows)
        print(f"uart_published_commands: control {a.inject} -- {len(red)} of {len(rows)} rows red; "
              f"{len(missed)} image-sending rows missed it, {len(spilled)} rows without an image "
              f"went red -- {'CAUGHT' if caught else 'NOT CAUGHT'}")
        return exit_contract.PASS if caught else exit_contract.FAIL
    bad = red + [r for r in legacy if r["differs"]]
    print(f"uart_published_commands: {len(rows) - len(red)} of {len(rows)} published commands "
          f"reproduce (sha256, packets, validator line); legacy capture "
          f"{'reproduces' if not legacy[0]['differs'] else 'DIFFERS'}")
    return exit_contract.FAIL if bad else exit_contract.PASS


if __name__ == "__main__":
    raise SystemExit(main())
