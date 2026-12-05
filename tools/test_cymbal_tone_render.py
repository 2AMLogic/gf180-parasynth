"""Known answers and controls for tools/cymbal_tone_render.py and revision 4 (#369 step 10).

Nothing here renders: a render is minutes and these are the assertions that must
hold before one is worth starting. The render's own evidence record is
`docs/scorecard/cymbal-369/tone-render/tone-render.json`.

The verdict function gets its own controls because step 8's wrong-then-right 4
was "a verdict function that reported a match from two rows twelve dB apart".
"""
from __future__ import annotations

import json
import math
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "model"), str(ROOT / "tools")]
import drums_fx as dx                    # noqa: E402
import cymbal_bands as cb                # noqa: E402
import cymbal_candidate as cc            # noqa: E402
import cymbal_tone_nodal as tn           # noqa: E402
import cymbal_tone_render as tre         # noqa: E402


# ---------------------------------------------------------------------------
# revision 4 is additive: revision 3 must stay reproducible
# ---------------------------------------------------------------------------
def test_revision_3_is_unchanged_register_for_register():
    """Steps 5-9's artifacts are re-derived from `candidate_kit()` with no TONE
    argument. If revision 4 moved a single one of its registers, every one of
    those records would silently stop reproducing."""
    amps = {cc.M_CYH1: 0.25, dx.M_CYHI: 0.25, cc.M_CYH3B: 0.25}
    r3 = dict(cc.candidate_kit(amps))
    assert dx.A_MODE + cc.M_CYH1B * dx.MODE_STRIDE not in r3
    assert dx.A_PATH + cc.P_CYH1B not in r3
    # the short band's tone pole is still Figure 9's in revision 3
    a1, a2 = cc.real_pole_regs([cc.HH3_P1_HZ, cc.TONE_REALISATION["short"]["extra_pole_hz"]])
    base = dx.A_MODE + cc.M_CYH3B * dx.MODE_STRIDE
    assert r3[base] == a1 & cc.COEF_MASK and r3[base + 1] == a2 & cc.COEF_MASK
    # and the low band's level is still on M_CYH1
    assert r3[dx.A_MODE + cc.M_CYH1 * dx.MODE_STRIDE + 2] == dx.amp_reg(0.25)


def test_revision_4_differs_from_revision_3_in_exactly_seven_registers():
    """One new path, three new mode registers, the short band's two coefficients
    and the low band's amp moving off M_CYH1. Nothing else."""
    r3 = dict(cc.candidate_kit({cc.M_CYH1: 0.25, dx.M_CYHI: 0.25, cc.M_CYH3B: 0.25}))
    r4 = dict(cc.candidate_kit({cc.M_CYH1B: 0.25, dx.M_CYHI: 0.25, cc.M_CYH3B: 0.25},
                               tone="50"))
    diff = sorted(a for a in set(r3) | set(r4) if r3.get(a) != r4.get(a))
    expect = sorted([dx.A_PATH + cc.P_CYH1B,
                     dx.A_MODE + cc.M_CYH1 * dx.MODE_STRIDE + 2,
                     dx.A_MODE + cc.M_CYH3B * dx.MODE_STRIDE,
                     dx.A_MODE + cc.M_CYH3B * dx.MODE_STRIDE + 1,
                     dx.A_MODE + cc.M_CYH1B * dx.MODE_STRIDE,
                     dx.A_MODE + cc.M_CYH1B * dx.MODE_STRIDE + 1,
                     dx.A_MODE + cc.M_CYH1B * dx.MODE_STRIDE + 2])
    assert diff == expect, [f"0x{a:02X}" for a in diff]


def test_revision_4_never_writes_the_reset_address():
    """Mode 19's `num` register IS 0xFF = A_RESET. Writing it would reset the
    block mid-strike, and `DrumsFx.write` decodes A_RESET before the mode range,
    so this is not theoretical."""
    for code in tn.CODES:
        img = dict(cc.candidate_kit({}, tone=code))
        assert dx.A_RESET not in img, code


def test_an_unknown_tone_code_raises_before_anything_is_written():
    with pytest.raises(ValueError):
        cc.candidate_kit({}, tone="33")
    with pytest.raises(ValueError):
        cc.tone_gains("33")


def test_the_tone_code_selects_no_coefficients():
    """One fixed register set covers the whole knob: the images at the five TONE
    positions must be identical when the levels are held fixed, because TONE is
    realised entirely as those levels."""
    imgs = {c: dict(cc.candidate_kit({cc.M_CYH1B: 0.25, dx.M_CYHI: 0.25,
                                      cc.M_CYH3B: 0.25}, tone=c)) for c in tn.CODES}
    ref = imgs["50"]
    for c, img in imgs.items():
        assert img == ref, c


# ---------------------------------------------------------------------------
# the model and the tool must not be able to drift apart
# ---------------------------------------------------------------------------
def test_the_models_tone_gain_table_is_the_tools():
    tool = tn.tone_gain_db()
    for code in tn.CODES:
        for band in tn.BANDS:
            assert cc.TONE_GAIN_DB[code][band] == pytest.approx(tool[code][band], abs=1e-3), \
                (code, band)


def test_the_models_realisation_is_the_validated_one():
    chosen = tn.chosen()
    for band, v in chosen.items():
        want = cc.TONE_R4[band]["pole_hz"]
        got = v["poles"][0] if v["poles"] else None
        assert (want is None) == (got is None), band
        if want is not None:
            assert want == pytest.approx(got, abs=1e-6), band


def test_the_budget_the_model_declares_is_the_budget_the_tool_counts():
    bud = tn.budget()
    assert (cc.N_MODES_R4, cc.N_PATH_R4) == (bud["modes"], bud["paths"])
    assert cc.M_CYH1B == bud["last_mode"]


def test_the_precondition_gate_passes_on_the_current_tree():
    """`assert_realisation_is_the_validated_one` is what stops a render of a
    realisation nobody validated. Run it against the tree, not just describe it."""
    got = tre.assert_realisation_is_the_validated_one()
    assert got["check_ok"]
    assert got["budget"]["addressable"]
    assert all("worst_db_raw" not in row for row in got["chosen"].values())


def test_the_precondition_gate_refuses_a_model_that_drifted(monkeypatch):
    monkeypatch.setitem(cc.TONE_R4["low"], "pole_hz", 1234.0)
    with pytest.raises(tre.Refused):
        tre.assert_realisation_is_the_validated_one()


def test_the_precondition_gate_refuses_a_gain_table_that_drifted(monkeypatch):
    monkeypatch.setitem(cc.TONE_GAIN_DB["75"], "short", 99.0)
    with pytest.raises(tre.Refused):
        tre.assert_realisation_is_the_validated_one()


# ---------------------------------------------------------------------------
# the bracket, stated before the render
# ---------------------------------------------------------------------------
def test_the_bracket_brackets_the_808():
    """The pre-render bracket is derived from the circuit alone; if it did not
    contain the machine's own curve, the circuit's per-band levels would already
    be refuted and no render would be needed."""
    br = tre.bracket_db()
    ref = tre.fischer_curves()
    for dec, r in ref.items():
        for c in tn.CODES:
            v = r["h_minus_l_anchored_db"][c]
            assert br[c][0] - 1e-9 <= v <= br[c][1] + 1e-9, (dec, c, v, br[c])


def test_the_bracket_is_zero_width_at_the_anchor():
    assert tre.bracket_db()[tre.ANCHOR] == [0.0, 0.0]


def test_the_bracket_is_not_vacuous_in_the_middle():
    """A bracket that admitted everything would make property 2 decoration. At
    TONE 25 and 75 it is 4.3 and 3.0 dB wide, narrower than the machine's own
    7.3 dB span."""
    br = tre.bracket_db()
    for c in ("25", "75"):
        assert br[c][1] - br[c][0] < 5.0, (c, br[c])


# ---------------------------------------------------------------------------
# the verdict function's own controls: it must be able to report a miss
# ---------------------------------------------------------------------------
def _synthetic(anchored, h_ratio, ln_ratio=None):
    ln_ratio = ln_ratio or {c: 1.0 for c in tn.CODES}
    return {"h_minus_l_anchored_db": dict(anchored),
            "h_edt10_ratio": dict(h_ratio),
            "ln_edt10_ratio": dict(ln_ratio)}


def test_a_perfect_match_passes_every_property():
    ref = tre.fischer_curves()
    col = ref["50"]
    ours = _synthetic(col["h_minus_l_anchored_db"], col["h_edt10_ratio"])
    v = tre.verdict(ours, {"50": col})
    for name, p in v["properties"].items():
        assert p["ok"], (name, p)


def test_a_planted_four_dB_miss_is_reported_as_a_miss():
    """Step 8's wrong-then-right 4: a verdict that reports a match from two rows
    twelve dB apart. This is the control that makes that impossible here."""
    ref = tre.fischer_curves()
    col = ref["50"]
    bad = {c: col["h_minus_l_anchored_db"][c] + (0.0 if c == tre.ANCHOR else 4.0)
           for c in tn.CODES}
    v = tre.verdict(_synthetic(bad, col["h_edt10_ratio"]), {"50": col})
    assert not v["properties"]["h-minus-l-tracks-808"]["ok"]
    assert v["properties"]["h-minus-l-tracks-808"]["worst_db"] == pytest.approx(4.0, abs=1e-6)


def test_a_flat_curve_is_reported_as_not_monotone_and_not_tracking():
    ref = tre.fischer_curves()
    col = ref["50"]
    flat = {c: 0.0 for c in tn.CODES}
    v = tre.verdict(_synthetic(flat, {c: 1.0 for c in tn.CODES}), {"50": col})
    assert not v["properties"]["h-minus-l-monotone"]["ok"]
    assert not v["properties"]["h-minus-l-tracks-808"]["ok"]
    assert not v["properties"]["h-edt-falls-with-tone"]["ok"]


def test_a_reversed_curve_is_reported_as_not_monotone():
    ref = tre.fischer_curves()
    col = ref["50"]
    rev = {c: -col["h_minus_l_anchored_db"][c] for c in tn.CODES}
    v = tre.verdict(_synthetic(rev, col["h_edt10_ratio"]), {"50": col})
    assert not v["properties"]["h-minus-l-monotone"]["ok"]


def test_a_tone_dependent_low_band_decay_is_caught():
    ref = tre.fischer_curves()
    col = ref["50"]
    ln = {c: (1.0 if c == tre.ANCHOR else 2.5) for c in tn.CODES}
    v = tre.verdict(_synthetic(col["h_minus_l_anchored_db"], col["h_edt10_ratio"], ln),
                    {"50": col})
    assert not v["properties"]["ln-edt-tone-invariant"]["ok"]


def test_a_non_finite_difference_vanishes_from_the_verdicts_worst_case():
    """#2014's shape, measured on `verdict()` itself: max() drops a NaN that is
    not its first argument, so a reference cell that is not a number removes
    its TONE position from `h_minus_l_worst_db` and the column passes on the
    worst of the rest. `fischer_curves()` is what must refuse it first (next
    test); this is the false pass that refusal exists to prevent."""
    col = tre.fischer_curves()["50"]
    ours = _synthetic(col["h_minus_l_anchored_db"], col["h_edt10_ratio"])
    poisoned = {**col, "h_minus_l_anchored_db": {**col["h_minus_l_anchored_db"],
                                                 "75": float("nan")}}
    v = tre.verdict(ours, {"50": poisoned})
    assert math.isnan(v["columns"]["50"]["h_minus_l_anchored_delta_db"]["75"])
    assert v["properties"]["h-minus-l-tracks-808"]["ok"]
    assert v["properties"]["h-minus-l-tracks-808"]["worst_db"] == 0.0


@pytest.mark.parametrize("value, literal, field", [
    (float("nan"), "NaN", ("H_minus_L_db",)),
    (float("inf"), "Infinity", ("H", "edt10_ms")),
    (float("-inf"), "-Infinity", ("Ln", "edt10_ms"))])
def test_the_record_reader_refuses_a_non_finite_cell_naming_the_setting_and_field(
        tmp_path, value, literal, field):
    """CONTROL (#2014). json.loads admits a NaN or Infinity literal, and nothing
    between it and `verdict()`'s max() asserted finiteness. The refusal names
    the setting and the field; a neighbouring setting is left alone."""
    import json
    blob = json.loads((tre.ROOT / "docs" / "scorecard" / "cymbal-369" / "fischer.json").read_text())
    cell = blob["CY7550"]
    for name in field[:-1]:
        cell = cell[name]
    cell[field[-1]] = value
    bad = tmp_path / "fischer.json"
    bad.write_text(json.dumps(blob))
    assert f'"{field[-1]}": {literal}' in bad.read_text()   # the literal is what a reader meets
    with pytest.raises(tre.Refused) as exc:
        tre.fischer_curves(bad)
    assert "CY7550." + ".".join(field) in str(exc.value)
    assert "CY5050." not in str(exc.value)


def test_the_verdict_reports_every_one_of_the_25_settings():
    """Acceptance 3 says report every setting, and says which are development."""
    ref = tre.fischer_curves()
    col = ref["50"]
    v = tre.verdict(_synthetic(col["h_minus_l_anchored_db"], col["h_edt10_ratio"]), ref)
    seen = {s for c in v["columns"].values() for s in c["settings"].values()}
    assert len(seen) == 25
    assert set(cb.DEVELOPMENT) | set(cb.CONFIRMATION) == seen
    n_dev = sum(1 for c in v["columns"].values() for s in c["split"].values()
                if s == "development")
    assert n_dev == len(cb.DEVELOPMENT) == 9


def _bands(hml=-1.0, h_ms=500.0, ln_ms=500.0):
    return {"H_minus_L_db": hml, "H": {"edt10_ms": h_ms}, "Ln": {"edt10_ms": ln_ms}}


def _measured_edt(ms, sr):
    # Place the last large sample immediately before the desired crossing.
    # The second pulse leaves less than a tenth of the energy in the tail.
    crossing = round(ms * sr / 1000)
    signal = np.zeros(crossing + sr // 4)
    signal[crossing - 1] = 1.0
    signal[crossing + 100] = 0.2
    measured = cb.band_decay(signal, sr)["edt10_ms"]
    assert measured == ms
    return measured


def _boundary_verdict(monkeypatch, tmp_path, candidate, reference):
    # Plant measurements before either producer anchors or rounds. Only the
    # intersection of TONE 10 and DECAY 25 can miss the tracking bounds.
    anchor = _bands()
    ref_anchor = _bands(hml=-2.0)
    other_column = _bands(hml=candidate["H_minus_L_db"], h_ms=600.0)
    fischer = {}
    for dec in tre.CODES:
        for tone in tre.CODES:
            row = reference if dec == "25" else other_column
            fischer[f"CY{tone}{dec}"] = row if tone == "10" else ref_anchor
    path = tmp_path / "fischer.json"
    path.write_text(json.dumps(fischer))
    refs = tre.fischer_curves(path)

    monkeypatch.setattr(tre, "kit_at", lambda levels, code: (code, {}))
    monkeypatch.setattr(tre, "render_r4", lambda code: (code, 48000))
    monkeypatch.setattr(rc, "prepare", lambda code, sr, *, side: code)
    monkeypatch.setattr(cb, "measure", lambda code, sr: candidate if code == "10" else anchor)
    ours = tre.measure_render({})
    return ours, tre.verdict(ours, refs)


@pytest.mark.parametrize("input_db, measured_db, delta, passes", [
    (3.0014, 3.001, 3.000, True), (3.0016, 3.002, 3.001, False),
])
def test_h_minus_l_boundary_on_the_frozen_measurement_grid(
        monkeypatch, tmp_path, input_db, measured_db, delta, passes):
    # Give the actual instrument known H and L energies at its filter outputs.
    # H-L and the anchor differences are all on the 0.001 dB grid.
    def measure_hml(db):
        def band_signal(y, sr, lo, hi):
            gain_db = {cb.TOTAL: 0, cb.BANDS["H"]: db - 10}.get((lo, hi), -10)
            return np.array([10**(gain_db / 20)])
        with monkeypatch.context() as patch:
            patch.setattr(cb, "_bp", band_signal)
            patch.setattr(cb, "band_decay", lambda x, sr: {"edt10_ms": 500.0})
            return cb.measure([1.0], 48000)

    candidate, reference = measure_hml(input_db), measure_hml(-0.999)
    assert candidate["H_minus_L_db"] == measured_db
    assert reference["H_minus_L_db"] == -0.999
    ours, verdict = _boundary_verdict(monkeypatch, tmp_path, candidate, reference)
    assert ours["h_minus_l_anchored_db"]["10"] == round(measured_db + 1, 3)
    col = verdict["columns"]["25"]
    assert col["h_minus_l_anchored_delta_db"]["10"] == delta
    assert col["h_minus_l_ok"] is passes
    assert all(v["h_minus_l_ok"] for d, v in verdict["columns"].items() if d != "25")
    assert verdict["properties"]["h-minus-l-tracks-808"]["ok"] is passes


@pytest.mark.parametrize("candidate_ms, fischer_ms, passes", [
    (525.0, 350.0, True),      # exactly +50%, including after division by the anchors
    (750.02, 500.0, False),    # candidate ratio rounds to 1.5000
    (750.0, 499.98, False),    # reference ratio rounds to 1.0000
    (825.10, 550.05, False),   # even the exact ratios give an error displayed as 0.5000
])
def test_h_edt10_boundary_before_both_ratio_roundings(
        monkeypatch, tmp_path, candidate_ms, fischer_ms, passes):
    candidate = _bands(h_ms=_measured_edt(candidate_ms, 48000))
    reference = _bands(h_ms=_measured_edt(fischer_ms, 44100))
    _, verdict = _boundary_verdict(monkeypatch, tmp_path, candidate, reference)
    col = verdict["columns"]["25"]
    assert col["h_edt10_ok"] is passes
    assert all(v["h_edt10_ok"] for d, v in verdict["columns"].items() if d != "25")
    assert verdict["properties"]["h-edt-tracks-808"]["ok"] is passes


@pytest.mark.parametrize("ms, displayed, passes", [
    (750.0, 1.5, True), (750.02, 1.5, False), (250.0, 0.5, True), (249.98, 0.5, False),
])
def test_ln_edt10_invariance_boundary_before_ratio_rounding(monkeypatch, tmp_path, ms,
                                                           displayed, passes):
    candidate = _bands(ln_ms=_measured_edt(ms, 48000))
    ours, verdict = _boundary_verdict(monkeypatch, tmp_path, candidate, _bands())
    prop = verdict["properties"]["ln-edt-tone-invariant"]
    assert ours["ln_edt10_ratio"]["10"] == prop["value"]["10"] == displayed
    assert prop["ok"] is passes


def test_the_bounds_are_step_9s_bounds_unchanged():
    import cymbal_tone_knob as ctk
    assert tre.BOUND_DB == ctk.BOUND_DB == 3.0
    assert tre.TIME_TOL == ctk.TIME_TOL == 0.50


# ---------------------------------------------------------------------------
# superposition, and the requirement it gates
# ---------------------------------------------------------------------------
def test_superposition_reproduces_a_planted_linear_mix_exactly():
    """The known answer for `predict_anchored`: build shares whose linear mix IS
    the prediction, and the check must read zero error."""
    shares = {"low": {"L": 1.0, "H": 0.01},
              "decay": {"L": 1e-3, "H": 1.0},
              "short": {"L": 1e-5, "H": 0.3}}
    pred = tre.predict_anchored(shares)
    chk = tre.superposition_check(shares, pred)
    assert chk["ok"] and chk["worst_db"] == 0.0


def test_the_requirement_recovers_a_planted_offset():
    """Plant a short-band offset, generate the curve it produces, and the solver
    must read the offset back to the grid step."""
    shares = {"low": {"L": 1.0, "H": 0.01},
              "decay": {"L": 1e-3, "H": 1.0},
              "short": {"L": 1e-5, "H": 0.3}}
    planted = 12.0
    target = tre.predict_anchored(shares, {"short": planted})
    got = tre.required_short_band_offset(shares, target)
    assert got["offset_db"] == pytest.approx(planted, abs=0.25)
    assert got["worst_residual_db"] < 1e-6


def test_raising_the_short_band_is_what_moves_the_curve():
    """`predict_anchored` must actually respond to the offset, or the requirement
    above would be unfalsifiable."""
    shares = {"low": {"L": 1.0, "H": 0.01},
              "decay": {"L": 1e-3, "H": 1.0},
              "short": {"L": 1e-5, "H": 0.3}}
    a = tre.predict_anchored(shares)["10"]
    b = tre.predict_anchored(shares, {"short": 15.0})["10"]
    assert b > a + 1.0, (a, b)


def test_a_broken_superposition_gates_the_requirement():
    """The recorded run refuses the requirement, because the swing VCAs clip and
    a linear mix of the separately-rendered bands misses the render's own curve
    by 1.26 dB against a 0.5 dB bound. That gating must be real."""
    shares = {"low": {"L": 1.0, "H": 0.01},
              "decay": {"L": 1e-3, "H": 1.0},
              "short": {"L": 1e-5, "H": 0.3}}
    pred = tre.predict_anchored(shares)
    measured = {c: (0.0 if c == tre.ANCHOR else pred[c] + 2.0) for c in tn.CODES}
    assert not tre.superposition_check(shares, measured)["ok"]


def test_cy_owned_addresses_excludes_every_shared_register():
    """The hats share the 7.1 kHz band-pass (M_HATBP) and, in the shipped kit,
    the closed hat's own high-pass carries the cymbal's short band. Neither may
    be claimed as the cymbal's."""
    owned = tre.cy_owned_addresses()
    for m in (dx.M_HATBP, dx.M_CHHP, dx.M_OHHP):
        for f in range(4):
            assert dx.A_MODE + m * dx.MODE_STRIDE + f not in owned, m
    for e in (dx.E_CH, dx.E_OH):
        for f in range(4):
            assert dx.A_ENV + e * dx.ENV_STRIDE + f not in owned, e


# ---------------------------------------------------------------------------
# the committed evidence record
# ---------------------------------------------------------------------------
RECORD = ROOT / "docs" / "scorecard" / "cymbal-369" / "tone-render" / "tone-render.json"
README = ROOT / "docs" / "scorecard" / "cymbal-369" / "tone-render" / "README.md"
MODEL = ROOT / "model" / "cymbal_candidate.py"


def _git(*args):
    """(returncode, stdout). Never raises: a repository this test cannot read is
    a REFUSAL to report, not a contradiction to assert."""
    import subprocess
    try:
        r = subprocess.run(["git", *args], cwd=ROOT, capture_output=True,
                           text=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as exc:      # pragma: no cover
        return 127, str(exc)
    return r.returncode, r.stdout


def _provenance_records() -> list:
    """Every committed scorecard record carrying BOTH provenance fields."""
    import json
    out = []
    for p in sorted((ROOT / "docs" / "scorecard").rglob("*.json")):
        try:
            d = json.loads(p.read_text())
        except (ValueError, OSError):
            continue
        if isinstance(d, dict) and "commit" in d and "sources_dirty" in d:
            out.append((p, d))
    return out


def test_no_committed_scorecard_record_was_produced_from_a_dirty_tree():
    """#429: `tone-render.json` was the one record in eleven whose own
    provenance said its figures could not be reproduced from any commit --
    `sources_dirty: true`, at a commit whose tree predates the revision-4 model
    change it was measuring. The field that exists to tell a reader that was
    doing its job, and nothing was reading it.

    Generalised to every record that carries the two fields, so the next one
    cannot regress the same way. It is deliberately NOT generalised to commit
    reachability: three of the records here name commits that are not in this
    clone at all (feature branches that merged under different shas), so an
    ancestry gate over all of them would be unsatisfiable -- and an
    unsatisfiable gate trains everyone to ignore gates."""
    recs = _provenance_records()
    assert len(recs) >= 11, f"expected the scorecard's provenance records; found {len(recs)}"
    dirty = [str(p.relative_to(ROOT)) for p, d in recs if d["sources_dirty"] is not False]
    assert not dirty, ("records whose sources were dirty when they were written: "
                       + ", ".join(dirty))
    malformed = [str(p.relative_to(ROOT)) for p, d in recs
                 if not (isinstance(d["commit"], str) and len(d["commit"]) == 40)]
    assert not malformed, malformed


@pytest.mark.skipif(not RECORD.exists(), reason="the render record is not committed")
def test_the_render_record_is_reproducible_from_a_commit_in_this_history():
    """The record's own commit must be reachable from HEAD and its tree must
    contain the model revision the write-up is about. The committed record
    named `28db319a`, which is in the history but whose `cymbal_candidate.py`
    has no revision 4 -- so every headline figure of step 10 was unreachable
    from any commit in the PR that reported it."""
    import json
    d = json.loads(RECORD.read_text())
    sha = d["commit"]
    if _git("cat-file", "-e", f"{sha}^{{commit}}")[0] != 0:
        pytest.skip(f"REFUSED: commit {sha[:8]} is not in this clone "
                    "(shallow checkout or a pruned branch) -- cannot answer")
    assert _git("merge-base", "--is-ancestor", sha, "HEAD")[0] == 0, (
        f"{sha[:8]} is not an ancestor of HEAD: the record cannot be "
        "reproduced from this history")
    rc, text = _git("show", f"{sha}:model/cymbal_candidate.py")
    assert rc == 0, f"model/cymbal_candidate.py is absent at {sha[:8]}"
    assert "REVISION 4" in text.upper(), (
        f"the tree at {sha[:8]} has no revision 4 of the model, so it cannot "
        "be the tree that produced this record")


@pytest.mark.skipif(not RECORD.exists(), reason="the render record is not committed")
def test_every_recorded_property_flag_is_a_real_boolean():
    """`h-edt-falls-with-tone` serialised as `1.0`, not `true`: `x < 1.0 and
    y > 1.0` returns the second operand, which was an np.bool_, and
    `json.dumps(..., default=float)` sent it through the float fallback. Truthy,
    so every consumer worked -- and an `is True` assertion on it would not."""
    import json
    d = json.loads(RECORD.read_text())
    for name, p in d["verdict"]["properties"].items():
        assert isinstance(p["ok"], bool), (name, type(p["ok"]).__name__, p["ok"])
    for col in d["verdict"]["columns"].values():
        assert isinstance(col["h_minus_l_ok"], bool) and isinstance(col["h_edt10_ok"], bool)
    assert isinstance(d["preservation"]["ok"], bool)
    assert isinstance(d["superposition"]["ok"], bool)


def test_replaying_the_recorded_milliseconds_preserves_the_candidate_verdict():
    record = json.loads(RECORD.read_text())
    got = tre.verdict(record["render"], record["fischer"])
    saved = record["verdict"]
    assert got["properties"] == saved["properties"]
    for dec, col in got["columns"].items():
        for key in ("h_minus_l_anchored_delta_db", "h_minus_l_worst_db",
                    "h_minus_l_ok", "h_edt10_ok"):
            assert col[key] == saved["columns"][dec][key]
    # CY1050: 142.98/147.25 against the recorded Fischer ratio. Premature
    # rounding gave 0.4665. Both the row and its maximum display four places.
    assert got["columns"]["50"]["h_edt10_ratio_rel_err"]["10"] == 0.4666
    assert got["columns"]["50"]["h_edt10_worst_rel"] == 0.4666


def test_the_verdicts_flags_are_booleans_before_they_are_serialised():
    """...and the same thing checked at the source, so a record regenerated on a
    different numpy cannot reintroduce it.

    The per-column flags are here because the first pass at #429 fixed only the
    property the issue named. `h_edt10_ok` has the identical defect from the
    identical cause -- `d_hed`'s values come from a numpy ratio, so
    `max(...) <= TIME_TOL` is a numpy comparison -- and it survived a `bool()`
    cast aimed at one site. That is what made a per-site cast the wrong fix."""
    ref = tre.fischer_curves()
    col = ref["50"]
    v = tre.verdict(_synthetic(col["h_minus_l_anchored_db"], col["h_edt10_ratio"]), ref)
    for name, p in v["properties"].items():
        assert type(p["ok"]) is bool, (name, type(p["ok"]).__name__)
    for dec, c in v["columns"].items():
        assert type(c["h_minus_l_ok"]) is bool, (dec, type(c["h_minus_l_ok"]).__name__)
        assert type(c["h_edt10_ok"]) is bool, (dec, type(c["h_edt10_ok"]).__name__)


def test_the_serialiser_cannot_turn_a_flag_into_a_number():
    """The root cause, tested where it lives rather than at each of its outlets:
    `default=float` served every numpy scalar, and `float(np.True_)` is `1.0`.
    The first two assertions are the injected control -- they state what the old
    default did, so this test would have been red before the fix and cannot pass
    by accident afterwards."""
    import json
    import numpy as np
    assert json.dumps(np.True_, default=float) == "1.0"           # the defect
    assert json.dumps(np.float64(0.5), default=float) == "0.5"    # ...and why it looked fine
    assert json.dumps(np.True_, default=tn.json_leaf) == "true"
    assert json.dumps(np.False_, default=tn.json_leaf) == "false"
    assert json.dumps(np.int64(20), default=tn.json_leaf) == "20"
    assert json.dumps(np.float64(0.5), default=tn.json_leaf) == "0.5"
    # a nested flag, which is how it actually reached the record
    assert json.dumps({"ok": np.True_}, default=tn.json_leaf) == '{"ok": true}'


def test_the_808s_decay_columns_agree_to_what_the_writeup_says():
    """The DECAY confound the write-up bounds rather than assumes. Both figures
    it quotes -- the worst cross-column disagreement and the range of the
    columns' own spans -- are re-derived from `fischer_curves()` here, because
    #429 found both stated wrong (0.5 dB for a computed 0.601, and 7.15 for a
    7.14 that was read off a rounded table)."""
    import re
    ref = tre.fischer_curves()
    cols = {k: v["h_minus_l_anchored_db"] for k, v in ref.items()}
    worst = max(max(c[t] for c in cols.values()) - min(c[t] for c in cols.values())
                for t in tn.CODES)
    spans = [max(c.values()) - min(c.values()) for c in cols.values()]
    assert worst == pytest.approx(0.601, abs=5e-4), worst
    assert min(spans) == pytest.approx(7.143, abs=5e-4), spans
    assert max(spans) == pytest.approx(8.086, abs=5e-4), spans

    flat = re.sub(r"\s+", " ", README.read_text())
    m = re.findall(r"DECAY columns to \*\*([\d.]+) dB\*\*.*?spans run ([\d.]+)–([\d.]+) dB",
                   flat)
    assert len(m) == 1, "the DECAY-confound sentence moved; it is now unchecked"
    got = [float(x) for x in m[0]]
    assert got[0] == pytest.approx(round(worst, 3), abs=5e-4), got
    assert got[1] == pytest.approx(min(spans), abs=5e-3), got
    assert got[2] == pytest.approx(max(spans), abs=5e-3), got

    d = re.findall(r"the same to within ([\d.]+) dB in all five of its DECAY columns",
                   re.sub(r"\s+", " ", MODEL.read_text()))
    assert len(d) == 1 and float(d[0]) == pytest.approx(round(worst, 3), abs=5e-4), d


@pytest.mark.skipif(not RECORD.exists(), reason="the render record is not committed")
def test_the_committed_record_says_what_the_writeup_says():
    import json
    d = json.loads(RECORD.read_text())
    assert d["preservation_complete"] is True
    assert d["sources_dirty"] is False
    assert d["preservation"]["ok"] is True
    assert d["precondition"]["budget"]["modes"] == 20
    # the headline: monotone and inside the bracket, but not tracking
    p = d["verdict"]["properties"]
    assert p["h-minus-l-monotone"]["ok"] and p["h-minus-l-in-bracket"]["ok"]
    assert not p["h-minus-l-tracks-808"]["ok"]
    assert not p["h-edt-tracks-808"]["ok"]
    # ...and the mechanism: the short band holds almost none of H
    sh = d["band_shares"]
    assert 10 * math.log10(sh["short"]["H"] / sh["decay"]["H"]) < -8.0
    assert sh["low"]["H"] > sh["short"]["H"]
    # ...and the one-number requirement was REFUSED, not reported
    assert d["superposition"]["ok"] is False
    assert d["required_short_band_offset"] is None


# ===========================================================================
# #413: the knob renderer on the SHIPPED structure
# ===========================================================================
# Registers first (free, exact); the renders after (minutes, module-cached).
import numpy as np                      # noqa: E402
import run_case as rc                   # noqa: E402
import cymbal_vca_drive as vd           # noqa: E402

TEST_SECONDS = 5.0


def _good_row():
    return {d: {"H_edt10_ms": h, "L_edt10_ms": l, "H_t20_late_ms": None, "L_t20_late_ms": None}
            for d, h, l in zip(tre.DECAY_ORDER, (80, 151, 268, 330, 405), (287, 573, 869, 1798, 1810))}


_ALL_DISTINCT = {p: False for p in [("00", "25"), ("25", "50"), ("50", "75"), ("75", "10"), ("00", "10")]}
_FISCHER = dict(zip(tre.DECAY_ORDER, (265.0, 432.0, 721.0, 962.0, 1094.0)))


# ---- start red: a no-op knob, a saturated knob and a non-finite number -------
def test_a_noop_knob_is_red():
    """A stub CY branch that ignores DECAY renders five identical waveforms with
    five identical measures. Every property that is about DECAY moving must be
    FAIL, not PASS and not REFUSED."""
    flat = {d: {"H_edt10_ms": 151.0, "L_edt10_ms": 573.0, "H_t20_late_ms": None,
                "L_t20_late_ms": None} for d in tre.DECAY_ORDER}
    ident = {p: True for p in _ALL_DISTINCT}
    v = tre.decay_row_verdict(flat, ident, _FISCHER)
    for k in ("distinct-renders", "h-edt10-rises", "l-edt10-rises", "h-edt10-direction-matches-808"):
        assert v[k]["status"] == tre.FAIL, (k, v[k])


def test_a_clean_row_passes_and_the_late_t20_is_refused_not_passed():
    v = tre.decay_row_verdict(_good_row(), dict(_ALL_DISTINCT), _FISCHER)
    for k in ("distinct-renders", "h-edt10-rises", "l-edt10-rises", "h-edt10-direction-matches-808"):
        assert v[k]["status"] == tre.PASS, (k, v[k])
    assert v["late-t20"]["status"] == tre.REFUSED     # nothing qualified in this row


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), None])
def test_a_non_finite_measure_is_refused_never_passed(bad):
    row = _good_row()
    row["50"]["H_edt10_ms"] = bad
    v = tre.decay_row_verdict(row, dict(_ALL_DISTINCT), _FISCHER)
    assert v["h-edt10-rises"]["status"] == tre.REFUSED
    assert v["h-edt10-direction-matches-808"]["status"] == tre.REFUSED


def test_a_bool_edt10_is_refused_not_read_as_one_millisecond():
    """bool is an int subclass: `True` passed the old _finite as the number 1.0
    and the verdict ran on it (#718). A flag is not a measurement."""
    for slot in ("H_edt10_ms", "L_edt10_ms"):
        row = _good_row()
        row["50"][slot] = True
        v = tre.decay_row_verdict(row, dict(_ALL_DISTINCT), _FISCHER)
        assert v["h-edt10-rises" if slot[0] == "H" else "l-edt10-rises"]["status"] == tre.REFUSED


def test_a_plateau_in_the_808_establishes_no_direction_but_a_reversal_still_fails():
    plateau = dict(_FISCHER, **{"10": _FISCHER["75"] * 0.995})       # the TONE-10 row's shape
    v = tre.decay_row_verdict(_good_row(), dict(_ALL_DISTINCT), plateau)
    p = v["h-edt10-direction-matches-808"]
    assert p["status"] == tre.PASS and p["undetermined_steps"] == ["75->10"]
    reversed_ours = _good_row()
    reversed_ours["50"]["H_edt10_ms"], reversed_ours["75"]["H_edt10_ms"] = 330, 268     # a real reversal
    v = tre.decay_row_verdict(reversed_ours, dict(_ALL_DISTINCT), _FISCHER)
    assert v["h-edt10-direction-matches-808"]["status"] == tre.FAIL
    flat = {d: 100.0 for d in tre.DECAY_ORDER}                                          # no direction at all
    v = tre.decay_row_verdict(_good_row(), dict(_ALL_DISTINCT), flat)
    assert v["h-edt10-direction-matches-808"]["status"] == tre.REFUSED


def test_a_missing_audio_comparison_is_refused():
    v = tre.decay_row_verdict(_good_row(), {}, _FISCHER)
    assert v["distinct-renders"]["status"] == tre.REFUSED


def test_the_late_t20_is_checked_where_it_qualifies():
    row = _good_row()
    for d, t in (("00", 570.0), ("25", 1232.0), ("50", 600.0)):      # falls: wrong
        row[d]["L_t20_late_ms"] = t
    v = tre.decay_row_verdict(row, dict(_ALL_DISTINCT), _FISCHER)
    assert v["late-t20"]["bands"]["L"]["status"] == tre.REFUSED
    assert v["late-t20"]["bands"]["L"]["monotone_where_qualified"] is False
    assert v["late-t20"]["status"] == tre.REFUSED   # refusals outrank an unqualified FAIL here


# ---- the register image ------------------------------------------------------
def test_the_anchor_writes_nothing_for_any_of_the_sixteen_sounds():
    for s in dx.SOUND_NAMES:
        assert dict(cc.shipped_knob_kit(cc.TONE_ANCHOR, cc.DECAY_ANCHOR, sound=s)) \
            == dict(dx.kit_with_sounds(s)), s


def test_decay_scale_is_strictly_increasing_and_one_at_the_anchor():
    k = [cc.decay_scale(d) for d in tre.DECAY_ORDER]
    assert all(b > a for a, b in zip(k, k[1:])) and cc.decay_scale(cc.DECAY_ANCHOR) == 1.0


def test_the_five_decay_images_are_pairwise_distinct():
    imgs = [tuple(cc.shipped_knob_kit(cc.TONE_ANCHOR, d)) for d in tre.DECAY_ORDER]
    assert len(set(imgs)) == 5


def test_the_decay_network_is_the_vca_drive_tools():
    res = {d: ohm for _, _, ohm, d in vd.ENV_RES}
    assert cc.DECAY_R93_OHM == res["R93"] and cc.DECAY_VR2_OHM == vd.ENV_POT["ohm"]


def test_nothing_outside_the_cymbal_envelopes_is_ever_written():
    own = cc.shipped_knob_owned_addresses()
    for t in tre.CODES:
        for d in tre.DECAY_ORDER:
            r = tre.owned_addresses_check(t, d)
            assert r["status"] == tre.PASS, (t, d, r["stray"])
    # and the check can fail: widen a write by hand
    base = dict(dx.kit_with_sounds("CY"))
    assert dx.A_MODE + dx.M_CYHI * dx.MODE_STRIDE + 2 not in own and base


def test_an_unknown_knob_position_is_refused_not_snapped():
    for bad in (3.0, "99", 11):
        with pytest.raises(cc.Refused):
            cc.shipped_knob_kit(bad, "25")
        with pytest.raises(cc.Refused):
            cc.shipped_knob_kit("50", bad)


def test_the_register_floor_is_what_the_old_path_hit():
    """The Q0.16 rate register cannot express a time constant longer than
    2^16 / SR = 1.365 s. The old path asked E_CYL for k * 500 ms with k up to 8,
    so DECAY 7.5 and 10.0 both landed on the floor. The CURRENT law asks for
    1.0 and 1.27 s there: the second is below the floor's tau but the register
    quantises it onto the same code -- recorded, not fixed."""
    f = tre.rate_register_floor()
    assert f["slowest_tau_s"] == pytest.approx(1.3653, abs=1e-3)
    # old path's clamp, executed against the register: k=8 and k=4 are one code
    assert dx.rate_reg(dx.CY_TAU_LOW * 8.0) == dx.rate_reg(dx.CY_TAU_LOW * 4.0) == 1
    # the current law: E_CYL's rate code at 7.5 and 10.0 is the same floor code,
    # E_CYD's is not -- which is why the two positions still differ
    p = f["positions"]
    assert p["75"]["E_CYL"]["rate_reg"] == p["10"]["E_CYL"]["rate_reg"] == 1
    assert p["75"]["E_CYD"]["rate_reg"] != p["10"]["E_CYD"]["rate_reg"]


# ---- renders -----------------------------------------------------------------
@pytest.fixture(scope="module")
def clean_row():
    return tre.sweep_row(cc.TONE_ANCHOR, seconds=TEST_SECONDS)


def test_the_anchor_render_is_render_drum_solo_bit_for_bit():
    r = tre.anchor_equivalence()
    assert r["registers_differing"] == [] and r["audio_bit_identical"] and r["status"] == tre.PASS


def test_the_clean_row_passes_every_decay_property(clean_row):
    row, ident, _ = clean_row
    v = tre.decay_row_verdict(row, ident, tre.fischer_h_edt(cc.TONE_ANCHOR))
    for k in ("distinct-renders", "h-edt10-rises", "l-edt10-rises", "h-edt10-direction-matches-808"):
        assert v[k]["status"] == tre.PASS, (k, v[k])
    assert not any(ident.values())


def test_the_historical_saturation_is_caught(clean_row):
    """THE CONTROL. DECAY 10.0 given 7.5's scale: builds, executes, renders
    7.5 and 10.0 bit-identical, and the DECAY properties go red while the clean
    row above passes. `blind` is what the mutant does NOT move."""
    _, _, clean_audio = clean_row
    mrow, mident, maudio = tre.sweep_row(cc.TONE_ANCHOR, kit_fn=tre.saturated_kit,
                                         seconds=TEST_SECONDS,
                                         _audio={d: clean_audio[d] for d in ("00", "25", "50")})
    assert tre.saturated_kit("50", "10") == tre.saturated_kit("50", "75")       # it activated
    assert tre.saturated_kit("50", "10") != cc.shipped_knob_kit("50", "10")     # and is not the clean path
    assert mident[("75", "10")] is True
    v = tre.decay_row_verdict(mrow, mident, tre.fischer_h_edt(cc.TONE_ANCHOR))
    assert v["distinct-renders"]["status"] == tre.FAIL
    assert v["h-edt10-rises"]["status"] == tre.FAIL
    assert v["l-edt10-rises"]["status"] == tre.FAIL
    # blind: endpoints 00 vs 10 are still distinct, so a gate that compared only
    # the endpoints would have passed this mutant
    assert ("00", "10") in mident and mident[("00", "10")] is False
    assert v["distinct-renders"]["identical_pairs"] == ["75=10"]


def test_the_hats_are_bit_exact_at_the_corners():
    res = tre.hat_preservation(tones=("00", "10"), decays=("00", "10"))
    assert res and all(res.values()), res


# ---- the committed #413 knob-render record -----------------------------------
# The render tests above run only the TONE-50 row (a row is minutes). These read
# the committed record so a regression in the other four rows, or a late-T20
# claim, turns something red without rendering. They recompute every verdict
# from the record's own measured numbers with the CURRENT verdict function, so
# a hand-edited status cannot pass and a gate change that would flip a recorded
# row cannot land silently.
KNOB_RECORD = ROOT / "docs" / "scorecard" / "cymbal-369" / "knob-render" / "knob-render.json"
_EDT_GATES = ("h-edt10-rises", "l-edt10-rises", "h-edt10-direction-matches-808")
_knob_skip = pytest.mark.skipif(not KNOB_RECORD.exists(), reason="the knob-render record is not committed")


def _knob_record() -> dict:
    import json
    return json.loads(KNOB_RECORD.read_text())


def _recorded_identical(verdict: dict) -> dict:
    pairs = list(zip(tre.DECAY_ORDER, tre.DECAY_ORDER[1:])) + [(tre.DECAY_ORDER[0], tre.DECAY_ORDER[-1])]
    same = set(verdict["distinct-renders"]["identical_pairs"])
    return {(a, b): f"{a}={b}" in same for a, b in pairs}


def _recompute(d: dict, tone: str, row: dict | None = None) -> dict:
    return tre.decay_row_verdict(row if row is not None else d["rows"][tone],
                                 _recorded_identical(d["verdicts"][tone]),
                                 tre.fischer_h_edt(tone))


@_knob_skip
def test_the_committed_knob_record_covers_every_tone_row_and_passes_the_edt10_gate():
    d = _knob_record()
    assert sorted(d["rows"]) == sorted(tre.CODES) == sorted(d["verdicts"])
    for t in tre.CODES:
        assert sorted(d["rows"][t]) == sorted(tre.DECAY_ORDER), t
        rec = d["verdicts"][t]
        assert rec["distinct-renders"]["status"] == tre.PASS, t
        assert rec["distinct-renders"]["identical_pairs"] == [], t
        v = _recompute(d, t)
        for k in _EDT_GATES:
            assert v[k]["status"] == tre.PASS, (t, k, v[k])
            assert rec[k]["status"] == v[k]["status"], (t, k, "recorded status != recomputed")


@_knob_skip
def test_the_committed_knob_record_keeps_the_late_t20_gap_visible():
    """#413 item 3 is NOT met (tracked by #656). No row may claim a late-T20
    PASS, the recorded statuses must be what the numbers give, and TONE 00's
    L reversal on the E_CYL rate floor stays a FAIL. When #656 lands this test
    is meant to go red and be rewritten against the new record."""
    d = _knob_record()
    for t in tre.CODES:
        v = _recompute(d, t)["late-t20"]
        rec = d["verdicts"][t]["late-t20"]
        assert v["status"] != tre.PASS and rec["status"] == v["status"], (t, rec["status"], v["status"])
        for b in ("H", "L"):
            assert rec["bands"][b]["status"] == v["bands"][b]["status"], (t, b)
    l00 = d["verdicts"]["00"]["late-t20"]["bands"]["L"]
    assert l00["status"] == tre.FAIL and l00["refused_at"] == []
    assert l00["values"]["75"] == pytest.approx(3653.91) and l00["values"]["10"] == pytest.approx(3648.81)
    floor = d["rate_register_floor"]["positions"]
    assert [floor[x]["E_CYL"]["at_floor"] for x in tre.DECAY_ORDER] == [False, False, False, True, True]


@_knob_skip
def test_the_knob_record_check_turns_red_on_a_planted_regression_off_the_anchor_row():
    """The control for the two tests above: a reversal planted in a non-TONE-50
    row (which no render test here exercises) must make the recompute FAIL."""
    import copy
    d = _knob_record()
    for t in [c for c in tre.CODES if c != cc.TONE_ANCHOR]:
        row = copy.deepcopy(d["rows"][t])
        row["50"]["H_edt10_ms"], row["75"]["H_edt10_ms"] = row["75"]["H_edt10_ms"], row["50"]["H_edt10_ms"]
        row["25"]["L_edt10_ms"] = row["00"]["L_edt10_ms"]
        v = _recompute(d, t, row)
        assert v["h-edt10-rises"]["status"] == tre.FAIL, t
        assert v["l-edt10-rises"]["status"] == tre.FAIL, t
        assert v["h-edt10-direction-matches-808"]["status"] == tre.FAIL, t


# ---- the command's own exit decision (run_knob_render, not just the verdict) --
# The record tests above recompute verdicts from committed numbers; none of them
# reaches the EXIT the command itself returns. These do, with every expensive
# render behind run_knob_render replaced by fakes.
_IDENT_PAIRS = dict(_ALL_DISTINCT)
_ALL_IDENTICAL = {p: True for p in _ALL_DISTINCT}
_MUTANT_MUST_REDDEN = ("distinct-renders", "h-edt10-rises", "l-edt10-rises")


def _flat_row():
    return {d: {"H_edt10_ms": 151.0, "L_edt10_ms": 573.0, "H_t20_late_ms": None,
                "L_t20_late_ms": None} for d in tre.DECAY_ORDER}


def _install_knob_fakes(monkeypatch, *, clean_row, clean_ident, mutant_row, mutant_ident):
    """`clean_row` is what every real TONE row measures, `mutant_row` what the
    saturation control measures; the ident maps say which DECAY pairs rendered
    identical audio. Returns the sweep_row calls (True = a clean row)."""
    import copy
    calls = []

    def fake_sweep(tone, kit_fn=None, seconds=tre.SWEEP_SECONDS, decays=tre.DECAY_ORDER,
                   _audio=None):
        calls.append(kit_fn is None)
        row, ident = (clean_row, clean_ident) if kit_fn is None else (mutant_row, mutant_ident)
        return copy.deepcopy(row), dict(ident), {d: np.zeros(2) for d in decays}

    monkeypatch.setattr(tre, "sweep_row", fake_sweep)
    monkeypatch.setattr(tre, "anchor_equivalence",
                        lambda: {"registers_differing": [], "audio_bit_identical": True,
                                 "status": tre.PASS})
    monkeypatch.setattr(tre, "owned_addresses_check",
                        lambda t, d: {"stray": {}, "status": tre.PASS})
    monkeypatch.setattr(tre, "hat_preservation", lambda **k: {"OH@TONE00/DECAY00": True})
    monkeypatch.setattr(tre, "fischer_h_edt", lambda t, path=None: dict(_FISCHER))
    return calls


def _run_knob_render(monkeypatch, tmp_path, **kw):
    import json
    calls = _install_knob_fakes(monkeypatch, **kw)
    out = tmp_path / "knob-render.json"
    code = tre.run_knob_render(out)
    assert calls == [True] * len(tre.CODES) + [False], calls   # five rows, then the control
    return code, json.loads(out.read_text())


def test_knob_render_exits_zero_only_with_every_declared_property_green(monkeypatch, tmp_path):
    """The deferred late-T20 FAIL (#656) stays visible in the record and does
    NOT gate: TONE 00's L band rises then falls where it qualifies, everything
    the command enforces is green, and the run exits 0."""
    clean = _good_row()
    for d, v in zip(tre.DECAY_ORDER, (3653.91, 3700.0, 3750.0, 3800.0, 3648.81)):
        clean[d]["L_t20_late_ms"] = v
    code, rec = _run_knob_render(monkeypatch, tmp_path,
                                 clean_row=clean, clean_ident=_IDENT_PAIRS,
                                 mutant_row=_flat_row(), mutant_ident=_ALL_IDENTICAL)
    assert code == 0
    assert rec["verdicts"]["00"]["late-t20"]["status"] == tre.FAIL    # reported, not buried
    assert set(rec["saturation_control"]["red"]) == set(_MUTANT_MUST_REDDEN) \
        | {"h-edt10-direction-matches-808"}
    assert rec["saturation_control"]["misses"] == []


def test_knob_render_is_red_on_a_failed_clean_decay_verdict(monkeypatch, tmp_path):
    """A clean row whose EDT10 does not rise (the old path's flat 7.5 == 10.0)
    must fail the command, not only the verdict helper."""
    code, rec = _run_knob_render(monkeypatch, tmp_path,
                                 clean_row=_flat_row(), clean_ident=_IDENT_PAIRS,
                                 mutant_row=_flat_row(), mutant_ident=_ALL_IDENTICAL)
    assert code == 1
    assert rec["saturation_control"]["red"], "the control still ran"


def test_knob_render_is_red_on_a_refused_clean_decay_verdict(monkeypatch, tmp_path):
    row = _good_row()
    row["50"]["H_edt10_ms"] = None                    # the measure refused: not PASS, not data
    code, rec = _run_knob_render(monkeypatch, tmp_path,
                                 clean_row=row, clean_ident=_IDENT_PAIRS,
                                 mutant_row=_flat_row(), mutant_ident=_ALL_IDENTICAL)
    assert code == 1
    assert rec["verdicts"]["50"]["h-edt10-rises"]["status"] == tre.REFUSED


def test_knob_render_is_red_on_an_uncaught_mutant(monkeypatch, tmp_path):
    """Preservation and every clean verdict green, but the injected saturation
    changed nothing: the control has no teeth and the command must say so."""
    code, rec = _run_knob_render(monkeypatch, tmp_path,
                                 clean_row=_good_row(), clean_ident=_IDENT_PAIRS,
                                 mutant_row=_good_row(), mutant_ident=_IDENT_PAIRS)
    assert code == 1
    assert rec["saturation_control"]["red"] == []
    assert rec["saturation_control"]["misses"] == list(_MUTANT_MUST_REDDEN)


def test_knob_render_is_red_on_a_mutant_that_reddens_only_one_property(monkeypatch, tmp_path):
    """The control must redden its INTENDED observables. Here the audio went
    identical (distinct-renders red) but the EDT10 rises still pass: half-caught
    is not caught."""
    code, rec = _run_knob_render(monkeypatch, tmp_path,
                                 clean_row=_good_row(), clean_ident=_IDENT_PAIRS,
                                 mutant_row=_good_row(), mutant_ident=_ALL_IDENTICAL)
    assert code == 1
    assert rec["saturation_control"]["red"] == ["distinct-renders"]
    assert rec["saturation_control"]["misses"] == ["h-edt10-rises", "l-edt10-rises"]


# ---- #1207: zero denominators are refused at the point of use ------------

@pytest.mark.parametrize("band", tre.LEVEL_ENV)
@pytest.mark.parametrize("code", tre.CODES)
def test_zero_anchor_underflows_the_registers_before_the_ratio(band, code):
    """The register-underflow refusal already handled zero at the merge base."""
    import json
    anchors = json.loads(RECORD.read_text())["levels"]["anchor_level"]
    tre.levels_at(anchors, code)
    with pytest.raises(tre.Refused, match=f"TONE {code} {band}: the level underflows"):
        tre.levels_at({**anchors, band: 0.0}, code)


@pytest.mark.parametrize("silent_band", ["L", "H"])
def test_band_shares_refuses_each_zero_total_independently(monkeypatch, silent_band):
    """Keep one analysed band positive across all three band-only renders."""
    import numpy as np
    click = np.zeros(48000)
    click[480] = 1
    monkeypatch.setattr(tre, "render_r4", lambda kit: (click, 48000))
    monkeypatch.setattr(tre.cb, "_bp", lambda p, sr, lo, hi:
                        np.zeros_like(p) if (lo, hi) == cb.BANDS[silent_band] else p)
    with pytest.raises(tre.Refused, match=f"silent in {silent_band};"):
        tre.band_shares({"low": 0.25, "decay": 0.25, "short": 0.25})
