"""The content-addressed provider cache under `library/_cache/`, so a rerun never pays twice.

- `responses/<h[:2]>/<h>.json`: a provider's JSON response, keyed by its request hash.
- `blobs/<d[:2]>/<d>`: media bytes, keyed by their own SHA-256, so identical files are stored once.

Every write goes to a temp file in the target folder, is flushed to disk, and is renamed into
place. Readers only open final names, so a crash mid-write leaves no readable entry, and a
rewrite either fully replaces an entry or leaves the old one untouched.
"""

import json
import os
import re
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import BinaryIO

from brstudio.errors import CacheError
from brstudio.hashing import canonical_json, sha256_file, sha256_hex

_SHA256 = re.compile(r"[0-9a-f]{64}")
_CHUNK = 1024 * 1024


class ResponseCache:
    """Stores provider responses and media by hash. `root` is usually `library/_cache`."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def get_json(self, request_hash: str) -> object | None:
        """The cached response for `request_hash`, or None when there's none."""
        path = self._response_path(request_hash)
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        try:
            value: object = json.loads(text)
        except json.JSONDecodeError as error:
            raise CacheError(f"cache entry {path} is corrupt: {error}") from error
        return value

    def put_json(self, request_hash: str, response: object) -> None:
        """Store `response` (JSON values only) for `request_hash`, replacing any older entry."""
        path = self._response_path(request_hash)
        data = canonical_json(response).encode("utf-8")
        _atomic_write(path, lambda file: file.write(data))

    def put_blob(self, data: bytes) -> str:
        """Store `data` and return its SHA-256, which is also its key."""
        digest = sha256_hex(data)
        path = self._blob_path(digest)
        if not path.exists():
            _atomic_write(path, lambda file: file.write(data))
        return digest

    def put_blob_file(self, source: Path) -> str:
        """Copy the file at `source` into the store and return its SHA-256."""
        digest = sha256_file(source)
        path = self._blob_path(digest)
        if not path.exists():
            with source.open("rb") as reader:
                _atomic_write(path, lambda file: _copy(reader, file))
        return digest

    def blob_path(self, digest: str, *, verify: bool = False) -> Path | None:
        """Where the blob with this SHA-256 is, or None. `verify` re-hashes the file first."""
        path = self._blob_path(digest)
        if not path.is_file():
            return None
        if verify and sha256_file(path) != digest:
            raise CacheError(f"cached blob {path} no longer matches its hash")
        return path

    def _response_path(self, request_hash: str) -> Path:
        key = _check_sha256(request_hash)
        return self.root / "responses" / key[:2] / f"{key}.json"

    def _blob_path(self, digest: str) -> Path:
        key = _check_sha256(digest)
        return self.root / "blobs" / key[:2] / key


def _check_sha256(key: str) -> str:
    # Keys become file names, so anything but 64 hex characters (such as `../`) is refused.
    if not _SHA256.fullmatch(key):
        raise CacheError(f"cache key {key!r} is not a SHA-256 (64 lowercase hex characters)")
    return key


def _copy(reader: BinaryIO, writer: BinaryIO) -> None:
    while chunk := reader.read(_CHUNK):
        writer.write(chunk)


def _atomic_write(path: Path, write: Callable[[BinaryIO], object]) -> None:
    """Write through a temp file in the same folder, flush it to disk, then rename it into place."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(dir=path.parent, prefix=f".tmp-{path.name}-")
    temp = Path(temp_name)
    try:
        with os.fdopen(fd, "wb") as file:
            write(file)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temp, path)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise
