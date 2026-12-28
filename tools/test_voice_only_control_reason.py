"""Each --voice-only negative control must fail for its OWN reason (#1049)."""
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "rtl-sketch"))
from verify_synth_top import voice_only_control_reason as reason  # noqa: E402

MET = dict(busy_at_tick=0, overrun=0, overflow=0, frames_no_sample=0, worst_strobe_cycle=100)
WIRE = dict(MET, wire_mismatch=5, swap=0, width=0)
OUTCOMES = {
    "DRUM_READY_STALL": dict(MET, frames_no_sample=3),
    "VOICE_SILENT": dict(WIRE, wire_peak=0, expected_peak=900),
    "DRUMS_ABSENT": dict(WIRE, wire_peak=700, expected_peak=900, wire_vs_voice_model=0),
}


@pytest.mark.parametrize("control", OUTCOMES, ids=str)
@pytest.mark.parametrize("seen", OUTCOMES, ids=str)
def test_only_the_controls_own_failure_counts(control, seen):
    assert (reason(control, OUTCOMES[seen]) is None) == (control == seen)


@pytest.mark.parametrize("control", OUTCOMES, ids=str)
def test_nothing_recorded_is_not_a_catch(control):
    assert reason(control, {}) is not None
