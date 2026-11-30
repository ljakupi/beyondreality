from pathlib import Path

import pytest

from brstudio.errors import UnusableInputError
from brstudio.hashing import sha256_hex
from brstudio.providers.elevenlabs.audio import load_wav, read_wav_info
from tests.providers.elevenlabs.samples import silent_wav, with_data_size


def test_elevenlabs_read_wav_info_reads_rate_channels_and_length() -> None:
    info = read_wav_info(silent_wav(0.5))

    assert (info.sample_rate_hz, info.channels, info.bits_per_sample) == (48_000, 1, 16)
    assert info.duration_s == pytest.approx(0.5)


def test_elevenlabs_read_wav_info_reads_an_8_bit_file() -> None:
    info = read_wav_info(silent_wav(2.0, rate_hz=8_000, sample_bytes=1))

    assert info.duration_s == pytest.approx(2.0)


@pytest.mark.parametrize("placeholder", [0, 0xFFFFFFFF])
def test_elevenlabs_read_wav_info_takes_a_streamed_data_size_to_the_end(placeholder: int) -> None:
    info = read_wav_info(with_data_size(silent_wav(0.25), placeholder))

    assert info.duration_s == pytest.approx(0.25)


def test_elevenlabs_read_wav_info_refuses_a_truncated_file() -> None:
    wav = silent_wav(0.25)

    with pytest.raises(ValueError, match="only"):
        read_wav_info(wav[:-100])


@pytest.mark.parametrize(
    ("data", "problem"),
    [
        (b"ID3\x04 an mp3", "not a RIFF/WAVE"),
        (b"RIFF\x04\x00\x00\x00WAVE", "no data chunk"),
        (b"RIFF\x0c\x00\x00\x00WAVEdata\x00\x00\x00\x00", "before the fmt"),
    ],
)
def test_elevenlabs_read_wav_info_refuses_what_isnt_wav(data: bytes, problem: str) -> None:
    with pytest.raises(ValueError, match=problem):
        read_wav_info(data)


def test_elevenlabs_read_wav_info_refuses_a_compressed_format() -> None:
    wav = bytearray(silent_wav(0.1))
    wav[20:22] = (2).to_bytes(2, "little")  # ADPCM

    with pytest.raises(ValueError, match="isn't PCM"):
        read_wav_info(bytes(wav))


def test_elevenlabs_load_wav_reads_bytes_hash_and_header(tmp_path: Path) -> None:
    path = tmp_path / "a.wav"
    path.write_bytes(silent_wav(1.0))

    wav = load_wav(path)

    assert wav.sha256 == sha256_hex(path.read_bytes())
    assert wav.info.duration_s == pytest.approx(1.0)


@pytest.mark.parametrize(
    ("content", "problem"), [(None, "can't read"), (b"not audio", "not usable WAV")]
)
def test_elevenlabs_load_wav_refuses_unusable_audio(
    tmp_path: Path, content: bytes | None, problem: str
) -> None:
    path = tmp_path / "a.wav"
    if content is not None:
        path.write_bytes(content)

    with pytest.raises(UnusableInputError, match=problem):
        load_wav(path)


def test_elevenlabs_load_wav_refuses_empty_audio(tmp_path: Path) -> None:
    path = tmp_path / "a.wav"
    path.write_bytes(silent_wav(0.0))

    with pytest.raises(UnusableInputError, match="empty"):
        load_wav(path)
