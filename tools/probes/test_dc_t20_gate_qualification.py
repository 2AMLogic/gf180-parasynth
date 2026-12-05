"""The decay gate's qualification, pinned.

Four assertions and one pin. The fourth is the one that distinguishes a repair
from a goalpost: the repaired gate must still go red on a decay that really
did get faster.

Then the probe's description of itself (#2232): the docstring's REFUSE count
tied to `main()`'s `REFUSED:` branches, and the clip-invariance legs PINNED at
the measured pedestal -- named at the call site, carried in each leg, and said
on a record whose `--pedestal-frac` differs from it.
"""
import inspect
import pathlib
import re
import sys

import numpy as np

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import dc_blocker as db                                    # noqa: E402
import dc_t20_gate_qualification as q                      # noqa: E402


def test_a_global_t20_is_inflated_by_a_harmless_sub20_pedestal():
    r = q.case()
    # 4 % of clip energy at DC more than doubles the measured decay.
    assert r["global_error_pct"] >= 100.0
    assert r["global_t20_ms"] > 2.0 * r["true_t20_ms"]


def test_the_qualified_band_recovers_the_constructed_decay():
    r = q.case()
    assert abs(r["banded_error_pct"]) <= 1.5, r


def test_removing_the_pedestal_fails_the_global_gate_and_passes_the_banded_one():
    """The candidate's intended effect, read by both gates. The global one
    condemns a 3 % allowance on a change that is not a decay change."""
    r = q.case()
    assert abs(r["removal_global_pct"]) > 3.0
    assert abs(r["removal_banded_pct"]) <= 3.0


def test_the_repaired_gate_still_sees_a_real_decay_regression():
    """NOT a loosened gate. A genuinely 10 % faster decay must still read
    outside the 3 % allowance after the repair."""
    r = q.case()
    assert abs(r["faster_banded_pct"]) >= 3.0
    assert r["faster_banded_pct"] < 0.0        # faster, so shorter


def test_the_band_limit_is_a_no_op_on_a_pedestal_free_signal():
    r = q.case()
    assert abs(r["clean_delta_ms"]) <= q.T20_FRAME_MS


def test_this_file_and_dc_blocker_measure_t20_identically():
    """The duplication in this file is deliberate -- it must be able to condemn
    the estimator it qualifies -- so the two are pinned equal here instead."""
    rng = np.random.default_rng(20260165)
    for _ in range(4):
        x = rng.standard_normal(int(0.3 * q.SR)) * np.exp(
            -np.arange(int(0.3 * q.SR)) / 2000.0)
        a, b = q.t20_ms(x), db.t20_ms(x)
        assert (np.isnan(a) and np.isnan(b)) or a == b, (a, b)


def test_a_decay_that_fits_the_clip_is_clip_invariant():
    r = q.clip_invariance(q.TRUE_T20_MS)
    assert r["invariant"], r


def test_a_decay_that_does_not_fit_the_clip_is_rejected_by_the_doubling_test():
    """The cymbal's own defect, in closed form: a Schroeder integral normalised
    by the energy inside the clip reads SHORT when the voice is still ringing
    at the end. 464 ms at 0.60 s against 500 at 1.20."""
    r = q.clip_invariance(q.TRUNCATED_T20_MS)
    assert not r["invariant"], r
    assert r["short_t20_ms"] < r["long_t20_ms"], r


def test_the_doubling_test_is_the_criterion_the_probe_enforces():
    """Both legs, through main(): the probe must refuse if the criterion either
    rejects a case it must accept or accepts the truncation it must reject."""
    assert q.INVARIANCE_PCT > 0.0
    assert q.main([]) == 0


def test_the_qualification_refuses_rather_than_reports_when_its_premise_fails():
    """A pedestal of zero removes the premise. The probe must REFUSE (exit 1),
    not print a number that looks like a qualification."""
    assert q.main(["--json", "/dev/null"]) == 0        # the real case qualifies
    assert q.main(["--pedestal-frac", "1e-12"]) == 1   # premise removed


# ===========================================================================
# THE PROBE'S DESCRIPTION OF ITSELF (#2232)
# ===========================================================================
_WORDS = {"four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9}


def _stated_refuse_count(doc):
    """The count the module docstring claims for `main()`'s REFUSE checks."""
    m = re.search(r"refuses unless all (\w+) hold", doc)
    if not m:
        return None
    word = m.group(1).lower()
    return int(word) if word.isdigit() else _WORDS.get(word)


def _measured(leg):
    """A leg without the pedestal it names, i.e. what `t20_ms` read."""
    return {k: v for k, v in leg.items() if k != "pedestal_energy_frac"}


def test_the_docstring_states_the_number_of_refuse_checks_main_actually_has():
    """It said four while `main()` had six. Ties the stated count to the
    `REFUSED:` branches so the two cannot drift apart again -- a seventh check
    with a stale docstring goes red here."""
    stated = _stated_refuse_count(q.__doc__)
    actual = inspect.getsource(q.main).count("REFUSED:")
    assert stated is not None, "the docstring no longer states its REFUSE count"
    assert stated == actual, (stated, actual)


def test_the_legs_do_not_depend_on_the_pedestal_so_pinning_is_not_a_verdict_choice():
    """MEASURED, not a repair: green on the pre-#2232 probe as well. The
    pedestal is a standing offset -- exactly bin 0 -- and the brick wall
    zeroes it before `t20_ms` reads, so every leg is bit-identical at any
    `--pedestal-frac`. That is why pinning the legs is a description and not
    a verdict; if this ever goes red, it has become one: revisit the pin."""
    for t in (q.TRUE_T20_MS, q.TRUNCATED_T20_MS):
        pinned = q.clip_invariance(t)
        threaded = q.clip_invariance(t, energy_frac=1e-12)
        assert _measured(threaded) == _measured(pinned), (t, pinned, threaded)


def test_main_names_the_pinned_pedestal_for_both_legs_whatever_the_flag_says(
        monkeypatch):
    """The control for the pin. `--pedestal-frac` removes `case()`'s premise;
    the doubling test is about the window, so `main()` must NAME the pinned
    pedestal for each leg rather than inherit `clip_invariance`'s default or
    follow the flag. Red before #2232 because the pin was incidental -- it held
    only because that default happened to be the right constant."""
    seen = []
    real = q.clip_invariance

    def spy(t20_ms_target, clip_s=q.CLIP_S, energy_frac="UNNAMED",
            pedestal_hz=q.PEDESTAL_HZ):
        seen.append(energy_frac)
        return real(t20_ms_target, clip_s, q.PEDESTAL_ENERGY_FRAC, pedestal_hz)

    monkeypatch.setattr(q, "clip_invariance", spy)
    assert q.main(["--pedestal-frac", "1e-12"]) == 1
    assert seen == [q.PEDESTAL_ENERGY_FRAC, q.PEDESTAL_ENERGY_FRAC]


def test_each_leg_names_the_pedestal_it_was_built_at():
    """So a record that carries a leg beside a `pedestal_energy_frac` read at
    a different flag value cannot be mistaken for one condition."""
    assert q.clip_invariance(q.TRUE_T20_MS)["pedestal_energy_frac"] \
        == q.PEDESTAL_ENERGY_FRAC
    assert q.clip_invariance(q.TRUE_T20_MS, energy_frac=1e-12)[
        "pedestal_energy_frac"] == 1e-12


def test_a_run_at_another_pedestal_says_which_one_the_legs_were_read_at(capsys):
    """Only then. On the default run the two conditions coincide and stdout
    stays byte-identical to the pre-#2232 probe."""
    pin = f"pinned {100 * q.PEDESTAL_ENERGY_FRAC:.1f} %"
    q.main(["--pedestal-frac", "1e-12"])
    assert pin in capsys.readouterr().out
    q.main([])
    assert pin not in capsys.readouterr().out
