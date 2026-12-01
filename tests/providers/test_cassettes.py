"""No cassette may hold an API key (CLAUDE.md red line 2)."""

import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlsplit

import pytest
from vcr.request import Request
from vcr.serializers import yamlserializer

from tests.providers.cassettes import (
    CASSETTES,
    FILTERED_HEADERS,
    FILTERED_QUERY,
    KEPT_RESPONSE_HEADERS,
    SCRUBBED_FIELDS,
    STAND_IN_IMAGE,
    cassette_vcr,
    live_cassette_vcr,
    public_url,
    recording_vcr,
    stand_in,
)

_FILES = sorted([*CASSETTES.rglob("*.json"), *CASSETTES.rglob("*.yaml")])


def _id(path: Path) -> str:
    return path.relative_to(CASSETTES).as_posix()


def _load(path: Path) -> Any:  # a cassette is free-form JSON or YAML
    text = path.read_text(encoding="utf-8")
    return json.loads(text) if path.suffix == ".json" else yamlserializer.deserialize(text)


@pytest.mark.parametrize("vendor", ["openai", "anthropic", "elevenlabs", "higgsfield"])
def test_cassettes_exist_for(vendor: str) -> None:
    assert [p for p in _FILES if p.parent.name == vendor]


@pytest.mark.parametrize("path", _FILES, ids=_id)
def test_cassette_has_no_key_headers(path: Path) -> None:
    cassette = _load(path)

    for interaction in cassette["interactions"]:
        for side in ("request", "response"):
            names = {name.lower() for name in interaction[side].get("headers", {})}
            assert names.isdisjoint(FILTERED_HEADERS), f"{side} in {_id(path)}"


@pytest.mark.parametrize("path", _FILES, ids=_id)
def test_cassette_has_no_key_in_a_query_string(path: Path) -> None:
    cassette = _load(path)

    for interaction in cassette["interactions"]:
        query = dict(parse_qsl(urlsplit(interaction["request"]["uri"]).query))
        assert set(query).isdisjoint(FILTERED_QUERY), _id(path)


def test_cassette_vcr_strips_keys_from_a_request_before_recording_openai() -> None:
    before_record = cassette_vcr("openai").get_merged_config()["before_record_request"]
    request = Request(
        "POST",
        "https://api.openai.com/v1/responses?key=k3&model=x",
        b"{}",
        {"Authorization": "Bearer k1", "X-Api-Key": "k2", "xi-api-key": "k4", "Accept": "*/*"},
    )

    kept = before_record(request)

    assert {name.lower() for name in kept.headers} == {"accept"}
    assert kept.query == [("model", "x")]


def test_cassette_vcr_strips_keys_from_a_request_before_recording_elevenlabs() -> None:
    before_record = cassette_vcr("elevenlabs", serializer="yaml").get_merged_config()[
        "before_record_request"
    ]
    request = Request(
        "POST",
        "https://api.elevenlabs.io/v1/forced-alignment",
        b"--b--",
        {"xi-api-key": "k1", "Content-Type": "multipart/form-data; boundary=b"},
    )

    kept = before_record(request)

    assert {name.lower() for name in kept.headers} == {"content-type"}


def test_cassette_vcr_strips_keys_from_a_request_before_recording_higgsfield() -> None:
    before_record = cassette_vcr("higgsfield", serializer="yaml").get_merged_config()[
        "before_record_request"
    ]
    request = Request(
        "POST",
        "https://api.higgsfield.ai/requests/x/status",
        b"{}",
        {"Authorization": "Key id:s", "hf-api-key": "id", "hf-secret": "s", "Accept": "*/*"},
    )

    kept = before_record(request)

    assert {name.lower() for name in kept.headers} == {"accept"}


def test_cassette_vcr_never_records() -> None:
    assert cassette_vcr("openai").record_mode == "none"


def test_recording_vcr_records_every_call_into_the_vendor_live_folder() -> None:
    recorder = recording_vcr("elevenlabs", serializer="yaml")

    assert (recorder.record_mode, recorder.cassette_library_dir) == (
        "all",
        str(CASSETTES / "elevenlabs" / "live"),
    )


def test_live_cassette_vcr_never_records() -> None:
    assert live_cassette_vcr("openai").record_mode == "none"


def _before_record_response() -> Any:  # vcrpy's hook takes and returns a response dict
    return recording_vcr("elevenlabs", serializer="yaml").get_merged_config()[
        "before_record_response"
    ]


def test_recording_vcr_keeps_only_the_content_type_of_a_response() -> None:
    response = {
        "status": {"code": 200, "message": "OK"},
        "headers": {"Content-Type": ["audio/wav"], "Set-Cookie": ["s=1"], "request-id": ["r"]},
        "body": {"string": b"RIFF"},
    }

    kept = _before_record_response()(response)

    assert (set(kept["headers"]), kept["body"]["string"]) == ({"Content-Type"}, b"RIFF")


def test_recording_vcr_scrubs_account_fields_and_signed_links_from_json() -> None:
    signed = "https://cdn.example.com/out.mp4?X-Amz-Signature=abc&X-Amz-Credential=def"
    api = "https://api.higgsfield.ai/requests/r1/status?verbose=1"
    body = {"xi_api_key_preview": "sk_...abcd", "outputs": [{"url": signed}], "status_url": api}
    response = {
        "status": {"code": 200, "message": "OK"},
        "headers": {"content-type": ["application/json"]},
        "body": {"string": json.dumps(body).encode()},
    }

    kept = json.loads(_before_record_response()(response)["body"]["string"])

    assert kept == {
        "xi_api_key_preview": "FILTERED",
        "outputs": [{"url": "https://cdn.example.com/out.mp4"}],
        "status_url": api,
    }


def test_recording_vcr_drops_the_query_of_a_request_to_a_cdn() -> None:
    before_record = recording_vcr("higgsfield", serializer="yaml").get_merged_config()[
        "before_record_request"
    ]
    request = Request("GET", "https://cdn.example.com/out.mp4?Signature=s&Key-Pair-Id=k", b"", {})

    assert before_record(request).uri == "https://cdn.example.com/out.mp4"


_LIVE = [p for p in _FILES if p.parent.name == "live"]


@pytest.mark.parametrize("path", _LIVE, ids=_id)
def test_live_cassette_keeps_only_allowed_response_headers(path: Path) -> None:
    for interaction in _load(path)["interactions"]:
        names = {name.lower() for name in interaction["response"].get("headers", {})}
        assert names <= KEPT_RESPONSE_HEADERS, _id(path)


def _fields(value: Any) -> set[tuple[str, Any]]:  # every (key, value) pair in a JSON value
    if isinstance(value, dict):
        return {(k, v) for k, v in value.items() if not isinstance(v, dict | list)} | {
            pair for v in value.values() for pair in _fields(v)
        }
    if isinstance(value, list):
        return {pair for item in value for pair in _fields(item)}
    return set()


def _json_bodies(path: Path) -> list[Any]:
    bodies = []
    for interaction in _load(path)["interactions"]:
        raw = interaction["response"]["body"]["string"]
        try:
            bodies.append(json.loads(raw))
        except (ValueError, UnicodeDecodeError):
            continue  # audio, images, video
    return bodies


@pytest.mark.parametrize("path", _LIVE, ids=_id)
def test_live_cassette_holds_no_account_field(path: Path) -> None:
    pairs = {pair for body in _json_bodies(path) for pair in _fields(body)}

    assert {(k, v) for k, v in pairs if k in SCRUBBED_FIELDS and v != "FILTERED"} == set()


def _decoded(path: Path) -> str:
    """Every URI and body in a cassette as text, so base64 (`!!binary`) hides nothing."""

    def text(value: object) -> str:
        return value.decode("latin-1") if isinstance(value, bytes) else str(value or "")

    parts = []
    for interaction in _load(path)["interactions"]:
        request, response = interaction["request"], interaction["response"]
        parts += [text(request["uri"]), text(request["body"]), text(response["body"]["string"])]
    return "\n".join(parts)


@pytest.mark.parametrize("path", _LIVE, ids=_id)
def test_live_cassette_holds_no_signed_link(path: Path) -> None:
    assert "Signature=" not in _decoded(path), _id(path)


@pytest.mark.parametrize(
    ("content_type", "size", "replaced"),
    [
        ("image/png", 70_000, True),
        ("image/jpeg", 70_000, True),
        ("video/mp4", 70_000, True),
        ("image/png", 60_000, False),
        ("audio/wav", 700_000, False),
        ("application/json", 700_000, False),
    ],
)
def test_stand_in_replaces_only_large_images_and_clips(
    content_type: str, size: int, replaced: bool
) -> None:
    assert (stand_in(content_type, b"x" * size) is not None) is replaced


def test_recording_vcr_swaps_a_large_downloaded_image_for_a_tiny_png() -> None:
    response = {
        "status": {"code": 200, "message": "OK"},
        "headers": {"Content-Type": ["image/jpeg"]},
        "body": {"string": b"\xff\xd8" + b"x" * 100_000},
    }

    kept = _before_record_response()(response)

    assert (kept["headers"], kept["body"]["string"]) == (
        {"content-type": ["image/png"]},
        STAND_IN_IMAGE,
    )


def test_recording_vcr_swaps_a_large_uploaded_image_the_same_way() -> None:
    before_record = recording_vcr("higgsfield", serializer="yaml").get_merged_config()[
        "before_record_request"
    ]
    request = Request(
        "PUT", "https://storage.example.com/slot.png", b"x" * 100_000, {"content-type": "image/png"}
    )

    assert before_record(request).body == STAND_IN_IMAGE


@pytest.mark.parametrize(
    ("url", "kept"),
    [
        (
            "https://d1.cloudfront.net/acct-uuid/req/out.mp4?Signature=s",
            "https://d1.cloudfront.net/FILTERED/req/out.mp4",
        ),
        (
            "https://b.s3.amazonaws.com/acct-uuid/up.png",
            "https://b.s3.amazonaws.com/FILTERED/up.png",
        ),
        (
            "https://science.nasa.gov/mission/cassini?x=1",
            "https://science.nasa.gov/mission/cassini",
        ),
        (
            "https://api.higgsfield.ai/requests/r1/status?v=1",
            "https://api.higgsfield.ai/requests/r1/status?v=1",
        ),
    ],
)
def test_public_url_drops_queries_and_storage_account_ids(url: str, kept: str) -> None:
    assert public_url(url) == kept


def test_recording_vcr_scrubs_urls_inside_a_json_request_body() -> None:
    before_record = recording_vcr("higgsfield", serializer="yaml").get_merged_config()[
        "before_record_request"
    ]
    body = json.dumps({"image_url": "https://d1.cloudfront.net/acct-uuid/in.png"}).encode()
    request = Request(
        "POST", "https://api.higgsfield.ai/kling", body, {"content-type": "application/json"}
    )

    sent = json.loads(before_record(request).body)

    assert sent == {"image_url": "https://d1.cloudfront.net/FILTERED/in.png"}


_STORAGE_ACCOUNT = re.compile(
    r"https://[^/\s\"']*(?:cloudfront\.net|amazonaws\.com)/(?!FILTERED/)[^/\s\"']+/"
)


@pytest.mark.parametrize("path", _LIVE, ids=_id)
def test_live_cassette_holds_no_storage_account_id(path: Path) -> None:
    assert not _STORAGE_ACCOUNT.search(_decoded(path)), _id(path)
