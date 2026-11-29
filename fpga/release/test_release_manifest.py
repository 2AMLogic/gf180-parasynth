"""The release manifest is bound to the tree, and each way the selected
artifacts can disagree turns it REFUSED or STALE for its own reason."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
for _p in (HERE, HERE.parent, ROOT / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import exit_contract                       # noqa: E402
import release_manifest as rm            # noqa: E402


def _sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


@pytest.fixture(scope="module")
def fresh():
    return json.loads(json.dumps(rm.build()))


def test_committed_manifest_is_bound_to_this_tree():
    verdict, detail = rm.check()
    assert verdict == "BOUND", detail


def test_selected_artifacts_agree(fresh):
    img = fresh["image"]
    assert img["configuration"] == {"OSC2X": 1, "FILTER2X": 1, "PULSE2X": 0}
    assert img["bitstream_sha256"].startswith("a66c9349")
    assert img["routed_dcp_sha256"].startswith("6c3c22c5")
    assert img["source_commit_verified"] is True
    assert img["dsp_feedback_review"]["complete"] is True
    for fx, b in fresh["evidence"]["rolling_playback"].items():
        assert b["cli_bytes_equal_recorded_replay"] and b["replay_rtl_sources_match_image"], fx
    for p, h in fresh["evidence"]["held_note"].items():
        assert h["verdict"] == "PASS" and h["i2s_peak_lsb"] >= 1024, p
        assert h["replay_capture_sha256"] == fresh["commands"][h["command"]]["cmds_sha256"]
    # the glide bench's control is the injected glide-floor bug (a wrapper-level
    # #247 control was tried and NOT caught without the drum route; it is
    # recorded as the probe `wrapper:probe-247-incs`). #247 itself is
    # reproduced by probe_247's `orig` variant (exit 1).
    v = fresh["evidence"]["glide_boundary"]["verdicts"]
    assert "wrapper:control-247" not in v
    assert v["voice:accept-default+GLIDE_FLOOR"] == {"rc": 0, "expected": "CAUGHT", "met": True}
    for k in ("voice:accept-default", "wrapper:accept-default", "wrapper:accept-pulse29",
              "wrapper:accept-247-shape"):
        assert v[k] == {"rc": 0, "expected": "PASS", "met": True}, k
    assert fresh["evidence"]["probe_247"]["rc"]["orig"] == 1


def test_every_supported_command_passes_the_validator(fresh):
    for name, c in fresh["commands"].items():
        assert c["validator"] and "release domain OK" in c["validator"], name


def test_exclusions_and_runtime_evidence_are_explicit(fresh):
    whats = " ".join(e["what"] for e in fresh["exclusions"])
    for needle in ("PULSE2X=1", "#247 as filed", "#247 as measured", "surge-type2-clean-v1"):
        assert needle in whats
    dl = fresh["runtime_qualification"]["deadline"]
    assert dl["status"] == "LANDED" and "not a formal proof" in dl["does_not_establish"]
    assert fresh["evidence"]["probe_247"]["rc"] == {
        "orig": 1, "no-drumfilter": 0, "no-strikes": 0, "jumps": 1, "inrange": 1, "inrange-route0": 0}
    assert fresh["physical_capture"]["status"] == "NONE"


# ---- controls: each disagreement refuses for its own reason ----------------------------
def test_edited_manifest_is_stale(tmp_path):
    m = json.loads(rm.MANIFEST.read_text())
    m["image"]["bitstream_sha256"] = "0" * 64
    p = tmp_path / "m.json"
    p.write_text(json.dumps(m))
    verdict, detail = rm.check(p)
    assert verdict == "STALE" and "image.bitstream_sha256" in detail


def _copy_pub(tmp_path):
    d = tmp_path / "pub"
    shutil.copytree(rm.PUB_DIR, d)
    return d


def test_bitstream_that_is_not_the_published_one_refuses(tmp_path, monkeypatch):
    d = _copy_pub(tmp_path)
    b = bytearray((d / "arty.bit").read_bytes())
    b[-1] ^= 1
    (d / "arty.bit").write_bytes(bytes(b))
    monkeypatch.setattr(rm, "PUB_DIR", d)
    with pytest.raises(rm.Refused, match="arty.bit hashes to"):
        rm.image_identity()


def test_dsp_evidence_bound_to_another_checkpoint_refuses(tmp_path, monkeypatch):
    d = _copy_pub(tmp_path)
    pub = json.loads((d / "publication.json").read_text())
    pub["dsp_disposition"]["routed_dcp_sha256"] = "f" * 64
    (d / "publication.json").write_text(json.dumps(pub))
    monkeypatch.setattr(rm, "PUB_DIR", d)
    with pytest.raises(rm.Refused, match="routed.dcp digest disagrees"):
        rm.image_identity()


def test_image_source_absent_from_the_source_commit_refuses(tmp_path, monkeypatch):
    d = _copy_pub(tmp_path)
    pub = json.loads((d / "publication.json").read_text())
    rep = json.loads((d / "report.json").read_text())
    for r in (pub, rep):
        r["source_sha256"]["rtl-sketch/voice_dp.v"] = "e" * 64
    (d / "report.json").write_text(json.dumps(rep))
    pub["published_sha256"]["report.json"] = _sha(d / "report.json")
    (d / "publication.json").write_text(json.dumps(pub))
    monkeypatch.setattr(rm, "PUB_DIR", d)
    verdict, detail = rm.check()
    assert verdict == "REFUSED" and "voice_dp.v" in detail and "source commit" in detail


# ---- population: the sets are compared with an independent expected list -----
# (docs/verification-rules.md rule 8: each fixture must fail on the population
# message, not on a hash mismatch, so a hash check cannot satisfy it.)
_POP = {
    "published_sha256": "published files",
    "published_evidence_sha256": "DSP evidence files",
    "source_sha256": "image sources",
}


def _write_pub(d, pub, rep=None):
    if rep is not None:
        (d / "report.json").write_text(json.dumps(rep))
        pub["published_sha256"]["report.json"] = _sha(d / "report.json")
    (d / "publication.json").write_text(json.dumps(pub))


@pytest.mark.parametrize("key", sorted(_POP))
def test_emptied_set_refuses_on_population(tmp_path, monkeypatch, key):
    d = _copy_pub(tmp_path)
    pub = json.loads((d / "publication.json").read_text())
    rep = json.loads((d / "report.json").read_text())
    pub[key] = {}
    if key == "source_sha256":
        rep[key] = {}  # both emptied: the report/publication equality still holds
        _write_pub(d, pub, rep)
    else:
        _write_pub(d, pub)
    monkeypatch.setattr(rm, "PUB_DIR", d)
    with pytest.raises(rm.Refused, match=rf"{_POP[key]}.*missing"):
        rm.image_identity()


@pytest.mark.parametrize("key,victim", [
    ("published_sha256", "timing.rpt"),
    ("published_evidence_sha256", "vivado_extract.log"),
    ("source_sha256", "rtl-sketch/voice_dp.v"),
])
def test_entry_removed_with_its_file_refuses_on_population(tmp_path, monkeypatch, key, victim):
    d = _copy_pub(tmp_path)
    pub = json.loads((d / "publication.json").read_text())
    rep = json.loads((d / "report.json").read_text())
    del pub[key][victim]
    if key == "source_sha256":
        del rep[key][victim]
        _write_pub(d, pub, rep)
    else:
        base = d / "dsp-dpreg-evidence" if key == "published_evidence_sha256" else d
        (base / victim).unlink()
        _write_pub(d, pub)
    monkeypatch.setattr(rm, "PUB_DIR", d)
    with pytest.raises(rm.Refused, match=rf"{_POP[key]}.*missing.*{victim}"):
        rm.image_identity()


@pytest.mark.parametrize("key,extra", [
    ("published_sha256", "extra.rpt"),
    ("published_evidence_sha256", "extra.log"),
    ("source_sha256", "rtl-sketch/extra.v"),
])
def test_extra_entry_refuses_on_population(tmp_path, monkeypatch, key, extra):
    d = _copy_pub(tmp_path)
    pub = json.loads((d / "publication.json").read_text())
    rep = json.loads((d / "report.json").read_text())
    if key == "source_sha256":
        pub[key][extra] = rep[key][extra] = "a" * 64
        _write_pub(d, pub, rep)
    else:
        base = d / "dsp-dpreg-evidence" if key == "published_evidence_sha256" else d
        (base / extra).write_text("x")
        pub[key][extra] = _sha(base / extra)
        _write_pub(d, pub)
    monkeypatch.setattr(rm, "PUB_DIR", d)
    with pytest.raises(rm.Refused, match=rf"{_POP[key]}.*extra.*{extra}"):
        rm.image_identity()


def test_working_tree_moving_past_the_image_is_reported_not_bound():
    """#252 changed voice_dp.v on main after the image was built: the release
    still names the image's own sources (at IMAGE_SOURCE_COMMIT) and says the
    tree has moved, instead of silently re-binding to RTL the bitstream lacks."""
    moved = rm.tree_drift()
    verdict, detail = rm.check()
    assert verdict == "BOUND"
    assert ("moved past this image" in detail) == bool(moved)


def test_recorded_replay_that_is_not_the_clis_bytes_refuses(tmp_path, monkeypatch):
    d = tmp_path / "rolling"
    shutil.copytree(rm.ROLLING_DIR, d)
    p = d / "demo" / "rtl-replay" / "demo.cmds"
    lines = p.read_text().splitlines()
    lines[5] = lines[5][:-1] + ("0" if lines[5][-1] != "0" else "1")
    p.write_text("\n".join(lines) + "\n")
    monkeypatch.setattr(rm, "ROLLING_DIR", d)
    assert rm.rolling_binding("demo")["cli_bytes_equal_recorded_replay"] is False


def test_held_note_evidence_of_other_bytes_refuses(tmp_path, monkeypatch):
    d = tmp_path / "evidence"
    shutil.copytree(rm.EVIDENCE_DIR, d)
    cap = d / "held-note" / "default" / "capture.cmds"
    # the pre-fix (silent) bytes' replay is not evidence for the shipped command
    shutil.copy(rm.EVIDENCE_DIR / "held-note" / "default-legacy" / "capture.cmds", cap)
    monkeypatch.setattr(rm, "EVIDENCE_DIR", d)
    verdict, detail = rm.check()
    assert verdict == "REFUSED" and "not what the CLI emits now" in detail


def test_control_a_key_dropped_from_the_derivation_is_stale_not_bound(monkeypatch):
    """The absent-vs-explicit-null hole (#785), through the gate that issues the
    verdict rather than through its comparison helper.

    `presets.default.calibration` ships as an explicit `null` in
    baseline-2025.1.json, so a derivation that stops emitting the key AT ALL
    must read STALE: the committed record no longer equals `build()`, and the
    pre-#785 comparator's `a.get(k)` / `b.get(k)` made absent and `null`
    indistinguishable, so this gate reported BOUND on a record that no longer
    matched its derivation -- docs/verification-rules.md rule 8 exactly.

    The three conditions of rule 5 are asserted, not assumed: the clean run is
    BOUND before the mutant means anything; the substitution is shown to be a
    real change against the committed record (a committed explicit null, a key
    the derivation really does emit); and the verdict must name EXACTLY the
    dropped path, so a STALE arising for some other reason does not count.
    """
    committed = json.loads(rm.MANIFEST.read_text())
    assert committed["presets"]["default"]["calibration"] is None, \
        "the control needs a committed explicit null; it no longer has one"
    assert rm.check()[0] == "BOUND", "clean run must pass before the mutant proves anything"

    emit = rm.presets

    def presets_without_calibration():
        out = emit()
        assert "calibration" in out["default"], "the mutant did not activate"
        del out["default"]["calibration"]
        return out

    monkeypatch.setattr(rm, "presets", presets_without_calibration)
    verdict, detail = rm.check()
    assert verdict == "STALE", \
        f"a derivation that stopped emitting presets.default.calibration read {verdict}: {detail}"
    assert "presets.default.calibration" in detail, detail


# ---- an unqualified preset is REFUSED, at the source (#2292) ----------------------
# qualified_domain.Rejected is a ValueError, outside refusal.Refused, and
# release_manifest.presets() is where it enters every release derivation. Before
# #2292 it left `r1_candidate.py check` and tools/measure_m5_saw_drive.py as a
# traceback, exit 1 -- FAIL's code for a precondition that was not met.

#: the same directories release_manifest.py puts on sys.path, for a real
#: interpreter that must import qualified_domain BEFORE running the file
_IMPORT_PATHS = ("fpga/release", "fpga", "model", "audition", "tools", "rtl-sketch")
_PRESET_REJECTION = "[PULSE2X] an unqualified preset"
_CLI_REFUSAL = "release_manifest: REFUSED -- a shipped preset is outside the qualified domain: " \
    + _PRESET_REJECTION


def _reject_from_presets(monkeypatch):
    """qd.check_patch refuses, but ONLY when release_manifest.presets() calls it.

    The CLI capture (uart_host.qualify) qualifies the same presets through the
    same function; it catches qd.Rejected itself and refuses the command, which
    would reach REFUSED by another route and prove nothing about presets(). The
    caller is told apart by name, so the refusal below can come from nowhere
    but the derivation's own preset check."""
    import inspect
    import qualified_domain as qd
    real = qd.check_patch

    def check_patch(regs, **kw):
        if inspect.stack()[1].function == "presets":
            raise qd.Rejected("PULSE2X", "an unqualified preset")
        return real(regs, **kw)
    monkeypatch.setattr(qd, "check_patch", check_patch)


def test_an_unqualified_preset_is_a_refusal_not_a_value_error(monkeypatch):
    import qualified_domain as qd
    import refusal
    _reject_from_presets(monkeypatch)
    with pytest.raises(rm.Refused, match=r"\[PULSE2X\].*unqualified preset") as caught:
        rm.presets()
    assert isinstance(caught.value, refusal.Refused)          # a base-class handler sees it
    assert not isinstance(caught.value, (qd.Rejected, ValueError))


def test_an_unqualified_preset_makes_check_refused(monkeypatch):
    _reject_from_presets(monkeypatch)
    verdict, detail = rm.check()
    assert verdict == "REFUSED", f"an unqualified preset read {verdict}: {detail}"
    assert "outside the qualified domain" in detail and _PRESET_REJECTION in detail, detail


def test_an_unqualified_preset_refuses_the_cli_and_writes_no_manifest(monkeypatch, tmp_path):
    out = tmp_path / "manifest.json"
    _reject_from_presets(monkeypatch)
    assert rm.main(["--manifest", str(out)]) == exit_contract.REFUSED
    assert rm.main(["--write", "--manifest", str(out)]) == exit_contract.REFUSED
    assert not out.exists(), "a refused derivation must write no manifest"


def test_the_release_cli_process_leaves_as_refused_2(tmp_path):
    """The real file in a real interpreter: the exit a batch runner sees."""
    prelude = (
        "import inspect, runpy, qualified_domain as qd\n"
        "real = qd.check_patch\n"
        "def check_patch(regs, **kw):\n"
        "    if inspect.stack()[1].function == 'presets':\n"
        "        raise qd.Rejected('PULSE2X', 'an unqualified preset')\n"
        "    return real(regs, **kw)\n"
        "qd.check_patch = check_patch\n"
        f"runpy.run_path({str(HERE / 'release_manifest.py')!r}, run_name='__main__')\n"
    )
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(str(ROOT / p) for p in _IMPORT_PATHS))
    p = subprocess.run([sys.executable, "-c", prelude, "--manifest", str(tmp_path / "absent.json")],
                       capture_output=True, text=True, cwd=ROOT, env=env, timeout=600)
    assert p.returncode == exit_contract.REFUSED, (p.returncode, p.stdout[-300:], p.stderr[-400:])
    assert [ln for ln in p.stdout.splitlines() if "REFUSED" in ln] == [_CLI_REFUSAL], p.stdout[-400:]
    assert "Traceback" not in p.stderr and "REFUSED" not in p.stderr, p.stderr[-400:]


def test_control_without_the_conversion_the_preset_rejection_escapes_check(monkeypatch):
    """Injected bug: the conversion in presets() is removed -- its pre-#2292
    body, verbatim from origin/main @ c4fd3043. The control must ESCAPE, and as
    a ValueError no `except Refused` sees: that is what makes the REFUSED above
    evidence of the conversion rather than of something else. It cannot no-op
    (an untriggered rejection would run check() to BOUND and DID NOT RAISE)."""
    import qualified_domain as qd
    import uart_host as uh
    import refusal
    _reject_from_presets(monkeypatch)

    def presets():                                          # named for the caller filter
        out = {}
        for p in rm.PRESETS:
            regs = uh.preset_regs(None if p == "default" else p)
            summary = qd.check_patch(regs, name=p)
            image = uh.voice_image_writes(None if p == "default" else p) + \
                uh.voice_mixer_writes(None if p == "default" else p)
            out[p] = {**summary, "image_writes": len(image), "image_sha256": rm.sha_json(image)}
        return out

    monkeypatch.setattr(rm, "presets", presets)
    assert not issubclass(qd.Rejected, refusal.Refused), "the premise: it is a ValueError"
    with pytest.raises(qd.Rejected, match="unqualified preset"):
        rm.check()


# ---- what the conversion does NOT fix: a sibling handler (#1632's class) ----------
# The conversion makes presets() raise release_manifest.Refused -- a
# refusal.Refused, so a handler written against the base catches it
# (measure_m5_saw_drive.main does). But r1_candidate, r1_release and r2_release
# catch only their OWN Refused, a sibling of it, so the refusal still leaves
# those CLIs as a traceback. That is the shape #1632 fixes at the r1_candidate
# boundary, not this issue's ValueError class. Strict: each goes red the moment
# its handler is widened, which is the signal to drop the marker.

@pytest.mark.xfail(strict=True, raises=rm.Refused,
                   reason="r1_candidate.check() catches only r1_candidate.Refused, a SIBLING of "
                          "release_manifest.Refused: #1632 (open) widens it to refusal.Refused")
def test_control_r1_candidate_check_does_not_yet_catch_the_converted_refusal(monkeypatch):
    import r1_candidate as r1c
    _reject_from_presets(monkeypatch)
    assert r1c.check()[0] == "REFUSED"


@pytest.mark.xfail(strict=True, raises=rm.Refused,
                   reason="r1_release.check() and r2_release.check() catch only r1_release.Refused, "
                          "a SIBLING of release_manifest.Refused: the residue #2292 filed separately")
@pytest.mark.parametrize("module", ["r1_release", "r2_release"])
def test_control_the_release_checks_do_not_yet_catch_the_converted_refusal(monkeypatch, module):
    mod = __import__(module)
    _reject_from_presets(monkeypatch)
    assert mod.check()[0] == "REFUSED"
