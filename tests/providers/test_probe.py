import json
import shutil
import subprocess
from pathlib import Path

import pytest

from brstudio.errors import MediaProbeError
from brstudio.providers.probe import FFprobe, MediaInfo, parse_probe

_HAS_FFMPEG = shutil.which("ffmpeg") is not None


def _out(streams: list[dict[str, object]], duration: object = None) -> bytes:
    return json.dumps({"streams": streams, "format": {"duration": duration}}).encode()


def test_parse_probe_reads_size_and_length() -> None:
    out = _out([{"width": 1280, "height": 720}], "5.041667")

    assert parse_probe(out) == MediaInfo(1280, 720, 5.041667)


@pytest.mark.parametrize("duration", [None, "N/A", "0", "nan"])
def test_parse_probe_has_no_length_for_a_still(duration: object) -> None:
    assert parse_probe(_out([{"width": 2, "height": 2}], duration)).duration_s is None


@pytest.mark.parametrize(
    ("out", "problem"),
    [
        (b"not json", "Expecting value"),
        (b"[]", "isn't a JSON object"),
        (_out([]), "no picture in it"),
        (_out([{"width": 0, "height": 720}]), "no picture size"),
        (_out([{"width": 9}]), "no picture size"),
    ],
)
def test_parse_probe_refuses_output_without_a_picture(out: bytes, problem: str) -> None:
    with pytest.raises(ValueError, match=problem):
        parse_probe(out)


async def test_ffprobe_missing_executable_says_how_to_fix_it(tmp_path: Path) -> None:
    with pytest.raises(MediaProbeError, match="install FFmpeg"):
        await FFprobe("no-such-ffprobe-here").probe(tmp_path / "x.mp4")


def _ffmpeg(*args: str) -> None:
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", *args], check=True)


@pytest.mark.integration
@pytest.mark.skipif(not _HAS_FFMPEG, reason="FFmpeg is not installed")
async def test_ffprobe_reads_a_real_still_and_clip(tmp_path: Path) -> None:
    still, clip = tmp_path / "still.png", tmp_path / "clip.mp4"
    _ffmpeg("-f", "lavfi", "-i", "color=c=blue:size=64x36", "-frames:v", "1", str(still))
    _ffmpeg("-f", "lavfi", "-i", "testsrc2=size=64x36:rate=10", "-frames:v", "20", str(clip))

    image, video = await FFprobe().probe(still), await FFprobe().probe(clip)

    assert (image.width, image.height, image.duration_s) == (64, 36, None)
    assert (video.width, video.height) == (64, 36)
    assert video.duration_s == pytest.approx(2.0)


@pytest.mark.integration
@pytest.mark.skipif(not _HAS_FFMPEG, reason="FFmpeg is not installed")
async def test_ffprobe_refuses_a_file_that_is_not_media(tmp_path: Path) -> None:
    junk = tmp_path / "junk.mp4"
    junk.write_bytes(b"not a video")

    with pytest.raises(MediaProbeError, match="ffprobe"):
        await FFprobe().probe(junk)
