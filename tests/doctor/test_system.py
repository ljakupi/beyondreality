import asyncio
import os
import stat
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import NamedTuple

import pytest

from brstudio.doctor.base import Status
from brstudio.doctor.system import (
    CommandOutput,
    DiskSpaceCheck,
    EncoderCheck,
    LibraryRootCheck,
    PythonCheck,
    ToolCheck,
    run_command,
)

FFMPEG_VERSION = (
    "ffmpeg version 6.1.1 Copyright (c) 2000-2023 the FFmpeg developers\nbuilt with clang\n"
)
FFPROBE_VERSION = "ffprobe version 7.0 Copyright (c) 2007-2024 the FFmpeg developers\n"
ENCODERS = """Encoders:
 V..... = Video
 ------
 V....D libx265              libx265 H.265 / HEVC (codec hevc)
 V....D h264_videotoolbox    VideoToolbox H.264 Encoder (codec h264)
 A....D aac                  AAC (Advanced Audio Coding)
"""


def which_finds(*tools: str) -> "FakeWhich":
    return FakeWhich({tool: f"/opt/bin/{tool}" for tool in tools})


class FakeWhich:
    def __init__(self, paths: dict[str, str]) -> None:
        self.paths = paths

    def __call__(self, tool: str) -> str | None:
        return self.paths.get(tool)


class FakeRunner:
    """Answers a command by its last argument (-version, -encoders)."""

    def __init__(self, outputs: dict[str, CommandOutput]) -> None:
        self.outputs = outputs
        self.calls: list[tuple[str, ...]] = []

    async def __call__(self, args: Sequence[str]) -> CommandOutput:
        self.calls.append(tuple(args))
        return self.outputs[args[-1]]


def _ok(stdout: str) -> CommandOutput:
    return CommandOutput(returncode=0, stdout=stdout)


# --- python -------------------------------------------------------------------------


async def test_python_check_passes_on_3_12() -> None:
    result = await PythonCheck(version=(3, 12, 8)).run()

    assert (result.status, result.detail) == (Status.OK, "3.12.8")


async def test_python_check_fails_below_3_12() -> None:
    result = await PythonCheck(version=(3, 11, 9)).run()

    assert result.status is Status.FAIL


# --- ffmpeg / ffprobe ---------------------------------------------------------------


async def test_tool_check_fails_when_ffmpeg_is_not_on_path() -> None:
    check = ToolCheck("ffmpeg", which=which_finds(), run_command=FakeRunner({}))

    result = await check.run()

    assert (result.status, result.detail) == (Status.FAIL, "not found on PATH")
    assert result.hint is not None


async def test_tool_check_reports_the_version_and_path() -> None:
    check = ToolCheck(
        "ffmpeg",
        which=which_finds("ffmpeg"),
        run_command=FakeRunner({"-version": _ok(FFMPEG_VERSION)}),
    )

    result = await check.run()

    assert (result.status, result.detail) == (Status.OK, "6.1.1 (/opt/bin/ffmpeg)")


async def test_tool_check_reads_the_ffprobe_version() -> None:
    check = ToolCheck(
        "ffprobe",
        which=which_finds("ffprobe"),
        run_command=FakeRunner({"-version": _ok(FFPROBE_VERSION)}),
    )

    result = await check.run()

    assert result.detail == "7.0 (/opt/bin/ffprobe)"


async def test_tool_check_fails_when_the_tool_exits_nonzero() -> None:
    runner = FakeRunner(
        {"-version": CommandOutput(returncode=1, stdout="dyld: Library not loaded")}
    )
    check = ToolCheck("ffmpeg", which=which_finds("ffmpeg"), run_command=runner)

    result = await check.run()

    assert result.status is Status.FAIL
    assert "exited 1" in result.detail


async def test_tool_check_warns_on_an_unreadable_version() -> None:
    check = ToolCheck(
        "ffmpeg", which=which_finds("ffmpeg"), run_command=FakeRunner({"-version": _ok("???")})
    )

    result = await check.run()

    assert result.status is Status.WARN


# --- encoders -----------------------------------------------------------------------


async def test_encoder_check_lists_the_h264_encoders_it_finds() -> None:
    check = EncoderCheck(
        which=which_finds("ffmpeg"), run_command=FakeRunner({"-encoders": _ok(ENCODERS)})
    )

    result = await check.run()

    assert (result.status, result.detail) == (Status.OK, "h264_videotoolbox (no libx264)")


async def test_encoder_check_reports_both_encoders() -> None:
    both = ENCODERS + " V....D libx264              libx264 H.264 (codec h264)\n"
    check = EncoderCheck(
        which=which_finds("ffmpeg"), run_command=FakeRunner({"-encoders": _ok(both)})
    )

    result = await check.run()

    assert (result.status, result.detail) == (Status.OK, "h264_videotoolbox, libx264")


async def test_encoder_check_fails_without_an_h264_encoder() -> None:
    no_h264 = ENCODERS.replace("h264_videotoolbox", "hevc_videotoolbox")
    check = EncoderCheck(
        which=which_finds("ffmpeg"), run_command=FakeRunner({"-encoders": _ok(no_h264)})
    )

    result = await check.run()

    assert result.status is Status.FAIL


async def test_encoder_check_fails_without_ffmpeg() -> None:
    result = await EncoderCheck(which=which_finds(), run_command=FakeRunner({})).run()

    assert result.status is Status.FAIL


# --- library root -------------------------------------------------------------------


async def test_library_root_check_passes_for_a_writable_folder(tmp_path: Path) -> None:
    result = await LibraryRootCheck(tmp_path).run()

    assert result.status is Status.OK
    assert list(tmp_path.iterdir()) == []  # the probe file is cleaned up


async def test_library_root_check_passes_when_the_folder_can_be_created(tmp_path: Path) -> None:
    root = tmp_path / "library" / "nested"

    result = await LibraryRootCheck(root).run()

    assert result.status is Status.OK
    assert "will be created" in result.detail
    assert not root.exists()


@pytest.mark.skipif(os.geteuid() == 0, reason="root can write anywhere")
async def test_library_root_check_fails_for_a_read_only_folder(tmp_path: Path) -> None:
    root = tmp_path / "library"
    root.mkdir()
    root.chmod(stat.S_IRUSR | stat.S_IXUSR)
    try:
        result = await LibraryRootCheck(root).run()
    finally:
        root.chmod(stat.S_IRWXU)

    assert result.status is Status.FAIL


async def test_library_root_check_fails_when_it_is_a_file(tmp_path: Path) -> None:
    root = tmp_path / "library"
    root.write_text("not a folder")

    result = await LibraryRootCheck(root).run()

    assert result.status is Status.FAIL


# --- disk ---------------------------------------------------------------------------


class Usage(NamedTuple):
    total: int
    used: int
    free: int


def _disk(free_gb: float) -> "FakeDiskUsage":
    return FakeDiskUsage(Usage(total=10**12, used=0, free=int(free_gb * 10**9)))


class FakeDiskUsage:
    def __init__(self, usage: Usage) -> None:
        self.usage = usage
        self.paths: list[Path] = []

    def __call__(self, path: Path) -> Usage:
        self.paths.append(path)
        return self.usage


async def test_disk_check_passes_above_the_threshold(tmp_path: Path) -> None:
    result = await DiskSpaceCheck(tmp_path, min_free_gb=20, disk_usage=_disk(120.5)).run()

    assert (result.status, result.detail) == (Status.OK, "120.5 GB free")


async def test_disk_check_warns_below_the_threshold(tmp_path: Path) -> None:
    result = await DiskSpaceCheck(tmp_path, min_free_gb=20, disk_usage=_disk(5)).run()

    assert (result.status, result.detail) == (Status.WARN, "5.0 GB free, below 20 GB")
    assert "BR_MIN_FREE_DISK_GB" in (result.hint or "")


async def test_disk_check_measures_the_nearest_existing_folder(tmp_path: Path) -> None:
    usage = _disk(50)

    await DiskSpaceCheck(tmp_path / "not" / "yet", min_free_gb=20, disk_usage=usage).run()

    assert usage.paths == [tmp_path]


async def test_run_command_captures_output_and_exit_code() -> None:
    script = "import sys; print('out', flush=True); print('err', file=sys.stderr); sys.exit(3)"

    output = await run_command([sys.executable, "-c", script])

    assert output == CommandOutput(3, "out\nerr\n")


async def test_encoder_check_fails_when_ffmpeg_exits_nonzero() -> None:
    runner = FakeRunner(
        {"-encoders": CommandOutput(returncode=1, stdout="dyld: Library not loaded")}
    )
    check = EncoderCheck(which=which_finds("ffmpeg"), run_command=runner)

    result = await check.run()

    assert (result.status, result.detail) == (Status.FAIL, "`ffmpeg -encoders` exited 1")


async def test_run_command_kills_and_reaps_the_process_when_cancelled(tmp_path: Path) -> None:
    pid_file = tmp_path / "pid"
    script = (
        "import os, pathlib, sys, time; "
        "pathlib.Path(sys.argv[1]).write_text(str(os.getpid())); time.sleep(30)"
    )

    with pytest.raises(TimeoutError):
        await asyncio.wait_for(run_command([sys.executable, "-c", script, str(pid_file)]), 1.0)

    # A killed but unreaped child is a zombie, which still answers signal 0.
    with pytest.raises(ProcessLookupError):
        os.kill(int(pid_file.read_text()), 0)
