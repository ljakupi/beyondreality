"""What an adapter learns about media it downloaded: its pixel size and its length, from FFprobe.

Providers that hand back a file (Higgsfield's stills and clips) don't say how big or how long
it turned out, so the adapter asks FFprobe before it caches the answer. Adapters take a
`MediaProbe`, so tests can pass a fake and stay free of FFmpeg.
"""

import asyncio
import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from brstudio.errors import MediaProbeError, MediaToolMissingError

_STDERR_CHARS = 300


@dataclass(frozen=True, slots=True)
class MediaInfo:
    """A media file's first video stream size, and its length (None for a still image)."""

    width: int | None
    height: int | None
    duration_s: float | None


class MediaProbe(Protocol):
    """Reads a media file's size and length."""

    async def probe(self, path: Path) -> MediaInfo:
        """What the file at `path` holds; raises MediaProbeError if it can't be read."""
        ...


class FFprobe:
    """A MediaProbe on the FFprobe executable (from PATH unless told otherwise)."""

    def __init__(self, executable: str = "ffprobe") -> None:
        self._executable = executable

    async def probe(self, path: Path) -> MediaInfo:
        """The first video stream's width and height, and the container's duration."""
        out = await self._run(
            [
                self._executable,
                *("-v", "error", "-select_streams", "v:0"),
                *("-show_entries", "stream=width,height:format=duration"),
                *("-of", "json", str(path)),
            ]
        )
        try:
            return parse_probe(out)
        except ValueError as error:
            raise MediaProbeError(f"ffprobe couldn't read {path}: {error}") from error

    async def _run(self, args: list[str]) -> bytes:
        try:
            process = await asyncio.create_subprocess_exec(
                *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
            )
        except FileNotFoundError as error:
            raise MediaToolMissingError(
                f"{args[0]} not found; install FFmpeg (see docs/setup.md)"
            ) from error
        stdout, stderr = await process.communicate()
        if process.returncode != 0:
            tail = stderr.decode("utf-8", "replace")[-_STDERR_CHARS:].strip()
            raise MediaProbeError(f"{args[0]} failed with exit code {process.returncode}: {tail}")
        return stdout


def parse_probe(out: bytes) -> MediaInfo:
    """FFprobe's JSON as MediaInfo. Raises ValueError for output with no video stream."""
    data = json.loads(out)
    if not isinstance(data, dict):
        raise ValueError("ffprobe's output isn't a JSON object")
    streams = data.get("streams") or []
    if not streams or not isinstance(streams[0], dict):
        raise ValueError("no picture in it")
    width, height = streams[0].get("width"), streams[0].get("height")
    if not (isinstance(width, int) and isinstance(height, int) and width > 0 and height > 0):
        raise ValueError("no picture size in it")
    fmt = data.get("format")
    raw = fmt.get("duration") if isinstance(fmt, dict) else None
    return MediaInfo(width, height, _seconds(raw))


def _seconds(raw: object) -> float | None:
    """A positive, finite duration, or None (a still has "N/A" or none at all)."""
    try:
        value = float(str(raw))
    except ValueError:
        return None
    return value if math.isfinite(value) and value > 0 else None
