import json
from enum import StrEnum
from typing import Annotated, Any, Literal

import pytest
from pydantic import BaseModel, ConfigDict, Field

from brstudio.contracts.gate import GateResult
from brstudio.errors import UnsupportedSchemaError
from brstudio.providers.anthropic.schema import output_schema


class _Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Shot(_Closed):
    """One shot's scores."""

    shot_id: str = Field(min_length=1, pattern=r"^sh\d+$", description="The shot.")
    scores: dict[str, float] = Field(description="Score per criterion.")


class Review(_Closed):
    """Scores for several shots."""

    shots: list[Shot] = Field(min_length=1, max_length=40)
    notes: dict[str, str] | None = None
    rating: int = Field(ge=0, le=10, description="Overall rating.")


class Cat(_Closed):
    kind: Literal["cat"]
    lives: int


class Dog(_Closed):
    kind: Literal["dog"]
    scores: dict[str, float]


class Pet(_Closed):
    pet: Annotated[Cat | Dog, Field(discriminator="kind")]


class Entry(_Closed):
    key: str
    value: int


class Tally(_Closed):
    kind: Literal["tally"]
    m: dict[str, int]


class Listing(_Closed):
    kind: Literal["listing"]
    m: list[Entry]


class Box(_Closed):
    # Same field names in both members; only the `kind` tag tells them apart.
    item: Annotated[Tally | Listing, Field(discriminator="kind")]


class Criterion(StrEnum):
    ACCURACY = "accuracy"
    CLARITY = "clarity"


class EnumRubric(_Closed):
    scores: dict[Criterion, float]


class Rubric(_Closed):
    scores: dict[Literal["accuracy", "clarity"], float]


class OpenBag(_Closed):
    extra: dict[str, Any]


class Pair(_Closed):
    xy: tuple[int, int]


class RootList(_Closed):
    items: list[int] | dict[str, int]


def _schema(model: type[BaseModel]) -> dict[str, Any]:
    """The schema sent for `model`, typed loosely for indexing."""
    schema: dict[str, Any] = output_schema(model).schema
    return schema


def _walk(node: object) -> list[dict[str, Any]]:
    """Every schema object in `node`, depth first."""
    found: list[dict[str, Any]] = []
    if isinstance(node, dict):
        found.append(node)
        for value in node.values():
            found.extend(_walk(value))
    elif isinstance(node, list):
        for value in node:
            found.extend(_walk(value))
    return found


# --- the schema sent to Anthropic ------------------------------------------------------------


def test_output_schema_closes_every_object_and_requires_every_property() -> None:
    schema = _schema(Review)

    objects = [n for n in _walk(schema) if n.get("type") == "object"]
    assert objects
    for node in objects:
        assert node["additionalProperties"] is False
        assert node["required"] == list(node["properties"])


def test_output_schema_sends_a_mapping_as_a_list_of_entries() -> None:
    scores = _schema(GateResult)["properties"]["scores"]

    assert scores["type"] == "array"
    assert scores["items"]["properties"]["value"] == {"type": "number"}
    assert scores["items"]["required"] == ["key", "value"]


def test_output_schema_notes_dropped_constraints_in_the_description() -> None:
    rating = _schema(Review)["properties"]["rating"]

    assert {"minimum", "maximum"}.isdisjoint(rating)
    assert rating["description"] == "Overall rating. {minimum: 0, maximum: 10}"


@pytest.mark.parametrize(
    "keyword", ["pattern", "minLength", "maxLength", "maxItems", "title", "default"]
)
def test_output_schema_drops_keywords_anthropic_lacks(keyword: str) -> None:
    schema = _schema(Review)

    assert all(keyword not in node for node in _walk(schema))


def test_output_schema_keeps_min_items_of_one() -> None:
    assert _schema(Review)["properties"]["shots"]["minItems"] == 1


def test_output_schema_keeps_const() -> None:
    version = _schema(GateResult)["properties"]["schema_version"]

    assert version["const"] == "1.0"


def test_output_schema_sends_a_discriminated_union_as_any_of() -> None:
    pet = _schema(Pet)["properties"]["pet"]

    assert [option["$ref"] for option in pet["anyOf"]] == ["#/$defs/Cat", "#/$defs/Dog"]
    assert "discriminator" not in pet


def test_decode_reaches_a_mapping_inside_a_discriminated_union() -> None:
    wire = {"pet": {"kind": "dog", "scores": [{"key": "loyalty", "value": 1.0}]}}

    pet = Pet.model_validate_json(output_schema(Pet).decode(json.dumps(wire)))

    assert pet.pet == Dog(kind="dog", scores={"loyalty": 1.0})


def test_decode_picks_the_union_member_by_its_tag() -> None:
    wire = {"item": {"kind": "listing", "m": [{"key": "a", "value": 1}]}}

    box = Box.model_validate_json(output_schema(Box).decode(json.dumps(wire)))

    assert box.item == Listing(kind="listing", m=[Entry(key="a", value=1)])


def test_output_schema_limits_entry_keys_to_an_enum_s_members() -> None:
    key = _schema(EnumRubric)["properties"]["scores"]["items"]["properties"]["key"]

    assert key["enum"] == ["accuracy", "clarity"]


def test_output_schema_limits_entry_keys_to_the_allowed_names() -> None:
    key = _schema(Rubric)["properties"]["scores"]["items"]["properties"]["key"]

    assert key["enum"] == ["accuracy", "clarity"]


@pytest.mark.parametrize(
    ("model", "problem"),
    [
        (OpenBag, "free-form object"),
        (Pair, "prefixItems"),
        (RootList, "mapping and a list"),
    ],
)
def test_output_schema_refuses_what_anthropic_cannot_express(
    model: type[BaseModel], problem: str
) -> None:
    with pytest.raises(UnsupportedSchemaError, match=problem):
        output_schema(model)


# --- decoding the answer back into the model's shape -----------------------------------------


def test_decode_turns_entries_back_into_a_mapping() -> None:
    wire = {
        "schema_version": "1.0",
        "passed": False,
        "scores": [{"key": "hook_strength", "value": 0.4}, {"key": "pacing", "value": 0.9}],
        "feedback": ["Open on the image, not the narrator."],
        "escalate": False,
    }

    decoded = output_schema(GateResult).decode(json.dumps(wire))

    gate = GateResult.model_validate_json(decoded)
    assert dict(gate.scores) == {"hook_strength": 0.4, "pacing": 0.9}


def test_decode_reaches_mappings_inside_lists_refs_and_optionals() -> None:
    wire = {
        "shots": [{"shot_id": "sh01", "scores": [{"key": "focus", "value": 1.0}]}],
        "notes": [{"key": "sh01", "value": "Sharp."}],
        "rating": 7,
    }

    review = Review.model_validate_json(output_schema(Review).decode(json.dumps(wire)))

    assert (review.shots[0].scores, review.notes) == ({"focus": 1.0}, {"sh01": "Sharp."})


def test_decode_leaves_a_null_optional_mapping_alone() -> None:
    wire = {"shots": [{"shot_id": "sh01", "scores": []}], "notes": None, "rating": 3}

    review = Review.model_validate_json(output_schema(Review).decode(json.dumps(wire)))

    assert review.notes is None


def test_decode_reports_a_key_given_twice() -> None:
    wire = {"shots": [], "notes": [{"key": "a", "value": "x"}, {"key": "a", "value": "y"}]}

    with pytest.raises(ValueError, match="notes: the key 'a' appears more than once"):
        output_schema(Review).decode(json.dumps(wire))


def test_decode_reports_an_answer_that_is_not_json() -> None:
    with pytest.raises(ValueError, match="isn't JSON"):
        output_schema(Review).decode('{"shots": [')
