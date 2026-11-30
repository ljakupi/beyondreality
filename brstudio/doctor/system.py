"""Machine checks: Python, FFmpeg and FFprobe, H.264 encoders, the library folder and free disk."""

import asyncio
import re
import shutil
import sys
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple, Protocol

from brstudio.doctor.base import CheckResult, Status

MIN_PYTHON = (3, 12)
H264_ENCODERS = ("h264_videotoolbox", "libx264")
_VERSION = re.compile(r"^\S+ version (\S+)")
# A video encoder row: "V" plus five capability flags, then the encoder name.
_ENCODER_LINE = re.compile(r"^\s*V[.A-Z]{5}\s+(\S+)", re.MULTILINE)
_GB = 10**9

type Which = Callable[[str], str | None]


class CommandOutput(NamedTuple):
    """What a finished command returned: its exit code and its combined stdout and stderr."""

    returncode: int
    stdout: str


class CommandRunner(Protocol):
    """Runs a command given as an argument list (never a shell string)."""

    async def __call__(self, args: Sequence[str]) -> CommandOutput: ...


async def run_command(args: Sequence[str]) -> CommandOutput:
    """Run a command and capture its output. Kills it if the caller is cancelled (a timeout)."""
    process = await asyncio.create_subprocess_exec(
        *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT
    )
    try:
        stdout, _ = await process.communicate()
    finally:
        if process.returncode is None:  # cancelled mid-run: kill it and reap the child
            process.kill()
            await process.wait()
    # communicate() has already waited, so this returns the exit code at once (typed as int).
    returncode = await process.wait()
    return CommandOutput(returncode, stdout.decode(errors="replace"))


@dataclass(frozen=True, slots=True)
class PythonCheck:
    """The interpreter is new enough for brstudio."""

    version: tuple[int, ...] = field(default_factory=lambda: tuple(sys.version_info[:3]))
    name: str = "python"

    async def run(self) -> CheckResult:
        """OK on 3.12 or later."""
        shown = ".".join(map(str, self.version))
        if self.version[:2] >= MIN_PYTHON:
            return CheckResult(self.name, Status.OK, shown)
        return CheckResult(
            self.name,
            Status.FAIL,
            f"{shown}, needs 3.12+",
            "Run through `uv run`, which uses 3.12.",
        )


_INSTALL_FFMPEG = "Install FFmpeg (`brew install ffmpeg`) or put your build on PATH."


@dataclass(frozen=True, slots=True)
class ToolCheck:
    """An FFmpeg tool (ffmpeg or ffprobe) is on PATH and runs; reports its version."""

    tool: str
    which: Which = shutil.which
    run_command: CommandRunner = run_command

    @property
    def name(self) -> str:
        return self.tool

    async def run(self) -> CheckResult:
        """FAIL if missing or broken, WARN if its version can't be read."""
        path = self.which(self.tool)
        if path is None:
            return CheckResult(self.name, Status.FAIL, "not found on PATH", _INSTALL_FFMPEG)
        output = await self.run_command([path, "-hide_banner", "-version"])
        if output.returncode != 0:
            detail = f"`{self.tool} -version` exited {output.returncode} ({path})"
            return CheckResult(self.name, Status.FAIL, detail, _INSTALL_FFMPEG)
        match = _VERSION.match(output.stdout)
        if match is None:
            return CheckResult(self.name, Status.WARN, f"unknown version ({path})")
        return CheckResult(self.name, Status.OK, f"{match.group(1)} ({path})")


@dataclass(frozen=True, slots=True)
class EncoderCheck:
    """FFmpeg has an H.264 encoder for the master render (VideoToolbox or libx264)."""

    which: Which = shutil.which
    run_command: CommandRunner = run_command
    name: str = "h264 encoders"

    async def run(self) -> CheckResult:
        """OK with at least one of H264_ENCODERS, naming any that are missing."""
        path = self.which("ffmpeg")
        if path is None:
            return CheckResult(self.name, Status.FAIL, "ffmpeg not found on PATH", _INSTALL_FFMPEG)
        output = await self.run_command([path, "-hide_banner", "-encoders"])
        if output.returncode != 0:
            detail = f"`ffmpeg -encoders` exited {output.returncode}"
            return CheckResult(self.name, Status.FAIL, detail, _INSTALL_FFMPEG)
        available = set(_ENCODER_LINE.findall(output.stdout))
        found = [encoder for encoder in H264_ENCODERS if encoder in available]
        missing = [encoder for encoder in H264_ENCODERS if encoder not in available]
        if not found:
            hint = "Use an FFmpeg build with VideoToolbox (macOS) or libx264."
            return CheckResult(self.name, Status.FAIL, f"none of {', '.join(H264_ENCODERS)}", hint)
        detail = ", ".join(found) + (f" (no {', '.join(missing)})" if missing else "")
        return CheckResult(self.name, Status.OK, detail)


def nearest_existing(path: Path) -> Path:
    """The path itself if it exists, else its closest existing ancestor."""
    absolute = path.absolute()
    return next(candidate for candidate in (absolute, *absolute.parents) if candidate.exists())


@dataclass(frozen=True, slots=True)
class LibraryRootCheck:
    """Generated media can be written under BR_LIBRARY_ROOT (or it can be created)."""

    root: Path
    name: str = "library root"

    async def run(self) -> CheckResult:
        """Probe with a temporary file, removed at once. Never creates the folder itself."""
        if self.root.exists() and not self.root.is_dir():
            return CheckResult(self.name, Status.FAIL, f"{self.root} is not a folder")
        target = nearest_existing(self.root)
        try:
            with tempfile.NamedTemporaryFile(dir=target, prefix=".br-doctor-"):
                pass
        except OSError as error:
            detail = f"{target} is not writable ({error.strerror})"
            return CheckResult(
                self.name, Status.FAIL, detail, "Fix its permissions or BR_LIBRARY_ROOT."
            )
        if target == self.root.absolute():
            return CheckResult(self.name, Status.OK, f"{self.root} is writable")
        return CheckResult(self.name, Status.OK, f"{self.root} will be created in {target}")


class DiskUsage(Protocol):
    """The part of `shutil.disk_usage`'s result the disk check reads."""

    @property
    def free(self) -> int: ...


@dataclass(frozen=True, slots=True)
class DiskSpaceCheck:
    """The library's disk has room for renders. Low space is a warning, not a failure."""

    root: Path
    min_free_gb: float
    disk_usage: Callable[[Path], DiskUsage] = shutil.disk_usage
    name: str = "free disk"

    async def run(self) -> CheckResult:
        """WARN below `min_free_gb` (BR_MIN_FREE_DISK_GB)."""
        free_gb = self.disk_usage(nearest_existing(self.root)).free / _GB
        if free_gb >= self.min_free_gb:
            return CheckResult(self.name, Status.OK, f"{free_gb:.1f} GB free")
        detail = f"{free_gb:.1f} GB free, below {self.min_free_gb:g} GB"
        hint = "Free some space or archive finished productions (threshold: BR_MIN_FREE_DISK_GB)."
        return CheckResult(self.name, Status.WARN, detail, hint)
