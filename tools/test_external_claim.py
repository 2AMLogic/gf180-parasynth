import copy
import json
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import external_claim as ec

ENV = dict(host="dawdreamer", host_version="0.9.0", loader="vst3", machine="mac-a",
           binary_sha256="ab" * 32, block_size=512, sample_rate=48000,
           licence_state="licensed", preset="init")


def neg():
    e2 = dict(ENV, host="pedalboard", host_version="0.9.x")
    return dict(id="x", polarity="negative", environment=ENV,
                second_route=dict(environment=e2, result="negative"))


def test_complete_positive_ok():
    assert ec.check_claim(dict(polarity="positive", environment=ENV)) == []


def test_missing_env_key_refused():
    for k in ec.ENV_KEYS:  # injected defect: drop each key in turn
        env = {a: b for a, b in ENV.items() if a != k}
        assert ec.check_claim(dict(polarity="positive", environment=env)), k


def test_negative_needs_second_route():
    c = neg(); del c["second_route"]
    assert any("second_route" in p for p in ec.check_claim(c))
    assert ec.check_claim(neg()) == []


def test_second_route_must_differ_and_agree():
    c = neg(); c["second_route"]["environment"] = copy.deepcopy(ENV)
    assert any("different" in p for p in ec.check_claim(c))
    c = neg(); c["second_route"]["result"] = "positive"
    assert any("reproduce" in p for p in ec.check_claim(c))


def test_readback_octave_down_and_silence_and_pin():
    assert ec.assert_readback(expected_hz=261.63, measured_hz=261.0, level_dbfs=-12) == []
    assert any("pitch" in f for f in ec.assert_readback(expected_hz=261.63, measured_hz=131.0, level_dbfs=-12))
    assert any("level" in f for f in ec.assert_readback(expected_hz=261.63, measured_hz=261.6, level_dbfs=-120))
    assert any("pin" in f for f in ec.assert_readback(expected_hz=1, measured_hz=1, level_dbfs=-6,
                                                     pins_set={"range": 3.0}, pins_read={"range": 2.0}))


def test_committed_data_passes():
    assert ec.main() == 0


def _write(tmp_path, data):
    p = tmp_path / "claims.json"
    p.write_text(json.dumps(data))
    return p


def test_main_fails_on_bad_committed_record(tmp_path):
    # Control for the data gate: the same main() that passes the committed
    # file must go red on a judgeable but non-compliant record.
    c = neg(); del c["second_route"]
    assert ec.main(_write(tmp_path, {"claims": [c]})) == 1
    c = dict(id="p", polarity="positive", environment={k: v for k, v in ENV.items() if k != "preset"})
    assert ec.main(_write(tmp_path, {"claims": [c]})) == 1
    assert ec.main(_write(tmp_path, {"claims": [neg()]})) == 0


def test_main_refuses_record_without_polarity_or_environment(tmp_path):
    for drop in ("polarity", "environment"):
        c = {k: v for k, v in neg().items() if k != drop}
        assert ec.main(_write(tmp_path, {"claims": [c]})) == 2, drop
    assert ec.main(_write(tmp_path, {"claims": ["not a record"]})) == 2
    assert ec.main(tmp_path / "absent.json") == 2


def test_route_differing_only_by_omission_refused():
    for k in ("loader", "machine"):
        c = neg()
        c["second_route"]["environment"] = {a: b for a, b in ENV.items() if a != k}
        assert any(f"environment.{k}" in p for p in ec.check_claim(c)), k


def test_host_table_unbacked_fact_fails_and_consumer_refuses(tmp_path):
    table = {"Model D": {"dawdreamer 0.9.0": {"observed": "silent", "status": "verified",
                                              "claim": "missing"}}}
    p = _write(tmp_path, {"claims": [], "host_per_plugin": table})
    assert ec.main(p) == 1
    table["Model D"]["dawdreamer 0.9.0"] = {"observed": "silent"}  # no status
    assert ec.main(_write(tmp_path, {"claims": [], "host_per_plugin": table})) == 1
    table["Model D"]["dawdreamer 0.9.0"] = {"observed": "silent", "status": "unverified"}
    p = _write(tmp_path, {"claims": [], "host_per_plugin": table})
    assert ec.main(p) == 0
    with pytest.raises(ec.Unverified):
        ec.host_result("Model D", "dawdreamer 0.9.0", p)
    table["Model D"]["dawdreamer 0.9.0"] = {"observed": "silent", "status": "verified", "claim": "x"}
    p = _write(tmp_path, {"claims": [neg()], "host_per_plugin": table})
    assert ec.main(p) == 0
    assert ec.host_result("Model D", "dawdreamer 0.9.0", p) == "silent"


def _positive(cid="p"):
    return dict(id=cid, polarity="positive", environment=ENV)


_MODEL_D = {"Model D": {"dawdreamer 0.9.0": {"observed": "silent", "status": "verified",
                                           "claim": "x"}}}


@pytest.mark.parametrize("n", [2, 3])
def test_main_refuses_claims_that_share_an_id(tmp_path, capsys, n):
    """#2222. `main` keyed the claims by id blind, so of n records named alike the
    later alone backed every host_per_plugin entry citing that id and the rest
    were never looked at. REFUSED (2), naming the id and its count, before any
    claim is judged."""
    claims = [_positive("x") for _ in range(n)]
    claims[1] = neg()                                  # a different record under the same id
    assert ec.main(_write(tmp_path, {"claims": claims})) == 2
    out = capsys.readouterr().out
    assert "REFUSED" in out and "'x'" in out and re.search(rf"\b{n}\b", out), out
    assert "OK" not in out and "FAIL" not in out


def test_host_result_refuses_a_table_backed_by_an_id_two_claims_carry(tmp_path):
    """The consequence, as a control: the record a lookup by id DROPS is the one
    that fails a rule. The unfixed host_result() read the later, passing record
    and returned the observation as fact (measured on origin/main, 88954f94:
    returned 'silent'); `main` saw it only because it judges every claim alone."""
    broken = neg(); del broken["second_route"]         # id "x", and fails rule 2
    p = _write(tmp_path, {"claims": [broken, _positive("x")], "host_per_plugin": _MODEL_D})
    with pytest.raises(ec.Unverified, match=r"'x'.*\b2\b"):
        ec.host_result("Model D", "dawdreamer 0.9.0", p)
    assert ec.main(p) == 2                             # and the file is not judged either


def test_two_claims_without_an_id_are_a_repeated_none_key(tmp_path, capsys):
    """`c.get("id")` keys every id-less claim under None, and an entry citing no
    claim looks that key up: two of them repeat it exactly as two claims named
    alike do."""
    a, b = neg(), _positive()
    del a["id"]; del b["id"]
    table = copy.deepcopy(_MODEL_D)
    table["Model D"]["dawdreamer 0.9.0"]["claim"] = None
    p = _write(tmp_path, {"claims": [a, b], "host_per_plugin": table})
    assert ec.main(p) == 2
    out = capsys.readouterr().out
    assert "REFUSED" in out and "None" in out and re.search(r"\b2\b", out), out
    with pytest.raises(ec.Unverified, match=r"\b2\b"):
        ec.host_result("Model D", "dawdreamer 0.9.0", p)


def test_ids_that_are_one_key_by_pythons_rules_are_a_repeat(tmp_path, capsys):
    """`True` and `1` are distinct ids to a reader and ONE dict key to Python
    (verification-rules rule 8): refused by the same count."""
    p = _write(tmp_path, {"claims": [_positive(True), _positive(1)]})
    assert ec.main(p) == 2
    out = capsys.readouterr().out
    assert "REFUSED" in out and re.search(r"\b2\b", out), out


def test_committed_file_is_judged_over_distinct_claim_ids(tmp_path, capsys):
    """Disjoint control: three claims under distinct ids are judged, not refused."""
    claims = [_positive(f"c{i}") for i in range(3)]
    assert ec.main(_write(tmp_path, {"claims": claims})) == 0
    out = capsys.readouterr().out
    assert "OK (3 claims)" in out and "REFUSED" not in out


def test_committed_host_table_is_not_consumable_as_fact():
    with pytest.raises(ec.Unverified):
        ec.host_result("Model D", "dawdreamer 0.9.0")


@pytest.mark.parametrize("bad", [True, "x", [1], 1])
def test_malformed_truthy_second_route_is_a_problem_not_a_crash(bad):
    c = neg()
    c["second_route"] = bad
    assert "second_route is not an object" in ec.check_claim(c)


@pytest.mark.parametrize("falsy", [[], 0, "", False, None])
def test_falsy_second_route_still_reads_as_missing(falsy):
    c = neg()
    c["second_route"] = falsy
    assert ec.check_claim(c) == ["negative claim has no second_route"]


def test_main_types_malformed_second_route_without_traceback(tmp_path, capsys):
    c = neg()
    c["second_route"] = True
    assert ec.main(_write(tmp_path, {"claims": [c]})) == 1
    out = capsys.readouterr().out
    assert "FAIL" in out and "second_route is not an object" in out
    assert "Traceback" not in out
