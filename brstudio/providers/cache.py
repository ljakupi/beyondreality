"""The content-addressed provider cache under `library/_cache/`, so a rerun never pays twice.

- `responses/<h[:2]>/<h>.json`: a provider's JSON response, keyed by its request hash.
- `blobs/<d[:2]>/<d>`: media bytes, keyed by the SHA-256 of exactly the bytes stored, so
  identical files share one entry.

Every write goes to a temp file next to its target, is flushed with fsync, and is renamed into
place with `os.replace`. Readers only open final names, so a crash mid-write leaves no readable
entry, and a rewrite either fully replaces an entry or leaves the old one untouched. The folder
itself isn't fsynced, and on macOS fsync doesn't force the disk cache (F_FULLFSYNC would), so a
power cut can lose a just-written entry. For a cache that only costs a repeat call.
"""

import hashlib
import json
import os
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import BinaryIO

from brstudio.errors import CacheError
from brstudio.hashing import CHUNK_SIZE, canonical_json, is_sha256, sha256_file, sha256_hex


class ResponseCache:
    """Stores provider responses and media by hash. `root` is usually `library/_cache`."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def get_json(self, request_hash: str) -> object | None:
        """The cached response for `request_hash`, or None when there's none."""
        path = self._response_path(request_hash)
        try:
            data = path.read_bytes()
        except FileNotFoundError:
            return None
        try:
            value: object = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise CacheError(f"cache entry {path} is corrupt: {error}") from error
        return value

    def put_json(self, request_hash: str, response: object) -> None:
        """Store `response` (JSON values only) for `request_hash`, replacing any older entry."""
        path = self._response_path(request_hash)
        data = canonical_json(response).encode("utf-8")
        _atomic_write(path, lambda file: file.write(data))

    def put_blob(self, data: bytes) -> str:
        """Store `data` and return its SHA-256, which is also its key.

        An intact existing entry is kept in place, so hard links to it stay shared; a damaged
        one is replaced, so storing the bytes again repairs it.
        """
        digest = sha256_hex(data)
        if not self._intact(digest, len(data)):
            _atomic_write(self._blob_path(digest), lambda file: file.write(data), read_only=True)
        return digest

    def put_blob_file(self, source: Path) -> str:
        """Copy the file at `source` into the store and return the SHA-256 of what was stored.

        The file is hashed while it's copied, in one pass, so a source that changes during the
        copy (a download still being written) is still filed under the hash of the bytes kept.
        As with `put_blob`, an intact existing entry is kept and a damaged one replaced.
        """
        staging = self.root / "blobs"
        digest = hashlib.sha256()

        def copy(file: BinaryIO) -> None:
            with source.open("rb") as reader:
                while chunk := reader.read(CHUNK_SIZE):
                    digest.update(chunk)
                    file.write(chunk)

        temp = _write_temp(staging, copy, read_only=True)
        try:
            if self._intact(digest.hexdigest(), temp.stat().st_size):
                temp.unlink()
                return digest.hexdigest()
            path = self._blob_path(digest.hexdigest())
            path.parent.mkdir(parents=True, exist_ok=True)
            os.replace(temp, path)
        except BaseException:
            temp.unlink(missing_ok=True)
            raise
        return digest.hexdigest()

    def _intact(self, digest: str, size: int) -> bool:
        """Whether the blob for `digest` exists, has `size` bytes and still hashes to it."""
        path = self._blob_path(digest)
        return path.is_file() and path.stat().st_size == size and sha256_file(path) == digest

    def blob_path(self, digest: str, *, verify: bool = False) -> Path | None:
        """Where the blob with this SHA-256 is, or None. `verify` re-hashes the file first.

        A blob that fails verification can be repaired by storing the same bytes again.
        """
        path = self._blob_path(digest)
        if not path.is_file():
            return None
        if verify and sha256_file(path) != digest:
            raise CacheError(f"cached blob {path} no longer matches its hash")
        return path

    def _response_path(self, request_hash: str) -> Path:
        key = _check_key(request_hash)
        return self.root / "responses" / key[:2] / f"{key}.json"

    def _blob_path(self, digest: str) -> Path:
        key = _check_key(digest)
        return self.root / "blobs" / key[:2] / key


def _check_key(key: str) -> str:
    # Keys become file names, so anything but 64 hex characters (such as `../`) is refused.
    if not is_sha256(key):
        raise CacheError(f"cache key {key!r} is not a SHA-256 (64 lowercase hex characters)")
    return key


def _write_temp(
    folder: Path, write: Callable[[BinaryIO], object], *, read_only: bool = False
) -> Path:
    """Write a new temp file in `folder` and flush it to disk; remove it if anything fails.

    `read_only` makes it 0444, so a hard link to the stored blob can't change it in place.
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


def _atomic_write(
    path: Path, write: Callable[[BinaryIO], object], *, read_only: bool = False
) -> None:
    """Write through a temp file next to `path`, then rename it into place."""
    temp = _write_temp(path.parent, write, read_only=read_only)
    try:
        os.replace(temp, path)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise
