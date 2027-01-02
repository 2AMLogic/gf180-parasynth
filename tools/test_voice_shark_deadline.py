"""#2418 / PR #2419: the shark-tooth's modulation tap must not cost the frame a cycle.

The vector is the judge's: three shark-tooths, every increment gliding and so
large that all four edge windows open in every oscillator, with the drum filter
on. In the single-pass build (no defines) its frame 22 strobes at cycle 254,
the last one i2s_tx accepts, so ONE added state anywhere on that path is a lost
sample. A first version of the tap added two and strobed at 256; every
value-comparing scenario still passed, because their frames have slack.

The mixer is silent: this is a timing vector and says nothing about values,
which are verify_voice's `sharkmod*` scenarios."""
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "rtl-sketch"))
import verify_deadline as vd  # noqa: E402
import verify_voice as vv  # noqa: E402

FRAMES = 23
WRITES = [(0, 0, vv.A["WAVE"] + k, vv.WAVE_CODE["shark"]) for k in range(3)] + [
    (0, 0, 0x0F, 1),                       # ROUTE.DFILT: the ladder's second context runs
    (0, 0, vv.A["MROUTE"], 5), (0, 0, vv.A["DRIFT"], 1), (0, 0, vv.A["GLIDE"], 256),
    # jump to 0xFE0000 one oscillator at a time (the phases that open every
    # window at frame 22), then glide toward 0xE00000
    (1, 1, 0, 0xFE0000), (5, 1, 1, 0xFE0000), (9, 1, 2, 0xFE0000),
    (13, 0, 0, 0xE00000), (17, 0, 1, 0xE00000), (21, 0, 2, 0xE00000)]


# PR #2419, second timing finding. With the wheel up at frame 40, the
# *uncorrected* peak at frame 39 modulates all three pitches into overlapping
# windows. The original glide case never exercises that feedback path.
PITCH_WRITES = [
    (1 + 4*k, 0, vv.A["WAVE"] + k, vv.WAVE_CODE["shark"]) for k in range(3)
] + [
    (13, 0, 0x0F, 1), (17, 0, vv.A["MROUTE"], 5),
    (21, 0, vv.A["MPD"], 8192), (25, 0, vv.A["DRIFT"], 1),
    (29, 1, 0, 0x400000), (33, 1, 1, 0x400000), (37, 1, 2, 0x400000),
    (40, 0, vv.A["MWHEEL"], 32768)]
FILTER_2X = ["VOICE_OSC_2X", "VOICE_FILTER_2X"]


def _run(tmp_path, rtl=None, *, writes=WRITES, frames=FRAMES, defines=()):
    if not (vv.tool("iverilog") and vv.tool("vvp")):
        pytest.skip("iverilog/vvp not on PATH")
    (tmp_path / "voice_writes.txt").write_text("".join("%d %d %d %d\n" % w for w in writes))
    (tmp_path / "voice_expected.txt").write_text("0\n" * frames)
    assert vv.simulate(str(tmp_path), defines, rtl=rtl) is not None
    return dict(vv.DEADLINE)


def test_worst_shark_frame_meets_the_i2s_deadline(tmp_path):
    d = _run(tmp_path)
    assert "late_samples" not in d and "overrun_frame" not in d, d
    assert d["worst_strobe"] <= 254, d


def test_one_added_cycle_is_caught(tmp_path):
    """The control, and the proof that the vector is still the worst frame: one
    stall cycle must already be late. If the schedule gets shorter this fails,
    and the vector needs a new worst case rather than a looser check."""
    rtl = pathlib.Path(vd.make_mutant("late:1", str(tmp_path))) / "voice_dp.v"
    d = _run(tmp_path, rtl=str(rtl))
    assert (d.get("late_samples"), d.get("late_first"), d.get("late_cycle")) == (1, 22, 255), d


@pytest.mark.parametrize("defines", [FILTER_2X, FILTER_2X + ["VOICE_PULSE_2X"]], ids=["r1", "r2"])
def test_pitch_feedback_overruns_before_window_skip(tmp_path, defines):
    """Start red against the reviewed RTL. A refusal or a different miss is no evidence."""
    d = _run(tmp_path, writes=PITCH_WRITES, frames=41, defines=defines)
    assert d == {"overrun_frame": 40}, d
