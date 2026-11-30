"""A Pydantic model's JSON Schema in the form OpenAI's strict structured outputs accept.

Read 2026-11-30: https://developers.openai.com/api/docs/guides/structured-outputs

Strict mode needs a root object (not `anyOf`), every object closed (`additionalProperties:
false`) with every property required, and a subset of JSON Schema. Validation keywords it
lacks (`minLength`, `maxLength`, formats such as `uri`) are dropped here: the adapter validates
every answer with the same Pydantic model, so those rules still hold. Anything that would change
what the schema *means* (a free-form mapping, `allOf`, `not`, a fixed-length tuple) is refused.
"""

import re
from collections.abc import Mapping

from pydantic import BaseModel

from brstudio.errors import UnsupportedSchemaError

type Schema = dict[str, object]

_FORMATS = frozenset(
    {"date-time", "time", "date", "duration", "email", "hostname", "ipv4", "ipv6", "uuid"}
)
# Copied as they are.
_KEPT = frozenset(
    {
        "type",
        "description",
        "enum",
        "pattern",
        "minimum",
        "maximum",
        "exclusiveMinimum",
        "exclusiveMaximum",
        "multipleOf",
        "minItems",
        "maxItems",
    }
)
# Annotations, and checks the Pydantic model still makes when the answer is validated.
_DROPPED = frozenset(
    {
        "$schema",
        "title",
        "default",
        "examples",
        "minLength",
        "maxLength",
        "uniqueItems",
        "readOnly",
        "writeOnly",
        "deprecated",
        "discriminator",
    }
)
_NAME_CHARS = re.compile(r"[^A-Za-z0-9_-]")
_NAME_LIMIT = 64


def strict_schema(model: type[BaseModel]) -> Schema:
    """`model`'s JSON Schema, converted for strict structured output."""
    schema = model.model_json_schema()
    where = model.__name__
    if schema.get("type") != "object" or "anyOf" in schema:
        raise UnsupportedSchemaError(f"{where}: the root must be an object, not {schema}")
    return _node(schema, where)


def schema_name(model: type[BaseModel]) -> str:
    """The `name` OpenAI asks for: an artifact's kind, else the class name, in allowed chars."""
    kind = getattr(model, "kind", None)
    name = kind if isinstance(kind, str) else model.__name__
    return _NAME_CHARS.sub("_", name)[:_NAME_LIMIT]


def _node(node: Mapping[str, object], where: str) -> Schema:
    if "$ref" in node:  # strict mode wants a bare reference; the definition has the description
        return {"$ref": node["$ref"]}
    out: Schema = {}
    for key, value in node.items():
        if key in _KEPT:
            out[key] = value
        elif key == "const":
            out["enum"] = [value]
        elif key == "format":
            if value in _FORMATS:
                out[key] = value
        elif key in {"properties", "$defs"}:
            out[key] = {
                name: _node(_mapping(child, where), f"{where}.{key}.{name}")
                for name, child in _mapping(value, where).items()
            }
        elif key == "items":
            out[key] = _node(_mapping(value, where), f"{where}.items")
        elif key in {"anyOf", "oneOf"}:  # oneOf only comes with a discriminator, which is exact
            out["anyOf"] = [
                _node(_mapping(o, where), f"{where}.{key}") for o in _list(value, where)
            ]
        elif key not in _DROPPED | {"required", "additionalProperties"}:
            raise UnsupportedSchemaError(f"{where}: strict structured output has no {key!r}")
    if node.get("type") == "object":
        _close(node, out, where)
    return out


def _close(node: Mapping[str, object], out: Schema, where: str) -> None:
    """Close the object and require every property, or refuse a free-form mapping."""
    if node.get("additionalProperties", False) is not False or "properties" not in node:
        raise UnsupportedSchemaError(
            f"{where}: a free-form mapping can't be a strict structured output"
        )
    properties = _mapping(out["properties"], where)
    out["additionalProperties"] = False
    out["required"] = list(properties)


def _mapping(value: object, where: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise UnsupportedSchemaError(f"{where}: expected a schema object, got {value!r}")
    return value


def _list(value: object, where: str) -> list[object]:
    if not isinstance(value, list):
        raise UnsupportedSchemaError(f"{where}: expected a list of schemas, got {value!r}")
    return value
