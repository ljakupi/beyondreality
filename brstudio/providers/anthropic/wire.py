"""What goes over the wire to Anthropic's Messages API, and the `Reply` the cache keeps.

Read 2026-11-30:
- the Messages request and response shape, from Anthropic's API reference (cURL examples)
- https://platform.claude.com/docs/en/build-with-claude/structured-outputs
- https://platform.claude.com/docs/en/build-with-claude/vision
- https://platform.claude.com/docs/en/api/errors

The request body is what the request hash covers, so an image appears in it as a placeholder
naming its input role (`input:image_1`), and the hash covers the image's SHA-256 through the
call's `inputs`. `with_image_data` swaps the base64 in only when the request is sent, so neither
the hash nor anything logged carries the image bytes.

API version 2026-10-21 refuses `temperature`, `top_p` and `top_k`, and Claude Opus 5.5 always
thinks (no `thinking` field is sent); `output_config.effort` sets how hard it works.

The API version travels as a header, outside the hashed body, on purpose: a cached answer from
an earlier version is still parsed as a `Reply` and validated against the contract on every hit,
so bumping the version can't serve anything unusable, and doesn't throw away paid answers.
"""

import base64
import copy
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from pydantic import BaseModel, ConfigDict, Field

from brstudio.errors import UnusableInputError
from brstudio.hashing import sha256_hex
from brstudio.providers.base import CriticRequest

type Body = dict[str, object]

API_VERSION: Final = "2026-10-21"
# The Claude API takes images up to 10 MB each once base64-encoded, and requests up to 128 MB;
# the images may use all but a margin for the text.
MAX_IMAGE_BASE64_BYTES: Final = 10 * 1024 * 1024
MAX_REQUEST_IMAGE_BYTES: Final = 120 * 1024 * 1024
INPUT_PREFIX: Final = "input:"
END_TURN: Final = "end_turn"

# Leading bytes of each format Anthropic reads.
_SIGNATURES: Final = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
)


@dataclass(frozen=True, slots=True)
class Image:
    """One image to grade: its input role, media type, SHA-256 and bytes."""

    role: str
    media_type: str
    sha256: str
    data: bytes


def load_images(
    paths: Sequence[Path],
    *,
    max_images: int,
    max_base64_bytes: int = MAX_IMAGE_BASE64_BYTES,
    max_request_bytes: int = MAX_REQUEST_IMAGE_BYTES,
) -> tuple[Image, ...]:
    """Read each image, checking it is one Anthropic takes. Raises UnusableInputError.

    Pixel size isn't checked: Anthropic scales a large image down (and costs it at the model's
    `max_image_tokens`), and refuses only one over 8000 px a side, for $0.
    """
    if len(paths) > max_images:
        raise UnusableInputError(
            f"{len(paths)} images, but the model takes at most {max_images} in one request"
        )
    images = tuple(
        _image(path, f"image_{n}", max_base64_bytes) for n, path in enumerate(paths, start=1)
    )
    total = sum(_base64_size(image.data) for image in images)
    if total > max_request_bytes:
        raise UnusableInputError(
            f"the images come to {total} bytes once base64-encoded, more than one request "
            f"takes ({max_request_bytes}); grade them in smaller batches"
        )
    return images


def _base64_size(data: bytes) -> int:
    return 4 * ((len(data) + 2) // 3)


def _image(path: Path, role: str, max_base64_bytes: int) -> Image:
    try:
        data = path.read_bytes()
    except OSError as error:
        raise UnusableInputError(f"{path}: can't read the image: {error.strerror}") from error
    media_type = _media_type(data)
    if media_type is None:
        raise UnusableInputError(f"{path}: Anthropic reads only PNG, JPEG, GIF or WebP images")
    encoded = _base64_size(data)
    if encoded > max_base64_bytes:
        raise UnusableInputError(
            f"{path}: {encoded} bytes once base64-encoded, larger than {max_base64_bytes}"
        )
    return Image(role, media_type, sha256_hex(data), data)


def _media_type(data: bytes) -> str | None:
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return next((kind for magic, kind in _SIGNATURES if data.startswith(magic)), None)


@dataclass(frozen=True, slots=True)
class Shape:
    """How to ask: the vendor model, the output cap, the effort and the answer's schema."""

    model_id: str
    max_tokens: int
    effort: str
    schema: dict[str, object]


def request_body(request: CriticRequest, shape: Shape, images: Sequence[Image]) -> Body:
    """The JSON for `POST /v1/messages`, with each image as a placeholder for its role."""
    content: list[object] = [
        {
            "type": "image",
            "source": {
                "type": "base64",
                "media_type": image.media_type,
                "data": f"{INPUT_PREFIX}{image.role}",
            },
        }
        for image in images
    ]
    if request.subject.strip():
        content.append({"type": "text", "text": request.subject})
    return {
        "model": shape.model_id,
        "max_tokens": shape.max_tokens,
        "system": request.rubric,
        "messages": [{"role": "user", "content": content}],
        "output_config": {
            "effort": shape.effort,
            "format": {"type": "json_schema", "schema": shape.schema},
        },
    }


def with_image_data(body: Body, images: Sequence[Image]) -> Body:
    """A copy of `body` with each image placeholder replaced by the image as base64."""
    encoded = {
        f"{INPUT_PREFIX}{image.role}": base64.standard_b64encode(image.data).decode("ascii")
        for image in images
    }
    sent = copy.deepcopy(body)
    for message in _dicts(sent.get("messages")):
        for block in _dicts(message.get("content")):
            source = block.get("source")
            if block.get("type") == "image" and isinstance(source, dict):
                source["data"] = encoded[str(source["data"])]
    return sent


def _dicts(value: object) -> list[dict[str, object]]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


class _Vendor(BaseModel):
    """A part of Anthropic's response: unknown fields are ignored."""

    model_config = ConfigDict(extra="ignore", frozen=True)


class ContentBlock(_Vendor):
    """One block of the answer: `text`, `thinking` (empty unless summarised), and others."""

    type: str
    text: str | None = None


class StopDetails(_Vendor):
    """Why the model declined, when `stop_reason` is `refusal`."""

    category: str | None = None
    explanation: str | None = None


class Usage(_Vendor):
    """Token counts. `input_tokens` excludes cache reads and writes; output includes thinking."""

    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    cache_read_input_tokens: int | None = Field(default=None, ge=0)
    cache_creation_input_tokens: int | None = Field(default=None, ge=0)


class MessageBody(_Vendor):
    """A Message object, as `POST /v1/messages` returns it."""

    id: str
    model: str
    content: tuple[ContentBlock, ...] = ()
    stop_reason: str | None = None
    stop_details: StopDetails | None = None
    usage: Usage | None = None


class Reply(BaseModel):
    """The parsed answer, as cached: what the adapter returns and what it was charged for."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    message_id: str
    model: str
    stop_reason: str | None
    refusal_category: str | None
    refusal_explanation: str | None
    text: str
    usage_reported: bool  # False: the counts below are 0 and the call is costed at its estimate
    input_tokens: int = Field(ge=0)
    cache_read_tokens: int = Field(ge=0)
    cache_write_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)

    def problems(self) -> tuple[str, ...]:
        """Why the text can't be used as an answer, or () when it can."""
        if self.stop_reason == "refusal":
            category = f" ({self.refusal_category})" if self.refusal_category else ""
            return (
                f"the model refused{category}: {self.refusal_explanation or 'no reason given'}",
            )
        if self.stop_reason == "max_tokens":
            return ("the answer was cut short at max_tokens",)
        if self.stop_reason != END_TURN:
            return (f"the model stopped with {self.stop_reason}, not {END_TURN}",)
        if not self.text.strip():
            return ("the response has no text",)
        return ()


def to_reply(body: MessageBody) -> Reply:
    """The answer in `body`: its text blocks joined, and the usage it reported."""
    usage = body.usage or Usage(input_tokens=0, output_tokens=0)
    details = body.stop_details
    return Reply(
        message_id=body.id,
        model=body.model,
        stop_reason=body.stop_reason,
        refusal_category=details.category if details else None,
        refusal_explanation=details.explanation if details else None,
        text="".join(block.text or "" for block in body.content if block.type == "text"),
        usage_reported=body.usage is not None,
        input_tokens=usage.input_tokens,
        cache_read_tokens=usage.cache_read_input_tokens or 0,
        cache_write_tokens=usage.cache_creation_input_tokens or 0,
        output_tokens=usage.output_tokens,
    )
