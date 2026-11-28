"""#2155: the FORMAT of the committed m1a-model.wav is a precondition of the
baseline hash at both reads of it, not something the hash can stand in for.
`pcm_sha` casts anything to int16, so a float32 or wrong-rate copy holding the
same integer samples used to reproduce the baseline.

Each control goes through `main()`, the path that ships, and must be refused
with the format named; the correctly formatted copy must still reach the
scoring, because a gate that refuses everything is not a gate. No render: the
one baseline render on the path is stubbed to the samples every copy is made
from, so the hash itself matches and only the format check can refuse."""
import numpy as np
import pytest
from scipy.io import wavfile

import measure_m1a_drive as dx
import phase_aware_m1a as pa

SAMPLES = np.arange(64, dtype=np.int16) * 257
FORMAT_DEFECTS = {
    "float32": (SAMPLES.astype(np.float32), dx.bass.SR),
    "int32": (SAMPLES.astype(np.int32), dx.bass.SR),
    "wrong-rate": (SAMPLES, 44_100),
    "stereo": (np.stack([SAMPLES, SAMPLES], axis=1), dx.bass.SR),
}


class ScoringReached(Exception):
    """Raised at the first scoring call, which is past the precondition."""


def _main_at_precondition(monkeypatch, wav, tool):
    """`tool`'s main(), with the committed model WAV resolved to `wav`, the one
    baseline render stubbed to `SAMPLES`, and scoring made to announce itself."""
    main = {"drive": dx.main, "phase": pa.main}[tool]
    monkeypatch.setattr(dx.bass, "MANIFEST", wav.parent / "manifest.json")
    monkeypatch.setattr(dx.bass, "load_reference", lambda: ({}, np.zeros(len(SAMPLES), dtype=np.float32)))
    monkeypatch.setattr(dx, "phrase_patch", lambda manifest, drive, vol=None: {})
    monkeypatch.setattr(dx, "render_phrase", lambda patch, n: SAMPLES[:n])

    def scoring(*_args, **_kwargs):
        raise ScoringReached

    monkeypatch.setattr(dx.bass, "compare_audio", scoring)
    return main


@pytest.mark.parametrize("tool", ("drive", "phase"))
@pytest.mark.parametrize("defect", sorted(FORMAT_DEFECTS))
def test_main_refuses_a_format_defect_copy_of_the_committed_model(monkeypatch, tmp_path, capsys, tool, defect):
    """START RED: every copy holds the same integer samples as the render, so
    the hash alone let each of them reproduce the baseline."""
    samples, rate = FORMAT_DEFECTS[defect]
    wav = tmp_path / "m1a-model.wav"
    wavfile.write(wav, rate, samples)
    main = _main_at_precondition(monkeypatch, wav, tool)
    assert main() == 2
    out = capsys.readouterr().out
    assert "REFUSED: committed m1a-model.wav must be mono signed-int16" in out, out
    assert str(samples.dtype) in out and f"{rate} Hz" in out, out


@pytest.mark.parametrize("tool", ("drive", "phase"))
def test_main_lets_the_committed_format_reach_scoring(monkeypatch, tmp_path, tool):
    """The control: an int16 mono copy at the render rate is not refused."""
    wav = tmp_path / "m1a-model.wav"
    wavfile.write(wav, dx.bass.SR, SAMPLES)
    main = _main_at_precondition(monkeypatch, wav, tool)
    with pytest.raises(ScoringReached):
        main()


def test_committed_model_wav_is_read_as_int16_at_the_render_rate(monkeypatch, tmp_path):
    wav = tmp_path / "m1a-model.wav"
    monkeypatch.setattr(dx.bass, "MANIFEST", wav.parent / "manifest.json")
    wavfile.write(wav, 44_100, SAMPLES)
    with pytest.raises(dx.Refused, match="mono signed-int16.*44100 Hz"):
        dx.committed_model_wav()
    wavfile.write(wav, dx.bass.SR, SAMPLES)
    got = dx.committed_model_wav()
    assert got.dtype == np.int16
    np.testing.assert_array_equal(got, SAMPLES)
