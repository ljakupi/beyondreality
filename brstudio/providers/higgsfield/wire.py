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

Image-to-video takes the keyframe as a URL. The adapter asks for a presigned upload slot
(`POST /files/generate-upload-url` with the file's `content_type`), PUTs the file there with
exactly the slot's `upload_headers` (never our credentials), and sends the slot's `public_url`.

The image adapter speaks the Soul still-image request shape and the video adapter the Kling
image-to-video one; a registry key must point at an endpoint that takes those fields. Fields
whose defaults could change the output are pinned (`enhance_prompt`, the style, `batch_size`,
`sound`, `cfg_scale`), so a changed default can't change what a cached request means.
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
INPUT_PREFIX: Final = "input:"

# Soul's aspect ratios, by the reduced width:height they stand for.
ASPECT_RATIOS: Final = {
    (1, 1): "1:1",
    (16, 9): "16:9",
    (9, 16): "9:16",
    (4, 3): "4:3",
    (3, 4): "3:4",
    (3, 2): "3:2",
    (2, 3): "2:3",
}
LOW_RESOLUTION: Final = "720p"
HIGH_RESOLUTION: Final = "1080p"
LOW_SHORT_EDGE: Final = 720
HIGH_SHORT_EDGE: Final = 1080
STYLE_ID: Final = "3db34ab5-3439-4317-9e03-08dc30852e69"  # Soul's documented default style
SEED_MIN: Final = 1
SEED_MAX: Final = 1_000_000
CFG_SCALE: Final = 0.5  # the documented default
SOUND: Final = "off"  # narration, music and effects are added in the edit

RUNNING: Final = frozenset({"queued", "in_progress"})
COMPLETED: Final = "completed"
NOT_CHARGED: Final = frozenset({"failed", "nsfw", "canceled", "cancelled"})

# Keyframe formats the upload takes, by their leading bytes.
_PNG: Final = b"\x89PNG\r\n\x1a\n"
_JPEG: Final = b"\xff\xd8\xff"
_REQUEST_ID: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}")


def image_body(*, prompt: str, width: int, height: int, seed: int | None) -> Body:
    """A still of `width` x `height`, as Soul's aspect ratio and resolution.

    Raises UnusableInputError for a shape Soul doesn't make or a seed outside its range.
    """
    body: Body = {
        "prompt": prompt,
        "aspect_ratio": aspect_ratio(width, height),
        "resolution": resolution(width, height),
        "enhance_prompt": False,
        "style_id": STYLE_ID,
        "batch_size": 1,
    }
    if seed is not None:
        if not SEED_MIN <= seed <= SEED_MAX:
            raise UnusableInputError(f"seed {seed} is outside {SEED_MIN}-{SEED_MAX}")
        body["seed"] = seed
    return body


def aspect_ratio(width: int, height: int) -> str:
    """Soul's name for the shape `width` x `height`, which must be exactly one it makes."""
    divisor = math.gcd(width, height)
    shape = (width // divisor, height // divisor)
    if shape not in ASPECT_RATIOS:
        offered = ", ".join(ASPECT_RATIOS.values())
        raise UnusableInputError(f"{width}x{height} isn't an aspect ratio Soul makes ({offered})")
    return ASPECT_RATIOS[shape]


def resolution(width: int, height: int) -> str:
    """720p for a short edge up to 720 pixels, 1080p up to 1080; anything larger is refused."""
    short = min(width, height)
    if short <= LOW_SHORT_EDGE:
        return LOW_RESOLUTION
    if short <= HIGH_SHORT_EDGE:
        return HIGH_RESOLUTION
    raise UnusableInputError(f"{width}x{height} is larger than Soul makes (1080p)")


def video_body(*, prompt: str, image_url: str, duration_s: int) -> Body:
    """A clip of whole seconds that starts on the keyframe at `image_url`, without sound."""
    return {
        "prompt": prompt,
        "image_url": image_url,
        "duration": duration_s,
        "sound": SOUND,
        "cfg_scale": CFG_SCALE,
    }


def video_params(*, endpoint: str, prompt: str, duration_s: int) -> Body:
    """What the request hash covers: the body with the keyframe named by its input role.

    The upload URL differs on every upload, so the keyframe's SHA-256 (the call's `inputs`)
    stands for it instead.
    """
    body = video_body(
        prompt=prompt, image_url=f"{INPUT_PREFIX}{KEYFRAME_ROLE}", duration_s=duration_s
    )
    return {"endpoint": endpoint, "body": body}


def whole_seconds(duration_s: float) -> int:
    """The clip length to ask for: whole seconds covering `duration_s`."""
    return math.ceil(round(duration_s, 6))


def image_content_type(data: bytes) -> str:
    """The MIME type of a PNG, JPEG or WebP keyframe; UnusableInputError for anything else."""
    if data.startswith(_PNG):
        return "image/png"
    if data.startswith(_JPEG):
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    raise UnusableInputError("a keyframe must be a PNG, JPEG or WebP image")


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
