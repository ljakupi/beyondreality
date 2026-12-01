"""Find a recorded file in its production folder and check it still has its recorded hash."""

from pathlib import Path

from brstudio.errors import LibraryIntegrityError
from brstudio.hashing import sha256_file, sha256_hex
from brstudio.library import safe_relative_path


def recorded_path(folder: Path, relative: str) -> Path:
    """`folder/relative`, refusing a path that would leave the folder (even one read from a row)."""
    return folder / safe_relative_path(relative)


def read_verified(folder: Path, relative: str, sha256: str) -> bytes:
    """The bytes of a recorded file, once they're known to hash to `sha256`."""
    path = recorded_path(folder, relative)
    try:
        data = path.read_bytes()
    except FileNotFoundError as error:
        raise LibraryIntegrityError(f"{path} is missing") from error
    _require_match(path, sha256_hex(data), sha256)
    return data


def verify_file(folder: Path, relative: str, sha256: str) -> Path:
    """The path of a recorded file, once it's known to hash to `sha256` (read in chunks)."""
    path = recorded_path(folder, relative)
    if not path.is_file():
        raise LibraryIntegrityError(f"{path} is missing")
    _require_match(path, sha256_file(path), sha256)
    return path


def _require_match(path: Path, actual: str, expected: str) -> None:
    if actual != expected:
        raise LibraryIntegrityError(
            f"{path} no longer matches its recorded SHA-256 ({expected[:12]}…, now {actual[:12]}…)"
        )
