"""A minimal PNG writer for 8-bit RGB images, with the standard library alone (#149)."""

import struct
import zlib
from collections.abc import Sequence
from pathlib import Path

from brstudio.files import atomic_write_bytes

SIGNATURE = b"\x89PNG\r\n\x1a\n"


def write_png(path: Path, width: int, height: int, rows: Sequence[bytes]) -> None:
    """Write `rows` (each `width` RGB pixels, top to bottom) as a PNG at `path`, atomically."""
    if len(rows) != height or any(len(row) != 3 * width for row in rows):
        raise ValueError(f"expected {height} rows of {3 * width} bytes")
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)  # 8-bit RGB, no interlace
    raw = b"".join(b"\x00" + row for row in rows)  # filter type 0 on every row
    data = SIGNATURE + _chunk(b"IHDR", header) + _chunk(b"IDAT", zlib.compress(raw, 6))
    atomic_write_bytes(path, data + _chunk(b"IEND", b""))


def _chunk(kind: bytes, payload: bytes) -> bytes:
    crc = zlib.crc32(kind + payload) & 0xFFFFFFFF
    return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", crc)
