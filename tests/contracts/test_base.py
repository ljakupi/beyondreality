import copy
import json
import math
import pickle
from collections.abc import Callable
from typing import ClassVar, Literal

import pytest
from pydantic import ValidationError

from brstudio.contracts.base import (
    Artifact,
    ContractModel,
    FrozenMap,
    FrozenMapping,
    ItemId,
    NonBlank,
    RelativePath,
    Seconds,
    Sha256,
    Slug,
    SnakeName,
    Timestamp,
    duplicates,
    schema_major,
    schema_version_of,
    validation_problems,
)


class _Good(Artifact):
    kind: ClassVar[str] = "good"
    schema_version: Literal["3.2"]


class _NoLiteral(Artifact):
    kind: ClassVar[str] = "no_literal"
    schema_version: str


class _BadFormat(Artifact):
    kind: ClassVar[str] = "bad_format"
    schema_version: Literal["v1"]


class _Part(ContractModel):
    size: int


class _WithMappings(ContractModel):
    shares: FrozenMapping[SnakeName, float]
    parts: FrozenMapping[SnakeName, _Part]
    note: NonBlank


_RAW = '{"shares": {"a_b": 0.5}, "parts": {"x": {"size": 3}}, "note": "hi"}'


def test_contract_model_is_strict_closed_and_frozen() -> None:
    with pytest.raises(ValidationError, match="Extra inputs"):
        _Part.model_validate_json('{"size": 1, "other": 2}')
    with pytest.raises(ValidationError, match="int"):
        _Part.model_validate_json('{"size": "1"}')
    with pytest.raises(ValidationError, match="frozen"):
        _Part(size=1).size = 2  # type: ignore[misc]


def test_frozen_mapping_stores_frozen_maps_and_dumps_plain_dicts() -> None:
    model = _WithMappings.model_validate_json(_RAW)

    assert (type(model.shares), type(model.parts)) == (FrozenMap, FrozenMap)
    assert model.model_dump(mode="json") == json.loads(_RAW)
    assert _WithMappings.model_validate(model.model_dump()) == model


@pytest.mark.parametrize("mode", ["validation", "serialization"])
def test_frozen_mapping_schema_rejects_keys_outside_the_pattern(
    mode: Literal["validation", "serialization"],
) -> None:
    properties = _WithMappings.model_json_schema(mode=mode)["properties"]

    for field in ("shares", "parts"):
        assert set(properties[field]["patternProperties"]) == {"^[a-z][a-z0-9_]*$"}
        # Without this, JSON Schema would accept any key that misses the pattern.
        assert properties[field]["additionalProperties"] is False


@pytest.mark.parametrize("bad", ["Bad Key", "1st", ""])
def test_snake_name_rejects_other_keys(bad: str) -> None:
    with pytest.raises(ValidationError, match="shares"):
        _WithMappings.model_validate_json(_RAW.replace("a_b", bad))


def test_validation_problems_lists_where_and_what() -> None:
    with pytest.raises(ValidationError) as caught:
        _WithMappings.model_validate_json(
            '{"shares": {"x": "1"}, "parts": {}, "note": "hi", "z": 1}'
        )

    assert validation_problems(caught.value) == [
        "shares.x: Input should be a valid number",
        "z: Extra inputs are not permitted",
    ]


def test_validation_problems_names_the_whole_input_and_drops_the_value_error_prefix() -> None:
    with pytest.raises(ValidationError) as caught:
        _Part.model_validate_json("{")

    assert validation_problems(caught.value)[0].startswith("(whole file): Invalid JSON")


@pytest.mark.parametrize("text", ["", "   ", "\n"])
def test_non_blank_rejects_blank_text(text: str) -> None:
    with pytest.raises(ValidationError, match="note"):
        _WithMappings.model_validate_json(_RAW.replace('"hi"', json.dumps(text)))


def test_frozen_map_reads_like_the_dict_it_wraps() -> None:
    frozen = FrozenMap({"a": 1.0, "b": 2.0})

    assert (frozen["a"], list(frozen), len(frozen)) == (1.0, ["a", "b"], 2)
    assert frozen == {"a": 1.0, "b": 2.0}


def test_frozen_map_rejects_item_assignment() -> None:
    frozen = FrozenMap({"a": 1.0})

    with pytest.raises(TypeError):
        frozen["a"] = 2.0  # type: ignore[index]


def test_frozen_map_is_detached_from_its_source() -> None:
    source = {"a": 1.0}
    frozen = FrozenMap(source)

    source["a"] = 2.0

    assert frozen["a"] == 1.0


def test_frozen_map_hashes_equal_maps_alike() -> None:
    assert hash(FrozenMap({"a": 1.0, "b": 2.0})) == hash(FrozenMap({"b": 2.0, "a": 1.0}))


@pytest.mark.parametrize(
    "clone", [copy.copy, copy.deepcopy, lambda m: pickle.loads(pickle.dumps(m))]
)
def test_frozen_map_survives_copy_and_pickle(clone: Callable[[object], object]) -> None:
    frozen = FrozenMap({"a": 1.0})

    assert clone(frozen) == frozen


def test_schema_version_of_reads_the_literal() -> None:
    assert schema_version_of(_Good) == "3.2"


def test_schema_major_is_the_part_before_the_dot() -> None:
    assert schema_major(_Good) == 3


def test_schema_version_of_rejects_a_version_that_is_not_one_literal() -> None:
    with pytest.raises(TypeError, match=r"_NoLiteral\.schema_version must be one Literal"):
        schema_version_of(_NoLiteral)


def test_schema_version_of_rejects_a_version_not_shaped_major_minor() -> None:
    with pytest.raises(TypeError, match=r"'v1' is not <major>\.<minor>"):
        schema_version_of(_BadFormat)


class _WithId(ContractModel):
    id: ItemId


@pytest.mark.parametrize("good", ["c1", "ch2-l3", "s_10", "7"])
def test_item_id_accepts_short_slugs(good: str) -> None:
    assert _WithId.model_validate_json(json.dumps({"id": good})).id == good


@pytest.mark.parametrize("bad", ["", "C1", "-c1", "c 1", "c.1", "x" * 65])
def test_item_id_rejects_other_text(bad: str) -> None:
    with pytest.raises(ValidationError, match="id"):
        _WithId.model_validate_json(json.dumps({"id": bad}))


def test_duplicates_names_each_repeated_value_once_in_order() -> None:
    assert duplicates(["a", "b", "a", "c", "b", "a"]) == ("a", "b")


def test_duplicates_is_empty_for_unique_values() -> None:
    assert duplicates(["a", "b"]) == ()


class _Media(ContractModel):
    duration: Seconds
    at: Timestamp
    digest: Sha256
    path: RelativePath


_MEDIA = {"duration": 1.5, "at": 0.0, "digest": "ab" * 32, "path": "video/sh_1.mp4"}


def test_media_types_accept_typical_values() -> None:
    assert _Media.model_validate_json(json.dumps(_MEDIA)).path == "video/sh_1.mp4"


@pytest.mark.parametrize(
    ("field", "bad"),
    [
        ("duration", 0),
        ("duration", -1.0),
        ("at", -0.1),
        ("digest", "AB" * 32),
        ("digest", "ab" * 31),
        ("path", "/abs/x.mp4"),
        ("path", "../x.mp4"),
        ("path", "video/.hidden"),
        ("path", "video//x.mp4"),
    ],
)
def test_media_types_reject_bad_values(field: str, bad: object) -> None:
    with pytest.raises(ValidationError, match=field):
        _Media.model_validate_json(json.dumps(_MEDIA | {field: bad}))


@pytest.mark.parametrize("field", ["duration", "at"])
def test_time_types_reject_non_finite_values(field: str) -> None:
    with pytest.raises(ValidationError, match=field):
        _Media.model_validate(_MEDIA | {field: math.inf}, strict=False)


class _Named(ContractModel):
    slug: Slug


@pytest.mark.parametrize("good", ["earth-rings", "a", "x" * 120, "v2-launch-2026"])
def test_slug_accepts_lowercase_words_joined_by_hyphens(good: str) -> None:
    assert _Named.model_validate_json(json.dumps({"slug": good})).slug == good


@pytest.mark.parametrize("bad", ["", "Earth", "earth_rings", "-earth", "earth--rings", "x" * 121])
def test_slug_rejects_other_text(bad: str) -> None:
    with pytest.raises(ValidationError, match="slug"):
        _Named.model_validate_json(json.dumps({"slug": bad}))
