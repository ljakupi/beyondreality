"""The vcrpy setup every adapter test uses: replay only, keys filtered, bodies compared.

Cassettes live in `tests/cassettes/<vendor>/`. Tests never record (`record_mode="none"`), so a
request that no cassette holds fails instead of reaching the network. The live smoke tests
record into `tests/cassettes/<vendor>/live/` (`recording_vcr`) through the same filters, plus:

- Responses keep only their `content-type` header (no cookies, organisation or request ids).
- JSON response bodies lose account fields (`SCRUBBED_FIELDS`), and URLs to anything but a
  vendor's API (signed CDN and storage links) lose their query string. Requests to those hosts
  lose theirs too, so a replayed request still matches the recording.

Most vendors' cassettes are JSON. A vendor whose requests or responses carry binary media (audio
from ElevenLabs) uses YAML, which stores bytes as `!!binary`; JSON can only hold text. Bodies
are compared as JSON values when both parse as JSON, and byte for byte otherwise (multipart).
"""

import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import vcr
from vcr.request import Request

CASSETTES = Path(__file__).parents[1] / "cassettes"
# Header names are compared case-insensitively. Higgsfield still accepts its legacy key headers.
FILTERED_HEADERS = ("authorization", "x-api-key", "xi-api-key", "hf-api-key", "hf-secret")
# Query-string parameters that would carry a key, including a presigned storage URL's signature
# and short-lived credentials (Higgsfield's keyframe upload slot).
FILTERED_QUERY = (
    "key",
    "api_key",
    "token",
    "X-Amz-Signature",
    "X-Amz-Credential",
    "X-Amz-Security-Token",
)


# Hosts whose query strings are kept (minus FILTERED_QUERY); every other host loses its query.
API_HOSTS = frozenset(
    {"api.openai.com", "api.anthropic.com", "api.elevenlabs.io", "api.higgsfield.ai"}
)
KEPT_RESPONSE_HEADERS = frozenset({"content-type"})
# Account details a vendor echoes back (ElevenLabs' /user shows a preview of the key).
SCRUBBED_FIELDS = frozenset(
    {"xi_api_key_preview", "user_id", "workspace_id", "email", "first_name", "organization_id"}
)
SCRUBBED = "FILTERED"
_URL = re.compile(r"https://[^\s\"'<>]+")


def _without_query(url: str) -> str:
    """`url` without its query string, unless it points at a vendor's API."""
    parts = urlsplit(url)
    if parts.hostname in API_HOSTS or not parts.query:
        return url
    return urlunsplit(parts._replace(query=""))


def _scrub_request(request: Request) -> Request:
    request.uri = _without_query(request.uri)
    return request


def _scrub(value: Any) -> Any:  # a JSON value of any shape
    if isinstance(value, dict):
        return {k: SCRUBBED if k in SCRUBBED_FIELDS else _scrub(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_scrub(item) for item in value]
    if isinstance(value, str):
        return _URL.sub(lambda match: _without_query(match.group(0)), value)
    return value


def _scrub_response(response: dict[str, Any]) -> dict[str, Any]:
    headers = response.get("headers", {})
    response["headers"] = {k: v for k, v in headers.items() if k.lower() in KEPT_RESPONSE_HEADERS}
    body = response.get("body", {}).get("string")
    content_type = " ".join(
        v for k, vs in headers.items() if k.lower() == "content-type" for v in vs
    )
    if body and "json" in content_type:
        try:
            data = json.loads(body)
        except ValueError:
            return response
        response["body"]["string"] = json.dumps(_scrub(data), separators=(",", ":")).encode()
    return response


def _same_body(seen: Request, recorded: Request) -> None:
    """Match JSON bodies as values, so key order and spacing don't matter; others as bytes."""
    if _parsed(seen.body) != _parsed(recorded.body):
        raise AssertionError(f"request bodies differ:\n{seen.body!r:.300}\n{recorded.body!r:.300}")


def _parsed(body: bytes | str | None) -> object:
    if body is None or body in (b"", ""):
        return None
    try:
        return json.loads(body)
    except ValueError:  # not JSON (or not text at all): compare the bytes
        return body.encode() if isinstance(body, str) else body


def cassette_vcr(vendor: str, *, serializer: str = "json") -> vcr.VCR:
    """A VCR that replays `tests/cassettes/<vendor>/*.json` (or `*.yaml`)."""
    return _vcr(CASSETTES / vendor, serializer=serializer, record_mode="none")


def recording_vcr(vendor: str, *, serializer: str = "json") -> vcr.VCR:
    """A VCR that records a live test's calls into `tests/cassettes/<vendor>/live/`."""
    return _vcr(CASSETTES / vendor / "live", serializer=serializer, record_mode="all")


def live_cassette_vcr(vendor: str, *, serializer: str = "json") -> vcr.VCR:
    """A VCR that replays the live recordings in `tests/cassettes/<vendor>/live/`."""
    return _vcr(CASSETTES / vendor / "live", serializer=serializer, record_mode="none")


def _vcr(library: Path, *, serializer: str, record_mode: str) -> vcr.VCR:
    recorder = vcr.VCR(
        cassette_library_dir=str(library),
        serializer=serializer,
        record_mode=record_mode,
        match_on=("method", "scheme", "host", "path", "query", "same_body"),
        filter_headers=list(FILTERED_HEADERS),
        filter_query_parameters=list(FILTERED_QUERY),
        before_record_request=_scrub_request,
        before_record_response=_scrub_response,
        decode_compressed_response=True,
    )
    recorder.register_matcher("same_body", _same_body)
    return recorder
