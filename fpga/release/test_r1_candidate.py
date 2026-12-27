"""The R1 candidate's frozen target and the checks that use it (#279, plan088).

Every claim here carries a control that turns it red:
  * the frozen kit REFUSES when the tree's kit moves;
  * a sender on the release image (revision-11 kit, no preamble) FAILS the
    init-byte check against the R1 target, naming the kit and the final strike;
  * a sender on the tree image with the release kit injected (WRONG_KIT) FAILS
    for the kit alone -- the preamble is present, so the kit is what is seen;
  * the rolling verifier REFUSES an image selector without a stated target;
  * a session that finds queued events from an earlier session REFUSES;
  * a host CLI that refuses for ANY reason reaches `check` as REFUSED (2),
    never an exit-1 traceback, while an execution error at the same call
    still exits 1 (#1616).
The R0 (release) command bytes are unchanged: the R0 manifest pins them, and
test_release_manifest/T-RELEASE-BOUND keep holding that.
"""
from __future__ import annotations

import contextlib
import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
for _p in (HERE, ROOT / "fpga", ROOT / "model", ROOT / "audition", ROOT / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import drums_fx as dx                      # noqa: E402
import exit_contract                       # noqa: E402
import r1_candidate as r1c                 # noqa: E402
import refusal                             # noqa: E402
import release_manifest as rm              # noqa: E402
import uart_device_sim as dev              # noqa: E402
import uart_host as uh                     # noqa: E402
import verify_rolling_playback as vrp      # noqa: E402

FRATE = dx.A_ENV + dx.E_CPBURST * dx.ENV_STRIDE + 3


def _setup(argv):
    ws, kit = r1c.emitted_setup(argv)
    return ws, kit


def test_frozen_kit_is_revision_14_with_a_nonzero_final_strike():
    """R1's kit is revision 14's, which is NO LONGER the tree's: contract
    revision 15 (#388) moved the rimshot's drive and gate peak. It is compared
    against `kit_808_rev14()`, the tree's own reconstruction of revision 14 --
    so the frozen copy and the model still have to agree about revision 14 --
    and NOT against `kit_808()`, which is free to move and did."""
    kit = r1c.frozen_kit()
    assert len(kit) == r1c.KIT_R14_WRITES
    assert kit == [tuple(w) for w in dx.kit_808_rev14()]
    assert kit != [tuple(w) for w in dx.kit_808()], "revision 15 did not reach the tree"
    addr, val = r1c.clap_final_strike()
    assert addr == FRATE == 0x63 and val != 0
    assert FRATE not in dict(dx.kit_808_rev11())


def test_frozen_kit_is_by_value_and_a_tampered_copy_refuses(monkeypatch, tmp_path):
    """#323: R1's kit is frozen BY VALUE (fpga/release/r1-kit.json). A later
    change to the tree's kit_808() does not move it; a tampered frozen copy
    is refused."""
    import uart_host as uh
    before = r1c.frozen_kit()
    moved = [(a, v + 1 if a == FRATE else v) for a, v in dx.kit_808()]
    monkeypatch.setattr(dx, "kit_808", lambda: moved)
    assert r1c.frozen_kit() == before
    rec = json.loads(uh.R1_KIT.read_text())
    rec["writes"] = [[a, v + 1 if a == FRATE else v] for a, v in rec["writes"]]
    p = tmp_path / "r1-kit.json"
    p.write_text(json.dumps(rec))
    monkeypatch.setattr(uh, "R1_KIT", p)
    with pytest.raises(r1c.Refused, match="not R1's frozen kit"):
        r1c.frozen_kit()


@pytest.mark.parametrize("fixture", ["demo", "bar808-full"])
def test_r1_fixture_setup_is_the_frozen_target(fixture):
    """`--image r1`, not `--image tree`. These were the same sender until
    contract revision 15 (#388) moved the tree's rimshot; the frozen target is
    R1's, so the selector that claims to send it is the one under test."""
    ws, kit = _setup(["run", "--fixture", fixture, "--image", "r1"])
    assert kit and r1c.check_init(ws, kit_expected=True) == []
    assert tuple(ws[:2]) == r1c.PREAMBLE
    assert [d for f, s, a, d in ws if s == 1 and a == FRATE] == [r1c.clap_final_strike()[1]]


@pytest.mark.parametrize("fixture", ["demo", "bar808-full"])
def test_control_the_tree_sender_now_fails_the_r1_target(fixture):
    """The control the change above needs: since revision 15 the TREE sender no
    longer satisfies R1's frozen target, and it must fail loudly rather than be
    quietly close enough. The reason must name the kit, not something else."""
    ws, kit = _setup(["run", "--fixture", fixture, "--image", "tree"])
    probs = r1c.check_init(ws, kit_expected=True)
    assert probs and any("kit" in p for p in probs), probs


@pytest.mark.parametrize("fixture", ["demo", "bar808-full"])
def test_control_release_sender_fails_the_r1_target(fixture):
    ws, _ = _setup(["run", "--fixture", fixture, "--image", "release"])
    probs = r1c.check_init(ws, kit_expected=True)
    assert any("preamble" in p for p in probs)
    assert any("kit differs" in p for p in probs)
    assert any("ENV_FRATE" in p for p in probs)


def test_control_wrong_kit_under_tree_is_seen_for_the_kit_alone():
    uh.INJECT_BUGS.add("WRONG_KIT")
    try:
        ws, _ = _setup(["run", "--fixture", "demo", "--image", "tree"])
    finally:
        uh.INJECT_BUGS.discard("WRONG_KIT")
    probs = r1c.check_init(ws, kit_expected=True)
    assert probs and not any("preamble" in p for p in probs)
    assert any("kit differs" in p for p in probs) and any("ENV_FRATE" in p for p in probs)


@pytest.mark.parametrize("argv", [["run", "--note", "45", "--fixture", "none"],
                                  ["run", "--preset", "m5a-saw", "--note", "72", "--fixture", "none"],
                                  ["run", "--note", "45", "--fixture", "m5a"]])
def test_r1_voice_commands_start_from_the_known_state(argv):
    ws, kit = _setup([*argv, "--image", "tree"])
    assert not kit and r1c.check_init(ws, kit_expected=False) == []
    rel, _ = _setup(argv)                       # R0 bytes: no preamble, unchanged
    assert r1c.check_init(rel, kit_expected=False) != []
    assert ws[2:] == rel


def test_rolling_verifier_refuses_a_sender_without_a_stated_target(tmp_path):
    with contextlib.redirect_stdout(io.StringIO()) as out:
        rc = vrp.main(["--image", "tree", "--outdir", str(tmp_path)])
    assert rc == 2 and "--expect-image" in out.getvalue()


def test_rolling_r1_run_and_its_wrong_kit_controls(tmp_path):
    with contextlib.redirect_stdout(io.StringIO()):
        rc = vrp.main(["--image", "r1", "--expect-image", "r1", "--outdir", str(tmp_path),
                       "--epochs", "0"])
    rec = json.loads((tmp_path / "verification.json").read_text())
    assert rc == 0 and rec["state"] == "PASS"
    assert rec["image"] == {"sender": "r1", "target": "r1", "target_contract_revision": 14,
                            "target_kit_sha256": r1c.KIT_R14_SHA256}
    for fx in ("demo", "bar808-full"):
        c = rec["controls"][f"WRONG_KIT:{fx}"]
        assert c["caught"] and c["init_check"]


def test_control_rolling_release_sender_against_r1_target_is_caught(tmp_path):
    with contextlib.redirect_stdout(io.StringIO()):
        rc = vrp.main(["--image", "release", "--expect-image", "r1", "--expect-fail",
                       "--outdir", str(tmp_path), "--epochs", "0"])
    rec = json.loads((tmp_path / "verification.json").read_text())
    assert rc == 0 and rec["state"] == "FAIL" and rec["expect_fail"]["caught"]


def test_r0_rolling_check_is_unchanged(tmp_path):
    """The release target still passes with its own (release) bytes."""
    with contextlib.redirect_stdout(io.StringIO()):
        rc = vrp.main(["--outdir", str(tmp_path), "--epochs", "0"])
    rec = json.loads((tmp_path / "verification.json").read_text())
    assert rc == 0 and rec["image"]["sender"] == rec["image"]["target"] == "release"
    assert not any(k.startswith("WRONG_KIT") for k in rec["controls"])


def _harness():
    h = vrp.Harness(0)
    return h


def test_r1_session_refuses_queued_events_from_an_earlier_session():
    h = _harness()
    h.sim.evq.append([30000, 0, 0, 0x21, 0])       # a stale GATE_OFF far in the future
    h.sim.evq_count += 1
    h.sim.last_due = 30000
    err = io.StringIO()
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
        rc = uh.main(["run", "--note", "45", "--fixture", "none", "--port", "sim",
                      "--image", "tree"], bridge_factory=h.factory)
    assert rc == 2 and "queued events" in err.getvalue()
    assert not [w for w in h.sim.writes if w[5] == "live"]     # nothing was sent


def test_control_release_session_does_not_check_the_queue():
    """The known-state idle check is R1's: an R0 session with no hold to
    certify still writes over a busy queue. (A HELD run refuses it on every
    image, #306: the queued event could release the note early.)"""
    h = _harness()
    h.sim.evq.append([30000, 0, 0, 0x21, 0])
    h.sim.evq_count += 1
    h.sim.last_due = 30000
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        uh.main(["note-on", "--note", "45", "--port", "sim"], bridge_factory=h.factory)
    assert [w for w in h.sim.writes if w[5] == "live"]


def test_drift_is_refused_with_the_r1_reason():
    import qualified_domain as qd
    with pytest.raises(qd.Rejected, match="R1"):
        qd.check_stream([(0, 0, qd.A_DRIFT, 5)], image="tree")
    with pytest.raises(qd.Rejected, match="released image was built"):
        qd.check_stream([(0, 0, qd.A_DRIFT, 5)])

def test_live_midi_known_state_is_the_frozen_target():
    ws = r1c.live_midi_init()
    assert tuple(ws[:2]) == r1c.PREAMBLE and r1c.check_init(ws, kit_expected=True) == []


def _presets_only_drift(tmp_path, monkeypatch):
    """uart_host.R1_KIT pointed at a copy whose ONLY drift is the presets table
    (presets["LT"][0][1] ^= 1): `writes` and `sha256` are untouched, so both
    kit-hash guards (frozen_kit, kit_identity) pass and the drift reaches the
    session construction (#1652)."""
    rec = json.loads(uh.R1_KIT.read_text())
    rec["presets"]["LT"][0][1] ^= 1
    p = tmp_path / "r1-kit.json"
    p.write_text(json.dumps(rec))
    monkeypatch.setattr(uh, "R1_KIT", p)
    return p


def test_control_a_presets_only_drift_refuses_live_midi_init(tmp_path, monkeypatch):
    """#1652: MidiSession.__init__ reads the frozen presets table after the kit,
    and KitRefused (a RuntimeError) is not r1_candidate.Refused. The construction
    converts it: REFUSED with the host's reason, never a traceback."""
    _presets_only_drift(tmp_path, monkeypatch)
    assert r1c.kit_identity()["sha256"] == r1c.KIT_R14_SHA256, "the drift must stay presets-only"
    with pytest.raises(r1c.Refused, match="frozen sound presets"):
        r1c.live_midi_init()


def test_control_a_presets_only_drift_refuses_the_cli_with_2(tmp_path, monkeypatch):
    """#1652: the CLI's contract is BOUND 0 / STALE 1 / REFUSED 2. A drifted
    sound table is the same precondition as a drifted kit and is REFUSED on
    stdout with the host's reason."""
    _presets_only_drift(tmp_path, monkeypatch)
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        rc = r1c.main(["check"])
    assert rc == 2, out.getvalue()
    assert "REFUSED" in out.getvalue() and "frozen sound presets" in out.getvalue()


def test_control_an_unrelated_error_at_the_session_read_is_not_a_refusal(monkeypatch):
    """#1652 injected-bug control: the guard is `except dx.KitRefused`, never
    `except RuntimeError` / `except Exception` (KitRefused IS a RuntimeError).
    An unrelated error raised at the same construction must propagate out of
    the CLI (exit 1 by traceback as a script), not become REFUSED 2. uart_host
    and release_manifest build no session, so r1_candidate.py's live_midi_init
    is the only MidiSession() on the check path."""
    import midi_session as ms

    class _NotAKitRefusal(RuntimeError):
        pass

    def boom(*a, **k):
        raise _NotAKitRefusal("injected: not a kit refusal")

    monkeypatch.setattr(ms, "MidiSession", boom)
    out = io.StringIO()
    with contextlib.redirect_stdout(out), pytest.raises(_NotAKitRefusal, match="injected"):
        r1c.main(["check"])
    assert "REFUSED" not in out.getvalue()


# ---- the committed record binds, and its controls ----------------------------
def test_committed_r1_record_is_bound():
    verdict, detail = r1c.check()
    assert verdict == "BOUND", detail


def test_control_mutated_record_is_stale(tmp_path):
    rec = json.loads(r1c.RECORD.read_text())
    rec["kit"]["clap_final_strike"]["value"] = 0
    p = tmp_path / "r1.json"
    p.write_text(json.dumps(rec))
    verdict, detail = r1c.check(p)
    assert verdict == "STALE" and "kit.clap_final_strike.value" in detail


# ---- R1's RTL is bound from git at the freeze, not from the working tree --------------
def test_a_moved_working_tree_leaves_r1_bound_with_a_note(monkeypatch):
    """The next image (R2) changes voice_dp.v in the tree. R1's identity is its
    freeze, read from git, so R1 stays BOUND and the move is only reported."""
    real = r1c.sha
    monkeypatch.setattr(r1c, "sha", lambda p: "0" * 64 if str(p).endswith(
        "rtl-sketch/voice_dp.v") else real(p))
    verdict, detail = r1c.check()
    assert verdict == "BOUND", detail
    note = detail.split("NOTE the working tree has moved past R1 in ", 1)[1]
    assert "'rtl-sketch/voice_dp.v'" in note          # (the tree may have moved elsewhere too)


def test_control_a_tampered_frozen_source_hash_is_stale(tmp_path):
    """The record claims a voice_dp.v the freeze commit does not hold."""
    rec = json.loads(r1c.RECORD.read_text())
    rec["rtl"]["sources"]["rtl-sketch/voice_dp.v"] = "0" * 64
    p = tmp_path / "r1.json"
    p.write_text(json.dumps(rec))
    verdict, detail = r1c.check(p)
    assert verdict == "STALE" and "rtl.sources.rtl-sketch/voice_dp.v" in detail


def test_control_a_different_freeze_commit_is_refused(monkeypatch):
    """Pointing R1 at R0's source commit: the sources read from git are not the
    ones R1's RTL evidence ran on, so the derivation REFUSES before any
    comparison (and would be STALE at rtl.sources if it got that far)."""
    import release_manifest as rm
    monkeypatch.setattr(r1c, "RTL_FROZEN_AT", rm.IMAGE_SOURCE_COMMIT)
    verdict, detail = r1c.check()
    assert verdict == "REFUSED" and "that run is not R1 evidence" in detail, detail


def test_control_r0_run_identity_is_not_r1_evidence(tmp_path, monkeypatch):
    """The published R0 demo replay ran rev-11 voice_dp.v: as R1 evidence it REFUSES."""
    import shutil
    shutil.copyfile(ROOT / "fpga/reports/arty/rolling-playback/demo/rtl-replay/demo.run_identity.json",
                    tmp_path / "demo.run_identity.json")
    monkeypatch.setattr(r1c, "EVIDENCE_DIR", tmp_path)
    with pytest.raises(r1c.Refused, match="not R1 evidence"):
        r1c.evidence()


def test_r1_scorecard_view_is_current():
    import r1_scorecard
    with contextlib.redirect_stdout(io.StringIO()):
        assert r1_scorecard.main(["--check"]) == 0


def test_control_a_key_dropped_from_the_derivation_is_stale_not_bound(monkeypatch):
    """The absent-vs-explicit-null hole (#785), on the R1 candidate's own gate.

    r1-candidate.json ships `presets.default.calibration` as an explicit `null`
    (3 such nulls in the record), and `r1_candidate.build()` sources that
    subtree from `release_manifest.presets()`. A derivation that stops emitting
    the key must read STALE; before #785 this gate's comparator compared
    `a.get(k)` with `b.get(k)`, so absent and `null` were the same input and the
    gate reported BOUND on a record that no longer equalled its derivation.

    Same three conditions as the manifest control (rule 5): clean run BOUND,
    the substitution shown to be a real change, and the verdict must name
    exactly the dropped path.
    """
    import release_manifest as rm

    committed = json.loads(r1c.RECORD.read_text())
    assert committed["presets"]["default"]["calibration"] is None, \
        "the control needs a committed explicit null; it no longer has one"
    assert r1c.check()[0] == "BOUND", "clean run must pass before the mutant proves anything"

    emit = rm.presets

    def presets_without_calibration():
        out = emit()
        assert "calibration" in out["default"], "the mutant did not activate"
        del out["default"]["calibration"]
        return out

    monkeypatch.setattr(rm, "presets", presets_without_calibration)
    verdict, detail = r1c.check()
    assert verdict == "STALE", \
        f"a derivation that stopped emitting presets.default.calibration read {verdict}: {detail}"
    assert "presets.default.calibration" in detail, detail


# ---------------------------------------------------------------------------
# the CLI boundary in commands(): release_manifest._capture's refusal is a
# SIBLING of this module's Refused and must still reach check() as REFUSED,
# never as an uncaught exit-1 traceback (#1616: the #1569 shape, in R1)
# ---------------------------------------------------------------------------
def _cli(prelude: str = "") -> subprocess.CompletedProcess:
    """`r1_candidate.py check` as a REAL process through its real entry,
    main(), with `prelude` run in that interpreter first. A process rather
    than a monkeypatched call: the exit status and the traceback are what
    the contract is about, and only the process has them."""
    code = (f"import sys\nsys.path.insert(0, {str(HERE)!r})\n"
            "import r1_candidate as r1c\n" + prelude + "\nsys.exit(r1c.main(['check']))\n")
    return subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                          timeout=300, cwd=str(ROOT))


#: the #1574 shape (test_r2_release.py): ONLY uart_host.main refuses. The kit
#: reads (image_kit, r1_kit) stay honest, so kit_identity() passes and build()
#: reaches commands(), where rm._capture calls the CLI.
_REFUSING_CLI = (
    "import uart_host as uh\n"
    "def refused(argv):\n"
    "    print('uart_host: unsupported command', file=sys.stderr)\n"
    "    return 1\n"
    "uh.main = refused\n")
#: an EXECUTION ERROR at the same call: not a refusal, and it must not become one
_BROKEN_CAPTURE = (
    "import release_manifest as rm\n"
    "def broke(argv, outdir):\n"
    "    raise RuntimeError('not a refusal: the capture broke')\n"
    "rm._capture = broke\n")


def test_sibling_refused_classes_share_only_the_base():
    """The class relations the fix rests on. rm.Refused is NOT this module's
    Refused, so check()'s `except Refused` misses it; both are the base;
    and drums_fx.KitRefused is a plain RuntimeError OUTSIDE the base, which is
    why commands() keeps a clause of its own for the kit."""
    assert r1c.Refused is not rm.Refused
    assert not issubclass(rm.Refused, r1c.Refused)
    for klass in (r1c.Refused, rm.Refused):
        assert issubclass(klass, refusal.Refused), klass
    assert not issubclass(dx.KitRefused, refusal.Refused)
    assert not issubclass(RuntimeError, refusal.Refused)


def test_check_cli_on_a_clean_tree_exits_bound_0():
    """The successful path through the real entry, as a process: the committed
    record is BOUND and main()'s verdict maps to exit 0 -- the exit-code
    counterpart of test_committed_r1_record_is_bound, run in the same harness
    as the two controls below so the prelude is their only difference."""
    p = _cli()
    assert p.returncode == exit_contract.PASS, (p.returncode, p.stdout[-400:], p.stderr[-400:])
    assert "r1_candidate: BOUND" in p.stdout, p.stdout[-400:]


def test_check_cli_reports_refused_2_when_the_cli_refuses():
    """release_manifest._capture refuses when uart_host exits non-zero, and
    raises rm.Refused -- a SIBLING of this module's Refused. commands()
    caught only dx.KitRefused and check() only its own Refused, so the
    refusal escaped as a traceback and exit 1: a missing precondition
    rendered as FAIL (tools/exit_contract.py). It must be REFUSED (2),
    naming the CLI's own reason."""
    p = _cli(_REFUSING_CLI)
    assert p.returncode == exit_contract.REFUSED, (p.returncode, p.stderr[-400:])
    assert "r1_candidate: REFUSED" in p.stdout, p.stdout[-400:]
    assert "uart_host: unsupported command" in p.stdout, p.stdout[-400:]
    assert "Traceback" not in p.stderr and "Traceback" not in p.stdout, p.stderr[-400:]


def test_check_cli_keeps_a_non_refusal_error_as_exit_1():
    """The control for the test above: the handler catches refusals by class
    and nothing wider. A RuntimeError at the same call is an EXECUTION ERROR
    and must still exit 1 with its traceback, never be relabelled REFUSED
    (tools/refusal.py's inverse defect). RuntimeError rather than #1574's
    ValueError on purpose: every Refused here IS a RuntimeError, so a handler
    written `except RuntimeError` -- which would catch the kit refusal too --
    fails this control."""
    p = _cli(_BROKEN_CAPTURE)
    assert p.returncode == exit_contract.FAIL, (p.returncode, p.stdout[-400:], p.stderr[-400:])
    assert "Traceback" in p.stderr and "the capture broke" in p.stderr, p.stderr[-400:]
    assert "REFUSED" not in p.stdout, "an execution error must not be relabelled a refusal"
