"""#354: `verify_voice_scoped.py --expect-first` catches a control only where it
was recorded to fail. Pure Python, no simulator: the matcher is fed compare()
results shaped like verify_voice.LAST_COMPARE, including the inputs that would
defeat a bare --expect-fail."""
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import verify_voice_scoped as vs  # noqa: E402

# R1's recorded signature on the all-maximum image (docs/verification/voice-fullset-354/x0.log)
R1 = {"status": 1, "n": 960,
      "mism": {**{f: 0 for f in vs.PIPELINE}, "sample": 387, "y19": 758, "v": 758, "out_v": 758},
      "first": {"sample": (203, 32767, "-32768", "extremes"), "y19": (62, -262119, "-262144", "extremes"),
                "v": (62, -262112, "-262136", "extremes"), "out_v": (62, -524217, "-524265", "extremes")}}


def test_r1_signature_is_caught():
    assert vs.check_expect_first(R1, "y19@62:387")[0]
    assert vs.check_expect_first(R1, "y19@62")[0]


def test_clean_pass_is_not_caught():
    assert not vs.check_expect_first({"status": 0, "n": 960, "mism": {}, "first": {}}, "y19@62")[0]


def test_no_verdict_is_not_caught():
    assert not vs.check_expect_first({}, "y19@62")[0]


def test_failure_elsewhere_is_not_caught():
    # defeating input for a bare --expect-fail: an unrelated, EARLIER, upstream divergence
    other = {**R1, "first": {**R1["first"], "mixed": (10, 1, "2", "extremes")}}
    caught, msg = vs.check_expect_first(other, "y19@62:387")
    assert not caught and "mixed" in msg


def test_downstream_tap_at_same_frame_does_not_mask_upstream():
    # v and out_v diverge at 62 too; y19 is named because it is upstream of them
    assert vs.first_divergence(R1["first"]) == (62, "y19")
    assert not vs.check_expect_first(R1, "v@62")[0]


def test_wrong_sample_count_is_not_caught():
    assert not vs.check_expect_first(R1, "y19@62:386")[0]


def test_wrong_frame_is_not_caught():
    # right tap, right sample count, wrong frame: only the frame comparison rejects this
    caught, msg = vs.check_expect_first(R1, "y19@63:387")
    assert not caught and "63" in msg


@pytest.mark.parametrize("spec", ["nosuchtap@62", "y19", "y19@x", "y19@62:x", "y19@", ""])
def test_malformed_spec_refuses(spec):
    with pytest.raises(SystemExit) as e:
        vs.parse_expect_first(spec)
    assert str(e.value.code).startswith("REFUSED")


# ---- #2271: main() dispatches --expect-first / --rtl / --inject on presence ----
# An empty value used to fall through every `if a.opt:`, so `--expect-first ""`
# skipped the --expect-fail requirement and `--rtl ""` / `--inject ""` were
# dropped from the bench's argv: the clean default RTL ran, under the name of
# the start-red path that was asked for. The work functions below are recorders,
# so a test reads which path was taken, not an exit code two paths share.

SCOPED = ["--extremes-index", "0"]     # the required mode, plus --outdir per test
SCENARIO = [("extremes", "s", {}, [], 10)]


class Spy:
    def __init__(self, monkeypatch):
        self.calls = []
        for name, ret in (("extremes_only", SCENARIO), ("domain_scenarios", SCENARIO),
                          ("headroom", {"worst": {}, "per_scenario": []}),
                          ("recon_audit", {"scenarios": []}), ("classify", [])):
            monkeypatch.setattr(vs, name, self._record(name, ret))
        # main() itself rebinds vv.scenarios; setting it here also makes monkeypatch restore it
        monkeypatch.setattr(vs.vv, "scenarios", self._record("vv.scenarios", []))
        monkeypatch.setattr(vs.vv, "main", self._record("vv.main", 0))

    def _record(self, name, ret):
        def stub(*args, **kwargs):
            self.calls.append((name, args, kwargs))
            return ret
        return stub

    def names(self):
        return [c[0] for c in self.calls]


@pytest.fixture
def spy(monkeypatch):
    return Spy(monkeypatch)


@pytest.mark.parametrize("extra", [[], ["--rtl", "/some/rtl", "--inject", "LADDER_XG25"]],
                         ids=["omitted", "valid"])
def test_rtl_and_inject_reach_the_bench_when_valid_or_omitted(spy, tmp_path, extra):
    rc = vs.main(SCOPED + ["--outdir", str(tmp_path)] + extra)
    assert rc == 0
    assert spy.names() == ["extremes_only", "headroom", "vv.main"]
    assert spy.calls[-1][1][0] == ["--set", "full", "--outdir", str(tmp_path)] + extra


@pytest.mark.parametrize("opt", ["--rtl", "--inject"])
@pytest.mark.parametrize("value", ["", "   "], ids=["empty", "blank"])
def test_empty_rtl_or_inject_refuses_before_headroom_and_the_bench(spy, tmp_path, capsys, opt, value):
    rc = vs.main(SCOPED + ["--outdir", str(tmp_path), opt, value])
    assert rc == 2
    out = capsys.readouterr().out
    assert "verify_voice_scoped: REFUSED" in out and opt in out
    assert spy.calls == [], f"the empty {opt} fell through to {spy.names()}"


@pytest.mark.parametrize("mode", [["--recon-audit", "full"], ["--classify-full"]],
                         ids=["recon-audit", "classify-full"])
@pytest.mark.parametrize("opt", ["--rtl", "--inject"])
def test_empty_rtl_or_inject_refuses_before_the_audit_modes(spy, tmp_path, capsys, mode, opt):
    rc = vs.main(mode + ["--outdir", str(tmp_path), opt, ""])
    assert rc == 2
    assert "verify_voice_scoped: REFUSED" in capsys.readouterr().out
    assert spy.calls == [], f"the empty {opt} fell through to {spy.names()}"


def test_empty_expect_first_without_expect_fail_is_a_usage_error(spy, tmp_path):
    with pytest.raises(SystemExit) as e:
        vs.main(SCOPED + ["--outdir", str(tmp_path), "--expect-first", ""])
    assert e.value.code == 2
    assert spy.calls == [], f"--expect-first '' skipped the --expect-fail requirement: {spy.names()}"


def test_empty_expect_first_with_expect_fail_refuses_before_simulating(spy, tmp_path):
    with pytest.raises(SystemExit) as e:
        vs.main(SCOPED + ["--outdir", str(tmp_path), "--expect-fail", "--expect-first", ""])
    assert str(e.value.code).startswith("REFUSED")
    assert spy.calls == []
