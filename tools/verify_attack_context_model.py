#!/usr/bin/env python3
"""Reproduce the frozen model-context measurements without rendering a voice."""
from __future__ import annotations

import argparse
import ast
import json
import math
import hashlib
import subprocess
from pathlib import Path

import numpy as np
from scipy.io import wavfile

import compare_mono_attack_context as producer
import refusal


# audio_measure.py is hash-pinned as analysis basis, but this verifier reaches
# only rms_envelope (via lead.am) and its finiteness helpers. Pinning the whole file
# made every unrelated estimator repair (#517's damped_sinusoid) read as a
# changed basis. The pin is narrowed to the code actually executed: the AST of
# these definitions, docstrings included, at the recorded commit versus now.
# Any edit to them still refuses. A NEW dependency of rms_envelope outside this
# set is the input that defeats the narrowing;
# test_rms_envelope_dependencies_are_pinned asserts the set stays closed.
AUDIO_MEASURE = "model/audio_measure.py"
AUDIO_MEASURE_BASIS = ("rms_envelope", "_as_float", "require_finite", "NonFiniteAudio", "InsufficientEvidence", "nonfinite_report", "SR_DEFAULT")
DEF_NODES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


def audio_measure_basis(source: str) -> dict:
    """AST dump of each definition in AUDIO_MEASURE_BASIS; absent -> None."""
    found = dict.fromkeys(AUDIO_MEASURE_BASIS)
    for node in ast.parse(source).body:
        if isinstance(node, DEF_NODES):
            names = [node.name]
        elif isinstance(node, ast.Assign):
            names = [t.id for t in node.targets if isinstance(t, ast.Name)]
        else:
            continue
        for name in names:
            if name in found:
                found[name] = ast.dump(node)
    return found


def unpinned_basis_dependencies(source: str) -> dict:
    """Pinned basis name -> module-level names it reaches outside AUDIO_MEASURE_BASIS.

    A definition outside the set is invisible to the pin, so editing it changes
    rms_envelope without refusing. An async def binds a name exactly as a def does.
    """
    tree = ast.parse(source)
    defs = {n.name: n for n in tree.body if isinstance(n, DEF_NODES)}
    module_names = set(defs) | {t.id for n in tree.body if isinstance(n, ast.Assign)
                                for t in n.targets if isinstance(t, ast.Name)}
    outside = {}
    for name in AUDIO_MEASURE_BASIS:
        if name in defs:
            used = {n.id for n in ast.walk(defs[name]) if isinstance(n, ast.Name)} & module_names
            unpinned = used - set(AUDIO_MEASURE_BASIS) - {name}
            if unpinned:
                outside[name] = unpinned
    return outside


class Refused(refusal.Refused, AssertionError):
    """The evidence cannot be checked in this state; distinct from a measured mismatch."""


ABSENT, MALFORMED = 1, 128


def object_status(commit: str, root: Path) -> tuple[int, str]:
    """`git cat-file -e -- <commit>`: its exit status and git's own stderr line.

    Three answers, not two (#2084). 0, the object is here. ABSENT, a full
    object name this clone does not hold. MALFORMED, a name git will not
    resolve. The `^{commit}` peel this replaces exited MALFORMED for the last
    two alike, so a malformed `source_commit` was reported as rebased away.
    `--` keeps a leading-dash name an object name: read as an option it is a
    usage error, a status with no diagnosis.
    """
    probe = subprocess.run(["git", "cat-file", "-e", "--", commit], cwd=root, capture_output=True)
    return probe.returncode, probe.stderr.decode(errors="replace").strip()


def require_reachable(commit: str, root: Path) -> None:
    """Refuse unless `commit` is an ancestor of HEAD (#215).

    A rebase (e.g. the conflict-only bot's `git rebase` + force-push) mints new
    commit objects, so a recorded SHA can vanish while the report content is
    unchanged. Bare existence is NOT enough: the clone that made the original
    commit still holds it as a dangling object, so the check passes there and
    fails in a fresh CI checkout. Reachable-from-HEAD is what a fresh checkout
    of this branch will have.

    Absent and malformed are refused apart (#2084), as git's own status tells
    them and the peel's did not. Commit-ness is no longer asserted at the
    existence probe: a tree or a blob is present, and is refused below as
    present but not an ancestor.
    """
    fix = "regenerate the report with tools/compare_mono_attack_context.py on the rebased branch"
    if not isinstance(commit, str) or not commit:
        raise Refused(f"source_commit is missing from the report; {fix}")
    status, reason = object_status(commit, root)
    if status == ABSENT:
        raise Refused(f"source_commit {commit} not reachable: no such commit in this checkout "
                      f"(rebased away, or a shallow clone); {fix}")
    said = reason or "git said nothing"
    if status == MALFORMED:
        raise Refused(f"source_commit {commit!r} is not a name git resolves to an object (git cat-file -e "
                      f"exited {status}: {said}); the record is malformed: check what wrote source_commit")
    if status != 0:
        raise Refused(f"source_commit {commit!r}: git cat-file -e exited {status}, which is neither 0 (object "
                      f"present), 1 (object absent) nor 128 (name unparseable): {said}. Cause not established")
    anc = subprocess.run(["git", "merge-base", "--is-ancestor", commit, "HEAD"], cwd=root, capture_output=True)
    if anc.returncode != 0:
        raise Refused(f"source_commit {commit} not reachable: it exists here but is not an ancestor of HEAD "
                      f"(dangling after a rebase/force-push); {fix}")


def verify(report_path: Path) -> dict:
    root = producer.ROOT
    ref = producer.context.ref
    lead = producer.lead
    report = json.loads(report_path.read_text())
    reference_path = root / "docs/scorecard/mono-attack-context/report.json"
    assert ref.sha256(reference_path) == report["reference_report_sha256"], "reference report changed"
    assert ref.sha256(lead.MANIFEST) == report["envelope_calibration_manifest_sha256"], "calibration changed"
    require_reachable(report.get("source_commit"), root)
    changed_sources = []
    # The stored audio remains evidence for its original engine commit.
    # Verify that historical identity without relabelling it as today's engine.
    analysis_sources = {"model/audio_measure.py", "tools/measure_mono_m5a_reference.py",
                        "tools/measure_mono_attack_context.py"}
    assert analysis_sources <= report["source_sha256"].keys(), "analysis source binding absent"
    for name, digest in report["source_sha256"].items():
        historical = subprocess.check_output(["git", "show", f"{report['source_commit']}:{name}"], cwd=root)
        assert hashlib.sha256(historical).hexdigest() == digest, f"historical source hash differs: {name}"
        if name == AUDIO_MEASURE:
            recorded = audio_measure_basis(historical.decode())
            assert None not in recorded.values(), f"analysis basis definition absent at recorded commit: {name}"
            if audio_measure_basis((root / name).read_text()) != recorded:
                raise AssertionError(f"analysis basis changed: {name}; use the recorded checkout")
            if ref.sha256(root / name) != digest:
                changed_sources.append(name)  # reported; outside the executed basis
        elif ref.sha256(root / name) != digest:
            changed_sources.append(name)
            assert name not in analysis_sources, f"analysis basis changed: {name}; use the recorded checkout"
    reference = json.loads(reference_path.read_text())
    for row in reference["renders"]:
        assert ref.sha256(reference_path.parent / row["wav"]) == row["sha256"], "reference audio changed"
        assert row["events"] == list(producer.context.CONDITIONS[row["condition"]]), "reference events changed"
    assert producer.context.summarize(reference["renders"]) == reference["summary"]
    expected = {(wave, condition) for wave in producer.context.ref.WAVE_SETTINGS
                for condition in producer.context.CONDITIONS}
    assert len(report["rows"]) == len(expected)
    assert {(r["wave"], r["condition"]) for r in report["rows"]} == expected
    assert report["engine_configuration"] == lead.engine_configuration("selected")
    assert report["pulse_oscillator_2x"] is False
    rms_max_delta = 0.0
    for row in report["rows"]:
        audio = report_path.parent / Path(row["audio"]).name
        assert ref.sha256(audio) == row["sha256"], f"audio changed: {audio.name}"
        sr, pcm = wavfile.read(audio)
        assert sr == lead.SR and pcm.dtype == np.int16 and pcm.shape == (648000,), "audio format changed"
        events = list(producer.context.CONDITIONS[row["condition"]])
        assert row["events"] == events, "model events changed"
        rms = lead.am.rms_envelope(pcm.astype(np.float64) / 32768, ms=5., sr=sr)
        event = events[-1]
        timing = ref.envelope_timing(rms, sr, event["on_s"], event["on_s"] + event["gate_s"])
        assert timing.keys() == row["model_timing"].keys()
        assert timing["valid"] and timing["release_complete_40db"]
        for key, value in timing.items():
            recorded = row["model_timing"][key]
            # ARM/x86 summation differs by one ulp in one held RMS value.
            # Time crossings and all other diagnostics still reproduce exactly.
            if key == "held_rms":
                assert math.isclose(value, recorded, rel_tol=1e-14, abs_tol=0), "held RMS differs"
                rms_max_delta = max(rms_max_delta, abs(value - recorded))
            else:
                assert value == recorded, f"measurement differs: {row['wave']}/{row['condition']}/{key}"
        reference_ms = reference["summary"][row["wave"]][row["condition"]]["median_ms"]
        assert row["reference_attack_ms"] == reference_ms
        assert row["model_attack_ms"] == timing["attack_10_90_ms"]
        assert row["error_ms"] == row["model_attack_ms"] - reference_ms
    contrasts = []
    for wave in producer.context.ref.WAVE_SETTINGS:
        values = {r["condition"]: r for r in report["rows"] if r["wave"] == wave}
        for repeated, delayed in (("repeat84_gap3p4", "delayed84_at4p1"),
                                  ("from72_gap3p4", "delayed84_at4p1"),
                                  ("repeat84_gap5", "delayed84_at5p7")):
            contrasts.append({"wave": wave, "with_history": repeated, "without_history": delayed,
                              **{key: values[repeated][key] - values[delayed][key]
                                 for key in ("model_attack_ms", "reference_attack_ms")}})
    assert contrasts == report["history_effect_ms"], "history contrasts differ"
    return {"state": "reproduced", "model_wavs": len(expected), "reference_wavs": len(reference["renders"]),
            "evidence_basis": "historical model audio; unchanged analysis basis",
            "render_source_commit": report["source_commit"], "current_source_differences": changed_sources,
            "exact_timing_rows": len(expected), "held_rms_max_absolute_delta": rms_max_delta,
            "history_contrasts": len(contrasts)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, nargs="?", default=producer.ROOT /
                        "docs/scorecard/mono-attack-context/model/report.json")
    print(json.dumps(verify(parser.parse_args().report), indent=2))
