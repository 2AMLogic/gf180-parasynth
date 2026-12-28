"""Publish I2S evidence and bind its digest to the bytes the writer supplied."""
from __future__ import annotations

import hashlib
import io
from pathlib import Path
from tempfile import TemporaryDirectory


def publish_bytes(path, payload: bytes) -> str:
    path = Path(path)
    digest = hashlib.sha256(payload).hexdigest()
    path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=f".{path.name}.", dir=path.parent) as temp:
        staged = Path(temp) / "artifact"
        staged.write_bytes(payload)
        staged.replace(path)
    return digest


def publish_wav(path, sample_rate: int, pcm) -> str:
    from scipy.io import wavfile

    encoded = io.BytesIO()
    wavfile.write(encoded, sample_rate, pcm)
    return publish_bytes(path, encoded.getvalue())
