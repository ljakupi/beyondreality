import math
import wave
from array import array
from pathlib import Path

import pytest

from brstudio.errors import MediaProbeError
from brstudio.media.audio import peak_dbfs

SILENCE_DBFS = -120.0


def _wav(path: Path, samples: list[int], width: int = 2, channels: int = 1) -> Path:
    with wave.open(str(path), "wb") as out:
        out.setnchannels(channels)
        out.setsampwidth(width)
        out.setframerate(48_000)
        if width == 3:
            out.writeframes(b"".join(s.to_bytes(3, "little", signed=True) for s in samples))
        else:
            out.writeframes(array("h" if width == 2 else "i", samples).tobytes())
    return path


def test_peak_dbfs_of_a_half_scale_tone_is_minus_6_db(tmp_path: Path) -> None:
    path = _wav(tmp_path / "half.wav", [0, 16384, -16384, 8000])

    assert peak_dbfs(path) == pytest.approx(20 * math.log10(0.5), abs=0.01)


def test_peak_dbfs_of_a_full_scale_sample_is_0_db(tmp_path: Path) -> None:
    path = _wav(tmp_path / "full.wav", [0, 100, -32768, 50])

    assert peak_dbfs(path) == pytest.approx(0.0)


def test_peak_dbfs_reads_24_bit_audio(tmp_path: Path) -> None:
    path = _wav(tmp_path / "24.wav", [0, -(2**22), 2**21], width=3)

    assert peak_dbfs(path) == pytest.approx(20 * math.log10(0.5), abs=0.01)


def test_peak_dbfs_reads_32_bit_audio(tmp_path: Path) -> None:
    path = _wav(tmp_path / "32.wav", [0, 2**30, -5], width=4)

    assert peak_dbfs(path) == pytest.approx(20 * math.log10(0.5), abs=0.01)


def test_peak_dbfs_reads_8_bit_audio(tmp_path: Path) -> None:
    path = tmp_path / "8.wav"
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(1)
        out.setframerate(48_000)
        out.writeframes(bytes([128, 192, 64]))

    assert peak_dbfs(path) == pytest.approx(20 * math.log10(0.5), abs=0.01)


def test_peak_dbfs_of_silence_is_the_floor(tmp_path: Path) -> None:
    path = _wav(tmp_path / "silence.wav", [0, 0, 0])

    assert peak_dbfs(path) == SILENCE_DBFS


def test_peak_dbfs_refuses_a_file_that_isnt_wav(tmp_path: Path) -> None:
    path = tmp_path / "not.wav"
    path.write_bytes(b"not audio at all")

    with pytest.raises(MediaProbeError, match=r"not\.wav"):
        peak_dbfs(path)
