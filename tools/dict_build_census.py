#!/usr/bin/env python3
"""dict_build_census.py -- every single-key dict comprehension the tree builds
from data, and what has been decided about each (#2332; the probe #2243 ran
to close #2237, committed here so the count is reproducible).

    dict_build_census.py --list             every site, its disposition, its lines
    dict_build_census.py --check            REFUSE (exit 2) on a site nobody has
                                            disposed of, or a disposition whose
                                            site has moved or multiplied
    dict_build_census.py --write FILE       the listing, for the committed record

A dict built keyed by ONE record field -- `{r["id"]: r for r in rows}` -- keeps
the LAST of a repeated key and never the other, with no message. #2222 guards
its fourteen sites, #2237 the fourteen a wider pass found beside them; this
tool is that pass, so the residue cannot be rediscovered and forgotten again.

THE CENSUS. `ast.DictComp` nodes whose key is a subscript (`t["id"]`,
`m[1]`), an attribute (`p.name`) or a `.get(...)` call, in non-test `.py`
under tools/ fpga/ model/ pnr/ docs/ rtl-sketch/ spec/ audition/. That is
#2243's definition and nothing wider: a Name key (`{k: v for k, v in d.items()}`)
is a dict's own key or a loop variable the grammar already settles, a Tuple key
is a multi-key build, and the loop form `d[k] = v` and `.update({...})` merges
are not searched (#2237 scoped them out). `--wide` prints how many of each
OTHER key kind the tree holds, so the boundary is a number, not a claim.

WHAT A SITE IS. `(path, key source)` as `ast.unparse` spells it, with the
number of times it occurs. The count is part of the disposition: a second
`{t["id"]: ...}` in r0_capture.py does not inherit the first one's annotation
-- it is a count mismatch, and --check says so.

DISPOSITIONS, below, is the committed output: every census site on the tree
and what was decided about it. A build that REFUSES a repeated key in place
is no longer a comprehension and leaves the census; one guarded just ABOVE
the comprehension keeps it and is listed as `guarded`; what remains is
`annotated` (the entry says what the annotation rests on), `owned` by another
issue, or `unique` by #2237's triage. A site not in the table is
UNDISPOSED and --check fails; an entry with no site, or the wrong number of
them, is STALE and --check fails. tools/test_dict_build_census.py runs --check,
so `make verify` carries it.
"""
from __future__ import annotations

import ast
import pathlib
import sys

from exit_contract import REFUSED  # 2: the declared refusal status

ROOT = pathlib.Path(__file__).resolve().parents[1]
ROOTS = "tools fpga model pnr docs rtl-sketch spec audition".split()

#: (path, key source): (disposition, how many sites, why / by whom)
DISPOSITIONS = {
    # ---- disposed here (#2332): a guard ABOVE the comprehension refuses, so
    # it is reached only with distinct keys; the comprehension stays ---------
    ("tools/probes/noise_fixture_duration.py", "r['seconds']"):
        ("guarded", 1, "#2332 _confirmations refuses a duration base and cand share, above"),
    ("tools/estimator_refusal_census.py", "d.label"):
        ("guarded", 3, "#2332 to_json.by_label refuses a label two Defs share, above"),
    ("tools/estimator_refusal_census.py", "t.label"):
        ("guarded", 1, "#2332 to_json.by_label refuses a label two Defs share, above"),
    # ---- disposed here (#2332): annotated, the premise pinned --------------
    ("tools/r0_capture.py", "t['id']"):
        ("annotated", 3, "#2332 check_session refuses a repeated take id before any "
                         "result exists; analyse runs it unconditionally"),
    ("tools/probes/tom_distortion.py", "f.__name__[5:]"):
        ("annotated", 1, "#2332 a literal tuple of distinct defs; the strip is the "
                         "whole prop_ prefix (injectivity pinned)"),
    ("model/reference_movement.py", "k.split()[0]"):
        ("annotated", 1, "#2332 _INJECTED_TAGS is a literal pair with distinct first words"),
    ("tools/gate_calibrate.py", "GROUP_NAMES[g]"):
        ("annotated", 1, "#2332 GROUP_NAMES is a literal triple; range(3) names each once"),
    ("tools/refusal_candidate_trace.py", "str(k)[:40]"):
        ("annotated", 1, "#2332 _brief is lossy by design: a brief, not a record"),
    ("tools/refusal_candidate_trace.py", "w.split('.')[0]"):
        ("annotated", 1, "#2332 every value is []; the loop that follows fills the one "
                         "bucket per module, so the collapse drops nothing"),
    ("tools/refusal_candidate_traces_noexcept.py", "t['id']"):
        ("annotated", 1, "#2332 base.TRACES ids are unique by an import-time assert "
                         "(refusal_candidate_traces.py), so a duplicate cannot be imported"),
    ("tools/estimator_refusal_census.py", "m.info"):
        ("annotated", 1, "#2332 one ModInfo per indexed path, keyed by identity"),
    # ---- #2237 (PR #2243): annotated there, premise pinned in its test -----
    ("tools/cymbal_band_balance.py", "p['name']"):
        ("annotated", 2, "#2237: every value is the constant True"),
    ("tools/diagnose_m1a_harmonic_phase.py", "e['note']"):
        ("annotated", 3, "#2237: a function of the note alone / last-wins intended"),
    ("tools/child_failure_escape_census.py", "mod.stem"):
        ("annotated", 1, "#2237: a shared stem is removed again two lines later, with a notice"),
    ("tools/child_failure_escape_census.py", "unit.uid"):
        ("annotated", 2, "#2237: (stem, name); shared stems are never resolved"),
    ("tools/probes/permitted_differences.py", "c.cid"):
        ("annotated", 4, "#2237: CASES cids pinned unique"),
    ("tools/probes/noise_fixture_duration.py", "c.cid"):
        ("annotated", 2, "#2237: CASES cids pinned unique"),
    ("model/discrimination_run.py", "k[len(_MEAS):]"):
        ("annotated", 1, "#2237: fixed -- only '_meas.' keys admitted, strip injective"),
    # ---- #2237 triage: unique by construction, unchanged -------------------
    ("tools/capability_pack.py", "p.name"):
        ("unique", 1, "#2237 triage: a literal tuple"),
    ("tools/performance_suite.py", "p.name"):
        ("unique", 1, "#2237 triage: a literal tuple (phrases() pinned)"),
    ("tools/child_failure_escape_census.py", "k.arg"):
        ("unique", 2, "#2237 triage: k.arg"),
    ("tools/perceptual_gate.py", "q.name"):
        ("unique", 1, "#2237 triage: glob/iterdir"),
    ("tools/probes/cymbal_400_production_tail.py", "p.name"):
        ("unique", 1, "#2237 triage: glob/iterdir"),
    ("fpga/build_arty.py", "p.name"):
        ("unique", 1, "#2237 triage: glob/iterdir"),
    ("fpga/build_arty_pads.py", "p.name"):
        ("unique", 1, "#2237 triage: glob/iterdir"),
    ("fpga/build_arty_sd.py", "p.name"):
        ("unique", 1, "#2237 triage: glob/iterdir"),
    ("fpga/publish_selected.py", "p.name"):
        ("unique", 2, "#2237 triage: glob/iterdir"),
    ("fpga/publish_arty.py", "p.name"):
        ("unique", 1, "#2237 triage: iterdir() names each file once"),
    ("fpga/publish_arty.py", "c['name']"):
        ("owned", 1, "#2223 owns it"),
    ("tools/manifest.py", "m['name']"):
        ("owned", 1, "#2223 owns it"),
    ("tools/bd_pitch_predeclaration.py", "t.get('name')"):
        ("owned", 1, "#2223 owns it"),
    # ---- #2222 (PR #2238) owns, untouched ----------------------------------
    ("tools/bd_pitch_predeclaration.py", "c['id']"):
        ("owned", 1, "#2222 owns it"),
    ("tools/cymbal_vca_drive.py", "r[3]"):
        ("owned", 3, "#2222 owns it"),
    ("tools/external_claim.py", "c.get('id')"):
        ("owned", 2, "#2222 owns it"),
    ("tools/pekonen_coloration_probe.py", "r['note']"):
        ("owned", 2, "#2222 owns it"),
    ("tools/run_case.py", "c['case_id']"):
        ("owned", 2, "#2222 owns it"),
    ("tools/scorecard_delta.py", "p.stem"):
        ("owned", 1, "#2222 owns it"),
    ("tools/scorecard_delta.py", "r['case_id']"):
        ("owned", 1, "#2222 owns it"),
    ("tools/trial.py", "c['id']"):
        ("owned", 2, "#2222 owns it"),
    ("tools/trial.py", "json.loads(x)['id']"):
        ("owned", 2, "#2222 owns it"),
    ("tools/verify_attack_context_model.py", "r['condition']"):
        ("owned", 1, "#2222 owns it"),
    ("tools/compare_mono_attack_context.py", "r['condition']"):
        ("owned", 1, "#2222 owns it"),
    ("tools/probes/residual_dc.py", "r['condition']"):
        ("owned", 2, "#2222 owns it"),
    ("tools/probes/residual_dc.py", "row['voice']"):
        ("owned", 2, "#2222 owns it"),
    # ---- guarded before the comprehension (#2237), so it is reached only
    # with distinct keys; the comprehension stays ------------------------------
    ("tools/r1_release_trials.py", "c['id']"):
        ("guarded", 1, "#2237: _repeated_control_ids refuses above; reached only when distinct"),
}


def data_driven(key: ast.expr) -> bool:
    """#2243's filter: a subscript, an attribute, or a `.get(...)` call."""
    if isinstance(key, (ast.Subscript, ast.Attribute)):
        return True
    return isinstance(key, ast.Call) and isinstance(key.func, ast.Attribute) and key.func.attr == "get"


def key_kind(key: ast.expr) -> str:
    if isinstance(key, ast.Tuple):
        return "tuple"
    if isinstance(key, ast.Subscript):
        return "subscript"
    if isinstance(key, ast.Attribute):
        return "attribute"
    if isinstance(key, ast.Call):
        return "get" if isinstance(key.func, ast.Attribute) and key.func.attr == "get" else "call"
    return type(key).__name__.lower()


def is_test(path: pathlib.Path) -> bool:
    return path.name.startswith("test_") or "tests" in path.parts


def sources(root: pathlib.Path):
    for r in ROOTS:
        d = root / r
        if d.is_dir():
            for p in sorted(d.rglob("*.py")):
                if p.suffix == ".py" and not is_test(p):
                    yield p


def census(root: pathlib.Path = ROOT, wide: bool = False):
    """({(path, key source): [lines]}, {key kind: count}). The second counts
    every DictComp by the kind of its key, the census filter included, so the
    boundary is in the output."""
    sites: dict[tuple[str, str], list[int]] = {}
    kinds: dict[str, int] = {}
    for p in sources(root):
        try:
            tree = ast.parse(p.read_text(encoding="utf-8"), filename=str(p))
        except (SyntaxError, UnicodeDecodeError) as exc:
            print(f"REFUSED: {p} does not parse: {exc}", file=sys.stderr)
            raise SystemExit(REFUSED)
        rel = p.relative_to(root).as_posix()
        for node in ast.walk(tree):
            if not isinstance(node, ast.DictComp):
                continue
            kind = key_kind(node.key)
            kinds[kind] = kinds.get(kind, 0) + 1
            if data_driven(node.key) or (wide and kind != "tuple"):
                sites.setdefault((rel, ast.unparse(node.key)), []).append(node.lineno)
    return sites, kinds


def repeated(keys):
    """(key, count) for every key that occurs more than once, in order of first
    occurrence. Keys compare as dict keys do: 1, 1.0 and True are one key."""
    count, first = {}, {}
    for k in keys:
        count[k] = count.get(k, 0) + 1
        first.setdefault(k, len(first))
    return sorted(((k, n) for k, n in count.items() if n > 1), key=lambda kn: first[kn[0]])


def check(root: pathlib.Path = ROOT, dispositions=None) -> list[str]:
    """[] when every site has its disposition and every disposition its sites;
    one line per problem otherwise."""
    dispositions = DISPOSITIONS if dispositions is None else dispositions
    sites, _ = census(root)
    problems = []
    for (path, key), lines in sorted(sites.items()):
        entry = dispositions.get((path, key))
        if entry is None:
            problems.append(f"UNDISPOSED {path}:{lines[0]} {{{key}: ...}} x{len(lines)} -- guard it "
                            "(refuse a repeated key) or annotate it, then add it to DISPOSITIONS")
        elif entry[1] != len(lines):
            problems.append(f"COUNT {path}:{lines[0]} {{{key}: ...}} occurs {len(lines)}x; "
                            f"DISPOSITIONS says {entry[1]} ({entry[0]}) -- a new build does not "
                            "inherit the old one's disposition")
    for (path, key), entry in sorted(dispositions.items()):
        if (path, key) not in sites:
            problems.append(f"STALE {path} {{{key}: ...}} is in DISPOSITIONS as {entry[0]} but "
                            "the tree no longer builds it -- remove the entry")
    return problems


def listing(root: pathlib.Path = ROOT) -> str:
    sites, kinds = census(root)
    out = [f"# dict_build_census -- {len(sites)} sites in {len({p for p, _ in sites})} files "
           f"(#2243's filter: subscript / attribute / .get key, non-test .py under "
           f"{' '.join(r + '/' for r in ROOTS)})",
           "# path  key  xN  lines  disposition -- why",
           ""]
    for (path, key), lines in sorted(sites.items()):
        d = DISPOSITIONS.get((path, key))
        tag = f"{d[0]} -- {d[2]}" if d else "UNDISPOSED"
        n = f"x{len(lines)}" if len(lines) > 1 else "   "
        out.append(f"{path}  {{{key}: ...}}  {n}  {','.join(map(str, lines))}  {tag}")
    out += ["", "# every DictComp by the kind of its key (the census is subscript+attribute+get):"]
    out += [f"#   {k}: {n}" for k, n in sorted(kinds.items(), key=lambda kn: -kn[1])]
    return "\n".join(out) + "\n"


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    root = ROOT
    if "--root" in argv:
        root = pathlib.Path(argv[argv.index("--root") + 1])
    if "--check" in argv:
        problems = check(root)
        for p in problems:
            print(p)
        if problems:
            print(f"REFUSED: {len(problems)} dict-build disposition problem(s) (see above)")
            return REFUSED
        print(f"OK: every census site is disposed of ({len(DISPOSITIONS)} entries)")
        return 0
    if "--write" in argv:
        pathlib.Path(argv[argv.index("--write") + 1]).write_text(listing(root))
        return 0
    print(listing(root), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
