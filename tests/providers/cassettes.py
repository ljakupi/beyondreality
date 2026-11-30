"""The vcrpy setup every adapter test uses: replay only, keys filtered, bodies compared.

Cassettes live in `tests/cassettes/<vendor>/`. Tests never record (`record_mode="none"`), so a
request that no cassette holds fails instead of reaching the network. When the live smoke runs
record real cassettes (#21), these same filters keep keys out of them.

Most vendors' cassettes are JSON. A vendor whose requests or responses carry binary media (audio
from ElevenLabs) uses YAML, which stores bytes as `!!binary`; JSON can only hold text. Bodies
are compared as JSON values when both parse as JSON, and byte for byte otherwise (multipart).
"""

import json
from pathlib import Path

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
    recorder = vcr.VCR(
        cassette_library_dir=str(CASSETTES / vendor),
        serializer=serializer,
        record_mode="none",
        match_on=("method", "scheme", "host", "path", "query", "same_body"),
        filter_headers=list(FILTERED_HEADERS),
        filter_query_parameters=list(FILTERED_QUERY),
        decode_compressed_response=True,
    )
    recorder.register_matcher("same_body", _same_body)
    return recorder
