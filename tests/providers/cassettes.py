"""The vcrpy setup every adapter test uses: replay only, keys filtered, JSON bodies compared.

Cassettes live in `tests/cassettes/<vendor>/`. Tests never record (`record_mode="none"`), so a
request that no cassette holds fails instead of reaching the network. When the live smoke runs
record real cassettes (#21), these same filters keep keys out of them.
"""

import json
from pathlib import Path

import vcr
from vcr.request import Request

CASSETTES = Path(__file__).parents[1] / "cassettes"
# Header names are compared case-insensitively.
FILTERED_HEADERS = ("authorization", "x-api-key", "xi-api-key")
# Query-string parameters that would carry a key.
FILTERED_QUERY = ("key", "api_key", "token")


def _json_body(seen: Request, recorded: Request) -> None:
    """Match request bodies as JSON values, so key order and spacing don't matter."""
    if _parsed(seen.body) != _parsed(recorded.body):
        raise AssertionError(f"request bodies differ:\n{seen.body!r}\n{recorded.body!r}")


def _parsed(body: bytes | str | None) -> object:
    if body is None or body in (b"", ""):
        return None
    return json.loads(body)


def cassette_vcr(vendor: str) -> vcr.VCR:
    """A VCR that replays `tests/cassettes/<vendor>/*.json`."""
    recorder = vcr.VCR(
        cassette_library_dir=str(CASSETTES / vendor),
        serializer="json",
        record_mode="none",
        match_on=("method", "scheme", "host", "path", "query", "json_body"),
        filter_headers=list(FILTERED_HEADERS),
        filter_query_parameters=list(FILTERED_QUERY),
        decode_compressed_response=True,
    )
    recorder.register_matcher("json_body", _json_body)
    return recorder
