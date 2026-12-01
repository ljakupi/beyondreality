"""Reading a clip's format with FFprobe: size, frame rate and length, for the visuals gate.

Higgsfield's adapter reads size and length to price and cache a download, but not the frame
rate, and stages don't reach into adapters. This is our own measurement of the file.
"""

import asyncio
import json
import math
from fractions import Fraction
from pathlib import Path

from brstudio.contracts.asset import Resolution
from brstudio.contracts.visuals import ClipSpec
from brstudio.errors import MediaProbeError, MediaToolMissingError

_STDERR_CHARS = 300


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
    try:
        process = await asyncio.create_subprocess_exec(
            *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
    except FileNotFoundError as error:
        raise MediaToolMissingError(
            f"{ffprobe} not found; install FFmpeg (see docs/setup.md)"
        ) from error
    stdout, stderr = await process.communicate()
    if process.returncode != 0:
        tail = stderr.decode("utf-8", "replace")[-_STDERR_CHARS:].strip()
        raise MediaProbeError(f"ffprobe couldn't read {path}: {tail}")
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
