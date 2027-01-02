"""Shark-tooth frame deadlines at the production launch (#2418, PR #2419).

The mixer is silent. Check the oscillator taps too: restoring the incorrect
modulation source can make an overrun disappear by changing the pitch.
"""
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "rtl-sketch"))
import verify_deadline as vd  # noqa: E402
import verify_voice as vv  # noqa: E402

# Three gliding shark-tooths with all four windows open at frame 22.
GLIDE_WRITES = [(0, 0, vv.A["WAVE"] + k, vv.WAVE_CODE["shark"]) for k in range(3)] + [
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
    (1 + 4 * k, 0, vv.A["WAVE"] + k, vv.WAVE_CODE["shark"]) for k in range(3)
] + [
    (13, 0, 0x0F, 1), (17, 0, vv.A["MROUTE"], 5),
    (21, 0, vv.A["MPD"], 8192), (25, 0, vv.A["DRIFT"], 1),
    (29, 1, 0, 0x400000), (33, 1, 1, 0x400000), (37, 1, 2, 0x400000),
    (40, 0, vv.A["MWHEEL"], 32768)]
FILTER_2X = ["VOICE_OSC_2X", "VOICE_FILTER_2X"]


def _run(tmp_path, writes, frames, defines=(), mutant=None):
    if not (vv.tool("iverilog") and vv.tool("vvp")):
        pytest.skip("iverilog/vvp not on PATH")
    rtl = None
    if mutant:
        rtl = str(pathlib.Path(vd.make_mutant(mutant, str(tmp_path))) / "voice_dp.v")
    (tmp_path / "voice_writes.txt").write_text("".join("%d %d %d %d\n" % w for w in writes))
    (tmp_path / "voice_expected.txt").write_text("0\n" * frames)
    out = vv.simulate(str(tmp_path), defines, rtl=rtl)
    d = dict(vv.DEADLINE)
    assert out is not None and "refused" not in d, d
    if "overrun_frame" in d:
        return d, None  # tb_voice stops before writing this frame
    assert d["go"] == 8
    rows = [line.split() for line in pathlib.Path(out).read_text().splitlines()]
    assert len(rows) == frames + 1 and rows[-1][0] == "STATE"
    # Compare every field except the latency, including final state. Reject X.
    taps = [list(map(int, row[:-1])) for row in rows[:-1]]
    assert all(len(row) == 1 + len(vv.FIELDS) for row in taps)
    assert len(rows[-1]) == 1 + len(vv.STATE_FIELDS)
    assert [row[0] for row in taps] == list(range(frames))
    assert all(row[1] == 0 for row in taps)
    return d, (taps, list(map(int, rows[-1][1:])))


def test_first_side_survives_at_the_window_boundary(tmp_path):
    # At phase zero q is a full cycle. At phase 1/4 with inc=3/4, q == inc.
    # Neither opens the second side. Truncating q or using <= would lose
    # the required first-side correction.
    writes = [(0, 0, vv.A["WAVE"], vv.WAVE_CODE["shark"]),
              (0, 1, 0, 0x400000), (1, 1, 0, 0xC00000)]
    d, (taps, _) = _run(tmp_path, writes, 2)
    assert d["worst_strobe"] <= vd.SAMPLE_DEADLINE
    assert [row[2] for row in taps] == [-18014, -320]


def test_glide_saves_24_cycles_without_changing_any_value(tmp_path):
    d, values = _run(tmp_path, GLIDE_WRITES, 23)
    assert d["worst_strobe"] == 230 and "late_samples" not in d, d
    old, reference = _run(tmp_path, GLIDE_WRITES, 23, mutant="fullsharkwin")
    assert old["worst_strobe"] == 254 and values == reference


@pytest.mark.parametrize("stall", [24, 25])
def test_glide_brackets_the_i2s_deadline(tmp_path, stall):
    # Two skipped sides x four cycles x three oscillators. Use all the slack,
    # then one cycle more. Only frame 22 should cross the deadline.
    d, _ = _run(tmp_path, GLIDE_WRITES, 23, mutant=f"late:{stall}")
    if stall == 24:
        assert d["worst_strobe"] == 254 and "late_samples" not in d, d
    else:
        assert (d.get("late_samples"), d.get("late_first"), d.get("late_cycle")) == (1, 22, 255), d


@pytest.mark.parametrize("defines", [FILTER_2X, FILTER_2X + ["VOICE_PULSE_2X"]], ids=["r1", "r2"])
def test_pitch_feedback_meets_deadline_only_with_window_skip(tmp_path, defines):
    d, values = _run(tmp_path, PITCH_WRITES, 41, defines)
    assert "overrun_frame" not in d and "late_samples" not in d, d
    assert d["worst_strobe"] <= vd.SAMPLE_DEADLINE, d
    taps, _ = values
    # tb_voice columns 2..7 are osc0..2 and inc0..2. Frame 39's corrected
    # peak is 18012 but the raw tap is 27018. The latter must drive frame 40.
    assert taps[39][4] == 18012
    assert taps[40][5:8] == [0xC8B400, 0xC8B3F3, 0xC8B400]
    # Independent of the RTL skip: OscFx evaluates BOTH sides in order.
    for k, phase in enumerate((0xC00000, 0xBFFFE4, 0xC00000)):
        osc = vv.vf.OscFx("shark")
        osc.phase = phase
        assert taps[40][2 + k] == osc.render(1, taps[40][5 + k])[0]

    old, _ = _run(tmp_path, PITCH_WRITES, 41, defines, mutant="fullsharkwin")
    assert old == {"overrun_frame": 40}, old
