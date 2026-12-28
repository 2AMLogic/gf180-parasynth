import hashlib
import json
import os
import pathlib
import re
import subprocess
from tempfile import TemporaryDirectory

import pytest

import score_m5a_i2s as scorer
from score_m5a_i2s import validate_integration_report

_HASH = "a" * 64
VERIFIED_LINE = "path verified from SPI pins through the production voice and I2S pins"


def _schedule_record(case_id, wav_sha256):
    manifest_sha256 = hashlib.sha256(scorer.m5a.MANIFESTS[case_id].read_bytes()).hexdigest()
    return (f"verify_synth_top: {case_id} absolute schedule verified for manifest sha256 "
            f"{manifest_sha256} and WAV sha256 {wav_sha256}")


def _committed_files_containing(root: pathlib.Path, *match: str) -> list[str]:
    """Every tracked file under docs/ and fpga/reports holding `match`, each
    by its real name.  NUL-delimited (#2250): without `-z`, `git grep -l`
    prints a path with a space as it is and C-quotes one with a quote, a tab,
    a newline or a non-ASCII byte, and `str.split()` returned `docs/a` and
    `b.py` for `docs/a b.py` -- the run left the set, two names that are not
    files took its place, and `read_text` raised on the first of them.  A
    reader that is wrong only on a name the tree does not hold today passes
    every test written against the tree;
    `tools/test_git_path_lists_diff_grep.py` builds one."""
    raw = subprocess.run(["git", "grep", "-lz", *match, "--", "docs", "fpga/reports"],
                         cwd=root, capture_output=True, check=True).stdout
    return [os.fsdecode(rel) for rel in raw.split(b"\0") if rel]


def _report(detail="27.2 s phrase and complete release", config="selected 2x saw + causal 2x filter candidate"):
    return "\n".join(("verify_synth_top: " + detail,
                      "verify_synth_top: " + config,
                      "verify_synth_top: M5A controls: pulse=pulse29; effective pulse=pulse479 (47.90% duty); saw cutoff=20000 Hz; saw volume correction=-0.45428 dB",
                      "verify_synth_top: selected 2x path; compile defines: VOICE_OSC_2X, VOICE_FILTER_2X",
                      "verify_synth_top: PASS -- decoded I2S periods match",
                      "verify_synth_top: M5A path verified from SPI pins through the production voice and I2S pins",
                      "verify_synth_top: simulator backend verilator",
                      f"verify_synth_top: decoded I2S WAV sha256 {_HASH}",
                      _schedule_record("M5A", _HASH)))


def test_accepts_only_complete_filter_candidate_integration_report():
    controls = validate_integration_report(_report(), _HASH, pulse_shape="pulse29",
                                           saw_cutoff_hz=20_000,
                                           saw_volume_correction_db=-0.45428)
    assert controls["pulse_control_label"] == "pulse29"
    assert controls["pulse_effective_waveform"] == "pulse479"
    assert controls["pulse_effective_duty_percent"] == pytest.approx(47.9, abs=0.01)


@pytest.mark.parametrize("text", [
    _report(detail="smoke: envelope completion not claimed"),
    _report(config="selected 2x saw candidate"),
    "PASS -- unrelated simulator output",
])
def test_rejects_smoke_or_unrelated_report(text):
    with pytest.raises(ValueError, match="full filter-candidate"):
        validate_integration_report(text, _HASH)


def test_refuses_report_bound_to_a_different_wav():
    with pytest.raises(ValueError, match="does not bind"):
        validate_integration_report(_report(), "b" * 64)


def test_refuses_report_with_different_sound_controls():
    with pytest.raises(ValueError, match="cutoff"):
        validate_integration_report(_report(), _HASH, saw_cutoff_hz=14_073)


def test_refuses_report_without_filter2x_duty_mapping():
    text = _report().replace("VOICE_FILTER_2X", "VOICE_FILTER_1X")
    with pytest.raises(ValueError, match="VOICE_FILTER_2X"):
        validate_integration_report(text, _HASH)


def test_refuses_inconsistent_control_and_effective_pulse_metadata():
    text = _report().replace("pulse479 (47.90% duty)", "pulse29 (29.00% duty)")
    with pytest.raises(ValueError, match="effective pulse"):
        validate_integration_report(text, _HASH)


def test_filter2x_rtl_duty_encoding_matches_reported_effective_waveform():
    source = (scorer.ROOT / "rtl-sketch/voice_dp.v").read_text()
    match = re.search(
        r"`ifdef VOICE_FILTER_2X\s+localparam \[23:0\] DUTY_WIDE = 24'd(\d+)",
        source)
    assert match, "selected RTL must declare its VOICE_FILTER_2X pulse-width encoding"
    assert int(match.group(1)) == scorer.vf.DUTY["pulse479"]
    assert 100 * int(match.group(1)) / scorer.vf.CYCLE == pytest.approx(47.9, abs=0.001)


def test_case_and_pulse_configuration_must_match_requested_measurement():
    text = _report().replace(_schedule_record("M5A", _HASH), _schedule_record("M5B", _HASH))
    text = text.replace("M5A", "M5B").replace(
        "VOICE_FILTER_2X", "VOICE_FILTER_2X, VOICE_PULSE_2X")
    controls = validate_integration_report(text, _HASH, case_id="M5B", pulse_2x=True)
    assert controls["oscillator_pulse_oversample_2x"] is True
    with pytest.raises(ValueError, match="full filter-candidate"):
        validate_integration_report(text, _HASH, case_id="M5A", pulse_2x=True)
    with pytest.raises(ValueError, match="pulse 2x"):
        validate_integration_report(_report(), _HASH, pulse_2x=True)
    with pytest.raises(ValueError, match="mutation"):
        validate_integration_report(text + "\nINJECT_BUG_VOICE_PULSE2X_OFF", _HASH,
                                    case_id="M5B", pulse_2x=True)


# ---- one transcript gate for every SPI-to-I2S scorer (#1556) ----------------

def _before_the_verdict(report, line):
    """`line` where the bench prints it: before the run's final verdict."""
    return report.replace("verify_synth_top: PASS --",
                          line + "\nverify_synth_top: PASS --", 1)


@pytest.mark.parametrize("text,offending", [
    # #1376: the bench states the surplus register writes with FAIL -- and, the
    # wire matching, still ends the run with PASS --
    (_before_the_verdict(_report(), "verify_synth_top: FAIL -- 68 writes reached the "
                                    "register port, 67 were sent"), "FAIL --"),
    (_report() + "\nverify_synth_top: REFUSED -- partial run", "REFUSED"),
    (_report() + "\nverify_synth_top: REFUSED: partial run", "REFUSED"),
    (_report() + "\nverify_m5a_filter2x_i2s: NO-VERDICT -- full RTL phrase timed out",
     "NO-VERDICT"),
])
def test_refuses_a_pass_beside_a_forbidden_outcome(text, offending):
    with pytest.raises(ValueError, match="not a clean PASS") as caught:
        validate_integration_report(text, _HASH)
    assert offending in str(caught.value)


def test_refuses_a_transcript_that_never_said_pass():
    text = _report().replace("verify_synth_top: PASS -- decoded I2S periods match\n", "")
    with pytest.raises(ValueError, match="not a clean PASS"):
        validate_integration_report(text, _HASH)


def test_a_schedule_pass_cannot_stand_in_for_the_final_i2s_pass():
    text = _report().replace(
        "verify_synth_top: PASS -- decoded I2S periods match",
        "verify_synth_top: M5A schedule (absolute) against the manifest's timing map: "
        "PASS -- GATE_ON offsets [0, 0, 0, 0], GATE_OFF offsets [0, 0, 0, 0] frames (permitted 0)")
    with pytest.raises(ValueError, match="no PASS -- line"):
        validate_integration_report(text, _HASH)


def test_a_mutation_run_is_named_before_the_run_is_even_recognised():
    with pytest.raises(ValueError, match="^mutation runs cannot provide sound evidence$"):
        validate_integration_report("verify_synth_top: INJECT_BUG_SPI_ADDR7; no M5A tokens\n",
                                    _HASH)


@pytest.mark.parametrize("backend", ["simulator backend magic", "simulator backend"])
def test_the_validator_itself_refuses_an_unnamed_simulator_backend(backend):
    """The backend used to be looked for in `main()` only, so the validator
    accepted a transcript that named no simulator this repository knows."""
    text = _report().replace("verify_synth_top: simulator backend verilator",
                             f"verify_synth_top: {backend}")
    with pytest.raises(ValueError, match="simulator backend"):
        validate_integration_report(text, _HASH)


@pytest.mark.parametrize("simulator", ["verilator", "iverilog"])
def test_the_validator_returns_the_simulator_the_transcript_names(simulator):
    controls = validate_integration_report(
        _report().replace("simulator backend verilator", f"simulator backend {simulator}"),
        _HASH)
    assert controls["simulator"] == simulator


def test_main_refuses_a_surplus_write_transcript_before_measuring_anything(
        tmp_path, monkeypatch, capsys):
    """START RED (#1376), on the path that ships. `FAIL --` for writes that
    reached the register port but were never sent, then `PASS --`: this
    transcript used to pass the validator and reach `m5a.measure`, and a board
    row came out the other side."""
    def measured(**_):
        raise AssertionError("the scorer measured audio described by a transcript "
                             "it had to refuse")
    monkeypatch.setattr(scorer.m5a, "measure", measured)
    wav = tmp_path / "phrase.wav"
    wav.write_bytes(b"never read: the transcript is refused first")
    report = tmp_path / "report.txt"
    report.write_text(_before_the_verdict(
        _report().replace(_HASH, hashlib.sha256(wav.read_bytes()).hexdigest()),
        "verify_synth_top: FAIL -- 68 writes reached the register port, 67 were sent"))
    out = tmp_path / "M5A.json"
    assert scorer.main(["--wav", str(wav), "--verification", str(report),
                        "--out", str(out)]) == 2
    assert "REFUSED -- the report is not a clean PASS" in capsys.readouterr().out
    assert not out.exists()


def test_main_refuses_the_archived_wav_and_its_actual_transcript(tmp_path, monkeypatch, capsys):
    def measured(**_):
        pytest.fail("archived legacy timing reached the measurement")

    monkeypatch.setattr(scorer.m5a, "measure", measured)
    base = scorer.m5a.MANIFEST.parent
    wav = base / "saw-cutoff-20khz-i2s.wav"
    report = base / "saw-cutoff-20khz-i2s.txt"
    assert hashlib.sha256(wav.read_bytes()).hexdigest() in report.read_text()
    out = tmp_path / "M5A.json"
    assert scorer.main(["--wav", str(wav), "--verification", str(report),
                        "--out", str(out)]) == 2
    assert "REFUSED -- report lacks a verified absolute M5A schedule" in capsys.readouterr().out
    assert not out.exists()


@pytest.mark.parametrize("newline", [b"\n", b"\r\n"], ids=["LF", "CRLF"])
def test_scorer_accepts_logical_lines_and_hashes_the_original_transcript(tmp_path, newline):
    wav = scorer.m5a.MANIFEST.parent / "saw-cutoff-20khz-i2s.wav"
    reference_sha = json.loads(scorer.m5a.MANIFEST.read_text())["audio"]["sha256"]
    text = _report().replace(_HASH, hashlib.sha256(wav.read_bytes()).hexdigest())
    text += f"\nverify_synth_top: reference sha256 {reference_sha}\n"
    payload = text.encode().replace(b"\n", newline)
    report = tmp_path / "report.txt"
    report.write_bytes(payload)
    out = tmp_path / "score.json"
    builds = scorer.ROOT / "build"
    builds.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=builds) as output_dir:
        audio = pathlib.Path(output_dir) / "scored.wav"
        assert scorer.main(["--wav", str(wav), "--verification", str(report),
                            "--out", str(out), "--audio", str(audio)]) == 0

    record = json.loads(out.read_text())
    digest = hashlib.sha256(payload).hexdigest()
    assert record["diagnostics"]["spi_i2s_report_sha256"] == digest
    assert record["provenance"]["inputs"]["verification:SPI-I2S"] == "sha256:" + digest


@pytest.mark.parametrize("replace", [False, True], ids=["clean", "replaced"])
def test_verifier_does_not_attest_a_wav_replaced_after_publish(tmp_path, monkeypatch, capsys, replace):
    import builtins

    import numpy as np

    monkeypatch.syspath_prepend(str(scorer.ROOT / "rtl-sketch"))
    import verify_synth_top as top

    source = scorer.m5a.MANIFEST.parent / "saw-cutoff-20khz-i2s.wav"
    receipt = scorer.ROOT / "docs/scorecard/m5-schedule-372/m5a-absolute"
    pin_log = receipt / "top_wrs_VOICE_OSC_2X.txt"
    wire, core = tmp_path / "wire.txt", tmp_path / "core.txt"
    wire.write_text("0 123 123 32 32\n")
    core.write_text("0 123\n")
    sim = {"top_selection": "synth_top", "sources": top.resolve_sources(None), "wrs": pin_log, "i2s": wire, "samp": core,
           "report": ["datapath busy at a tick: 0; overrun 0; overflow 0",
                      "sample strobed in 1 frames, MISSING in 0, worst strobe cycle 100"]}
    monkeypatch.setattr(top, "simulate", lambda *_args, **_kw: sim)
    sample = np.array([123])
    zero = np.array([0])
    model = {"i2s": sample, "sample": sample, "dmix": zero, "body": zero, "route": zero}
    monkeypatch.setattr(top.stm.SynthTopModel, "run", lambda *_args: model)

    wav = tmp_path / "current.wav"
    swap = tmp_path / "swap.wav"
    swap.write_bytes(source.read_bytes())
    published = []

    def swap_at_publication(message):
        if message == f"verify_synth_top: decoded I2S WAV written to {wav}":
            published.append(hashlib.sha256(wav.read_bytes()).hexdigest())
            if replace:
                swap.replace(wav)
        builtins.print(message)

    monkeypatch.setattr(top, "print", swap_at_publication, raising=False)
    assert top.main(["--m5a", "--filter2x", "--frames", "1", "--outdir", str(tmp_path),
                     "--wav-out", str(wav)]) == 0
    transcript = capsys.readouterr().out
    # The producer's real output, read by the parser the scorers share.
    assert scorer.i2s_transcript.record_counts(transcript)["simulator backend declaration"] == 1
    assert "verify_synth_top: top selection asked for synth_top " in transcript
    report = tmp_path / "report.txt"
    report.write_text(transcript)
    assert len(published) == 1
    if replace:
        assert wav.read_bytes() == source.read_bytes()
    builds = scorer.ROOT / "build"
    builds.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=builds) as output_dir:
        out = tmp_path / "M5A.json"
        audio = pathlib.Path(output_dir) / "scored.wav"
        assert scorer.main(["--wav", str(wav), "--verification", str(report),
                            "--out", str(out), "--audio", str(audio)]) == 2
        assert not audio.exists() and not out.exists()
    assert _schedule_record("M5A", published[0]) in transcript
    diagnostic = capsys.readouterr().out
    assert ("does not bind" if replace else "WAV is short") in diagnostic


@pytest.mark.parametrize("replacement_target", ["candidate", "scored"])
def test_scorer_binds_the_bytes_it_measures_and_publishes(
        tmp_path, monkeypatch, replacement_target):
    archive = scorer.m5a.MANIFEST.parent
    source = archive / "saw-cutoff-20khz-i2s.wav"
    candidate = tmp_path / "candidate.wav"
    candidate.write_bytes(source.read_bytes())
    source_sha = hashlib.sha256(candidate.read_bytes()).hexdigest()
    reference_sha = json.loads(scorer.m5a.MANIFEST.read_text())["audio"]["sha256"]
    report = tmp_path / "report.txt"
    report.write_text(_report().replace(_HASH, source_sha)
                      + f"\nverify_synth_top: reference sha256 {reference_sha}\n")
    out = tmp_path / "score.json"
    builds = scorer.ROOT / "build"
    builds.mkdir(exist_ok=True)
    load_reference = scorer.m5a.load_reference
    measure = scorer.m5a.measure

    with TemporaryDirectory(dir=builds) as output_dir:
        audio = pathlib.Path(output_dir) / "scored.wav"
        replaced = candidate if replacement_target == "candidate" else audio
        swap = replaced.with_suffix(".replacement")
        swap.write_bytes(b"replacement")

        def load_and_swap(*args, **kwargs):
            swap.replace(candidate)
            return load_reference(*args, **kwargs)

        def measure_and_swap(**kwargs):
            result = measure(**kwargs)
            swap.replace(audio)
            return result

        if replacement_target == "candidate":
            monkeypatch.setattr(scorer.m5a, "load_reference", load_and_swap)
        else:
            monkeypatch.setattr(scorer.m5a, "measure", measure_and_swap)
        assert scorer.main(["--wav", str(candidate), "--verification", str(report),
                            "--out", str(out), "--audio", str(audio)]) == 0
        assert replaced.read_bytes() == b"replacement"

    record = json.loads(out.read_text())
    expected = hashlib.sha256((archive / "saw-cutoff-20khz-scored.wav").read_bytes()).hexdigest()
    assert record["diagnostics"]["decoded_i2s_sha256"] == source_sha
    assert record["diagnostics"]["scored_audio_artifact_sha256"] == expected
    assert record["provenance"]["config"]["scored_audio_artifact_sha256"] == expected


@pytest.mark.parametrize("change,reason", [
    (lambda record: record.replace(f"and WAV sha256 {_HASH}", f"and WAV sha256 {'b' * 64}"),
     "schedule is bound to a different decoded I2S WAV"),
    (lambda record: re.sub(r"(?<=manifest sha256 )[0-9a-f]{64}", "b" * 64, record),
     "schedule is bound to a different timing manifest"),
    (lambda record: record.replace("M5A", "M5B"), "lacks a verified absolute M5A schedule"),
    (lambda record: record + "\n" + record, "lacks a verified absolute M5A schedule"),
    (lambda record: record + "\r\n" + record, "lacks a verified absolute M5A schedule"),
    (lambda record: "verify_synth_top: WAV written to /tmp/" + record,
     "lacks a verified absolute M5A schedule"),
])
def test_absolute_schedule_evidence_must_match_the_case_wav_and_manifest(change, reason):
    record = _schedule_record("M5A", _HASH)
    with pytest.raises(ValueError, match=reason):
        validate_integration_report(_report().replace(record, change(record)), _HASH)


def test_committed_m5_run_transcripts_without_schedule_evidence_are_stale():
    """An archived transcript must clear the original capture checks before
    reaching the new absolute-schedule gate."""
    root = pathlib.Path(scorer.ROOT)
    listed = _committed_files_containing(root, "-F", VERIFIED_LINE)
    bound = []
    for rel in listed:
        text = (root / rel).read_text()
        digest = re.search(r"decoded I2S WAV sha256 ([0-9a-f]{64})", text)
        controls_line = re.search(r"verify_synth_top: (M5[AB]) controls:", text)
        single_run = (
            scorer.i2s_transcript.record_counts(text)["simulator backend declaration"] == 1
            and not text.lstrip().startswith(("{", "["))
        )
        if not (digest and controls_line and single_run) or "INJECT_BUG_" in text:
            continue
        bound.append(rel)
        if " absolute schedule verified for manifest sha256 " in text:
            validate_integration_report(text, digest.group(1), case_id=controls_line.group(1))
        else:
            with pytest.raises(ValueError, match="lacks a verified absolute"):
                validate_integration_report(text, digest.group(1), case_id=controls_line.group(1))
    assert len(bound) >= 16, bound


def test_measurement_sources_hash_the_transcript_gate():
    """Mirror of #1208: the module this scorer calls to validate transcripts
    must be in its own hashed sources, derived from the import rather than a
    literal so a future extraction cannot silently fall outside
    `measurement_source_sha256`."""
    helper = "tools/" + pathlib.Path(scorer.i2s_transcript.__file__).name
    assert helper in scorer.MEASUREMENT_SOURCES
    root = pathlib.Path(scorer.ROOT)
    missing = [rel for rel in scorer.MEASUREMENT_SOURCES if not (root / rel).is_file()]
    assert missing == []


# ---- one capture in the file, not two (#1562) -------------------------------

TWO_RUNS = ("ambiguous transcript: it holds 2 simulator backend declarations, "
            "2 PASS verdicts, 2 decoded I2S WAV digests, and one run prints one of each")
WITHOUT_A_BACKEND = ("ambiguous transcript: it holds 2 PASS verdicts, "
                     "2 decoded I2S WAV digests, and one run prints one of each")
#: the two controls of #1562's own reproduction
_A = dict(sha="a" * 64, cutoff_hz=14_073, correction_db=-0.45428)
_B = dict(sha="b" * 64, cutoff_hz=20_000, correction_db=5.22576)


def _capture(*, sha, cutoff_hz, correction_db, simulator="verilator"):
    """One clean M5A capture, with its own controls, WAV and simulator."""
    report = (_report()
              .replace("saw cutoff=20000 Hz", f"saw cutoff={cutoff_hz} Hz")
              .replace("saw volume correction=-0.45428 dB",
                       f"saw volume correction={correction_db:+.5f} dB")
              .replace(_HASH, sha)
              .replace("simulator backend verilator", f"simulator backend {simulator}"))
    assert f"verify_synth_top: decoded I2S WAV sha256 {sha}" in report
    return report + "\n"


def _without_backend(report):
    stripped = "".join(line for line in report.splitlines(keepends=True)
                       if not line.startswith("verify_synth_top: simulator backend"))
    assert stripped != report
    return stripped


def test_two_clean_runs_in_one_file_are_refused_rather_than_paired():
    """START RED (#1562). Offered the second run's WAV, the validator used to
    return the FIRST run's controls."""
    a, b = _capture(**_A), _capture(**_B)
    assert validate_integration_report(a, _A["sha"])["saw_cutoff_hz"] == 14_073
    assert validate_integration_report(b, _B["sha"])["saw_cutoff_hz"] == 20_000
    other = _capture(**{**_B, "simulator": "iverilog"})
    for second, reason in ((b, TWO_RUNS), (other, TWO_RUNS),
                           (_without_backend(b), WITHOUT_A_BACKEND)):
        with pytest.raises(ValueError) as caught:
            validate_integration_report(a + second, _B["sha"])
        assert str(caught.value) == reason


def test_main_refuses_a_two_run_transcript_before_measuring_anything(
        tmp_path, monkeypatch, capsys):
    """START RED (#1562), on the path that ships: this transcript used to pass
    the validator and reach `m5a.measure`, which scored the offered WAV under
    the first run's controls."""
    def measured(**_):
        raise AssertionError("the scorer measured audio described by a transcript "
                             "it had to refuse")
    monkeypatch.setattr(scorer.m5a, "measure", measured)
    wav = tmp_path / "phrase.wav"
    wav.write_bytes(b"never read: the transcript is refused first")
    report = tmp_path / "report.txt"
    report.write_text(_capture(**_A) + _capture(
        **{**_B, "sha": hashlib.sha256(wav.read_bytes()).hexdigest()}))
    out = tmp_path / "M5A.json"
    assert scorer.main(["--wav", str(wav), "--verification", str(report),
                        "--out", str(out)]) == 2
    assert "REFUSED -- ambiguous transcript" in capsys.readouterr().out
    assert not out.exists()


def test_two_committed_m5a_captures_score_alone_and_refuse_concatenated():
    """Real board output: the two captures #1562 was filed on, replayed as the
    issue's table has them. Each alone returns the controls it printed; offered
    the second run's WAV, the concatenation used to return the first run's."""
    base = scorer.ROOT / "docs/scorecard/m5-artifacts-333"
    a = (base / "repro/rtl-M5A.txt").read_text()
    b = (base / "saw-drive/confirm/M5A.txt").read_text()
    sha_a = re.search(r"decoded I2S WAV sha256 ([0-9a-f]{64})", a).group(1)
    sha_b = re.search(r"decoded I2S WAV sha256 ([0-9a-f]{64})", b).group(1)
    assert sha_a != sha_b
    # Supply test-only schedule records when checking each capture's other
    # controls. The archived transcripts themselves are refused as stale.
    alone_a = validate_integration_report(a + "\n" + _schedule_record("M5A", sha_a), sha_a)
    alone_b = validate_integration_report(b + "\n" + _schedule_record("M5A", sha_b), sha_b)
    assert alone_a["saw_volume_correction_db"] == pytest.approx(-0.45428, abs=1e-5)
    assert alone_b["saw_volume_correction_db"] == pytest.approx(5.22576, abs=1e-5)
    for text, reason in ((a + b, TWO_RUNS), (a + _without_backend(b), WITHOUT_A_BACKEND)):
        with pytest.raises(ValueError) as caught:
            validate_integration_report(text, sha_b)
        assert str(caught.value) == reason


@pytest.mark.parametrize("wav_path", [
    "/tmp/verify_synth_top: PASS --.wav",
    "/tmp/verify_synth_top: simulator backend verilator.wav",
    "/tmp/verify_synth_top: decoded I2S WAV sha256 "
    "d64c9a864f592e8387a8228f21c314aefc28c8e07bf8aca8a36d3110d3a4b494.wav",
])
def test_committed_m5a_capture_accepts_marker_text_in_the_printed_wav_path(wav_path):
    """START RED: `--wav-out` is printed verbatim by verify_synth_top.py; a
    single clean run must not be refused solely because its WAV path contains
    one of the counted record prefixes."""
    path = scorer.ROOT / "docs/scorecard/m5-artifacts-333/repro/rtl-M5A.txt"
    text = path.read_text()
    sha = re.search(r"decoded I2S WAV sha256 ([0-9a-f]{64})", text).group(1)
    replaced = text.replace("build/repro/rtl-M5A/M5A-i2s.wav", wav_path)
    assert replaced != text
    controls = validate_integration_report(replaced + "\n" + _schedule_record("M5A", sha), sha)
    assert controls["simulator"] == "verilator"
    assert controls["saw_volume_correction_db"] == pytest.approx(-0.45428, abs=1e-5)


@pytest.mark.parametrize("line", [
    "verify_synth_top: top selection asked for synth_top_voice (the voice alone)",
    "verify_synth_top: top selection synth_top_voice, the voice alone, strobe cycle 9 of 256",
    "verify_synth_top: selected 2x path; compile defines: VOICE_OSC_2X, VOICE_ONLY",
])
def test_a_voice_only_transcript_cannot_score_the_joined_design(line):
    text = "verify_synth_top: PASS -- x\nverify_synth_top: simulator backend verilator\n"
    assert scorer.i2s_transcript.validate_clean_pass(text) == "verilator"
    with pytest.raises(ValueError, match="voice-only"):
        scorer.i2s_transcript.validate_clean_pass(text + line + "\n")
