"""The base every artifact builds on: immutable, closed to unknown fields, and versioned."""

import re
from collections.abc import Hashable, Iterable, Iterator, Mapping
from typing import Annotated, Any, ClassVar, Literal, TypeVar, get_args, get_origin

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    GetCoreSchemaHandler,
    GetJsonSchemaHandler,
    StringConstraints,
    ValidationError,
)
from pydantic.json_schema import JsonSchemaValue
from pydantic_core import CoreSchema, core_schema

_MAJOR_MINOR = re.compile(r"(\d+)\.(\d+)")

# A key or name such as `hook_strength`. Also the shape of an artifact's `kind`.
SnakeName = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]*$")]
# Text with at least one non-space character. A pattern (rather than strip + min_length) keeps
# the exported schema as strict as the model.
NonBlank = Annotated[str, StringConstraints(pattern=r"\S")]
# The id of an item that other items, or other artifacts, refer to, such as `c1` or `ch2-l3`.
ItemId = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$")]
# A production's slug, such as `earth-rings`: lowercase words joined by single hyphens. The cap
# matches the `productions.slug` column.
Slug = Annotated[str, StringConstraints(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$", max_length=120)]
# A length of time in seconds: finite and above zero.
Seconds = Annotated[float, Field(gt=0, allow_inf_nan=False)]
# A point on a timeline, in seconds from its start.
Timestamp = Annotated[float, Field(ge=0, allow_inf_nan=False)]
# How far apart two computed times may be and still count as the same instant. Sums of floats
# drift (0.1 + 0.2 > 0.3), so checks that compare a computed end with a start allow this much.
TIME_TOLERANCE_S = 1e-6
# A SHA-256 digest as 64 lowercase hex characters.
Sha256 = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
# A relative path with `/` separators. Every segment starts with a letter, digit or underscore,
# which rules out absolute paths, `..`, empty segments and hidden files.
PATH_SEGMENT = r"[A-Za-z0-9_][A-Za-z0-9_.-]*"
RelativePath = Annotated[str, StringConstraints(pattern=rf"^({PATH_SEGMENT}/)*{PATH_SEGMENT}$")]


def duplicates[T: Hashable](values: Iterable[T]) -> tuple[T, ...]:
    """Each value that appears more than once, named once, in the order it first repeats."""
    seen: set[T] = set()
    repeated: dict[T, None] = {}
    for value in values:
        if value in seen:
            repeated[value] = None
        seen.add(value)
    return tuple(repeated)


class FrozenMap[K, V](Mapping[K, V]):
    """A read-only copy of a mapping that hashes, copies and pickles, for mapping fields."""

    __slots__ = ("_data",)

    def __init__(self, data: Mapping[K, V]) -> None:
        self._data = dict(data)

    def __getitem__(self, key: K) -> V:
        return self._data[key]

    def __iter__(self) -> Iterator[K]:
        return iter(self._data)

    def __len__(self) -> int:
        return len(self._data)

    def __hash__(self) -> int:
        return hash(frozenset(self._data.items()))

    def __reduce__(self) -> tuple[type["FrozenMap[K, V]"], tuple[dict[K, V]]]:
        return (type(self), (self._data,))

    def __repr__(self) -> str:
        return f"FrozenMap({self._data!r})"


class _AsFrozenMap:
    """Validate as the annotated mapping, store a FrozenMap, and serialize it as a plain dict."""

    # `source` is whatever type Pydantic hands the hook; it's only passed back to the handler.
    def __get_pydantic_core_schema__(
        self, source: Any, handler: GetCoreSchemaHandler
    ) -> CoreSchema:
        mapping = handler(source)
        return core_schema.no_info_after_validator_function(
            FrozenMap,
            mapping,
            serialization=core_schema.plain_serializer_function_ser_schema(
                dict, return_schema=mapping
            ),
        )

    def __get_pydantic_json_schema__(
        self, schema: CoreSchema, handler: GetJsonSchemaHandler
    ) -> JsonSchemaValue:
        # Pydantic exports a constrained key type as patternProperties only, which JSON Schema
        # reads as "other keys are unchecked". Closing the object keeps the schema as strict as
        # the model, which rejects those keys.
        json_schema = handler(schema)
        if "patternProperties" in json_schema:
            json_schema["additionalProperties"] = False
        return json_schema


_K = TypeVar("_K")
_V = TypeVar("_V")

# The field type for a mapping in a contract: `FrozenMapping[SnakeName, float]`. Type checkers
# see a Mapping, so callers may pass a dict; the model stores a FrozenMap that can't change.
# The exported schema is the plain mapping schema in both validation and serialization modes.
FrozenMapping = Annotated[Mapping[_K, _V], _AsFrozenMap()]


class ContractModel(BaseModel):
    """A part of a contract: strict, closed to unknown fields and immutable, like Artifact."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class FileRef(ContractModel):
    """A file in the production's library, with the hash it must still have."""

    path: RelativePath = Field(description="The file, relative to the production's library folder.")
    sha256: Sha256 = Field(description="The file's SHA-256 when it was recorded.")


class Artifact(ContractModel):
    """A typed, versioned stage output that is never mutated after it's built.

    Subclasses set `kind` (the registry key and schema file name) and narrow `schema_version` to
    one `Literal["<major>.<minor>"]` with no default, so every file states its version.

    Validation is strict (no "true" -> True or "0.5" -> 0.5 coercion), so a model accepts exactly
    what its exported JSON Schema accepts. Parse files and LLM output with `model_validate_json`;
    in Python, pass tuples for array fields. Why: docs/adr/0008-strict-versioned-contracts.md.
    """

    kind: ClassVar[str]
    schema_version: str


def schema_version_of(model: type[Artifact]) -> str:
    """Return the one version a model accepts: a single `Literal` shaped `<major>.<minor>`."""
    annotation = model.model_fields["schema_version"].annotation
    values = get_args(annotation)
    if get_origin(annotation) is not Literal or len(values) != 1 or not isinstance(values[0], str):
        raise TypeError(
            f'{model.__name__}.schema_version must be one Literal string, like Literal["1.0"]'
        )
    version: str = values[0]
    if not _MAJOR_MINOR.fullmatch(version):
        raise TypeError(
            f"{model.__name__}.schema_version {version!r} is not <major>.<minor>, like '1.0'"
        )
    return version


def validation_problems(error: ValidationError) -> list[str]:
    """One `where: what` line per problem, in words a person can act on."""
    problems = []
    for problem in error.errors(include_url=False):
        where = ".".join(str(part) for part in problem["loc"]) or "(whole file)"
        problems.append(f"{where}: {problem['msg'].removeprefix('Value error, ')}")
    return problems


def schema_major(model: type[Artifact]) -> int:
    """Return the major version, which names the exported schema file (`<kind>.v<major>.json`)."""
    return int(schema_version_of(model).split(".")[0])
