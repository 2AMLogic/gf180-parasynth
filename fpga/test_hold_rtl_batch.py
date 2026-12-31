"""Controls for assembly of the held-note replay and reference shards."""
import hashlib
import json
from pathlib import Path

import pytest

import hold_rtl_batch as batch

COMMITTED = batch.LIVE_REFS          # before the fixture redirects it


def _write_json(path: Path, rec: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rec))


@pytest.fixture
def staged(tmp_path, monkeypatch):
    monkeypatch.setattr(batch, "RECORD", tmp_path / "report.json")
    monkeypatch.setattr(batch, "LIVE_REFS", tmp_path / "references")
    monkeypatch.setattr(batch, "DISPLACED", tmp_path / "displaced")
    batch.LIVE_REFS.mkdir()
    batch.DISPLACED.mkdir()
    shards = {}
    for i, key in enumerate(batch.KEYS):
        d = tmp_path / f"s{i:02}" / "files" / "hold-rtl-out" / key
        shards[key] = d
        stimulus = f"S {i} 51 51\n".encode()
        sha = hashlib.sha256(stimulus).hexdigest()
        _write_json(d / "jobs.json", {"key": key, "exit": dict.fromkeys(
            ("rtl", "render", "early", "late"), 0),
            "source": {"tree": "tree", "image_source_commit": "image",
                       "taken_from_image_commit": {}}})
        _write_json(d / "rtl" / f"{key}.hold-rtl.json",
                    {"state": "COMPLETE", "live_cmds_sha256": sha, "host_record": {},
                     **{name: {"verdict": "PASS"} for name in batch.VERDICTS}})
        (d / "rtl" / f"{key}.cmds").write_bytes(stimulus)
        ident = {"identity": {"stimulus": sha, "simulator": {"version": "fixture"}}}
        _write_json(d / "rtl" / "replay" / key / "run_identity.json", ident)
        live = d / "live" / "work" / key
        _write_json(live / "replay" / "run_identity.json", ident)
        (live / "live.cmds").write_bytes(stimulus)
        wav = b"reference " + stimulus
        _write_json(d / "live" / f"{key}.json",
                    {"verdict": "PASS", "schedule": {"live_cmds_sha256": sha},
                     "replayed_stimulus_sha256": sha,
                     "wav_sha256": hashlib.sha256(wav).hexdigest()})
        (d / "live" / f"{key}.plan.json").write_bytes(
            (COMMITTED / f"{key}.plan.json").read_bytes())
        (d / "live" / f"{key}.wav").write_bytes(wav)
        for direction, frames in (("early", -batch.DISPLACE), ("late", batch.DISPLACE)):
            audio = direction.encode() + stimulus
            _write_json(d / direction / "displaced.json",
                        {"key": key, "displaced_frames": frames, "model_ok": True, "replay_ok": True,
                         "rtl_hold": {"verdict": "FAIL", "hold": 1920 + frames,
                                      "requested": 1920, "bound": 2},
                         "wav_sha256": hashlib.sha256(audio).hexdigest()})
            (d / direction / "displaced.wav").write_bytes(audio)
            (batch.DISPLACED / f"{key}-{direction}.wav").write_bytes(b"verified control")
        for suffix in (".json", ".plan.json", ".wav"):
            (batch.LIVE_REFS / f"{key}{suffix}").write_bytes(b"verified reference")
    return tmp_path, shards


def _published():
    return {f: f.read_bytes() for directory in (batch.LIVE_REFS, batch.DISPLACED)
            for f in directory.iterdir()}


@pytest.mark.parametrize("job", ["rtl", "render", "distinct-valid-captures"])
def test_assemble_checks_the_stimulus_consumed_by_each_simulator(staged, job):
    root, shards = staged
    assert batch.assemble(root) == 0
    before = _published()

    key, other = batch.KEYS[-1], batch.KEYS[0]
    parent = "rtl/replay" if job == "rtl" else "live/work"
    swapped = shards[other] / parent / other
    path = shards[key] / parent / key
    if job != "rtl":
        path /= "replay"
        swapped /= "replay"
    wrong = json.loads((swapped / "run_identity.json").read_text())
    _write_json(path / "run_identity.json", wrong)
    if job == "distinct-valid-captures":
        (path.parent / "live.cmds").write_bytes((swapped.parent / "live.cmds").read_bytes())
        record = shards[key] / "live" / f"{key}.json"
        ref = json.loads(record.read_text())
        digest = wrong["identity"]["stimulus"]
        ref["schedule"]["live_cmds_sha256"] = ref["replayed_stimulus_sha256"] = digest
        _write_json(record, ref)
    # A valid earlier shard has new publishable bytes. A failure in the last
    # shard must leave the whole previous reference set intact.
    record = shards[other] / "live" / f"{other}.json"
    ref = json.loads(record.read_text())
    ref["changed"] = True
    _write_json(record, ref)

    assert batch.assemble(root) == 3
    report = json.loads(batch.RECORD.read_text())["keys"][key]
    assert report["state"] == "NO VERDICT"
    assert report["reference_render_replayed_the_same_bytes"] is False
    assert "stimulus" in report["reason"]
    assert _published() == before


@pytest.mark.parametrize("render_refused", [False, True])
def test_assemble_preserves_a_completed_hold_failure(staged, render_refused):
    root, shards = staged
    before = _published()
    key = batch.KEYS[0]
    d = shards[key]
    jobs = json.loads((d / "jobs.json").read_text())
    jobs["exit"]["rtl"] = 1
    if render_refused:
        jobs["exit"]["render"] = 2
        (d / "live" / f"{key}.json").unlink()
    _write_json(d / "jobs.json", jobs)
    rtl = d / "rtl" / f"{key}.hold-rtl.json"
    result = json.loads(rtl.read_text())
    result["hold"] = {"verdict": "FAIL", "hold": 2016, "requested": 1920}
    _write_json(rtl, result)

    assert batch.assemble(root) == 1
    report = json.loads(batch.RECORD.read_text())["keys"][key]
    assert report["state"] == "FAIL"
    assert report["hold"] == result["hold"]
    assert report["model"]["verdict"] == "PASS"
    assert _published() == before


def test_assemble_refuses_an_exit_one_without_a_completed_comparison(staged):
    root, shards = staged
    before = _published()
    key = batch.KEYS[0]
    d = shards[key]
    jobs = json.loads((d / "jobs.json").read_text())
    jobs["exit"]["rtl"] = 1
    _write_json(d / "jobs.json", jobs)
    (d / "rtl" / f"{key}.hold-rtl.json").unlink()

    assert batch.assemble(root) == 3
    report = json.loads(batch.RECORD.read_text())["keys"][key]
    assert report["state"] == "NO VERDICT"
    assert report["jobs"]["rtl"] == 1 and "hold" not in report
    assert _published() == before


def test_assemble_preserves_a_render_failure_when_the_rtl_job_refuses(staged):
    root, shards = staged
    assert batch.assemble(root) == 0
    before = _published()
    key = batch.KEYS[0]
    d = shards[key]
    jobs = json.loads((d / "jobs.json").read_text())
    jobs["exit"].update(rtl=2, render=1)
    _write_json(d / "jobs.json", jobs)
    _write_json(d / "rtl" / f"{key}.hold-rtl.json",
                {"state": "REFUSED", "reason": "the RTL replay did not run"})
    path = d / "live" / f"{key}.json"
    ref = json.loads(path.read_text())
    del ref["wav_sha256"]  # A failing render reports diagnostics and leaves no WAV.
    ref.update(verdict="FAIL", replay={"state": "FAIL", "comparison": {"wire_mismatch": 1}})
    _write_json(path, ref)

    assert batch.assemble(root) == 1
    report = json.loads(batch.RECORD.read_text())["keys"][key]
    assert report["state"] == "FAIL"
    assert report["reference_render"]["replay"] == ref["replay"]
    assert report["reference_render_replayed_the_same_bytes"] is None
    assert "the RTL replay did not run" in report["reason"]
    assert _published() == before


@pytest.mark.parametrize("defect", ["duplicate-late", "other-command", "model-fail",
                                    "replay-fail", "hold-pass", "wrong-delta"])
def test_assemble_checks_the_displacement_control_it_is_publishing(staged, defect):
    root, shards = staged
    assert batch.assemble(root) == 0
    before = _published()
    key = batch.KEYS[0]
    early, late = (shards[key] / direction for direction in ("early", "late"))
    path = early / "displaced.json"
    control = json.loads(path.read_text())
    if defect == "duplicate-late":
        control = json.loads((late / path.name).read_text())
        (early / "displaced.wav").write_bytes((late / "displaced.wav").read_bytes())
    elif defect == "other-command":
        control["key"] = batch.KEYS[1]
    elif defect == "model-fail":
        control["model_ok"] = False
    elif defect == "replay-fail":
        control["replay_ok"] = False
    elif defect == "hold-pass":
        control["rtl_hold"]["verdict"] = "PASS"
    else:
        control["rtl_hold"]["hold"] += 1
    _write_json(path, control)

    assert batch.assemble(root) == 3
    report = json.loads(batch.RECORD.read_text())["keys"][key]
    assert report["state"] == "NO VERDICT"
    assert "early" in report["reason"] and "displacement" in report["reason"]
    assert report["displaced"]["early"] == control
    assert _published() == before


def test_assemble_checks_the_plan_and_wav_it_publishes(staged):
    root, shards = staged
    before = _published()
    key = batch.KEYS[-1]
    (shards[key] / "live" / f"{key}.wav").write_bytes(b"another run's recording")

    assert batch.assemble(root) == 3
    report = json.loads(batch.RECORD.read_text())["keys"][key]
    assert "WAV differs" in report["reason"]
    assert _published() == before

    # another command's plan beside this command's audio
    other = batch.KEYS[1]
    (shards[key] / "live" / f"{key}.wav").write_bytes(
        b"reference " + (shards[key] / "rtl" / f"{key}.cmds").read_bytes())
    (shards[key] / "live" / f"{key}.plan.json").write_bytes(
        (COMMITTED / f"{other}.plan.json").read_bytes())
    assert batch.assemble(root) == 3
    report = json.loads(batch.RECORD.read_text())["keys"][key]
    assert report["state"] == "NO VERDICT" and "plan differs" in report["reason"]
    assert _published() == before
