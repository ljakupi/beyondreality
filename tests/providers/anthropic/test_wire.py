import base64
from pathlib import Path
from typing import Any

import pytest

from brstudio.errors import UnusableInputError
from brstudio.hashing import sha256_hex
from brstudio.providers.anthropic.wire import (
    MessageBody,
    Shape,
    load_images,
    request_body,
    to_reply,
    with_image_data,
)
from brstudio.providers.base import CriticRequest

# The smallest valid PNG: one transparent pixel.
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
)
SCHEMA = {"type": "object", "properties": {}, "required": [], "additionalProperties": False}


def _write(tmp_path: Path, name: str, data: bytes) -> Path:
    path = tmp_path / name
    path.write_bytes(data)
    return path


def _request(subject: str = "The narration says the rings are ice.", **extra: Any) -> CriticRequest:
    return CriticRequest("anthropic_critic", rubric="Grade accuracy.", subject=subject, **extra)


def _body(request: CriticRequest, *paths: Path) -> dict[str, Any]:
    images = load_images(paths, max_images=10)
    shape = Shape("claude-test", max_tokens=900, effort="medium", schema=SCHEMA)
    return request_body(request, shape, images)


# --- request mapping --------------------------------------------------------------------------


def test_request_body_puts_the_rubric_in_system_and_the_subject_in_the_user_turn() -> None:
    body = _body(_request())

    assert body == {
        "model": "claude-test",
        "max_tokens": 900,
        "system": "Grade accuracy.",
        "messages": [
            {
                "role": "user",
                "content": [{"type": "text", "text": "The narration says the rings are ice."}],
            }
        ],
        "output_config": {
            "effort": "medium",
            "format": {"type": "json_schema", "schema": SCHEMA},
        },
    }


def test_request_body_sends_no_sampling_parameters() -> None:
    body = _body(_request())

    assert {"temperature", "top_p", "top_k", "thinking"}.isdisjoint(body)


def test_request_body_names_images_by_role_before_the_text(tmp_path: Path) -> None:
    frame = _write(tmp_path, "frame.png", PNG)

    content = _body(_request(), frame)["messages"][0]["content"]

    assert content[0] == {
        "type": "image",
        "source": {"type": "base64", "media_type": "image/png", "data": "input:image_1"},
    }
    assert content[1]["type"] == "text"


def test_request_body_leaves_out_a_blank_subject(tmp_path: Path) -> None:
    frame = _write(tmp_path, "frame.png", PNG)

    content = _body(_request("", images=(frame,)), frame)["messages"][0]["content"]

    assert [block["type"] for block in content] == ["image"]


def test_with_image_data_fills_in_each_image_as_base64(tmp_path: Path) -> None:
    frame = _write(tmp_path, "frame.png", PNG)
    images = load_images((frame,), max_images=10)
    body = _body(_request(), frame)

    sent: dict[str, Any] = with_image_data(body, images)

    data = sent["messages"][0]["content"][0]["source"]["data"]
    assert base64.b64decode(data) == PNG
    assert body["messages"][0]["content"][0]["source"]["data"] == "input:image_1"


# --- images -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("data", "media_type"),
    [
        (PNG, "image/png"),
        (b"\xff\xd8\xff\xe0" + b"\0" * 16, "image/jpeg"),
        (b"GIF89a" + b"\0" * 16, "image/gif"),
        (b"RIFF\0\0\0\0WEBPVP8 " + b"\0" * 16, "image/webp"),
    ],
)
def test_load_images_reads_the_media_type_from_the_file(
    tmp_path: Path, data: bytes, media_type: str
) -> None:
    [image] = load_images((_write(tmp_path, "frame.bin", data),), max_images=10)

    assert (image.media_type, image.sha256, image.role) == (media_type, sha256_hex(data), "image_1")


def test_load_images_refuses_a_format_anthropic_cannot_read(tmp_path: Path) -> None:
    bmp = _write(tmp_path, "frame.bmp", b"BM" + b"\0" * 32)

    with pytest.raises(UnusableInputError, match=r"frame\.bmp.*PNG, JPEG, GIF or WebP"):
        load_images((bmp,), max_images=10)


def test_load_images_refuses_an_image_too_large_to_send(tmp_path: Path) -> None:
    frame = _write(tmp_path, "frame.png", PNG)

    with pytest.raises(UnusableInputError, match="larger than"):
        load_images((frame,), max_images=10, max_base64_bytes=8)


def test_load_images_refuses_images_too_large_for_one_request(tmp_path: Path) -> None:
    frame = _write(tmp_path, "frame.png", PNG)

    with pytest.raises(UnusableInputError, match="smaller batches"):
        load_images((frame, frame), max_images=10, max_request_bytes=len(PNG) * 2)


def test_load_images_refuses_more_images_than_the_model_takes(tmp_path: Path) -> None:
    frame = _write(tmp_path, "frame.png", PNG)

    with pytest.raises(UnusableInputError, match="3 images, but the model takes at most 2"):
        load_images((frame, frame, frame), max_images=2)


def test_load_images_reports_a_missing_file(tmp_path: Path) -> None:
    with pytest.raises(UnusableInputError, match=r"missing\.png"):
        load_images((tmp_path / "missing.png",), max_images=10)


# --- response parsing -------------------------------------------------------------------------


def _message(**overrides: Any) -> MessageBody:
    body: dict[str, Any] = {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": "claude-test",
        "content": [
            {"type": "thinking", "thinking": "", "signature": "sig"},
            {"type": "text", "text": '{"passed": '},
            {"type": "text", "text": "true}"},
        ],
        "stop_reason": "end_turn",
        "stop_details": None,
        "usage": {
            "input_tokens": 120,
            "output_tokens": 40,
            "cache_read_input_tokens": 30,
            "cache_creation_input_tokens": None,
        },
    }
    return MessageBody.model_validate({**body, **overrides})


def test_to_reply_joins_the_text_blocks_and_skips_thinking() -> None:
    reply = to_reply(_message())

    assert (reply.text, reply.problems()) == ('{"passed": true}', ())


def test_to_reply_reads_every_reported_token_count() -> None:
    reply = to_reply(_message())

    assert (
        reply.usage_reported,
        reply.input_tokens,
        reply.cache_read_tokens,
        reply.cache_write_tokens,
        reply.output_tokens,
    ) == (True, 120, 30, 0, 40)


def test_to_reply_without_usage_is_costed_at_the_estimate() -> None:
    reply = to_reply(_message(usage=None))

    assert (reply.usage_reported, reply.output_tokens) == (False, 0)


@pytest.mark.parametrize(
    ("overrides", "problem"),
    [
        ({"stop_reason": "max_tokens"}, "cut short at max_tokens"),
        (
            {
                "stop_reason": "refusal",
                "stop_details": {
                    "type": "refusal",
                    "category": "cyber",
                    "explanation": "Policy.",
                },
            },
            "the model refused (cyber): Policy.",
        ),
        ({"content": [{"type": "text", "text": "  "}]}, "no text"),
        ({"stop_reason": "pause_turn"}, "stopped with pause_turn"),
    ],
)
def test_reply_problems_name_why_an_answer_is_unusable(
    overrides: dict[str, Any], problem: str
) -> None:
    [found] = to_reply(_message(**overrides)).problems()

    assert problem in found
