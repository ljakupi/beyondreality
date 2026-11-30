"""Real media files for the fake providers, made with FFmpeg's lavfi test sources.

Video is 1920x1080 at 30 fps (the `mpeg4` encoder, which every FFmpeg build has), audio is
48 kHz PCM WAV, and stills are PNG. Every run is bit-exact, so the same request makes the same
bytes, and each file is stored in the cache's blob store under its SHA-256.
"""

import asyncio
import math
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from brstudio.errors import FakeProviderError
from brstudio.providers.cache import ResponseCache

VIDEO_SIZE = (1920, 1080)
VIDEO_FPS = 30
SAMPLE_RATE = 48_000
_STDERR_CHARS = 500
_QUIET = ("-nostdin", "-hide_banner", "-loglevel", "error", "-y")
_BITEXACT = ("-fflags", "+bitexact", "-map_metadata", "-1")


@dataclass(frozen=True, slots=True)
class FFmpegTools:
    """The FFmpeg and FFprobe executables, from PATH unless told otherwise."""

    ffmpeg: str = "ffmpeg"
    ffprobe: str = "ffprobe"


@dataclass(frozen=True, slots=True)
class StoredMedia:
    """A media file in the blob store."""

    path: Path
    sha256: str


async def run_tool(args: Sequence[str]) -> bytes:
    """Run an FFmpeg tool with an argument list and return its stdout; raise if it fails."""
    try:
        process = await asyncio.create_subprocess_exec(
            *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
    except FileNotFoundError as error:
        raise FakeProviderError(
            f"{args[0]} not found; install FFmpeg (see docs/setup.md)"
        ) from error
    stdout, stderr = await process.communicate()
    if process.returncode != 0:
        tail = stderr.decode("utf-8", "replace")[-_STDERR_CHARS:].strip()
        raise FakeProviderError(f"{args[0]} failed with exit code {process.returncode}: {tail}")
    return stdout


def clip_frames(duration_s: float) -> int:
    """Whole frames covering `duration_s` at 30 fps (at least one): a clip's real length."""
    return max(1, math.ceil(round(duration_s * VIDEO_FPS, 6)))


class MediaMaker:
    """Makes test-pattern clips, tones and stills, and files them in the blob store."""

    def __init__(self, cache: ResponseCache, tools: FFmpegTools | None = None) -> None:
        self._cache = cache
        self._tools = tools or FFmpegTools()

    async def clip(self, duration_s: float) -> StoredMedia:
        """A 1920x1080, 30 fps test-pattern video with no audio, `clip_frames(duration_s)` long."""
        width, height = VIDEO_SIZE
        source = f"testsrc2=size={width}x{height}:rate={VIDEO_FPS}"
        frames = ("-frames:v", str(clip_frames(duration_s)))
        # mpeg4 makes one slice per thread: a fixed count keeps the bytes the same on every machine.
        codec = ("-c:v", "mpeg4", "-q:v", "5", "-pix_fmt", "yuv420p", "-threads", "8")
        return await self._make("clip.mp4", ("-f", "lavfi", "-i", source, *frames, *codec))

    async def tone(self, duration_s: float, frequency_hz: int) -> StoredMedia:
        """A mono 48 kHz sine tone of `duration_s` seconds, as 16-bit PCM WAV."""
        source = (
            f"sine=frequency={frequency_hz}:sample_rate={SAMPLE_RATE}:duration={duration_s:.6f}"
        )
        return await self._make("tone.wav", ("-f", "lavfi", "-i", source, "-c:a", "pcm_s16le"))

    async def still(self, width: int, height: int, color: str) -> StoredMedia:
        """A solid-colour PNG of the given size; `color` is an FFmpeg colour such as 0x336699."""
        source = f"color=c={color}:size={width}x{height}:duration=1"
        return await self._make("still.png", ("-f", "lavfi", "-i", source, "-frames:v", "1"))

    async def duration_s(self, path: Path) -> float:
        """A media file's duration in seconds, as FFprobe reads it."""
        out = await run_tool(
            [
                self._tools.ffprobe,
                *("-v", "error", "-show_entries", "format=duration"),
                *("-of", "default=noprint_wrappers=1:nokey=1", str(path)),
            ]
        )
        try:
            return float(out.decode().strip())
        except ValueError as error:
            raise FakeProviderError(f"ffprobe gave no duration for {path}") from error

    async def _make(self, name: str, inputs: Sequence[str]) -> StoredMedia:
        """Run FFmpeg into a temp file, then move the result into the blob store."""
        with tempfile.TemporaryDirectory(prefix="br-fake-") as folder:
            out = Path(folder) / name
            await run_tool([self._tools.ffmpeg, *_QUIET, *inputs, *_BITEXACT, str(out)])
            digest = self._cache.put_blob_file(out)
        path = self._cache.blob_path(digest)
        if path is None:  # put_blob_file just wrote it
            raise FakeProviderError(f"blob {digest} vanished from the cache")
        return StoredMedia(path, digest)
