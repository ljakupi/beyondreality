import hashlib
import math
from decimal import Decimal
from pathlib import Path

import pytest

from brstudio.hashing import canonical_json, is_sha256, sha256_file, sha256_hex


def test_canonical_json_sorts_keys_at_every_level() -> None:
    first = {"b": 1, "a": {"y": [1, 2], "x": None}}
    second = {"a": {"x": None, "y": [1, 2]}, "b": 1}

    assert canonical_json(first) == canonical_json(second) == '{"a":{"x":null,"y":[1,2]},"b":1}'


def test_canonical_json_keeps_unicode_as_is() -> None:
    assert canonical_json({"t": "Schöne Ringe — ✓"}) == '{"t":"Schöne Ringe — ✓"}'


def test_canonical_json_treats_tuples_as_lists() -> None:
    assert canonical_json({"a": (1, 2)}) == canonical_json({"a": [1, 2]})


@pytest.mark.parametrize("value", [math.nan, math.inf])
def test_canonical_json_rejects_non_finite_numbers(value: float) -> None:
    with pytest.raises(ValueError, match="Out of range float values are not JSON compliant"):
        canonical_json({"a": value})


@pytest.mark.parametrize("value", [Decimal("1.5"), {1, 2}, b"bytes", object()])
def test_canonical_json_rejects_values_json_cannot_hold(value: object) -> None:
    with pytest.raises(TypeError):
        canonical_json({"a": value})


def test_canonical_json_rejects_keys_that_are_not_strings() -> None:
    # json.dumps would turn 1 into "1", so {1: x} and {"1": x} would hash alike.
    with pytest.raises(TypeError, match="keys must be strings"):
        canonical_json({"a": {1: "x"}})


def test_sha256_hex_matches_hashlib() -> None:
    assert sha256_hex(b"rings") == hashlib.sha256(b"rings").hexdigest()


def test_sha256_file_streams_the_whole_file(tmp_path: Path) -> None:
    path = tmp_path / "clip.bin"
    data = bytes(range(256)) * 10_000
    path.write_bytes(data)

    assert sha256_file(path, chunk_size=4096) == hashlib.sha256(data).hexdigest()


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("a1" * 32, True),
        ("A1" * 32, False),
        ("a" * 63, False),
        ("a" * 65, False),
        ("../" + "a" * 61, False),
    ],
)
def test_is_sha256_accepts_only_64_lowercase_hex(text: str, expected: bool) -> None:
    assert is_sha256(text) is expected
