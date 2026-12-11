#!/usr/bin/env python3
"""The TR-808 cymbal TONE stage (CY TONE, VR4), derived from SN p.13.

WHY THIS EXISTS. #369 step 4 (`tools/werner_fig9.py`, PR #397) digitised W14b
Figure 9 and got the tone stage's per-band SHAPE (each of Ht1/Ht2/Ht3 is a
2-pole band-pass over its own window), but Ht1's and Ht2's windows are only
1.7 dB and 1.0 dB tall and end at 564 Hz and 1.64 kHz -- nowhere near the
cymbal's own 3.45 kHz / 7.1 kHz corners -- so reading the cymbal-band values
off the figure alone means EXTRAPOLATING a narrow local fit, and the resulting
bounds are 18 dB (Ht1) and 9.1 dB (Ht2) wide at 7.1 kHz: wide enough that they
cannot exclude an extra pole or zero the window never shows. That is
`docs/scorecard/cymbal-369/tone-stage/README.md` section 4, and #390 is the
issue this module answers.

W14b §10 states the tone network is "a highly-interconnected passive network
of resistors and capacitors" giving three FIFTH-ORDER transfer functions and
declines to print their coefficients. It does NOT decline to draw the
network: SN p.13 (Roland TR-808 Service Notes, voicing board VG 3116-140) has
the resistor and capacitor values around VR4 ("CY TONE", 20 k(B) linear)
printed on the schematic. This module reads them off directly and solves the
network by nodal analysis -- the same route that produced Hh1 from
R124/R127/C48/C59 (`docs/tr808-reference.md` §10) -- rather than fitting or
bounding a curve.

WHERE THE VALUES CAME FROM, SO A READER CAN RE-READ THEM. The citation "SN
p.13" is not checkable on its own, and this repository's own rule is that a
number without the instrument that produced it is a claim rather than
evidence. So the source is pinned: `SN_PDF_URL` / `SN_PDF_SHA256` /
`SN_PDF_PAGE` / `SN_CROP_*` below name the exact scan, page and crop box that
every value in the next section was read off, and `--verify-source
<local.pdf>` re-renders that crop after checking the file's SHA-256. It
REFUSES (exit 3) when the PDF is absent or its hash does not match, rather
than answering from an unverified file -- the scan is a ~6 MB third-party
download, so it is deliberately NOT a test dependency and nothing in
`make verify` needs the network.

The read was re-verified against that crop on 2026-09-28: every value below,
the wiper-to-ground wiring of VR4, and Q25's emitter as Ht1's source all
match the scan. Two things the crop settles that the fit could only infer:
the top rail's op-amp has a THREE-capacitor input network (C49 .0033, C53
.001, C54 .001) and the bottom rail's has TWO (C51 .001, C52 .001), which is
exactly the 3rd-order/2nd-order split `docs/tr808-reference.md` §10 already
records for Hh3/Hh2; and the bottom op-amp is the one wired to VR2 "CY
DECAY", which is Hh2's band by definition. The rail assignment is therefore
confirmed by the schematic as well as selected by the fit -- two independent
routes to the same answer, not one.

THE NETWORK (SN p.13, voicing board, around VR4/"CY TONE"/"CY LEVEL"). Two
op-amp outputs and one transistor-buffer output feed it:

  * Va  -- an op-amp output (one of the two 7.1 kHz-band Sallen-Key filters,
    Hh2 or Hh3; the assignment is resolved empirically below, not asserted).
    Drives node N1 through C55 (0.01 uF) + R112 (22 k) in series.
  * Vb  -- the OTHER 7.1 kHz-band op-amp's output. Drives node N4 through
    C56 (0.01 uF) + R120 (10 k) in series.
  * Vh1 -- Q25's emitter (Hh1's own Sallen-Key output, "2nd-order Sallen-Key
    on emitter follower Q25", already in `docs/tr808-reference.md` §10).
    Drives an internal node Nx through C58 (0.01 uF) + R123 (100 k) in
    series; Nx is shunted to ground by C57 (0.0033 uF); Nx then drives N4
    through R121 (10 k). This extra low-pass stage is why Ht1's corner sits
    an octave below Ht2's even though both share node N4.

  N1 --- R119 (22 k) --- N2                    N4 --- R129 (15 k) --- N2
  N1 -+- VR4 top-half (alpha * 20 k) -- GND     N4 -+- R125 (2.2 k) + VR4
                                                       bottom-half
                                                       ((1-alpha) * 20 k) -- GND
  (VR4's wiper, the middle terminal, is tied straight to ground -- this is a
  balanced bridging attenuator, not a simple divider: turning it moves
  attenuation from one rail to the other, matching W14b's "TONE ... shifts
  the others" and Fig. 9's own asymmetric spreads, see below.)

  N2 (== Vtone) is loaded by C90 (0.01 uF) in series with IC6's inverting
  input -- an ideal op-amp's virtual ground, so C90 is a plain shunt
  capacitor from N2 to AC ground for this network's purposes. IC6 itself
  (R128/470k, C77/220p, VR6, R166) is the LEVEL stage already measured in
  Fig. 10 (`tools/werner_fig4.py --level`) and is not part of this module.

Five capacitors (C55, C56, C57, C58, C90) feed a connected resistive network
with no cap-only loop, so the transfer function from any one of the three
sources to N2 is a ratio of polynomials in `s` with a 5th-order denominator
-- W14b's own word for it, arrived at independently of W14b's coefficients.

That claim is checked TWO ways, and the reason there are two is that the first
one did not run where it matters -- twice over, and the second reason was found
only when the first was checked.

  1. `sympy` is not in any of this repository's CI requirement sets (the
     workflows install `numpy scipy pytest`, plus `pyyaml`), so a
     `sympy`-gated test skips wherever it is collected, and a skip is reported
     beside passes and read as one.
  2. It was not being collected either. `tools/test_tone_stage_schematic.py`
     was in no workflow at all: rungs.yml's `python` job runs `model/`, `spec/`
     and a NAMED list of `tools/test_*.py` files, full `pytest tools/` runs
     only under `make verify` (which no workflow invokes), and `docs/dag.json`
     has no node under `tools/`. So the first diagnosis -- "it skipped in CI"
     -- was itself wrong: nothing here appeared in a CI report, skipped or
     otherwise.

Both are fixed. This file's tests are now named in rungs.yml's `python` job
(#417), so they run on every pull request, and `poles_hz()` /
`solve_vtone_mna()` below re-derive the same facts with numpy/scipy only so
what runs there is the structural claim itself, not a skip line:

  * `solve_vtone_mna()` builds the network a DIFFERENT way -- seven nodes with
    each series R-C split at its own internal node, so every element is a
    plain resistor or a plain capacitor and the system is exactly
    `(G + s*C) v = b`. `solve_vtone()` instead eliminates those internal nodes
    by hand into `Z = R + 1/(sC)` series impedances. The two agree to ~1e-14
    dB, which makes the hand elimination a checked step rather than an assumed
    one (`test_the_two_independent_node_formulations_agree`).
  * `poles_hz()` takes the finite generalised eigenvalues of `(-G, C)`. `C` has
    exactly five nonzero entries and full rank on its support, so "exactly
    five finite poles" is a countable fact rather than a degree assertion, and
    it holds with no symbolic algebra: 128.3 / 509.1 / 681.4 / 1635.7 /
    4191.5 Hz at ALPHA_K1.
  * The shared denominator is structural, not measured: `A` in either
    formulation depends on the network and the pot, never on `drive` -- only
    `b` changes. "One network, one denominator" is therefore true by
    construction for all three paths, which is what W14b asserts in prose.

The agreement in the first bullet is not vacuous: swapping R119 and R129 inside
`mna_matrices` alone, leaving `solve_vtone`'s hand elimination on the true
values, parts the two formulations by 2.75 dB against that 1e-14 dB baseline
(`test_control_the_formulations_would_notice_a_swapped_component`).

The `sympy` test is kept as a third, symbolic witness and still skips where
`sympy` is absent; it is no longer the only thing standing behind the claim,
and it is no longer the only thing in a file CI does not collect.

WHICH RAIL IS WHICH BAND, AND WHAT "k = 1.0" MEANS ON THIS POT. Nothing on
the schematic says so directly, so it is resolved the same way Figure 9's own
asterisk was: by fitting, not by asserting a spatial guess.

  * `fit_alpha_k1()` fits the wiper fraction `alpha` in [0, 1] (VR4's top-half
    resistance is `alpha * 20 k`) against Figure 9's own digitised k = 1.0
    curves, one assignment (Va, Vb, Vh1) -> (Ht3, Ht2, Ht1) at a time, with
    NO free per-path gain -- only the network's own component values decide
    the level. If this network and this assignment are right, the fit should
    already be at the noise floor without needing a fudge factor.
  * It is: a SINGLE shared `alpha ~= 0.3977` fits all three families -- 707
    digitised points across three independently-plotted windows -- to
    0.001-0.013 dB RMS, matched against Figure 9's own FULLY measured Ht3
    curve (not extrapolated) to 0.05 dB across three decades. The two
    candidate assignments that put Hh2/Hh3 on the wrong rail (checked in
    `test_tone_stage_schematic.py`) fit 20-100x worse. This is why the
    result below is reported as resolved, not merely bounded.
  * `alpha` is a wiper FRACTION, not W14b's own knob parameter `k` -- the two
    need not be linearly related, and nothing here claims they are (the
    knob-law mapping stays explicitly out of scope, per #390 and #369 step
    4's own "out of scope" section).

WHAT THIS RESOLVES. At k = 1.0 (alpha = ALPHA_K1), reading the three transfer
functions directly off the solved network at the cymbal's own 3.45 kHz /
7.1 kHz corners (no extrapolation needed -- the network covers the whole
audio band):

    Ht3 (top, N1 alone)      -28.1 dB @ 3.45 kHz   -33.7 dB @ 7.1 kHz
    Ht2 (bottom, N4 direct)  -20.5 dB @ 3.45 kHz   -26.7 dB @ 7.1 kHz
    Ht1 (bottom, via Q25)    -42.0 dB @ 3.45 kHz   -51.8 dB @ 7.1 kHz

Both fall inside Figure 9's own extrapolation bounds (Ht1: [-54.5, -36.5] dB
at 7.1 kHz; Ht2: [-31.1, -22.0] dB) -- an independent cross-check the
schematic route did not need to pass to be usable, and did. See `--report`.

UNIT-TO-UNIT TOLERANCE, WHICH `resolved_bound_db` STILL DOES NOT CARRY AND NOW
QUANTIFIES (#425). That bound carries the solution's disagreement with Figure 9
plus +-3 sigma on the one fitted parameter. It does NOT carry component
tolerance, because it answers "is the network SN p.13 PRINTS solved?", and for
that question the printed values are the definition of the thing rather than an
uncertainty in it. "How much does a BUILT unit differ from that print?" is a
second question, and it now has a cited answer:

  * W14a section 11: "the voice circuits featured +-20% capacitors and +-5%
    resistors" -- verified against the paper itself, not against this
    repository's transcription of it (`TOLERANCE_CLASS`). It is the same
    sentence `docs/tr808-reference.md` section 1.7 already turns into this
    repository's +-10 % f0 and +-50 % Q tolerances, so it is the standard
    already in force here.
  * The service notes print no tolerance at all -- 16 pages, searched and
    recorded in `SN_PRINTS_NO_TOLERANCE`. The first version of this section
    concluded from that search alone that NO class was citable. That was
    wrong, and the way it was wrong is the useful part: an absence is only as
    strong as the corpus it was searched over, and the corpus was one source
    of four.
  * The numbers, at the frequencies the balance levels at: per band the spread
    is 1.7-1.8 dB rss (2.4-3.3 dB adversarial), against a `bound_db` of
    0.004-0.034 dB -- so this term is three orders of magnitude larger than
    the one that was already carried. On the band RATIOS the balance actually
    reads it is 0.90 dB (decay-low) and 1.07 dB (short-low), because C90, the
    shunt every family shares, largely cancels in a difference.
  * VR4's own tolerance is NOT covered by W14a's sentence (a pot is not a
    fixed resistor) and is not printed anywhere, so it is carried as an
    explicit None and reported with its lever rather than assumed into the
    resistor class.

`--sensitivity` prints the per-component table behind all of that, the two
identities that check it (impedance scaling and frequency scaling, neither
derived from anything in this module), and the controls that show neither
identity is decorative.

Usage:
    python3 tools/tone_stage_schematic.py --report   # the resolved numbers
    python3 tools/tone_stage_schematic.py --check     # the gate
    python3 tools/tone_stage_schematic.py --poles     # the shared pole set
    python3 tools/tone_stage_schematic.py --sensitivity  # dB per % per part
    python3 tools/tone_stage_schematic.py --verify-source <sn.pdf>
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import math
import pathlib
import shutil
import subprocess
import sys

import numpy as np

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import werner_fig9 as w9  # noqa: E402
import refusal

# ---------------------------------------------------------------------------
# The source, pinned so the read below is reproducible rather than merely
# cited. `--verify-source <path>` checks the hash and re-renders the crop.
# ---------------------------------------------------------------------------

SN_PDF_URL = ("https://archive.org/download/synthmanual-roland-tr-808-service-"
              "notes/rolandtr-808servicenotes.pdf")
SN_PDF_SHA256 = "d3239b51e2eb5523ff7247528667dc753f9db84a8d29b62cf763cbc51d4aad74"
SN_PDF_PAGE = 13  # 1-based; the voicing-board schematic, VG 3116-140

# Crop boxes in pixels at 400 dpi on that page (A3, 1190.52 x 840.96 pt), as
# consumed by `pdftoppm -r <dpi> -x -y -W -H`. These are the two regions every
# component value in the next section was read off.
SN_CROPS = {
    # VR4 "CY TONE", both rail op-amps, R125, C90, IC6 "CY LEVEL".
    "tone": {"dpi": 400, "x": 2480, "y": 3040, "w": 1600, "h": 1300},
    # Q25's emitter follower and the C58/R123/C57/R121 pre-filter (Ht1's path),
    # plus Hh1's own C48/C59/R124/R127 for cross-reference against §10.
    "q25": {"dpi": 500, "x": 2500, "y": 4700, "w": 1500, "h": 900},
}


# ---------------------------------------------------------------------------
# Component values, read off SN p.13 (Roland TR-808 Service Notes, 1st ed.,
# 15 June 1981), voicing board VG 3116-140, around VR4 "CY TONE" / VR6 "CY
# LEVEL". Reference designators as printed on the schematic.
# ---------------------------------------------------------------------------

C55 = 0.01e-6   # F, coupling cap, top op-amp output (Va) -> N1
R112 = 22e3     # ohm, in series with C55
R119 = 22e3     # ohm, N1 -> N2

VR4_TOTAL = 20e3   # ohm, "20K(B)" linear taper, TONE pot
R125 = 2.2e3       # ohm, in series between VR4 pin 3 and N4

R129 = 15e3     # ohm, N4 -> N2

R120 = 10e3     # ohm, in series with C56
C56 = 0.01e-6   # F, coupling cap, bottom op-amp output (Vb) -> N4

C58 = 0.01e-6      # F, coupling cap, Q25 emitter (Vh1) -> Nx
R123 = 100e3       # ohm, in series with C58
C57 = 0.0033e-6    # F, Nx -> ground (shunt)
R121 = 10e3        # ohm, Nx -> N4

C90 = 0.01e-6   # F, N2 -> IC6 virtual ground (== shunt to AC ground here)

# The wiper fraction at W14b Fig. 9's k = 1.0, fitted (not assumed) against
# the digitised evidence by `fit_alpha_k1()` -- see module docstring and
# `test_tone_stage_schematic.py::test_alpha_k1_matches_fitted_constant`.
ALPHA_K1 = 0.3977174262519643

CY_BANDS_HZ = (3450.0, 7100.0)


class Refused(refusal.Refused, Exception):
    """Raised when a precondition this module needs is not met."""


class SourceUnavailable(Refused):
    """The pinned scan is absent, unreadable, or does not match its hash.

    A distinct type because it is the one REFUSAL a caller may reasonably
    treat as "not checkable here" rather than "something is wrong": the scan
    is a third-party download and deliberately not a test dependency.
    """


def verify_source(path) -> dict:
    """Assert `path` IS the pinned SN scan, then render `SN_CROPS` beside it.

    REFUSES rather than answering when the file is missing or its SHA-256 does
    not match `SN_PDF_SHA256` -- a schematic read checked against the wrong
    printing of the service notes would look exactly like a checked one.
    Returns a dict describing what was verified and written.
    """
    path = pathlib.Path(path)
    if not path.is_file():
        raise SourceUnavailable(
            f"{path} does not exist. Fetch the pinned scan first:\n"
            f"  curl -sL -o {path} {SN_PDF_URL}")

    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != SN_PDF_SHA256:
        raise SourceUnavailable(
            f"{path} is not the pinned scan: sha256 {digest}, expected "
            f"{SN_PDF_SHA256}. Component values were read off the pinned "
            "printing; a different scan may paginate or revise differently.")

    pdftoppm = shutil.which("pdftoppm")
    if pdftoppm is None:
        raise SourceUnavailable(
            "pdftoppm (poppler-utils) is not on PATH, so the crop cannot be "
            "re-rendered. The hash above still matched.")

    written = []
    for name, c in SN_CROPS.items():
        stem = path.parent / f"sn-p{SN_PDF_PAGE}-{name}"
        subprocess.run(
            [pdftoppm, "-png", "-r", str(c["dpi"]),
             "-f", str(SN_PDF_PAGE), "-l", str(SN_PDF_PAGE),
             "-x", str(c["x"]), "-y", str(c["y"]),
             "-W", str(c["w"]), "-H", str(c["h"]),
             str(path), str(stem)],
            check=True, capture_output=True)
        written.extend(str(p) for p in sorted(path.parent.glob(f"{stem.name}*.png")))

    return {"path": str(path), "sha256": digest, "page": SN_PDF_PAGE,
            "crops": written}


# ---------------------------------------------------------------------------
# The network
# ---------------------------------------------------------------------------


def solve_vtone(f_hz, alpha, drive):
    """V(N2)/V(drive) of the CY TONE network at wiper fraction `alpha`.

    `drive` selects which of the three sources is the unit source (the other
    two are set to zero, i.e. treated as ideal-voltage-source outputs, which
    is what an op-amp output or an emitter-follower output approximates):

      "top"    -- Va into N1 (through C55 + R112).       -> Ht3 candidate
      "bottom" -- Vb into N4 (through C56 + R120).        -> Ht2 candidate
      "hh1"    -- Vh1 into N4 via Nx (through C58, R123,  -> Ht1 candidate
                  the C57 shunt, then R121).

    Nodal analysis, 4 nodes (N1, Nx, N4, N2), vectorised over frequency.
    """
    if drive not in ("top", "bottom", "hh1"):
        raise ValueError(drive)
    if not (0.0 <= alpha <= 1.0):
        raise ValueError(f"alpha out of [0, 1]: {alpha}")

    f_hz = np.asarray(f_hz, dtype=float)
    w = 2.0 * np.pi * f_hz
    s = 1j * w

    Za = R112 + 1.0 / (s * C55)
    Zb = R120 + 1.0 / (s * C56)
    Z1 = R123 + 1.0 / (s * C58)
    # A literal alpha = 0 shorts N1 straight to ground (a real, if extreme,
    # circuit state) -- represent it as a very small but nonzero resistance
    # so 1/Ra stays finite rather than raising.
    Ra = max(alpha, 1e-9) * VR4_TOTAL
    Rb = R125 + (1.0 - alpha) * VR4_TOTAL

    Ya, Yb, Y1 = 1.0 / Za, 1.0 / Zb, 1.0 / Z1
    YRa, YRb = 1.0 / Ra, 1.0 / Rb
    YR119, YR129, YR121 = 1.0 / R119, 1.0 / R129, 1.0 / R121
    YC57, YC90 = s * C57, s * C90

    n = f_hz.shape[0]
    A = np.zeros((n, 4, 4), dtype=complex)
    b = np.zeros((n, 4), dtype=complex)

    A[:, 0, 0] = Ya + YR119 + YRa
    A[:, 0, 3] = -YR119
    A[:, 1, 1] = Y1 + YC57 + YR121
    A[:, 1, 2] = -YR121
    A[:, 2, 1] = -YR121
    A[:, 2, 2] = Yb + YR129 + YRb + YR121
    A[:, 2, 3] = -YR129
    A[:, 3, 0] = -YR119
    A[:, 3, 2] = -YR129
    A[:, 3, 3] = YR119 + YR129 + YC90

    if drive == "top":
        b[:, 0] = Ya
    elif drive == "bottom":
        b[:, 2] = Yb
    else:
        b[:, 1] = Y1

    V = np.linalg.solve(A, b[:, :, None])[:, :, 0]
    return V[:, 3]


DRIVE_OF = {"Ht1": "hh1", "Ht2": "bottom", "Ht3": "top"}


# ---------------------------------------------------------------------------
# The same network, built a second and structurally different way, with
# numpy/scipy only -- see the module docstring's "checked TWO ways".
#
# Here each series R-C branch is split at its own internal node (Pa, Pb, P1),
# so every element is a plain resistor or a plain capacitor and the system is
# exactly (G + s*C) v = b with G, C real and constant. `solve_vtone` instead
# folds those branches into Z = R + 1/(sC) by hand. Agreement between the two
# is what makes that hand elimination a checked step.
# ---------------------------------------------------------------------------

MNA_NODES = ("N1", "N2", "N4", "Nx", "Pa", "Pb", "P1")
_MNA_IDX = {name: i for i, name in enumerate(MNA_NODES)}

# Which internal node each source injects into, and through which coupling cap.
MNA_SOURCE = {"top": ("Pa", "C55"), "bottom": ("Pb", "C56"), "hh1": ("P1", "C58")}


def mna_matrices(alpha):
    """(G, C): the conductance and capacitance matrices over `MNA_NODES`.

    Neither depends on which source is driven -- that is the whole content of
    "one network, one denominator": `drive` only ever changes the right-hand
    side, so all three transfer functions share this matrix pencil and hence
    their poles, exactly and by construction.
    """
    if not (0.0 <= alpha <= 1.0):
        raise ValueError(f"alpha out of [0, 1]: {alpha}")

    n = len(MNA_NODES)
    G = np.zeros((n, n))
    C = np.zeros((n, n))

    def stamp(M, a, b, value):
        """Stamp `value` between nodes `a` and `b` (None == ground)."""
        if a is not None:
            M[_MNA_IDX[a], _MNA_IDX[a]] += value
        if b is not None:
            M[_MNA_IDX[b], _MNA_IDX[b]] += value
        if a is not None and b is not None:
            M[_MNA_IDX[a], _MNA_IDX[b]] -= value
            M[_MNA_IDX[b], _MNA_IDX[a]] -= value

    Ra = max(alpha, 1e-9) * VR4_TOTAL
    Rb = R125 + (1.0 - alpha) * VR4_TOTAL

    stamp(G, "Pa", "N1", 1.0 / R112)
    stamp(G, "N1", "N2", 1.0 / R119)
    stamp(G, "N1", None, 1.0 / Ra)
    stamp(G, "Pb", "N4", 1.0 / R120)
    stamp(G, "N4", "N2", 1.0 / R129)
    stamp(G, "N4", None, 1.0 / Rb)
    stamp(G, "P1", "Nx", 1.0 / R123)
    stamp(G, "Nx", "N4", 1.0 / R121)

    stamp(C, "Pa", None, C55)
    stamp(C, "Pb", None, C56)
    stamp(C, "P1", None, C58)
    stamp(C, "Nx", None, C57)
    stamp(C, "N2", None, C90)

    return G, C


def solve_vtone_mna(f_hz, alpha, drive):
    """`solve_vtone`'s answer, from the seven-node formulation instead."""
    if drive not in MNA_SOURCE:
        raise ValueError(drive)
    G, C = mna_matrices(alpha)
    node, cap = MNA_SOURCE[drive]
    c_val = {"C55": C55, "C56": C56, "C58": C58}[cap]

    f_hz = np.asarray(f_hz, dtype=float)
    s = 2j * np.pi * f_hz
    out = np.empty(f_hz.shape, dtype=complex)
    for i, sv in enumerate(s):
        b = np.zeros(len(MNA_NODES), dtype=complex)
        # A unit source behind the coupling cap injects s*C*Vsrc into the node.
        b[_MNA_IDX[node]] = sv * c_val
        out[i] = np.linalg.solve(G + sv * C, b)[_MNA_IDX["N2"]]
    return out


def poles_hz(alpha=None):
    """The network's pole frequencies in Hz, shared by all three paths.

    Finite generalised eigenvalues of the pencil (-G, C). `C` has exactly five
    nonzero (diagonal) entries, so a 5th-order denominator is a COUNT here,
    not an assertion about a polynomial degree -- and it needs no symbolic
    algebra, so unlike the `sympy` witness it runs wherever numpy/scipy do.
    """
    from scipy.linalg import eig

    G, C = mna_matrices(ALPHA_K1 if alpha is None else alpha)
    ev = eig(-G, C, right=False)
    finite = ev[np.isfinite(ev)]
    return np.sort(np.abs(finite) / (2.0 * np.pi))


def db_at(f_hz, alpha, name):
    """20*log10|Ht_name(f_hz)| at the given wiper fraction."""
    H = solve_vtone(f_hz, alpha, DRIVE_OF[name])
    return 20.0 * np.log10(np.abs(H))


# ---------------------------------------------------------------------------
# Fitting alpha (and checking the (Va, Vb) <-> (Ht3, Ht2) assignment)
# against Figure 9's own digitised evidence
# ---------------------------------------------------------------------------


def _measured_k1(data, name):
    v = data[name]
    hz, db = v["curves"][v["k1_index"]]
    return np.asarray(hz, dtype=float), np.asarray(db, dtype=float)


def fit_one(data, name, drive, free_gain=True):
    """Least-squares wiper fraction (and, if `free_gain`, a flat dB offset)
    fitting `drive`'s network response to Figure 9's digitised `name` curve.

    Returns (alpha, gain_offset_db, rms_db). With `free_gain=False` the only
    free parameter is alpha -- the honest version of "does the schematic's
    OWN level, with no fudge, explain the figure".
    """
    from scipy.optimize import least_squares

    hz, db = _measured_k1(data, name)

    def resid(p):
        alpha = 1.0 / (1.0 + math.exp(-p[0]))  # unconstrained -> (0, 1)
        gain = p[1] if free_gain else 0.0
        return gain + db_at(hz, alpha, {"top": "Ht3", "bottom": "Ht2",
                                        "hh1": "Ht1"}[drive]) - db

    x0 = [0.0, 0.0] if free_gain else [0.0]
    r = least_squares(resid, x0)
    alpha = 1.0 / (1.0 + math.exp(-r.x[0]))
    gain = r.x[1] if free_gain else 0.0
    rms = float(np.sqrt(np.mean(r.fun ** 2)))
    return alpha, gain, rms


def fit_alpha_k1(data):
    """The single wiper fraction that fits ALL THREE of Figure 9's k = 1.0
    curves at once, with NO per-path gain offset -- see module docstring."""
    from scipy.optimize import least_squares

    curves = {"Ht3": "top", "Ht2": "bottom", "Ht1": "hh1"}
    measured = {name: _measured_k1(data, name) for name in curves}

    def resid(p):
        alpha = 1.0 / (1.0 + math.exp(-p[0]))
        parts = []
        for name, drive in curves.items():
            hz, db = measured[name]
            parts.append(db_at(hz, alpha, name) - db)
        return np.concatenate(parts)

    r = least_squares(resid, [math.log(0.4 / 0.6)])
    alpha = 1.0 / (1.0 + math.exp(-r.x[0]))
    rms = float(np.sqrt(np.mean(r.fun ** 2)))
    return alpha, rms


def fit_alpha_k1_with_sigma(data):
    """`fit_alpha_k1`'s answer plus a 1-sigma UNCERTAINTY on alpha.

    Returns (alpha, rms_db, sigma_alpha, n_points). The fit is done directly in
    alpha rather than through `fit_alpha_k1`'s logit, so the covariance comes
    straight out of the Jacobian in the units the network is parameterised in
    (`sigma^2 = s^2 (J^T J)^-1`, `s^2 = RSS/(N-1)`) with no chain rule to get
    wrong. The two parameterisations agree on alpha to ~1e-12, which
    `test_the_two_alpha_fits_agree` asserts.

    Alpha is the ONE free parameter in this module: everything else is a
    printed component value. So this sigma, propagated to a frequency, is the
    whole of the parameter-uncertainty term in `resolved_bound_db` below.
    """
    from scipy.optimize import least_squares

    curves = ("Ht3", "Ht2", "Ht1")
    measured = {name: _measured_k1(data, name) for name in curves}

    def resid(p):
        alpha = float(np.clip(p[0], 1e-6, 1.0 - 1e-6))
        return np.concatenate([db_at(measured[n][0], alpha, n) - measured[n][1]
                               for n in curves])

    r = least_squares(resid, [0.4])
    alpha = float(r.x[0])
    n = int(r.fun.size)
    rss = float(np.sum(r.fun ** 2))
    cov = (rss / (n - 1)) * np.linalg.inv(r.jac.T @ r.jac)
    return alpha, float(np.sqrt(rss / n)), float(np.sqrt(cov[0, 0])), n


# ---------------------------------------------------------------------------
# The resolved record: what a consumer of this network may read, and the
# uncertainty it comes with
# ---------------------------------------------------------------------------


def residual_stats(data, alpha=None) -> dict:
    """Per family, how far this network sits from Figure 9's OWN digitised
    k = 1.0 curve, over the window Figure 9 actually plots.

    `rms_db` is the number the module docstring quotes; `max_db` is the one
    `resolved_bound_db` uses, because an rms is an average and a bound is not.
    `window_hz` is recorded beside them so a reader can see at a glance whether
    the frequency they care about is inside the evidence or outside it -- which
    for Ht1 and Ht2 it is not, and that is the whole reason #390 exists.
    """
    a = ALPHA_K1 if alpha is None else alpha
    out = {}
    for name in ("Ht1", "Ht2", "Ht3"):
        hz, db = _measured_k1(data, name)
        err = db_at(hz, a, name) - db
        out[name] = {"rms_db": float(np.sqrt(np.mean(err ** 2))),
                     "max_db": float(np.max(np.abs(err))),
                     "n_points": int(hz.size),
                     "window_hz": [float(hz.min()), float(hz.max())]}
    return out


# How many standard deviations of the fitted wiper fraction the bound carries.
# Stated here, before any bound below was computed, so it is a policy and not a
# number chosen to make an answer come out.
ALPHA_K_SIGMA = 3.0


def resolved_bound_db(f_hz, name, *, stats, sigma_alpha, k_sigma=ALPHA_K_SIGMA) -> dict:
    """Half-width on this network's transmission at `f_hz`, and what it is made of.

    TWO terms, both measured rather than assumed:

      * `residual_db` -- the LARGEST disagreement between this network and
        Figure 9's own digitised curve for this family, over the window Figure
        9 plots. For Ht3 that window CONTAINS the cymbal's own band, so this
        term is validated at the frequency it is used at. For Ht1 and Ht2 it is
        not: their windows stop at 564 Hz and 1.64 kHz, so the residual is
        being carried outward, which is a weaker statement and is recorded as
        such (`residual_measured_here`).
      * `alpha_db` -- how far the value moves over +-k_sigma on the one free
        parameter this module has. Everything else in the network is a printed
        component value.

    WHAT IT DOES NOT COVER, said rather than left implied: those printed values
    are taken as EXACT. This bound is "this network, at its nominal printed
    values, against the evidence it was fitted to" -- not "a TR-808's tone
    stage, unit to unit".

    #425 asked whether unit-to-unit tolerance should be added here. It should
    not, and the reason is that it answers a different question: the printed
    values are the DEFINITION of the network being solved, so their tolerance
    is not an uncertainty in the solution. It is a real and much larger
    uncertainty about which built 808 is meant, and it is now carried as its
    own cited term -- `tolerance_bound_db` per family,
    `balance_tolerance_db()` on the band ratios the balance reads, both from
    W14a section 11 (`TOLERANCE_CLASS`). At the frequencies this record uses
    that term is 0.90-1.07 dB on a ratio against the 0.004-0.034 dB half-width
    below, so a reader who takes THIS number for the tone stage's total
    uncertainty is wrong by two orders of magnitude, which is exactly what
    #425 was filed to prevent.
    """
    f = float(f_hz)
    st = stats[name]
    base = float(db_at(np.array([f]), ALPHA_K1, name)[0])
    lo_a = max(ALPHA_K1 - k_sigma * sigma_alpha, 0.0)
    hi_a = min(ALPHA_K1 + k_sigma * sigma_alpha, 1.0)
    spread = max(abs(float(db_at(np.array([f]), a, name)[0]) - base)
                 for a in (lo_a, hi_a))
    half = st["max_db"] + spread
    return {"hz": f, "db": base, "bound_db": half,
            "lo_db": base - half, "hi_db": base + half,
            "residual_db": st["max_db"], "alpha_db": spread,
            "k_sigma": float(k_sigma),
            "residual_measured_here": bool(st["window_hz"][0] <= f <= st["window_hz"][1])}


# ---------------------------------------------------------------------------
# Component sensitivity, and the unit-to-unit tolerance term (#425)
#
# THE TABLE COMES FIRST, AND ON PURPOSE. How much each printed value moves the
# answer is computable with no tolerance figure at all, and it is the half that
# survives whatever happens to the citation: a tolerance class is a number
# somebody else read, while dB per % is a property of this network. It is
# published for all thirteen parts at every frequency the record carries,
# together with the lever sums a reader can multiply by their own class.
#
# The class this repository CAN cite is W14a section 11's "+-20% capacitors and
# +-5% resistors" (`TOLERANCE_CLASS`, below `component_sensitivity`), and
# `tolerance_bound_db` does the multiplication -- refusing rather than
# answering when a part has no stated tolerance, so the capability cannot be
# used to launder a number nobody read off anything.
#
# WHAT MAKES THE TABLE EVIDENCE RATHER THAN OUTPUT. Two exact identities, both
# properties of any R-C network whose answer is a voltage RATIO, and neither
# derived from anything in this module:
#
#   1. IMPEDANCE SCALING. R -> lambda*R together with C -> C/lambda leaves every
#      impedance ratio -- and hence H -- exactly unchanged. So the resistors'
#      log-sensitivities and the capacitors' must sum to the SAME number.
#   2. FREQUENCY SCALING. H depends on the capacitors only through the products
#      omega*C, so scaling every capacitor by lambda is identical to scaling the
#      frequency by lambda: the capacitors' sensitivities must sum to
#      d(dB)/d(ln f), which is computed by perturbing the FREQUENCY -- a
#      quantity no component perturbation touches.
#
# They are not redundant, and `sensitivity_control_matrix` proves it rather
# than arguing it: a table published per unit instead of per cent (a 100x units
# bug that would inflate every number in the record) satisfies identity 1
# exactly -- scaling every entry by a constant preserves sum(R) == sum(C) --
# and is caught only by identity 2. A component missing from the table moves
# both.
# ---------------------------------------------------------------------------

# The thirteen printed values, and whether each is a resistance or a
# capacitance. `VR4_TOTAL` is a resistance: both halves of the pot scale with
# it, and R125 sits in series with the bottom half.
COMPONENT_KIND = {
    "C55": "C", "R112": "R", "R119": "R", "VR4_TOTAL": "R", "R125": "R",
    "R129": "R", "R120": "R", "C56": "C", "C58": "C", "R123": "R",
    "C57": "C", "R121": "R", "C90": "C",
}
RESISTORS = tuple(k for k, v in COMPONENT_KIND.items() if v == "R")
CAPACITORS = tuple(k for k, v in COMPONENT_KIND.items() if v == "C")

# Central-difference step, as a fraction of each component's own value. Small
# enough that the O(h^2) truncation error is far below the identities'
# thresholds, large enough that double-precision round-off (~eps*|dB|/h) is
# too. Both directions are checked by the identities at every frequency the
# record carries, so this is a tuned constant with a live gate on it.
SENS_REL_STEP = 1e-4


@contextlib.contextmanager
def scaled_components(factors):
    """Temporarily multiply named component values by `factors`.

    Perturbs the module-level constants the SHIPPING solver reads, rather than
    a private copy of the network: a sensitivity measured against a second
    spelling of the circuit would be a sensitivity of that spelling. Restores
    every value on the way out, including on an exception.
    """
    unknown = sorted(set(factors) - set(COMPONENT_KIND))
    if unknown:
        raise ValueError(f"not components of this network: {unknown}")
    saved = {k: globals()[k] for k in factors}
    try:
        for k, f in factors.items():
            globals()[k] = saved[k] * float(f)
        yield
    finally:
        globals().update(saved)


def sensitivity_db_per_pct(f_hz, name, *, alpha=None, rel_step=SENS_REL_STEP):
    """{component -> dB the response at `f_hz` moves per +1 % on that value}.

    Central difference on `db_at`, i.e. on the same solver every number in the
    emitted record comes from. The returned quantity is
    `0.01 * d(dB)/d(ln x)`; it is signed, because which way a component pushes
    is part of the answer.
    """
    a = ALPHA_K1 if alpha is None else alpha
    f = np.array([float(f_hz)])
    out = {}
    for comp in COMPONENT_KIND:
        with scaled_components({comp: 1.0 + rel_step}):
            hi = float(db_at(f, a, name)[0])
        with scaled_components({comp: 1.0 - rel_step}):
            lo = float(db_at(f, a, name)[0])
        out[comp] = (hi - lo) / (2.0 * rel_step) * 0.01
    return out


def frequency_sensitivity_db_per_pct(f_hz, name, *, alpha=None,
                                     rel_step=SENS_REL_STEP):
    """`0.01 * d(dB)/d(ln f)` at `f_hz` -- the right-hand side of identity 2.

    Deliberately computed WITHOUT touching a component: it is the independent
    quantity the capacitors' sensitivities are checked against.
    """
    a = ALPHA_K1 if alpha is None else alpha
    f = float(f_hz)
    hi = float(db_at(np.array([f * (1.0 + rel_step)]), a, name)[0])
    lo = float(db_at(np.array([f * (1.0 - rel_step)]), a, name)[0])
    return (hi - lo) / (2.0 * rel_step) * 0.01


def sensitivity_checks(sens, freq_db_per_pct) -> dict:
    """The two identities, as residuals that must be ~0 (see section header)."""
    sum_r = float(sum(sens[k] for k in RESISTORS))
    sum_c = float(sum(sens[k] for k in CAPACITORS))
    return {
        "sum_resistors_db_per_pct": sum_r,
        "sum_capacitors_db_per_pct": sum_c,
        "frequency_db_per_pct": float(freq_db_per_pct),
        "impedance_scaling_residual_db_per_pct": sum_r - sum_c,
        "frequency_scaling_residual_db_per_pct": sum_c - float(freq_db_per_pct),
    }


DOMINANCE_SHARE = 0.9


def component_sensitivity(f_hz, name, *, alpha=None, rel_step=SENS_REL_STEP,
                          share=DOMINANCE_SHARE) -> dict:
    """The published per-component table at one frequency, with its checks.

    `worst_case_db_per_pct` is `sum |S_i|`: the half-width a 1 % tolerance on
    EVERY component would contribute if all thirteen moved adversarially at
    once. Multiply it by a tolerance class in per cent to get that class's
    first-order worst-case bound -- which is what `tolerance_bound_db` does,
    once someone can cite one.

    `rss_db_per_pct` is the root-sum-square of the same levers, published
    BESIDE the worst case rather than instead of it because the two answer
    different questions: the sum is what an adversarial corner gives, the RSS
    is what independent parts give, and reading one where the other belongs is
    a factor of ~2 here. Neither is a bound on its own: both are dB per 1 %,
    waiting on a tolerance class (`TOLERANCE_CLASS`, `tolerance_bound_db`).

    `dominant` is the shortest set of components accounting for `share` of that
    worst case, i.e. the #425 question "if two components dominate, a tolerance
    claim only has to be defensible about those two". Measured: four parts
    (C90, R112, R119, VR4) carry 99 % of Ht3's lever at 10079 Hz, while Ht1 at
    3175 Hz needs seven to reach 95 % -- so the answer is per family, not one
    number, and C90 is in all three sets.
    """
    sens = sensitivity_db_per_pct(f_hz, name, alpha=alpha, rel_step=rel_step)
    checks = sensitivity_checks(
        sens, frequency_sensitivity_db_per_pct(f_hz, name, alpha=alpha,
                                               rel_step=rel_step))
    total = sum(abs(v) for v in sens.values())
    ranked = sorted(sens, key=lambda k: abs(sens[k]), reverse=True)
    dominant, acc = [], 0.0
    for comp in ranked:
        if acc >= share * total:
            break
        dominant.append(comp)
        acc += abs(sens[comp])
    return {
        "hz": float(f_hz),
        "db_per_pct": {k: float(v) for k, v in sens.items()},
        "worst_case_db_per_pct": float(total),
        "rss_db_per_pct": float(math.sqrt(sum(v * v for v in sens.values()))),
        "dominant": dominant,
        "dominant_share": float(acc / total) if total else 0.0,
        "checks": checks,
    }


# The controls for the two identities above, as a properties x defects matrix
# (verification rule 4). Both defects are realistic rather than decorative: a
# component silently absent from the table, and the per-cent conversion
# omitted.
SENSITIVITY_DEFECTS = {
    "DROP_C90": "C90 missing from the table -- its lever silently excluded",
    "PER_UNIT_NOT_PER_PCT": "log-sensitivity published without the per-cent "
                            "conversion (every entry 100x too large)",
}
SENSITIVITY_PROPERTIES = ("impedance_scaling", "frequency_scaling")


def _sensitivity_with_defect(f_hz, name, defect=None):
    sens = sensitivity_db_per_pct(f_hz, name)
    freq = frequency_sensitivity_db_per_pct(f_hz, name)
    if defect == "DROP_C90":
        sens = {k: v for k, v in sens.items() if k != "C90"}
    elif defect == "PER_UNIT_NOT_PER_PCT":
        sens = {k: v * 100.0 for k, v in sens.items()}
    elif defect is not None:
        raise ValueError(f"unknown sensitivity defect {defect!r}")
    sum_r = sum(sens.get(k, 0.0) for k in RESISTORS)
    sum_c = sum(sens.get(k, 0.0) for k in CAPACITORS)
    return {"impedance_scaling": sum_r - sum_c,
            "frequency_scaling": sum_c - freq}


SENSITIVITY_CONTROL_TOL = 1e-4


def sensitivity_control_matrix(f_hz=3175.0, name="Ht1", *,
                               tol=SENSITIVITY_CONTROL_TOL,
                               margins=False) -> dict:
    """{defect -> {property -> MOVED | BLIND}} for the identities above.

    `tol` is relative to the response's own d(dB)/d(ln f) scale, and it is
    DELIBERATELY looser than the threshold the identities themselves are gated
    at (1e-6 relative, in `test_the_sensitivity_table_obeys_*`). The two answer
    different questions, and one defect here makes that concrete:
    `PER_UNIT_NOT_PER_PCT` multiplies every entry by 100, which also multiplies
    the clean run's ~3e-9 round-off floor by 100. At 1e-6 that stays BLIND only
    by a factor of ~3; at 1e-4 it is BLIND by ~300x while `DROP_C90` is MOVED
    by ~1e4. A verdict that depends on a threshold within 3x of the noise is
    not a verdict.

    `margins=True` returns each cell's |moved| / (tol * scale) instead of the
    label, so the separation can be asserted rather than trusted.
    """
    clean = _sensitivity_with_defect(f_hz, name)
    scale = max(abs(frequency_sensitivity_db_per_pct(f_hz, name)), 1e-12)
    out = {}
    for defect in SENSITIVITY_DEFECTS:
        got = _sensitivity_with_defect(f_hz, name, defect)
        if margins:
            out[defect] = {p: abs(got[p] - clean[p]) / (tol * scale)
                           for p in SENSITIVITY_PROPERTIES}
        else:
            out[defect] = {
                p: ("MOVED" if abs(got[p] - clean[p]) > tol * scale else "BLIND")
                for p in SENSITIVITY_PROPERTIES}
    return out


# ---------------------------------------------------------------------------
# The tolerance class -- where it is NOT (the service notes) and where it IS
# (W14a), and the refusal that keeps an uncited one from being invented
#
# WRONG BEFORE IT WAS RIGHT, AND THIS IS THE MORE USEFUL HALF. The first
# version of this section concluded "no tolerance class is citable" and shipped
# a sensitivity table with that finding attached. The search behind it was
# genuine -- all 16 pages of the pinned scan, recorded below -- and its
# CONCLUSION was still wrong, because it searched the wrong corpus: the scan is
# one source of four this repository has already read, and
# `docs/tr808-reference.md` section 1.7 has carried a cited class the whole
# time. Checking it took one grep.
#
# The lesson generalises past this module: an absence is only as strong as the
# set you searched, so a "nothing found" finding has to NAME that set. The
# service-notes search below is kept for exactly that reason -- it is still
# true, still worth having, and on its own it was still the wrong answer.
# ---------------------------------------------------------------------------

class ToleranceUncited(Refused):
    """A tolerance bound was asked for without a citable tolerance class.

    A distinct type because it is a refusal about PROVENANCE, not about
    machinery: the arithmetic is right there and would answer. What is missing
    is a reading that says what tolerance the parts were built to.

    Raised when a component is ABSENT from the tolerance class -- silently
    forgotten. An explicit `None` is a different thing: a declared "no
    tolerance is citable for this part", which is reported beside the bound
    rather than refused (`VR4_TOTAL`, below).
    """


# The tolerance class, cited. W14a is the DAFx-14 bass-drum paper, read in full
# (`docs/tr808-reference.md` section 0), and this sentence is in its RESULTS
# section, verified against the PDF itself on 2026-09-28 rather than against
# this repository's transcription of it.
#
# SCOPE, SAID RATHER THAN GLOSSED: the sentence is about "the voice circuits"
# of the TR-808, in a paper analysing the bass drum. The CY TONE network is on
# the voicing board and is a voice circuit, so applying it here is a reading
# rather than a leap -- but W14a cites no source for the figures themselves,
# and the same class is what `docs/tr808-reference.md` section 1.7 already
# propagates into this repository's +-10 % f0 and +-50 % Q tolerances. It is
# the standard already in force here, not a new one invented for this bound.
TOLERANCE_CLASS = {
    "resistors_pct": 5.0,
    "capacitors_pct": 20.0,
    "quote": "the voice circuits featured +-20% capacitors and +-5% resistors",
    "citation": "W14a section 11 (RESULTS): K. J. Werner, J. S. Abel, J. O. "
                "Smith, 'A Physically-Informed, Circuit-Bendable, Digital "
                "Model of the Roland TR-808 Bass Drum Circuit', DAFx-14",
    "url": "https://www.dafx.de/paper-archive/2014/"
           "dafx14_kurt_james_werner_a_physically_informed,_ci.pdf",
    "sha256": "3c4a685dd805c536f19cb721151e435a7d699b367052ab2c7632deb77787e901",
    "verified_on": "2026-09-28",
    "also_used_by": "docs/tr808-reference.md section 1.7, which turns the same "
                    "sentence into this repository's +-10 % f0 and +-50 % Q "
                    "tolerances (docs/scorecard/README.md)",
    "does_not_cover": "VR4's total resistance. It is a potentiometer, not a "
                      "fixed resistor, and no tolerance for it is citable "
                      "from W14a, from SN p.13, or from SN p.16's parts list "
                      "(which prints 'EVH-LWAD25B24 20K (B)' and no "
                      "tolerance). Carried as an explicit None and reported "
                      "separately rather than assumed into the resistor class.",
}

# The class as a per-component map. `None` for VR4_TOTAL is a DECLARATION, not
# an omission -- see ToleranceUncited.
W14A_TOLERANCE_PCT = {
    k: (None if k == "VR4_TOTAL"
        else (TOLERANCE_CLASS["resistors_pct"] if v == "R"
              else TOLERANCE_CLASS["capacitors_pct"]))
    for k, v in COMPONENT_KIND.items()
}


# The service-notes search, recorded so the absence is repeatable. Every page of
# the pinned scan (SN_PDF_SHA256, 16 pages) was rendered and read on
# 2026-09-28; the entries below are the four that could plausibly have carried a
# tolerance and what each actually says. This is why the class above has to come
# from W14a: the document the component VALUES were read off prints none.
SN_PRINTS_NO_TOLERANCE = {
    "citable_tolerance_class_in_this_source": None,
    "source_sha256": SN_PDF_SHA256,
    "searched_on": "2026-09-28",
    "searched": {
        1: "CAUTION: parts are 'designated in abridged number or numberless "
           "in this limited space, they are fully numbered on the Parts "
           "List' -- that full parts list is a SEPARATE document, not one of "
           "these 16 pages",
        8: "the document's only 'NOTE: UNLESS OTHERWISE SPECIFIED' legend, "
           "and it covers semiconductors alone (NPN 2SC945(P), PNP "
           "2SA733(P), Q23~Q26 2SA1015(GR), diodes 1S2473, op-amps "
           "uPC4558C). No resistor or capacitor tolerance, and no wattage or "
           "dielectric either",
        13: "the page every component value here was read off. Values and "
            "reference designators only; the one tolerance-adjacent "
            "annotation on it is a POWER SUPPLY note ('FRNB 10 ohm 1/4W "
            "(fusing resistor)'), which is a wattage, not a tolerance, and "
            "is not in this network",
        16: "PARTS LIST. Its RESISTOR section has ONE entry (ERSC23CS61, "
            "560 ohm) and its CAPACITOR section THREE (a 10uF 25V non-polar "
            "and two 0.047uF polypropylene mains parts); none of the "
            "thirteen appears. VR4 is listed as '13219314 EVH-LWAD25B24 "
            "20K (B) CY tone' -- resistance and taper, no tolerance",
    },
    "conclusion": "No tolerance class for C55/C56/C57/C58/C90 or R112/R119/"
                  "R125/R129/R120/R123/R121/VR4 is printed in THIS source. "
                  "E24 5 % resistors and 5-10 % film capacitors would be a "
                  "plausible 1981 Roland build, and a bound built on that "
                  "would be invention. The class that IS carried comes from "
                  "W14a instead -- see TOLERANCE_CLASS.",
    "why_it_is_kept": "an absence is only as strong as the corpus it was "
                      "searched over. Reading this record WITHOUT that caveat "
                      "produced the wrong answer once already (see this "
                      "section's header), so the corpus is named here.",
}


def _tolerance_from_sens(sens, tolerance_pct, citation) -> dict:
    """The arithmetic shared by the per-band and per-ratio terms below."""
    if citation is None or not str(citation).strip():
        raise ToleranceUncited(
            "a component-tolerance bound needs a CITED tolerance class; "
            "tone_stage_schematic.TOLERANCE_CLASS is the one this repository "
            "can cite (W14a section 11), and "
            "tone_stage_schematic.SN_PRINTS_NO_TOLERANCE records why it "
            "cannot come from the service notes")
    missing = sorted(set(sens) - set(tolerance_pct))
    if missing:
        raise ToleranceUncited(
            f"no tolerance stated for {', '.join(missing)}; a partial class "
            "treats the rest as exact, which is the invention this refusal "
            "exists to prevent. State None for a part whose tolerance is "
            "genuinely uncited -- that is reported, not silently dropped")
    cited = {k: v for k, v in sens.items() if tolerance_pct[k] is not None}
    per = {k: abs(cited[k]) * float(tolerance_pct[k]) for k in cited}
    return {
        "bound_db": float(sum(per.values())),
        "rss_db": float(math.sqrt(sum(v * v for v in per.values()))),
        "per_component_db": per,
        "tolerance_pct": {k: (None if tolerance_pct[k] is None
                              else float(tolerance_pct[k])) for k in sens},
        "uncited": sorted(k for k in sens if tolerance_pct[k] is None),
        "uncited_lever_db_per_pct": {k: float(sens[k]) for k in sens
                                     if tolerance_pct[k] is None},
        "citation": citation,
    }


def tolerance_bound_db(f_hz, name, *, tolerance_pct=None, citation=None,
                       alpha=None, rel_step=SENS_REL_STEP) -> dict:
    """Unit-to-unit half-width on THIS family at `f_hz`, from a cited class.

    Defaults to `W14A_TOLERANCE_PCT` / `TOLERANCE_CLASS`. The refusals are the
    point of the signature:

      * no citation (or a blank one) -> `ToleranceUncited`.
      * a component ABSENT from the class -> `ToleranceUncited`. A partial
        class silently treats the rest as exact.
      * a component explicitly `None` -> reported under `uncited`, with its
        lever, so a reader can add it if they can cite one. VR4 is the only
        one today.

    `bound_db` is sum |dB per %| * tolerance -- every part at its own adverse
    extreme at once. `rss_db` is the same levers in quadrature, which is what
    INDEPENDENT parts give and is the one to quote for a tolerance class
    describing manufacturing spread. They differ by ~2x here, so which one is
    being read matters.

    THIS IS NOT A TERM OF `resolved_bound_db`, deliberately. That bound asks
    "how well is the network SN p.13 PRINTS solved?" -- for which the printed
    values are the definition of the thing, not an uncertainty in it. This asks
    the different question "how much does that answer vary across real units
    built to that print?". Summing them would make the balance's verdict depend
    on which physical 808 is meant; `balance_record` carries both, named.

    FIRST ORDER IS NOT A CEILING, and the sign of the error is the opposite of
    the comfortable one. Re-solving the network exactly at the gradient-sign
    corner gives 1.0002-1.0017x the linear sum at 1 % and 1.0012-1.0092x at
    5 %: the linearisation UNDER-states. That was measured, not assumed -- the
    first version of `test_the_first_order_table_predicts_an_exact_corner`
    asserted the exact corner was the smaller of the two and went red.
    """
    if tolerance_pct is None:
        tolerance_pct = W14A_TOLERANCE_PCT
        if citation is None:
            citation = TOLERANCE_CLASS["citation"]
    sens = sensitivity_db_per_pct(f_hz, name, alpha=alpha, rel_step=rel_step)
    return {"hz": float(f_hz), "family": name,
            **_tolerance_from_sens(sens, tolerance_pct, citation)}


def balance_tolerance_db(*, tolerance_pct=None, citation=None,
                         rel_step=SENS_REL_STEP) -> dict:
    """The same cited class, propagated to what the balance actually reads.

    `tools/cymbal_band_balance.py` compares each band to the LOW band, so its
    tone term is a DIFFERENCE of two transmissions -- and a difference is not
    two independent draws. C90 is the shunt at the node all three families
    share, so it is the largest lever on every band and largely CANCELS in the
    ratio (1.70 dB of the low band's own spread becomes 0.26 dB of the
    decay-low spread). Quoting a per-band tolerance as if it were the balance's
    would therefore over-state it, and quoting nothing would under-state it.

    Returns {ratio -> term}, one per non-reference band, each evaluated at the
    two frequencies the balance levels at (its own, and the low band's).
    """
    if tolerance_pct is None:
        tolerance_pct = W14A_TOLERANCE_PCT
        if citation is None:
            citation = TOLERANCE_CLASS["citation"]
    import cymbal_tone_realisation as ct          # noqa: PLC0415
    bands = band_of()
    ref = "low"
    ref_sens = sensitivity_db_per_pct(ct.CENTRE_HZ[ref], bands[ref],
                                      rel_step=rel_step)
    out = {}
    for band, name in bands.items():
        if band == ref:
            continue
        s = sensitivity_db_per_pct(ct.CENTRE_HZ[band], name, rel_step=rel_step)
        diff = {k: s[k] - ref_sens[k] for k in s}
        out[f"{band}-{ref}"] = {
            "family": f"{name}-{bands[ref]}",
            "hz": [float(ct.CENTRE_HZ[band]), float(ct.CENTRE_HZ[ref])],
            "db_per_pct": {k: float(v) for k, v in diff.items()},
            **_tolerance_from_sens(diff, tolerance_pct, citation),
        }
    return out


# The frequencies this artifact solves the network at. They are the ones
# `tools/cymbal_band_balance.py` evaluates the inter-band balance at -- each
# band's own calibration third (`cymbal_candidate_eval.CENTRE`, reached through
# `cymbal_tone_realisation.CENTRE_HZ` so the two cannot drift apart) -- plus
# 7.1 kHz, the single shared frequency #396 and reference 18 quoted before that
# correction, kept so the old reading stays checkable against the new one.
RECORD_EXTRA_HZ = (7100.0,)


def record_frequencies_hz() -> list[float]:
    import cymbal_tone_realisation as ct          # noqa: PLC0415 (avoids a cycle)
    return sorted(set(float(v) for v in ct.CENTRE_HZ.values()) | set(RECORD_EXTRA_HZ))


def band_of() -> dict:
    """{balance band -> Ht family}, read from the module that owns it."""
    import cymbal_tone_realisation as ct          # noqa: PLC0415
    return dict(ct.BAND_OF)


ARTIFACT = pathlib.Path(__file__).resolve().parents[1] / "docs" / "scorecard" \
    / "cymbal-369" / "sn-p13-vr4.json"


def balance_record(data, *, fig9_path=None) -> dict:
    """The evidence record this module emits for `schematic-vr4`.

    WHY AN ARTIFACT AND NOT AN IMPORT (#420 scope item 1). `cymbal_band_balance`
    states four preconditions and refuses on the ones whose named repo path is
    absent. Repointing one of the four at a Python module would make that one
    precondition unfalsifiable -- an import of a module sitting next to the
    caller always succeeds, so the check could never fail and would stop being
    a check. Keeping all four as named paths keeps the contract uniform, and it
    makes the thing the balance reads a COMMITTED RECORD with its own
    provenance (the pinned scan's SHA-256, the fitted alpha, the residuals, and
    the SHA-256 of the Figure 9 artifact alpha was fitted against) rather than
    "whatever the module computes on the day you ask it".

    The record cannot drift from the module, because
    `test_cymbal_band_balance.test_the_committed_schematic_artifact_is_the_modules_own_solution`
    recomputes every field from this function and compares.
    """
    p = pathlib.Path(fig9_path) if fig9_path is not None else w9.ARTIFACT
    alpha, rms, sigma, n = fit_alpha_k1_with_sigma(data)
    stats = residual_stats(data)
    freqs = record_frequencies_hz()
    root = pathlib.Path(__file__).resolve().parents[1]

    bands = {}
    for band, name in band_of().items():
        bands[band] = {
            "family": name,
            "drive": DRIVE_OF[name],
            "at_hz": {f"{f:.1f}": {
                **resolved_bound_db(f, name, stats=stats, sigma_alpha=sigma),
                # NEITHER is a term of bound_db, and the reason is in
                # tolerance_bound_db's docstring: they answer the unit-to-unit
                # question, not the is-the-network-solved question (#425).
                "sensitivity": component_sensitivity(f, name),
                "unit_tolerance": tolerance_bound_db(f, name),
            } for f in freqs},
        }

    return {
        "artifact": "sn-p13-vr4",
        "what": "the CY TONE network around VR4 (SN p.13, voicing board "
                "VG 3116-140), solved by nodal analysis -- the resolved "
                "inter-band tone term, not a bound on it",
        "tool": "tools/tone_stage_schematic.py",
        "emit": "python3 tools/tone_stage_schematic.py --emit",
        "source": {"url": SN_PDF_URL, "sha256": SN_PDF_SHA256,
                   "page": SN_PDF_PAGE, "board": "VG 3116-140",
                   "crops": SN_CROPS},
        "components": {"C55": C55, "R112": R112, "R119": R119,
                       "VR4_TOTAL": VR4_TOTAL, "R125": R125, "R129": R129,
                       "R120": R120, "C56": C56, "C58": C58, "R123": R123,
                       "C57": C57, "R121": R121, "C90": C90},
        "alpha_k1": ALPHA_K1,
        "alpha_sigma": sigma,
        "alpha_k_sigma": ALPHA_K_SIGMA,
        "fit": {"alpha": alpha, "joint_rms_db": rms, "n_points": n,
                "free_per_path_gain": False, "per_family": stats},
        "fitted_against": {
            "path": str(p.relative_to(root)) if p.is_absolute() else str(p),
            "sha256": hashlib.sha256(p.read_bytes()).hexdigest()},
        "poles_hz": [float(v) for v in poles_hz()],
        "bands": bands,
        "bound_excludes": "component tolerance -- bound_db solves the network "
                          "SN p.13 PRINTS, for which the printed values are "
                          "the definition rather than an uncertainty. The "
                          "unit-to-unit spread is carried instead as a "
                          "separate CITED term: see component_tolerance and "
                          "each band's at_hz.<f>.unit_tolerance (#425)",
        "component_tolerance": {
            "term_in_resolved_bound": False,
            "why_not": "bound_db answers 'is the printed network solved'; "
                       "this answers 'how much does a built unit differ'. "
                       "Summing them would make the balance's verdict depend "
                       "on which physical 808 is meant",
            "class": TOLERANCE_CLASS,
            "per_component_pct": W14A_TOLERANCE_PCT,
            "per_band": "bands.<band>.at_hz.<f>.unit_tolerance -- bound_db is "
                        "the adversarial corner, rss_db is what independent "
                        "parts give; they differ by ~2x, so say which",
            "on_the_balance": balance_tolerance_db(),
            "on_the_balance_note": "the balance reads band-to-band "
                                   "DIFFERENCES, and C90 -- the largest lever "
                                   "on every band -- mostly cancels in one. "
                                   "Quote these, not the per-band numbers, "
                                   "for an inter-band claim",
            "sensitivity_tables": "bands.<band>.at_hz.<f>.sensitivity, with "
                                  "the two identities that check them",
            "service_notes_print_none": SN_PRINTS_NO_TOLERANCE,
        },
    }


def emit(data, path=None, *, fig9_path=None) -> pathlib.Path:
    out = pathlib.Path(path) if path is not None else ARTIFACT
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(balance_record(data, fig9_path=fig9_path),
                              indent=1, sort_keys=True) + "\n")
    return out


# ---------------------------------------------------------------------------
# Reporting / gate
# ---------------------------------------------------------------------------


def check(data) -> tuple[bool, list[str]]:
    lines = []
    ok = True

    alpha, joint_rms = fit_alpha_k1(data)
    lines.append(f"joint fit (one alpha, zero per-path gain, all 3 families): "
                 f"alpha={alpha:.4f}  rms={joint_rms:.4f} dB")
    if abs(alpha - ALPHA_K1) > 1e-3:
        ok = False
        lines.append(f"  FAIL: fitted alpha has drifted from the committed "
                     f"ALPHA_K1={ALPHA_K1:.6f}")
    if joint_rms > 0.05:
        ok = False
        lines.append("  FAIL: joint RMS above 0.05 dB -- schematic no longer "
                     "matches Figure 9 without a fudge factor")

    for name, drive in DRIVE_OF.items():
        hz, db = _measured_k1(data, name)
        pred = db_at(hz, ALPHA_K1, name)
        rms = float(np.sqrt(np.mean((pred - db) ** 2)))
        lines.append(f"{name} ({drive:6s}) vs Figure 9's own curve: "
                     f"rms={rms:.4f} dB over {hz.min():.0f}-{hz.max():.0f} Hz "
                     f"({len(hz)} points)")
        if rms > 0.1:
            ok = False
            lines.append(f"  FAIL: {name} residual above 0.1 dB")

    # Passivity: a passive RC network cannot have |H| > 1 anywhere.
    f_grid = np.logspace(math.log10(20.0), math.log10(20000.0), 2000)
    for name in DRIVE_OF:
        peak_db = float(db_at(f_grid, ALPHA_K1, name).max())
        lines.append(f"{name} peak over 20 Hz-20 kHz: {peak_db:+.2f} dB "
                     "(passive iff <= 0)")
        if peak_db > 0.05:
            ok = False
            lines.append(f"  FAIL: {name} exceeds 0 dB -- not passive, "
                         "something in the model is wrong")

    # Cross-check against Figure 9's OWN extrapolation bounds at the
    # cymbal's band, computed independently by werner_fig9 (not by this
    # module) -- an inconsistency here means the two routes disagree.
    for name in ("Ht1", "Ht2"):
        hz, db = _measured_k1(data, name)
        for f_target in CY_BANDS_HZ:
            bound = w9.extrapolation_bound(hz, db, f_target)
            schem = float(db_at(np.array([f_target]), ALPHA_K1, name)[0])
            lines.append(
                f"{name} @ {f_target / 1000:.2f} kHz: schematic {schem:+.2f} dB, "
                f"Figure 9 extrapolation bound [{bound['lo_db']:+.2f} .. "
                f"{bound['hi_db']:+.2f}] dB")
            if not (bound["lo_db"] - 0.5 <= schem <= bound["hi_db"] + 0.5):
                ok = False
                lines.append(
                    f"  FAIL: schematic value falls outside Figure 9's own "
                    "extrapolation bound -- the two routes disagree")

    return ok, lines


def report(data) -> list[str]:
    lines = []
    alpha = ALPHA_K1
    lines.append(f"CY TONE network, SN p.13, wiper fraction alpha = {alpha:.4f} "
                 "at Figure 9's k = 1.0 (fit_alpha_k1, not assumed)")
    lines.append(f"  R_top (N1 -> gnd)  = {alpha * VR4_TOTAL:7.0f} ohm")
    lines.append(f"  R_bot (N4 -> gnd)  = {R125 + (1 - alpha) * VR4_TOTAL:7.0f} "
                 "ohm (R125 + VR4 bottom-half)")
    lines.append("")
    for name in ("Ht1", "Ht2", "Ht3"):
        vals = db_at(np.array([*CY_BANDS_HZ, 20000.0]), alpha, name)
        lines.append(f"{name}: @3.45 kHz {vals[0]:+7.2f} dB   "
                     f"@7.1 kHz {vals[1]:+7.2f} dB   @20 kHz {vals[2]:+7.2f} dB")
    lines.append("")
    lines.append("relative to Ht3 (the resolved inter-band balance):")
    ht3 = db_at(np.array(CY_BANDS_HZ), alpha, "Ht3")
    for name in ("Ht1", "Ht2"):
        v = db_at(np.array(CY_BANDS_HZ), alpha, name)
        lines.append(f"  {name} - Ht3: {v[0] - ht3[0]:+6.2f} dB @ 3.45 kHz   "
                     f"{v[1] - ht3[1]:+6.2f} dB @ 7.1 kHz")
    return lines


def sensitivity_report() -> list[str]:
    """The #425 deliverable in human-readable form: which of the thirteen
    printed values the answer at each band's own frequency is sensitive to,
    the two identities that check the table, and the controls that show those
    identities are not vacuous."""
    lines = ["component sensitivity of the CY TONE network (SN p.13), "
             f"alpha = {ALPHA_K1:.4f}",
             "dB per +1 % on each printed value, at the frequencies "
             "sn-p13-vr4.json records:",
             ""]
    bands = band_of()
    freqs = record_frequencies_hz()
    for band, name in bands.items():
        for f in freqs:
            cs = component_sensitivity(f, name)
            s = cs["db_per_pct"]
            ranked = sorted(s, key=lambda k: abs(s[k]), reverse=True)
            lines.append(f"{band:6s} ({name}) @ {f:.1f} Hz   worst-case lever "
                         f"{cs['worst_case_db_per_pct']:.5f} dB per 1 % on all 13")
            lines.append("    " + "  ".join(
                f"{k}={s[k]:+.5f}" for k in ranked[:5]))
            lines.append(f"    dominant ({cs['dominant_share'] * 100:.0f} % of "
                         f"the lever): {', '.join(cs['dominant'])}")
            lines.append(
                "    identities: impedance-scaling residual "
                f"{cs['checks']['impedance_scaling_residual_db_per_pct']:+.2e}, "
                "frequency-scaling residual "
                f"{cs['checks']['frequency_scaling_residual_db_per_pct']:+.2e} "
                f"(vs d(dB)/dln f = {cs['checks']['frequency_db_per_pct']:+.5f})")
            lines.append("")

    lines.append("controls (verification rule 4 -- properties x defects):")
    matrix = sensitivity_control_matrix()
    header = f"  {'defect':24s}" + "".join(
        f"{p:>22s}" for p in SENSITIVITY_PROPERTIES)
    lines.append(header)
    for defect, row in matrix.items():
        lines.append(f"  {defect:24s}" + "".join(
            f"{row[p]:>22s}" for p in SENSITIVITY_PROPERTIES))
    lines.append("")
    lines.append("unit-to-unit tolerance, from the ONE class this repository "
                 "can cite:")
    lines.append(f"  {TOLERANCE_CLASS['citation']}")
    lines.append(f"    \"{TOLERANCE_CLASS['quote']}\"  "
                 f"(sha256 {TOLERANCE_CLASS['sha256'][:16]}..., verified "
                 f"{TOLERANCE_CLASS['verified_on']})")
    lines.append(f"  NOT covered: {TOLERANCE_CLASS['does_not_cover']}")
    lines.append("")
    import cymbal_tone_realisation as ct          # noqa: PLC0415
    for band, name in bands.items():
        t = tolerance_bound_db(float(ct.CENTRE_HZ[band]), name)
        lines.append(f"  {band:6s} ({name}) @ {t['hz']:.1f} Hz   "
                     f"rss {t['rss_db']:.3f} dB   adversarial "
                     f"{t['bound_db']:.3f} dB   uncited: "
                     + ", ".join(f"{k} (lever {v:+.5f}/%)"
                                 for k, v in t["uncited_lever_db_per_pct"].items()))
    lines.append("")
    lines.append("  on the band RATIOS the balance actually reads (C90 "
                 "largely cancels in a difference):")
    for ratio, t in balance_tolerance_db().items():
        lines.append(f"  {ratio:12s} rss {t['rss_db']:.3f} dB   adversarial "
                     f"{t['bound_db']:.3f} dB")
    lines.append("")
    lines.append("the service notes themselves print no tolerance -- all 16 "
                 "pages, which is why the class above comes from W14a:")
    for page in sorted(SN_PRINTS_NO_TOLERANCE["searched"]):
        lines.append(f"  p.{page:<3d} "
                     f"{SN_PRINTS_NO_TOLERANCE['searched'][page]}")
    lines.append(f"  => {SN_PRINTS_NO_TOLERANCE['conclusion']}")
    return lines


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--artifact", default=str(w9.ARTIFACT))
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--poles", action="store_true",
                    help="the shared pole set, from the numpy-only formulation")
    ap.add_argument("--sensitivity", action="store_true",
                    help="dB per %% per printed component, its two identity "
                         "checks and their controls -- the term the bound "
                         "does NOT carry, quantified (#425)")
    ap.add_argument("--emit", nargs="?", const=str(ARTIFACT), default=None,
                    metavar="PATH",
                    help="write the resolved record the inter-band balance "
                         f"reads as its `schematic-vr4` precondition "
                         f"(default {ARTIFACT.name})")
    ap.add_argument("--verify-source", metavar="SN_PDF",
                    help="check a local copy of the pinned SN scan against "
                         "SN_PDF_SHA256 and re-render the crops the component "
                         "values were read off")
    a = ap.parse_args(argv)
    if a.emit is not None and not a.emit.strip():
        print("REFUSED: --emit needs a non-empty path (omit the value to "
              f"use {ARTIFACT})", file=sys.stderr)
        return 3

    if a.verify_source:
        try:
            info = verify_source(a.verify_source)
        except SourceUnavailable as exc:
            print(f"REFUSED: {exc}", file=sys.stderr)
            return 3
        print(f"source OK: {info['path']}")
        print(f"  sha256 {info['sha256']} (matches SN_PDF_SHA256)")
        print(f"  page   {info['page']} (voicing board VG 3116-140)")
        for p in info["crops"]:
            print(f"  crop   {p}")
        return 0

    if a.poles:
        p = poles_hz()
        print(f"shared denominator, {len(p)} finite poles at "
              f"alpha = {ALPHA_K1:.4f} (Hz):")
        for f in p:
            print(f"  {f:10.2f}")
        if not (a.check or a.report or a.sensitivity):
            return 0
        print()

    if a.sensitivity:
        for line in sensitivity_report():
            print(line)
        if not (a.check or a.report or a.emit):
            return 0
        print()

    try:
        data, _meta, _blob = w9.from_artifact(pathlib.Path(a.artifact))
    except w9.Refused as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 3

    rc = 0
    if a.check or not (a.report or a.emit):
        ok, lines = check(data)
        for line in lines:
            print(line)
        print("GATE:", "PASS" if ok else "FAIL")
        rc = 0 if ok else 1

    if a.report:
        if a.check:
            print()
        for line in report(data):
            print(line)

    if a.emit:
        out = emit(data, a.emit, fig9_path=pathlib.Path(a.artifact))
        print(f"wrote {out}")

    return rc


if __name__ == "__main__":
    raise SystemExit(main())
