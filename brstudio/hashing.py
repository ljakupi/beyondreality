"""Stable hashing: canonical JSON and SHA-256 of bytes and files.

Request hashes key the provider cache, and file hashes are stored next to every path in the
database, so both must be the same on every run and every machine.
"""

import hashlib
import json
import re
from pathlib import Path

# How much of a file to read at a time when hashing or copying it.
CHUNK_SIZE = 1024 * 1024
_SHA256_HEX = re.compile(r"[0-9a-f]{64}")


def canonical_json(value: object) -> str:
    """The one JSON text for `value`: sorted keys, no spaces, UTF-8 kept, no NaN or infinity.

    Raises TypeError for anything JSON can't hold exactly (Decimal, sets, bytes, non-string
    keys) and ValueError for NaN or infinity. These are bugs in the caller, not runtime events.
    Note that 1 and 1.0 give different text: pass values exactly as they will be sent.
    """
    _check_keys(value)
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )


def _check_keys(value: object) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise TypeError(f"JSON object keys must be strings, not {key!r}")
            _check_keys(item)
    elif isinstance(value, list | tuple):
        for item in value:
            _check_keys(item)


def is_sha256(text: str) -> bool:
    """True when `text` is a SHA-256 written as 64 lowercase hex characters."""
    return _SHA256_HEX.fullmatch(text) is not None


def sha256_hex(data: bytes) -> str:
    """The SHA-256 of `data` as 64 lowercase hex characters."""
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path, *, chunk_size: int = CHUNK_SIZE) -> str:
    """The SHA-256 of a file's contents, read in chunks so large media never loads at once."""
    digest = hashlib.sha256()
    with path.open("rb") as file:
        while chunk := file.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()
