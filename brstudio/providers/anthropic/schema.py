"""A Pydantic model's JSON Schema in the form Anthropic's structured outputs accept, and back.

Read 2026-11-30: https://platform.claude.com/docs/en/build-with-claude/structured-outputs

Anthropic needs every object closed (`additionalProperties: false`) and supports a subset of
JSON Schema. Keywords it lacks (`minimum`, `maxLength`, `pattern`, `maxItems`, ...) are dropped
and noted in the field's description, as Anthropic's SDKs do: the adapter validates every answer
with the same Pydantic model, so those rules still hold.

A free-form mapping such as `GateResult.scores` can't be a closed object, so it goes over the
wire as a list of `{key, value}` entries, and `OutputSchema.decode` turns those lists back into
mappings before validation (ADR 0014). Anything else Anthropic can't express (an open object,
`not`, a fixed-length tuple, `allOf`) is refused.
"""

import json
from collections.abc import Mapping
from dataclasses import dataclass

from pydantic import BaseModel

from brstudio.errors import UnsupportedSchemaError

type Schema = dict[str, object]

_FORMATS = frozenset(
    {"date-time", "time", "date", "duration", "email", "hostname", "uri", "ipv4", "ipv6", "uuid"}
)
_KEPT = frozenset({"type", "description", "enum", "const"})
# Checks Anthropic lacks; the Pydantic model still makes them. Noted in the description.
_NOTED = (
    "minimum",
    "maximum",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "multipleOf",
    "minLength",
    "maxLength",
    "pattern",
    "format",
    "minItems",
    "maxItems",
    "uniqueItems",
)
# Annotations, dropped silently.
_DROPPED = frozenset(
    {
        "$schema",
        "title",
        "default",
        "examples",
        "readOnly",
        "writeOnly",
        "deprecated",
        # Comes with oneOf; the members' `const` tags say the same, and _fits reads them.
        "discriminator",
    }
)
# Handled with the object or array they belong to.
_STRUCTURAL = frozenset(
    {"properties", "required", "additionalProperties", "patternProperties", "items", "$defs"}
)
_UNIONS = ("anyOf", "oneOf")  # oneOf only comes with a discriminator, so anyOf means the same
_REF_PREFIX = "#/$defs/"
ENTRY_KEY = "key"
ENTRY_VALUE = "value"


@dataclass(frozen=True, slots=True)
class OutputSchema:
    """The schema to send for `model`, and the way to read an answer back into its shape."""

    schema: Schema
    _original: Mapping[str, object]

    def decode(self, text: str) -> str:
        """The answer as JSON text in the model's shape. Raises ValueError naming the problem.

        It stays JSON text because strict contracts take tuples only from JSON
        (`model_validate_json`).
        """
        try:
            value: object = json.loads(text)
        except json.JSONDecodeError as error:
            raise ValueError(f"the answer isn't JSON: {error}") from error
        decoded = _Decoder(_defs(self._original)).decode(self._original, value, "")
        return json.dumps(decoded, ensure_ascii=False)


def output_schema(model: type[BaseModel]) -> OutputSchema:
    """`model`'s JSON Schema, converted for Anthropic's structured output."""
    original = model.model_json_schema()
    where = model.__name__
    if original.get("type") != "object" or "properties" not in original:
        raise UnsupportedSchemaError(f"{where}: the root must be an object with properties")
    return OutputSchema(_Encoder(_defs(original)).node(original, where), original)


class _Encoder:
    """Turns one schema node into what Anthropic accepts."""

    def __init__(self, defs: Mapping[str, object]) -> None:
        self._defs = defs

    def node(self, node: Mapping[str, object], where: str) -> Schema:
        if "$ref" in node:
            return {"$ref": node["$ref"]}
        if _mapping_value(node, where) is not None:
            return self._entries(node, where)
        out: Schema = {}
        for key, value in node.items():
            if key in _KEPT:
                out[key] = value
            elif key in _UNIONS:
                out["anyOf"] = self._union(_list(value, where), f"{where}.{key}")
            elif key not in _DROPPED | _STRUCTURAL | set(_NOTED):
                raise UnsupportedSchemaError(
                    f"{where}: Anthropic's structured output has no {key!r}"
                )
        self._structure(node, out, where)
        _note(node, out)
        return out

    def _structure(self, node: Mapping[str, object], out: Schema, where: str) -> None:
        if "items" in node:
            out["items"] = self.node(_mapping(node["items"], where), f"{where}.items")
        if node.get("minItems") in (0, 1):  # the only array bounds Anthropic supports
            out["minItems"] = node["minItems"]
        if node.get("format") in _FORMATS:
            out["format"] = node["format"]
        if "$defs" in node:
            out["$defs"] = {
                name: self.node(_mapping(child, where), f"{where}.$defs.{name}")
                for name, child in _mapping(node["$defs"], where).items()
            }
        if node.get("type") == "object":
            properties = _mapping(node.get("properties", {}), where)
            out["properties"] = {
                name: self.node(_mapping(child, where), f"{where}.{name}")
                for name, child in properties.items()
            }
            out["required"] = list(properties)
            out["additionalProperties"] = False

    def _union(self, options: list[object], where: str) -> list[object]:
        kinds = {_kind(_resolve(_mapping(o, where), self._defs), where) for o in options}
        if {"mapping", "array"} <= kinds:
            raise UnsupportedSchemaError(
                f"{where}: a union of a mapping and a list can't be read back"
            )
        return [self.node(_mapping(o, where), where) for o in options]

    def _entries(self, node: Mapping[str, object], where: str) -> Schema:
        """A mapping as a list of {key, value} entries: allowed key names are enforced as an
        enum, a key pattern is only noted."""
        value = _mapping_value(node, where)
        assert value is not None  # checked by the caller
        key: Schema = {"type": "string", "description": "The entry's key."}
        names = _resolve(_mapping(node.get("propertyNames", {}), where), self._defs)
        if "enum" in names:
            key["enum"] = names["enum"]
        if (patterns := node.get("patternProperties")) is not None:
            [pattern] = _mapping(patterns, where)
            key["description"] = f"The entry's key. {{pattern: {pattern}}}"
        entries: Schema = {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {ENTRY_KEY: key, ENTRY_VALUE: self.node(value, f"{where}.value")},
                "required": [ENTRY_KEY, ENTRY_VALUE],
                "additionalProperties": False,
            },
        }
        described = node.get("description")
        note = "Each entry is one key and its value; give each key once."
        entries["description"] = f"{described} {note}" if isinstance(described, str) else note
        return entries


class _Decoder:
    """Turns the entry lists in an answer back into mappings, following the original schema."""

    def __init__(self, defs: Mapping[str, object]) -> None:
        self._defs = defs

    def decode(self, node: Mapping[str, object], value: object, path: str) -> object:
        node = _resolve(node, self._defs)
        if (item := _mapping_value(node, path)) is not None and isinstance(value, list):
            return self._mapping(item, value, path)
        if isinstance(value, dict) and "properties" in node:
            properties = _mapping(node["properties"], path)
            return {
                k: self.decode(_mapping(properties[k], path), v, _join(path, k))
                if k in properties
                else v
                for k, v in value.items()
            }
        if isinstance(value, list) and "items" in node:
            items = _mapping(node["items"], path)
            return [self.decode(items, v, _join(path, str(i))) for i, v in enumerate(value)]
        for union in _UNIONS:
            if union in node and (branch := self._branch(node[union], value, path)) is not None:
                return self.decode(branch, value, path)
        return value

    def _mapping(self, item: Mapping[str, object], entries: list[object], path: str) -> object:
        out: dict[str, object] = {}
        for entry in entries:
            if not (isinstance(entry, dict) and set(entry) == {ENTRY_KEY, ENTRY_VALUE}):
                return entries  # not entries after all; validation will say what's wrong
            key = entry[ENTRY_KEY]
            if not isinstance(key, str):
                return entries
            if key in out:
                raise ValueError(f"{path}: the key {key!r} appears more than once")
            out[key] = self.decode(item, entry[ENTRY_VALUE], _join(path, key))
        return out

    def _branch(self, options: object, value: object, path: str) -> Mapping[str, object] | None:
        """The union member `value` takes the shape of, if it's one with entries to decode."""
        wanted = "object" if isinstance(value, dict) else "list" if isinstance(value, list) else ""
        for option in _list(options, path):
            branch = _resolve(_mapping(option, path), self._defs)
            kind = _kind(branch, path)
            if (wanted == "list" and kind in {"mapping", "array"}) or (
                wanted == "object" and kind == "object" and _fits(branch, value)
            ):
                return branch
        return None


def _mapping_value(node: Mapping[str, object], where: str) -> Mapping[str, object] | None:
    """The value schema when `node` is a free-form mapping, else None."""
    if node.get("type") != "object" or "properties" in node:
        return None
    if (patterns := node.get("patternProperties")) is not None:
        values = list(_mapping(patterns, where).values())
        if len(values) != 1:
            raise UnsupportedSchemaError(f"{where}: a mapping needs exactly one key pattern")
        return _mapping(values[0], where)
    extra = node.get("additionalProperties", True)
    if isinstance(extra, Mapping):
        return extra
    raise UnsupportedSchemaError(f"{where}: a free-form object can't be a structured output")


def _kind(node: Mapping[str, object], where: str) -> str:
    if _mapping_value(node, where) is not None:
        return "mapping"
    return str(node.get("type", ""))


def _fits(node: Mapping[str, object], value: object) -> bool:
    """Whether an object answer could be this union member: only its keys, and its tags."""
    properties = node.get("properties")
    if not (isinstance(value, dict) and isinstance(properties, Mapping)):
        return False
    if not set(value) <= set(properties):
        return False
    return all(
        value[name] == schema["const"]
        for name, schema in properties.items()
        if isinstance(schema, Mapping) and "const" in schema and name in value
    )


def _note(node: Mapping[str, object], out: Schema) -> None:
    """Add the checks Anthropic can't enforce to the description, as `{minimum: 0}`."""
    dropped = [
        f"{key}: {node[key]}"
        for key in _NOTED
        if key in node and not (key in {"minItems", "format"} and key in out)
    ]
    if not dropped:
        return
    note = "{" + ", ".join(dropped) + "}"
    described = out.get("description")
    out["description"] = f"{described} {note}" if isinstance(described, str) else note


def _resolve(node: Mapping[str, object], defs: Mapping[str, object]) -> Mapping[str, object]:
    ref = node.get("$ref")
    if not isinstance(ref, str):
        return node
    if not ref.startswith(_REF_PREFIX) or ref.removeprefix(_REF_PREFIX) not in defs:
        raise UnsupportedSchemaError(f"unresolvable $ref {ref!r}")
    return _mapping(defs[ref.removeprefix(_REF_PREFIX)], ref)


def _defs(schema: Mapping[str, object]) -> Mapping[str, object]:
    return _mapping(schema.get("$defs", {}), "$defs")


def _join(path: str, part: str) -> str:
    return f"{path}.{part}" if path else part


def _mapping(value: object, where: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise UnsupportedSchemaError(f"{where}: expected a schema object, got {value!r}")
    return value


def _list(value: object, where: str) -> list[object]:
    if not isinstance(value, list):
        raise UnsupportedSchemaError(f"{where}: expected a list of schemas, got {value!r}")
    return value
