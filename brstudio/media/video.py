"""Reading video files with FFprobe: a clip's format for the visuals gate, a render's for gate 11.

Higgsfield's adapter reads size and length to price and cache a download, but not the frame
rate, and stages don't reach into adapters. These are our own measurements of the file.
"""

import json
import math
from fractions import Fraction
from pathlib import Path

from brstudio.contracts.asset import Resolution
from brstudio.contracts.render import RenderSpec
from brstudio.contracts.visuals import ClipSpec
from brstudio.errors import MediaProbeError
from brstudio.media.tools import run_media_tool


async def probe_clip(path: Path, ffprobe: str = "ffprobe") -> ClipSpec:
    """The first video stream's size and frame rate, and the file's length.

    Raises MediaToolMissingError without FFprobe, MediaProbeError for a file it can't read.
    """
    args = [
        ffprobe,
        *("-v", "error", "-select_streams", "v:0"),
        *("-show_entries", "stream=width,height,avg_frame_rate,r_frame_rate:format=duration"),
        *("-of", "json", str(path)),
    ]
    stdout, _ = await run_media_tool(args, str(path))
    try:
        return parse_clip_probe(stdout)
    except ValueError as error:
        raise MediaProbeError(f"ffprobe couldn't read {path}: {error}") from error


def parse_clip_probe(out: bytes) -> ClipSpec:
    """FFprobe's JSON as a ClipSpec. Raises ValueError for output that isn't a usable clip."""
    data = json.loads(out)
    if not isinstance(data, dict):
        raise ValueError("ffprobe's output isn't a JSON object")
    streams = data.get("streams") or []
    stream = streams[0] if streams and isinstance(streams[0], dict) else None
    if stream is None:
        raise ValueError("no picture in it")
    width, height = stream.get("width"), stream.get("height")
    if not (isinstance(width, int) and isinstance(height, int) and width > 0 and height > 0):
        raise ValueError("no picture size in it")
    fps = _rate(stream.get("avg_frame_rate")) or _rate(stream.get("r_frame_rate"))
    if fps is None:
        raise ValueError("no frame rate in it")
    fmt = data.get("format")
    duration = _positive(fmt.get("duration") if isinstance(fmt, dict) else None)
    if duration is None:
        raise ValueError("no length in it")
    return ClipSpec(
        resolution=Resolution(width=width, height=height), fps=round(fps, 3), duration_s=duration
    )


async def probe_render(path: Path, ffprobe: str = "ffprobe") -> RenderSpec:
    """A rendered file's picture (size, frame rate, codec), sound (codec, rate) and lengths.

    Raises MediaToolMissingError without FFprobe, MediaProbeError for a file it can't read or
    one without both a picture and a sound stream.
    """
    args = [
        ffprobe,
        *("-v", "error"),
        *(
            "-show_entries",
            "stream=codec_type,codec_name,width,height,avg_frame_rate,r_frame_rate,sample_rate,"
            "duration"
            ":format=duration",
        ),
        *("-of", "json", str(path)),
    ]
    stdout, _ = await run_media_tool(args, str(path))
    try:
        return parse_render_probe(stdout)
    except ValueError as error:
        raise MediaProbeError(f"ffprobe couldn't read {path} as a render: {error}") from error


def parse_render_probe(out: bytes) -> RenderSpec:
    """FFprobe's JSON for a render as a RenderSpec: its first picture and first sound stream.

    Raises ValueError when either stream, or anything the spec needs, is missing.
    """
    data = json.loads(out)
    if not isinstance(data, dict):
        raise ValueError("ffprobe's output isn't a JSON object")
    picture = _stream(data, "video")
    sound = _stream(data, "audio")
    if picture is None:
        raise ValueError("no picture in it")
    if sound is None:
        raise ValueError("no sound in it")
    clip = parse_clip_probe(json.dumps({**data, "streams": [picture]}).encode())
    sample_rate = _positive(sound.get("sample_rate"))
    if sample_rate is None:
        raise ValueError("no sample rate in it")
    # The container lasts as long as its longest track, so each track's own length is read too.
    video_s, audio_s = _positive(picture.get("duration")), _positive(sound.get("duration"))
    if video_s is None or audio_s is None:
        raise ValueError(f"no {'picture' if video_s is None else 'sound'} length in it")
    return RenderSpec(
        resolution=clip.resolution,
        fps=clip.fps,
        duration_s=clip.duration_s,
        video_duration_s=video_s,
        audio_duration_s=audio_s,
        video_codec=str(picture.get("codec_name") or "unknown"),
        audio_codec=str(sound.get("codec_name") or "unknown"),
        sample_rate_hz=int(sample_rate),
    )


def _stream(data: dict[str, object], codec_type: str) -> dict[str, object] | None:
    """The first stream of `codec_type` ("video" or "audio") in FFprobe's JSON, or None."""
    streams = data.get("streams")
    if not isinstance(streams, list):
        return None
    for stream in streams:
        if isinstance(stream, dict) and stream.get("codec_type") == codec_type:
            return stream
    return None


def _rate(raw: object) -> float | None:
    """A frame rate such as "30000/1001", or None for "0/0" or anything unreadable."""
    try:
        rate = Fraction(str(raw))
    except (ValueError, ZeroDivisionError):
        return None
    return float(rate) if rate > 0 else None


def _positive(raw: object) -> float | None:
    """A positive, finite number of seconds, or None ("N/A", missing)."""
    try:
        value = float(str(raw))
    except ValueError:
        return None
    return value if math.isfinite(value) and value > 0 else None
