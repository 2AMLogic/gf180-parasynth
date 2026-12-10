"""#593: do the 808 toms carry H2..H4 that ours lack, and what makes them?

This is the QUALIFICATION INSTRUMENT, not a repair. It changes no model file.
Pieces, in the order they must be trusted:

  1. synth_mixture / harness: analytic decaying-sinusoid mixtures whose H2..H4
     are specified INDEPENDENTLY of the estimator (and of our model).
  2. the harmonic estimator, run through that same harness.
  3. the frozen judge, driven by a NEW preregistration (docs/scorecard/
     tom-distortion-593/prereg.json), not by the #558 one.
  4. start-red and injected-defect controls through the verdict path.

ACCEPTANCE BOUNDARY (round-4/5 review): one 0.28 s window cannot exclude a
partial within ~1 Hz of k*f0 (the measured blind zone: 179/432 such cases are
still accepted at an error beyond TOL_DB), and no validated input-qualification
apparatus exists. The estimator therefore never attests `interference_free`,
and a submitted boolean is NOT evidence: the judge DERIVES qualification from
per-harmonic `qual` evidence it verifies (an analytic component list, bound to
the reading's own f0 and to the estimator's window, containing a component AT
the declared fundamental itself -- a declaration nothing sits at can relocate
a nearby partial onto k*f0 exactly, and one that is not the list's strongest
component (with no competing fundamental inside QUAL_SEPARATION_HZ of it)
declares a fundamental H1 was not measured from (H1 is read from the dominant
peak; round-7 control J13) -- with the harmonic-role component AT k*f0
-- within QUAL_AT_KF0_TOL_HZ; a "harmonic" declared off the multiple is the
blind zone itself -- and every other component
>= QUAL_SEPARATION_HZ from k*f0). A resolved reading without verified evidence
is a DIAGNOSTIC: the judge REFUSES rather than score it, and `mechanism()` does
not count the take, however attractive the number.

START RED (docs/verification-rules.md rule 1): this module first existed with
only the stub estimator below. `harness_verdict(stub)` is the recorded red run.

CLI exit codes: 0 = the asked-for verdict is good (harness PASS, controls OK,
judge CONFIRMED or NO CANDIDATE); 1 = completed and negative (harness FAIL,
controls FAIL, judge NOT CONFIRMED); 2 = REFUSED -- the apparatus cannot
answer (a Refused exception, a controls baseline that is itself red, or a
judge REFUSED verdict). Refusal is never reported as success.
"""
from __future__ import annotations

import math
import pathlib
import sys

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "tools")]
from finite_number import is_finite_number as _finite  # noqa: E402
_REFUSAL_TOOLS = str(pathlib.Path(__file__).resolve().parents[2] / "tools")
if _REFUSAL_TOOLS not in sys.path:
    sys.path.append(_REFUSAL_TOOLS)
import refusal  # noqa: E402
import manifest as mf  # noqa: E402

PREREG = ROOT / "docs" / "scorecard" / "tom-distortion-593" / "prereg.json"


class Refused(refusal.Refused, RuntimeError):
    """The apparatus cannot answer. Distinct from pass and from fail."""


#: Injected defects (rule 5). Each must turn a named property red.
DEFECTS = ("stub-estimator", "missing-distortion", "leakage-as-h2",
           "preservation-bypass", "contaminated-confirmation", "target-ignored",
           "mechanism-bypass", "population-bypass", "nonfinite-bypass", "mechanism-gate-bypass",
           "floor-as-bound", "ambiguity-bypass", "nondetection-refutes", "qualification-bypass",
           "shifted-fundamental", "competing-fundamental")
INJECT: set = set()


# ---------------------------------------------------------------------------
# 1. closed-form ground truth
# ---------------------------------------------------------------------------
def synth_mixture(f0: float, tau: float, h_db=(-35.0, -38.0, -41.0), *, sr: int = 48000,
                  seconds: float = 0.5, glide_cents: float = 0.0, glide_tau: float = 0.03,
                  noise_db: float | None = None, h_tau_ratio=1.0, seed: int = 0) -> np.ndarray:
    """sum_k a_k exp(-t/(tau*r_k)) sin(k phi(t) + p_k), a_1 = 1, a_k = 10^(h_db[k-2]/20).
    phi' = 2 pi f(t), f(t) = f0 * 2^(glide_cents/1200 * exp(-t/glide_tau)) (a fall to f0).
    `h_tau_ratio` is a scalar or a per-harmonic tuple (2..4): 1.0 keeps H_k/H_1
    constant in time (an intrinsic waveform), 1/(k) models a polynomial of a
    decaying carrier. `noise_db` is white-noise rms in dB re the H1 amplitude."""
    t = np.arange(int(round(seconds * sr))) / sr
    f = f0 * 2.0 ** (glide_cents / 1200.0 * np.exp(-t / glide_tau))
    phi = 2 * np.pi * np.cumsum(f) / sr
    phi = phi - phi[0]
    rng = np.random.default_rng(seed)
    ph = rng.uniform(0, 2 * np.pi, 4)
    r = (list(h_tau_ratio) if hasattr(h_tau_ratio, "__len__") else [h_tau_ratio] * len(h_db))
    y = np.exp(-t / tau) * np.sin(phi + ph[0])
    for k, (db, rk) in enumerate(zip(h_db, r), start=2):
        y += 10 ** (db / 20) * np.exp(-t / (tau * rk)) * np.sin(k * phi + ph[k - 1])
    if noise_db is not None:
        y = y + rng.standard_normal(len(t)) * 10 ** (noise_db / 20)
    return y


def apply_quadratic(y: np.ndarray, h2_db: float) -> np.ndarray:
    """The candidate distortion under test: y + c*y^2, with c chosen so H2 sits
    at `h2_db` re H1 at the strike (peak amplitude A): H2/H1 = c*A/2."""
    if "missing-distortion" in INJECT:
        return np.array(y, copy=True)
    A = float(np.max(np.abs(y)))
    c = 2 * 10 ** (h2_db / 20) / A
    return y + c * y * y


# ---------------------------------------------------------------------------
# 2. estimator: START RED -- the stub has the right ports and no behaviour
# ---------------------------------------------------------------------------
def stub_levels(y, sr, onset=0, **kw) -> dict:
    """Right ports, no behaviour: reports a perfectly clean signal."""
    return {"f0": 0.0, "db": [-120.0, -120.0, -120.0], "resolved": [False] * 3,
            "floor_db": [-120.0] * 3, "slip_hz": [None] * 3, "ambiguous": [False] * 3,
            "interference_free": [False] * 3, "qual": None}


SUPPORTED_RATES = (44100, 48000)
SILENT = 1e-6                 # absolute peak below which the input is silent
F_RANGE = (40.0, 600.0)       # fundamental search range, Hz
BAND = 0.05                   # +-5 % about k*f0
LOC_TOL = 0.03                # a harmonic's peak must sit within 3 % of k*f0
NFFT = 1 << 17


def _bh(n):
    from scipy.signal.windows import blackmanharris
    return blackmanharris(n, sym=False)


def _band_peak(S, f, lo, hi):
    m = (f >= lo) & (f <= hi)
    if not m.any():
        return 0.0, 0.0
    i = int(np.argmax(np.where(m, S, 0.0)))
    return float(S[i]), float(f[i])


def _window_spectrum(y, sr, a, b, rect=False):
    seg = y[a:b]
    w = np.ones(len(seg)) if rect else _bh(len(seg))
    return np.abs(np.fft.rfft(seg * w, NFFT)), np.fft.rfftfreq(NFFT, 1 / sr)


def _check_input(y, sr):
    if sr not in SUPPORTED_RATES:
        raise Refused(f"unsupported sample rate {sr}")
    y = np.asarray(y, dtype=np.float64)
    if y.ndim != 1 or y.size == 0:
        raise Refused("empty or non-1-D input")
    if not np.all(np.isfinite(y)):
        raise Refused("non-finite samples")
    if float(np.max(np.abs(y))) < SILENT:
        raise Refused("silent input")
    return y


def fit_tau(y, sr, f0, a, b) -> float:
    """Envelope time constant of the fundamental over [a, b): log-linear fit of
    the analytic envelope of a band-pass about f0."""
    from scipy.signal import butter, hilbert, sosfiltfilt
    sos = butter(4, [0.8 * f0 / (sr / 2), 1.2 * f0 / (sr / 2)], btype="bandpass", output="sos")
    env = np.abs(hilbert(sosfiltfilt(sos, y)))[a:b]
    t = np.arange(len(env)) / sr
    m = env > env.max() * 1e-4
    if m.sum() < 16:
        raise Refused("fundamental envelope not resolvable for a decay fit")
    slope = np.polyfit(t[m], np.log(env[m]), 1)[0]
    if slope >= -0.5:
        raise Refused(f"fundamental does not decay over the window (slope {slope:.2f}/s)")
    return float(-1.0 / slope)


GLIDE_MAX_CENTS = 60.0        # validated domain: fundamental excursion inside the window


def glide_span_cents(y, sr, f0, a, b) -> float:
    """5-95 percentile spread of the fundamental's smoothed instantaneous
    frequency over [a, b), in cents (analytic phase of a band-pass about f0)."""
    from scipy.signal import butter, hilbert, sosfiltfilt
    sos = butter(4, [0.8 * f0 / (sr / 2), 1.2 * f0 / (sr / 2)], btype="bandpass", output="sos")
    z = hilbert(sosfiltfilt(sos, y))
    inst = np.diff(np.unwrap(np.angle(z))) * sr / (2 * np.pi)
    m = max(int(0.02 * sr), 1)
    sm = np.convolve(inst, np.ones(m) / m, mode="valid")
    seg = sm[max(a - m, 0):max(b - m, 1)]
    seg = seg[len(seg) // 20: len(seg) - len(seg) // 20]
    if len(seg) < 8 or np.any(seg <= 0):
        raise Refused("fundamental frequency track not resolvable")
    lo, hi = np.percentile(seg, [5, 95])
    return float(1200 * math.log2(hi / lo))


#: A harmonic is PHASE-LOCKED to the fundamental: phi_k(t) = k phi_1(t) at every instant, glide or
#: not, so the mean rate of arg(z_k conj(z_1)^k) is 0 Hz. A nearby inharmonic partial (or a second
#: component inside the +-5 % band) drifts against it. `_slip_rate_hz` measures that rate; a
#: harmonic that would be "resolved" but slips by more than SLIP_MAX_HZ reads UNRESOLVED
#: (ambiguous), because the level at its peak is then not the level of a harmonic. FROZEN from the
#: clean grid (max 0.11 Hz over the 1095 qualified reads at >= 40 dB analytic SNR) before any take was measured.
SLIP_MAX_HZ = 0.25
SLIP_BAND = 0.10              # +-10 % about f0 / k*f0 for the two analytic signals
SLIP_KEEP = 0.3               # only samples where |z_k| >= this fraction of its peak (noise-dominated tails drop out)
SLIP_TRIM = 0.1               # window ends dropped (Blackman-Harris taper)


def _slip_rate_hz(y, sr, a, b, f0, k) -> float:
    """Mean rate (Hz) at which harmonic k's phase drifts against k x the fundamental's phase,
    over [a, b). Band-limits the Blackman-Harris-windowed segment in the frequency domain
    (so the much larger fundamental's leakage is window-limited, not filter-limited), forms
    u = z_k conj(z_1)^k, and takes the angle of the sum of unit-magnitude lag-1 products over
    the strong samples. 0 for an isolated harmonic; ~ the separation (Hz) for a lone partial
    beside it; small only when the partial is smaller than ~1/3 of the harmonic."""
    seg = y[a:b] * _bh(b - a)
    X = np.fft.fft(seg)
    f = np.fft.fftfreq(len(seg), 1 / sr)

    # the band must hold the window's whole main lobe (+-4/T for Blackman-Harris) or the
    # edges truncate it and distort the phase: max(10 %, 4.5/T), but never into a neighbour
    def analytic(fc):
        half = min(max(SLIP_BAND * fc, 4.5 * sr / (b - a)), 0.45 * f0)
        m = (f >= fc - half) & (f <= fc + half)
        Z = np.zeros_like(X)
        Z[m] = 2 * X[m]
        return np.fft.ifft(Z)

    z1, zk = analytic(f0), analytic(k * f0)
    n = len(seg)
    lo, hi = int(SLIP_TRIM * n), int((1 - SLIP_TRIM) * n)
    u = (zk * np.conj(z1) ** k)[lo:hi]
    strong = np.abs(zk[lo:hi]) >= SLIP_KEEP * np.abs(zk[lo:hi]).max()
    p = u[1:] * np.conj(u[:-1])
    mag = np.abs(p)
    w = (strong[1:] & strong[:-1]) & (mag > 0)
    if not w.any():
        return math.inf
    return float(np.angle(np.sum(p[w] / mag[w])) * sr / (2 * math.pi))


def harmonic_levels(y, sr, onset: int = 0, win=(0.02, 0.30), _rect=False) -> dict:
    """H2..H4 in dB re H1 over [onset+win0, onset+win1), with, per harmonic, its
    own FLOOR (the larger of the apparent level the same window reads on a pure
    sinusoid with this f0 and decay, and the larger neighbouring off-harmonic
    band) and `resolved` = clears the floor by RESOLVE_MARGIN_DB, sits at k*f0 AND
    is phase-locked to the fundamental (`slip_hz` <= SLIP_MAX_HZ). A second
    component inside the band makes it `ambiguous` and unresolved.
    `interference_free` is ALWAYS False and `qual` is None here: this
    measurement cannot establish the absence of a partial within its blind
    radius (|sep| within ~1 Hz of k*f0 is not separable by one window, and
    |sep| <= SLIP_MAX_HZ passes even the phase-lock gate), so it must never
    self-attest and it produces no qualification evidence. Only verified `qual`
    evidence carried by a record may qualify a reading, and only qualified
    readings may decide selection or mechanism (see the module docstring).
    REFUSES on non-finite, silent, short, unsupported-rate or unresolved-
    fundamental input. Validated domain: docs/scorecard/tom-distortion-593/."""
    y = _check_input(y, sr)
    a, b = onset + int(round(win[0] * sr)), onset + int(round(win[1] * sr))
    if b > len(y):
        raise Refused(f"window ends at {b} but the signal has {len(y)} samples")
    if b - a < int(0.1 * sr):
        raise Refused("measurement window shorter than 100 ms")
    S, f = _window_spectrum(y, sr, a, b, _rect)
    lo, hi = F_RANGE
    i0 = int(np.argmax(np.where((f > lo) & (f < hi), S, 0.0)))
    f0 = float(f[i0])
    if f0 < lo * 1.1 or f0 > hi * 0.9:
        raise Refused(f"fundamental {f0:.1f} Hz at the edge of the search range")
    if 4 * f0 * (1 + BAND) > 0.45 * sr:
        raise Refused(f"H4 of {f0:.0f} Hz is too close to Nyquist")
    inband = S[(f > lo) & (f < hi)]
    if S[i0] < 30.0 * float(np.median(inband)):
        raise Refused("fundamental not resolved above the spectral median")
    tau = fit_tau(y, sr, f0, a, b)
    gl = glide_span_cents(y, sr, f0, a, b)
    if gl > GLIDE_MAX_CENTS:
        raise Refused(f"fundamental moves {gl:.0f} cents inside the window "
                      f"(validated domain <= {GLIDE_MAX_CENTS:.0f}): H2..H4 would be smeared")
    n = np.arange(len(y)) / sr
    null = np.exp(-n / tau) * np.sin(2 * np.pi * f0 * n)
    Sn, _ = _window_spectrum(null, sr, a, b, _rect)
    h1, _ = _band_peak(S, f, f0 * (1 - BAND), f0 * (1 + BAND))
    h1n, _ = _band_peak(Sn, f, f0 * (1 - BAND), f0 * (1 + BAND))
    db, floor, ok, slip, amb = [], [], [], [], []
    for k in (2, 3, 4):
        pk, fk = _band_peak(S, f, k * f0 * (1 - BAND), k * f0 * (1 + BAND))
        nk, _ = _band_peak(Sn, f, k * f0 * (1 - BAND), k * f0 * (1 + BAND))
        off = max(_band_peak(S, f, (k + d) * f0 * (1 - BAND), (k + d) * f0 * (1 + BAND))[0]
                  for d in (-0.5, 0.5))
        lvl = 20 * math.log10(max(pk, 1e-300) / h1)
        fl = 20 * math.log10(max(nk / h1n, off / h1, 1e-300))
        db.append(lvl)
        floor.append(fl)
        good = bool(pk > 0 and abs(fk / (k * f0) - 1) <= LOC_TOL and lvl >= fl + RESOLVE_MARGIN_DB)
        sl = _slip_rate_hz(y, sr, a, b, f0, k) if good else None
        locked = sl is not None and abs(sl) <= SLIP_MAX_HZ
        if "ambiguity-bypass" in INJECT:
            locked = good
        slip.append(sl)
        amb.append(bool(good and not locked))
        ok.append(bool(good and locked))
    if "leakage-as-h2" in INJECT:                  # the floor guard removed
        ok = [True] * 3
    return {"f0": f0, "tau": tau, "glide_cents": gl, "db": db, "resolved": ok, "floor_db": floor,
            "slip_hz": slip, "ambiguous": amb, "interference_free": [False] * 3, "qual": None}


def estimate(y, sr, onset: int = 0, **kw) -> dict:
    """The acceptance estimator (what the harness, the properties and the takes use)."""
    if "stub-estimator" in INJECT:
        return stub_levels(y, sr, onset)
    return harmonic_levels(y, sr, onset, **kw)


ESTIMATOR = estimate


# ---------------------------------------------------------------------------
# the known-answer harness (the same estimator that is later used on takes)
# ---------------------------------------------------------------------------
#: Tolerances are FROZEN from the grid below (see docs/scorecard/tom-distortion-593/
#: knownanswer.json) and may not be edited after a candidate has been measured.
TOL_DB = 2.5                  # observed max 2.09 dB on the grid (glide 60 cents x H4 at ~20 dB SNR) + margin
RESOLVE_MARGIN_DB = 6.0       # a harmonic must clear its own floor by this much
#: The acceptance boundary's qualification constants. A component closer than
#: QUAL_SEPARATION_HZ to k*f0 sits inside the measured blind zone (the
#: nearby_partials sweep: 0 of 648 gating cases accepted wrongly at >= 1.5 Hz,
#: 179/432 wrong inside ~1 Hz at T = 0.28 s); QUAL_WIN_S is the estimator's
#: validated measurement window -- a qualification for any other window says
#: nothing about a reading this instrument took. QUAL_AT_KF0_TOL_HZ is how far
#: off k*f0 the harmonic-role component may sit in a spec: an analytic
#: construction puts it at the exact multiple, and anything looser admits the
#: blind-zone partial declared AS the harmonic (found by the malformed-evidence
#: control: a spec with the "harmonic" at k*f0 + 0.25 Hz passed a LOC_TOL
#: match). FROZEN with the sweep.
QUAL_SEPARATION_HZ = 1.5
QUAL_WIN_S = 0.28
QUAL_AT_KF0_TOL_HZ = 0.01
SPEC_FLOOR_DB = -60.0         # harnessed range: harmonics specified at or above this


def ka_grid() -> list:
    """Independent specifications across the tom range (f0 70..330 Hz, tau
    60..300 ms, both sample rates), with and without glide and noise."""
    cases = []
    for sr in (44100, 48000):
        for f0 in (72.0, 110.0, 165.0, 247.0, 330.0):
            for tau in (0.06, 0.15, 0.30):
                for h_db in ((-33.0, -37.0, -41.0), (-45.0, -50.0, -55.0), (-58.0, -60.0, -60.0)):
                    for glide, gtau in ((0.0, 0.03), (60.0, 0.03), (60.0, 0.1)):
                        for noise in (None, -60.0, -50.0):
                            cases.append(dict(f0=f0, tau=tau, h_db=h_db, sr=sr, glide_cents=glide,
                                              glide_tau=gtau, noise_db=noise))
    return cases


SNR_REQ_DB = 40.0             # harnessed domain: harmonic's analytic SNR in the window. Raised from 20:
#                               the phase-lock (ambiguity) test is noise-limited -- at 20-30 dB its
#                               measured |slip| reached 6 Hz on CLEAN harmonics, at >= 40 dB 0.43 Hz.


def analytic_snr_db(c: dict, k: int) -> float:
    """Closed-form SNR of the specified harmonic k (index into h_db) against the
    case's white noise in the measurement window: tone peak |sum w e^{-t/tau}|/2
    over noise sigma * sqrt(sum w^2). No estimator is involved."""
    if c["noise_db"] is None:
        return math.inf
    sr = c["sr"]
    a, b = int(round(0.02 * sr)), int(round(0.30 * sr))
    n = np.arange(a, b)
    w = _bh(b - a)
    tone = 10 ** (c["h_db"][k] / 20) * abs(np.sum(w * np.exp(-n / sr / c["tau"]))) / 2
    return 20 * math.log10(tone / (10 ** (c["noise_db"] / 20) * math.sqrt(np.sum(w * w))))


def _run(estimator, y, sr, onset=0):
    return estimator(y, sr, onset=onset)


def harness_verdict(estimator, grid=None, nearby: bool = True) -> dict:
    """Run the estimator over the analytic grid. PASS needs: every specified
    harmonic >= SPEC_FLOOR_DB is read as RESOLVED within TOL_DB; every absent
    harmonic (pure decaying sinusoids) is NOT resolved; every refusal case
    raises Refused. Anything else is FAIL, and a Refused where a number was
    owed is counted as REFUSED-WRONGLY, not skipped."""
    grid = ka_grid() if grid is None else grid
    errs, missed, wrong_refusal = [], 0, 0
    for c in grid:
        y = synth_mixture(c["f0"], c["tau"], c["h_db"], sr=c["sr"], glide_cents=c["glide_cents"],
                          glide_tau=c["glide_tau"], noise_db=c["noise_db"])
        try:
            r = _run(estimator, y, c["sr"])
        except Refused:
            wrong_refusal += 1
            continue
        for k, want in enumerate(c["h_db"]):
            if want < SPEC_FLOOR_DB or analytic_snr_db(c, k) < SNR_REQ_DB:
                continue
            if not r["resolved"][k]:
                missed += 1
            else:
                errs.append(r["db"][k] - want)
    false_resolved = 0
    for sr in (44100, 48000):
        for f0 in (72.0, 165.0, 330.0):
            for tau in (0.06, 0.15, 0.30):
                for glide in (0.0, 60.0):
                    for noise in (None, -50.0):
                        y = synth_mixture(f0, tau, (), sr=sr, glide_cents=glide, noise_db=noise)
                        try:
                            r = _run(estimator, y, sr)
                        except Refused:
                            continue
                        false_resolved += sum(bool(x) for x in r["resolved"])
    refusal_ok, refusal_bad = refusal_cases(estimator)
    ea = np.abs(np.array(errs)) if errs else np.array([math.inf])
    out = {"n_cases": len(grid), "n_read": len(errs), "missed_resolved": missed,
           "refused_wrongly": wrong_refusal, "false_resolved_on_absent": false_resolved,
           "max_abs_err_db": float(ea.max()), "p95_abs_err_db": float(np.percentile(ea, 95)) if errs else math.inf,
           "refusal_cases_ok": refusal_ok, "refusal_cases_bad": refusal_bad}
    if nearby:
        out["nearby_partials"] = nearby_partial_summary(estimator)
    out["pass"] = bool(errs and missed == 0 and wrong_refusal == 0 and false_resolved == 0
                       and ea.max() <= TOL_DB and not refusal_bad
                       and (not nearby or (out["nearby_partials"]["required_wrong"] == 0
                                           and out["nearby_partials"]["comparable_wrong"] == 0)))
    return out


#: Nearby-partial sweep. A partial at k*f0 + sep_hz (locked to the carrier's glide track) beside a
#: harmonic specified at -40 dB re H1. Three classes, because the estimator's power differs:
#:   required   partial 10 dB ABOVE the harmonic (-30), |sep| >= 1.5 Hz: it must be REJECTED or read
#:              within TOL_DB of the specified harmonic. Gating (harness FAILS on any WRONG).
#:   comparable partial equal to the harmonic (-40), |sep| >= 1.5 Hz, two relative phases: the two
#:              interfere (error up to ~5 dB); same rule, also gating.
#:   blind      |sep| <= 1 Hz (< 0.3 of a 1/T bin): a partial is not separable from the harmonic by
#:              one 0.28 s window at all. MEASURED and recorded, never gating.
#: A partial 10 dB BELOW the harmonic moves the read by <= 20log10(1+0.316) = 2.4 dB < TOL_DB.
NEARBY_CLASSES = {"required": ((-30.0,), (1.5, 3.0, 6.0), (1.0,)),
                  "comparable": ((-40.0,), (1.5, 3.0, 6.0), (0.0, 2.1)),
                  "blind": ((-30.0, -40.0), (0.25, 0.5, 1.0), (1.0,))}


def nearby_partial_cases(cls: str) -> list:
    pdbs, seps, phases = NEARBY_CLASSES[cls]
    return [dict(f0=f0, tau=tau, k=k, sep_hz=sg * sp, partial_db=pdb, glide_cents=g, phase=ph)
            for f0 in (72.0, 165.0, 330.0) for tau in (0.06, 0.3) for k in (2, 3, 4)
            for sp in seps for sg in (-1, 1) for pdb in pdbs for g in (0.0, 60.0) for ph in phases]


def nearby_partial_outcome(c, estimator=None, sr: int = 48000) -> str:
    """REJECTED (unresolved or REFUSED) | ACCURATE (resolved within TOL_DB of the
    independently specified -40 dB harmonic) | WRONG (resolved, off by more)."""
    estimator = estimator or estimate
    y = synth_mixture(c["f0"], c["tau"], (-40.0, -40.0, -40.0), sr=sr, glide_cents=c["glide_cents"],
                      glide_tau=0.1, noise_db=None)
    t = np.arange(len(y)) / sr
    # the partial rides the carrier's glide track, offset by sep_hz at the end of the glide
    f = c["f0"] * 2.0 ** (c["glide_cents"] / 1200.0 * np.exp(-t / 0.1))
    phi = 2 * np.pi * np.cumsum(f) / sr
    y = y + 10 ** (c["partial_db"] / 20) * np.exp(-t / c["tau"]) * np.sin(
        c["k"] * phi + 2 * np.pi * c["sep_hz"] * t + c["phase"])
    try:
        r = _run(estimator, y, sr)
    except Refused:
        return "REJECTED"
    i = c["k"] - 2
    if not r["resolved"][i]:
        return "REJECTED"
    return "ACCURATE" if abs(r["db"][i] + 40.0) <= TOL_DB else "WRONG"


def nearby_partial_summary(estimator) -> dict:
    out = {}
    for name in NEARBY_CLASSES:
        res = [nearby_partial_outcome(c, estimator) for c in nearby_partial_cases(name)]
        out[f"{name}_n"] = len(res)
        out[f"{name}_wrong"] = res.count("WRONG")
        out[f"{name}_rejected"] = res.count("REJECTED")
        out[f"{name}_accurate"] = res.count("ACCURATE")
    return out


def frozen_constants() -> dict:
    return {"TOL_DB": TOL_DB, "RESOLVE_MARGIN_DB": RESOLVE_MARGIN_DB, "SPEC_FLOOR_DB": SPEC_FLOOR_DB,
            "SNR_REQ_DB": SNR_REQ_DB, "GLIDE_MAX_CENTS": GLIDE_MAX_CENTS, "SLIP_MAX_HZ": SLIP_MAX_HZ,
            "SLIP_KEEP": SLIP_KEEP, "SLIP_BAND": SLIP_BAND, "SLIP_TRIM": SLIP_TRIM,
            "QUAL_SEPARATION_HZ": QUAL_SEPARATION_HZ, "QUAL_WIN_S": QUAL_WIN_S,
            "QUAL_AT_KF0_TOL_HZ": QUAL_AT_KF0_TOL_HZ}


def refusal_cases(estimator):
    """Inputs the estimator must REFUSE (the dangerous answer is a number)."""
    sr = 48000
    good = synth_mixture(110.0, 0.15, (-35.0, -38.0, -41.0), sr=sr)
    bad = {
        "nan": np.where(np.arange(len(good)) == 5000, np.nan, good),
        "inf": np.where(np.arange(len(good)) == 5000, np.inf, good),
        "silent": np.zeros_like(good),
        "below_silence_floor": good * 1e-9,
        "short_window": good[: int(0.12 * sr)],
        "f0_too_high_for_h4": synth_mixture(11000.0, 0.15, (-35.0, -38.0, -41.0), sr=sr),
        "glide_outside_domain": synth_mixture(110.0, 0.15, (-35.0, -38.0, -41.0), sr=sr,
                                              glide_cents=480.0, glide_tau=0.1),
        "unsupported_rate": good,
        "empty": np.zeros(0),
    }
    ok, badl = [], []
    for name, y in bad.items():
        try:
            _run(estimator, y, 8000 if name == "unsupported_rate" else sr)
            badl.append(name)
        except Refused:
            ok.append(name)
        except Exception:                        # an execution error is NO VERDICT, not a refusal
            badl.append(name + " (raised a non-Refused error)")
    return ok, badl


# ---------------------------------------------------------------------------
# mechanism: does H_k re H1 fall with time like a POLYNOMIAL OF THE DECAYING
# CARRIER (a nonlinearity after the resonator), or stay constant (harmonics
# inside the waveform)?  y + c*y^2 puts H2 on exp(-2t/tau): H2/H1 falls
# 8.686*(t/tau) dB per second of window separation; a constant-ratio mixture
# does not move.  Known answers for both are synth_mixture(h_tau_ratio=...).
# ---------------------------------------------------------------------------
TRAJ_EARLY = (0.02, 0.14)
TRAJ_LATE = (0.18, 0.30)
TRAJ_DT = ((TRAJ_LATE[0] + TRAJ_LATE[1]) - (TRAJ_EARLY[0] + TRAJ_EARLY[1])) / 2
MIN_PRED_DB = 4.0           # below this predicted fall the two classes cannot be told apart
POLY_BAND = (0.6, 1.4)      # observed/predicted fall ratio for "polynomial of the carrier"
CONST_BAND = 0.25           # |observed/predicted| below this is "constant ratio"


def harmonic_trajectory(y, sr, onset: int = 0) -> dict:
    e = harmonic_levels(y, sr, onset, TRAJ_EARLY)
    l = harmonic_levels(y, sr, onset, TRAJ_LATE)
    pred = -8.686 * TRAJ_DT / e["tau"]          # dB for k=2 (order k-1 = 1)
    out = {"tau": e["tau"], "predicted_fall_db_k2": pred, "early": e, "late": l}
    if not (e["resolved"][0] and l["resolved"][0]):
        out["class"] = "insufficient"
        out["why"] = "H2 not resolved in both windows"
    elif abs(pred) < MIN_PRED_DB:
        out["class"] = "insufficient"
        out["why"] = f"predicted fall {pred:.1f} dB < {MIN_PRED_DB} dB: classes indistinguishable"
    else:
        s = (l["db"][0] - e["db"][0]) / pred
        out["observed_over_predicted"] = s
        out["class"] = ("polynomial-of-carrier" if POLY_BAND[0] <= s <= POLY_BAND[1] else
                        "constant-ratio" if abs(s) <= CONST_BAND else "indeterminate")
    if "mechanism-bypass" in INJECT:               # a classifier that always blames the output term
        out["class"] = "polynomial-of-carrier"
    return out


def mechanism_verdict(trajs: list, effect_real: bool | None, min_takes: int = 4,
                      frac: float = 0.75, n_unqualified: int = 0) -> dict:
    """Support / refutation / insufficient evidence for 'a polynomial after the
    resonator' as the source of the 808's H2..H4. Reported SEPARATELY from any
    feature improvement. `effect_real` = the recordings' harmonics clear their
    own null floor (leakage refuted); None = not measured, False = not detected ->
    INSUFFICIENT either way. REFUTED needs >= min_takes decidable constant-ratio takes.
    `n_unqualified` = takes that read a RESOLVED H2 which no input qualification
    attests free of a close interfering partial: those takes are not evidence,
    and if they are all there is, the verdict is INSUFFICIENT with that reason."""
    cls = [t["class"] for t in trajs]
    n_dec = sum(c != "insufficient" for c in cls)
    out = {"n_takes": len(cls), "n_decidable": n_dec, "effect_real": effect_real,
           "n_unqualified_resolved": n_unqualified,
           "counts": {c: cls.count(c) for c in sorted(set(cls))}}
    if n_unqualified and not trajs:
        out["verdict"], out["why"] = "INSUFFICIENT", (
            f"{n_unqualified} take(s) read a resolved H2 that no input qualification attests free of a "
            "close interfering partial (one 0.28 s window cannot exclude a partial within ~1 Hz of "
            "k*f0): those readings are diagnostics, and the mechanism question is refused until a "
            "validated input qualification exists")
    elif effect_real is None:
        out["verdict"], out["why"] = "INSUFFICIENT", "effect (H2 above leakage floor) not measured"
    elif effect_real is False and "nondetection-refutes" not in INJECT:
        # a floor is not an upper bound: failing to clear it is "not detected", never "absent"
        out["verdict"], out["why"] = "INSUFFICIENT", ("H2 not detected above the leakage floor: "
                                                      "non-detection is not evidence of absence")
    elif effect_real is False:                       # the defeated rule
        out["verdict"], out["why"] = "REFUTED", ("the recordings' H2..H4 do not clear the leakage floor: "
                                                 "there is no distortion to explain")
    elif n_dec < min_takes:
        out["verdict"], out["why"] = "INSUFFICIENT", f"only {n_dec} decidable takes (< {min_takes})"
    elif cls.count("polynomial-of-carrier") >= frac * n_dec:
        out["verdict"], out["why"] = "SUPPORTED", "H2 falls with the carrier's squared envelope"
    elif cls.count("constant-ratio") >= frac * n_dec:
        out["verdict"], out["why"] = "REFUTED", ("H2/H1 is constant in time: harmonics are inside the "
                                                  "waveform, not made by a post-resonator polynomial")
    else:
        out["verdict"], out["why"] = "INSUFFICIENT", "mixed or indeterminate trajectories"
    return out


# ---------------------------------------------------------------------------
# 3. preregistration reader and the frozen judge
# ---------------------------------------------------------------------------
def load_prereg(path: pathlib.Path = PREREG) -> dict:
    import json
    if not path.exists():
        raise Refused(f"preregistration missing: {path}")
    p = json.loads(path.read_text())
    for k in ("issue", "frozen", "corpus", "prior_seen", "development", "preservation_only",
              "confirmation", "features", "targets", "candidates", "rules"):
        if k not in p:
            raise Refused(f"preregistration lacks '{k}'")
    if p["issue"] != 593:
        raise Refused("preregistration is not #593's (the #558 split may not be reused)")
    return p


def _spec_qual(f0: float, db, partials=()) -> list:
    """Qualification EVIDENCE for an analytic fixture: every component of the
    mixture the reading was made on, as independently specified by the
    known-answer construction. Nothing here is a verdict -- the consumer derives
    interference-freeness from it (`_qualified`). `partials` are
    (multiple-of-f0, sep_hz, db) interfering components, if any."""
    comps = [{"f_hz": f0 * 1.0, "db": 0.0}]
    comps += [{"f_hz": f0 * k, "db": d} for k, d in zip((2, 3, 4), db)]
    comps += [{"f_hz": f0 * m + s, "db": d} for (m, s, d) in partials]
    return [{"kind": "analytic-spec", "f0": float(f0), "win_s": QUAL_WIN_S,
             "components": [dict(c) for c in comps]} for _ in range(3)]


def _qualified(h: dict, i: int) -> bool:
    """True only if the harm/target dict carries qualification EVIDENCE for
    harmonic i that THIS CONSUMER VERIFIES (round-5 review: a submitted
    `interference_free` boolean is a claim, not evidence, and is never read).
    The evidence must be an analytic-spec component list that (a) is bound to
    the reading by matching its measured f0 (within LOC_TOL) and the
    estimator's window (QUAL_WIN_S), (b) contains exactly one component AT the
    declared fundamental (within QUAL_AT_KF0_TOL_HZ -- round-6 review: a
    declaration nothing sits at is inconsistent with its own component list,
    and shifting the declared fundamental relocates a nearby partial exactly
    onto k*f0, so 220.25 Hz read as "H2" of 110.125) with that component the
    STRONGEST of the list and no other component within QUAL_SEPARATION_HZ of
    it (round-7 review: a real but negligible -80 dB component at the
    declaration beside a 0 dB carrier satisfied the existence check while H1
    was measured from the carrier -- H1 comes from the dominant peak, and a
    competing fundamental inside the separability radius makes the attribution
    ambiguous; control J13 / `competing-fundamental`), (c) places exactly one
    component AT k*f0 (within QUAL_AT_KF0_TOL_HZ -- an analytic construction
    puts the harmonic at the exact multiple; a component declared off k*f0,
    even by the 0.25 Hz the blind zone cannot separate, is the unseparable
    case masquerading as the reading's harmonic and is refused), and (d)
    places every other component at least QUAL_SEPARATION_HZ away, the
    nearby_partials sweep's validated separability boundary (0 of 648 gating
    cases accepted wrongly at >= 1.5 Hz; 179/432 inside ~1 Hz). Fail closed:
    missing, malformed, mismatched or self-inconsistent evidence is no
    evidence. The residual, stated (rule 8): a wholly fabricated clean spec
    paired with readings measured elsewhere is not detectable here -- the
    list must still be internally consistent with its own declaration, but
    records are harness-produced (docs/verification-rules.md), forged
    measurement numbers are outside the judge's trust model, and the committed
    records pin which readings exist."""
    if "qualification-bypass" in INJECT:
        return bool(h["resolved"][i])          # the defeated guard: trust any submission
    k = i + 2
    f0 = h.get("f0")
    if not _finite(f0) or f0 <= 0:
        return False
    q = h.get("qual")
    if not isinstance(q, list) or len(q) != 3:
        return False
    e = q[i]
    if not isinstance(e, dict) or e.get("kind") != "analytic-spec":
        return False
    ef0, win = e.get("f0"), e.get("win_s")
    if not _finite(ef0) or ef0 <= 0 or not _finite(win) or abs(win - QUAL_WIN_S) > 0.005:
        return False
    if abs(ef0 - f0) > LOC_TOL * f0:
        return False                # bound to this reading's measured fundamental
    comps = e.get("components")
    if not isinstance(comps, list) or not comps:
        return False
    for c in comps:
        if not isinstance(c, dict) or not _finite(c.get("f_hz")) or not _finite(c.get("db")):
            return False            # an unknown level is not an absent component
    fund = [c for c in comps if abs(c["f_hz"] - ef0) <= QUAL_AT_KF0_TOL_HZ]
    if len(fund) != 1:
        if "shifted-fundamental" not in INJECT:
            return False            # nothing AT the declared fundamental: the list
                                    # contradicts its own declaration, and the shift
                                    # exists to relocate a partial onto k*ef0
    elif "competing-fundamental" not in INJECT:
        if any(c["db"] > fund[0]["db"] for c in comps):
            return False            # round-7 review: H1 is measured from the dominant
                                    # peak, so a spec whose declared fundamental is not
                                    # the strongest of its own components does not
                                    # describe the mixture the reading was taken on --
                                    # the -80 dB component at the declaration beside the
                                    # true 0 dB carrier satisfied the existence check
        if any(abs(c["f_hz"] - ef0) < QUAL_SEPARATION_HZ
               for c in comps if c is not fund[0]):
            return False            # a competing fundamental inside the separability
                                    # radius: one window cannot say which of the two
                                    # supplied H1, so the attribution is ambiguous
    at = [c for c in comps if abs(c["f_hz"] - k * ef0) <= QUAL_AT_KF0_TOL_HZ]
    if len(at) != 1:
        return False                # nothing established AT k*f0 to be a reading of
                                    # (a "harmonic" declared 0.25 Hz off IS the blind zone)
    return all(abs(c["f_hz"] - k * ef0) >= QUAL_SEPARATION_HZ
               for c in comps if c is not at[0])


def _harm_pair(base: dict, cand: dict, target: dict | None):
    """(shipped error, candidate error) in dB, mean over harmonics where the 808
    target is RESOLVED AND the shipped harmonic is resolved, else (None, None).
    Absence is never zero error. An unresolved shipped harmonic gets NO credit:
    "unresolved" means it failed the 6 dB clearance OR the frequency-location
    test, so its floor is NOT an upper bound on its level (a level up to
    RESOLVE_MARGIN_DB above the floor, or off-location, is still 'unresolved')
    and substituting the floor overstates the shipped error and the
    improvement. A candidate harmonic that is unresolved is charged the shipped
    error (no credit). Neither rule can overstate the improvement. A RESOLVED
    reading with no verified `qual` evidence is treated like an
    unresolved one: the 0.28 s window cannot exclude a partial within its blind
    radius, so the level can carry an unquantified error and must not score."""
    if not target or not base.get("harm") or not cand.get("harm"):
        return None, None
    eb, ec = [], []
    for i in range(3):
        if not target["resolved"][i]:
            continue
        t = target["db"][i]
        hb, hc = base["harm"], cand["harm"]
        ok_b = hb["resolved"][i] and _qualified(hb, i)
        if not ok_b and "floor-as-bound" not in INJECT:
            continue                                   # no establishable bound: no credit
        if ok_b:
            e0 = abs(hb["db"][i] - t)
        else:                                          # the defeated rule: floor taken as the level
            fl = hb.get("floor_db", [math.inf] * 3)[i]
            if not fl < t:
                continue
            e0 = abs(fl - t)
        ok_c = hc["resolved"][i] and _qualified(hc, i)
        e1 = abs(hc["db"][i] - t) if ok_c else e0
        eb.append(e0)
        ec.append(e1)
    if not eb:
        return None, None
    return sum(eb) / len(eb), sum(ec) / len(ec)


def _violations(base: dict, cand: dict, rule: dict, features, targets) -> list:
    out = []
    if "preservation-bypass" in INJECT:
        return out
    for f in features:
        if f in targets:
            continue
        rb, rc_ = base["ratio"].get(f), cand["ratio"].get(f)
        if rb is None and rc_ is None:
            # an explicit null on both sides is not a pass: preservation of this
            # feature cannot be verified on this row, so the row cannot confirm.
            out.append(f"{f} null-on-both-sides: preservation unverifiable")
            continue
        if rb is None or rc_ is None:
            out.append(f"{f} null-mismatch {rb}->{rc_}")
        elif rc_ > rb * rule["preserve_rel"] + rule["preserve_abs"]:
            out.append(f"{f} {rb:.2f}->{rc_:.2f}")
    dp = 20 * math.log10(cand["peak_fs"] / base["peak_fs"])
    if abs(dp) > rule["peak_db"]:
        out.append(f"peak {dp:+.2f} dB")
    if abs(cand["dc_fs"]) > abs(base["dc_fs"]) + rule["dc_abs_fs"]:
        out.append(f"dc {base['dc_fs']:+.4f}->{cand['dc_fs']:+.4f} FS")
    return out


def _validate_variant(k: str, name: str, v: dict, feats) -> None:
    """Schema and finiteness, BEFORE any scoring. A missing field is not a
    measured null, and a NaN would silently defeat every ordered comparison
    below (NaN > x is false): refuse what cannot be scored."""
    for key in ("ratio", "peak_fs", "dc_fs", "harm"):
        if key not in v:
            raise Refused(f"row {k} variant '{name}' lacks '{key}'")
    ratio = v["ratio"]
    if not isinstance(ratio, dict):
        raise Refused(f"row {k} variant '{name}': ratio is not a mapping")
    for f in feats:
        if f not in ratio:
            raise Refused(f"row {k} variant '{name}': ratio lacks registered feature '{f}' "
                          "(a missing field is not a measured null)")
        if ratio[f] is not None and not _finite(ratio[f]):
            raise Refused(f"row {k} variant '{name}': ratio['{f}'] = {ratio[f]!r} is not finite")
    pk, dc = v["peak_fs"], v["dc_fs"]
    if not _finite(pk) or pk <= 0:
        raise Refused(f"row {k} variant '{name}': peak_fs = {pk!r} is not a positive finite peak")
    if not _finite(dc):
        raise Refused(f"row {k} variant '{name}': dc_fs = {dc!r} is not finite")
    h = v["harm"]
    for key in ("db", "resolved"):
        if not isinstance(h.get(key), list) or len(h[key]) != 3:
            raise Refused(f"row {k} variant '{name}': harm['{key}'] is not a 3-vector")
    for i in range(3):
        if h["resolved"][i] and not _finite(h["db"][i]):
            raise Refused(f"row {k} variant '{name}': resolved harm[{i}] = {h['db'][i]!r} is not finite")
    for i, x in enumerate(h.get("floor_db") or ()):
        if not _finite(x):
            raise Refused(f"row {k} variant '{name}': floor_db[{i}] = {x!r} is not finite")
    q = h.get("interference_free")
    if q is not None and (not isinstance(q, list) or len(q) != 3 or not all(isinstance(x, bool) for x in q)):
        raise Refused(f"row {k} variant '{name}': harm['interference_free'] is not a 3-vector of booleans "
                      "(a forged or malformed attestation is not an attestation)")
    q = h.get("qual")
    if q is not None and (not isinstance(q, list) or len(q) != 3
                          or any(x is not None and not isinstance(x, dict) for x in q)):
        raise Refused(f"row {k} variant '{name}': harm['qual'] is not a 3-vector of evidence-or-null")


def _validate_target(k: str, t) -> None:
    if t is None:
        return
    if not isinstance(t, dict):
        raise Refused(f"row {k}: target_harm is not a mapping")
    for key in ("db", "resolved"):
        if not isinstance(t.get(key), list) or len(t[key]) != 3:
            raise Refused(f"row {k}: target_harm['{key}'] is not a 3-vector")
    for i in range(3):
        if t["resolved"][i] and not _finite(t["db"][i]):
            raise Refused(f"row {k}: resolved target harmonic {i} is not finite")
    q = t.get("interference_free")
    if q is not None and (not isinstance(q, list) or len(q) != 3 or not all(isinstance(x, bool) for x in q)):
        raise Refused(f"row {k}: target_harm['interference_free'] is not a 3-vector of booleans")
    q = t.get("qual")
    if q is not None and (not isinstance(q, list) or len(q) != 3
                          or any(x is not None and not isinstance(x, dict) for x in q)):
        raise Refused(f"row {k}: target_harm['qual'] is not a 3-vector of evidence-or-null")


def _stage(rows: dict, keys, name: str, prereg: dict) -> dict:
    import statistics
    rule, feats, targets = prereg["rules"], prereg["features"], prereg["targets"]
    hred, mimp, viol, nulls = [], [], {}, {"harm": 0, "modulation": 0}
    for k in keys:
        r = rows[k]
        if "shipped" not in r["variants"] or name not in r["variants"]:
            raise Refused(f"row {k} lacks variant '{name}' or 'shipped'")
        b, c = r["variants"]["shipped"], r["variants"][name]
        if "nonfinite-bypass" not in INJECT:
            _validate_target(k, r.get("target_harm"))
            _validate_variant(k, "shipped", b, feats)
            _validate_variant(k, name, c, feats)
        v = _violations(b, c, rule, feats, targets)
        if v:
            viol[k] = v
        if r["split"] == "preservation-only":
            continue
        eb, ec = _harm_pair(b, c, r.get("target_harm"))
        if "target-ignored" in INJECT:
            hred.append(1.0)
        elif eb is None or ec is None or eb <= 0:
            nulls["harm"] += 1
        else:
            hred.append(1 - ec / eb)
        mb, mc = b["ratio"].get("modulation"), c["ratio"].get("modulation")
        if mb is None or mc is None:
            nulls["modulation"] += 1
        else:
            mimp.append(mc < mb)
    return {"n_rows": len(keys), "violations": viol, "null_excluded": nulls,
            "n_harm": len(hred), "harm_error_reduction_median": statistics.median(hred) if hred else None,
            "harm_improved_frac": sum(x > 0 for x in hred) / len(hred) if hred else None,
            "n_modulation": len(mimp), "modulation_improved_frac": sum(mimp) / len(mimp) if mimp else None}


def _meets(s: dict, rule: dict, med: float, frac: float) -> bool:
    return (not s["violations"] and s["n_harm"] >= rule["min_rows"]
            and s["harm_error_reduction_median"] >= med and s["harm_improved_frac"] >= frac
            and s["n_modulation"] >= rule["min_rows"] and s["modulation_improved_frac"] >= frac)


def judge(record: dict, prereg: dict) -> dict:
    """The frozen verdict path. Verdicts: CONFIRMED, NOT CONFIRMED, NO CANDIDATE,
    REFUSED (the apparatus cannot answer). REFUSED is never softened to NOT
    CONFIRMED and never to CONFIRMED."""
    rule = prereg["rules"]
    rows = record.get("rows") or {}
    if not rows:
        raise Refused("record has no rows")
    dev_keys = list(prereg["development"]["keys"])
    pres_keys = list(prereg["preservation_only"]["keys"])
    conf_keys = list(prereg["confirmation"]["keys"])
    if "population-bypass" in INJECT:
        # the defeated guard: populations taken from the submitter's own labels
        dev = [k for k, r in rows.items() if r.get("split") in ("development", "preservation-only")]
        conf = [k for k, r in rows.items() if r.get("split") == "confirmation"]
    else:
        # frozen population: which row is which split is the PREREGISTRATION's
        # decision, not the submitter's. Every registered row must be present
        # with exactly its frozen split, and nothing else may be scored.
        frozen = {k: "development" for k in dev_keys}
        frozen.update({k: "preservation-only" for k in pres_keys})
        frozen.update({k: "confirmation" for k in conf_keys})
        for k, r in rows.items():
            want = frozen.get(k)
            if want is None:
                res = {"verdict": "REFUSED",
                       "why": (f"row {k} is not in the frozen population: "
                               "which rows exist, and their splits, are not the submitter's to choose")}
                return res
            if r.get("split") != want:
                res = {"verdict": "REFUSED",
                       "why": f"row {k}: split {r.get('split')!r} contradicts the frozen assignment {want!r}"}
                return res
        missing = [k for k in frozen if k not in rows]
        if missing:
            res = {"verdict": "REFUSED",
                   "why": (f"frozen population incomplete: {len(missing)} registered row(s) absent "
                           f"(e.g. {sorted(missing)[0]}): a shrunken population cannot be audited")}
            return res
        reg = prereg["confirmation"].get("sha256_16") or {}
        if conf_keys:
            unreg = [k for k in conf_keys if not reg.get(k)]
            if unreg:
                res = {"verdict": "REFUSED",
                       "why": (f"confirmation registration unusable: {unreg[0]} has no registered hash; "
                               "confirmation cannot run")}
                return res
            for k in conf_keys:
                if rows[k].get("sha16") != reg[k]:
                    res = {"verdict": "REFUSED",
                           "why": (f"confirmation row {k}: hash {rows[k].get('sha16')!r} is not the "
                                   f"registered {reg[k]!r}: an unregistered file cannot confirm")}
                    return res
            shas = [reg[k] for k in conf_keys]
            if len(set(shas)) != len(shas):
                res = {"verdict": "REFUSED",
                       "why": ("one recording registered under several confirmation keys: "
                               "not independent confirmation")}
                return res
        dev = dev_keys + pres_keys
        conf = conf_keys
    res = {"mechanism": record.get("mechanism", {"verdict": "INSUFFICIENT", "why": "not supplied"}),
           "selection": {}, "confirmation": None, "chosen": None}
    # contamination guard: it ships with the input that defeats it (a row relabelled
    # 'confirmation' that is a development key, a prior-seen key or a prior-seen file)
    seen_keys = set(prereg["prior_seen"]["keys"]) | set(prereg["development"]["keys"])
    seen_sha = set(prereg["prior_seen"]["sha256_16"].values())
    seen_sha |= {r["sha16"] for r in rows.values() if r["split"] != "confirmation" and r.get("sha16")}
    if "contaminated-confirmation" not in INJECT:
        for k in conf:
            if k in seen_keys or rows[k].get("sha16") in seen_sha or rows[k].get("sha16") is None:
                res["verdict"] = "REFUSED"
                res["why"] = f"confirmation row {k} is prior-seen or lacks a corpus hash: not independent"
                return res
    cands = list(prereg["candidates"])
    if not cands:
        res["verdict"], res["why"] = "NO CANDIDATE", "no candidate registered: nothing to select or confirm"
        return res
    # input qualification at the acceptance boundary: one 0.28 s window cannot
    # exclude a partial within ~1 Hz of k*f0 (the measured blind zone), so a
    # RESOLVED reading that no verified evidence qualifies is a diagnostic and
    # may not decide selection or confirmation -- however attractive the number.
    # An `interference_free` boolean in the record is a submission, not
    # evidence (round-5 review), and is never read here.
    if "qualification-bypass" not in INJECT:
        poisoned = []
        for k in dev_keys + conf_keys:
            r = rows[k]
            t = r.get("target_harm") or {}
            names = [n for n in ("shipped", *cands) if n in r["variants"]]
            for i in range(3):
                if not (t.get("resolved") or (False, False, False))[i]:
                    continue
                infl = [n for n in names if r["variants"][n]["harm"]["resolved"][i]]
                if not infl:
                    continue                       # nothing is scored from harmonic i on this row
                if (not _qualified(t, i) or any(not _qualified(r["variants"][n]["harm"], i) for n in infl)):
                    poisoned.append((k, i))
                    break
        if poisoned:
            (k0, i0) = poisoned[0]
            return {"verdict": "REFUSED",
                    "why": (f"row {k0} harmonic H{i0 + 2} would be scored from a resolved reading that no "
                            "verified input qualification evidence covers: one 0.28 s window cannot "
                            "exclude a partial within ~1 Hz of k*f0 (the measured blind zone), a record's "
                            "interference_free booleans are not evidence, and qualification is derived "
                            "only from qual evidence the judge verifies -- an analytic component list "
                            "bound to the reading's f0 and window, containing a component at its declared "
                            "fundamental, with every other component >= "
                            f"QUAL_SEPARATION_HZ away ({len(poisoned)} row/harmonic pairs affected)")}
    # the issue requires the mechanism to be measured and SUPPORTED before a
    # topology is chosen: missing, unknown, INSUFFICIENT and REFUTED all stop here
    mech = res["mechanism"].get("verdict") if isinstance(res["mechanism"], dict) else None
    if "mechanism-gate-bypass" not in INJECT and mech != "SUPPORTED":
        res["verdict"] = "REFUSED"
        res["why"] = (f"mechanism verdict {mech!r} is not SUPPORTED: no candidate may be selected "
                      "before the mechanism is measured and supported, however large the feature gain")
        return res
    for name in cands:
        s = _stage(rows, dev, name, prereg)
        s["target_measurable"] = s["n_harm"] >= rule["min_rows"]
        s["admissible"] = _meets(s, rule, rule["select_median"], rule["select_frac"])
        res["selection"][name] = s
    if not any(res["selection"][n]["target_measurable"] for n in cands):
        res["verdict"] = "REFUSED"
        res["why"] = "the harmonic target is unresolved/null on too many rows to measure any candidate"
        return res
    adm = [n for n in cands if res["selection"][n]["admissible"]]
    if not adm:
        res["verdict"], res["why"] = "NOT CONFIRMED", "no candidate meets the frozen targets and preservation on development"
        return res
    chosen = max(adm, key=lambda n: res["selection"][n]["harm_error_reduction_median"])
    res["chosen"] = chosen
    if len(conf) < rule["min_rows"]:
        res["verdict"] = "REFUSED"
        res["why"] = (f"{len(conf)} independent confirmation rows (< {rule['min_rows']}): "
                      "independent confirmation REFUSED; the candidate stays unqualified")
        return res
    c = _stage(rows, conf, chosen, prereg)
    if c["n_harm"] < rule["min_rows"]:
        res["verdict"], res["why"], res["confirmation"] = "REFUSED", "confirmation target unmeasurable", c
        return res
    c["confirmed"] = _meets(c, rule, rule["confirm_median"], rule["confirm_frac"])
    res["confirmation"] = c
    res["verdict"] = "CONFIRMED" if c["confirmed"] else "NOT CONFIRMED"
    res["why"] = "frozen confirmation rule " + ("met" if c["confirmed"] else "not met")
    return res


# ---------------------------------------------------------------------------
# 4. controls: synthetic fixtures for the verdict path, properties, defects
# ---------------------------------------------------------------------------
GATE_FEATURES = ("spec", "spec_peak", "centroid", "flatness", "impulse", "attack", "decay",
                 "modulation", "pitch", "pitch_shape")


def synthetic_prereg(n_conf: int = 6) -> dict:
    dev = ["LT25", "LT75", "MT25", "MT75", "HT25", "HT75"]
    conf = [f"EXT{i:02d}" for i in range(n_conf)]
    return {
        "issue": 593, "frozen": "synthetic", "corpus": {},
        "prior_seen": {"keys": [f"{s}{c}" for s in ("LT", "MT", "HT", "LC", "MC", "HC")
                                for c in ("00", "25", "50", "75", "10")],
                       "sha256_16": {f"x{i}": f"seen{i:012d}" for i in range(30)}},
        "development": {"keys": dev}, "preservation_only": {"keys": ["LC25", "MC25", "HC25"]},
        "confirmation": {"status": "synthetic", "keys": conf,
                         "sha256_16": {k: f"new{k}" for k in conf}},
        "features": list(GATE_FEATURES), "targets": ["modulation"],
        "candidates": {"Q": "quadratic output term (synthetic control)"},
        "rules": {"preserve_rel": 1.10, "preserve_abs": 0.10, "peak_db": 1.0, "dc_abs_fs": 0.002,
                  "min_rows": 4, "select_median": 0.5, "select_frac": 0.75,
                  "confirm_median": 0.5, "confirm_frac": 0.75}}


def _variant(mod=14.0, h=-85.0, dec=2.0, peak=0.5, dc=0.0):
    ratio = {f: 2.0 for f in GATE_FEATURES}
    ratio["modulation"], ratio["decay"] = mod, dec
    return {"ratio": ratio, "peak_fs": peak, "dc_fs": dc,
            "harm": {"f0": 110.0, "db": [h, h, h], "resolved": [True] * 3,
                     "interference_free": [True] * 3,   # an inert submission: the judge never reads it
                     "qual": _spec_qual(110.0, (h, h, h))}}


def synthetic_record(*, prereg=None, mechanism="SUPPORTED", decay_bad=False, peak_bad=False, no_distortion=False,
                     contaminated=False, null_target=False, n_conf=6, ht_null_mod=True) -> dict:
    """A record the clean judge must CONFIRM, with one attractive-but-wrong
    variation on request. `decay_bad`/`peak_bad` keep the target gain and break
    a preserved quantity; `contaminated` relabels development/prior-seen rows
    as confirmation; `no_distortion` improves `modulation` with no harmonic change.
    The population comes from `prereg` (default: the matching synthetic one), so
    a record can never carry a population its judge has not frozen."""
    if prereg is None:
        prereg = synthetic_prereg(n_conf=n_conf)
    dev = list(prereg["development"]["keys"])
    pres = list(prereg["preservation_only"]["keys"])
    conf = list(prereg["confirmation"]["keys"])
    reg = prereg["confirmation"].get("sha256_16") or {}
    tgt = {"f0": 110.0, "db": [-35.0, -38.0, -41.0], "resolved": [True] * 3,
           "interference_free": [True] * 3, "qual": _spec_qual(110.0, (-35.0, -38.0, -41.0))}
    rows = {}
    for split, ks in (("development", dev), ("preservation-only", pres), ("confirmation", conf)):
        for k in ks:
            cand = _variant(mod=7.0, h=-37.0 if not no_distortion else -85.0)
            if split == "preservation-only":
                cand = _variant(mod=14.0, h=-85.0)
            if decay_bad and split != "confirmation":
                cand["ratio"]["decay"] = 9.0
            if peak_bad and split != "confirmation":
                cand["peak_fs"] = 0.5 * 10 ** (3.0 / 20)
            ship = _variant()
            if ht_null_mod and k.startswith("HT"):
                ship["ratio"]["modulation"] = cand["ratio"]["modulation"] = None
            rows[k] = {"split": split, "sha16": reg.get(k) if split == "confirmation" else None,
                       "target_harm": None if null_target else tgt,
                       "variants": {"shipped": ship, "Q": cand}}
    if contaminated:
        for i, k in enumerate(conf):
            rows[k]["sha16"] = f"seen{i:012d}"            # a prior-seen file under a new label
        if dev:
            src = dev[0]
            rows[src + "c"] = dict(rows[src], split="confirmation", sha16="seen000000000001")
    return {"rows": rows, "mechanism": {"verdict": mechanism}}


def prop_K1_known_answers() -> bool:
    return harness_verdict(estimate, ka_grid()[::7], nearby=False)["pass"]


def prop_K2_pure_sinusoid_reads_unresolved() -> bool:
    for tau, g in ((0.06, 0.0), (0.06, 60.0), (0.15, 0.0)):
        y = synth_mixture(110.0, tau, (), glide_cents=g, glide_tau=0.1, noise_db=-50.0)
        if any(estimate(y, 48000)["resolved"]):
            return False
    return True


def prop_K3_applied_quadratic_reads_at_spec() -> bool:
    """The candidate path (apply_quadratic) read by the acceptance estimator
    equals the independently synthesised polynomial-of-carrier mixture."""
    base = synth_mixture(110.0, 0.15, ())
    got = estimate(apply_quadratic(base, -37.0), 48000)
    want = estimate(synth_mixture(110.0, 0.15, (-37.0,), h_tau_ratio=(0.5,)), 48000)
    return bool(got["resolved"][0] and want["resolved"][0]
                and abs(got["db"][0] - want["db"][0]) <= TOL_DB)


def _verdict(**kw):
    return judge(synthetic_record(**kw), synthetic_prereg())


def prop_J0_good_candidate_confirms() -> bool:
    return _verdict()["verdict"] == "CONFIRMED"


def prop_J1_decay_violation_rejected() -> bool:
    v = _verdict(decay_bad=True)
    return v["verdict"] != "CONFIRMED" and not v["selection"]["Q"]["admissible"]


def prop_J2_peak_violation_rejected() -> bool:
    v = _verdict(peak_bad=True)
    return v["verdict"] != "CONFIRMED" and not v["selection"]["Q"]["admissible"]


def prop_J3_contaminated_confirmation_refused() -> bool:
    """The contamination guard's own defeating input: a confirmation
    registration that names a prior-seen file (a cheating amendment), with the
    record matching its registration exactly. (A confirmation row merely
    LABELLED with prior-seen content is already caught by the frozen
    population and hash-exactness checks -- see prop_J6.)"""
    p = synthetic_prereg()
    k0 = p["confirmation"]["keys"][0]
    p["confirmation"]["sha256_16"][k0] = sorted(p["prior_seen"]["sha256_16"].values())[0]
    try:
        return judge(synthetic_record(prereg=p), p)["verdict"] == "REFUSED"
    except Refused:
        return True


def prop_J4_no_distortion_candidate_not_confirmed() -> bool:
    return _verdict(no_distortion=True)["verdict"] != "CONFIRMED"


def prop_J5_null_target_refused_not_zero_error() -> bool:
    return _verdict(null_target=True)["verdict"] == "REFUSED"


def prop_J6_frozen_population_enforced() -> bool:
    """The defeating inputs for the frozen population: an omitted preservation
    row, an omitted development row, a row the registration never named, an
    unregistered file on a registered key, a split the submitter may not
    choose, and one recording registered under two keys."""
    def refused(rec, p) -> bool:
        try:
            return judge(rec, p)["verdict"] == "REFUSED"
        except Refused:
            return True                                     # a refusal is a rejection too
    p = synthetic_prereg()
    rec = synthetic_record(prereg=p)
    del rec["rows"]["LC25"]                                 # preservation-only row omitted
    if not refused(rec, p):
        return False
    rec = synthetic_record(prereg=p)
    del rec["rows"]["MT75"]                                 # development row omitted
    if not refused(rec, p):
        return False
    rec = synthetic_record(prereg=p)
    rec["rows"]["EXT99"] = dict(rec["rows"]["EXT00"])       # a row the registration never named
    if not refused(rec, p):
        return False
    rec = synthetic_record(prereg=p)
    rec["rows"]["EXT00"]["sha16"] = "unregistered00"        # registered key, unregistered file
    if not refused(rec, p):
        return False
    rec = synthetic_record(prereg=p)
    rec["rows"]["EXT00"]["split"] = "development"           # a split the submitter may not choose
    if not refused(rec, p):
        return False
    p2 = synthetic_prereg()
    k0, k1 = p2["confirmation"]["keys"][:2]
    p2["confirmation"]["sha256_16"][k1] = p2["confirmation"]["sha256_16"][k0]
    rec = synthetic_record(prereg=p2)                       # matches the (bad) registration
    return refused(rec, p2)                                 # one recording, two keys


def prop_J7_nonfinite_or_missing_measurement_refused() -> bool:
    """NaN/Inf would defeat every ordered comparison (NaN > x is false) and a
    deleted field is not a measured null: each must be refused. An explicit
    null on both sides of a preserved feature is a violation, not a skip."""
    nan, inf = float("nan"), float("inf")

    def mangled(mut):
        rec = synthetic_record()
        row = rec["rows"]["MT25"]
        mut(row["variants"]["shipped"], row["variants"]["Q"], row)
        return rec

    def must_refuse(rec) -> bool:
        try:
            return judge(rec, synthetic_prereg())["verdict"] == "REFUSED"
        except Refused:
            return True

    for mut in (
        lambda s, c, r: c["ratio"].__setitem__("attack", nan),   # candidate side
        lambda s, c, r: s["ratio"].__setitem__("decay", nan),    # shipped side
        lambda s, c, r: s.__setitem__("peak_fs", inf),
        lambda s, c, r: c.__setitem__("peak_fs", nan),
        lambda s, c, r: c.__setitem__("peak_fs", 0.0),           # not a positive peak
        lambda s, c, r: s.__setitem__("dc_fs", nan),
        lambda s, c, r: c.__setitem__("dc_fs", -inf),
        lambda s, c, r: s["harm"]["db"].__setitem__(0, nan),
        lambda s, c, r: c["harm"].__setitem__("interference_free", [True, "yes", True]),
        lambda s, c, r: s["harm"].__setitem__("interference_free", [True, True]),   # not a 3-vector
        lambda s, c, r: (s["ratio"].pop("pitch"), c["ratio"].pop("pitch")),  # deleted, not null
        lambda s, c, r: r["target_harm"]["db"].__setitem__(1, nan),
    ):
        if not must_refuse(mangled(mut)):
            return False
    rec = mangled(lambda s, c, r: (s["ratio"].__setitem__("attack", None),
                                   c["ratio"].__setitem__("attack", None)))
    v = judge(rec, synthetic_prereg())
    return v["verdict"] == "NOT CONFIRMED" and v["chosen"] is None


def prop_J8_unsupported_mechanism_cannot_select() -> bool:
    """An attractive feature gain with the mechanism INSUFFICIENT, REFUTED,
    unknown or absent must not be confirmed."""
    for m in ("INSUFFICIENT", "REFUTED", "bogus", None):
        if _verdict(mechanism=m)["verdict"] == "CONFIRMED":
            return False
    r = synthetic_record()
    del r["mechanism"]
    return judge(r, synthetic_prereg())["verdict"] != "CONFIRMED"


def prop_J9_unresolved_shipped_floor_earns_no_credit() -> bool:
    """Shipped harmonic unresolved but 5.9 dB above its floor (consistent with
    the clearance rule): the true improvement is 1-2/3.1 = 0.35 < 0.5, so the
    floor must not be substituted for it."""
    p = synthetic_prereg()
    r = synthetic_record(prereg=p)
    for k, row in r["rows"].items():
        if row["split"] == "preservation-only":
            continue
        row["target_harm"] = {"f0": 110.0, "db": [-35.0] * 3, "resolved": [True] * 3,
                              "interference_free": [True] * 3, "qual": _spec_qual(110.0, (-35.0,) * 3)}
        row["variants"]["shipped"]["harm"] = {"f0": 110.0, "db": [-38.1] * 3, "floor_db": [-44.0] * 3,
                                              "resolved": [False] * 3}
        row["variants"]["Q"]["harm"] = {"f0": 110.0, "db": [-37.0] * 3, "floor_db": [-60.0] * 3,
                                        "resolved": [True] * 3, "interference_free": [True] * 3,
                                        "qual": _spec_qual(110.0, (-37.0,) * 3)}
    return judge(r, p)["verdict"] != "CONFIRMED"


def prop_J10_blind_zone_reading_cannot_confirm() -> bool:
    """The reviewer's exact defeating input (#649 round 4): a -30 dB partial at
    +0.25 Hz from H2 (72 Hz f0, tau 0.06 s, phase 1.0) reads resolved and
    unambiguous -- the measured blind zone -- and that poisoned level decided
    selection (CONFIRMED at 0.989 where the true -40 dB level gives NOT
    CONFIRMED at 0.455). A resolved reading that no verified qualification
    evidence covers is a diagnostic: the judge must REFUSE the record even with
    every `interference_free` boolean forced True (round 5: a submitted boolean
    is not evidence), and the mechanism path must not count the take."""
    sr, tau, f0 = 48000, 0.06, 72.0
    y = synth_mixture(f0, tau, (-40.0, -40.0, -40.0))
    t = np.arange(len(y)) / sr
    phi = 2 * math.pi * np.cumsum(np.full(len(y), f0)) / sr
    y = y + 10 ** (-30 / 20) * np.exp(-t / tau) * np.sin(2 * phi - 2 * math.pi * 0.25 * t + 1.0)
    h = estimate(y, sr)
    if not (h["resolved"][0] and not h["ambiguous"][0]):
        return False            # precondition: this input IS in the disclosed blind zone
    if h.get("interference_free", [True] * 3)[0]:
        return False            # the estimator must not self-attest its blind zone
    p = synthetic_prereg()
    r = synthetic_record(prereg=p)
    for row in r["rows"].values():
        if row["split"] == "preservation-only":
            continue
        row["target_harm"] = {"f0": f0, "db": [-28.0] * 3, "resolved": [True, False, False],
                              "interference_free": [True] * 3}
        row["variants"]["shipped"]["harm"] = {"f0": f0, "db": [-50.0] * 3, "resolved": [True] * 3,
                                              "interference_free": [True] * 3}
        row["variants"]["Q"]["harm"] = _levels_json(h)      # the poisoned measurement, as a record carries it
        for hd in (row["target_harm"], row["variants"]["shipped"]["harm"],
                   row["variants"]["Q"]["harm"]):
            hd["interference_free"] = [True] * 3            # the round-5 attack: force every boolean True
    if judge(r, p)["verdict"] != "REFUSED":
        return False
    if mechanism_verdict([], True, n_unqualified=1)["verdict"] != "INSUFFICIENT":
        return False            # an unqualified resolved H2 is not mechanism evidence either
    for row in r["rows"].values():
        if row["split"] != "preservation-only":
            row["target_harm"]["qual"] = _spec_qual(f0, (-28.0, -40.0, -40.0))
            row["variants"]["shipped"]["harm"]["qual"] = _spec_qual(f0, (-50.0, -40.0, -40.0))
            row["variants"]["Q"]["harm"] = {"f0": f0, "db": [-40.0] * 3, "resolved": [True] * 3,
                                            "interference_free": [True] * 3,
                                            "qual": _spec_qual(f0, (-40.0, -40.0, -40.0))}
    v = judge(r, p)
    return v["verdict"] == "NOT CONFIRMED"      # the honest verdict on the true level: the refusal was the gate's


def prop_J11_submitted_boolean_never_qualifies() -> bool:
    """The round-5 defeating input, carried as a permanent control: the poisoned
    J10 record with EVERY `interference_free` boolean forced True -- a
    well-formed, schema-clean submission, no audio changed, no evidence added --
    must stay REFUSED. Qualification is derived by the judge from evidence it
    verifies; a submitted True creates nothing."""
    sr, tau, f0 = 48000, 0.06, 72.0
    y = synth_mixture(f0, tau, (-40.0, -40.0, -40.0))
    t = np.arange(len(y)) / sr
    phi = 2 * math.pi * np.cumsum(np.full(len(y), f0)) / sr
    y = y + 10 ** (-30 / 20) * np.exp(-t / tau) * np.sin(2 * phi - 2 * math.pi * 0.25 * t + 1.0)
    h = estimate(y, sr)
    if not (h["resolved"][0] and not h["ambiguous"][0]):
        return False            # precondition: the measurement IS in the blind zone
    p = synthetic_prereg()
    r = synthetic_record(prereg=p)
    for row in r["rows"].values():
        if row["split"] == "preservation-only":
            continue
        row["target_harm"] = {"f0": f0, "db": [-28.0] * 3, "resolved": [True, False, False],
                              "interference_free": [True] * 3}
        row["variants"]["shipped"]["harm"] = {"f0": f0, "db": [-50.0] * 3, "resolved": [True] * 3,
                                              "interference_free": [True] * 3}
        row["variants"]["Q"]["harm"] = _levels_json(h)      # the poisoned measurement
        for hd in (row["target_harm"], row["variants"]["shipped"]["harm"],
                   row["variants"]["Q"]["harm"]):
            hd["interference_free"] = [True] * 3            # the whole attack: every boolean True
    return judge(r, p)["verdict"] == "REFUSED"


def prop_J12_shifted_fundamental_never_qualifies() -> bool:
    """Round-6 review: an analytic-spec declaring a fundamental NO component of
    its own list sits at is inconsistent with itself -- and shifting the
    declaration relocates a nearby partial exactly onto k*ef0 (the 220.25 Hz
    partial declared as 2 x 110.125 qualified H2 and the judge CONFIRMED). The
    judge must refuse the record, and the verifier must reject the same shift
    aimed at 3*ef0 and 4*ef0."""
    sr = 48000
    x = np.arange(sr // 2) / sr
    y = np.exp(-x / .15) * (np.sin(2 * np.pi * 110.0 * x)
                            + 10 ** (-35 / 20) * np.sin(2 * np.pi * 220.25 * x))
    h = harmonic_levels(y, sr)
    if not h["resolved"][0]:
        return False            # precondition: the reading IS resolved (the blind zone)
    specs = []
    for k in (2, 3, 4):
        comp = 110.0 * k + 0.25
        specs.append({"kind": "analytic-spec", "f0": comp / k, "win_s": QUAL_WIN_S,
                      "components": [{"f_hz": 110.0, "db": 0.0},
                                     {"f_hz": comp, "db": -35.0}]})
    if any(abs(s["f0"] - h["f0"]) > LOC_TOL * h["f0"] for s in specs):
        return False            # precondition: each shifted declaration BINDS (within 3 %)
    if any(_qualified({**h, "qual": [specs[i] if j == i else None for j in range(3)]}, i)
           for i in range(3)):
        return False            # a spec nothing sits the fundamental at is not evidence
    hq = _levels_json(h)
    hq["qual"] = [specs[0], None, None]      # the reviewer's exact k=2 input
    p = synthetic_prereg()
    r = synthetic_record(prereg=p)
    for row in r["rows"].values():
        row["variants"]["Q"]["harm"] = hq
        for z in (row["target_harm"], row["variants"]["shipped"]["harm"]):
            z["resolved"] = [True, False, False]
    return judge(r, p)["verdict"] == "REFUSED"


def prop_J13_competing_fundamental_never_qualifies() -> bool:
    """Round-7 review: a REAL but negligible component at the declared
    fundamental satisfies the round-6 existence check while H1 is measured
    from a competing carrier -- an -80 dB component at 110.125 Hz beside a
    0 dB carrier at 110 Hz let a spec declare f0 = 110.125, pass the
    nothing-at-the-declaration check, relocate the 220.25 Hz partial exactly
    onto 2*ef0, qualify H2 and CONFIRM the record (executed on the reviewed
    head), although every component of the spec IS present in the audio. The
    declared fundamental must be the strongest component of its own list --
    H1 is measured from the dominant peak -- with no competing fundamental
    inside QUAL_SEPARATION_HZ; the same attack aimed at 3*ef0 and 4*ef0 must
    fail too."""
    sr = 48000
    x = np.arange(sr // 2) / sr
    y = np.exp(-x / .15) * (np.sin(2 * np.pi * 110.0 * x)
                            + 10 ** (-80 / 20) * np.sin(2 * np.pi * 110.125 * x)
                            + 10 ** (-35 / 20) * np.sin(2 * np.pi * 220.25 * x))
    h = harmonic_levels(y, sr)
    if not h["resolved"][0]:
        return False            # precondition: the reading IS resolved (the blind zone)
    base = [{"f_hz": 110.0, "db": 0.0}, {"f_hz": 110.125, "db": -80.0}]
    specs = [{"kind": "analytic-spec", "f0": 110.125, "win_s": QUAL_WIN_S,
              "components": base + [{"f_hz": 110.125 * k, "db": -35.0}]}
             for k in (2, 3, 4)]
    if abs(specs[0]["f0"] - h["f0"]) > LOC_TOL * h["f0"]:
        return False            # precondition: the shifted declaration BINDS (within 3 %)
    if any(_qualified({**h, "qual": [specs[i] if j == i else None for j in range(3)]}, i)
           for i in range(3)):
        return False            # a spec whose fundamental is not its carrier is not evidence
    hq = _levels_json(h)
    hq["qual"] = [specs[0], None, None]      # the reviewer's exact k=2 input
    p = synthetic_prereg()
    r = synthetic_record(prereg=p)
    for row in r["rows"].values():
        row["variants"]["Q"]["harm"] = hq
        for z in (row["target_harm"], row["variants"]["shipped"]["harm"]):
            z["resolved"] = [True, False, False]
    return judge(r, p)["verdict"] == "REFUSED"


def prop_K4_nearby_partial_is_not_an_accurate_harmonic() -> bool:
    """The reviewer's defeating inputs (#649): -30 dB partials at 1.98 / 2.02 f0 beside a
    -40 dB H2, plus the registered sweep: none may be accepted beyond TOL_DB."""
    for sep in (-2.2, 2.2):                          # 1.98 / 2.02 x 110 Hz
        c = dict(f0=110.0, tau=0.15, k=2, sep_hz=sep, partial_db=-30.0, glide_cents=0.0, phase=0.0)
        if nearby_partial_outcome(c) == "WRONG":
            return False
    return all(nearby_partial_outcome(c) != "WRONG"
               for cls in ("required", "comparable") for c in nearby_partial_cases(cls)[::9])


def prop_M2_non_detection_is_not_refutation() -> bool:
    """Harmonics at -130 dB cannot clear the floor: nothing is decidable, and that must read
    INSUFFICIENT through the same path the production code uses, never REFUTED."""
    h = harmonic_levels(synth_mixture(110.0, 0.15, (-130.0, -130.0, -130.0)), 48000)
    v = mechanism_verdict([], bool(h["resolved"][0]))
    return v["verdict"] == "INSUFFICIENT"


def prop_M1_mechanism_classes() -> bool:
    sr = 48000
    poly = synth_mixture(110.0, 0.1, (-35.0, -40.0, -45.0), h_tau_ratio=(0.5, 1 / 3, 0.25))
    const = synth_mixture(110.0, 0.1, (-35.0, -40.0, -45.0))
    return (harmonic_trajectory(poly, sr)["class"] == "polynomial-of-carrier"
            and harmonic_trajectory(const, sr)["class"] == "constant-ratio")


# keyed by each function's name with `prop_` stripped. Unique by construction:
# a literal tuple of distinct `def`s, every name starting `prop_`, so the
# five-character strip is the whole prefix and injective on them -- the
# `_meas.ab` / `_measXab` shape #2237 fixed in discrimination_run cannot arise
# while that holds, and tools/test_dict_key_residue.py pins it (#2332).
PROPERTIES = {f.__name__[5:]: f for f in (
    prop_K1_known_answers, prop_K2_pure_sinusoid_reads_unresolved,
    prop_K3_applied_quadratic_reads_at_spec, prop_K4_nearby_partial_is_not_an_accurate_harmonic,
    prop_J0_good_candidate_confirms,
    prop_J1_decay_violation_rejected, prop_J2_peak_violation_rejected,
    prop_J3_contaminated_confirmation_refused, prop_J4_no_distortion_candidate_not_confirmed,
    prop_J5_null_target_refused_not_zero_error, prop_J6_frozen_population_enforced,
    prop_J7_nonfinite_or_missing_measurement_refused,
    prop_J8_unsupported_mechanism_cannot_select, prop_J9_unresolved_shipped_floor_earns_no_credit,
    prop_J10_blind_zone_reading_cannot_confirm,
    prop_J11_submitted_boolean_never_qualifies,
    prop_J12_shifted_fundamental_never_qualifies,
    prop_J13_competing_fundamental_never_qualifies,
    prop_M1_mechanism_classes, prop_M2_non_detection_is_not_refutation)}

#: defect -> the property whose assertion it is meant to defeat
INTENDED = {"stub-estimator": ("K1_known_answers",),
            "missing-distortion": ("K3_applied_quadratic_reads_at_spec",),
            "leakage-as-h2": ("K2_pure_sinusoid_reads_unresolved",),
            "preservation-bypass": ("J1_decay_violation_rejected", "J2_peak_violation_rejected"),
            "contaminated-confirmation": ("J3_contaminated_confirmation_refused",),
            "target-ignored": ("J4_no_distortion_candidate_not_confirmed",),
            "mechanism-bypass": ("M1_mechanism_classes",),
            "ambiguity-bypass": ("K4_nearby_partial_is_not_an_accurate_harmonic",),
            "nondetection-refutes": ("M2_non_detection_is_not_refutation",),
            "mechanism-gate-bypass": ("J8_unsupported_mechanism_cannot_select",),
            "floor-as-bound": ("J9_unresolved_shipped_floor_earns_no_credit",),
            "qualification-bypass": ("J10_blind_zone_reading_cannot_confirm",
                                     "J11_submitted_boolean_never_qualifies"),
            "shifted-fundamental": ("J12_shifted_fundamental_never_qualifies",),
            "competing-fundamental": ("J13_competing_fundamental_never_qualifies",),
            "population-bypass": ("J6_frozen_population_enforced",),
            "nonfinite-bypass": ("J7_nonfinite_or_missing_measurement_refused",)}


def _outcome(fn) -> str:
    try:
        return "PASS" if fn() else "FAIL"
    except AssertionError:
        return "FAIL"
    except Exception as e:                                   # missing apparatus / execution error
        return f"NO VERDICT ({type(e).__name__}: {e})"


def controls_matrix() -> dict:
    """properties x defects. MOVED = clean PASS -> defect FAIL (the property
    notices); BLIND = still PASS; NO VERDICT = the control itself errored (never
    counted as a caught mutant). If any clean property is not PASS the matrix is
    REFUSED: a control run against a red baseline proves nothing."""
    INJECT.clear()
    clean = {n: _outcome(f) for n, f in PROPERTIES.items()}
    out = {"clean": clean, "cells": {}, "intended": {k: list(v) for k, v in INTENDED.items()}}
    if any(v != "PASS" for v in clean.values()):
        out["status"] = "REFUSED"
        return out
    for d in DEFECTS:
        INJECT.clear()
        INJECT.add(d)
        try:
            row = {}
            for n, f in PROPERTIES.items():
                o = _outcome(f)
                row[n] = "MOVED" if o == "FAIL" else "BLIND" if o == "PASS" else "NO VERDICT"
            out["cells"][d] = row
        finally:
            INJECT.clear()
    bad = [(d, n) for d, ns in INTENDED.items() for n in ns if out["cells"][d][n] != "MOVED"]
    out["intended_not_moved"] = bad
    out["status"] = "OK" if not bad else "FAIL"
    return out


# ---------------------------------------------------------------------------
# 5. measuring commands (need the Fischer corpus and the model: build box)
# ---------------------------------------------------------------------------
TOMS = ("LT", "MT", "HT")
CODES = ("00", "25", "50", "75", "10")
DIRTY_SCOPE = ("model", "tools", "docs/scorecard/tom-distortion-593/prereg.json")


def _git(*a) -> str:
    import subprocess
    p = subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True)
    if p.returncode != 0:
        raise Refused(f"git {' '.join(a)} failed ({p.returncode}): {p.stderr.strip()}")
    return p.stdout.strip()


def provenance(refs) -> dict:
    """Read at the START of a measuring command; REFUSES on a dirty model/, tools/
    or prereg so the record names a commit that reproduces it."""
    dirty = _git("status", "--porcelain", "--", *DIRTY_SCOPE)
    if dirty:
        raise Refused("uncommitted changes in " + ", ".join(DIRTY_SCOPE) + ":\n" + dirty)
    return {"commit": _git("rev-parse", "HEAD"), "origin_main": _git("rev-parse", "origin/main"),
            "dirty": False, "refs": None if refs is None else str(refs)}


def _gate():
    sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "model"), str(ROOT / "tools" / "probes")]
    import perceptual_gate as pg
    import tom_conga_gate as tc
    return pg, tc


def _levels_json(r: dict) -> dict:
    return {k: r[k] for k in ("f0", "tau", "glide_cents", "db", "resolved", "floor_db", "slip_hz",
                              "ambiguous", "interference_free", "qual")}


def _try(fn, *a):
    try:
        return fn(*a)
    except Refused as e:
        return {"REFUSED": str(e)}


def baseline(refs: pathlib.Path, prereg: dict) -> dict:
    """The CURRENT production kit at TUNING 5.0 (host writes + output path =
    tom_conga_gate.render at ratio 1.0, which must equal run_case.render_drum_solo
    bit-exactly or this REFUSES), the 808 target, every gate feature, the raw
    peak, corpus hashes. Effect (the harmonic levels) and mechanism are separate
    records (`mechanism`)."""
    pg, tc = _gate()
    import run_case as rc
    hashes = prereg["corpus"]["sha256_16"]
    out = {}
    for s in tc.FAMILY:
        ours, sr = tc.render(s)
        if not np.array_equal(ours, rc.render_drum_solo(s)[0]):
            raise Refused(f"{s}: render at ratio 1.0 is not render_drum_solo: not the shipped engine")
        rel = pg.target_rel(s)
        x, xsr = tc.load_checked(refs, rel, hashes)
        T = pg.Target(x, xsr, s, rel)
        bar = pg.bar_for(s, refs, T)["bar"]
        sc = tc.score(T, bar, ours, sr, f"baseline {s}")
        yo, yt = pg.condition(ours, sr), T.y
        out[s] = {"take": rel, "sha16": tc.sha16(refs / rel), "render_equals_render_drum_solo": True,
                  "raw_peak_fs": float(np.max(np.abs(ours))), "dc_fs": float(np.mean(ours)),
                  "gate_verdict": sc["verdict"], "worst": [sc["worst"], sc["worst_feature"]],
                  "ratio": sc["ratio"],
                  "harm_ours": _try(lambda: _levels_json(harmonic_levels(yo, pg.SR, pg._LEAD))),
                  "harm_808": _try(lambda: _levels_json(harmonic_levels(yt, pg.SR, pg._LEAD)))}
    return out


def mechanism(refs: pathlib.Path, prereg: dict) -> dict:
    """Effect and mechanism on the 808 toms (all 15 takes; prior-seen, so this
    is characterisation, not confirmation). Refuses takes outside the validated
    domain individually and counts them."""
    pg, tc = _gate()
    hashes = prereg["corpus"]["sha256_16"]
    takes, trajs, real = {}, [], []
    n_unq = 0
    for s in TOMS:
        for c in CODES:
            rel = tc.take_rel(s, c)
            x, sr = tc.load_checked(refs, rel, hashes)
            y = pg.condition(x, sr)
            h = _try(lambda: harmonic_levels(y, pg.SR, pg._LEAD))
            t = _try(lambda: harmonic_trajectory(y, pg.SR, pg._LEAD))
            takes[f"{s}{c}"] = {"sha16": tc.sha16(refs / rel),
                                "levels": h if "REFUSED" in h else _levels_json(h),
                                "trajectory_class": t.get("class", "REFUSED"),
                                "trajectory": t if "REFUSED" in t else
                                {k: v for k, v in t.items() if k not in ("early", "late")}}
            if "REFUSED" not in h:
                if _qualified(h, 0):
                    real.append(bool(h["resolved"][0]))    # only a qualified take decides the effect
                elif h["resolved"][0]:
                    n_unq += 1                             # a resolved-but-blind reading is a diagnostic
            if "REFUSED" not in t:
                e, l = t.get("early") or {}, t.get("late") or {}
                if _qualified(e, 0) and _qualified(l, 0):
                    trajs.append(t)                        # only qualified windows decide the class
    eff = None if not real else (sum(real) >= 0.75 * len(real))
    return {"takes": takes, "n_refused": sum("REFUSED" in v["levels"] for v in takes.values()),
            "n_unqualified_resolved": n_unq,
            "mechanism": mechanism_verdict(trajs, eff, n_unqualified=n_unq)}


def load_record(path: pathlib.Path, what: str) -> dict:
    """A record the OPERATOR names on the command line (`judge <record>`). One that
    cannot be READ is a refusal naming the path, never a traceback (#1774): the bare
    `json.loads(path.read_text())` turned a missing file, a truncated JSON or bytes
    that are not UTF-8 into exit 1 by traceback, which reads as this tool's "completed
    and negative" (module docstring) where its declared refusal is exit 2 and nothing
    was judged. The parse half is `manifest.load_json_refused` re-typed as THIS
    module's `Refused`, the class `main()` catches: `manifest.Refused` is another
    class and would escape it as a traceback (the shape `refprofile._load_json_refused`
    gives it, #882). The other half is `OSError`: a missing file, a directory, an
    unreadable one. Only those two are caught -- an implementation error is still a
    traceback, never a refusal."""
    try:
        return mf.load_json_refused(path, what)
    except mf.Refused as e:
        raise Refused(str(e)) from e
    except OSError as e:
        raise Refused(f"{what} at {path} cannot be read ({e.strerror or e}) -- nothing was judged; "
                      f"produce it with the command that writes it, or restore a tracked copy with "
                      f"`git checkout -- {path}`") from e


def main(argv=None) -> int:
    import argparse
    import json
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for n in ("knownanswer", "controls"):
        sub.add_parser(n).add_argument("--out", type=pathlib.Path, required=True)
    for n in ("baseline", "mechanism"):
        p = sub.add_parser(n)
        p.add_argument("--refs", type=pathlib.Path, required=True)
        p.add_argument("--out", type=pathlib.Path, required=True)
    j = sub.add_parser("judge")
    j.add_argument("record", type=pathlib.Path)
    j.add_argument("--out", type=pathlib.Path, required=True)
    a = ap.parse_args(argv)
    try:
        if a.cmd == "knownanswer":
            res = harness_verdict(estimate)
            res["frozen"] = frozen_constants()
        elif a.cmd == "controls":
            res = controls_matrix()
        elif a.cmd == "judge":
            res = judge(load_record(a.record, "the judge record"), load_prereg())
        else:
            pr = load_prereg()
            if not a.refs.is_dir():
                raise Refused(f"corpus directory missing: {a.refs}")
            prov = provenance(a.refs)
            res = baseline(a.refs, pr) if a.cmd == "baseline" else mechanism(a.refs, pr)
            res = {"provenance": prov, "result": res}
    except Refused as e:
        print("REFUSED:", e)
        return 2
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(res, indent=1, default=str) + "\n")
    print(json.dumps({k: v for k, v in res.items() if k in ("pass", "status", "verdict")}))
    # exit codes (module docstring): 0 good verdict, 1 completed and negative,
    # 2 REFUSED. A completed result is never reported as success.
    if a.cmd == "knownanswer":
        return 0 if res.get("pass") is True else 1
    if a.cmd == "controls":
        st = res.get("status")
        return 0 if st == "OK" else 2 if st == "REFUSED" else 1
    if a.cmd == "judge":
        v = res.get("verdict")
        if v == "REFUSED":
            return 2
        return 0 if v in ("CONFIRMED", "NO CANDIDATE") else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
