import json
import shutil
import subprocess
from pathlib import Path

import pytest

from brstudio.errors import FakeProviderError
from brstudio.providers.cache import ResponseCache
from brstudio.providers.fakes.media import FFmpegTools, MediaMaker, clip_frames

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg is not installed"),
]


def probe(path: Path) -> dict[str, object]:
    """ffprobe's view of a file's first stream and its format."""
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)],
        check=True,
        capture_output=True,
    )
    data: dict[str, object] = json.loads(out.stdout)
    return data


def _stream(path: Path) -> dict[str, str | int]:
    streams = probe(path)["streams"]
    assert isinstance(streams, list)
    stream: dict[str, str | int] = streams[0]
    return stream


def _duration(path: Path) -> float:
    fmt = probe(path)["format"]
    assert isinstance(fmt, dict)
    return float(fmt["duration"])


@pytest.fixture
def maker(tmp_path: Path) -> MediaMaker:
    return MediaMaker(ResponseCache(tmp_path / "_cache"))


async def test_media_maker_clip_is_1080p30_with_the_requested_duration(maker: MediaMaker) -> None:
    media = await maker.clip(4.0)

    stream = _stream(media.path)
    assert (stream["codec_type"], stream["width"], stream["height"]) == ("video", 1920, 1080)
    assert stream["r_frame_rate"] == "30/1"
    assert _duration(media.path) == pytest.approx(4.0, abs=1 / 30)


async def test_media_maker_tone_is_48khz_audio_of_the_requested_length(maker: MediaMaker) -> None:
    media = await maker.tone(2.5, frequency_hz=440)

    stream = _stream(media.path)
    assert (stream["codec_type"], stream["sample_rate"]) == ("audio", "48000")
    assert _duration(media.path) == pytest.approx(2.5, abs=0.01)


async def test_media_maker_still_is_a_png_of_the_requested_size(maker: MediaMaker) -> None:
    media = await maker.still(640, 360, color="0x336699")

    stream = _stream(media.path)
    assert (stream["codec_name"], stream["width"], stream["height"]) == ("png", 640, 360)


async def test_media_maker_files_land_in_the_cache_under_their_hash(
    maker: MediaMaker, tmp_path: Path
) -> None:
    media = await maker.tone(1.0, frequency_hz=220)

    assert media.path == tmp_path / "_cache" / "blobs" / media.sha256[:2] / media.sha256


async def test_media_maker_is_deterministic(maker: MediaMaker) -> None:
    first = [
        await maker.clip(1.0),
        await maker.tone(1.0, 220),
        await maker.still(64, 64, "0x112233"),
    ]
    again = [
        await maker.clip(1.0),
        await maker.tone(1.0, 220),
        await maker.still(64, 64, "0x112233"),
    ]

    assert [m.sha256 for m in first] == [m.sha256 for m in again]


async def test_media_maker_duration_reads_a_file(maker: MediaMaker) -> None:
    media = await maker.tone(3.0, frequency_hz=220)

    assert await maker.duration_s(media.path) == pytest.approx(3.0, abs=0.01)


async def test_media_maker_reports_a_failed_ffmpeg_run(tmp_path: Path) -> None:
    broken = MediaMaker(ResponseCache(tmp_path), FFmpegTools(ffmpeg="false", ffprobe="false"))

    with pytest.raises(FakeProviderError, match="exit code 1"):
        await broken.tone(1.0, frequency_hz=220)


async def test_media_maker_reports_a_missing_ffmpeg(tmp_path: Path) -> None:
    missing = MediaMaker(ResponseCache(tmp_path), FFmpegTools(ffmpeg="no-such-ffmpeg-xyz"))

    with pytest.raises(FakeProviderError, match="not found"):
        await missing.tone(1.0, frequency_hz=220)


@pytest.mark.parametrize(("duration", "frames"), [(0.01, 1), (1.0, 30), (1.02, 31), (4.0, 120)])
def test_clip_frames_rounds_up_to_whole_frames(duration: float, frames: int) -> None:
    assert clip_frames(duration) == frames
