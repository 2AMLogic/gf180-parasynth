"""Preconditions for the focused CI job must be asserted by its own suite."""
import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]

# Wall time before `make verify-fast` in the m5a-fast job (checkout with full
# history, setup-python, pip, apt iverilog), measured from the step timestamps
# of four jobs on 2026-11-29: 21 s on run 46251556315, 22-25 s on the slow
# runners of 46249829390, 46252234804 and 46253113580. The floor is ~2.4x that;
# the margin actually shipped is larger, and the Makefile comment above
# `verify-fast` argues why (a late-starting unit that hangs outlasts the cap).
MIN_SETUP_MARGIN_S = 60


def verify_fast_budget(makefile: str, workflow: dict) -> tuple[int, int]:
    """(run_all `--timeout`, job `timeout-minutes` * 60) for the gate, in seconds.

    Refuses rather than guesses: a Makefile without the `verify-fast:` recipe in
    the shape this reads, or a job cap that is missing or not an integer, each
    raise -- a rename on either side must not be able to leave the pair
    silently consistent.
    """
    m = re.search(r"^verify-fast:\n\t@\$\(RUN\) --timeout (\d+)", makefile, re.MULTILINE)
    assert m, ("Makefile: no `verify-fast:` recipe of the form `@$(RUN) --timeout N` "
               "-- update this reader with the new shape")
    minutes = workflow["jobs"]["m5a-fast"].get("timeout-minutes")
    # bool is an int subclass, and YAML `timeout-minutes: yes` parses as True.
    assert isinstance(minutes, int) and not isinstance(minutes, bool), (
        f"rungs.yml: m5a-fast timeout-minutes is {minutes!r}, not an integer")
    return int(m.group(1)), minutes * 60


def budget_problem(timeout_s: int, job_cap_s: int) -> str | None:
    """Why the pair is wrong, or None. Only the losing direction is flagged: a
    job cap BELOW the per-job cap turns every timed-out unit from a reported
    NO-VERDICT into a killed job with no summary. A job cap far ABOVE it costs
    wall time only on a unit that has already hung, so it is not flagged."""
    margin = job_cap_s - timeout_s
    if margin < MIN_SETUP_MARGIN_S:
        return (f"m5a-fast's timeout-minutes gives {job_cap_s}s but verify-fast's "
                f"--timeout is {timeout_s}s: {margin}s for setup, need "
                f">= {MIN_SETUP_MARGIN_S}s. Raise both together (#2352).")
    return None


def test_m5a_fast_job_fetches_origin_main_for_the_batch_provenance_guard():
    root = Path(__file__).resolve().parents[1]
    workflow = yaml.safe_load((root / ".github/workflows/rungs.yml").read_text())
    checkout = next(step for step in workflow["jobs"]["m5a-fast"]["steps"]
                    if step.get("uses", "").startswith("actions/checkout"))
    assert str(checkout.get("with", {}).get("fetch-depth")) == "0", (
        "tools/test_run_case.py requires origin/main; m5a-fast must fetch full history")


def test_m5a_fast_job_cap_exceeds_verify_fast_job_timeout_by_the_setup():
    """#2352. run_all's per-job cap is a verdict (a NO-VERDICT line in the
    summary); the job cap is the runner killing the process -- no summary, no
    verdict. The second must exceed the first by at least the setup, and the two
    must be raised together."""
    timeout_s, job_cap_s = verify_fast_budget(
        (ROOT / "Makefile").read_text(),
        yaml.safe_load((ROOT / ".github/workflows/rungs.yml").read_text()))
    assert budget_problem(timeout_s, job_cap_s) is None, (
        budget_problem(timeout_s, job_cap_s))


def test_budget_reads_verify_fast_and_not_a_sibling_target():
    """The control for the reader: `verify` and `verify-full` carry their own
    much larger --timeout lines on the same shape; reading either would make
    the pair look wrong for a reason that is not there."""
    makefile = ("verify:\n\t@$(RUN) --timeout 7200 --json a.json \\\n  \"x\"\n\n"
                "verify-fast:\n\t@$(RUN) --timeout 1200 --json b.json \\\n  \"y\"\n\n"
                "verify-full:\n\t@$(RUN) --timeout 7200 --json c.json \\\n  \"z\"\n")
    workflow = {"jobs": {"m5a-fast": {"timeout-minutes": 30}}}
    assert verify_fast_budget(makefile, workflow) == (1200, 1800)


def test_a_job_cap_that_did_not_move_with_the_timeout_is_reported():
    """The injected defect, and #2352's own intermediate state: the Makefile
    raised, rungs.yml left at 15 minutes. Must be reported, not passed."""
    makefile = "verify-fast:\n\t@$(RUN) --timeout 1200 --json b.json \\\n  \"y\"\n"
    stale = {"jobs": {"m5a-fast": {"timeout-minutes": 15}}}
    assert budget_problem(*verify_fast_budget(makefile, stale)) is not None
    moved = {"jobs": {"m5a-fast": {"timeout-minutes": 30}}}
    assert budget_problem(*verify_fast_budget(makefile, moved)) is None


def test_budget_refuses_a_job_cap_it_cannot_read():
    for bad in (None, "30", 30.5, True):
        with pytest.raises(AssertionError):
            verify_fast_budget(
                "verify-fast:\n\t@$(RUN) --timeout 1200 --json b.json \\\n  \"y\"\n",
                {"jobs": {"m5a-fast": {"timeout-minutes": bad}}})
    with pytest.raises(AssertionError):
        verify_fast_budget("verify:\n\t@$(RUN) --timeout 7200 --json a.json\n",
                           {"jobs": {"m5a-fast": {"timeout-minutes": 30}}})
