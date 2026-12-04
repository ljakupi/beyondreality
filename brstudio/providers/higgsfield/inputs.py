"""The files a Higgsfield request carries: a keyframe, an end frame, reference images (#138).

Each file is read once, when the request is planned: its bytes, SHA-256 and MIME type. The
request hash covers each file's role and SHA-256 (the call's `inputs`), and the body names it
`input:<role>` until `submit()`, after the budget is reserved, uploads it and puts in its URL.

A request uploads each distinct file once, so a reference used twice, or an end frame that is the
keyframe, goes up once. Uploads aren't reused across requests: Higgsfield doesn't document how
long an uploaded file's URL lasts (ADR 0031).
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from brstudio.config.secrets import Secret
from brstudio.errors import UnusableInputError
from brstudio.hashing import sha256_hex
from brstudio.providers.higgsfield.client import HiggsfieldClient
from brstudio.providers.higgsfield.wire import (
    END_FRAME_ROLE,
    INPUT_PREFIX,
    KEYFRAME_ROLE,
    Body,
    image_content_type,
)

# The body fields that carry input files, by URL (bodies.py).
INPUT_FIELDS: Final = frozenset({"image_url", "end_image_url", "image_urls"})


@dataclass(frozen=True, slots=True)
class InputFile:
    """One input file, read once: its role in the request, bytes, SHA-256 and MIME type."""

    role: str
    data: bytes
    sha256: str
    content_type: str


def load_input(path: Path, role: str) -> InputFile:
    """The image at `path` as `role`, or UnusableInputError if it can't be read or isn't one."""
    what = describe(role)
    try:
        data = path.read_bytes()
    except OSError as error:
        raise UnusableInputError(f"can't read the {what} {path}: {error}") from error
    return InputFile(role, data, sha256_hex(data), image_content_type(data, what))


def describe(role: str) -> str:
    """A role in words, for errors: "keyframe", "end frame", "reference image 2"."""
    if role == KEYFRAME_ROLE:
        return "keyframe"
    if role == END_FRAME_ROLE:
        return "end frame"
    return role.replace("_", " image ", 1)


def input_hashes(files: Iterable[InputFile]) -> dict[str, str]:
    """What the request hash covers for the files: each role's SHA-256."""
    return {file.role: file.sha256 for file in files}


async def upload_inputs(
    client: HiggsfieldClient, auth: Secret, files: Sequence[InputFile]
) -> dict[str, str]:
    """Each file's URL by role, uploading each distinct file (by SHA-256) once."""
    by_digest: dict[str, str] = {}
    urls: dict[str, str] = {}
    for file in files:
        if file.sha256 not in by_digest:
            by_digest[file.sha256] = await client.upload(auth, file.data, file.content_type)
        urls[file.role] = by_digest[file.sha256]
    return urls


def with_urls(body: Mapping[str, object], urls: Mapping[str, str]) -> Body:
    """`body` with each input field's `input:<role>` replaced by that role's uploaded URL.

    Only the documented input fields are touched, so a prompt that happens to read `input:…` is
    sent as written. A placeholder without an uploaded file is refused rather than sent.
    """
    return {
        key: _with_url(value, urls) if key in INPUT_FIELDS else value for key, value in body.items()
    }


def _with_url(value: object, urls: Mapping[str, str]) -> object:
    if isinstance(value, list):
        return [_with_url(item, urls) for item in value]
    if isinstance(value, str) and value.startswith(INPUT_PREFIX):
        role = value.removeprefix(INPUT_PREFIX)
        if role not in urls:
            raise UnusableInputError(f"the request names the {describe(role)} but carries none")
        return urls[role]
    return value
