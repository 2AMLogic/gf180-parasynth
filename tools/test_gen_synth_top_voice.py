#!/usr/bin/env python3
"""tools/gen_synth_top_voice.py's controls (issue #1049).

rtl-sketch/synth_top_voice.v is THE VOICE ALONE as a top, derived from synth_top.v so
that synth_top.v -- a compiled source of the Arty image, bound to its bytes by the
published verification -- stays untouched. The generator's --check is what keeps the
two from drifting. These are the inputs that defeat a weaker version of each guard
(docs/verification-rules.md rule 8):

  --check      synth_top.v edited and the voice top not regenerated: 1, never 0
  anchors      a renamed or doubled drum-section marker: REFUSED, never a
               best-effort top (str.replace would silently take the first)
  the claim    every synth_top.v line outside the drum section is in the generated
               text; no drum module is instantiated; both controls are present
  the lists    config.mk's VOICE_ONLY file list and the bench's VOICE_ONLY_SRCS agree,
               and the voice top is NOT in SRCS -- or the Arty image would compile
               it, or the bench would simulate a design other than the one measured
"""
from __future__ import annotations

import ast
from collections import Counter
import os
from pathlib import Path
import re
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gen_synth_top_voice as gen  # noqa: E402

ROOT = Path(gen.ROOT)


def _captured(fn, *a, **k):
    import io, contextlib
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = fn(*a, **k)
    return rc, buf.getvalue()


def test_check_passes_on_the_committed_file():
    assert gen.main(["--check"]) == 0


def test_generate_is_the_committed_file():
    assert gen.generate(gen.SOURCE.read_text()) == gen.TARGET.read_text()


def test_a_stale_copy_is_reported_not_regenerated(tmp_path, monkeypatch):
    source, target = tmp_path / "synth_top.v", tmp_path / "synth_top_voice.v"
    source.write_text(gen.SOURCE.read_text().replace("    parameter GO_CYCLE = 8,",
                                                      "    parameter GO_CYCLE = 9,"))
    target.write_text(gen.TARGET.read_text())
    monkeypatch.setattr(gen, "SOURCE", source)
    monkeypatch.setattr(gen, "TARGET", target)
    rc, out = _captured(gen.main, ["--check"])
    assert rc == 1 and "STALE" in out, out
    assert target.read_text() == gen.TARGET.read_text(), "--check must not write"


@pytest.mark.parametrize("mangle", [
    lambda s: s.replace(gen.DRUMS_BEGIN, "    // ---- the kit"),
    lambda s: s.replace(gen.CONTROLS_BEGIN, "    // ---- two controls"),
    lambda s: s.replace("module synth_top #(\n", "module chip #(\n"),
    lambda s: s.replace(gen.SAMPLE_DECL, "    wire signed [15:0] sample_core;\n"),
], ids=["drum-marker", "controls-marker", "module", "sample-declaration-gone"])
def test_a_moved_anchor_is_refused(mangle):
    with pytest.raises(ValueError, match="exactly one"):
        gen.generate(mangle(gen.SOURCE.read_text()))


@pytest.mark.parametrize("anchor", [gen.DRUMS_BEGIN, gen.SAMPLE_DECL, "module synth_top #(\n"])
def test_a_doubled_anchor_is_refused(anchor):
    # str.replace() takes every occurrence; a second drum section would be
    # transformed too, or a second sample wire renamed under the control.
    text = gen.SOURCE.read_text()
    with pytest.raises(ValueError, match="found 2"):
        gen.generate(text + anchor)


def test_the_shared_text_is_synth_top_byte_for_byte():
    """The voice top is exactly: a new header, synth_top.v outside its drum section with
    three renamed lines, the no-drums block in the drum section's place, and the sample
    control before I2S. Nothing else -- so a hand edit to either file is seen."""
    source, text = gen.SOURCE.read_text(), gen.generate(gen.SOURCE.read_text())
    begin, controls = source.index(gen.DRUMS_BEGIN), source.index(gen.CONTROLS_BEGIN)
    header_end = source.index("`default_nettype none\n")

    def renamed(ln):
        if ln == gen.SAMPLE_DECL:
            return gen.SAMPLE_CORE_DECL
        return ln.replace("module synth_top #(\n", "module synth_top_voice #(\n") \
                   .replace(gen.SAMPLE_PORT, gen.SAMPLE_CORE_PORT)
    expected = Counter()
    pos = 0
    for ln in source.splitlines(keepends=True):
        if pos >= header_end and not begin <= pos < controls:
            expected[renamed(ln)] += 1
        pos += len(ln)
    i2s = text.index(gen.I2S_BEGIN)
    for piece in (gen.NO_DRUMS, gen.SAMPLE_CONTROL, gen.HEADER):
        expected += Counter(piece.splitlines(keepends=True))
    assert Counter(text.splitlines(keepends=True)) == expected
    assert "drum_regs #" not in text and "drum_kit #" not in text
    for control in ("INJECT_BUG_DRUM_READY_STALL", "INJECT_BUG_VOICE_SILENT", "assign drum_done = 1'b1;",
                    "wire signed [15:0] sample = sample_core;"):
        assert control in text, control


def _lists():
    tree = ast.parse((ROOT / "rtl-sketch/verify_synth_top.py").read_text())
    consts = {t.id: ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
              for t in node.targets if isinstance(t, ast.Name) and t.id in ("SRCS", "VOICE_ONLY_SRCS")}
    config = (ROOT / "pnr/orfs/synth_top/config.mk").read_text()
    block = config[config.index("ifeq ($(VOICE_ONLY),1)"):config.index("endif", config.index("ifeq ($(VOICE_ONLY),1)"))]
    files = re.search(r"VERILOG_FILES\s*=\s*(.*)", block).group(1)
    return (consts["SRCS"], consts["VOICE_ONLY_SRCS"],
            [os.path.basename(f) for f in files.split()], re.search(r"DESIGN_NAME\s*=\s*(\w+)", block).group(1))


def test_the_voice_top_is_not_an_arty_compiled_source():
    srcs, voice, _, top = _lists()
    assert "synth_top_voice.v" not in srcs, "fpga/build_arty.py compiles SRCS and binds its bytes"
    assert voice[0] == "synth_top_voice.v" and top == "synth_top_voice"
    drums = {"drum_regs.v", "drum_kit.v", "drum_dp.v", "modal_dp.v"}
    assert not drums & set(voice)
    assert set(voice) == (set(srcs) - drums) - {"synth_top.v"} | {"synth_top_voice.v"}


def test_config_mk_and_the_bench_list_the_same_voice_sources():
    _, voice, config_files, _ = _lists()
    assert set(config_files) == set(voice) and len(config_files) == len(voice)
    assert all(f.endswith(".v") for f in config_files)
