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

SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_NUMBERED = re.compile(r"^(\d{4,})-")
_LOCK_FILE = ".numbering.lock"


def create_numbered_folder(parent: Path, slug: str) -> Path:
    """Create and return `parent/NNNN-<slug>`, NNNN being one more than the highest in use.

    Numbers are unique across slugs, even when several runs create folders at once: the
    scan and the mkdir happen under an exclusive lock on a file in `parent`.
    """
    if not SLUG.fullmatch(slug):
        raise ValueError(f"slug must be lowercase words joined by single hyphens, got {slug!r}")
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
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        raise FileExistsError(errno.EEXIST, "won't replace an existing file", str(target))
    try:
        os.link(blob, target)
    except OSError as error:
        if error.errno not in {errno.EXDEV, errno.EPERM, errno.EMLINK, errno.ENOTSUP}:
            raise
        shutil.copy2(blob, target)
    return target


def _next_number(parent: Path) -> int:
    used = [
        int(match.group(1))
        for entry in parent.iterdir()
        if entry.is_dir() and (match := _NUMBERED.match(entry.name))
    ]
    return max(used, default=0) + 1
