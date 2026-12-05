"""The ring sketch: a plain, high-contrast composition reference for an image model (#149).

The frame is ray-cast at a fraction of its size (`scale`) and enlarged by repeating pixels:
the sketch guides composition, not detail, and a full-size cast in pure Python is slow.
"""

from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType

from brstudio.media.png import write_png
from brstudio.media.ring_geometry import Camera, Pixel, Rings, Vec, render

COLOURS: Mapping[Pixel, tuple[int, int, int]] = MappingProxyType(
    {
        Pixel.SKY: (22, 32, 64),  # a dark night-blue sky
        Pixel.BAND: (238, 236, 226),  # sunlit ring material
        Pixel.GAP: (2, 2, 4),  # ring material in Earth's shadow, near black
        Pixel.GROUND: (70, 62, 48),  # the ground below the horizon
    }
)
DEFAULT_SCALE = 2


def write_ring_sketch(
    path: Path, camera: Camera, rings: Rings, sun: Vec, *, scale: int = DEFAULT_SCALE
) -> None:
    """Draw what `camera` sees of `rings` lit by `sun`, at the camera's size, as a PNG."""
    small = Camera(
        camera.latitude,
        camera.azimuth,
        camera.altitude,
        camera.fov,
        width=camera.width // scale,
        height=camera.height // scale,
    )
    rows = []
    for pixels in render(small, rings, sun):
        row = b"".join(bytes(COLOURS[p]) * scale for p in pixels)
        row += row[-3:] * (camera.width - len(row) // 3)  # a width that isn't a multiple
        rows.extend([row] * scale)
    rows += rows[-1:] * (camera.height - len(rows))
    write_png(path, camera.width, camera.height, rows)
