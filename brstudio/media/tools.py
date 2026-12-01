"""Running FFmpeg and FFprobe for a measurement: one place for the subprocess and its errors."""

import asyncio
from collections.abc import Sequence

from brstudio.errors import MediaProbeError, MediaToolMissingError

_STDERR_CHARS = 300


async def run_media_tool(args: Sequence[str], what: str) -> tuple[bytes, bytes]:
    """Run `args` (an FFmpeg tool and its arguments) and return its stdout and stderr.

    `what` names the file being read, for the error. Raises MediaToolMissingError when the tool
    isn't installed and MediaProbeError when it exits with an error.
    """
    tool = args[0]
    try:
        process = await asyncio.create_subprocess_exec(
            *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
    except FileNotFoundError as error:
        raise MediaToolMissingError(
            f"{tool} not found; install FFmpeg (see docs/setup.md)"
        ) from error
    stdout, stderr = await process.communicate()
    if process.returncode != 0:
        tail = stderr.decode("utf-8", "replace")[-_STDERR_CHARS:].strip()
        raise MediaProbeError(f"{tool} couldn't read {what}: {tail}")
    return stdout, stderr
