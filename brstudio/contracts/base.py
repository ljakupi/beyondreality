"""The base every artifact builds on: immutable, closed to unknown fields, and versioned."""

import re
from typing import ClassVar, Literal, get_args, get_origin

from pydantic import BaseModel, ConfigDict

_MAJOR_MINOR = re.compile(r"(\d+)\.(\d+)")


class Artifact(BaseModel):
    """A typed, versioned stage output that is never mutated after it's built.

    Subclasses set `kind` (the registry key and schema file name) and narrow `schema_version` to
    one `Literal["<major>.<minor>"]` with no default, so every file states its version.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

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
