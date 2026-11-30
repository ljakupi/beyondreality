"""The media library on disk: one numbered folder per video, linking into the shared cache.

`library/NNNN-<slug>/` gets the next sequence number, so folders sort oldest first and the
number doubles as the video's number. Media stays in the content-addressed `library/_cache/`
(reruns cost nothing, identical files are stored once). A video folder holds readable names
with extensions as hard links to those blobs (ADR 0012).
"""

import errno
import fcntl
import os
import re
import shutil
from pathlib import Path

from brstudio.errors import LibraryError

SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_NUMBERED = re.compile(r"^(\d{4,})-")
_LOCK_FILE = ".numbering.lock"
# Errors that mean "no hard link here" (another disk, or a filesystem without them): copy instead.
_LINK_UNSUPPORTED = {errno.EXDEV, errno.EPERM, errno.EMLINK, errno.ENOTSUP}


def create_numbered_folder(parent: Path, slug: str) -> Path:
    """Create and return `parent/NNNN-<slug>`, NNNN being one more than the highest in use.

    Numbers are unique across slugs, even when several runs create folders at once: the
    scan and the mkdir happen under an exclusive lock on a file in `parent`.
    """
    if not SLUG.fullmatch(slug):
        raise LibraryError(f"slug must be lowercase words joined by single hyphens, got {slug!r}")
    parent.mkdir(parents=True, exist_ok=True)
    with (parent / _LOCK_FILE).open("a") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            folder = parent / f"{_next_number(parent):04d}-{slug}"
            folder.mkdir()
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
    return folder


def link_into(blob: Path, target: Path) -> Path:
    """Give `blob` a readable name at `target`: a hard link, or a copy across disks."""
    if target.exists():
        raise LibraryError(f"{target} already exists; library files are never replaced")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.link(blob, target)
        except OSError as error:
            if error.errno not in _LINK_UNSUPPORTED:
                raise
            shutil.copy2(blob, target)
    except OSError as error:
        raise LibraryError(f"can't put {blob.name} at {target}: {error.strerror}") from error
    return target


def _next_number(parent: Path) -> int:
    used = [
        int(match.group(1))
        for entry in parent.iterdir()
        if entry.is_dir() and (match := _NUMBERED.match(entry.name))
    ]
    return max(used, default=0) + 1
