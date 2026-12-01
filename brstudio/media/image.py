"""What kind of still a file is, from its first bytes: the extension to give it in the library.

Cached media has no extension (the blob store names files by hash), and image providers may
answer in PNG, JPEG or WebP.
"""

from pathlib import Path

from brstudio.errors import MediaProbeError

_SIGNATURES: tuple[tuple[bytes, int, str], ...] = (
    (b"\x89PNG\r\n\x1a\n", 0, ".png"),
    (b"\xff\xd8\xff", 0, ".jpg"),
    (b"WEBP", 8, ".webp"),  # after "RIFF" and the size
)


def image_suffix(path: Path) -> str:
    """The extension for the still at `path`: .png, .jpg or .webp. Raises MediaProbeError."""
    with path.open("rb") as file:
        head = file.read(16)
    for signature, offset, suffix in _SIGNATURES:
        if head[offset : offset + len(signature)] == signature:
            if suffix == ".webp" and not head.startswith(b"RIFF"):
                continue
            return suffix
    raise MediaProbeError(f"{path} isn't a PNG, JPEG or WebP image")
