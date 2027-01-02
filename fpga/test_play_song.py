"""fpga/play_song.py: the song reaches the device exactly, and sounds as written.

Expectations come from the song text and equal temperament, never from the
code under test: a note's pitch is 440 * 2^((n - 69) / 12), and its frame is
beats * 60 / bpm * 48000."""
import contextlib
import importlib
import io
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

import play_song as ps
import uart_host as uh
import verify_rolling_playback as vrp
import exit_contract


def run(argv, factory=None):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = ps.main(argv, bridge_factory=factory)
    return rc, out.getvalue(), err.getvalue()


def test_note_names_are_midi():
    assert ps.note_number("C4") == 60 and ps.note_number("A4") == 69
    assert ps.note_number("A2") == 45 and ps.note_number("F#3") == 54
    assert ps.note_number("Bb2") == 46 and ps.note_number("C-1") == 0


def test_parse_song_rests_tempo_and_errors():
    bpm, notes = ps.parse_song("bpm: 90\nC3:1 R:0.5 # comment\n  F#3:1.5\n# all\nBb2:1")
    assert bpm == 90 and notes == [(48, 1.0), (None, 0.5), (54, 1.5), (46, 1.0)]
    for bad in ("C3", "H3:1", "C3:0", "R:1", ""):
        with pytest.raises(ValueError):
            ps.parse_song(bad)


def test_key_events_land_on_the_beat_grid():
    events, length = ps.key_events([(48, 1), (None, 1), (52, 2)], 120, gate=0.5)
    # 120 bpm = 24000 frames a beat
    assert events == [(0, "on", 48), (12000, "off", 48),
                      (48000, "on", 52), (72000, "off", 52)]
    assert length == 96000


def test_a_note_outside_the_qualified_range_is_refused_not_repitched():
    import sys
    sys.path.insert(0, str(ps.ROOT) + "/fpga/release")
    import qualified_domain as qd
    lo, hi = qd.playable_notes(uh.preset_regs(None)["detune"])     # (12, 126) today
    assert (lo, hi) == (12, 126)
    for argv in (["--notes", "G9:1"], ["--notes", "B-1:1"],          # 127, 11
                 ["--notes", "F#9:1", "--transpose", "1"]):
        rc, _out, err = run(argv + ["--dry-run"])
        assert rc == 2 and "REFUSED" in err, argv
    for argv in (["--notes", "F#9:1"], ["--notes", "C0:1"]):         # the edges play
        rc, _out, err = run(argv + ["--dry-run"])
        assert rc == 0, (argv, err)


def test_every_song_is_deliverable():
    for name in ps.SONGS:
        rc, out, err = run(["--song", name, "--dry-run"])
        assert rc == 0, err
        assert "preflight FEASIBLE" in out


LONG_REST = (120, "C3:1 R:4 E3:1 R:6 G3:1")      # write gaps of 99600 and 147600 frames > 2^16
FIXTURES = {"twinkle": ps.SONGS["twinkle"], "long-rest": LONG_REST}


def naive_unwrap(frames16, want_frames, p0):
    """The original sequential unwrap: unambiguous only if consecutive writes
    are under 2^16 frames apart (a modulo-2^16 step cannot show a longer one).
    The log cannot tell, so the expected schedule is checked and an unsafe
    fixture REFUSES rather than being silently mis-unwrapped."""
    gaps = [b - a for a, b in zip(want_frames, want_frames[1:])]
    assert max(gaps) < 0x10000, f"unsafe sequential unwrap: gap {max(gaps)} frames"
    got, prev = [], p0
    for f in frames16:
        prev += (f - prev) & 0xFFFF
        got.append(prev - p0)
    return got


def schedule_unwrap(frames16, want_frames, p0):
    """Unwrap each 16-bit log entry to the absolute frame nearest its expected
    one. Unlike the sequential unwrap it does not depend on the gap between
    writes, but it is anchored to the answer, so it has a blind spot:

    - a write delivered an exact multiple of 2^16 frames late (or early) is
      unwrapped straight back onto its due frame -- UNDETECTABLE here;
    - any other error beyond +-0x8000 frames is aliased to the wrong size and
      possibly the wrong sign (40000 late reads as 25536 early).

    Only errors within +-0x8000 are reported truthfully. That is inherent in
    the device's 16-bit frame log, and acceptable only because the harness has
    no other timeline; test_schedule_unwrap_cannot_see_a_whole_wrap_error pins
    the limitation so it is not mistaken for coverage."""
    out = []
    for f, due in zip(frames16, want_frames):
        d = ((f - (p0 + due) + 0x8000) & 0xFFFF) - 0x8000
        out.append(due + d)
    return out


def gate_offs_from_text(text, bpm, gate):
    """Note-off frames straight from the song text, independent of key_events:
    round(start + gate * beats * 60 / bpm * 48000) for each sounding note."""
    t, offs = 0.0, []
    for tok in text.split():
        name, beats = tok.split(":")
        beats = float(beats)
        if name != "R":
            offs.append(round(t + gate * beats * 60 / bpm * 48000))
        t += beats * 60 / bpm * 48000
    return offs


def test_naive_unwrap_refuses_the_long_rest_fixture():
    # control: the original sequential unwrap on the long-rest schedule
    events, _ = ps.key_events(ps.parse_song(LONG_REST[1])[1], LONG_REST[0], gate=0.85)
    want = ps.song_writes(events, None)
    with pytest.raises(AssertionError, match="unsafe sequential unwrap"):
        naive_unwrap([(1000 + w[0]) & 0xFFFF for w in want],
                     [w[0] for w in want], 1000)
    # and if it did not refuse it would be wrong: silently mis-unwrapped
    prev, bad = 1000, []
    for w in want:
        prev += ((1000 + w[0]) - prev) & 0xFFFF
        bad.append(prev - 1000)
    assert bad != [w[0] for w in want]


def test_schedule_unwrap_cannot_see_a_whole_wrap_error():
    # a recorded LIMITATION, not coverage: the anchored unwrap maps a write
    # delivered exactly 2^16 frames late back onto its due frame
    events, _ = ps.key_events(ps.parse_song(LONG_REST[1])[1], LONG_REST[0], gate=0.85)
    due = [w[0] for w in ps.song_writes(events, None)]
    p0 = 1000
    for k in (len(due) - 1, len(due) // 2):
        for shift in (0x10000, -0x10000, 2 * 0x10000):
            late = [p0 + d for d in due]
            late[k] += shift
            assert schedule_unwrap([f & 0xFFFF for f in late], due, p0) == due
    # control: an error inside +-0x8000 is seen at its true size and sign
    late = [p0 + d for d in due]
    late[-1] += 1000
    assert schedule_unwrap([f & 0xFFFF for f in late], due, p0)[-1] == due[-1] + 1000
    # and one beyond it aliases: 40000 frames late reads as 25536 early
    late[-1] += 39000
    assert schedule_unwrap([f & 0xFFFF for f in late], due, p0)[-1] == due[-1] - 25536


@pytest.mark.parametrize("fixture", sorted(FIXTURES))
@pytest.mark.parametrize("epoch", [0, 65000])
def test_the_device_fires_every_song_write_in_its_frame(epoch, fixture):
    # the contract device on simulated time, across a frame-counter wrap
    song_bpm, text = FIXTURES[fixture]
    h = vrp.Harness(epoch)
    rc, out, err = run(["--notes", text, "--bpm", str(song_bpm), "--port", "sim"],
                       factory=h.factory)
    bpm, notes = ps.parse_song(text)
    bpm = bpm or song_bpm
    events, length = ps.key_events(notes, bpm, gate=0.85)
    h.ser.run_until(h.clock.t + length / 48000 + 2.0)
    assert rc == 0, err + out
    assert not h.sim.errors and not h.sim.drops
    want = ps.song_writes(events, None)
    live = [w for w in h.sim.writes if w[5] == "live"]
    ev = [w for w in h.sim.writes if w[5] == "event"]
    patch = ps.build_commands([], preset=None, image="r1")
    assert [(w[1], w[2], w[3], w[4]) for w in live] == [c[1:] for c in patch]
    p0 = h.bridge.performance_origin
    assert len(ev) == len(want)
    # the device logs 16-bit frames and a song can outlast, and rest longer
    # than, 2^16: unwrap each entry against its expected frame, not its neighbour.
    # Blind spot: a write off by exactly k*2^16 frames unwraps onto its due
    # frame and passes; other errors beyond +-0x8000 alias (see schedule_unwrap)
    frames = schedule_unwrap([w[0] for w in ev], [w[0] for w in want], p0)
    got = [(f, w[1], w[2], w[3], w[4]) for f, w in zip(frames, ev)]
    assert got == want
    if fixture == "twinkle":
        # this fixture is the one the sequential unwrap is safe for: it agrees
        assert naive_unwrap([w[0] for w in ev], [w[0] for w in want], p0) == frames
    # and the song's own grid, independently: every gate-on lands on a beat
    ons = [g[0] for g in got if g[3] == 0x20]
    beat = 48000 * 60 / bpm
    starts, t = [], 0.0
    for n, b in notes:
        if n is not None:
            starts.append(t * beat)
        t += b
    assert len(ons) == len(starts) == sum(1 for n, _ in notes if n is not None)
    assert max(abs(o - s) for o, s in zip(ons, starts)) <= 6   # key writes precede the gate
    # note-offs, from the song text alone (not key_events / song_writes)
    offs = [g[0] for g in got if g[3] == 0x21]
    assert len(offs) == len(starts)
    assert max(abs(o - e) for o, e in zip(offs, gate_offs_from_text(text, bpm, 0.85))) <= 6


def test_the_note_off_check_catches_a_wrong_gate_fraction():
    # control: schedules built at the wrong gate must disagree with the text
    for text_bpm, text in (FIXTURES["twinkle"], LONG_REST):
        notes = ps.parse_song(text)[1]
        for wrong in (0.5, 0.75, 1.0):
            events, _ = ps.key_events(notes, text_bpm, gate=wrong)
            offs = [f for f, op, _m in events if op == "off"]
            worst = max(abs(o - e) for o, e in
                        zip(offs, gate_offs_from_text(text, text_bpm, 0.85)))
            assert worst > 6, (text_bpm, wrong)
        events, _ = ps.key_events(notes, text_bpm, gate=0.85)
        offs = [f for f, op, _m in events if op == "off"]
        assert offs == gate_offs_from_text(text, text_bpm, 0.85)


def peak_cents(seg, sr, want):
    """Cents from `want` of the strongest spectral peak within a semitone of it
    (Hann window, zero-padded to 2^20 points: ~0.05 Hz bins)."""
    seg = (seg - seg.mean()) * np.hanning(len(seg))
    mag = np.abs(np.fft.rfft(seg, 1 << 20))
    f = np.fft.rfftfreq(1 << 20, 1 / sr)
    band = (f > want * 2 ** (-1 / 12)) & (f < want * 2 ** (1 / 12))
    return 1200 * np.log2(f[np.argmax(np.where(band, mag, 0))] / want)


def test_the_pitch_estimator_reads_a_known_sine():
    # a known answer, independent of the synth; the first estimator (an
    # autocorrelation) read the synth's correct 55 Hz sub-octave as 51.5 Hz
    t = np.arange(12000) / 48000
    assert abs(peak_cents(np.sin(2 * np.pi * 123.4 * t), 48000, 123.4)) < 1
    assert abs(peak_cents(np.sin(2 * np.pi * 123.4 * t), 48000, 116.5) - 99.6) < 2


def _written_pitches_ok(wav, notes):
    from scipy.io import wavfile
    sr, x = wavfile.read(wav)
    x = x.astype(np.float64)
    beat = 24000
    worst = 0.0
    for k, midi in enumerate(notes):
        seg = x[64 + k * beat + 6000: 64 + k * beat + 18000]   # the held middle
        want = 440.0 * 2 ** ((midi - 69) / 12)
        worst = max(worst, abs(peak_cents(seg, sr, want)),
                    abs(peak_cents(seg, sr, want / 2)))        # the -12 oscillator
    return worst


def test_the_model_plays_the_written_pitches(tmp_path):
    assert min(uh.preset_regs(None)["detune"]) == -12.0      # the sub-octave checked
    song, notes = "A2:1 C3:1 E3:1 A3:1", [45, 48, 52, 57]
    wav = tmp_path / "s.wav"
    rc, _out, err = run(["--notes", song, "--bpm", "120", "--render", str(wav)])
    assert rc == 0, err
    assert _written_pitches_ok(wav, notes) < 10               # measured 2.5 cents
    # control: the same song a semitone up must fail against the written pitches
    rc, _out, err = run(["--notes", song, "--bpm", "120", "--transpose", "1",
                         "--render", str(wav)])
    assert rc == 0, err
    assert _written_pitches_ok(wav, notes) > 80


# --- --image selects what the preview computes (R2 = pulse_2x) -------------------

def _render_cli(tmp_path, image, preset, monkeypatch):
    """Render via the CLI; also return the writes/length the model was given, so the
    reference below runs the true model on exactly the same input."""
    import synth_top_model as stm
    seen = {}
    real = stm.SynthTopModel.run

    def spy(self, writes, n):
        seen["writes"], seen["n"] = writes, n
        return real(self, writes, n)
    monkeypatch.setattr(stm.SynthTopModel, "run", spy)
    wav = tmp_path / f"{image}-{preset}.wav"
    rc, _o, err = run(["--notes", "C4:0.5 C5:0.5", "--bpm", "120", "--preset", preset,
                       "--image", image, "--render", str(wav)])
    assert rc == 0, err
    from scipy.io import wavfile
    return wavfile.read(str(wav))[1], seen


def _true_model(seen, pulse_2x):
    import synth_top_model as stm
    m = stm.SynthTopModel(oversample_2x=True, filter_2x=True,
                          pulse_2x=pulse_2x).run(seen["writes"], seen["n"])
    return np.asarray(m["sample"], dtype=np.int16)


def test_image_r2_renders_the_pulse_2x_engine(tmp_path, monkeypatch):
    r2, seen = _render_cli(tmp_path, "r2", "m5a-pulse", monkeypatch)
    r1, _ = _render_cli(tmp_path, "r1", "m5a-pulse", monkeypatch)
    assert np.array_equal(r2, _true_model(seen, True))
    assert np.array_equal(r1, _true_model(seen, False))
    assert not np.array_equal(r1, r2)             # the flag audibly matters on pulse


def test_image_does_not_change_a_saw_only_patch(tmp_path, monkeypatch):
    # control: saws are untouched by PULSE2X, so r1 and r2 must agree
    r1, _ = _render_cli(tmp_path, "r1", "m5a-saw", monkeypatch)
    r2, _ = _render_cli(tmp_path, "r2", "m5a-saw", monkeypatch)
    assert np.array_equal(r1, r2)


def test_render_refuses_an_unknown_image(tmp_path):
    with pytest.raises(ValueError, match="unknown image"):
        ps.render([], 0, str(tmp_path / "x.wav"), image="bogus")


# --- one preset resolution per song command (#2414) ------------------------------
#
# `main` resolves the preset ONCE and hands the same registers to every reader
# of the patch. It used to let each reader look the preset up by name: five
# readings of the manifest and of the 5 MB reference audio for one named song,
# so a manifest replaced between two of them sent one patch to the board while
# the release checks were given another, at exit 0.
#
# Everything below is observed on the real CLI -- `play_song.main`, its Bridge
# and its scheduler on the simulated device; only the port and the clock are
# replaced -- never recomputed here.

ATTACK = 0x10                     # synth_top_model.A_AMP: the AMP attack register
SAW_SONG = ["--port", "sim", "--notes", "C5:1", "--preset", "m5a-saw"]
# The five readers of the patch, in the order `main` reaches them, and where
# each takes its registers.
READERS = {
    "keyhost": ("voice_fx", "KeyHost.writes", lambda self, events, regs, *a, **k: regs),
    "image": ("uart_host", "voice_image_writes", lambda preset=None, regs=None: regs),
    "mixer": ("uart_host", "voice_mixer_writes", lambda preset=None, regs=None: regs),
    "note": ("qualified_domain", "check_note", lambda note, regs: regs),
    "patch": ("qualified_domain", "check_patch", lambda regs, **k: regs),
}
PRE_CHANGE = Path(__file__).parent / "testdata" / "play_song_commands_c4fa986e.json"


def _release_domain():
    release = os.path.join(ps.ROOT, "fpga", "release")
    if release not in sys.path:
        sys.path.insert(0, release)
    import qualified_domain
    return qualified_domain


def play(argv, *, after=None):
    """One `play_song.main(argv)` on the simulated device, and what was seen:

      rc, out, err
      opened    how many times the bridge was opened
      commands  the command list handed to `Bridge.run`, per call
      live      the device's live writes in order: (flag, sec, addr, data)
      events    its scheduled writes as they fired: (frame16, flag, sec, addr, data)
      origin    the device frame of the song's t=0
      given     {reader: the registers it was GIVEN, per call}; None is a reader
                that was handed none and looked the preset up for itself
      notes     the MIDI notes `check_note` was asked about, in order
      stream    the writes `check_stream` was given, per call

    `after` is {reader: callable}, run once when that reader FIRST returns --
    every one of them runs in a song that plays, so the callable does not wait
    on a second lookup of anything. `unfired` names the ones that never ran."""
    qd = _release_domain()
    h = vrp.Harness()
    seen = SimpleNamespace(opened=0, commands=[], given={r: [] for r in READERS},
                           notes=[], stream=[])
    pending, depth = dict(after or {}), []

    def spy(reader, real, regs_of):
        def call(*args, **kwargs):
            seen.given[reader].append(regs_of(*args, **kwargs))
            if reader == "note":
                seen.notes.append(args[0])
            result = real(*args, **kwargs)
            if reader in pending:
                pending.pop(reader)()
            return result
        return call

    def check_stream(writes, **kwargs):
        seen.stream.append(list(writes))
        return real_stream(writes, **kwargs)

    def factory(port, baud):
        seen.opened += 1
        bridge = h.factory(port, baud)
        real_run = bridge.run

        def bridge_run(commands, **kwargs):
            # the list `main` hands over, not the windows Bridge.run hands itself
            if not depth:
                seen.commands.append(list(commands))
            depth.append(1)
            try:
                return real_run(commands, **kwargs)
            finally:
                depth.pop()
        bridge.run = bridge_run
        return bridge

    real_stream = qd.check_stream
    with pytest.MonkeyPatch.context() as m:
        for reader, (module, path, regs_of) in READERS.items():
            owner = importlib.import_module(module)
            *parents, name = path.split(".")
            for parent in parents:
                owner = getattr(owner, parent)
            m.setattr(owner, name, spy(reader, getattr(owner, name), regs_of))
        m.setattr(qd, "check_stream", check_stream)
        seen.rc, seen.out, seen.err = run(argv, factory)
    if seen.opened:
        h.ser.run_until(h.clock.t + 2.0)
        assert not h.sim.errors and not h.sim.drops
    seen.live = [w[1:5] for w in h.sim.writes if w[5] == "live"]
    seen.events = [w[:5] for w in h.sim.writes if w[5] == "event"]
    seen.origin = h.bridge.performance_origin if h.bridge else None
    seen.unfired = sorted(pending)
    return seen


def attacks(p):
    """Which patch each reader was given, named by its AMP attack register
    (None: it was handed no registers), and the attack the device received."""
    out = {r: [None if g is None else g["amp"][0] for g in p.given[r]] for r in READERS}
    out["device"] = [w[3] for w in p.live if w[1:3] == (0, ATTACK)]
    return out


def one_patch(attack, notes=1):
    """`attacks` when the device and every reader got the patch with this attack."""
    return {"device": [attack], "keyhost": [attack], "image": [attack], "mixer": [attack],
            "note": [attack] * notes, "patch": [attack]}


def two_patches(reference):
    """(attack, whole registers) of the frozen manifest and of a replacement
    whose first measured attack is 22 ms, each resolved on its own, and the
    replacement's bytes. The attacks must differ or the replacement could not
    be told from the original."""
    first = reference.sp.definition("m5a-saw")["registers"]
    replacement = reference.with_attack_ms(22)
    reference.replace_manifest(replacement)
    second = reference.sp.definition("m5a-saw")["registers"]
    reference.replace_manifest(reference.encoded())
    assert first["amp"][0] != second["amp"][0], \
        "the replacement manifest must program a different attack"
    return first, second, replacement


def reads_since(reference, before):
    now = reference.counts()
    return {k: now[k] - before[k] for k in now}


def play_replaced(reference, replacement, swap_after, argv=SAW_SONG):
    """`play(argv)` with the manifest replaced partway through the command:
    right after the reference audio is first opened (`resolution`: inside the
    first reading of the preset), or when the named reader first returns."""
    if swap_after == "resolution":
        reference.replace_manifest_once_after("audio", replacement)
        p = play(argv)
    else:
        p = play(argv, after={swap_after: lambda: reference.replace_manifest(replacement)})
    assert not p.unfired and not reference.after_open, "the replacement was never attempted"
    assert reference.manifest.read_bytes() == replacement, "the replacement never happened"
    return p


def test_the_issue_as_reported_a_song_checks_the_patch_it_delivers(reference, monkeypatch):
    """#2414's reproduction, kept as it was reported: the manifest replaced as
    soon as the voice image is built. Before the fix the board was sent attack
    38131 while `check_note` and `check_patch` were given 12720."""
    from unittest.mock import patch
    qd = _release_domain()
    image = ps.uh.voice_image_writes
    replacement = reference.with_attack_ms(22)

    def swap(*args, **kwargs):
        writes = image(*args, **kwargs)
        reference.replace_manifest(replacement)
        return writes

    def played():
        h = vrp.Harness()
        with patch.object(qd, "check_note", wraps=qd.check_note) as note, \
             patch.object(qd, "check_patch", wraps=qd.check_patch) as check:
            assert ps.main(SAW_SONG, bridge_factory=h.factory) == 0
        assert note.call_count == check.call_count == 1
        sent, = (w[4] for w in h.sim.writes if w[5] == "live" and w[2:4] == (0, ATTACK))
        return sent, note.call_args.args[1]["amp"][0], check.call_args.args[0]["amp"][0]

    clean = played()
    with monkeypatch.context() as m:
        m.setattr(ps.uh, "voice_image_writes", swap)
        during = played()
    assert reference.manifest.read_bytes() == replacement
    after = played()
    assert clean == (38131,) * 3 and after == (12720,) * 3
    assert during == clean


@pytest.mark.parametrize("swap_after", ["resolution", "keyhost", "image", "mixer", "note"])
def test_a_song_delivers_and_checks_one_patch_while_the_manifest_is_replaced(
        reference, swap_after):
    """The manifest replaced at each boundary between two readers of the patch
    (each used to be a lookup of its own). Whichever it is, the device and all
    five readers get the patch the command resolved, whole and unmodified; the
    NEXT command reads the replacement, and sends and checks that."""
    first, second, replacement = two_patches(reference)
    clean = play(SAW_SONG)
    assert clean.rc == 0, clean.err
    assert attacks(clean) == one_patch(first["amp"][0])
    during = play_replaced(reference, replacement, swap_after)
    assert during.rc == 0, during.err
    assert attacks(during) == one_patch(first["amp"][0])
    assert all(g == first for r in READERS for g in during.given[r])
    after = play(SAW_SONG)
    assert after.rc == 0, after.err
    assert attacks(after) == one_patch(second["amp"][0])
    assert all(g == second for r in READERS for g in after.given[r])


# One lookup put back, by name, in each place that had its own: `main` as it
# is, with that one function no longer taking the command's registers. Every
# row is what the device and the readers then get when the manifest is replaced
# inside the command's first reading (1 = the patch resolved first, 2 = the
# replacement), and how many resolutions ran.
SEPARATE_LOOKUPS = {
    "key-writes": ("play_song", "song_writes", 2, dict(
        device=[1], keyhost=[2], image=[1], mixer=[1], note=[1], patch=[1])),
    "image-and-mixer": ("play_song", "build_commands", 2, dict(
        device=[2], keyhost=[1], image=[2], mixer=[2], note=[1], patch=[1])),
    "validation": ("play_song", "qualify", 2, dict(
        device=[1], keyhost=[1], image=[1], mixer=[1], note=[2], patch=[2])),
    "patch-validation": ("uart_host", "qualify", 2, dict(
        device=[1], keyhost=[1], image=[1], mixer=[1], note=[1], patch=[2])),
}


@pytest.mark.parametrize("lookup", sorted(SEPARATE_LOOKUPS))
def test_control_a_reader_that_resolves_for_itself_gets_a_patch_that_was_not_sent(
        reference, monkeypatch, lookup):
    """The defect, reinstated and kept red (docs/verification-rules.md rule 5).
    `validation` is the one #2414 measured: the board is sent the first patch,
    both release checks are given the second, and the command still exits 0.
    The resolution count shows the mutant ran; the moved columns are the ones
    `test_a_song_delivers_and_checks_one_patch_while_the_manifest_is_replaced`
    compares, so that test fails on every row here."""
    module, name, resolutions, moved = SEPARATE_LOOKUPS[lookup]
    owner = importlib.import_module(module)
    real = getattr(owner, name)

    def resolves_for_itself(*args, regs=None, **kwargs):
        assert regs is not None, f"{module}.{name} is no longer handed the command's registers"
        return real(*args, **kwargs)

    first, second, replacement = two_patches(reference)
    monkeypatch.setattr(owner, name, resolves_for_itself)
    before = reference.counts()
    during = play_replaced(reference, replacement, "resolution")
    assert during.rc == 0, during.err
    assert reads_since(reference, before)["definition"] == resolutions
    named = {first["amp"][0]: 1, second["amp"][0]: 2}
    got = {k: [named[a] for a in v] for k, v in attacks(during).items()}
    assert got == moved
    assert attacks(during) != one_patch(first["amp"][0])


@pytest.mark.parametrize("preset", ["m5a-saw", "m5a-pulse"])
def test_a_named_song_reads_the_reference_once_and_every_reader_gets_that_patch(
        reference, preset):
    """One resolution -- one reading of the manifest and one of the reference
    audio -- per named song, where KeyHost, the image, the mixer, the note
    check and the patch check each made their own. Not a cache: the same
    command again, and its dry run, each read the reference again."""
    whole = reference.sp.definition(preset)["registers"]
    song = ["--notes", "C4:1 E4:0.5 C4:0.5 R:1 G4:1", "--transpose", "3", "--preset", preset]
    before = reference.counts()
    p = play(["--port", "sim", *song])
    assert p.rc == 0, p.err
    assert reads_since(reference, before) == {"manifest": 1, "audio": 1, "definition": 1}
    # from the song text: C4 E4 G4 are MIDI 60 64 67, three semitones up, each once
    assert p.notes == [63, 67, 70]
    assert {r: len(p.given[r]) for r in READERS} == {
        "keyhost": 1, "image": 1, "mixer": 1, "note": 3, "patch": 1}
    assert all(g == whole for r in READERS for g in p.given[r])
    # and the device's image and mixer writes are those registers, every one
    sent = [tuple(w) for w in uh.voice_image_writes(None, whole) + uh.voice_mixer_writes(None, whole)]
    assert p.live[-len(sent):] == sent and len(p.live) == len(sent) + 2     # + R1's preamble
    # the stream check ran once, on the writes the device then executed, in order
    assert p.opened == 1 and p.events
    assert p.stream == [p.live + [e[1:] for e in p.events]]
    assert play(["--port", "sim", *song]).rc == 0
    assert reads_since(reference, before) == {"manifest": 2, "audio": 2, "definition": 2}
    dry = play(["--dry-run", *song])
    assert dry.rc == 0 and dry.opened == 0
    assert reads_since(reference, before) == {"manifest": 3, "audio": 3, "definition": 3}
    assert all(g == whole for r in READERS for g in dry.given[r])
    assert [len(dry.given[r]) for r in READERS] == [1, 1, 1, 3, 1]


def test_a_rendered_named_song_reads_the_reference_once(reference, tmp_path):
    """The third way a song command ends: `--render` plays the same writes
    through the model, and resolves nothing more. (~5 s: a 25 ms note and the
    render's own one-second tail.)"""
    before = reference.counts()
    p = play(["--notes", "C5:0.1", "--bpm", "240", "--preset", "m5a-saw",
              "--render", str(tmp_path / "song.wav")])
    assert p.rc == 0 and p.opened == 0, p.err
    assert "rendered" in p.out and (tmp_path / "song.wav").stat().st_size > 44
    assert reads_since(reference, before) == {"manifest": 1, "audio": 1, "definition": 1}
    assert [len(p.given[r]) for r in READERS] == [1, 1, 1, 1, 1]


def test_the_default_patch_reads_no_reference_and_every_reader_gets_it(reference):
    import voice_fx as vf
    whole = vf.VoiceFx.patch_regs()
    p = play(["--port", "sim", "--notes", "C4:1 E4:0.5 C4:0.5 R:1 G4:1", "--transpose", "3"])
    assert p.rc == 0, p.err
    assert reference.counts() == {"manifest": 0, "audio": 0, "definition": 0}
    assert p.notes == [63, 67, 70]
    assert [len(p.given[r]) for r in READERS] == [1, 1, 1, 3, 1]
    assert all(g == whole for r in READERS for g in p.given[r])
    assert p.stream == [p.live + [e[1:] for e in p.events]]


def test_a_damaged_reference_refuses_the_song_before_the_bridge_opens(reference):
    """Exit 2 with REFUSED on the one reading, nothing sent; and nothing is
    remembered -- repaired, the same command plays."""
    audio = reference.own_audio()
    good = audio.read_bytes()
    assert play(SAW_SONG).opened == 1           # control: an opened bridge is seen
    damaged = bytearray(good)
    damaged[len(damaged) // 2] ^= 0x01
    audio.write_bytes(bytes(damaged))
    before = reference.counts()
    p = play(SAW_SONG)
    assert p.rc == 2 and p.err.startswith("play_song: REFUSED -- ")
    assert "selected preset reference audio differs from frozen manifest" in p.err
    assert (p.opened, p.live, p.events) == (0, [], [])
    assert reads_since(reference, before) == {"manifest": 1, "audio": 1, "definition": 1}
    audio.write_bytes(good)
    again = play(SAW_SONG)
    assert (again.rc, again.opened) == (0, 1)


@pytest.mark.parametrize("preset, plays, refused", [
    # the edges of each patch's range (qualified_domain.playable_notes): the
    # default patch's sub-octave and detuned oscillators give MIDI 12..126,
    # the M5A presets' three unison oscillators the whole 0..127
    (None, ["--notes", "F9:1", "--transpose", "1"], ["--notes", "F9:1", "--transpose", "2"]),
    (None, ["--notes", "C#0:1", "--transpose", "-1"], ["--notes", "C#0:1", "--transpose", "-2"]),
    ("m5a-saw", ["--notes", "F#9:1", "--transpose", "1"], ["--notes", "F#9:1", "--transpose", "2"]),
    ("m5a-pulse", ["--notes", "C#-1:1", "--transpose", "-1"],
     ["--notes", "C#-1:1", "--transpose", "-2"]),
])
def test_a_transposed_note_out_of_range_refuses_before_the_bridge_opens(
        preset, plays, refused):
    qd = _release_domain()
    lo, hi = qd.playable_notes(uh.preset_regs(preset)["detune"])
    assert (lo, hi) == ((12, 126) if preset is None else (0, 127))
    named = ["--preset", preset] if preset else []
    ok = play(["--port", "sim", *plays, *named])
    assert (ok.rc, ok.opened) == (0, 1), ok.err
    assert ok.notes[0] in (lo, hi)              # the edge itself was the note checked
    p = play(["--port", "sim", *refused, *named])
    assert p.rc == 2 and p.err.startswith("play_song: REFUSED -- ")
    assert (p.opened, p.live, p.events) == (0, [], [])


# --- the command lists are the ones sent before #2414 ----------------------------

PATCHES = {"default": [], "m5a-saw": ["--preset", "m5a-saw"], "m5a-pulse": ["--preset", "m5a-pulse"]}


def capture_command_lists(path=PRE_CHANGE):
    """Write the command list each patch's song hands to `Bridge.run`, in full.
    This is how PRE_CHANGE was written, at the commit in its name (the one
    before #2414), with `argv` the song and image below:

        .venv/bin/python -c "import sys; sys.path.insert(0, 'fpga'); \\
            import test_play_song as t; t.capture_command_lists()"

    REFUSES on a tree that differs from its commit in anything but this test
    file and the capture: the file would name a commit that did not produce it."""
    root = str(ps.ROOT)
    dirty = subprocess.run(
        ["git", "status", "--porcelain", "--", ".", ":!fpga/test_play_song.py",
         ":!" + os.path.relpath(path, root)],
        cwd=root, check=True, capture_output=True, text=True).stdout
    if dirty:
        print(f"REFUSED: the tree differs from its commit:\n{dirty}", file=sys.stderr)
        raise SystemExit(exit_contract.REFUSED)
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, check=True,
                          capture_output=True, text=True).stdout.strip()
    argv = ["--notes", "C4:1 C4:0.5 R:0.5 G4:1 E5:2", "--bpm", "120", "--transpose", "-5",
            "--image", "r1"]
    lines = []
    for patch, named in PATCHES.items():
        p = play(["--port", "sim", *argv, *named])
        assert p.rc == 0 and len(p.commands) == 1, p.err
        rows = ",\n".join("   " + json.dumps(list(c)) for c in p.commands[0])
        lines.append(f'  {json.dumps(patch)}: [\n{rows}\n  ]')
    Path(path).write_text(
        '{\n "captured_at": %s,\n "argv": %s,\n "commands": {\n%s\n }\n}\n'
        % (json.dumps(head), json.dumps(argv), ",\n".join(lines)))


def pre_change():
    doc = json.loads(PRE_CHANGE.read_text())
    assert doc["captured_at"].startswith(PRE_CHANGE.stem.rsplit("_", 1)[1])
    return doc["argv"], {k: [tuple(c) for c in v] for k, v in doc["commands"].items()}


@pytest.mark.parametrize("patch", sorted(PATCHES))
def test_a_song_sends_the_command_list_it_sent_before_one_resolution(patch):
    """Unchanged inputs (the frozen reference itself, not a copy), the same
    song and image: the complete ordered command list -- every live write and
    every scheduled event with its frame -- is the one captured before #2414,
    and the device executes exactly it."""
    argv, lists = pre_change()
    want = lists[patch]
    p = play(["--port", "sim", *argv, *PATCHES[patch]])
    assert p.rc == 0, p.err
    assert p.commands == [want]
    assert p.live == [c[1:] for c in want if c[0] == "write"]
    events = [c[1:] for c in want if c[0] == "event"]
    assert len(p.events) == len(events) > 0
    # the device logs 16-bit frames: unwrapped against the due frame, with
    # schedule_unwrap's blind spot (a whole 2^16 late) closed by the exact
    # command list above
    frames = schedule_unwrap([e[0] for e in p.events], [e[0] for e in events], p.origin)
    assert [(f, *e[1:]) for f, e in zip(frames, p.events)] == events


def test_the_pre_change_command_lists_tell_the_patches_and_the_song_apart():
    """Controls on the comparison above: the three lists differ from each other
    (a song played with the wrong patch cannot match), and the same patch on
    another song does not match its list (the comparison is not vacuous)."""
    argv, lists = pre_change()
    assert set(lists) == set(PATCHES)
    assert len({tuple(v) for v in lists.values()}) == 3
    other = play(["--port", "sim", "--notes", "C4:1 D4:1", "--image", "r1"])
    assert other.rc == 0 and other.commands != [lists["default"]]
    # and only in its events: the patch writes of another song are the same
    live = [c for c in lists["default"] if c[0] == "write"]
    assert [c for c in other.commands[0] if c[0] == "write"] == live
