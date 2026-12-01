"""No cassette may hold an API key (CLAUDE.md red line 2)."""

import json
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
    cassette_vcr,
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
