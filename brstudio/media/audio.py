"""Audio measurements a gate relies on, read straight from PCM WAV with the standard library.

A sample at full scale means the audio clipped, or is about to: the narration gate wants
headroom below 0 dBFS. Reading the samples ourselves keeps the check exact and FFmpeg-free.
"""

import math
import sys
import wave
from array import array
from pathlib import Path

from brstudio.contracts.narration import MIN_PEAK_DBFS
from brstudio.errors import MediaProbeError

# array typecodes for signed samples of each byte width ("i" is 32-bit on every platform we run).
_TYPECODES = {2: "h", 4: "i"}


def peak_dbfs(path: Path) -> float:
    """The highest sample level of a PCM WAV file in dBFS (0 is full scale).

    Silence gives MIN_PEAK_DBFS. Raises MediaProbeError for a file that isn't PCM WAV.
    """
    try:
        with wave.open(str(path), "rb") as audio:
            width = audio.getsampwidth()
            frames = audio.readframes(audio.getnframes())
    except (wave.Error, EOFError) as error:
        raise MediaProbeError(f"{path} isn't PCM WAV: {error}") from error
    peak = _peak_fraction(frames, width)
    if peak <= 0:
        return MIN_PEAK_DBFS
    return max(MIN_PEAK_DBFS, min(0.0, 20 * math.log10(peak)))


def _peak_fraction(frames: bytes, width: int) -> float:
    """The largest sample magnitude as a fraction of full scale."""
    if width == 1:  # 8-bit WAV is unsigned, centred on 128
        return max((abs(b - 128) for b in frames), default=0) / 128
    if width == 3:
        frames = _widen_24_bit(frames)
        width = 4
    typecode = _TYPECODES.get(width)
    if typecode is None:
        raise MediaProbeError(f"{width * 8}-bit samples aren't supported")
    samples = array(typecode, frames)
    if sys.byteorder == "big":  # WAV is little-endian
        samples.byteswap()
    if not samples:
        return 0.0
    full_scale = 1 << (width * 8 - 1)
    highest: int = max(samples)
    lowest: int = min(samples)
    return max(highest, -lowest) / full_scale


def _widen_24_bit(frames: bytes) -> bytes:
    """24-bit little-endian samples as 32-bit ones, by adding a zero low byte to each."""
    widened = bytearray(len(frames) // 3 * 4)
    for byte in range(3):
        widened[byte + 1 :: 4] = frames[byte::3]
    return bytes(widened)
