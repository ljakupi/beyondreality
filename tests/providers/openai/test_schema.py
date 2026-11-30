from typing import Literal

import pytest
from pydantic import BaseModel, ConfigDict, Field, RootModel

from brstudio.contracts.registry import ARTIFACTS
from brstudio.errors import UnsupportedSchemaError
from brstudio.providers.openai.schema import schema_name, strict_schema

# Contracts with free-form mappings: they can't be strict, and no OpenAI call produces them
# (gate results come from the Anthropic critic; the brand bible is written by hand).
_MAPPING_KINDS = {"brand_bible", "gate_result"}


class _Closed(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Part(_Closed):
    """A nested part."""

    label: str = Field(min_length=1, max_length=40, pattern=r"\S", description="A label.")


class Whole(_Closed):
    """A whole."""

    version: Literal["1.0"]
    parts: tuple[Part, ...] = Field(min_length=1)
    score: float = Field(default=0.5, ge=0, le=1)
    when: str = Field(json_schema_extra={"format": "date-time"})
    site: str = Field(json_schema_extra={"format": "uri"})


def _walk(node: object) -> list[dict[str, object]]:
    """Every object node in a schema."""
    if isinstance(node, dict):
        return [node, *(n for value in node.values() for n in _walk(value))]
    if isinstance(node, list):
        return [n for item in node for n in _walk(item)]
    return []


def test_strict_schema_closes_every_object_and_requires_every_property() -> None:
    schema = strict_schema(Whole)

    objects = [n for n in _walk(schema) if n.get("type") == "object"]
    assert len(objects) == 2
    for node in objects:
        properties = node["properties"]
        assert isinstance(properties, dict)
        assert (node["additionalProperties"], node["required"]) == (False, list(properties))


def test_strict_schema_turns_const_into_a_single_enum() -> None:
    version = strict_schema(Whole)["properties"]["version"]  # type: ignore[index]

    assert version == {"enum": ["1.0"], "type": "string"}


def test_strict_schema_drops_keywords_strict_mode_lacks() -> None:
    schema = strict_schema(Whole)

    keys = {key for node in _walk(schema) for key in node}
    assert keys.isdisjoint({"title", "default", "minLength", "maxLength", "$schema"})


def test_strict_schema_keeps_the_keywords_strict_mode_supports() -> None:
    schema = strict_schema(Whole)

    label = schema["$defs"]["Part"]["properties"]["label"]  # type: ignore[index]
    score = schema["properties"]["score"]  # type: ignore[index]
    parts = schema["properties"]["parts"]  # type: ignore[index]
    assert label == {"description": "A label.", "pattern": r"\S", "type": "string"}
    assert (score["minimum"], score["maximum"]) == (0, 1)
    assert (parts["minItems"], parts["items"]) == (1, {"$ref": "#/$defs/Part"})


def test_strict_schema_keeps_supported_formats_and_drops_the_rest() -> None:
    properties = strict_schema(Whole)["properties"]

    assert properties["when"]["format"] == "date-time"  # type: ignore[index]
    assert "format" not in properties["site"]  # type: ignore[index]


def test_strict_schema_refuses_a_free_form_mapping_and_names_where() -> None:
    class Scores(_Closed):
        scores: dict[str, float]

    with pytest.raises(UnsupportedSchemaError, match=r"Scores.*properties\.scores"):
        strict_schema(Scores)


def test_strict_schema_refuses_a_root_that_is_not_an_object() -> None:
    with pytest.raises(UnsupportedSchemaError, match="root"):
        strict_schema(RootModel[int | str])


@pytest.mark.parametrize("kind", sorted(set(ARTIFACTS) - _MAPPING_KINDS))
def test_strict_schema_converts_every_contract_an_llm_can_write(kind: str) -> None:
    schema = strict_schema(ARTIFACTS[kind])

    assert schema["type"] == "object"


@pytest.mark.parametrize("kind", sorted(_MAPPING_KINDS))
def test_strict_schema_refuses_the_contracts_with_mappings(kind: str) -> None:
    with pytest.raises(UnsupportedSchemaError):
        strict_schema(ARTIFACTS[kind])


@pytest.mark.parametrize(
    ("model", "expected"),
    [
        pytest.param(ARTIFACTS["dossier"], "dossier", id="artifact-kind"),
        pytest.param(Whole, "Whole", id="class-name"),
    ],
)
def test_schema_name_is_the_kind_or_the_class_name(model: type[BaseModel], expected: str) -> None:
    assert schema_name(model) == expected
