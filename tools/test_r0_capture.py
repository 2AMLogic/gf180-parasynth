"""tools/r0_capture.py: known-answer tests for every estimator the verdict
uses, the refusals, and the synthetic defect controls.

The estimators are tested on signals whose answer is known in closed form
(docs/failure-modes.md mechanism 1) -- never calibrated on our own model. The
controls run the reference through a known synthetic analog path; each defect
must FAIL for its own property, the clean session must PASS with its known
delay/gain/clock recovered, and the swap must be reported as unobservable.
"""
from __future__ import annotations

import json
import math
import pathlib
import shutil
import sys
import wave

import numpy as np
import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import refusal                                                   # noqa: E402
import r0_capture as rc                                           # noqa: E402

SR = 48000


def _bl_noise(n, rng, hi=0.4):
    """Band-limited white noise: exactly representable at any fractional delay."""
    X = np.fft.rfft(rng.normal(size=n))
    f = np.fft.rfftfreq(n)
    X[f > hi] = 0
    return np.fft.irfft(X, n)


def _fdelay(x, d):
    """Exact circular fractional delay by an FFT phase ramp (the known answer)."""
    X = np.fft.rfft(x)
    f = np.fft.rfftfreq(x.size)
    return np.fft.irfft(X * np.exp(-2j * np.pi * f * d), x.size)


# ---- estimators, known answers ---------------------------------------------
def test_interp_is_band_limited_to_minus_80_db():
    n = np.arange(4000)
    f = 0.3                                     # cycles/sample, 14.4 kHz at 48 kHz
    x = np.sin(2 * np.pi * f * n)
    pos = np.linspace(200.0, 3700.0, 997) + 0.37
    got = rc.interp(x, pos)
    want = np.sin(2 * np.pi * f * pos)
    assert np.max(np.abs(got - want)) < 1e-4


def _interp_formula(x, pos, half=32):
    """The estimator's kernel evaluated at every sample: sinc x Kaiser, 2*half
    taps, zero outside x. interp() may tabulate it; this is what it computes."""
    x = np.asarray(x, dtype=np.float64)
    pos = np.asarray(pos, dtype=np.float64)
    out = np.zeros(pos.shape)
    pad = np.concatenate([np.zeros(half + 1), x, np.zeros(half + 1)])
    k = np.arange(-half + 1, half + 1)
    for s in range(0, pos.size, 8192):
        p = pos[s:s + 8192]
        i0 = np.floor(p).astype(np.int64)
        frac = p - i0
        idx = i0[:, None] + k[None, :] + half + 1
        valid = (idx >= 0) & (idx < pad.size)
        t = frac[:, None] - k[None, :]
        w = np.sinc(t) * rc._kaiser(t, half)
        vals = np.where(valid, pad[np.clip(idx, 0, pad.size - 1)], 0.0)
        out[s:s + 8192] = np.sum(vals * w, axis=1)
    return out


@pytest.mark.parametrize("half", [32, 16])
def test_the_tabulated_kernel_is_the_formula_over_the_whole_fractional_part(half):
    """The weights depend on the fractional part alone, so one scan of [0, 1]
    characterises the error for every input there is: per tap and in sum
    (what one output can be off by, at full scale), 2e-13 against a peak of 1.
    Measured 1.4e-13 at the peak searches' 32 taps and 3.6e-14 at 64; a table
    half as fine reads 5.5e-13 here. The takes are 24-bit (LSB 1.2e-7) and the
    reference 16-bit (3.0e-5)."""
    frac = np.linspace(0.0, 1.0, 200_001)
    t = frac[:, None] - np.arange(-half + 1, half + 1)[None, :]
    err = np.abs(rc._kernel_weights(half, frac) - np.sinc(t) * rc._kaiser(t, half))
    assert float(err.max()) <= 2e-13 and float(err.sum(axis=1).max()) <= 2e-13


def test_interp_is_the_formula_on_a_reference_and_silence_outside_it():
    """A real reference warped as the control warps it: the formula's to 1e-12
    where it sounds, exactly zero before the delay, where no tap reaches it."""
    ref = rc.load_reference(rc.REFERENCES, "held-m5a-saw")["x"]
    pos = (np.arange(-200, ref.size + 70000) - 22222.75) * (1 + 35e-6)
    got, want = rc.interp(ref, pos), _interp_formula(ref, pos)
    assert np.max(np.abs(got - want)) <= 1e-12
    assert np.count_nonzero(got[:22000]) == 0 and np.array_equal(got[:22000], want[:22000])
    assert np.count_nonzero(got[22222 + ref.size + 232:]) == 0


def test_interp_is_a_function_of_each_position_alone():
    """Restricting the positions changes no value: the 8192-sample chunks and
    the positions skipped as silence are invisible, at the chunk edges and at
    a fractional part of exactly 1."""
    rng = np.random.default_rng(7)
    x = _bl_noise(300000, rng)
    pos = np.concatenate([rng.uniform(-100.0, 300100.0, 20000),
                          [1e9 + 0.3, -1e-17, 0.0, 1.0]])
    full = rc.interp(x, pos)
    for a, b in ((0, 1), (8191, 8193), (137, 9000), (20000, 20004)):
        assert np.array_equal(full[a:b], rc.interp(x, pos[a:b])), (a, b)
    assert rc.interp(x, pos[:0]).shape == (0,)
    assert np.all(rc.interp(np.zeros(0), pos[:5]) == 0)


def test_the_kernel_is_tabulated_not_evaluated_per_sample(monkeypatch):
    """The cost #1944 measured: sinc and i0 for all 64 taps of every sample
    were 92 % of the synthetic-defect control. The table is built once per tap
    count, so a warp of 300,000 positions evaluates the formula no more often
    than one of 3."""
    calls = []
    kaiser = rc._kaiser
    monkeypatch.setattr(rc, "_kaiser", lambda *a, **k: calls.append(1) or kaiser(*a, **k))
    rc.interp(np.ones(400000), np.arange(3) + 0.3)
    del calls[:]
    rc.interp(np.ones(400000), np.arange(300000) + 0.3)
    assert len(calls) <= 1


def _close(a, b, tol, where=""):
    """Every number in two records agrees to `tol`, relative or absolute; every
    verdict and reason is the same object."""
    if isinstance(a, bool) or isinstance(b, bool) or a is None or b is None:
        assert a == b, where
    elif isinstance(a, (int, float)) and not isinstance(a, bool):
        assert abs(a - b) <= tol * (1 + abs(b)), (where, a, b)
    elif isinstance(a, dict):
        assert a.keys() == b.keys(), where
        for k in a:
            _close(a[k], b[k], tol, f"{where}.{k}")
    elif isinstance(a, (list, tuple)):
        assert len(a) == len(b), where
        for i, (u, v) in enumerate(zip(a, b)):
            _close(u, v, tol, f"{where}[{i}]")
    else:
        assert a == b, (where, a, b)


def test_a_session_analysed_with_the_tabulated_kernel_is_the_same_measurement(
        tmp_path, monkeypatch):
    """Through the whole analysis, on a session that exercises calibration,
    the repeat-take comparison and both warps of a take: verdict, failures and
    scope identical, every metric the formula's to 1e-6. Not to 1e-13: the
    golden-section peak searches move the last digits of the calibration under
    a perturbation far below that (2e-8 ppm was measured at a table half as
    fine as the shipped one)."""
    monkeypatch.setattr(rc, "REQUIRED_COMMANDS", ("demo",))
    d = rc.synth_session(tmp_path / "s", takes=(("silence-1", "silence"), ("demo-1", "demo"),
                                                ("demo-2", "demo")))
    tabulated = rc.analyse(d, allow_synthetic=True)
    monkeypatch.setattr(rc, "interp", _interp_formula)
    formula = rc.analyse(d, allow_synthetic=True)
    assert formula["verdict"] == rc.PASS, formula["reasons"]
    assert tabulated["verdict"] == rc.PASS, tabulated["reasons"]
    _close(tabulated, formula, 1e-6)


def test_warp_then_unwarp_is_identity_inside_the_signal():
    rng = np.random.default_rng(3)
    x = _bl_noise(20000, rng, hi=0.35)
    y = rc.warp_reference(x, 21000, 321.4, 1 + 80e-6)
    back = rc.unwarp_capture(y, 20000, 321.4, 1 + 80e-6)
    s = slice(200, 19800)
    assert rc.rms(back[s] - x[s]) < 1e-3 * rc.rms(x[s])


def test_ncc_lag_recovers_a_known_fractional_delay():
    rng = np.random.default_rng(1)
    x = _bl_noise(16384, rng)
    y = _fdelay(x, 37.3)
    lag, ncc, _ = rc.ncc_lag(x[1000:3048], y, 900, 1200)
    assert abs(lag - 1037.3) < 0.05 and ncc > 0.99


def test_first_strong_lag_takes_the_earliest_repeat():
    rng = np.random.default_rng(2)
    motif = _bl_noise(2000, rng)
    sig = np.zeros(60000)
    for at in (3000, 27000, 51000):          # repeats 0.5 s apart, like bars of a pattern
        sig[at:at + 2000] += motif
    lag, ncc = rc.first_strong_lag(motif, sig, 0, sig.size - motif.size)
    assert abs(lag - 3000) < 0.01 and ncc > 0.99


@pytest.mark.parametrize("f0,dur", [(523.2511, 0.040), (110.0, 0.2), (1046.502, 0.03)])
def test_tone_f0_on_a_sine_and_a_band_limited_saw(f0, dur):
    n = np.arange(int(dur * SR))
    sine = np.sin(2 * np.pi * f0 * n / SR + 0.3)
    saw = sum(np.sin(2 * np.pi * k * f0 * n / SR) / k for k in range(1, int(20000 / f0)))
    for x in (sine, saw):
        got = rc.tone_f0(x, SR, 30, 5000)
        assert abs(1200 * math.log2(got / f0)) < 0.1


def test_clip_runs_counts_runs_at_full_scale_only():
    n = np.arange(4800)
    s = 1.5 * np.sin(2 * np.pi * 100 * n / SR)
    assert rc.clip_runs(np.clip(s, -1, 1), 0.999, 3) == 20      # 10 cycles, 2 flat tops each
    assert rc.clip_runs(0.9 * np.sin(2 * np.pi * 100 * n / SR), 0.999, 3) == 0


def test_rms_dbfs_of_known_noise():
    x = np.random.default_rng(4).normal(0, 10 ** (-60 / 20), 480000)
    assert abs(rc.dbfs(rc.rms(x)) + 60) < 0.05


def test_calibrate_recovers_known_clock_gain_and_delay():
    rng = np.random.default_rng(5)
    ref = np.zeros(3 * SR)
    for k in range(12):                            # bursts, like hits
        at = int((0.1 + 0.24 * k) * SR)
        ref[at:at + 4000] = _bl_noise(4000, rng) * np.exp(-np.arange(4000) / 1500)
    cap = 0.25 * rc.warp_reference(ref, 4 * SR, 1000.4, 1 + 80e-6)
    cap += rng.normal(0, 1e-5, cap.size)
    c = rc.calibrate(ref, (int(0.1 * SR) - 96, int(0.1 * SR) + 1344), cap)
    assert c["ok"]
    assert abs(c["ppm"] - 80) < 1.0
    assert abs(c["gain_db"] - rc.dbfs(0.25)) < 0.05
    assert abs(c["delay"] - 1000.4) < 0.1


def test_calibrate_refuses_a_take_too_short_for_the_clock():
    rng = np.random.default_rng(6)
    ref = np.zeros(SR // 2)
    ref[1000:5000] = _bl_noise(4000, rng)
    cap = rc.warp_reference(ref, SR, 500, 1.0)
    with pytest.raises(rc.Refused, match="too short to estimate the sample clock"):
        rc.calibrate(ref, (900, 2340), cap)


def test_24_bit_capture_reads_back_at_its_level(tmp_path):
    y = np.zeros((4800, 4))
    y[:, 2] = 0.5 * np.sin(2 * np.pi * 1000 * np.arange(4800) / SR)
    rc.write_capture_wav(tmp_path / "t.wav", y)
    sr, z = rc.read_capture(tmp_path / "t.wav")
    assert sr == SR and z.shape == (4800, 4)
    assert np.max(np.abs(z - y)) < 2 ** -22


# ---- sessions: refusals ------------------------------------------------------
@pytest.fixture(scope="module")
def clean(tmp_path_factory):
    return rc.synth_session(tmp_path_factory.mktemp("r0") / "clean")


def _copy(clean, tmp_path):
    d = tmp_path / "s"
    shutil.copytree(clean, d)
    return d


def _edit(d, fn):
    p = d / "session.json"
    s = json.loads(p.read_text())
    fn(s)
    p.write_text(json.dumps(s))


def test_no_session_is_operator_blocked_no_verdict(tmp_path):
    rec = rc.analyse(tmp_path / "nothing")
    assert rec["verdict"] == rc.REFUSED and rec.get("operator_blocked")
    assert "operator-blocked" in rec["reasons"][0]


@pytest.mark.parametrize("mutate,why", [
    (lambda s: s["interface"].pop("gain"), "session.interface.gain missing"),
    (lambda s: s["image"].pop("readback"), "session.image.readback missing"),
    (lambda s: s["board"].update(power=""), "session.board.power missing"),
    (lambda s: s["interface"].update(processing="compressor"), "must be 'none'"),
    (lambda s: s["interface"].update(sample_rate=44100), "is not 48000"),
    (lambda s: s["image"].update(bitstream_sha256="0" * 64), "is not R0's"),
    (lambda s: s["takes"][1].update(command_id="run --note 60"), "not an R0 release command"),
    (lambda s: s["takes"][1].update(host_capture=None), "host_capture missing"),
    (lambda s: s["takes"].pop(0), "no take of ['silence']"),
    (lambda s: [s["takes"].remove(t) for t in list(s["takes"]) if t["id"] in ("demo-2", "held-2")],
     "no repeat take"),
])
def test_incomplete_metadata_or_diagnostic_set_refuses(clean, tmp_path, mutate, why):
    d = _copy(clean, tmp_path)
    _edit(d, mutate)
    rec = rc.analyse(d, allow_synthetic=True)
    assert rec["verdict"] == rc.REFUSED, rec["reasons"]
    assert why in rec["reasons"][0]


def test_missing_wav_refuses(clean, tmp_path):
    d = _copy(clean, tmp_path)
    (d / "takes" / "tone-1.wav").unlink()
    rec = rc.analyse(d, allow_synthetic=True)
    assert rec["verdict"] == rc.REFUSED and "tone-1.wav not found" in rec["reasons"][0]


def test_wrong_sample_rate_file_refuses(clean, tmp_path):
    d = _copy(clean, tmp_path)
    from scipy.io import wavfile
    wavfile.write(str(d / "takes" / "tone-1.wav"), 44100, np.zeros((44100, 4), np.int32))
    rec = rc.analyse(d, allow_synthetic=True)
    assert rec["verdict"] == rc.REFUSED and "44100 Hz, not 48000" in rec["reasons"][0]


def test_host_log_of_another_command_refuses(clean, tmp_path):
    d = _copy(clean, tmp_path)
    shutil.copyfile(rc.REFERENCES / "held-m5a-pulse.plan.json", d / "host" / "tone-1.plan.json")
    rec = rc.analyse(d, allow_synthetic=True)
    assert rec["verdict"] == rc.REFUSED and "is not the released command" in rec["reasons"][0]


def test_truncated_take_refuses(clean, tmp_path):
    d = _copy(clean, tmp_path)
    sr, y = rc.read_capture(d / "takes" / "held-1.wav")
    rc.write_capture_wav(d / "takes" / "held-1.wav", y[: y.shape[0] // 3])
    rec = rc.analyse(d, allow_synthetic=True)
    assert rec["verdict"] == rc.REFUSED and "before its reference does" in rec["reasons"][0]


def test_altered_reference_refuses(clean, tmp_path):
    ref = tmp_path / "ref"
    shutil.copytree(rc.REFERENCES, ref)
    p = ref / "held-default.wav"
    b = bytearray(p.read_bytes())
    b[-2] ^= 1
    p.write_bytes(bytes(b))
    rec = rc.analyse(clean, ref, allow_synthetic=True)
    assert rec["verdict"] == rc.REFUSED and "missing or altered" in rec["reasons"][0]


def _copy_reference_corpus(tmp_path):
    ref = tmp_path / "ref"
    shutil.copytree(rc.REFERENCES, ref)
    return ref


def test_a_24bit_reference_with_a_matching_hash_refuses_not_errors(clean, tmp_path):
    """#784 confirmed site 2: `load_reference` reaches rr.read_wav_int16 (the
    24-bit refusal in r0_reference) only when the WAV bytes MATCH the recorded
    wav_sha256 -- without the matching hash the altered-reference guard above
    refuses first, correctly, and the defect is never exercised. A reference
    side refusing is a REFUSED verdict, not an execution error."""
    import wave
    ref = _copy_reference_corpus(tmp_path)
    p = ref / "held-default.wav"
    with wave.open(str(p), "rb") as w:
        sr, ch, n = w.getframerate(), w.getnchannels(), w.getnframes()
        x = np.frombuffer(w.readframes(n), dtype="<i2").astype("<i4")
    with wave.open(str(p), "wb") as w:
        w.setnchannels(ch)
        w.setsampwidth(3)
        w.setframerate(sr)
        w.writeframes(x.tobytes())
    rec_path = ref / "held-default.json"
    record = json.loads(rec_path.read_text())
    record["wav_sha256"] = rc.sha256_file(p)
    rec_path.write_text(json.dumps(record))
    rec = rc.analyse(clean, ref, allow_synthetic=True)
    assert rec["verdict"] == rc.REFUSED, rec["reasons"]
    assert "16-bit" in rec["reasons"][0]


# ---- the reference is the take its record describes ---------------------------
_REFERENCE_KEYS = ("held-default", "held-m5a-saw", "held-m5a-pulse", "phrase-m5a",
                   "demo", "bar808-full")


def _manifest():
    return rc.rr.load_manifest(rc.rr.IMAGES["r0"]["manifest"])


def _committed_frames(key="held-default"):
    with wave.open(str(rc.REFERENCES / f"{key}.wav"), "rb") as w:
        return w.getnframes()


def _rewrite_record(ref, key, fn):
    p = ref / f"{key}.json"
    rec = json.loads(p.read_text())
    fn(rec)
    p.write_text(json.dumps(rec))


def _reference_of_length(tmp_path, n_frames, *, key="held-default", channels=1):
    """A copy of the corpus whose `key` WAV holds exactly `n_frames` frames:
    the committed take's prefix, zero-padded past its end, written as a
    well-formed WAV (header and data agree, so nothing but the length shows
    the edit) with its record's wav_sha256 rewritten to match."""
    ref = _copy_reference_corpus(tmp_path)
    p = ref / f"{key}.wav"
    with wave.open(str(p), "rb") as w:
        sr, n = w.getframerate(), w.getnframes()
        mono = np.frombuffer(w.readframes(n), dtype="<i2")
    x = np.zeros(n_frames, "<i2")
    x[: min(n, n_frames)] = mono[: n_frames]
    with wave.open(str(p), "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(np.repeat(x[:, None], channels, axis=1).tobytes())
    _rewrite_record(ref, key, lambda rec: rec.update(wav_sha256=rc.sha256_file(p)))
    return ref


@pytest.mark.parametrize("frac", [0.99, 0.95, 0.40])
def test_a_cut_reference_with_a_rewritten_hash_refuses(tmp_path, frac):
    """99 / 95 / 40 % of held-default.wav, re-hashed: both readers must refuse,
    naming the file and both lengths, and name the same problem."""
    n = _committed_frames()
    kept = int(n * frac)
    assert kept < n
    ref = _reference_of_length(tmp_path, kept)
    with pytest.raises(rc.Refused) as e:
        rc.load_reference(ref, "held-default")
    msg = str(e.value)
    assert "held-default.wav" in msg and f"{kept}" in msg and f"{n}" in msg, msg
    why = rc.rr.reference_problems(ref, "held-default", _manifest())
    assert why == [f"held-default: {msg}"], why


@pytest.mark.parametrize("frac", [0.99, 0.95, 0.40])
def test_a_cut_reference_refuses_the_verdict_through_the_path_that_ships(clean, tmp_path,
                                                                          frac):
    """The same cut through `analyse`, the entry the trial runs: a REFUSED
    verdict naming the take -- not a verdict computed on its truncated prefix,
    and not a refusal for some other reason the cut happens to cause."""
    n = _committed_frames()
    kept = int(n * frac)
    ref = _reference_of_length(tmp_path, kept)
    rec = rc.analyse(clean, ref, allow_synthetic=True)
    assert rec["verdict"] == rc.REFUSED, (rec["verdict"], rec["reasons"])
    assert f"{kept}" in rec["reasons"][0] and f"{n}" in rec["reasons"][0], rec["reasons"]


def test_the_hash_still_refuses_a_take_of_the_right_length(tmp_path):
    """Control: the length check must not displace the hash check. One bit
    flipped in the last sample -- the length untouched, the hash not rewritten
    -- still refuses on the hash, in both readers."""
    ref = _copy_reference_corpus(tmp_path)
    p = ref / "held-default.wav"
    b = bytearray(p.read_bytes())
    b[-2] ^= 1
    p.write_bytes(bytes(b))
    with pytest.raises(rc.Refused, match="missing or altered"):
        rc.load_reference(ref, "held-default")
    assert rc.rr.reference_problems(ref, "held-default", _manifest()) == \
        ["held-default: wav missing or altered"]


@pytest.mark.parametrize("key", _REFERENCE_KEYS)
def test_every_committed_reference_is_the_take_its_record_describes(key):
    """Control: the guard passes the six references it was written for -- the
    committed take is `periods` frames long and its calibration window lies
    inside it -- and both readers say so."""
    ref = rc.load_reference(rc.REFERENCES, key)
    rec = ref["record"]
    assert ref["x"].size == rec["periods"]
    assert 0 <= ref["cal"][0] < ref["cal"][1] <= rec["periods"]
    assert rc.rr.reference_problems(rc.REFERENCES, key, _manifest()) == []


@pytest.mark.parametrize("damage", [
    lambda rec: rec.pop("periods"),
    lambda rec: rec.update(periods=None),
    lambda rec: rec.update(periods="51384"),
    lambda rec: rec.update(periods=51384.0),
], ids=["field-deleted", "none", "string", "float-of-the-right-value"])
def test_a_record_that_declares_no_frame_count_refuses_rather_than_skips(tmp_path, damage):
    """The guard's own defeating input, asked at write time (verification rule
    8): delete the field it compares against. The WAV is the committed one,
    byte for byte. A missing count must REFUSE -- a `rec.get` that falls
    through would hand the guard nothing to compare, and it would pass."""
    ref = _copy_reference_corpus(tmp_path)
    _rewrite_record(ref, "held-default", damage)
    with pytest.raises(rc.Refused, match=r"held-default\.wav.*not a frame count"):
        rc.load_reference(ref, "held-default")
    why = rc.rr.reference_problems(ref, "held-default", _manifest())
    assert len(why) == 1 and "not a frame count" in why[0], why


@pytest.mark.parametrize("mutate", [
    lambda cal: cal.update(stop=10 ** 9),
    lambda cal: cal.pop("stop"),
    lambda cal: cal.update(stop=cal["start"]),
    lambda cal: cal.update(start=-1),
], ids=["stop-far-past-the-take", "stop-missing", "empty", "starts-before-the-take"])
def test_a_calibration_window_outside_the_take_refuses(tmp_path, mutate):
    """The window the record indexes the take by must lie inside it. On main a
    stop past the end was sliced away silently (numpy clips) and a missing stop
    was a KeyError: an execution error, so no verdict at all."""
    ref = _copy_reference_corpus(tmp_path)

    def damage(rec):
        cal = dict(rec["calibration"])
        mutate(cal)
        rec["calibration"] = cal
    _rewrite_record(ref, "held-default", damage)
    with pytest.raises(rc.Refused, match="calibration window"):
        rc.load_reference(ref, "held-default")
    why = rc.rr.reference_problems(ref, "held-default", _manifest())
    assert len(why) == 1 and "calibration window" in why[0], why


def test_an_empty_take_refuses_even_with_its_record_made_to_agree(tmp_path):
    """Edge: `periods` rewritten to 0 as well, so the lengths agree -- and no
    calibration window can lie inside an empty take."""
    ref = _reference_of_length(tmp_path, 0)
    _rewrite_record(ref, "held-default", lambda rec: rec.update(periods=0))
    with pytest.raises(rc.Refused, match="calibration window"):
        rc.load_reference(ref, "held-default")
    assert rc.rr.reference_problems(ref, "held-default", _manifest())


def test_length_is_counted_in_frames_not_samples(tmp_path):
    """Edge: a two-channel take of half the frames carries the same number of
    samples. `load_reference` indexes channel 0, so what it reads is frames,
    and the guard must count what it reads."""
    n = _committed_frames()
    ref = _reference_of_length(tmp_path, n // 2, channels=2)
    with pytest.raises(rc.Refused) as e:
        rc.load_reference(ref, "held-default")
    assert f"{n // 2}" in str(e.value) and f"{n}" in str(e.value), str(e.value)
    assert rc.rr.reference_problems(ref, "held-default", _manifest())


def test_a_two_channel_take_of_the_whole_length_still_loads(tmp_path):
    """Its twin: the same samples over the full `periods` frames IS the take
    the record describes. A guard that counted samples would refuse it."""
    n = _committed_frames()
    ref = _reference_of_length(tmp_path, n, channels=2)
    loaded = rc.load_reference(ref, "held-default")
    assert loaded["x"].size == n
    assert rc.rr.reference_problems(ref, "held-default", _manifest()) == []


def test_a_longer_take_refuses_too(tmp_path):
    """The other direction: padded past its end and re-hashed, the record
    untouched."""
    n = _committed_frames()
    ref = _reference_of_length(tmp_path, n + 1000)
    with pytest.raises(rc.Refused) as e:
        rc.load_reference(ref, "held-default")
    assert f"{n + 1000}" in str(e.value) and f"{n}" in str(e.value), str(e.value)


def test_a_take_truncated_on_disk_refuses_though_its_header_still_promises_the_whole(tmp_path):
    """The accidental shape of the same cut: a half-copied file whose header
    still declares the committed length. The guard must count the frames it
    can read, not the frames the header promises."""
    n = _committed_frames()
    frames_lost = 1000
    ref = _copy_reference_corpus(tmp_path)
    p = ref / "held-default.wav"
    b = bytearray(p.read_bytes())
    del b[-2 * frames_lost:]
    p.write_bytes(bytes(b))
    _rewrite_record(ref, "held-default", lambda rec: rec.update(wav_sha256=rc.sha256_file(p)))
    with wave.open(str(p), "rb") as w:
        assert w.getnframes() == n, "the header must still promise the whole take"
    with pytest.raises(rc.Refused,
                       match=f"{n - frames_lost} frames, its record describes {n} periods"):
        rc.load_reference(ref, "held-default")
    assert rc.rr.reference_problems(ref, "held-default", _manifest())


def test_the_ci_check_sees_a_non_16bit_take_the_trial_refuses(tmp_path):
    """Agreement beyond length: `reference_problems` reads the WAV the trial
    reads, so a 24-bit take -- refused by `load_reference` since #784 -- is the
    CI check's problem too, not a pass on its hash alone. Caught by the common
    base: this refusal is raised by rr.read_wav_int16, a sibling of rc.Refused."""
    ref = _copy_reference_corpus(tmp_path)
    p = ref / "held-default.wav"
    with wave.open(str(p), "rb") as w:
        sr, n = w.getframerate(), w.getnframes()
        x = np.frombuffer(w.readframes(n), dtype="<i2").astype("<i4")
    with wave.open(str(p), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(3)
        w.setframerate(sr)
        w.writeframes(x.tobytes())
    _rewrite_record(ref, "held-default", lambda rec: rec.update(wav_sha256=rc.sha256_file(p)))
    with pytest.raises(refusal.Refused, match="16-bit"):
        rc.load_reference(ref, "held-default")
    why = rc.rr.reference_problems(ref, "held-default", _manifest())
    assert len(why) == 1 and "16-bit" in why[0], why


def test_an_unreadable_release_manifest_refuses_not_errors(tmp_path):
    """#784 site 2, second reachable path: analyse -> resolve_image ->
    rr.load_manifest refusing (unreadable manifest) yields REFUSED, not
    ERROR."""
    bad = tmp_path / "manifest.json"
    bad.write_text("{ this is not json")
    rec = rc.analyse(tmp_path / "bundle-unused", manifest_path=bad)
    assert rec["verdict"] == rc.REFUSED, rec["reasons"]
    assert "unreadable" in rec["reasons"][0]


def test_an_internal_valueerror_is_still_an_execution_error(clean, tmp_path, monkeypatch):
    """#784: the repair must not widen the deliberately-total handler -- a
    genuine implementation error inside the same try is still an EXECUTION
    ERROR (plan090), proving the sibling-class handler catches only refusals."""
    d = _copy(clean, tmp_path)

    def boom(*a, **k):
        raise ValueError("an implementation error")
    monkeypatch.setattr(rc, "check_session", boom)
    rec = rc.analyse(d, allow_synthetic=True)
    assert rec["verdict"] == rc.ERROR and "ValueError" in rec["reasons"][0]


# ---- the controls -------------------------------------------------------------
def test_clean_synthetic_session_passes_with_its_known_answers(clean):
    rec = rc.analyse(clean, allow_synthetic=True)
    assert rec["verdict"] == rc.PASS, rec["reasons"]
    c = rec["calibration"]
    assert abs(c["ppm"] - rc.CLEAN["ppm"]) < 2.0
    assert abs(c["gain_db"] - rc.dbfs(rc.CLEAN["gain"])) < 0.2
    delays = {t["id"]: t["metrics"].get("delay_samples") for t in rec["takes"]}
    for i, (tid, cmd) in enumerate(rc.SYNTH_TAKES):
        if cmd != "silence":
            assert abs(delays[tid] - rc.CLEAN["delays"][i]) < 0.25, (tid, delays[tid])
    assert rec["identity"]["programming"].startswith("programming transcript only")
    assert rec["properties"]["channel-identity"]["verdict"] == "UNOBSERVABLE"


def test_start_red_the_stub_analyser_catches_nothing(tmp_path):
    res = rc.run_controls(tmp_path, analyser=rc.stub_analyse,
                          defects=["dropout", "clipping", "noise"])
    assert not res["all_caught"]
    assert not any(d["caught"] for d in res["defects"].values())


def _env_spec(tmp_path):
    spec = tmp_path / "env.json"
    spec.write_text(json.dumps({
        "version": "test-env/1", "python": "%d.%d" % sys.version_info[:2], "packages": {},
        "toolchain": {"installer": "none", "bin": "nobin", "record": "none", "tools": {}}}))
    return spec


def test_t_physical_required_child_without_a_capture_is_operator_blocked(tmp_path, monkeypatch):
    """The registered required child alone: no session -> NO VERDICT for the
    operator-blocked reason."""
    import trial
    child = _required_only_trial(tmp_path, monkeypatch, tmp_path / "no-session-here")
    assert child["verdict"] == trial.NO_VERDICT
    assert "operator-blocked" in child["reasons"][0]


def test_t_physical_on_a_synthetic_bundle_is_no_verdict_with_its_control_caught(
        tmp_path, monkeypatch):
    """Judge B1 (#299): `r0_capture.py synth` output placed where the operator's
    bundle goes made T-PHYSICAL PASS, exit 0, with no board. The registered
    trial, end to end through tools/trial.py, must be NO VERDICT on it -- the
    session is synthetic -- and its synthetic-defect control still caught.
    The environment spec is this interpreter's (the trial's own pins are
    checked by the CI job that bootstraps them); nothing else is stubbed."""
    import trial
    bundle = rc.synth_session(tmp_path / "synthetic-bundle")
    monkeypatch.setenv("R0_CAPTURE_BUNDLE", str(bundle))
    run_dir, rec = trial.run_trial("T-PHYSICAL", env_spec=_env_spec(tmp_path),
                                   out_base=tmp_path / "trials")
    assert rec["execution"]["status"] == "complete", rec["execution"]
    assert rec["verdict"] == trial.NO_VERDICT
    child = rec["children"][0]
    assert child["verdict"] == trial.NO_VERDICT
    assert "synthetic" in child["reasons"][0]
    assert rec["controls"][0]["caught"] is True, rec["controls"][0]["reasons"]
    # the control's own record, defect by defect (the suite runs once, here)
    ctl = json.loads((run_dir / "synthetic-defects" / "controls.json").read_text())
    rc.print_matrix(ctl)
    assert ctl["clean"]["ok"], ctl["clean"]
    for name, d in ctl["defects"].items():
        assert d["caught"], (name, d)
        if d["intended"] is not None:
            assert d["intended"] in d["failed"], (name, d)
    assert ctl["defects"]["swap"]["verdict"] == rc.PASS           # honest: unobservable
    ok, problems, _ = trial.check_receipt(run_dir / "receipt.json")
    assert ok, problems


def test_a_held_tone_is_placed_on_its_own_period_not_a_neighbour():
    """The first dev run locked the 523 Hz held note one period (91.7 samples)
    off: neighbouring periods correlate within 0.1 % of the true one. The
    envelope must choose the period, the waveform only the fraction. The
    plain waveform argmax is asserted to fail on the same case, so this test
    is shown able to see the defect (the delay that exposed it, 22222.75)."""
    ref = rc.load_reference(rc.REFERENCES, "held-m5a-saw")
    x, cal = ref["xb"], ref["cal"]
    rng = np.random.default_rng(1)
    for d in (22222.75, 1500.25, 777.6):
        y = rc.synth_take(ref["x"], delay=d, gain=0.3, ppm=35, noise_dbfs=-100, hpf_hz=5,
                          rng=rng)
        A = rc.band(y[:, 2])
        want = d + cal[0] / (1 + 35e-6)
        lag, _, _, _ = rc._coarse(x, cal, A, ref_env=ref["env"])
        assert abs(lag - want) < 0.5, (d, lag - want)
        if d == 22222.75:
            t = x[cal[0]:cal[0] + 24000]
            naive, _, _ = rc.ncc_lag(t, A, 0, A.size - t.size)
            assert abs(naive - want) > 80          # the defect, reproduced



# ---- Judge #299: the analysis the trial runs, on inputs that are not a capture --
def test_a_synthetic_session_is_refused_as_a_physical_capture(clean):
    """Judge B1: the default analysis (the one `analyse` and the trial run)
    must refuse a synthetic session outright."""
    rec = rc.analyse(clean)
    assert rec["verdict"] == rc.REFUSED, rec["reasons"]
    assert "synthetic" in rec["reasons"][0]


GOOD_TRANSCRIPT = (
    "release_manifest: BOUND -- fpga/release/baseline-2025.1.json equals a fresh derivation\n"
    "exit 0\n"
    "a66c9349ef9b5572f3c3453777f38e1b143136755620fe419e730d6f5c84cb95  "
    "fpga/reports/arty/integrated-baseline-2025.1/arty.bit\n"
    "openFPGALoader v1.1.1\n"
    "Load SRAM: [====] 100.00%\nDone\n"
    "exit 0\n")


def _as_real(clean, tmp_path, transcript=GOOD_TRANSCRIPT):
    """The synthetic session with its synthetic markers removed and a
    programming transcript in procedure step 5's format: the audio is still
    synthetic, but every check the real path applies to metadata applies."""
    d = _copy(clean, tmp_path)
    s = json.loads((d / "session.json").read_text())
    s.pop("synthetic")
    s["image"]["programmer"] = "openFPGALoader v1.1.1"
    s["board"].update(model="Arty A7-100T", revision="E", power="USB J10")
    s["dac"].update(model="Adafruit PCM5102 #6250", wiring="fpga/ARTY.md")
    s["interface"].update(model="MOTU M4", recorder="sox -D -t coreaudio M4 -b 24")
    for i, t in enumerate(s["takes"]):
        t["started"] = f"2026-09-26T20:{i:02d}:00Z"
        if t.get("host_capture"):                  # one run per take: distinct logs
            hp = d / f"{t['host_capture']}.plan.json"
            plan = json.loads(hp.read_text())
            plan["origin"] = 1000 * (i + 1)
            hp.write_text(json.dumps(plan))
    (d / "session.json").write_text(json.dumps(s))
    (d / "program.txt").write_text(transcript)
    (d / "detect.txt").write_text("index 0: idcode 0x13631093 xc7a100t\nexit 0\n")
    return d


BAD_TRANSCRIPTS = {
    "manifest not BOUND": GOOD_TRANSCRIPT.replace("BOUND", "STALE", 1),
    "manifest exit": GOOD_TRANSCRIPT.replace("exit 0", "exit 1", 1),
    "wrong image hash": GOOD_TRANSCRIPT.replace("a66c9349", "1a562b42"),
    "programmer exit": GOOD_TRANSCRIPT[::-1].replace("0 tixe", "1 tixe", 1)[::-1],
    "no programmer exit": GOOD_TRANSCRIPT.rsplit("exit 0", 1)[0],
    "non-empty only": "programmed it, looked fine\n",
    "synthetic transcript": "SYNTHETIC: no board was programmed\n" + GOOD_TRANSCRIPT,
}


@pytest.mark.parametrize("name", sorted(BAD_TRANSCRIPTS))
def test_the_programming_transcript_must_show_step_5s_pass_conditions(clean, tmp_path, name):
    """Judge B1: a non-empty program.txt is not programming evidence. The
    manifest BOUND with exit 0, R0's shasum line and the programmer's own
    final exit 0 must all be in it, or the analysis refuses."""
    rec = rc.analyse(_as_real(clean, tmp_path, BAD_TRANSCRIPTS[name]))
    assert rec["verdict"] == rc.REFUSED, (name, rec["reasons"])
    assert "program" in rec["reasons"][0], rec["reasons"][0]


def test_a_good_transcript_on_real_looking_metadata_is_accepted(clean, tmp_path):
    """The gate above is satisfiable: run it against the current state."""
    rec = rc.analyse(_as_real(clean, tmp_path))
    assert rec["verdict"] == rc.PASS, rec["reasons"]


def _live_host_log(key, prefix, epoch=0, inject=None):
    """What the shipped CLI's LIVE path writes with --capture, driven against
    the repository's scripted device (fpga/verify_rolling_playback.Harness):
    the closest thing to hardware this checkout has. The device hold is read
    by REGISTER identity on the device's unwrapped log (fpga/hold_timing.py),
    not as "first event minus last live write" (#306)."""
    import contextlib
    import io
    import hold_timing as ht
    import r0_reference as rr
    import uart_host as uh
    import verify_rolling_playback as vrp
    man = rr.load_manifest()
    argv = rr.cli_argv(man["commands"][key]["command"]) + ["--port", "sim",
                                                           "--capture", str(prefix)]
    h = vrp.Harness(epoch)
    saved = set(uh.INJECT_BUGS)
    uh.INJECT_BUGS.clear()
    if inject:
        uh.INJECT_BUGS.add(inject)
    try:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            code = uh.main(argv, bridge_factory=h.factory)
    finally:
        uh.INJECT_BUGS.clear()
        uh.INJECT_BUGS.update(saved)
    assert code == 0, (key, code)
    h.ser.run_until(h.clock.t + 0.25)
    device_hold = None
    if key.startswith("held-"):
        g = ht.device_gates(h.sim)
        device_hold = g["off"] - g["on"]
    return json.loads(pathlib.Path(f"{prefix}.plan.json").read_text()), device_hold


@pytest.mark.parametrize("key", ["held-default", "held-m5a-saw", "held-m5a-pulse",
                                 "phrase-m5a", "demo", "bar808-full"])
def test_the_live_cli_host_log_passes_the_identity_gate(key, tmp_path):
    """Judge B2: the gate compared the dry-run plan with the live log row by
    row, and the live CLI sends a held note's gate-off event AFTER its writes
    (the dry-run lists it first), so every held-note take would have been
    refused on the first real session. Every pinned command, through the live
    path, must pass."""
    host, _ = _live_host_log(key, tmp_path / "h")
    ref = json.loads((rc.REFERENCES / f"{key}.plan.json").read_text())
    assert rc.command_identity(ref, host) == []


def test_the_live_held_note_hold_offset_is_measured_not_assumed(tmp_path):
    """HISTORICAL BASELINE (Judge B2), now an injected control: the pre-#306
    live path, `HOLD_ACK_DRAIN`, planned 3121 frames against the dry-run's
    1920 -- 1201 frames, 25 ms -- and the scripted device fired the gate-off
    3155 frames after the gate, 34 off the host's own plan. Kept as measured
    numbers so the control stays the bug it claims to be."""
    ref = json.loads((rc.REFERENCES / "held-default.plan.json").read_text())
    host, device_hold = _live_host_log("held-default", tmp_path / "h",
                                       inject="HOLD_ACK_DRAIN")
    assert rc.planned_hold(ref) == 1920
    assert rc.planned_hold(host) == 3121
    assert device_hold == 3155
    assert abs(device_hold - rc.planned_hold(host)) <= rc.HOLD_UNCERTAINTY_FRAMES
    assert "hold_timing" not in host            # the historical path claimed nothing


@pytest.mark.parametrize("key", ["held-default", "held-m5a-saw", "held-m5a-pulse"])
def test_the_live_held_note_delivers_the_requested_hold(key, tmp_path):
    """#306: the live path brackets the gate on the device's timeline. Its
    log's hold is the record's (due - estimate) = 1920, the DEVICE holds 1920
    within the record's bound, and the planner's live-row prediction -- a
    plan, not an observation -- is no longer what planned_hold reads."""
    host, device_hold = _live_host_log(key, tmp_path / "h")
    rec = host["hold_timing"]
    assert rec["verdict"] == "WITHIN_BOUND" and rc.hold_timing_problems(host) == []
    assert rc.planned_hold(host) == 1920
    assert abs(device_hold - 1920) <= rec["hold_bound_frames"] <= rec["declared_max_bound_frames"]


def test_clean_audio_with_live_cli_host_logs_is_analysed_not_refused(clean, tmp_path):
    """Judge B2, end to end: the clean session with every host log replaced by
    what the live CLI writes. The held takes carry the measured hold offset,
    their release is not compared, and the session is not refused."""
    d = _as_real(clean, tmp_path)
    s = json.loads((d / "session.json").read_text())
    for i, t in enumerate(s["takes"]):
        if t["command_id"] != "silence":
            _live_host_log(t["command_id"], d / t["host_capture"], epoch=5000 * i)
    rec = rc.analyse(d)
    assert rec["verdict"] == rc.PASS, rec["reasons"]
    held = {t["id"]: t for t in rec["takes"]}["held-1"]["metrics"]
    # #306: the live log now plans the requested hold -- offset 0 -- and the
    # release is STILL not compared: the committed reference is the dry-run
    # schedule's, and equal planned holds are not a qualified release
    assert held["hold_offset_frames"] == 0 and held["release_compared"] is False
    assert "NOT EVALUATED" in held["coverage"]["excluded_why"], held["coverage"]
    assert rec["coverage"]["release_compared"]["held-1"] is False


# ---- #306: the release comparison, bound to a live schedule ------------------
_LIVE_STIMULUS = {}


def _live_stimulus(key, tmp_path):
    """(sha256, host hold record) of the bytes the shipped CLI's LIVE path
    sends for `key` against the scripted device, written in the RTL replay
    format exactly as `r0_reference.render_one(..., schedule="live")` writes
    them before replaying them. The RTL replay itself is NOT run here."""
    if key not in _LIVE_STIMULUS:
        import hold_timing as ht
        m = ht.measure(ht.HELD_COMMANDS[key])
        v, why = ht.hold_verdict(m)
        assert v == ht.PASS, why
        prefix = tmp_path / f"{key}-live"
        ht.write_held_rtl_capture(m["_harness"], prefix)
        _LIVE_STIMULUS[key] = (rc.sha256_file(pathlib.Path(f"{prefix}.cmds")),
                               dict(m["host_record"]))
    sha, rec = _LIVE_STIMULUS[key]
    return sha, dict(rec)


def _live_refs(tmp_path, *, requested=1920, tolerance=8, keys=("held-default",)):
    """The committed references with `held-default` carrying a live-schedule
    identity that satisfies the identity invariant: `replayed_stimulus_sha256`
    and `schedule.live_cmds_sha256` are both the hash of the CLI's real live
    bytes, which differ from the pinned dry-run's. SYNTHETIC, and declared so:
    the AUDIO is still the dry-run render (rendering the live schedule through
    the RTL is the build box's job), so production qualification refuses it
    and these tests pass `allow_synthetic=True`. This exercises the binding
    and the comparison, not a rendered schedule."""
    d = tmp_path / "live-refs"
    shutil.copytree(rc.REFERENCES, d)
    for key in keys:
        sha, host_record = _live_stimulus(key, tmp_path)
        p = d / f"{key}.json"
        r = json.loads(p.read_text())
        assert sha != r["cmds_sha256"], "the live bytes are the dry-run's: guard premise"
        host_record["requested_hold_frames"] = requested
        r["replayed_stimulus_sha256"] = sha
        r["schedule"] = {"kind": "live",
                         "synthetic": "dry-run audio under real live-bytes identity (test)",
                         "live_cmds_sha256": sha,
                         "hold_timing": host_record,
                         "rtl_hold": _rtl_hold(host_record),
                         "release_tolerance_frames": tolerance}
        r["release_resolution"] = _resolution(r)
        p.write_text(json.dumps(r))
    return d


def _relabelled_dry_run_refs(tmp_path, *, synthetic=True, live_hash="0" * 64,
                             replayed=None):
    """The Judge's defeating input (PR #563): the committed DRY-RUN reference
    for held-default, copied and relabelled `kind: live`, with an all-zero
    live-bytes hash. Nothing in it came from a live schedule. `replayed`
    additionally forges the record's `replayed_stimulus_sha256`."""
    d = tmp_path / "relabelled-refs"
    shutil.copytree(rc.REFERENCES, d)
    p = d / "held-default.json"
    r = json.loads(p.read_text())
    r["schedule"] = {"kind": "live", "live_cmds_sha256": live_hash,
                     "hold_timing": {"requested_hold_frames": 1920},
                     "release_tolerance_frames": 8}
    if synthetic:
        r["schedule"]["synthetic"] = "relabelled dry-run render (test)"
    if replayed is not None:
        r["replayed_stimulus_sha256"] = replayed
    p.write_text(json.dumps(r))
    return d


def test_a_relabelled_dry_run_reference_qualifies_no_release(clean, tmp_path):
    """NEGATIVE CONTROL (Judge, PR #563): the exact circular fixture -- the
    dry-run reference copied, `kind: live` added, an all-zero hash -- on the
    PRODUCTION path leaves every held release NOT EVALUATED."""
    d = _held_live_session(clean, tmp_path)
    rec = rc.analyse(d, refdir=_relabelled_dry_run_refs(tmp_path))
    assert rec["coverage"]["release_compared"]["held-1"] is False
    assert rec["coverage"]["release_compared"]["held-2"] is False
    held = {t["id"]: t for t in rec["takes"]}["held-1"]["metrics"]
    assert "NOT EVALUATED" in held["coverage"]["excluded_why"], held["coverage"]


def _held_live_session(clean, tmp_path, displace=0, held1_inject=None):
    d = _as_real(clean, tmp_path)
    s = json.loads((d / "session.json").read_text())
    for i, t in enumerate(s["takes"]):
        if t["command_id"] != "silence":
            _live_host_log(t["command_id"], d / t["host_capture"], epoch=5000 * i,
                           inject=held1_inject if t["id"] == "held-1" else None)
    if displace:
        # the held-1 take with its release moved `displace` frames: EARLIER
        # (> 0) cuts the sustain short just before the release, LATER (< 0)
        # repeats the last |displace| frames of sustain; the rest of the note
        # follows unchanged -- the intentionally displaced release
        ref = rc.load_reference(rc.REFERENCES, "held-default")
        x = ref["x"]
        r = int(np.flatnonzero(x)[0]) + int(ref["hold"])
        if displace > 0:
            xd = np.concatenate([x[:r - displace], x[r:], np.zeros(displace)])
        else:
            xd = np.concatenate([x[:r], x[r + displace:r], x[r:]])[:x.size]
        i = next(k for k, t in enumerate(s["takes"]) if t["id"] == "held-1")
        y = rc.synth_take(xd, delay=rc.CLEAN["delays"][i % len(rc.CLEAN["delays"])],
                          gain=rc.CLEAN["gain"], ppm=rc.CLEAN["ppm"],
                          noise_dbfs=rc.CLEAN["noise_dbfs"], hpf_hz=rc.CLEAN["hpf_hz"],
                          rng=np.random.default_rng(99))
        rc.write_capture_wav(d / s["takes"][i]["wav"], y)
    return d


def test_a_live_schedule_reference_qualifies_the_release(clean, tmp_path):
    """The binding satisfied -- a live-schedule reference for the requested
    hold, a host record within its tolerance: the held takes' releases ARE
    compared, and the clean session passes with them in."""
    d = _held_live_session(clean, tmp_path)
    refs = _live_refs(tmp_path)
    rec = rc.analyse(d, refdir=refs, allow_synthetic=True)
    assert rec["verdict"] == rc.PASS, rec["reasons"]
    cov = rec["coverage"]["release_compared"]
    assert cov["held-1"] is True and cov["held-2"] is True
    assert cov["tone-1"] is False               # m5a-saw's reference is still dry-run
    # the same fixture on the PRODUCTION path: it is synthetic (dry-run audio),
    # so no release qualifies
    rec = rc.analyse(d, refdir=refs)
    assert rec["coverage"]["release_compared"]["held-1"] is False
    held = {t["id"]: t for t in rec["takes"]}["held-1"]["metrics"]
    assert "declared synthetic" in held["coverage"]["excluded_why"], held["coverage"]


def _qual_inputs(tmp_path):
    """(reference, host log) for release_qualification, without audio."""
    sha, host_record = _live_stimulus("held-default", tmp_path)
    host, _ = _live_host_log("held-default", tmp_path / "h")
    rec = json.loads((rc.REFERENCES / "held-default.json").read_text())
    rec["replayed_stimulus_sha256"] = sha
    rec["schedule"] = {"kind": "live", "live_cmds_sha256": sha, "hold_timing": host_record,
                       "release_tolerance_frames": 8, "rtl_hold": _rtl_hold(host_record)}
    rec["release_resolution"] = _resolution(rec)
    return rec, host


def _resolution(rec):
    """A passing sweep result for the fixture (the sweep is NOT run here)."""
    return {"caught_from_frames": 96, "largest_tested_frames": 1440,
            "wav_sha256": rec["wav_sha256"]}


def _rtl_hold(host_record):
    """A passing RTL verdict for the fixture (the RTL is NOT run here)."""
    return {"verdict": "PASS", "hold": host_record["requested_hold_frames"],
            "requested": host_record["requested_hold_frames"]}


_DRY_SHA = json.loads((rc.REFERENCES / "held-default.json").read_text())["cmds_sha256"]


@pytest.mark.parametrize("edit,why", [
    # the Judge's input: an all-zero hash, nothing replayed
    (lambda r: (r["schedule"].update(live_cmds_sha256="0" * 64),
                r.pop("replayed_stimulus_sha256")), "not a sha256 digest"),
    # all-zero in BOTH fields: still not a digest of anything
    (lambda r: (r["schedule"].update(live_cmds_sha256="0" * 64),
                r.update(replayed_stimulus_sha256="0" * 64)), "not a sha256 digest"),
    (lambda r: r["schedule"].update(live_cmds_sha256="LIVE"), "not a sha256 digest"),
    (lambda r: r["schedule"].update(live_cmds_sha256="A" * 64), "not a sha256 digest"),
    (lambda r: r["schedule"].pop("live_cmds_sha256"), "not a sha256 digest"),
    # a well-formed hash that is not the record's replay
    (lambda r: r["schedule"].update(live_cmds_sha256="1" * 64), "is not the record's replayed"),
    (lambda r: r.pop("replayed_stimulus_sha256"), "is not the record's replayed"),
    # the equality check's own defeating input: a dry-run render relabelled
    # with BOTH hashes set to the pinned dry-run bytes
    (lambda r: (r["schedule"].update(live_cmds_sha256=_DRY_SHA),
                r.update(replayed_stimulus_sha256=_DRY_SHA)), "pinned dry-run command's"),
    (lambda r: r["schedule"].update(synthetic="x"), "declared synthetic"),
    (lambda r: r.update(synthetic="x"), "declared synthetic"),
])
def test_a_live_label_not_backed_by_its_replay_qualifies_nothing(tmp_path, edit, why):
    rec, host = _qual_inputs(tmp_path)
    assert rc.release_qualification({"record": rec}, host) == (
        True, "the live-schedule reference binds this take's hold record")
    edit(rec)
    ok, msg = rc.release_qualification({"record": rec}, host)
    assert ok is False and "NOT EVALUATED" in msg and why in msg, msg


def test_the_identity_gate_is_blind_to_genuine_hashes_on_dry_run_audio(tmp_path):
    """Rule 8, the gate's DEFEATING INPUT, recorded as BLIND: the identity is
    three hashes in a JSON record; nothing re-derives the wav from the bytes.
    A dry-run render carrying a genuine live run's hashes, with no
    `synthetic` marker, qualifies. Only re-rendering (build box) closes it;
    the unit fixture is exactly this record and is marked synthetic."""
    rec, host = _qual_inputs(tmp_path)
    assert "synthetic" not in rec and "synthetic" not in rec["schedule"]
    assert rc.release_qualification({"record": rec}, host)[0] is True


@pytest.mark.parametrize("edit,why", [
    (lambda r, h: r["schedule"]["rtl_hold"].update(verdict="FAIL", hold=2520), "RTL hold"),
    (lambda r, h: r["schedule"]["rtl_hold"].update(hold=2520), "RTL held 2520"),
    (lambda r, h: r["schedule"].pop("rtl_hold"), "RTL hold"),
    (lambda r, h: r["schedule"]["hold_timing"].update(verdict="REFUSED"), "not WITHIN_BOUND"),
    (lambda r, h: r["schedule"].update(release_tolerance_frames=65535), "protocol"),
    (lambda r, h: r.pop("release_resolution"), "no release-displacement sweep"),
    (lambda r, h: r["release_resolution"].update(wav_sha256="2" * 64), "bound to this"),
    (lambda r, h: r["release_resolution"].update(caught_from_frames=None),
     "no tested displacement"),
    # a validly checksummed GATE_ON at the gate-off's due
    (lambda r, h: _as_gate_on(h), "opcode, payload or checksum"),
])
def test_contradicting_evidence_qualifies_no_release(tmp_path, edit, why):
    rec, host = _qual_inputs(tmp_path)
    assert rc.release_qualification({"record": rec}, host)[0] is True
    edit(rec, host)
    ok, msg = rc.release_qualification({"record": rec}, host)
    assert ok is False and "NOT EVALUATED" in msg and why in msg, msg


def _as_gate_on(host):
    import synth_top_model as stm
    import uart_host as uh
    row = next(r for r in host["rows"] if r["kind"] == "event")
    due = int.from_bytes(bytes.fromhex(row["packet"])[1:3], "little")
    e = row["expect"]
    row["packet"] = uh.pkt_event(due, e["flag"], e["sec"], stm.A_GATE_ON, e["data"]).hex()


def test_an_intentionally_displaced_release_is_caught(clean, tmp_path):
    """The control for the comparison the binding enables: held-1's release
    96 frames (2 ms) LATE must FAIL -- and is NOT caught when the release is
    excluded (the dry-run references), which is what the binding buys.
    (Measured while writing this: 240 frames early or late is also caught
    against the dry-run references, but only by held-2's repeat check, i.e.
    only because the two takes differ. A systematic hold error -- the
    historical defect, identical on every take -- would leave that blind.)"""
    d = _held_live_session(clean, tmp_path, displace=-96)
    rec = rc.analyse(d, refdir=_live_refs(tmp_path), allow_synthetic=True)
    assert rec["verdict"] == rc.FAIL, rec["reasons"]
    held = {t["id"]: t for t in rec["takes"]}["held-1"]
    assert "residual" in held["fails"], held["fails"]
    # every reason is the displaced take, directly or as held-2's repeat partner
    assert all(r.startswith(("held-1:", "held-2: repeat")) for r in rec["reasons"]), \
        rec["reasons"]
    # BLIND without the live reference: the release is outside the scored region
    rec0 = rc.analyse(d)
    assert rec0["verdict"] == rc.PASS, rec0["reasons"]


@pytest.mark.parametrize("requested,tolerance", [(1919, 8), (1920, 1)])
def test_a_live_reference_that_does_not_bind_this_hold_compares_no_release(
        clean, tmp_path, requested, tolerance):
    """A live reference for another hold, or one whose release tolerance is
    tighter than the host's bound, qualifies nothing."""
    d = _held_live_session(clean, tmp_path)
    rec = rc.analyse(d, refdir=_live_refs(tmp_path, requested=requested,
                                          tolerance=tolerance), allow_synthetic=True)
    assert rec["coverage"]["release_compared"]["held-1"] is False
    held = {t["id"]: t for t in rec["takes"]}["held-1"]["metrics"]
    assert "NOT EVALUATED" in held["coverage"]["excluded_why"]


def test_a_deceptive_host_log_is_caught_by_the_audio_not_the_log(clean, tmp_path):
    """HOLD_FORGED_LOG: the host's rows, bytes-as-logged and record all claim
    the requested 1920 while the wire carried a due 600 frames later, so the
    board releases 12.5 ms late. Nothing in the log can see that -- it is
    self-consistent by construction -- so the take's AUDIO must, and against
    a live-schedule reference it FAILS. (Against the dry-run references a
    600-frame displacement happens to break the coarse alignment and fails
    as `routing` -- the wrong property, at an ncc of 0.489 against a 0.5
    limit -- so nothing is asserted about that path.)"""
    d = _held_live_session(clean, tmp_path, displace=-600, held1_inject="HOLD_FORGED_LOG")
    s = json.loads((d / "session.json").read_text())
    held = next(t for t in s["takes"] if t["id"] == "held-1")
    host = json.loads((d / f"{held['host_capture']}.plan.json").read_text())
    # BLIND: every log-level check passes, and the log's hold is the claim
    assert rc.host_log_problems(host) == [] and rc.planned_hold(host) == 1920
    rec = rc.analyse(d, refdir=_live_refs(tmp_path), allow_synthetic=True)
    assert rec["verdict"] == rc.FAIL, rec["reasons"]
    assert {t["id"]: t for t in rec["takes"]}["held-1"]["fails"], rec["reasons"]


def test_a_log_whose_row_is_not_its_own_packet_is_refused(tmp_path):
    """The log-level guard (rule 8): an event row whose `due` is not the due
    its own packet bytes carry. Its defeating input is the forged log above,
    which rewrites both consistently -- only the device or the audio sees it."""
    host, _ = _live_host_log("held-default", tmp_path / "h")
    assert rc.host_log_problems(host) == []
    ev = next(r for r in host["rows"] if r["kind"] == "event")
    ev["due"] += 600
    host["hold_timing"]["gate_off_due"] += 600
    host["hold_timing"]["gate_apply_estimate"] += 600
    host["hold_timing"]["gate_apply_bounds"] = [x + 600 for x in
                                                host["hold_timing"]["gate_apply_bounds"]]
    probs = rc.host_log_problems(host)
    assert any("the packet carries due" in p for p in probs), probs


@pytest.mark.parametrize("edit,why", [
    (lambda h: h.update(gate_off_due=h["gate_off_due"] + 1), "event row"),
    (lambda h: h.update(hold_bound_frames=99), "exceeds the declared"),
    (lambda h: h.update(verdict="REFUSED"), "did not establish"),
    (lambda h: h.update(gate_apply_estimate=h["gate_apply_estimate"] - 50,
                        gate_off_due=h["gate_off_due"]), "outside its own bracket"),
])
def test_a_hold_record_that_disagrees_with_its_log_is_refused(tmp_path, edit, why):
    host, _ = _live_host_log("held-default", tmp_path / "h")
    assert rc.hold_timing_problems(host) == []
    edit(host["hold_timing"])
    probs = rc.hold_timing_problems(host)
    assert any(why in p for p in probs), probs


def test_a_live_host_log_of_another_command_is_still_refused(clean, tmp_path):
    """The control for the relaxed ordering: a genuinely foreign command (the
    pulse preset's live log under the saw take) must still be refused."""
    d = _as_real(clean, tmp_path)
    _live_host_log("held-m5a-pulse", d / "host" / "tone-1")
    rec = rc.analyse(d)
    assert rec["verdict"] == rc.REFUSED
    assert "tone-1 is not the released command held-m5a-saw" in rec["reasons"][0]


def test_the_stub_analysers_clean_run_is_not_counted_as_fine(tmp_path):
    """Judge N1: with no calibration record the known answers were skipped and
    the stub's clean run counted as ok."""
    res = rc.run_controls(tmp_path, analyser=rc.stub_analyse, defects=["noise"])
    assert res["clean"]["ok"] is False


def test_a_reference_that_is_not_the_releases_refuses_inside_the_analysis(clean, tmp_path):
    """Judge N2: the reference binding (pinned bytes, image bitstream, image
    sources) is checked in the analysis the trial runs, not only in CI. The
    wav is untouched, so the old wav-hash check alone passed this."""
    ref = tmp_path / "ref"
    shutil.copytree(rc.REFERENCES, ref)
    p = ref / "held-default.json"
    r = json.loads(p.read_text())
    r["image"]["bitstream_sha256"] = "1a562b42" + r["image"]["bitstream_sha256"][8:]
    p.write_text(json.dumps(r))
    rec = rc.analyse(_as_real(clean, tmp_path), ref)
    assert rec["verdict"] == rc.REFUSED
    assert "held-default" in rec["reasons"][0] and "bitstream" in rec["reasons"][0]



# ---- plan089: the relaxed ordering must not hide a real difference ----------
def _live_plan(tmp_path, key="held-default"):
    host, _ = _live_host_log(key, tmp_path / "h")
    ref = json.loads((rc.REFERENCES / f"{key}.plan.json").read_text())
    assert rc.command_identity(ref, host) == []
    return ref, host


def _rows(plan, kind):
    return [r for r in plan["rows"] if r["kind"] == kind]


def _mutate_wrong_value(p):
    _rows(p, "write")[5]["expect"]["data"] ^= 1


def _mutate_missing_write(p):
    p["rows"].remove(_rows(p, "write")[7])


def _mutate_duplicate_write(p):
    w = _rows(p, "write")[7]
    p["rows"].insert(p["rows"].index(w), json.loads(json.dumps(w)))


def _mutate_reordered_writes(p):
    w = _rows(p, "write")
    i, j = p["rows"].index(w[3]), p["rows"].index(w[4])
    p["rows"][i], p["rows"][j] = p["rows"][j], p["rows"][i]


def _mutate_event_before_setup(p):
    _rows(p, "event")[0]["due"] = _rows(p, "write")[-1]["apply_frame"] - 10


@pytest.mark.parametrize("mutate", [_mutate_wrong_value, _mutate_missing_write,
                                    _mutate_duplicate_write, _mutate_reordered_writes,
                                    _mutate_event_before_setup])
def test_the_identity_gate_still_sees_real_differences_in_a_live_log(tmp_path, mutate):
    """Separating writes from events must keep write order, values and
    multiplicity, and the setup -> event relationship on the device timeline."""
    ref, host = _live_plan(tmp_path)
    mutate(host)
    assert rc.command_identity(ref, host) != []


def test_a_changed_event_interval_is_seen(tmp_path):
    ref, host = _live_plan(tmp_path, "phrase-m5a")
    _rows(host, "event")[3]["due"] += 1                 # one frame late
    assert rc.command_identity(ref, host) != []


# ---- Judge #299 re-review (cb29c90): C1 transcript structure, C2 host-log schema --
_SHA = "a66c9349ef9b5572f3c3453777f38e1b143136755620fe419e730d6f5c84cb95"
_HEAD = ("release_manifest: BOUND -- ok\nexit 0\n"
         f"{_SHA}  fpga/reports/arty/integrated-baseline-2025.1/arty.bit\n"
         "openFPGALoader v1.1.1\n")
_PROG_OK = "Load SRAM: [====] 100.00%\nDone\nexit 0\n"
_PROG_FAIL = "Error: JTAG init failed, no device found\nexit 1\n"
STRUCTURE_BAD = {
    "no programmer block at all": ("release_manifest: BOUND\nexit 0\n"
                                   f"{_SHA}  fpga/reports/arty/integrated-baseline-2025.1/"
                                   "arty.bit\nexit 0\n"),
    "programmer exit 1, then a stray exit 0": _HEAD + _PROG_FAIL + "exit 0\n",
    "programmer exit 1, then the manifest re-run": _HEAD + _PROG_FAIL
    + "release_manifest: BOUND\nexit 0\n",
    "manifest check after the programmer": (f"{_SHA}  fpga/reports/arty/integrated-baseline"
                                            "-2025.1/arty.bit\nopenFPGALoader v1.1.1\n"
                                            + _PROG_OK + "release_manifest: BOUND\nexit 0\n"),
}


@pytest.mark.parametrize("name", sorted(STRUCTURE_BAD))
def test_the_programmer_block_must_itself_exit_0(name):
    """Judge C1: a failed programming step followed by ANY `exit 0` was
    accepted, because only the transcript's tail was read."""
    assert rc.transcript_problems(STRUCTURE_BAD[name], _SHA) != [], name


_RETRY = (f"{_SHA}  fpga/reports/arty/integrated-baseline-2025.1/arty.bit\n"
          "openFPGALoader v1.1.1\n" + _PROG_OK)
STRUCTURE_BAD["retry that names no image"] = _HEAD + _PROG_FAIL + "openFPGALoader v1.1.1\n" \
    + _PROG_OK
STRUCTURE_BAD["retry for another image"] = _HEAD + _PROG_FAIL + _RETRY.replace("a66c9349",
                                                                             "1a562b42")
STRUCTURE_BAD["truncated: programmer output with no exit"] = _HEAD + "Load SRAM: [==\n"


@pytest.mark.parametrize("text", [_HEAD + _PROG_OK, _HEAD + _PROG_FAIL + _RETRY],
                         ids=["procedure", "complete retry after a failure"])
def test_the_procedures_transcript_and_a_programmer_retry_are_accepted(text):
    """The structural gate must stay satisfiable, including a legitimate retry."""
    assert rc.transcript_problems(text, _SHA) == []


def _live_session(clean, tmp_path, transcript=GOOD_TRANSCRIPT):
    d = _as_real(clean, tmp_path, transcript)
    s = json.loads((d / "session.json").read_text())
    for i, t in enumerate(s["takes"]):
        if t["command_id"] != "silence":
            _live_host_log(t["command_id"], d / t["host_capture"], epoch=5000 * i)
    return d


def _cli_analyse(d):
    import subprocess
    r = subprocess.run([sys.executable, str(rc.ROOT / "tools/r0_capture.py"), "analyse",
                        "--bundle", str(d)], capture_output=True, text=True, cwd=rc.ROOT)
    return r.returncode, r.stdout + r.stderr


def test_a_failed_programmer_with_a_stray_exit_0_is_no_verdict_end_to_end(clean, tmp_path):
    """Judge C1 end to end: the as-real live-log session whose programmer
    block failed (`Error: JTAG init failed / exit 1`) and then shows a stray
    `exit 0` gave `analyse` PASS, exit 0. It must be NO VERDICT, exit 2."""
    bad = GOOD_TRANSCRIPT.rsplit("exit 0", 1)[0] + "Error: JTAG init failed\nexit 1\nexit 0\n"
    code, out = _cli_analyse(_live_session(clean, tmp_path, bad))
    assert code == 2, out[-600:]
    assert "program" in out


@pytest.mark.parametrize("kind,field", [("write", "apply_frame"), ("event", "due"),
                                        ("write", "expect")])
def test_a_host_log_missing_a_timing_field_is_no_verdict_not_a_crash(clean, tmp_path,
                                                                     kind, field):
    """Judge C2: a live host log whose writes lack apply_frame crashed the CLI
    with KeyError, exit 1 -- this tool's FAIL code, so missing evidence was
    scored as a measured failure. The schema is a precondition: exit 2."""
    d = _live_session(clean, tmp_path)
    p = d / "host" / "held-1.plan.json"
    plan = json.loads(p.read_text())
    for r in plan["rows"]:
        if r["kind"] == kind:
            r.pop(field, None)
    p.write_text(json.dumps(plan))
    code, out = _cli_analyse(d)
    assert code == 2, out[-600:]
    assert "held-1" in out and field in out


def test_an_internal_exception_is_an_execution_error_not_a_fail_nor_stale(
        clean, tmp_path, monkeypatch):
    """plan090: an unexpected exception is an EXECUTION ERROR -- not a measured
    FAIL (exit 1), not relabelled as a refusal -- with its diagnostics kept;
    and an OLD result already in the bundle is replaced by this run's record,
    never reused as the current result."""
    d = _as_real(clean, tmp_path)
    (d / "analysis.json").write_text(json.dumps({"verdict": "PASS", "reasons": []}))

    def boom(*a, **k):
        raise ZeroDivisionError("an estimator blew up")
    monkeypatch.setattr(rc, "calibrate", boom)
    code = rc.main(["analyse", "--bundle", str(d)])
    rec = json.loads((d / "analysis.json").read_text())
    assert code == 3
    assert rec["verdict"] == rc.ERROR and "ZeroDivisionError" in rec["reasons"][0]
    assert any("ZeroDivisionError" in ln for ln in rec["traceback"])


def test_a_retry_keeps_the_failed_attempt_in_the_record(clean, tmp_path):
    """plan090: a genuine retry is accepted, and the failure is not dropped."""
    rec = rc.analyse(_as_real(clean, tmp_path, _HEAD + _PROG_FAIL + _RETRY))
    assert rec["verdict"] == rc.PASS, rec["reasons"]
    att = rec["identity"]["programming_attempts"]
    assert [a["result"] for a in att] == ["FAILED", "success"]
    assert att[0]["exit"] == 1 and att[1]["image_sha256"] == _SHA


def _required_only_trial(tmp_path, monkeypatch, bundle):
    """T-PHYSICAL's registered required child through tools/trial.py, with the
    (12-minute) control stripped so each entry-point check runs in seconds."""
    import trial
    reg = json.loads((rc.ROOT / "docs/trials.json").read_text())
    reg["trials"]["T-PHYSICAL"]["modes"]["capture"]["controls"] = []
    rp = tmp_path / "trials-required-only.json"
    rp.write_text(json.dumps(reg))
    monkeypatch.setenv("R0_CAPTURE_BUNDLE", str(bundle))
    _, rec = trial.run_trial("T-PHYSICAL", registry=rp, env_spec=_env_spec(tmp_path),
                             out_base=tmp_path / "trials")
    return rec["children"][0]


def test_a_missing_timing_field_is_no_verdict_at_both_entry_points(clean, tmp_path,
                                                                   monkeypatch):
    """plan090: the same malformed bundle, direct CLI and trial wrapper; and
    an old PASS in the bundle is replaced by this run's refusal."""
    import trial
    d = _live_session(clean, tmp_path)
    p = d / "host" / "held-1.plan.json"
    plan = json.loads(p.read_text())
    for r in plan["rows"]:
        if r["kind"] == "write":
            r.pop("apply_frame", None)
    p.write_text(json.dumps(plan))
    (d / "analysis.json").write_text(json.dumps({"verdict": "PASS", "reasons": []}))
    code, out = _cli_analyse(d)
    assert code == 2 and "apply_frame" in out, out[-500:]
    assert json.loads((d / "analysis.json").read_text())["verdict"] == rc.REFUSED
    child = _required_only_trial(tmp_path, monkeypatch, d)
    assert child["verdict"] == trial.NO_VERDICT
    assert "apply_frame" in child["reasons"][0]


def test_a_real_sound_defect_is_still_a_measured_fail_at_both_entry_points(tmp_path,
                                                                           monkeypatch):
    """plan090: the repair must not turn every bad outcome into NO VERDICT. A
    real-looking session with a 20 ms dropout is FAIL through the CLI (exit
    1) and through the trial wrapper."""
    import trial
    src = rc.synth_session(tmp_path / "dropout-src", defect="dropout")
    d = _as_real(src, tmp_path)
    code, out = _cli_analyse(d)
    assert code == 1 and "dropout" in out, out[-500:]
    child = _required_only_trial(tmp_path, monkeypatch, d)
    assert child["verdict"] == trial.FAIL
    assert any("dropout" in r for r in child["reasons"])


def test_session_properties_say_where_they_were_not_evaluated(clean, tmp_path):
    """Judge N1: `properties` read `residual: PASS` although no held take
    was scored for it. A PASS must name the takes it does not cover."""
    rec = rc.analyse(_live_session(clean, tmp_path))
    assert rec["verdict"] == rc.PASS, rec["reasons"]
    for p in ("residual", "timing", "gain", "clock", "dropout"):
        v = rec["properties"][p]
        assert v["verdict"] == "PASS", (p, v)
        assert {"held-1", "held-2", "tone-1", "pulse-1"} <= set(v["not_evaluated_on"]), (p, v)
        assert "held-1" not in v["evaluated_on"] and v["evaluated_on"], (p, v)


@pytest.mark.parametrize("verdict", [rc.PASS, rc.FAIL])
def test_an_io_error_at_the_final_record_write_is_an_execution_error(
        tmp_path, monkeypatch, capsys, verdict):
    """#340: if the FINAL atomic write of analysis.json fails (os.replace
    raising OSError), the run is an EXECUTION ERROR -- exit 3, not the
    exception escaping main() as exit 1 (this tool's FAIL code) -- the bundle
    keeps this run's in-progress ERROR record, and no temporary file is left
    behind. Parametrised over PASS and FAIL: neither measured verdict may be
    reported when it never reached disk."""
    d = tmp_path / "bundle"
    d.mkdir()
    monkeypatch.setattr(rc, "analyse", lambda *a, **k: {
        "schema": rc.RECORD_SCHEMA, "verdict": verdict, "reasons": ["stub"]})
    real_replace = rc.os.replace
    calls = []

    def replace(src, dst):
        calls.append(dst)
        if len(calls) >= 2:                          # the FINAL write
            raise OSError(28, "No space left on device")
        return real_replace(src, dst)
    monkeypatch.setattr(rc.os, "replace", replace)
    code = rc.main(["analyse", "--bundle", str(d)])
    out = capsys.readouterr().out
    assert len(calls) == 2, calls
    assert code == 3, out
    rec = json.loads((d / "analysis.json").read_text())
    assert rec["verdict"] == rc.ERROR and "in progress" in rec["reasons"][0]
    assert sorted(p.name for p in d.iterdir()) == ["analysis.json"]
    assert "ERROR" in out and "OSError" in out


def test_an_io_error_at_the_in_progress_write_is_an_execution_error(
        tmp_path, monkeypatch, capsys):
    """#340 companion: the FIRST write failing is also exit 3 with no tmp
    left, and the analysis is not run (there is nowhere to record it)."""
    d = tmp_path / "bundle"
    d.mkdir()
    ran = []
    monkeypatch.setattr(rc, "analyse", lambda *a, **k: ran.append(1))

    def replace(src, dst):
        raise OSError(13, "Permission denied")
    monkeypatch.setattr(rc.os, "replace", replace)
    code = rc.main(["analyse", "--bundle", str(d)])
    out = capsys.readouterr().out
    assert code == 3, out
    assert not ran
    assert list(d.iterdir()) == []


def test_a_live_schedule_render_never_overwrites_the_frozen_references():
    """#306: legacy R0 evidence is frozen. A live-schedule render REFUSES the
    frozen directory before anything is simulated or written."""
    import r0_reference as rr
    before = {p.name: p.read_bytes() for p in rc.REFERENCES.iterdir() if p.is_file()}
    code = rr.main(["render", "--out", str(rc.REFERENCES), "--schedule", "live",
                    "--commands", "held-default"])
    assert code == 2
    assert {p.name: p.read_bytes() for p in rc.REFERENCES.iterdir() if p.is_file()} == before


def test_a_bracket_wider_than_the_claimed_bound_qualifies_nothing(tmp_path):
    rec, host = _qual_inputs(tmp_path)
    ht_rec = host["hold_timing"]
    est = ht_rec["gate_apply_estimate"]
    ht_rec["gate_apply_bounds"] = [est - 2000, est + 2000]
    assert any("gives 2000" in p for p in rc.host_log_problems(host))
    ok, msg = rc.release_qualification({"record": rec}, host)
    assert ok is False and "NOT EVALUATED" in msg, msg


@pytest.mark.parametrize("image", ["r0", "r1"])
def test_the_live_reference_replays_the_images_own_command(image, tmp_path, monkeypatch):
    """render_one stopped at the RTL replay: what it hands the replay must be
    the manifest command's live bytes (R1's carries its known-state start)."""
    import hold_timing as ht
    import verify_uart_bridge as vub
    manifest = rc.rr.load_manifest(rc.rr.IMAGES[image]["manifest"])
    spec = manifest["commands"]["held-default"]
    fed = []
    monkeypatch.setattr(vub, "simulate_replay",
                        lambda prefix, *a, **k: fed.append(rc.rr.sha256_file(f"{prefix}.cmds")))
    with pytest.raises(rc.rr.Refused, match="replay did not run"):
        rc.rr.render_one("held-default", spec, manifest, tmp_path, 0.1, schedule="live")
    want = ht.measure(rc.rr.cli_argv(spec["command"]))
    ht.write_held_rtl_capture(want["_harness"], tmp_path / "want")
    assert fed == [rc.rr.sha256_file(tmp_path / "want.cmds")]


@pytest.mark.parametrize("image,frozen", [("r1", "r0"), ("r0", "r1"), ("r1", "r1")])
def test_a_live_render_never_enters_a_frozen_set(image, frozen, capsys):
    out = rc.rr.IMAGES[frozen]["refdir"]
    assert rc.rr.main(["--image", image, "render", "--schedule", "live",
                       "--out", str(out)]) == 2
    assert "may not overwrite" in capsys.readouterr().out + capsys.readouterr().err


def test_live_render_refuses_the_simulators_wrong_stimulus(tmp_path, monkeypatch):
    import verify_uart_bridge as vub

    def replay(_prefix, outdir, **_):
        outdir.mkdir(parents=True)
        (outdir / "run_identity.json").write_text(json.dumps(
            {"identity": {"stimulus": "f" * 64}}))
        return {}

    monkeypatch.setattr(vub, "simulate_replay", replay)
    monkeypatch.setattr(rc.rr, "identity_problems", lambda *_: [])
    manifest = rc.rr.load_manifest()
    with pytest.raises(rc.rr.Refused, match="consumed a different stimulus"):
        rc.rr.render_one("held-default", manifest["commands"]["held-default"],
                         manifest, tmp_path, 0.1, schedule="live")
    assert not (tmp_path / "held-default.json").exists()
    assert not (tmp_path / "held-default.wav").exists()


# ---- #306: the release comparison against the RENDERED live references --------
# fpga/release/evidence/r0-reference-live/ was rendered from each held command's
# live bytes through the R0 image's UART RTL, and the displaced captures are the
# same RTL with the gate-off due moved (fpga/hold_rtl_batch.py). The capture is
# DIGITAL (RTL I2S with the synthetic interface's delay, gain, clock and noise),
# never a board. PRODUCTION path: allow_synthetic stays False.
_ROOT = pathlib.Path(__file__).resolve().parents[1]
_LIVE_DIR = _ROOT / "fpga" / "release" / "evidence" / "r0-reference-live"
_DISPLACED = _ROOT / "fpga" / "reports" / "hold-rtl-306-displaced"
_HELD_TAKE = {"held-default": "held-1", "held-m5a-saw": "tone-1",
              "held-m5a-pulse": "pulse-1"}


@pytest.fixture(scope="module")
def rendered_live(tmp_path_factory):
    """(reference dir, synthetic capture of it) with the three held references
    replaced by the rendered live ones."""
    base = tmp_path_factory.mktemp("live306")
    refs = base / "refs"
    shutil.copytree(rc.REFERENCES, refs)
    for f in _LIVE_DIR.iterdir():
        shutil.copyfile(f, refs / f.name)
    return refs, rc.synth_session(base / "clean", refdir=refs)


def test_only_a_resolving_release_is_compared(rendered_live, tmp_path):
    """held-default's release is compared and the clean session passes. The
    M5A presets' is NOT: no tested displacement fails there, and the record
    names the missing observation."""
    refs, clean = rendered_live
    bundle = _held_live_session(clean, tmp_path)
    assert rc.main(["analyse", "--image", "r0", "--bundle", str(bundle),
                    "--references", str(refs)]) == 0
    rec = json.loads((bundle / "analysis.json").read_text())
    assert rec["verdict"] == rc.PASS, rec["reasons"]
    cov = rec["coverage"]["release_compared"]
    assert cov["held-1"] is True and cov["held-2"] is True
    takes = {t["id"]: t["metrics"] for t in rec["takes"]}
    for take in ("tone-1", "pulse-1"):
        assert cov[take] is False, take
        assert "missing observation" in takes[take]["coverage"]["excluded_why"]


@pytest.mark.parametrize("way", ["early", "late"])
@pytest.mark.parametrize("key", sorted(_HELD_TAKE))
def test_a_release_displaced_in_the_rtl(rendered_live, tmp_path, key, way):
    """NEGATIVE CONTROL: the host log is clean and claims the right hold; only
    the audio's release is 96 frames (2 ms) out, rendered by the image's RTL.
    held-default: CAUGHT. M5A: recorded BLIND -- and therefore never counted
    as compared."""
    refs, clean = rendered_live
    d = _held_live_session(clean, tmp_path)
    take = _HELD_TAKE[key]
    s = json.loads((d / "session.json").read_text())
    i = next(k for k, t in enumerate(s["takes"]) if t["id"] == take)
    _, x = rc.read_capture(_DISPLACED / f"{key}-{way}.wav")
    y = rc.synth_take(x[:, 0], delay=rc.CLEAN["delays"][i % len(rc.CLEAN["delays"])],
                      gain=rc.CLEAN["gain"], ppm=rc.CLEAN["ppm"],
                      noise_dbfs=rc.CLEAN["noise_dbfs"], hpf_hz=rc.CLEAN["hpf_hz"],
                      rng=np.random.default_rng(99))
    rc.write_capture_wav(d / s["takes"][i]["wav"], y)
    rec = rc.analyse(d, refdir=refs)
    got = {t["id"]: t for t in rec["takes"]}[take]
    if key == "held-default":
        assert got["metrics"]["release_compared"] is True, got["metrics"]
        assert rec["verdict"] == rc.FAIL and got["fails"], (rec["verdict"], got["fails"])
    else:
        assert got["metrics"]["release_compared"] is False, got["metrics"]
        assert not got["fails"], got["fails"]


@pytest.mark.parametrize("key", sorted(_HELD_TAKE))
def test_release_resolution_controls_are_the_whole_recorded_replays(tmp_path, monkeypatch,
                                                                    key):
    """The committed displaced captures bind to their replays; a clean prefix
    that stops before the early gate-off -- which equals the model sample for
    sample -- is REFUSED, even if the record is made to name its digest."""
    import hold_rtl_batch as batch
    import r0_release_resolution as resolution
    ref = resolution.wav(_LIVE_DIR / f"{key}.wav")
    lag = resolution.aligned(resolution.model_audio(key, tmp_path, 0, ref.size), ref)
    for way in batch.DISPLACEMENTS:
        resolution.displaced_control(key, way, ref.size, lag, tmp_path)

    prefix = tmp_path / f"{key}-early.wav"
    rc.rr.write_wav(prefix, ref[:3040])
    monkeypatch.setattr(resolution, "DISPLACED", tmp_path)
    with pytest.raises(resolution.Refused, match="not the recorded replay"):
        resolution.displaced_control(key, "early", ref.size, lag, tmp_path)
    record = json.loads(batch.RECORD.read_text())
    record["keys"][key]["displaced"]["early"]["wav_sha256"] = batch.sha256(prefix)
    monkeypatch.setattr(batch, "RECORD", tmp_path / "record.json")
    batch.RECORD.write_text(json.dumps(record))
    with pytest.raises(resolution.Refused, match="3040 frames"):
        resolution.displaced_control(key, "early", ref.size, lag, tmp_path)


def test_release_resolution_cli_handles_a_reference_refusal(tmp_path, monkeypatch, capsys):
    import r0_release_resolution as resolution

    def refuse_reference(_):
        raise rc.rr.Refused("displaced reference is unreadable")

    monkeypatch.setattr(resolution, "sweep", refuse_reference)
    out = tmp_path / "resolution.json"
    assert resolution.main(["--out", str(out)]) == 2
    assert "REFUSED: displaced reference is unreadable" in capsys.readouterr().out
    assert not out.exists()
