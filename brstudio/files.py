"""Crash-safe file writes: a temp file next to the target, fsynced, then renamed into place.

Readers only ever open final names, so a crash mid-write leaves no readable half-file, and a
rewrite either fully replaces the old file or leaves it untouched. The folder itself isn't
fsynced, and on macOS fsync doesn't force the disk cache (F_FULLFSYNC would), so a power cut
can lose a just-written file.
"""

import os
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import BinaryIO


def write_temp(
    folder: Path, write: Callable[[BinaryIO], object], *, read_only: bool = False
) -> Path:
    """Write a new temp file in `folder` and flush it to disk; remove it if anything fails.

    `read_only` makes it 0444, so a hard link to it can't change it in place.
    """
    folder.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=folder, prefix=".tmp-")
    temp = Path(name)
    try:
        with os.fdopen(fd, "wb") as file:
            write(file)
            file.flush()
            os.fsync(file.fileno())
        if read_only:
            temp.chmod(0o444)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise
    return temp


def atomic_write(
    path: Path, write: Callable[[BinaryIO], object], *, read_only: bool = False
) -> None:
    """Write through a temp file next to `path`, then rename it into place."""
    temp = write_temp(path.parent, write, read_only=read_only)
    try:
        os.replace(temp, path)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise


def atomic_write_bytes(path: Path, data: bytes) -> None:
    """Write `data` to `path` atomically (see `atomic_write`)."""
    atomic_write(path, lambda file: file.write(data))
