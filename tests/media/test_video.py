import json
from pathlib import Path

import pytest

from brstudio.errors import MediaProbeError, MediaToolMissingError
from brstudio.media.video import parse_clip_probe, parse_render_probe, probe_clip, probe_render
from brstudio.providers.cache import ResponseCache
from brstudio.providers.fakes.media import MediaMaker


def _probe_json(
    *, width: int = 1280, height: int = 720, rate: str = "24/1", duration: str = "5.0"
) -> bytes:
    stream = {"width": width, "height": height, "avg_frame_rate": rate, "r_frame_rate": rate}
    return json.dumps({"streams": [stream], "format": {"duration": duration}}).encode()


def test_parse_clip_probe_reads_size_rate_and_length() -> None:
    spec = parse_clip_probe(_probe_json(rate="30000/1001", duration="4.004"))

    assert (spec.resolution.width, spec.resolution.height) == (1280, 720)
    assert spec.fps == pytest.approx(29.97, abs=0.01)
    assert spec.duration_s == pytest.approx(4.004)


def test_parse_clip_probe_falls_back_to_the_nominal_rate() -> None:
    data = json.loads(_probe_json())
    data["streams"][0]["avg_frame_rate"] = "0/0"

    assert parse_clip_probe(json.dumps(data).encode()).fps == 24


@pytest.mark.parametrize(
    ("data", "problem"),
    [
        (b'{"streams": [], "format": {"duration": "5"}}', "no picture"),
        (_probe_json(rate="0/0"), "frame rate"),
        (_probe_json(duration="N/A"), "length"),
        (b"[]", "JSON object"),
    ],
)
def test_parse_clip_probe_refuses_output_without_a_clip(data: bytes, problem: str) -> None:
    with pytest.raises(ValueError, match=problem):
        parse_clip_probe(data)


@pytest.mark.integration
async def test_probe_clip_reads_a_real_clip(tmp_path: Path) -> None:
    clip = await MediaMaker(ResponseCache(tmp_path / "_cache")).clip(2.0)

    spec = await probe_clip(clip.path)

    assert (spec.resolution.width, spec.resolution.height, spec.fps) == (1920, 1080, 30)
    assert spec.duration_s == pytest.approx(2.0, abs=0.01)


@pytest.mark.integration
async def test_probe_clip_refuses_a_file_that_isnt_video(tmp_path: Path) -> None:
    path = tmp_path / "notes.txt"
    path.write_text("not a clip")

    with pytest.raises(MediaProbeError, match=r"notes\.txt"):
        await probe_clip(path)


async def test_probe_clip_says_when_ffprobe_is_missing(tmp_path: Path) -> None:
    with pytest.raises(MediaToolMissingError, match="install FFmpeg"):
        await probe_clip(tmp_path / "x.mp4", ffprobe="no-such-ffprobe-here")


def _render_json(
    *,
    video: bool = True,
    audio: bool = True,
    sample_rate: str = "48000",
    video_duration: str = "4.9",
) -> bytes:
    streams: list[dict[str, object]] = []
    if audio:
        streams.append(
            {
                "codec_type": "audio",
                "codec_name": "aac",
                "sample_rate": sample_rate,
                "duration": "5.0",
            }
        )
    if video:
        streams.append(
            {
                "codec_type": "video",
                "codec_name": "h264",
                "width": 1920,
                "height": 1080,
                "avg_frame_rate": "30/1",
                "r_frame_rate": "30/1",
                "duration": video_duration,
            }
        )
    return json.dumps({"streams": streams, "format": {"duration": "5.0"}}).encode()


def test_parse_render_probe_reads_picture_sound_and_length() -> None:
    spec = parse_render_probe(_render_json())

    assert (spec.resolution.width, spec.resolution.height, spec.fps) == (1920, 1080, 30)
    assert (spec.video_codec, spec.audio_codec, spec.sample_rate_hz) == ("h264", "aac", 48000)
    assert spec.duration_s == pytest.approx(5.0)


def test_parse_render_probe_reads_each_tracks_own_length() -> None:
    spec = parse_render_probe(_render_json(video_duration="4.2"))

    assert (spec.video_duration_s, spec.audio_duration_s) == (4.2, 5.0)


@pytest.mark.parametrize(
    ("data", "problem"),
    [
        (_render_json(video_duration="N/A"), "no picture length"),
        (_render_json(video=False), "no picture"),
        (_render_json(audio=False), "no sound"),
        (_render_json(sample_rate="N/A"), "sample rate"),
        (b"[]", "JSON object"),
    ],
)
def test_parse_render_probe_refuses_output_without_picture_and_sound(
    data: bytes, problem: str
) -> None:
    with pytest.raises(ValueError, match=problem):
        parse_render_probe(data)


@pytest.mark.integration
async def test_probe_render_refuses_a_clip_without_sound(tmp_path: Path) -> None:
    clip = await MediaMaker(ResponseCache(tmp_path / "_cache")).clip(1.0)

    with pytest.raises(MediaProbeError, match="no sound"):
        await probe_render(clip.path)
