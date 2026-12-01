"""The vcrpy setup every adapter test uses: replay only, keys filtered, bodies compared.

Cassettes live in `tests/cassettes/<vendor>/`. Tests never record (`record_mode="none"`), so a
request that no cassette holds fails instead of reaching the network. The live smoke tests
record into `tests/cassettes/<vendor>/live/` (`recording_vcr`) through the same filters, plus:

- Responses keep only their `content-type` header (no cookies, organisation or request ids).
- JSON response bodies lose account fields (`SCRUBBED_FIELDS`), and URLs to anything but a
  vendor's API (signed CDN and storage links) lose their query string. On storage hosts
  (`STORAGE_HOSTS`), whose first path segment is the account's id, that segment becomes
  `FILTERED` too. Request URIs and URLs inside JSON request bodies (Higgsfield's `image_url`)
  get the same treatment, so a replayed request still matches the recording.
- An image or video body over MEDIA_LIMIT, sent or received, becomes a tiny stand-in of its
  kind (a 1x1 PNG, a few bytes for a clip), so Higgsfield's stills and clips don't put
  megabytes in git. Replays of them read sizes from a fake FFprobe. Audio stays real: its
  length is checked against the bytes.

Most vendors' cassettes are JSON. A vendor whose requests or responses carry binary media (audio
from ElevenLabs) uses YAML, which stores bytes as `!!binary`; JSON can only hold text. Bodies
are compared as JSON values when both parse as JSON, and byte for byte otherwise (multipart).
"""

import base64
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
# Storage and CDN hosts whose paths start with the account's id (Higgsfield's outputs and uploads).
STORAGE_HOSTS = (".cloudfront.net", ".amazonaws.com")
MEDIA_LIMIT = 64 * 1024
# The smallest valid PNG (1x1), standing in for any recorded image.
STAND_IN_IMAGE = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)
STAND_IN_VIDEO = b"brstudio cassette stand-in for a recorded clip"
_URL = re.compile(r"https://[^\s\"'<>]+")


def public_url(url: str) -> str:
    """`url` as a cassette keeps it: unchanged for a vendor's API; otherwise without its query,
    and on a storage host without the account id that starts its path."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    if host in API_HOSTS:
        return url
    parts = parts._replace(query="")
    segments = parts.path.split("/")  # "/<account>/<rest>" -> ["", "<account>", "<rest>"]
    if host.endswith(STORAGE_HOSTS) and len(segments) > 2:
        parts = parts._replace(path="/".join(["", SCRUBBED, *segments[2:]]))
    return urlunsplit(parts)


def stand_in(content_type: str, body: bytes) -> tuple[str, bytes] | None:
    """A tiny stand-in (content type, bytes) for a large image or video body, else None."""
    if len(body) <= MEDIA_LIMIT:
        return None
    if content_type.startswith("image/"):
        return "image/png", STAND_IN_IMAGE
    if content_type.startswith("video/"):
        return content_type, STAND_IN_VIDEO
    return None


def _scrub_request(request: Request) -> Request:
    request.uri = public_url(request.uri)
    body = request.body
    content_type = str(request.headers.get("content-type", ""))
    if isinstance(body, bytes) and (small := stand_in(content_type, body)) is not None:
        request.headers["content-type"], request.body = small
        request.headers["content-length"] = str(len(small[1]))
    elif body and "json" in content_type:
        request.body = scrub_json(body)
    return request


def scrub_json(body: bytes | str) -> bytes | str:
    """A JSON body with account fields and URLs scrubbed; anything else unchanged."""
    try:
        data = json.loads(body)
    except ValueError:
        return body
    return json.dumps(_scrub(data), separators=(",", ":")).encode()


def _scrub(value: Any) -> Any:  # a JSON value of any shape
    if isinstance(value, dict):
        return {k: SCRUBBED if k in SCRUBBED_FIELDS else _scrub(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_scrub(item) for item in value]
    if isinstance(value, str):
        return _URL.sub(lambda match: public_url(match.group(0)), value)
    return value


def _scrub_response(response: dict[str, Any]) -> dict[str, Any]:
    headers = response.get("headers", {})
    response["headers"] = {k: v for k, v in headers.items() if k.lower() in KEPT_RESPONSE_HEADERS}
    body = response.get("body", {}).get("string")
    content_type = " ".join(
        v for k, vs in headers.items() if k.lower() == "content-type" for v in vs
    )
    if isinstance(body, bytes) and (small := stand_in(content_type, body)) is not None:
        response["headers"] = {"content-type": [small[0]]}
        response["body"]["string"] = small[1]
        return response
    if body and "json" in content_type:
        response["body"]["string"] = scrub_json(body)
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
