"""The ring sketch as a PNG: the composition reference `br sketch rings` writes."""

import struct
import zlib
from pathlib import Path

from brstudio.media.png import write_png
from brstudio.media.ring_geometry import Camera, Pixel, Rings, sun_direction
from brstudio.media.sketch import COLOURS, write_ring_sketch


def _png_size(path: Path) -> tuple[int, int]:
    data = path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    width, height = struct.unpack(">II", data[16:24])
    return width, height


def _pixels(path: Path) -> list[bytes]:
    """The image's RGB rows (filter byte dropped), for an unfiltered 8-bit RGB PNG."""
    data = path.read_bytes()
    width, height = _png_size(path)
    chunks, offset = b"", 8
    while offset < len(data):
        length = struct.unpack(">I", data[offset : offset + 4])[0]
        kind = data[offset + 4 : offset + 8]
        if kind == b"IDAT":
            chunks += data[offset + 8 : offset + 8 + length]
        offset += 12 + length
    raw = zlib.decompress(chunks)
    stride = 1 + 3 * width
    return [raw[y * stride + 1 : (y + 1) * stride] for y in range(height)]


def test_write_png_writes_a_valid_rgb_image(tmp_path: Path) -> None:
    path = tmp_path / "x.png"

    write_png(path, 2, 1, [bytes([255, 0, 0, 0, 0, 255])])

    assert _png_size(path) == (2, 1)
    assert _pixels(path) == [bytes([255, 0, 0, 0, 0, 255])]


def test_write_ring_sketch_writes_a_full_hd_png(tmp_path: Path) -> None:
    camera = Camera(latitude=15, azimuth=180, altitude=45, fov=100)
    path = tmp_path / "rings.png"

    write_ring_sketch(path, camera, Rings(), sun_direction(0, 172), scale=8)

    assert _png_size(path) == (1920, 1080)


def test_write_ring_sketch_paints_the_band_the_gap_and_the_ground(tmp_path: Path) -> None:
    camera = Camera(latitude=20, azimuth=180, altitude=50, fov=110)
    path = tmp_path / "rings.png"

    write_ring_sketch(path, camera, Rings(), sun_direction(0, 172), scale=10)

    colours = {bytes(row[x : x + 3]) for row in _pixels(path) for x in range(0, len(row), 3)}
    assert {bytes(COLOURS[p]) for p in (Pixel.SKY, Pixel.BAND, Pixel.GAP)} <= colours
