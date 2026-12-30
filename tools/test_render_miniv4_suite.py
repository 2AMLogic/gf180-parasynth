#!/usr/bin/env python3
"""`tools/render_miniv4_suite.py`'s outcomes, over a fake rig (#1050).

    python3 -m pytest tools/test_render_miniv4_suite.py -q

The tool is what an operator runs on a Mac that HAS Mini V4 4.0.4.6366 and a
plugin host. Every outcome -- the dry run, each REFUSED precondition, the
PASS record, the FAIL demo scan -- is exercised here through the shipping
`main()` with the rig faked, so the refusals are proven on this host without
the plugin, exactly the discipline `tools/test_qualify_modeld_pedalboard.py`
established. No render of real audio is attempted anywhere (#1048: fleet
workers do not render the commercial reference).
"""
from __future__ import annotations

import hashlib
import json
import os
import pathlib
import plistlib
import stat
import struct
import sys
import types

import numpy as np
import pytest

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "model"))
sys.path.insert(0, str(ROOT / "audition"))

import audio_measure                                                # noqa: E402
import dsp                                                          # noqa: E402
import refprofile                                                   # noqa: E402
import reference_suites as rs                                       # noqa: E402
import render_miniv4_suite as rv                                    # noqa: E402

SR = 48000
GOOD_LICENCE = "serial activated; verified in the vendor's software center on this Mac"


def good_identity(version=None) -> dict:
    return {"path": rv.PATH_MINIV4, "present": True,
            "bundle_version": version or rs.V4_REQUIRED_VERSION,
            "bundle_id": "com.Arturia.Mini-V4.vst",
            "binary": "Mini V4", "binary_sha256": "ab" * 32, "binary_bytes": 1}


def fake_identity(monkeypatch, version=None, present=True):
    ident = good_identity(version)
    ident["present"] = present
    monkeypatch.setattr(refprofile, "plugin_identity", lambda _path: ident)


class FakeRig:
    """A rig whose note is a sine at the COMMANDED pitch, unless the test
    breaks one half of the calibration assertion."""

    host = "dawdreamer"
    octave_down = False
    silent = False
    clicks = 0

    def __init__(self, path=rv.PATH_MINIV4, block=rv.BLOCK, engine=None,
                 *, preflight_identity):
        self.path = path
        self.block = block
        self.notes = []
        self.plugin = preflight_identity

    def identity(self):
        return self.plugin.copy()

    def render_note(self, note, seconds, velocity, note_at=0.02):
        self.notes.append((note, seconds, velocity))
        n = int(seconds * SR)
        t = np.arange(n) / SR
        hz = dsp.note_hz(note) / (2.0 if self.octave_down else 1.0)
        y = 0.5 * np.sin(2 * np.pi * hz * t)
        if self.silent:
            y = np.zeros(n)
        if self.clicks:
            rng = np.random.default_rng(7)
            for _ in range(self.clicks):
                i = rng.integers(int(0.6 * n), n - 16)
                y[i:i + 12] += 0.25 * y.max() * rng.standard_t(4, 12)
        return y


@pytest.fixture
def rig_ready(monkeypatch):
    fake_identity(monkeypatch)
    monkeypatch.setattr(rv, "_Rig", FakeRig)


@pytest.fixture
def rigs(monkeypatch, rig_ready):
    """Every rig `main()` builds, in order, so a test can read exactly which
    notes were asked of the rig (#1416: the case loop must not be reached)."""
    made = []

    class RecordingRig(FakeRig):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            made.append(self)

    monkeypatch.setattr(rv, "_Rig", RecordingRig)
    return made


def case_files(out: pathlib.Path) -> list:
    """The case WAVs and manifests published under `out`, sorted by name."""
    if not out.exists():
        return []
    return sorted(p for p in out.iterdir()
                  if p.name.endswith(("-miniv4-raw.wav", "-miniv4-manifest.json")))


# ===========================================================================
# the dry run: no plugin, anywhere
# ===========================================================================
def test_list_is_a_dry_run_that_needs_no_plugin(capsys):
    code = rv.main(["--list"])
    text = capsys.readouterr().out
    assert code == rv.OK
    assert "no renders yet" in text
    for cid in ("M1A", "M5B", "M8D"):
        assert cid in text
    waiting = [line for line in text.splitlines() if "awaiting a render" in line]
    assert waiting and "32 of 32" in waiting[0]


# ===========================================================================
# each REFUSED precondition, through the shipping main()
# ===========================================================================
def test_a_missing_bundle_is_refused_even_with_a_stated_licence(monkeypatch, capsys):
    fake_identity(monkeypatch, present=False)
    code = rv.main(["--render", "M1B", "--licence-established", GOOD_LICENCE])
    assert code == rv.REFUSED
    assert "not installed" in capsys.readouterr().out


def test_the_wrong_plugin_version_is_refused(monkeypatch, capsys, rig_ready):
    fake_identity(monkeypatch, version="4.0.5.6367")
    code = rv.main(["--render", "M1B", "--licence-established", GOOD_LICENCE])
    assert code == rv.REFUSED
    text = capsys.readouterr().out
    assert "4.0.5.6367" in text and "4.0.4.6366" in text


def test_an_unstated_licence_is_refused(monkeypatch, capsys, rig_ready):
    code = rv.main(["--render", "M1B"])
    assert code == rv.REFUSED
    assert "licence" in capsys.readouterr().out


def test_no_plugin_host_is_refused(monkeypatch, capsys):
    fake_identity(monkeypatch)
    real = __import__

    def no_dawdreamer(name, *a, **kw):
        if name == "dawdreamer":
            raise ImportError("No module named 'dawdreamer'")
        return real(name, *a, **kw)
    monkeypatch.setattr("builtins.__import__", no_dawdreamer)
    code = rv.main(["--render", "M1B", "--licence-established", GOOD_LICENCE])
    assert code == rv.REFUSED
    assert "no dawdreamer" in capsys.readouterr().out


def test_exact_silence_is_refused_not_measured(monkeypatch, capsys, rig_ready):
    monkeypatch.setattr(FakeRig, "silent", True)
    code = rv.main(["--render", "M1B", "--licence-established", GOOD_LICENCE])
    assert code == rv.REFUSED
    assert "exact silence" in capsys.readouterr().out


def test_an_octave_default_is_refused(monkeypatch, capsys, rig_ready):
    # Mini V3's Range default was an octave down; Model D's is too. The
    # calibration assert is the check that exists because of them.
    monkeypatch.setattr(FakeRig, "octave_down", True)
    code = rv.main(["--render", "M1B", "--licence-established", GOOD_LICENCE])
    assert code == rv.REFUSED
    assert "cents" in capsys.readouterr().out


def test_an_unreadable_calibration_pitch_is_refused(monkeypatch, capsys, rig_ready):
    monkeypatch.setattr(FakeRig, "silent", True)
    monkeypatch.setattr(audio_measure, "dominant_frequency",
                        lambda *a, **k: types.SimpleNamespace(
                            ok=False, value=None, reason="no prominent line"))
    # silence refuses first -- unreadability is reached from a sounding rig
    monkeypatch.setattr(FakeRig, "silent", False)
    code = rv.main(["--render", "M1B", "--licence-established", GOOD_LICENCE])
    assert code == rv.REFUSED
    assert "unreadable" in capsys.readouterr().out


def test_a_sealed_holdout_case_refuses_the_render(monkeypatch, capsys, rig_ready):
    code = rv.main(["--render", "M1D", "--licence-established", GOOD_LICENCE])
    assert code == rv.REFUSED
    text = capsys.readouterr().out
    assert "sealed holdout" in text and "M1D" in text


def test_a_case_outside_the_suite_is_refused(monkeypatch, capsys, rig_ready):
    code = rv.main(["--render", "D01A", "--licence-established", GOOD_LICENCE])
    assert code == rv.REFUSED
    assert "not a case in the suite" in capsys.readouterr().out


# ===========================================================================
# the environment tuple: one recorder, the rig's own path and block (#1363)
# ===========================================================================
def test_a_binaryless_bundle_is_refused_before_any_render(monkeypatch, capsys,
                                                          tmp_path):
    """A bundle whose Info.plist claims 4.0.4.6366 but which has no binary
    under Contents/MacOS has no binary_sha256 to record: the run refuses
    before the rig is built or any file is written. `main` used to print
    PASS for exactly this bundle, because its own tuple builder never
    asked for the hash."""
    bundle = tmp_path / "Mini V4.vst3"
    (bundle / "Contents").mkdir(parents=True)
    (bundle / "Contents" / "Info.plist").write_bytes(plistlib.dumps({
        "CFBundleShortVersionString": rs.V4_REQUIRED_VERSION,
        "CFBundleIdentifier": "com.Arturia.Mini-V4.vst",
    }))

    class MustNotBuild:
        host = "dawdreamer"

        def __init__(self, *a, **k):
            raise AssertionError(
                "a binary-less bundle must refuse before the rig is built")

    monkeypatch.setattr(rv, "PATH_MINIV4", str(bundle))
    monkeypatch.setattr(rv, "_Rig", MustNotBuild)
    out = tmp_path / "renders"
    code = rv.main(["--render", "M1B", "--licence-established", GOOD_LICENCE,
                    "--out", str(out)])
    assert code == rv.REFUSED
    assert "binary_sha256" in capsys.readouterr().out
    assert not out.exists()


def declared_bundle(tmp_path, files: dict) -> pathlib.Path:
    """A right-version bundle declaring `Mini V4` as its executable."""
    bundle = tmp_path / "Mini V4.vst3"
    macos = bundle / "Contents" / "MacOS"
    macos.mkdir(parents=True)
    (bundle / "Contents" / "Info.plist").write_bytes(plistlib.dumps({
        "CFBundleShortVersionString": rs.V4_REQUIRED_VERSION,
        "CFBundleIdentifier": "com.Arturia.Mini-V4.vst",
        "CFBundleExecutable": "Mini V4",
    }))
    for name, data in files.items():
        (macos / name).write_bytes(data)
    return bundle


@pytest.mark.parametrize("sidecar", [".DS_Store", "AAA-helper"])
def test_the_recorded_hash_is_of_the_declared_executable(tmp_path, sidecar):
    """Both sidecars sort before `Mini V4`; neither is what the host loads."""
    bundle = declared_bundle(tmp_path, {sidecar: b"not the plugin",
                                        "Mini V4": b"the plugin"})
    rig = PinnedBlockRig(rv.BLOCK)
    rig.identity = lambda: refprofile.plugin_identity(str(bundle))
    case = next(c for c in rs.load_v4_suite()["cases"] if c["case_id"] == "M1B")
    rv.render_case(case, rig, "test licence", tmp_path / "out")
    record = json.loads(next((tmp_path / "out").glob("*.json")).read_text())
    plugin = record["environment"]["plugin"]
    assert plugin["binary"] == "Mini V4"
    assert plugin["binary_sha256"] == hashlib.sha256(b"the plugin").hexdigest()


@pytest.mark.parametrize("files, mode", [
    ({".DS_Store": b"x"}, None),
    ({"AAA-helper": b"x"}, None),
    ({"Mini V4": b"x"}, 0o000),
], ids=["only-ds-store", "only-another-file", "unreadable"])
def test_a_missing_or_unreadable_declared_executable_is_refused(
        monkeypatch, capsys, tmp_path, files, mode):
    bundle = declared_bundle(tmp_path, files)
    if mode is not None:
        exe = bundle / "Contents" / "MacOS" / "Mini V4"
        exe.chmod(mode)
        if os.access(exe, os.R_OK):
            pytest.skip("this user reads a mode-000 file")

    class NeverBuilt:
        def __init__(self, *a, **k):
            raise AssertionError("must refuse before the rig is built")

    monkeypatch.setattr(rv, "_Rig", NeverBuilt)
    monkeypatch.setattr(rv, "PATH_MINIV4", str(bundle))
    monkeypatch.setattr(rv.check_plugin_version, "__defaults__", (str(bundle),))
    out = tmp_path / "out"
    rc = rv.main(["--render", "M1B", "--licence-established", "test",
                  "--out", str(out)])
    assert rc == 2 and not out.exists()
    assert "binary_sha256" in capsys.readouterr().out


class PinnedBlockRig:
    """A rig whose note is a sine at the commanded pitch, pinned to a block
    size `render_case` must record rather than substitute its own."""

    host = "dawdreamer"

    def __init__(self, block):
        self.block = block
        self.notes = []

    def identity(self):
        return good_identity()

    def render_note(self, note, seconds, velocity, note_at=0.02):
        self.notes.append((note, seconds, velocity))
        n = int(seconds * SR)
        t = np.arange(n) / SR
        return 0.5 * np.sin(2 * np.pi * dsp.note_hz(note) * t)


@pytest.mark.parametrize("block, rate", [(16, 3000.0), (512, 93.75)])
def test_render_case_records_the_rigs_block_and_its_rate(tmp_path, block, rate):
    """The 512-sample entry is the 94 Hz lesson: dawdreamer's default block
    moves parameter automation at 93.75 Hz, and a recorder that hard-codes
    the module constant hides that the rig was actually run that way."""
    suite = rs.load_v4_suite()
    case = next(c for c in suite["cases"] if c["case_id"] == "M1B")
    rec = rv.render_case(case, PinnedBlockRig(block), "licence stated",
                         tmp_path / f"renders-{block}")
    assert rec["environment"]["block"] == block
    assert rec["environment"]["block_rate_hz"] == rate


def test_render_case_refuses_a_non_positive_block_before_rendering(tmp_path):
    suite = rs.load_v4_suite()
    case = next(c for c in suite["cases"] if c["case_id"] == "M1B")
    rig = PinnedBlockRig(0)
    with pytest.raises(rv.Refused, match="not a size"):
        rv.render_case(case, rig, "licence stated", tmp_path / "renders-zero")
    assert not rig.notes
    assert not (tmp_path / "renders-zero").exists()


def test_render_case_refuses_a_hashless_identity_in_this_modules_refused(tmp_path):
    """The recorder's own refusal must arrive as THIS module's Refused -- the
    type `main` catches and prints as REFUSED (exit 2). refprofile's Refused
    is a sibling, not a parent, so an untranslated one escapes `main` as a
    traceback: an unknown rendered in the place where a result belongs."""
    class HashlessRig(PinnedBlockRig):
        def identity(self):
            ident = good_identity()
            del ident["binary_sha256"]
            return ident

    suite = rs.load_v4_suite()
    case = next(c for c in suite["cases"] if c["case_id"] == "M1B")
    rig = HashlessRig(16)
    with pytest.raises(rv.Refused, match="no binary hash") as caught:
        rv.render_case(case, rig, "licence stated", tmp_path / "renders-hashless")
    assert type(caught.value) is rv.Refused
    assert not rig.notes
    assert not (tmp_path / "renders-hashless").exists()


@pytest.mark.parametrize("post_load_version", [rs.V4_REQUIRED_VERSION, "4.0.5.6367"])
def test_rig_checks_the_alternate_bundle_on_both_sides_of_load(
        monkeypatch, post_load_version):
    """Direct rig construction also brackets the load. A version change on
    its own must refuse even when both snapshots have the same binary hash."""
    install_daw_engine(monkeypatch, _NoteEngine([]))
    alt = "/opt/elsewhere/Mini V4.vst3"
    seen = []

    def capture(vst3_path):
        seen.append(vst3_path)
        return good_identity(post_load_version if len(seen) == 2 else rs.V4_REQUIRED_VERSION)

    monkeypatch.setattr(refprofile, "plugin_identity", capture)
    if post_load_version == rs.V4_REQUIRED_VERSION:
        assert rv._Rig(alt).identity()["bundle_version"] == post_load_version
    else:
        with pytest.raises(rv.Refused, match="4[.]0[.]5[.]6367"):
            rv._Rig(alt)
    assert seen == [alt, alt]


# ===========================================================================
# the PASS record, and the FAIL demo scan
# ===========================================================================
def test_a_clean_render_passes_and_stamps_the_suite(monkeypatch, capsys,
                                                    tmp_path, rig_ready):
    out = tmp_path / "renders"
    code = rv.main(["--render", "M1B", "--licence-established", GOOD_LICENCE,
                    "--out", str(out)])
    assert code == rv.OK, capsys.readouterr().out
    rec_path = out / "M1B-miniv4-manifest.json"
    rec = json.loads(rec_path.read_text())
    assert rec["suite"] == rs.SUITE_V4
    assert rec["plugin_required_version"] == rs.V4_REQUIRED_VERSION
    env = rec["environment"]
    for field in ("host", "host_version", "plugin", "block", "sr", "licence", "preset"):
        assert field in env, f"environment tuple missing {field!r}"
    assert env["licence"]["stated_by_operator"] == GOOD_LICENCE
    assert rec["case_spec"]["base_midi_note"] == 24
    wav = out / rec["audio"]["file"]
    assert wav.exists() and wav.read_bytes()[:4] == b"RIFF"


def test_the_written_record_passes_the_v4_gate_and_refuses_the_v3_slot(
        monkeypatch, capsys, tmp_path, rig_ready):
    """The writer/reader join: the record the renderer ACTUALLY writes --
    not a hand-built stand-in with an assumed schema -- must classify as
    `miniv4` through `reference_suites.require_suite` (the call the V4
    scoring side makes once renders land) and refuse the frozen V3 slot.
    Without this test each half of the apparatus is tested against its own
    assumed schema and nothing joins them."""
    out = tmp_path / "renders"
    code = rv.main(["--render", "M1B", "--licence-established", GOOD_LICENCE,
                    "--out", str(out)])
    assert code == rv.OK, capsys.readouterr().out
    rec = json.loads((out / "M1B-miniv4-manifest.json").read_text())
    assert rs.require_suite(rec, rs.SUITE_V4) == rs.SUITE_V4
    with pytest.raises(rs.Refused, match="reference-suite mix"):
        rs.require_suite(rec, rs.SUITE_V3_FROZEN)


def test_an_unclassifiable_render_identity_refuses_before_measuring(tmp_path):
    """The writer checks the identity it is about to stamp through the
    reader's own gate before rendering: a version the registry never
    declared refuses having measured nothing, rather than writing a record
    no scorer can classify."""
    class UndeclaredRig:
        host = "dawdreamer"

        def identity(self):
            return {"bundle_version": "9.9.9.9999", "bundle_id": "x"}

        def render_note(self, *a, **k):
            raise AssertionError("must not render: the identity refused first")

    suite = rs.load_v4_suite()
    case = next(c for c in suite["cases"] if c["case_id"] == "M1B")
    with pytest.raises(rv.Refused, match="not classifiable"):
        rv.render_case(case, UndeclaredRig(), "licence stated", tmp_path / "renders")


@pytest.mark.parametrize("record_in_out", [False, True])
def test_demo_artefacts_on_the_calibration_note_fail_the_run(monkeypatch, capsys,
                                                             tmp_path, rigs, record_in_out):
    # Sparse impulsive transients are what both Arturia's and u-he's demo
    # modes insert; the detector is the ground-truthed one from
    # model/reference_integrity.py. The calibration note rendered and was
    # measured, so this is FAIL (exit 1), not REFUSED.
    monkeypatch.setattr(FakeRig, "clicks", 4)
    out = tmp_path / "renders"
    run_json = (out if record_in_out else tmp_path) / "run.json"
    code = rv.main(["--render", "M1B", "--licence-established", GOOD_LICENCE,
                    "--out", str(out), "--json", str(run_json)])
    text = capsys.readouterr().out
    assert code == rv.FAIL
    assert "transient" in text
    assert "no case WAV or manifest" in text
    assert [rig.notes for rig in rigs] == [[(rv.CAL_NOTE, rv.CAL_RENDER_S,
                                             rv.CAL_VELOCITY)]]
    assert not [ln for ln in text.splitlines()
                if ln.startswith(("PASS", "REFUSED"))]
    assert case_files(out) == []
    assert out.exists() == record_in_out
    run = json.loads(run_json.read_text())
    assert run["requested"] == ["M1B"]
    assert run["outcome"] == "FAIL"
    assert run["records"] == {} and run["outcomes"] == {}
    cal = run["calibration"]
    assert int(cal["demo_artefact_scan"]["n_events"]) > 0
    for field in ("peak", "measured_hz", "cents_error"):
        assert field in cal, f"the run record lost calibration measurement {field!r}"


def test_a_failed_calibration_retry_cannot_replace_an_accepted_render(
        monkeypatch, capsys, tmp_path, rig_ready):
    """#1416's reproduction, through the shipping `main()`: a clean M1B
    render, then a retry whose calibration note fails the click check, into
    the SAME directory. The retry must exit FAIL having changed neither
    published file. Before #1416 the calibration check ran after the case
    loop had already rewritten both with the artefact it then detected."""
    out = tmp_path / "renders"
    run_json = out / "run.json"
    argv = ["--render", "M1B", "--licence-established", GOOD_LICENCE,
            "--out", str(out), "--json", str(run_json)]
    code = rv.main(argv)
    assert code == rv.OK, capsys.readouterr().out
    assert json.loads(run_json.read_text())["outcome"] == "PASS"
    before = {p.name: p.read_bytes() for p in case_files(out)}
    assert sorted(before) == ["M1B-miniv4-manifest.json", "M1B-miniv4-raw.wav"]

    monkeypatch.setattr(FakeRig, "clicks", 4)
    code = rv.main(argv)
    text = capsys.readouterr().out
    assert code == rv.FAIL
    assert "transient" in text
    assert json.loads(run_json.read_text())["outcome"] == "FAIL"
    after = {p.name: p.read_bytes() for p in case_files(out)}
    assert after == before, (f"the failed retry changed "
                             f"{sorted(set(after) ^ set(before)) or sorted(before)}")


@pytest.mark.parametrize(("accepted_file", "alias", "requested", "retry_dir"), [
    ("M1B-miniv4-manifest.json", "direct", "M1B", "renders"),
    ("M1B-miniv4-raw.wav", "direct", "M1B", "renders"),
    ("M1B-miniv4-manifest.json", "direct", "M1A", "new-renders"),
    ("M1B-miniv4-manifest.json", "symlink", "M1A", "renders"),
    ("M1B-miniv4-raw.wav", "hardlink", "M1A", "renders"),
])
def test_retry_refuses_a_run_record_that_names_an_accepted_case_file(
        monkeypatch, capsys, tmp_path, rigs, accepted_file, alias, requested, retry_dir):
    out = tmp_path / "renders"
    args = ["--licence-established", GOOD_LICENCE]
    assert rv.main(["--render", "M1B", "--out", str(out), *args]) == rv.OK
    capsys.readouterr()
    wav, manifest = out / "M1B-miniv4-raw.wav", out / "M1B-miniv4-manifest.json"
    before = {p: p.read_bytes() for p in (wav, manifest)}
    target = out / accepted_file
    destination = tmp_path / "run.json"
    if alias == "symlink":
        destination.symlink_to(target)
    elif alias == "hardlink":
        destination.hardlink_to(target)
    else:
        destination = target

    monkeypatch.setattr(FakeRig, "clicks", 4)
    code = rv.main(["--render", requested, "--out", str(tmp_path / retry_dir),
                    "--json", str(destination), *args])
    assert [p.name for p, data in before.items() if p.read_bytes() != data] == []
    assert code == rv.REFUSED
    diagnostic = capsys.readouterr().out
    assert "--json" in diagnostic and accepted_file in diagnostic
    assert len(rigs) == 1  # only the accepted run opened a rig


@pytest.mark.parametrize("accepted_file", ["M1B-miniv4-manifest.json", "M1B-miniv4-raw.wav"])
def test_failed_retry_elsewhere_refuses_a_case_file_hard_linked_as_the_run_record(
        monkeypatch, capsys, tmp_path, rigs, accepted_file):
    """A fresh --out hides the case file from the name checks, so the link count
    has to stop a write that would go through to it."""
    out = tmp_path / "renders"
    args = ["--render", "M1B", "--licence-established", GOOD_LICENCE]
    assert rv.main([*args, "--out", str(out)]) == rv.OK
    before = {p.name: p.read_bytes() for p in case_files(out)}
    record = tmp_path / "run.json"
    record.hardlink_to(out / accepted_file)
    capsys.readouterr()

    monkeypatch.setattr(FakeRig, "clicks", 4)
    code = rv.main([*args, "--out", str(tmp_path / "new-renders"), "--json", str(record)])
    assert {p.name: p.read_bytes() for p in case_files(out)} == before
    assert code == rv.REFUSED
    assert "hard link" in capsys.readouterr().out
    assert len(rigs) == 1  # only the accepted run opened a rig


@pytest.mark.parametrize("clicks", [0, 4])
@pytest.mark.parametrize(("record", "out_name", "make_dir"), [
    ("records", "renders", True),                     # an existing directory
    ("renders", "renders", False),                    # the fresh --out itself
    ("Renders", "renders", False),                    # ... on a case-blind volume
    ("parent", "parent/renders", False),              # an ancestor of --out
    ("renders/M1B-miniv4-raw.wav/run.json", "renders", False),  # under a case file
])
def test_unusable_run_record_path_refuses_before_opening_the_rig(
        monkeypatch, capsys, tmp_path, rigs, record, out_name, make_dir, clicks):
    monkeypatch.setattr(FakeRig, "clicks", clicks)
    if make_dir:
        (tmp_path / record).mkdir()
    code = rv.main(["--render", "M1B", "--licence-established", GOOD_LICENCE,
                    "--out", str(tmp_path / out_name), "--json", str(tmp_path / record)])
    assert code == rv.REFUSED
    assert "--json" in capsys.readouterr().out
    assert rigs == []
    assert [p.name for p in tmp_path.iterdir()] == ([record] if make_dir else [])


def named_group_acl() -> bytes:
    """A POSIX access ACL, in the kernel's xattr layout: owner rw, one named
    group r, nobody else."""
    none = 0xFFFFFFFF
    entries = [(0x01, 6, none), (0x04, 0, none), (0x08, 4, os.getgid() + 1),
               (0x10, 4, none), (0x20, 0, none)]
    return struct.pack("<I", 2) + b"".join(struct.pack("<HHI", *e) for e in entries)


def render_over_record(tmp_path, record) -> int:
    previous = os.umask(0o022)
    try:
        return rv.main(["--render", "M1B", "--licence-established", GOOD_LICENCE,
                        "--out", str(tmp_path / "renders"), "--json", str(record)])
    finally:
        os.umask(previous)


@pytest.mark.parametrize("clicks", [0, 4])
@pytest.mark.parametrize("mode", [0o600, 0o640, 0o664])
def test_updating_a_run_record_keeps_the_file_and_its_permissions(
        monkeypatch, tmp_path, rigs, mode, clicks):
    monkeypatch.setattr(FakeRig, "clicks", clicks)
    record = tmp_path / "run.json"
    record.write_text("x" * 100_000)  # longer than the new record
    record.chmod(mode)
    inode = record.stat().st_ino
    assert render_over_record(tmp_path, record) == (rv.FAIL if clicks else rv.OK)
    assert json.loads(record.read_text())["outcome"] == ("FAIL" if clicks else "PASS")
    assert stat.S_IMODE(record.stat().st_mode) == mode
    # Same inode: whatever access rules the platform hangs on it survive.
    assert record.stat().st_ino == inode


@pytest.mark.skipif(not hasattr(os, "setxattr"), reason="POSIX ACL xattrs are Linux")
@pytest.mark.parametrize("clicks", [0, 4])
def test_updating_a_run_record_keeps_its_acl(monkeypatch, tmp_path, rigs, clicks):
    monkeypatch.setattr(FakeRig, "clicks", clicks)
    record = tmp_path / "run.json"
    record.write_text("{}\n")
    try:
        os.setxattr(record, "system.posix_acl_access", named_group_acl())
    except OSError as why:
        pytest.skip(f"this filesystem takes no ACL: {why}")
    before = os.getxattr(record, "system.posix_acl_access")
    assert render_over_record(tmp_path, record) == (rv.FAIL if clicks else rv.OK)
    assert json.loads(record.read_text())["outcome"] == ("FAIL" if clicks else "PASS")
    assert os.getxattr(record, "system.posix_acl_access") == before


@pytest.mark.parametrize("clicks", [0, 4])
@pytest.mark.parametrize(("file_mode", "dir_mode"), [
    (0o444, 0o755),                                   # write-protected record
    pytest.param(None, 0o555, marks=pytest.mark.skipif(
        os.geteuid() == 0, reason="root can create files in a 0555 directory")),
])
def test_a_run_record_that_cannot_be_replaced_refuses_before_opening_the_rig(
        monkeypatch, capsys, tmp_path, rigs, file_mode, dir_mode, clicks):
    monkeypatch.setattr(FakeRig, "clicks", clicks)
    records = tmp_path / "records"
    records.mkdir()
    record = records / "run.json"
    if file_mode is not None:
        record.write_text("{}\n")
        record.chmod(file_mode)
    records.chmod(dir_mode)
    out = tmp_path / "renders"
    try:
        code = rv.main(["--render", "M1B", "--licence-established", GOOD_LICENCE,
                        "--out", str(out), "--json", str(record)])
    finally:
        records.chmod(0o755)
    assert code == rv.REFUSED
    assert str(record) in capsys.readouterr().out
    assert rigs == []
    assert not out.exists()
    if file_mode is None:
        assert not record.exists()
    else:
        assert record.read_text() == "{}\n"
        assert stat.S_IMODE(record.stat().st_mode) == file_mode


def test_a_writable_record_in_a_read_only_directory_is_updated(tmp_path, rigs):
    records = tmp_path / "records"
    records.mkdir()
    record = records / "run.json"
    record.write_text("{}\n")
    records.chmod(0o555)
    try:
        assert render_over_record(tmp_path, record) == rv.OK
    finally:
        records.chmod(0o755)
    assert json.loads(record.read_text())["outcome"] == "PASS"


def test_the_run_record_goes_where_preflight_checked_even_if_the_link_moves(
        monkeypatch, tmp_path, rig_ready):
    checked, other = tmp_path / "checked.json", tmp_path / "other.json"
    link = tmp_path / "run.json"
    link.symlink_to(checked)
    other.write_text("{}\n")

    class RepointingRig(FakeRig):
        def render_note(self, *a, **k):
            link.unlink(missing_ok=True)
            link.symlink_to(other)
            return super().render_note(*a, **k)

    monkeypatch.setattr(rv, "_Rig", RepointingRig)
    assert rv.main(["--render", "M1B", "--licence-established", GOOD_LICENCE,
                    "--out", str(tmp_path / "renders"), "--json", str(link)]) == rv.OK
    assert json.loads(checked.read_text())["outcome"] == "PASS"
    assert other.read_text() == "{}\n"


@pytest.mark.parametrize("filename", ["M1B-miniv4-manifest.json", "m1b-miniv4-manifest.json"])
def test_run_record_cannot_take_a_case_path_before_its_first_render(tmp_path, rigs, filename):
    out = tmp_path / "renders"
    code = rv.main(["--render", "M1B", "--licence-established", GOOD_LICENCE,
                    "--out", str(out), "--json", str(out / filename)])
    assert not out.exists()
    assert code == rv.REFUSED
    assert rigs == []


def test_run_record_symlink_loop_refuses_before_opening_the_rig(tmp_path, rigs, capsys):
    path = tmp_path / "run.json"
    path.symlink_to(path)
    code = rv.main(["--render", "M1B", "--licence-established", GOOD_LICENCE,
                    "--out", str(tmp_path / "renders"), "--json", str(path)])
    assert code == rv.REFUSED
    assert "--json" in capsys.readouterr().out
    assert rigs == []


def test_a_bad_suite_manifest_is_refused_before_anything(monkeypatch, capsys,
                                                         tmp_path):
    p = tmp_path / "suite.json"
    p.write_text("{}")
    monkeypatch.setattr(rv.rs, "V4_SUITE_MANIFEST", p)
    code = rv.main(["--render", "M1B"])
    assert code == rv.REFUSED


def test_every_suite_case_is_listable_and_carries_render_settings():
    suite = rs.load_v4_suite()
    for c in suite["cases"]:
        assert isinstance(c["phrase_s"], (int, float))
        assert c["render_state"] == "awaiting-render"


@pytest.mark.parametrize("flag", ["--help", "--list"])
def test_help_and_list_run_without_numpy(flag):
    """#1292: the fleet-worker dry run must work on stdlib Python. numpy and
    the render-only modules are blocked in an isolated interpreter, so a
    regression to an eager top-level import fails here."""
    import subprocess
    script = pathlib.Path(rv.__file__).resolve()
    code = (
        "import runpy, sys\n"
        "for m in ('numpy', 'scipy', 'audio_measure', 'dsp', 'refprofile'):\n"
        "    sys.modules[m] = None\n"
        f"sys.argv = [{str(script)!r}, {flag!r}]\n"
        f"runpy.run_path({str(script)!r}, run_name='__main__')\n")
    r = subprocess.run([sys.executable, "-ISB", "-c", code],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    if flag == "--list":
        assert "32 of 32 cases" in r.stdout
    else:
        assert "usage" in r.stdout.lower()


# ===========================================================================
# the shipping adapter against a processor that has DawDreamer's API (#1403)
# ===========================================================================
class _DawProcessor:
    """Exposes ONLY the DawDreamer PluginProcessor methods the adapter may
    use, so a call to a method that class lacks (`add_note`) raises
    AttributeError exactly as on a real host."""

    def __init__(self, log, latency=0):
        self.log, self.latency = log, latency

    def clear_midi(self):
        self.log.append(("clear_midi",))

    def add_midi_note(self, note, velocity, start, duration):
        self.log.append(("add_midi_note", note, velocity, start, duration))

    def get_latency_samples(self):
        return self.latency


class _DawEngine:
    def __init__(self, log, audio):
        self.log, self.audio = log, audio

    def render(self, seconds):
        self.log.append(("render", seconds))

    def get_audio(self):
        self.log.append(("get_audio",))
        return self.audio


def _shipping_rig(log, audio, latency=0):
    rig = rv._Rig.__new__(rv._Rig)
    rig.p = _DawProcessor(log, latency)
    rig.eng = _DawEngine(log, audio)
    return rig


def test_render_note_dispatches_midi_through_the_daw_api_in_order():
    log = []
    audio = np.vstack([np.arange(100.0), -np.arange(100.0)]).astype(np.float32)
    rig = _shipping_rig(log, audio, latency=10)
    y = rig.render_note(64, 0.5, velocity=90, note_at=0.03)
    assert log == [("clear_midi",), ("add_midi_note", 64, 90, 0.03, 0.5),
                   ("render", 0.5), ("get_audio",)]
    # first channel only, host latency removed
    assert np.array_equal(y, np.arange(10.0, 100.0))


def test_render_note_refuses_a_non_finite_host_buffer():
    audio = np.zeros((2, 50), dtype=np.float32)
    audio[0, 7] = np.nan
    rig = _shipping_rig([], audio)
    with pytest.raises(audio_measure.NonFiniteAudio, match=r"\(1 NaN, 0 Inf; first at index 7\)"):
        rig.render_note(60, 0.1, 100)


def test_the_old_method_name_fails_at_note_dispatch():
    """Injected-bug control: a processor that offers only `add_note` (the
    pre-#1403 call) must NOT satisfy the adapter."""
    log = []
    rig = _shipping_rig(log, np.ones((2, 10), dtype=np.float32))
    rig.p = types.SimpleNamespace(
        clear_midi=rig.p.clear_midi,
        add_note=lambda *args: log.append(("add_note", *args)),
        get_latency_samples=rig.p.get_latency_samples,
    )
    with pytest.raises(AttributeError) as exc:
        rig.render_note(60, 0.1, 100)
    assert exc.value.name == "add_midi_note"
    assert log == [("clear_midi",)]


# ===========================================================================
# the declared case velocity is the one sent (#2394)
# ===========================================================================
#: The real loader, bound before any test patches `rs.load_v4_suite`.
_LOAD_V4_SUITE = rs.load_v4_suite


def suite_with_m1b_velocity(monkeypatch, tmp_path, velocity) -> None:
    """Point the CLI's suite loader at a COPY of the checked-in suite in which
    only M1B's velocity differs, loaded through the real `load_v4_suite(path)`.
    `load_v4_suite`'s default path binds at definition, so `main()` reaches
    the copy only through `rs.load_v4_suite` itself."""
    suite = _LOAD_V4_SUITE()
    next(c for c in suite["cases"] if c["case_id"] == "M1B")["velocity"] = velocity
    p = tmp_path / "suite.json"
    p.write_text(json.dumps(suite))
    monkeypatch.setattr(rs, "load_v4_suite", lambda: _LOAD_V4_SUITE(p))


class _NoteEngine(_DawEngine):
    """Answers each render with a sine at the pitch and a level set by the
    LAST note the processor was given, read off the shared log, so the audio
    depends on the velocity that was actually dispatched."""

    def __init__(self, log):
        super().__init__(log, None)

    def make_plugin_processor(self, name, path):
        return _DawProcessor(self.log)

    def load_graph(self, graph):
        self.log.append(("load_graph", graph))

    def get_audio(self):
        self.log.append(("get_audio",))
        _, note, velocity, _, _ = next(e for e in reversed(self.log)
                                       if e[0] == "add_midi_note")
        seconds = next(e[1] for e in reversed(self.log) if e[0] == "render")
        t = np.arange(int(seconds * SR)) / SR
        return (velocity / 127.0 * 0.5
                * np.sin(2 * np.pi * dsp.note_hz(note) * t)).reshape(1, -1)


def install_daw_engine(monkeypatch, engine) -> None:
    fake = types.ModuleType("dawdreamer")
    fake.RenderEngine = lambda sr, block: engine
    monkeypatch.setitem(sys.modules, "dawdreamer", fake)


def real_rig_over_fake_host(monkeypatch, log) -> None:
    """Exercise the real adapter and record each MIDI call at the processor."""
    install_daw_engine(monkeypatch, _NoteEngine(log))
    fake_identity(monkeypatch)


M1B_ARGV = ["--render", "M1B", "--licence-established", GOOD_LICENCE]


def midi_notes(log) -> list:
    """Every `add_midi_note` the host received, without the method name."""
    return [e[1:] for e in log if e[0] == "add_midi_note"]


@pytest.mark.parametrize("replace_at", ["never", "load", "calibration"])
def test_case_manifests_identify_the_executable_opened_by_the_host(
        monkeypatch, tmp_path, capsys, replace_at):
    bundle = declared_bundle(tmp_path, {"Mini V4": b"executable A"})
    executable = bundle / "Contents" / "MacOS" / "Mini V4"
    replacement = tmp_path / "replacement"
    replacement.write_bytes(b"executable B")
    monkeypatch.setattr(rv, "PATH_MINIV4", str(bundle))

    class Engine(_NoteEngine):
        def make_plugin_processor(self, name, path):
            self.loaded = (pathlib.Path(path) / "Contents/MacOS/Mini V4").read_bytes()
            if replace_at == "load":
                replacement.replace(executable)
            return super().make_plugin_processor(name, path)

        def render(self, seconds):
            if replace_at == "calibration" and len(midi_notes(self.log)) == 1:
                replacement.replace(executable)
            super().render(seconds)

    log = []
    engine = Engine(log)
    install_daw_engine(monkeypatch, engine)
    hashed = []
    file_sha256 = refprofile.file_sha256

    def count_hash(path):
        hashed.append(path)
        return file_sha256(path)

    monkeypatch.setattr(refprofile, "file_sha256", count_hash)
    out = tmp_path / "renders"
    code = rv.main([*M1B_ARGV, "--render", "M1C", "--out", str(out)])
    assert engine.loaded == b"executable A"
    assert executable.read_bytes() == (engine.loaded if replace_at == "never" else b"executable B")
    if replace_at == "load":
        assert code == rv.REFUSED
        assert "identity" in capsys.readouterr().out
        assert midi_notes(log) == []
        assert not any(event[0] == "render" for event in log)
        assert case_files(out) == []
    else:
        assert code == rv.OK, capsys.readouterr().out
        expected_hash = hashlib.sha256(engine.loaded).hexdigest()
        for cid in ("M1B", "M1C"):
            record = json.loads((out / f"{cid}-miniv4-manifest.json").read_text())
            assert record["environment"]["plugin"]["binary_sha256"] == expected_hash
            assert (out / record["audio"]["file"]).is_file()
    assert hashed == [executable, executable]


def require_velocity_sent(log, rec, velocity) -> None:
    """The check the controls share: M1B's note-on reached the host at
    `velocity`, and the manifest published beside its WAV names the same
    value. Calibration is the suite's own stimulus, untouched by the table."""
    assert midi_notes(log)[0] == (rv.CAL_NOTE, rv.CAL_VELOCITY, 0.02, rv.CAL_RENDER_S)
    assert midi_notes(log)[1] == (24, velocity, 0.02, 8.0)
    assert rec["case_spec"]["velocity"] == velocity


@pytest.mark.parametrize("velocity", [100, 37])
def test_the_declared_case_velocity_is_the_one_sent_to_the_host(
        monkeypatch, capsys, tmp_path, velocity):
    """100 is the checked-in table -- the control that always passed. 37 is
    the value the rig's shared default used to override: both must reach
    `add_midi_note` AND the manifest, with calibration still at 100."""
    suite_with_m1b_velocity(monkeypatch, tmp_path, velocity)
    log = []
    real_rig_over_fake_host(monkeypatch, log)
    out = tmp_path / "renders"
    code = rv.main([*M1B_ARGV, "--out", str(out)])
    assert code == rv.OK, capsys.readouterr().out
    rec = json.loads((out / "M1B-miniv4-manifest.json").read_text())
    require_velocity_sent(log, rec, velocity)


@pytest.mark.parametrize("velocity", [
    0, 128, 256, -1,            # outside 1-127; 0 is a MIDI note-off
    True, False,                # JSON booleans
    100.0, 37.5,                # not JSON integers
    "100", None,                # a string; JSON null
], ids=["zero", "128", "256", "negative", "true", "false",
        "100.0", "37.5", "string", "null"])
def test_a_malformed_case_velocity_is_refused_before_dispatch_or_publication(
        monkeypatch, capsys, tmp_path, velocity):
    """Every value here passes the suite loader, which checks that each key
    is present and not what it holds. The renderer must refuse the case
    before a note-on reaches the host and before a file is written."""
    suite_with_m1b_velocity(monkeypatch, tmp_path, velocity)
    log = []
    real_rig_over_fake_host(monkeypatch, log)
    out = tmp_path / "renders"
    code = rv.main([*M1B_ARGV, "--out", str(out)])
    assert code == rv.REFUSED
    assert "velocity" in capsys.readouterr().out
    # The calibration note sounded; no case note reached the host...
    assert midi_notes(log) == [(rv.CAL_NOTE, rv.CAL_VELOCITY, 0.02, rv.CAL_RENDER_S)]
    # ...and nothing was published.
    assert not out.exists()


def test_the_velocity_control_goes_red_when_the_old_constant_returns(
        monkeypatch, tmp_path):
    """Injected-bug control: restore the pre-#2394 call -- the case dispatch
    sends the rig's shared constant instead of the declared velocity -- and
    the CLI still prints PASS with a manifest that says 37. Only the MIDI log
    sees the difference, so `require_velocity_sent` must go red."""
    suite_with_m1b_velocity(monkeypatch, tmp_path, 37)
    log = []
    real_rig_over_fake_host(monkeypatch, log)
    shipped = rv._Rig.render_note
    monkeypatch.setattr(rv._Rig, "render_note",
                        lambda self, note, seconds, velocity, note_at=0.02:
                        shipped(self, note, seconds, rv.CAL_VELOCITY, note_at))
    out = tmp_path / "renders"
    assert rv.main([*M1B_ARGV, "--out", str(out)]) == rv.OK  # the defect: PASS (0)
    rec = json.loads((out / "M1B-miniv4-manifest.json").read_text())
    assert rec["case_spec"]["velocity"] == 37                 # the record says 37...
    assert midi_notes(log)[1] == (24, rv.CAL_VELOCITY, 0.02, 8.0)  # ...the host got 100
    with pytest.raises(AssertionError):
        require_velocity_sent(log, rec, 37)
