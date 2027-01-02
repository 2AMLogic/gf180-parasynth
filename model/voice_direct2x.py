"""The direct 2x voice: oscillators, mixer and ladder all at 96 kHz (issue #1048).

A CANDIDATE, not the contract and not what any image plays. It exists to answer
one question: can a 2x voice fit a quarter slot by not storing what it throws away?

The 2x voice of `VoiceFx(oversample_2x=True, rate_converted_ladder=True, ...)`
makes each saw at 96 kHz, decimates it to 48 kHz (31 words of history for each
oscillator), mixes at 48 kHz, and interpolates the mix back to 96 kHz (19 more
words) for a ladder that runs at 96 kHz. Here the mixer simply runs twice:

    oscillators at 2x -> mixer at 2x -> ladder at 2x -> one decimator -> VCA

so the only rate converter left is the one after the filter, unchanged. What
this changes in the sound, beyond rounding:

  * EVERY waveform runs at 2x, not the saw alone.
  * Nothing between oscillator and ladder rolls off or rings, so no headroom is
    taken: the saw is at full level where the other 2x voice plays it at 0.85.
  * Harmonics between 24 and 48 kHz reach the ladder. That is what an analogue
    oscillator does; the output decimator removes what is left of them.
  * The phase advances by exactly `inc` a frame (sub-step 1 is at
    phase + inc // 2), so there is no separate 2x phase accumulator and no pitch
    quantisation from halving.
  * The voice's filter delay is 10 frames instead of 20.

The noise source stays at 48 kHz and is held over both sub-steps.

Integer throughout, and the specification of rtl-sketch/voice_dp_direct.v, which
tools/verify_voice_shared.py compares with it sample for sample, tap for tap.
The `osc` and `mixed` taps are sub-step 1's.
"""
from __future__ import annotations

import numpy as np

import voice_fx as vf
from filter_rate_chain import CausalRateConverter


def wave_2x(shape: str, ph: np.ndarray, step: np.ndarray, e: np.ndarray, r: np.ndarray,
            blep: bool = True) -> np.ndarray:
    """OscFx.render's waveform arithmetic (contract 6.4 to 6.6, DR 0017) at
    given phases and sub-steps. `e` and `r` describe the FULL increment; the
    sub-step is half of it, so its exponent is one less and the reciprocal is
    shared -- the convention of `_render_2x` and of polyblep_saw_pair.v."""
    if not blep:
        return vf.naive_fx(shape, ph)
    e = e - 1
    c = vf.blep_fx(ph, step, e, r)
    if shape == "saw":
        return vf.sat16(vf._saw_fx(ph) - c)
    if shape == "revsaw":
        return vf.sat16(-vf.sat16(vf._saw_fx(ph) - c))
    if shape == "shark":
        m3 = vf.blamp_slope(step)                       # the slope per SUB-step
        tri = vf.sat16(vf._tri_fx(ph) + vf.blamp_fx(ph, step, m3, e, r)
                       - vf.blamp_fx((ph + vf.HALF_CYCLE) & vf.PHASE_MASK, step, m3, e, r))
        return vf.sat16((vf.SHARK_W_SAW * vf.sat16(vf._saw_fx(ph) - c) + vf.SHARK_W_TRI * tri) >> 15)
    edge2 = (ph + (vf.CYCLE - vf.DUTY[shape])) & vf.PHASE_MASK
    return vf.sat16(vf.naive_fx(shape, ph) + c - vf.blep_fx(edge2, step, e, r))


class VoiceDirect2x(vf.VoiceFx):
    """VoiceFx with steps 3 to 6 of contract 4.2 at 96 kHz. Control, envelopes,
    modulation, noise, drift, VCA and volume are inherited unchanged."""

    def __init__(self, **kw):
        # pulse479: the wide rectangle's duty that goes with the 2x filter (VOICE_FILTER_2X)
        super().__init__(pulse479_filter_candidate=kw.pop("pulse479_filter_candidate", True), **kw)

    def reset(self):
        super().reset()
        cfg = dict(self.ladder_cfg); cfg["oversample"] = 1     # one update per 96 kHz sample
        self.ladder = vf.LadderFx(**cfg)
        self.out_decimator = CausalRateConverter(2)

    def _render(self, incs, track, gate, trig, n, mw=None) -> np.ndarray:
        if mw is None:
            mw = np.full(n, self.mwheel, dtype=np.int64)
        incs, white, pink, red, mant_f, sh_f, msig = self._modulate(incs, n, mw)
        sig = []
        for o, inc in zip(self.oscs, incs):                       # steps 2 and 3, twice a frame
            ph = (o.phase + np.concatenate(([0], np.cumsum(inc[:-1])))) & vf.PHASE_MASK
            o.phase = int((o.phase + int(inc.sum())) & vf.PHASE_MASK)
            er = np.array([o._er(int(v)) for v in inc], dtype=np.int64)
            step = inc // 2
            ph2 = np.empty(2 * n, dtype=np.int64)
            ph2[::2], ph2[1::2] = ph, (ph + step) & vf.PHASE_MASK
            sig.append(wave_2x(o.shape, ph2, np.repeat(step, 2), np.repeat(er[:, 0], 2),
                               np.repeat(er[:, 1], 2), o.blep))
        n_audio = pink if self.nsel else white
        mixed = vf.mix_fx(sig + [np.repeat(n_audio, 2)], self.weights)
        ae = self.amp_env.render(n, gate, trig)
        fe = self.filt_env.render(n, gate, trig)
        cut = np.clip(self.cut_lo + (((self.cut_hi - self.cut_lo) * fe) >> 15) + track, vf.CUT_MIN, vf.CUT_MAX)
        cut = np.clip((cut * mant_f) >> sh_f, vf.CUT_MIN, vf.CUT_MAX)
        kc = vf.kc_from_cut(cut, self.k_rom, self.KB)
        k_eff = vf.k_effective(self.k_reg, kc) if self.k_comp else np.full(n, self.k_reg, dtype=np.int64)
        g = vf.g_from_cut(cut, self.g_rom, self.GB)
        y_hi = self.ladder.process(mixed.astype(np.int16), None, self.res, self.drive,
                                   g_q16=np.repeat(g, 2), k=self.k_reg, gain=self.gain,
                                   ogain=self.ogain, k_q14=np.repeat(k_eff, 2))
        y = self.out_decimator.decimate(y_hi, output_bits=self.ladder.OB).astype(np.int64)
        v = (y * ae) >> 15
        out = vf.sat16((v * self.vol) >> 15)
        self.trace = dict(osc=[s[1::2] for s in sig], osc_2x=sig, mixed=mixed[1::2], mixed_2x=mixed,
                          amp_env=ae, filt_env=fe, cut=cut, g=g, kc=kc, k_eff=k_eff, ladder=y, vca=v,
                          incs=incs, gate=gate, trig=trig, white=white, pink=pink, red=red,
                          noise=n_audio, mod_sig=msig, mant_f=mant_f, sh_f=sh_f, mwheel=mw,
                          phase2=[np.zeros(n, dtype=np.int64)] * 3,
                          drift_dev=getattr(self, "drift_dev_trace", None))
        return out.astype(np.int16)
