"""WAV headers: the sample rate, format and length of a narration file, read without FFmpeg.

The speech adapter checks that ElevenLabs sent 48 kHz WAV, and the aligner needs the audio's
length to estimate its cost before the call. Both read the RIFF header here. A streamed WAV may
carry a placeholder data size (0 or 0xFFFFFFFF); then the data runs to the end of the file.
"""

import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from brstudio.errors import UnusableInputError
from brstudio.hashing import sha256_hex

PCM: Final = 1
IEEE_FLOAT: Final = 3
EXTENSIBLE: Final = 0xFFFE
_FORMATS: Final = frozenset({PCM, IEEE_FLOAT, EXTENSIBLE})
_UNKNOWN_SIZES: Final = frozenset({0, 0xFFFFFFFF})
_FMT_BYTES: Final = 16


@dataclass(frozen=True, slots=True)
class WavInfo:
    """What a WAV header says about its audio."""

    sample_rate_hz: int
    channels: int
    bits_per_sample: int
    data_bytes: int

    @property
    def duration_s(self) -> float:
        """The audio's length in seconds, from the size of its sample data."""
        frame = self.channels * (self.bits_per_sample // 8)
        return self.data_bytes / (self.sample_rate_hz * frame)


@dataclass(frozen=True, slots=True)
class WavFile:
    """A WAV file read from disk, with its SHA-256 and header."""

    path: Path
    data: bytes
    sha256: str
    info: WavInfo


def read_wav_info(data: bytes) -> WavInfo:
    """The header of the WAV file in `data`. Raises ValueError saying what's wrong with it."""
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise ValueError("not a RIFF/WAVE file")
    fmt: tuple[int, int, int] | None = None
    offset = 12
    while offset + 8 <= len(data):
        chunk_id = data[offset : offset + 4]
        size = int.from_bytes(data[offset + 4 : offset + 8], "little")
        body = offset + 8
        if chunk_id == b"fmt ":
            fmt = _format(data, body, size)
        elif chunk_id == b"data":
            if fmt is None:
                raise ValueError("the data chunk comes before the fmt chunk")
            return WavInfo(*fmt, data_bytes=_data_bytes(size, len(data) - body))
        offset = body + size + (size & 1)  # chunks are padded to an even size
    raise ValueError("no data chunk")


def _format(data: bytes, body: int, size: int) -> tuple[int, int, int]:
    """(sample rate, channels, bits per sample) from a fmt chunk."""
    if size < _FMT_BYTES or body + _FMT_BYTES > len(data):
        raise ValueError("the fmt chunk is too short")
    audio_format, channels, rate, _, _, bits = struct.unpack_from("<HHIIHH", data, body)
    if audio_format not in _FORMATS:
        raise ValueError(f"audio format {audio_format:#06x} isn't PCM or float")
    if channels < 1 or rate < 1 or bits < 8 or bits % 8:
        raise ValueError(f"impossible fmt: {channels} channels, {rate} Hz, {bits} bits")
    return rate, channels, bits


def _data_bytes(size: int, available: int) -> int:
    if size in _UNKNOWN_SIZES:
        return available
    if size > available:
        raise ValueError(f"the data chunk says {size} bytes, but only {available} follow")
    return size


def load_wav(path: Path) -> WavFile:
    """Read a WAV file to send. Raises UnusableInputError if it can't be read or isn't WAV."""
    try:
        data = path.read_bytes()
    except OSError as error:
        raise UnusableInputError(f"{path}: can't read the audio: {error.strerror}") from error
    try:
        info = read_wav_info(data)
    except ValueError as error:
        raise UnusableInputError(f"{path}: not usable WAV audio: {error}") from error
    if info.data_bytes == 0:
        raise UnusableInputError(f"{path}: the audio is empty")
    return WavFile(path, data, sha256_hex(data), info)
