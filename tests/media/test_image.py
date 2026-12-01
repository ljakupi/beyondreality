from pathlib import Path

import pytest

from brstudio.errors import MediaProbeError
from brstudio.media.image import image_suffix


@pytest.mark.parametrize(
    ("head", "suffix"),
    [
        (b"\x89PNG\r\n\x1a\n" + b"\x00" * 8, ".png"),
        (b"\xff\xd8\xff\xe0" + b"\x00" * 12, ".jpg"),
        (b"RIFF\x24\x00\x00\x00WEBPVP8 ", ".webp"),
    ],
)
def test_image_suffix_names_the_format_from_its_first_bytes(
    tmp_path: Path, head: bytes, suffix: str
) -> None:
    path = tmp_path / "blob"
    path.write_bytes(head)

    assert image_suffix(path) == suffix


def test_image_suffix_refuses_a_file_that_isnt_a_still(tmp_path: Path) -> None:
    path = tmp_path / "blob"
    path.write_bytes(b"RIFF\x24\x00\x00\x00WAVEfmt ")

    with pytest.raises(MediaProbeError, match="isn't a PNG, JPEG or WebP"):
        image_suffix(path)
