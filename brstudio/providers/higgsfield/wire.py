"""What goes over the wire to Higgsfield, and the shapes the cache keeps.

Read 2026-12-01:
- https://docs.higgsfield.ai/docs/authentication.md
- https://docs.higgsfield.ai/docs/concepts/requests.md
- https://docs.higgsfield.ai/docs/concepts/polling.md
- https://docs.higgsfield.ai/docs/concepts/file-uploads.md
- https://docs.higgsfield.ai/docs/concepts/idempotency.md
- https://docs.higgsfield.ai/docs/concepts/errors.md
- https://docs.higgsfield.ai/docs/concepts/rate-limits.md
- https://docs.higgsfield.ai/docs/concepts/billing-and-retention.md (charges, and the free
  `POST /estimate/{endpoint}` that answers `{"usd": "…"}`, which the live smoke test uses)
- the model pages next to each Higgsfield entry in `models.yaml` (their URLs carry version
  numbers, which Python files may not; see tests/test_no_vendor_model_ids.py)

Every generation is an async request. `POST /<model endpoint>` (the registry's `model_id` is
that endpoint path) answers `{"status": "queued", "request_id": …}`; then
`GET /requests/{request_id}/status` answers with `status` (`queued`, `in_progress`,
`completed`, `failed`, `nsfw`, `canceled`) and, once completed, `images[].url` or `video.url`.
Failed, NSFW and canceled requests aren't charged. Auth is `Authorization: Key <id>:<secret>`.

A submit carries an `Idempotency-Key`: if its answer is lost and the sender retries, Higgsfield
returns the original request instead of charging for another. A repeat of a key returns the
original request even when it failed, so each new submission gets a fresh key.

Input files (a keyframe, an end frame, reference images) go by URL. The adapter asks for a
presigned upload slot (`POST /files/generate-upload-url` with the file's `content_type`), PUTs
the file there with exactly the slot's `upload_headers` (never our credentials), and sends the
slot's `public_url`. A body names each input `input:<role>` until then (`inputs.py`).

Each model family's request body is built in `bodies.py`, by the registry entry's
`request_format`.
"""

import math
import re
from typing import Final

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from brstudio.errors import UnusableInputError

type Body = dict[str, object]

API_BASE: Final = "https://api.higgsfield.ai"
AUTH_HEADER: Final = "Authorization"
IDEMPOTENCY_HEADER: Final = "Idempotency-Key"
UPLOAD_PATH: Final = "/files/generate-upload-url"
KEYFRAME_ROLE: Final = "keyframe"
END_FRAME_ROLE: Final = "end_frame"
INPUT_PREFIX: Final = "input:"

RUNNING: Final = frozenset({"queued", "in_progress"})
COMPLETED: Final = "completed"
NOT_CHARGED: Final = frozenset({"failed", "nsfw", "canceled", "cancelled"})

# Keyframe formats the upload takes, by their leading bytes.
_PNG: Final = b"\x89PNG\r\n\x1a\n"
_JPEG: Final = b"\xff\xd8\xff"
_REQUEST_ID: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}")


def reference_role(number: int) -> str:
    """The input role of the `number`th reference image (1-based, as the prompt's `@image_n`)."""
    return f"reference_{number}"


def placeholder(role: str) -> str:
    """How a body names an input file until its upload URL is known (the request hash's form)."""
    return f"{INPUT_PREFIX}{role}"


def whole_seconds(duration_s: float) -> int:
    """The clip length to ask for: whole seconds covering `duration_s`."""
    return math.ceil(round(duration_s, 6))


def image_content_type(data: bytes, what: str = "keyframe") -> str:
    """The MIME type of a PNG, JPEG or WebP input; UnusableInputError for anything else."""
    if data.startswith(_PNG):
        return "image/png"
    if data.startswith(_JPEG):
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    raise UnusableInputError(f"a {what} must be a PNG, JPEG or WebP image")


def is_request_id(value: str) -> bool:
    """Whether `value` can be a Higgsfield request id (it goes into a URL path)."""
    return _REQUEST_ID.fullmatch(value) is not None


class _Vendor(BaseModel):
    """A part of Higgsfield's response: unknown fields are ignored."""

    model_config = ConfigDict(extra="ignore", frozen=True)


class Accepted(_Vendor):
    """The answer to a submit."""

    request_id: str = Field(min_length=1)


class MediaUrl(_Vendor):
    """Where a finished output can be downloaded."""

    url: str = Field(min_length=1)


class RequestStatus(_Vendor):
    """The answer to a status poll. `error` is free-form; it is only reported."""

    status: str
    images: tuple[MediaUrl, ...] = ()
    video: MediaUrl | None = None
    error: JsonValue = None


class UploadSlot(_Vendor):
    """A presigned place to upload an input file, and the URL to pass on once it's there."""

    public_url: str = Field(min_length=1)
    upload_url: str = Field(min_length=1)
    upload_headers: dict[str, str] = Field(default_factory=dict)


class _Cached(BaseModel):
    """What the cache keeps: closed, so an entry from another shape fails to parse."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class CachedImage(_Cached):
    """A generated still, as cached: its blob hash and pixel size."""

    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    width: int = Field(gt=0)
    height: int = Field(gt=0)


class CachedVideo(_Cached):
    """A generated clip, as cached: its blob hash, pixel size and length."""

    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    width: int = Field(gt=0)
    height: int = Field(gt=0)
    duration_s: float = Field(gt=0, allow_inf_nan=False)
