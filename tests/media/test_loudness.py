import json
from pathlib import Path

import pytest

from brstudio.contracts.music import MIN_LEVEL_DB
from brstudio.errors import MediaProbeError, MediaToolMissingError
from brstudio.media.loudness import measure_loudness, parse_loudnorm
from brstudio.providers.cache import ResponseCache
from brstudio.providers.fakes.media import MediaMaker


def _stderr(*, integrated: str = "-21.85", true_peak: str = "-18.06") -> bytes:
    report = {
        "input_i": integrated,
        "input_tp": true_peak,
        "input_lra": "0.00",
        "input_thresh": "-31.85",
        "output_i": "-14.02",
    }
    lines = [
        "size=N/A time=00:00:05.00 bitrate=N/A speed=29.4x",
        "[Parsed_loudnorm_0 @ 0x6000036d4b00] ",
        json.dumps(report, indent="\t"),
    ]
    return "\n".join(lines).encode()


def test_parse_loudnorm_reads_the_input_loudness_and_true_peak() -> None:
    loudness = parse_loudnorm(_stderr())

    assert (loudness.integrated_lufs, loudness.true_peak_dbtp) == (-21.85, -18.06)


def test_parse_loudnorm_floors_silence_at_the_lowest_level() -> None:
    loudness = parse_loudnorm(_stderr(integrated="-inf", true_peak="-inf"))

    assert (loudness.integrated_lufs, loudness.true_peak_dbtp) == (MIN_LEVEL_DB, MIN_LEVEL_DB)


@pytest.mark.parametrize(
    ("stderr", "problem"),
    [
        (b"no report at all", "no loudness report"),
        (_stderr(integrated="loud"), "input_i"),
        (b'[Parsed_loudnorm_0 @ 0x1] \n{"input_tp": "-1.0"}', "input_i"),
        (b"[Parsed_loudnorm_0 @ 0x1] \n[1, 2]", "no loudness report"),
    ],
)
def test_parse_loudnorm_refuses_output_without_a_report(stderr: bytes, problem: str) -> None:
    with pytest.raises(ValueError, match=problem):
        parse_loudnorm(stderr)


@pytest.mark.integration
async def test_measure_loudness_reads_a_real_tone(tmp_path: Path) -> None:
    tone = await MediaMaker(ResponseCache(tmp_path / "_cache")).tone(2.0, frequency_hz=330)

    loudness = await measure_loudness(tone.path)

    # A full-length sine at FFmpeg's default amplitude (1/8): about -18 dBFS peak, -22 LUFS.
    assert loudness.integrated_lufs == pytest.approx(-21.9, abs=0.5)
    assert loudness.true_peak_dbtp == pytest.approx(-18.1, abs=0.5)


@pytest.mark.integration
async def test_measure_loudness_refuses_a_file_that_isnt_audio(tmp_path: Path) -> None:
    junk = tmp_path / "junk.wav"
    junk.write_bytes(b"not audio")

    with pytest.raises(MediaProbeError, match=r"junk\.wav"):
        await measure_loudness(junk)


async def test_measure_loudness_without_ffmpeg_says_how_to_install_it(tmp_path: Path) -> None:
    with pytest.raises(MediaToolMissingError, match="install FFmpeg"):
        await measure_loudness(tmp_path / "bed.wav", ffmpeg=str(tmp_path / "no-ffmpeg"))
