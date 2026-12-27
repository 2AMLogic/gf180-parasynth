"""`validate_clean_pass`: the one transcript gate every SPI-to-I2S scorer uses.

Rule 1 (docs/verification-rules.md): these were first run against a stub with
the right signature and no behaviour, which answered `"verilator"` for every
input. Every refusal below was RED against it and every acceptance GREEN --
the shape a gate's tests must have before the gate exists.

The tests in the last section are not fixture tests.
They run the gate over files the repository has actually committed -- real
board output -- and read the bench's own print sites, because a gate that
refuses the runs it was written for is worse than no gate (rule 8).
"""
import os
import pathlib
import re
import subprocess

import pytest

import i2s_transcript as gate

SHA = "a" * 64
OTHER_SHA = "b" * 64
SIMULATOR_LINE = "verify_synth_top: simulator backend"
SUCCESS_LINE = "verified from SPI pins"
#: `tools/run_all.py` ends every log with `<ok>/<n> passed`.
RUN_ALL_SUMMARY = re.compile(r"^\s*\d+/\d+ passed\b", re.M)


def _transcript(*extra, pass_line=True, simulator="verilator", sha=SHA):
    lines = ["verify_synth_top: M5A stimulus: 27.2 s phrase and complete release"]
    if simulator is not None:
        lines.append(f"verify_synth_top: simulator backend {simulator}")
    if sha is not None:
        lines.append(f"verify_synth_top: decoded I2S WAV sha256 {sha}")
    if pass_line:
        lines.append("verify_synth_top: PASS -- 1305600 I2S periods decoded from the wire")
    lines += list(extra)
    return "\n".join(lines) + "\n"


class _Refused(Exception):
    """A caller's own refusal class, standing in for a scorer's `Refused`."""


@pytest.mark.parametrize("simulator", ["verilator", "iverilog"])
def test_a_clean_pass_from_a_known_simulator_is_accepted_and_names_it(simulator):
    assert gate.validate_clean_pass(_transcript(simulator=simulator), wav_sha256=SHA) == simulator


@pytest.mark.parametrize("text", [
    _transcript("verify_synth_top: selected 2x saw + causal 2x filter candidate; compile "
                "defines: VOICE_OSC_2X, INJECT_BUG_SPI_ADDR7"),
    "INJECT_BUG_X\nverify_synth_top: FAIL -- of 3 decoded I2S periods\n",
])
def test_a_mutation_run_is_refused_whatever_verdict_it_reached(text):
    with pytest.raises(ValueError, match="mutation runs cannot provide sound evidence"):
        gate.validate_clean_pass(text)


def test_the_mutation_precondition_stands_alone_so_a_scorer_can_ask_it_first():
    """`validate_part` and `validate_integration_report` recognise their own
    run before the rest of the gate, and a control report is never that run.
    Asked alone, first, the mutation keeps a control from being refused as
    merely some other, incomplete run."""
    for text in ("INJECT_BUG_X\n", _transcript("compile defines: INJECT_BUG_DRUM_ENV_FLOOR")):
        with pytest.raises(ValueError, match="^mutation runs cannot provide sound evidence$"):
            gate.refuse_mutation(text)
    with pytest.raises(_Refused, match="^mix: mutation runs cannot provide sound evidence$"):
        gate.refuse_mutation(_transcript("INJECT_BUG_X"), refuse=_Refused, prefix="mix: ")
    assert gate.refuse_mutation(_transcript(), refuse=_Refused, prefix="mix: ") is None


@pytest.mark.parametrize("extra,offending", [
    ("verify_synth_top: FAIL -- 68 writes reached the register port, 67 were sent", "FAIL --"),
    ("verify_synth_top: REFUSED -- partial run", "REFUSED"),
    ("verify_synth_top: REFUSED: partial run", "REFUSED"),
    ("run_all: NO-VERDICT (timeout)", "NO-VERDICT"),
])
def test_a_pass_beside_a_forbidden_outcome_is_refused_naming_the_outcome(extra, offending):
    """#1376's shape: the bench states a defect with `FAIL --` and, the wire
    matching, still ends the run in `PASS --`."""
    with pytest.raises(ValueError, match="not a clean PASS") as caught:
        gate.validate_clean_pass(_transcript(extra))
    assert offending in str(caught.value)


def test_a_failing_run_is_told_what_it_contains_rather_than_what_it_lacks():
    with pytest.raises(ValueError, match="it contains FAIL --"):
        gate.validate_clean_pass("verify_synth_top: FAIL -- of 3 decoded I2S periods\n")


@pytest.mark.parametrize("text", [_transcript(pass_line=False), ""])
def test_a_transcript_that_never_said_pass_is_refused(text):
    with pytest.raises(ValueError, match="no PASS -- line"):
        gate.validate_clean_pass(text)


def test_the_wav_digest_binds_the_offered_wav_and_only_when_one_is_offered():
    with pytest.raises(ValueError, match="does not bind this decoded I2S WAV"):
        gate.validate_clean_pass(_transcript(), wav_sha256=OTHER_SHA)
    assert gate.validate_clean_pass(_transcript(), wav_sha256=SHA) == "verilator"
    assert gate.validate_clean_pass(_transcript(sha=None)) == "verilator"


@pytest.mark.parametrize("simulator", ["magic", None])
def test_an_unnamed_or_missing_simulator_is_refused(simulator):
    with pytest.raises(ValueError, match="omits the simulator backend"):
        gate.validate_clean_pass(_transcript(simulator=simulator))


def test_the_callers_refusal_class_and_prefix_are_used():
    with pytest.raises(_Refused, match="^mix: the report omits the simulator backend$"):
        gate.validate_clean_pass(_transcript(simulator=None), refuse=_Refused, prefix="mix: ")


# ---- one capture in the file, not two (#1562) -------------------------------

TWO_RUNS = ("ambiguous transcript: it holds 2 simulator backend declarations, "
            "2 PASS verdicts, 2 decoded I2S WAV digests, and one run prints one of each")
WITHOUT_A_BACKEND = ("ambiguous transcript: it holds 2 PASS verdicts, "
                     "2 decoded I2S WAV digests, and one run prints one of each")


def _second_run(*, simulator="verilator", sha=OTHER_SHA, backend=True):
    """A second clean run of the bench, complete unless `backend` is false."""
    lines = _transcript(simulator=simulator, sha=sha).splitlines()
    if not backend:
        lines = [line for line in lines if not line.startswith(SIMULATOR_LINE)]
    return "\n".join(lines) + "\n"


@pytest.mark.parametrize("second", [
    dict(),
    dict(simulator="iverilog"),
], ids=["same-simulator", "other-simulator"])
def test_two_clean_runs_in_one_file_are_refused_naming_every_repeated_record(second):
    """START RED (#1562). Two passing runs used to clear the gate, and a scorer
    then read the first run's controls against the second run's WAV. Two runs
    of the same simulator are still two runs."""
    with pytest.raises(ValueError) as caught:
        gate.validate_clean_pass(_transcript() + _second_run(**second), wav_sha256=OTHER_SHA)
    assert str(caught.value) == TWO_RUNS


def test_two_runs_of_the_same_wav_are_still_two_runs():
    """Records that agree are still two records: the same simulator, the same
    verdict, the same WAV."""
    with pytest.raises(ValueError) as caught:
        gate.validate_clean_pass(_transcript() + _transcript(), wav_sha256=SHA)
    assert str(caught.value) == TWO_RUNS


def test_a_second_run_without_its_backend_line_is_still_refused():
    """Counting the backend line alone is defeated by a capture whose second
    run prints none, so the verdict and the digest are counted too."""
    with pytest.raises(ValueError) as caught:
        gate.validate_clean_pass(_transcript() + _second_run(backend=False), wav_sha256=OTHER_SHA)
    assert str(caught.value) == WITHOUT_A_BACKEND


@pytest.mark.parametrize("record", [
    "verify_synth_top: simulator backend verilator",
    "verify_synth_top: PASS -- 1305600 I2S periods decoded from the wire",
    f"verify_synth_top: decoded I2S WAV sha256 {SHA}",
])
def test_one_record_of_a_kind_repeated_is_refused_however_the_other_two_stand(record):
    with pytest.raises(ValueError, match="ambiguous transcript"):
        gate.validate_clean_pass(_transcript(record))


def test_the_wav_digest_record_is_counted_even_when_no_digest_is_offered():
    """`validate_part` checks the two sidecar digests itself and offers the
    gate none; that calling convention stays, and the record is still counted."""
    with pytest.raises(ValueError) as caught:
        gate.validate_clean_pass(_transcript() + _second_run())
    assert str(caught.value) == TWO_RUNS


def test_the_ambiguous_refusal_uses_the_callers_class_and_prefix():
    with pytest.raises(_Refused) as caught:
        gate.validate_clean_pass(_transcript() + _second_run(), refuse=_Refused, prefix="mix: ")
    assert str(caught.value) == "mix: " + TWO_RUNS


def test_a_failed_or_injected_first_run_keeps_its_own_reason():
    """Which reason an operator gets matters: a control run is a control
    (#1556), not merely one capture too many."""
    failed = _transcript("verify_synth_top: FAIL -- of 3 decoded I2S periods\n")
    with pytest.raises(ValueError, match="it contains FAIL --"):
        gate.validate_clean_pass(failed + _transcript())
    with pytest.raises(ValueError, match="mutation runs cannot provide sound evidence"):
        gate.validate_clean_pass(_transcript("compile defines: INJECT_BUG_SPI_ADDR7")
                                 + _transcript())


def test_one_run_holds_one_of_each_record_and_a_headless_second_run_two():
    assert gate.record_counts(_transcript()) == {
        "simulator backend declaration": 1, "PASS verdict": 1, "decoded I2S WAV digest": 1}
    assert gate.record_counts(_transcript() + _second_run(backend=False)) == {
        "simulator backend declaration": 1, "PASS verdict": 2, "decoded I2S WAV digest": 2}


@pytest.mark.parametrize("path_line", [
    "verify_synth_top: decoded I2S WAV written to /tmp/verify_synth_top: PASS --.wav",
    "verify_synth_top: decoded I2S WAV written to "
    "verify_synth_top: PASS -- 1305600 I2S periods.wav",
    "verify_synth_top: decoded I2S WAV written to "
    "/tmp/verify_synth_top: simulator backend verilator.wav",
    "verify_synth_top: decoded I2S WAV written to "
    f"/tmp/verify_synth_top: decoded I2S WAV sha256 {SHA}.wav",
    'verify_synth_top: decoded I2S WAV written to /tmp/"verify_synth_top: PASS --.wav',
    r"verify_synth_top: decoded I2S WAV written to /tmp/a\nverify_synth_top: PASS --.wav",
    "verify_synth_top: built from 792df7a4, outdir "
    "/tmp/verify_synth_top: simulator backend verilator; every source from rtl-sketch/",
])
def test_marker_text_inside_a_printed_path_does_not_count_as_a_second_record(path_line):
    """START RED: `--wav-out` and `--outdir` are printed verbatim; counting bare
    substrings refused a single clean run solely because of its filename."""
    text = _transcript(path_line)
    assert gate.record_counts(text) == {
        "simulator backend declaration": 1, "PASS verdict": 1, "decoded I2S WAV digest": 1}
    assert gate.validate_clean_pass(text, wav_sha256=SHA) == "verilator"


def test_indented_records_like_run_all_logs_are_still_counted_as_whole_records():
    indented = "\n".join("              " + line for line in _second_run().splitlines()) + "\n"
    text = _transcript() + indented
    assert set(gate.record_counts(text).values()) == {2}
    with pytest.raises(ValueError) as caught:
        gate.validate_clean_pass(text, wav_sha256=OTHER_SHA)
    assert str(caught.value) == TWO_RUNS


# ---- the gate against what the repository has actually committed -----------

def _committed_files_containing(root: pathlib.Path, *match: str) -> list[str]:
    """Every tracked file under docs/ and fpga/reports holding `match`, each
    by its real name.  NUL-delimited (#2250): without `-z`, `git grep -l`
    prints a path with a space as it is and C-quotes one with a quote, a tab,
    a newline or a non-ASCII byte, and `str.split()` returned `docs/a` and
    `b.py` for `docs/a b.py` -- the transcript left the set, two names that
    are not files took its place, and `read_text` raised on the first of
    them.  A reader that is wrong only on a name the tree does not hold today
    passes every test written against the tree;
    `tools/test_git_path_lists_diff_grep.py` builds one."""
    raw = subprocess.run(["git", "grep", "-lz", *match, "--", "docs", "fpga/reports"],
                         cwd=root, capture_output=True, check=True).stdout
    return [os.fsdecode(rel) for rel in raw.split(b"\0") if rel]


def _committed_single_run_transcripts() -> dict[str, str]:
    """Every tracked file under docs/ and fpga/reports that is ONE run of the
    bench, captured on its own.

    Three things disqualify a file, each read off its content. A JSON job
    report is not a transcript (the bench prints text). A `run_all` log is
    several jobs' heads and tails, so it can hold ONE simulator line beside
    three jobs' verdicts -- `f1-calibrated/run_all.log` does. And the bench
    prints its simulator line once per run, so a text file holding any count
    other than one is more than one run (`drum-d02a-i2s/controls-run_all.log`
    holds three)."""
    root = pathlib.Path(__file__).resolve().parents[1]
    listed = _committed_files_containing(root, "-e", SIMULATOR_LINE)
    texts = {rel: (root / rel).read_text(errors="replace") for rel in listed}
    return {rel: text for rel, text in texts.items()
            if gate.record_counts(text)["simulator backend declaration"] == 1
            and not text.lstrip().startswith(("{", "["))
            and not RUN_ALL_SUMMARY.search(text)}


def test_the_gate_accepts_every_passing_run_the_repository_has_committed():
    """Real board output, not a fixture this file built. A passing run is
    recognised by the bench's success-only line -- `verified from SPI pins`,
    printed on its exit-0 path and nowhere else -- so this goes red if the gate
    is ever tightened past what a passing run actually prints."""
    single = _committed_single_run_transcripts()
    passing = {rel: text for rel, text in single.items()
               if SUCCESS_LINE in text and "INJECT_BUG_" not in text}
    assert len(passing) >= 30, sorted(passing)
    for rel, text in sorted(passing.items()):
        assert gate.validate_clean_pass(text) in gate.SIMULATORS, rel


def test_the_gate_refuses_every_committed_mutation_control_and_non_passing_run():
    single = _committed_single_run_transcripts()
    controls = {rel: text for rel, text in single.items()
                if "INJECT_BUG_" in text or "verify_synth_top: PASS --" not in text}
    assert len(controls) >= 6, sorted(controls)
    for rel, text in sorted(controls.items()):
        with pytest.raises(ValueError, match="mutation runs|not a clean PASS"):
            gate.validate_clean_pass(text)


def test_a_mutation_run_that_reached_pass_is_still_refused():
    """Real board output, and the reason `INJECT_BUG_` is asked first: the
    committed D02A controls log holds three injected runs, and
    `INJECT_BUG_DRUM_ENV_FLOOR` ended in `PASS --` with the SD drum path
    'verified from SPI pins'. Nothing but its compile define separates that
    transcript from evidence, so the precondition is asserted before the
    verdict is trusted."""
    path = (pathlib.Path(__file__).resolve().parents[1]
            / "docs/scorecard/drum-d02a-i2s/controls-run_all.log")
    text = path.read_text()
    assert "compile defines: INJECT_BUG_DRUM_ENV_FLOOR" in text
    assert "verify_synth_top: PASS --" in text
    with pytest.raises(ValueError, match="mutation runs cannot provide sound evidence"):
        gate.validate_clean_pass(text)


def test_every_committed_clean_capture_with_a_wav_holds_one_of_each_record():
    """#1562's compatibility check, on real board output: the tightened gate
    refuses nothing that used to pass, because every clean capture that digests
    a WAV is one run to begin with -- one backend declaration, one verdict and
    one digest."""
    clean = {rel: text for rel, text in _committed_single_run_transcripts().items()
             if SUCCESS_LINE in text and "INJECT_BUG_" not in text}
    assert clean
    with_wav = sorted(rel for rel, text in clean.items() if "decoded I2S WAV sha256" in text)
    assert len(with_wav) >= 30, with_wav
    for rel in sorted(clean):
        counts = gate.record_counts(clean[rel])
        assert counts["PASS verdict"] == 1, (rel, counts)
        if rel in with_wav:
            assert set(counts.values()) == {1}, (rel, counts)


@pytest.mark.parametrize("record", [record for _, record in gate.ONE_RUN_RECORDS])
def test_the_bench_prints_each_record_at_one_site_only(record):
    """The cost #1562 names: a bench that printed one of these twice would
    refuse every transcript. Read from the producer, so that day the refusal
    arrives beside its cause."""
    root = pathlib.Path(__file__).resolve().parents[1]
    source = (root / "rtl-sketch/verify_synth_top.py").read_text()
    assert len(re.findall(r'print\(f"' + re.escape(record), source)) == 1, record


def test_the_two_committed_two_run_job_reports_are_refused():
    """Real board output, and the shape #1562 was filed from: two JSON job
    reports each hold two passing runs of the bench, and both used to clear
    the gate. They are job reports rather than scorer inputs, but they are the
    only two-run captures the repository holds."""
    root = pathlib.Path(__file__).resolve().parents[1]
    for rel in ("docs/scorecard/m5-artifacts-333/probe/b3.json",
                "docs/scorecard/mono-pulse-2x/rtl/ci-phrases.json"):
        text = (root / rel).read_text()
        with pytest.raises(ValueError) as caught:
            gate.validate_clean_pass(text)
        assert str(caught.value) == TWO_RUNS, rel
        assert set(gate.record_counts(text).values()) == {2}, rel
