"""The media library on disk: one numbered folder per video, linking into the shared cache.

`library/NNNN-<slug>/` gets the next sequence number, so folders sort oldest first and the
number doubles as the video's number. Media stays in the content-addressed `library/_cache/`
(reruns cost nothing, identical files are stored once). A video folder holds readable names
with extensions as hard links to those blobs (ADR 0012). The production row stores the
number, so the folder is found again from the slug (ADR 0018).
"""

import errno
import fcntl
import os
import re
import shutil
from pathlib import Path, PurePosixPath

from brstudio.contracts.base import PATH_SEGMENT
from brstudio.errors import LibraryError

SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
# Every production folder holds these, one per kind of work, created up front.
PRODUCTION_SUBFOLDERS = (
    "research",
    "script",
    "storyboard",
    "images",
    "video",
    "audio",
    "edit",
    "renders",
    "publish",
)
_NUMBERED = re.compile(r"^(\d{4,})-")
_SEGMENT = re.compile(PATH_SEGMENT)
_LOCK_FILE = ".numbering.lock"
# Errors that mean "no hard link here" (another disk, or a filesystem without them): copy instead.
_LINK_UNSUPPORTED = {errno.EXDEV, errno.EPERM, errno.EMLINK, errno.ENOTSUP}


def check_slug(slug: str) -> str:
    """Return `slug` if it's lowercase words joined by single hyphens, else raise LibraryError."""
    if not SLUG.fullmatch(slug) or len(slug) > 120:
        raise LibraryError(
            f"slug must be lowercase words joined by single hyphens (at most 120), got {slug!r}"
        )
    return slug


def numbered_folder_name(number: int, slug: str) -> str:
    """The folder name for video `number`: `NNNN-<slug>`, zero-padded to four digits."""
    return f"{number:04d}-{slug}"


def folder_number(folder: Path) -> int:
    """The sequence number at the start of a numbered folder's name."""
    match = _NUMBERED.match(folder.name)
    if match is None:
        raise LibraryError(f"{folder.name!r} is not a numbered folder (NNNN-<slug>)")
    return int(match.group(1))


def create_numbered_folder(parent: Path, slug: str, *, at_least: int = 1) -> Path:
    """Create and return `parent/NNNN-<slug>`, NNNN being one more than the highest in use.

    Numbers are unique across slugs, even when several runs create folders at once: the
    scan and the mkdir happen under an exclusive lock on a file in `parent`. `at_least`
    raises the floor, so numbers the database already holds are skipped even when their
    folders are gone.
    """
    check_slug(slug)
    parent.mkdir(parents=True, exist_ok=True)
    with (parent / _LOCK_FILE).open("a") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            number = max(_next_number(parent), at_least)
            folder = parent / numbered_folder_name(number, slug)
            folder.mkdir()
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
    return folder


def create_production_folder(library_root: Path, slug: str, *, at_least: int = 1) -> Path:
    """Create a numbered production folder with every subfolder in PRODUCTION_SUBFOLDERS."""
    folder = create_numbered_folder(library_root, slug, at_least=at_least)
    for name in PRODUCTION_SUBFOLDERS:
        (folder / name).mkdir()
    return folder


def safe_relative_path(path: str) -> PurePosixPath:
    """`path` as a relative path that stays inside its folder, or LibraryError.

    Each segment must start with a letter, digit or underscore and hold only those, `.` and
    `-`, so `..`, hidden files, absolute paths and empty segments can never resolve outside.
    """
    if not path:
        raise LibraryError("a library path can't be empty")
    if path.startswith("/"):
        raise LibraryError(f"library paths are relative to their folder, not absolute: {path!r}")
    segments = path.split("/")
    if ".." in segments:
        raise LibraryError(f"library paths can't climb out of their folder with '..': {path!r}")
    for segment in segments:
        if not _SEGMENT.fullmatch(segment):
            raise LibraryError(f"library path {path!r} has a bad segment {segment!r}")
    return PurePosixPath(path)


def subfolder_path(name: str) -> PurePosixPath:
    """`name` as a path to a file inside one of the production's subfolders, or LibraryError."""
    relative = safe_relative_path(name)
    if len(relative.parts) < 2 or relative.parts[0] not in PRODUCTION_SUBFOLDERS:
        allowed = ", ".join(PRODUCTION_SUBFOLDERS)
        raise LibraryError(f"{name!r} must be a file inside one of: {allowed}")
    return relative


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
