"""Small WAV helpers for build.py: mix layers/sequences of 16-bit PCM WAVs into one file (stdlib only).

BO3 plays one alias per weapon event (fire, reload, raise). Rust layers its gunshot (body + mech + tail) and
plays reload parts on animation events, so build.py pre-mixes them: one file per gunshot variant, and one
reload file timed to the notetracks of the stock anim we borrow.
"""
from __future__ import annotations

import array
import wave
from pathlib import Path

RATE = 48000  # the BO3 linker rejects anything but 48 kHz


def load(path) -> tuple[array.array, int]:
    """-> (samples as float-ish int array, channels). Only 16-bit PCM; resampled to RATE if needed (nearest)."""
    with wave.open(str(path), "rb") as w:
        if w.getsampwidth() != 2:
            raise ValueError(f"{path}: only 16-bit PCM supported")
        ch, sr, n = w.getnchannels(), w.getframerate(), w.getnframes()
        data = array.array("h", w.readframes(n))
    if sr != RATE:
        data = resample(data, ch, sr, RATE)
    return data, ch


def resample(data: array.array, ch: int, src: int, dst: int) -> array.array:
    try:
        import audioop  # stdlib up to Python 3.12
        out, _ = audioop.ratecv(data.tobytes(), 2, ch, src, dst, None)
        return array.array("h", out)
    except ImportError:
        frames = len(data) // ch
        n = int(frames * dst / src)
        out = array.array("h", bytes(n * ch * 2))
        for i in range(n):
            x = i * src / dst
            j = min(int(x), frames - 1); k = min(j + 1, frames - 1); f = x - j
            for c in range(ch):
                out[i * ch + c] = int(data[j * ch + c] * (1 - f) + data[k * ch + c] * f)
        return out


def to_channels(data: array.array, ch: int, want: int) -> array.array:
    if ch == want:
        return data
    if ch == 1 and want == 2:
        out = array.array("h", bytes(len(data) * 4))
        out[0::2] = data; out[1::2] = data
        return out
    if ch == 2 and want == 1:
        return array.array("h", ((data[i] + data[i + 1]) // 2 for i in range(0, len(data) - 1, 2)))
    raise ValueError("unsupported channel layout")


def mix(layers: list[tuple[Path, float, float]], out: Path, channels: int = 2, tail_s: float = 0.0) -> float:
    """layers: (wav, start seconds, gain). Writes a 16-bit WAV at RATE; returns its length in seconds."""
    tracks = []
    for p, start, gain in layers:
        d, ch = load(p)
        tracks.append((to_channels(d, ch, channels), int(start * RATE) * channels, gain))
    length = max(off + len(d) for d, off, _ in tracks) + int(tail_s * RATE) * channels
    acc = [0.0] * length
    for d, off, gain in tracks:
        for i, s in enumerate(d):
            acc[off + i] += s * gain
    peak = max(1.0, max(abs(x) for x in acc))
    norm = 32000.0 / peak if peak > 32000 else 1.0
    pcm = array.array("h", (int(x * norm) for x in acc))
    out.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out), "wb") as w:
        w.setnchannels(channels); w.setsampwidth(2); w.setframerate(RATE)
        w.writeframes(pcm.tobytes())
    return length / channels / RATE
