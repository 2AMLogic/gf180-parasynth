"""Pin the host load for every fpga/ test (#584).

`midi_session.main(["--port", "sim", ...])` REFUSES on an overloaded host, so any
test that reaches it would otherwise depend on the real load of whatever machine
runs it: on a 4-CPU CI runner at load 5.5 six existing tests returned rc 2 before
reaching the code they test.  A test that needs a loaded host overrides this with
its own monkeypatch (function-scoped fixtures run before the test body).
"""
import os

import pytest


@pytest.fixture(autouse=True)
def _quiet_host(monkeypatch):
    monkeypatch.setattr(os, "getloadavg", lambda: (0.0, 0.0, 0.0))
    monkeypatch.setattr(os, "cpu_count", lambda: 8)


class FrozenReference:
    """The frozen M5A reference as a test may replace or damage it, with every
    reading of it counted (#2411).

    `manifest` is a copy of the frozen manifest in tmp_path, bound as
    `mono_m5a_score.MANIFEST`, naming the reference audio by absolute path --
    the checkout's own files are only ever read. `counts()` is how many times
    the manifest and the audio were OPENED and how many times
    `selected_preset.definition` ran, since the fixture was built.

    The count is taken at `io.open` and `builtins.open`, the two names every
    `Path.read_bytes`, `Path.read_text` and `open()` goes through, so a reader
    that changes how it reads a file is still counted
    (`test_the_reference_counter_sees_every_way_of_opening_a_file`). It does
    not see `os.open` or an mmap, which nothing on the preset path uses.
    """

    def __init__(self, tmp_path, monkeypatch):
        import builtins
        import io
        import json
        import selected_preset
        self._json, self._os, self._tmp = json, os, tmp_path
        self.sp = selected_preset
        frozen = selected_preset.score.MANIFEST
        self.frozen_bytes = frozen.read_bytes()
        self.doc = json.loads(self.frozen_bytes)
        self.audio = frozen.parent / self.doc["audio"]["file"]
        self.doc["audio"]["file"] = str(self.audio)
        self.manifest = tmp_path / "manifest.json"
        self.manifest.write_bytes(self.encoded())
        monkeypatch.setattr(selected_preset.score, "MANIFEST", self.manifest)
        self._opened = {"manifest": 0, "audio": 0}
        self._definitions = 0
        self.after_open = []          # callables (what, nth), run after each counted open
        real_open, real_definition = io.open, selected_preset.definition

        def counting_open(file, *args, **kwargs):
            handle = real_open(file, *args, **kwargs)
            what = self._which(file)
            if what:
                self._opened[what] += 1
                for hook in list(self.after_open):
                    hook(what, self._opened[what])
            return handle

        def counting_definition(name):
            self._definitions += 1
            return real_definition(name)

        monkeypatch.setattr(io, "open", counting_open)
        monkeypatch.setattr(builtins, "open", counting_open)
        monkeypatch.setattr(selected_preset, "definition", counting_definition)

    def _which(self, file):
        if not isinstance(file, (str, bytes, os.PathLike)):
            return None                                  # a file descriptor
        name = os.path.realpath(os.fsdecode(file))
        for what, path in (("manifest", self.manifest), ("audio", self.audio)):
            if name == os.path.realpath(path):
                return what
        return None

    def counts(self) -> dict:
        return {**self._opened, "definition": self._definitions}

    def encoded(self, doc=None) -> bytes:
        return self._json.dumps(self.doc if doc is None else doc).encode()

    def with_attack_ms(self, ms) -> bytes:
        """The manifest's bytes with the first measured attack set to `ms`: a
        different, still valid patch (AMP attack is register 0x10)."""
        doc = self._json.loads(self.encoded())
        doc["timeline"]["segments"][0]["measurements"][0]["envelope"]["attack_10_90_ms"] = ms
        return self.encoded(doc)

    def replace_manifest(self, data: bytes) -> None:
        """Atomically, as a writer that renames into place does: a reader that
        already holds the file open keeps the bytes it opened."""
        incoming = self._tmp / "manifest.incoming"
        incoming.write_bytes(data)
        incoming.replace(self.manifest)

    def replace_manifest_once_after(self, what: str, data: bytes) -> None:
        """Replace the manifest right after the FIRST open of `what`
        ("manifest" or "audio") from now on, and never again."""
        def hook(opened, _nth):
            if opened == what:
                self.after_open.remove(hook)
                self.replace_manifest(data)
        self.after_open.append(hook)

    def own_audio(self):
        """Give the manifest an audio file of its own in tmp_path (a copy of
        the reference), so a test can damage it. Returns its path."""
        import shutil
        copy = self._tmp / "reference.wav"
        shutil.copyfile(self.audio, copy)
        self.audio = copy
        self.doc["audio"]["file"] = str(copy)
        self.replace_manifest(self.encoded())
        return copy


@pytest.fixture
def reference(tmp_path, monkeypatch):
    return FrozenReference(tmp_path, monkeypatch)
