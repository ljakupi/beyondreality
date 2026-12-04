"""The request body each Higgsfield model family takes, chosen by its registry `request_format`.

Higgsfield's endpoints share the request lifecycle (`wire.py`) but not a body: each model family
documents its own fields. A registry entry names its family with `request_format`, so switching
models is a `models.yaml` edit when the new model speaks one of these formats (ADR 0027). The
model pages, read 2026-12-01, are cited next to each entry in `models.yaml` (their URLs carry
version numbers, which Python files may not; see tests/test_no_vendor_model_ids.py).

Stills:
- `soul`: Soul's `aspect_ratio` and `resolution` (720p or 1080p by the short edge), a pinned
  style, no prompt enhancement, one image, and an optional seed of 1-1,000,000.
- `kling_image`: Kling Image's `aspect_ratio` and `resolution`, always `2k` (the size its
  registry price is for), so a request whose long edge is over 2,048 pixels is refused. The
  endpoint takes no seed and no other field. A seed (a retake) is not sent; it enters the request
  hash as the `take`, so a retake is a new request rather than a cache hit of the old still.
- `reference_image` (#138): `kling_image`'s body plus `image_urls`, the reference images in
  order (the prompt names them `@image_1`…). Kling Image 4.0 edit and Seedream 5.0 Pro edit both
  take it, at `2k`. At least one reference is required; the registry's `max_images` caps them.

Image-to-video clips:
- `kling_sound`: `duration`, `sound` (pinned off) and `cfg_scale` (pinned at its default); the
  output is 720p. No end frame.
- `kling_resolution`: `duration`, `resolution` (pinned at 1080p), `dynamic_range` (pinned at
  SDR) and an optional `end_image_url`. No sound, seed, cfg or aspect-ratio field: the clip takes
  the keyframe's shape.
- `seedance` (#138): `duration`, `resolution` (pinned at 1080p), `bitrate_mode` (pinned high),
  `generate_audio` (pinned off) and an optional `end_image_url`. No seed or aspect-ratio field.

Fields whose defaults could change the output are pinned, so a changed default can't change what
a cached request means. No video format takes a seed, so a request's seed is ignored.
"""

import math
from collections.abc import Mapping
from enum import StrEnum
from typing import Final

from brstudio.config.models import ModelSpec
from brstudio.errors import UnusableInputError, UnusableModelError
from brstudio.providers.higgsfield.wire import (
    END_FRAME_ROLE,
    KEYFRAME_ROLE,
    Body,
    placeholder,
    reference_role,
)


class ImageFormat(StrEnum):
    """The still-image bodies the image adapter builds."""

    SOUL = "soul"
    KLING_IMAGE = "kling_image"
    REFERENCE_IMAGE = "reference_image"


class VideoFormat(StrEnum):
    """The image-to-video bodies the video adapter builds."""

    KLING_SOUND = "kling_sound"
    KLING_RESOLUTION = "kling_resolution"
    SEEDANCE = "seedance"


# Each format's aspect ratios, by the reduced width:height they stand for.
_COMMON_RATIOS: Final = {
    (1, 1): "1:1",
    (16, 9): "16:9",
    (9, 16): "9:16",
    (4, 3): "4:3",
    (3, 4): "3:4",
    (3, 2): "3:2",
    (2, 3): "2:3",
}
ASPECT_RATIOS: Final[Mapping[ImageFormat, Mapping[tuple[int, int], str]]] = {
    ImageFormat.SOUL: _COMMON_RATIOS,
    ImageFormat.KLING_IMAGE: {**_COMMON_RATIOS, (7, 3): "21:9"},
    ImageFormat.REFERENCE_IMAGE: {**_COMMON_RATIOS, (7, 3): "21:9"},
}
_NAMES: Final = {
    ImageFormat.SOUL: "Soul",
    ImageFormat.KLING_IMAGE: "Kling Image",
    ImageFormat.REFERENCE_IMAGE: "the reference-image model",
}

LOW_RESOLUTION: Final = "720p"
HIGH_RESOLUTION: Final = "1080p"
LOW_SHORT_EDGE: Final = 720
HIGH_SHORT_EDGE: Final = 1080
STYLE_ID: Final = "3db34ab5-3439-4317-9e03-08dc30852e69"  # Soul's documented default style
SEED_MIN: Final = 1
SEED_MAX: Final = 1_000_000
STILL_RESOLUTION: Final = "2k"  # the Kling Image size its registry price is for
STILL_LONG_EDGE: Final = 2048
TAKE: Final = "take"  # a seedless still's retake, in the request hash only
CFG_SCALE: Final = 0.5  # the documented default
SOUND: Final = "off"  # narration, music and effects are added in the edit
CLIP_RESOLUTION: Final = "1080p"  # the master's height
DYNAMIC_RANGE: Final = "sdr"  # HDR costs more and the master is SDR
BITRATE_MODE: Final = "high"  # Seedance's documented default, pinned
GENERATE_AUDIO: Final = False  # Seedance makes sound by default; the edit adds its own


def image_format(key: str, spec: ModelSpec) -> ImageFormat:
    """The still body `spec` takes, or UnusableModelError naming the formats there are."""
    try:
        return ImageFormat(spec.request_format or "")
    except ValueError:
        raise UnusableModelError(_unknown_format(key, spec, "image", ImageFormat)) from None


def video_format(key: str, spec: ModelSpec) -> VideoFormat:
    """The clip body `spec` takes, or UnusableModelError naming the formats there are."""
    try:
        return VideoFormat(spec.request_format or "")
    except ValueError:
        raise UnusableModelError(_unknown_format(key, spec, "video", VideoFormat)) from None


def _unknown_format(key: str, spec: ModelSpec, kind: str, known: type[StrEnum]) -> str:
    offered = ", ".join(known)
    return (
        f"models.yaml {key!r} has request_format {spec.request_format!r}; the Higgsfield "
        f"{kind} adapter builds {offered}"
    )


def image_request(  # noqa: PLR0913  (the format, the endpoint and the request's five fields)
    fmt: ImageFormat,
    *,
    endpoint: str,
    prompt: str,
    width: int,
    height: int,
    seed: int | None,
    references: int = 0,
) -> tuple[Body, Body]:
    """The body to submit for a still of `width` x `height`, and what the request hash covers.

    A `reference_image` body names its `references` reference images by input role
    (`input:reference_1`…), which the adapter swaps for their upload URLs. Raises
    UnusableInputError for a shape or size the format doesn't make, a bad seed, or references
    the format can't take.
    """
    ratio = aspect_ratio(fmt, width, height)
    if fmt is ImageFormat.REFERENCE_IMAGE:
        if references < 1:
            raise UnusableInputError(f"{_NAMES[fmt]} needs at least one reference image")
    elif references:
        raise UnusableInputError(f"{_NAMES[fmt]} takes no reference images")
    if fmt is ImageFormat.SOUL:
        soul = _soul_body(prompt, ratio, soul_resolution(width, height), seed)
        return soul, {"endpoint": endpoint, "body": soul}
    body: Body = {"prompt": prompt}
    if references:
        body["image_urls"] = [placeholder(reference_role(n)) for n in range(1, references + 1)]
    body |= {"resolution": still_resolution(width, height), "aspect_ratio": ratio}
    params: Body = {"endpoint": endpoint, "body": body}
    if seed is not None:
        params[TAKE] = seed
    return body, params


def _soul_body(prompt: str, ratio: str, size: str, seed: int | None) -> Body:
    body: Body = {
        "prompt": prompt,
        "aspect_ratio": ratio,
        "resolution": size,
        "enhance_prompt": False,
        "style_id": STYLE_ID,
        "batch_size": 1,
    }
    if seed is not None:
        if not SEED_MIN <= seed <= SEED_MAX:
            raise UnusableInputError(f"seed {seed} is outside {SEED_MIN}-{SEED_MAX}")
        body["seed"] = seed
    return body


def aspect_ratio(fmt: ImageFormat, width: int, height: int) -> str:
    """The format's name for the shape `width` x `height`, which must be exactly one it makes."""
    divisor = math.gcd(width, height)
    shape = (width // divisor, height // divisor)
    offered = ASPECT_RATIOS[fmt]
    if shape not in offered:
        names = ", ".join(offered.values())
        raise UnusableInputError(
            f"{width}x{height} isn't an aspect ratio {_NAMES[fmt]} makes ({names})"
        )
    return offered[shape]


def soul_resolution(width: int, height: int) -> str:
    """720p for a short edge up to 720 pixels, 1080p up to 1080; anything larger is refused."""
    short = min(width, height)
    if short <= LOW_SHORT_EDGE:
        return LOW_RESOLUTION
    if short <= HIGH_SHORT_EDGE:
        return HIGH_RESOLUTION
    raise UnusableInputError(f"{width}x{height} is larger than Soul makes (1080p)")


def still_resolution(width: int, height: int) -> str:
    """2k for a long edge up to 2,048 pixels; larger sizes cost more and are refused."""
    if max(width, height) <= STILL_LONG_EDGE:
        return STILL_RESOLUTION
    raise UnusableInputError(
        f"{width}x{height} is larger than the {STILL_RESOLUTION} still Kling Image is priced at"
    )


def video_body(
    fmt: VideoFormat,
    *,
    prompt: str,
    image_url: str,
    duration_s: int,
    end_image_url: str | None = None,
) -> Body:
    """A clip of whole seconds from the keyframe at `image_url`, without sound, ending on
    `end_image_url` if given. UnusableInputError if the format takes no end frame."""
    body: Body = {"prompt": prompt, "image_url": image_url, "duration": duration_s}
    if fmt is VideoFormat.KLING_SOUND:
        if end_image_url is not None:
            raise UnusableInputError(f"the {fmt.value} body takes no end frame")
        return {**body, "sound": SOUND, "cfg_scale": CFG_SCALE}
    if end_image_url is not None:
        body["end_image_url"] = end_image_url
    if fmt is VideoFormat.SEEDANCE:
        return {
            **body,
            "resolution": CLIP_RESOLUTION,
            "bitrate_mode": BITRATE_MODE,
            "generate_audio": GENERATE_AUDIO,
        }
    return {**body, "resolution": CLIP_RESOLUTION, "dynamic_range": DYNAMIC_RANGE}


def video_request(
    fmt: VideoFormat, *, endpoint: str, prompt: str, duration_s: int, end_frame: bool = False
) -> tuple[Body, Body]:
    """The body to submit, with each input file named by its role, and what the hash covers.

    Upload URLs differ on every upload, so the files' SHA-256s (the call's `inputs`) stand for
    them in the hash; the adapter swaps in the URLs when it submits.
    """
    body = video_body(
        fmt,
        prompt=prompt,
        image_url=placeholder(KEYFRAME_ROLE),
        duration_s=duration_s,
        end_image_url=placeholder(END_FRAME_ROLE) if end_frame else None,
    )
    return body, {"endpoint": endpoint, "body": body}


def video_params(
    fmt: VideoFormat, *, endpoint: str, prompt: str, duration_s: int, end_frame: bool = False
) -> Body:
    """What the request hash covers for a clip (`video_request`'s second half)."""
    return video_request(
        fmt, endpoint=endpoint, prompt=prompt, duration_s=duration_s, end_frame=end_frame
    )[1]
