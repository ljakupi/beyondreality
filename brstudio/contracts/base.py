"""The base every artifact builds on: immutable, closed to unknown fields, and versioned."""

import re
from collections.abc import Iterator, Mapping
from typing import ClassVar, Literal, get_args, get_origin

from pydantic import BaseModel, ConfigDict

_MAJOR_MINOR = re.compile(r"(\d+)\.(\d+)")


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


class Artifact(BaseModel):
    """A typed, versioned stage output that is never mutated after it's built.

    Subclasses set `kind` (the registry key and schema file name) and narrow `schema_version` to
    one `Literal["<major>.<minor>"]` with no default, so every file states its version.

    Validation is strict (no "true" -> True or "0.5" -> 0.5 coercion), so a model accepts exactly
    what its exported JSON Schema accepts. Parse files and LLM output with `model_validate_json`;
    in Python, pass tuples for array fields. Why: docs/adr/0008-strict-versioned-contracts.md.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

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


def schema_major(model: type[Artifact]) -> int:
    """Return the major version, which names the exported schema file (`<kind>.v<major>.json`)."""
    return int(schema_version_of(model).split(".")[0])
