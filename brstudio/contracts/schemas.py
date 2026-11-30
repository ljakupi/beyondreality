"""Export each artifact's JSON Schema to `schemas/`, and detect files that drift from the models."""

import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

from brstudio.contracts.base import Artifact, schema_major
from brstudio.contracts.registry import ARTIFACTS

JSON_SCHEMA_DIALECT = "https://json-schema.org/draft/2020-12/schema"
_SCHEMA_FILE = re.compile(r"[a-z][a-z0-9_]*\.v\d+\.json")


def schema_filename(model: type[Artifact]) -> str:
    """Name the file `<kind>.v<major>.json`.

    A minor bump rewrites the file. A major bump replaces it with the next `v<major>` file, since
    the registry holds one version per kind; older schemas stay in git history.
    """
    return f"{model.kind}.v{schema_major(model)}.json"


def render_schema(model: type[Artifact]) -> str:
    """Return the model's JSON Schema as the exact text the committed file must hold."""
    schema = {"$schema": JSON_SCHEMA_DIALECT, **model.model_json_schema()}
    return json.dumps(schema, indent=2, ensure_ascii=False) + "\n"


def render_schemas(models: Iterable[type[Artifact]] | None = None) -> dict[str, str]:
    """Render every registered model (or the given ones), keyed by file name."""
    rendered: dict[str, str] = {}
    for model in ARTIFACTS.values() if models is None else models:
        name = schema_filename(model)
        if name in rendered:
            raise ValueError(f"Two models export to {name}")
        rendered[name] = render_schema(model)
    return rendered


@dataclass(frozen=True)
class Drift:
    """Schema files that don't match the models: missing, out of date, or left from an old model."""

    missing: tuple[str, ...] = ()
    changed: tuple[str, ...] = ()
    stale: tuple[str, ...] = ()

    def __bool__(self) -> bool:
        return bool(self.missing or self.changed or self.stale)

    def describe(self) -> str:
        """Say which files differ and how to fix them."""
        lines = ["schemas/ doesn't match the models. Run: make schemas"]
        for label, names in (
            ("missing", self.missing),
            ("changed", self.changed),
            ("stale", self.stale),
        ):
            lines.extend(f"  {label}: {name}" for name in names)
        return "\n".join(lines)


def find_drift(rendered: Mapping[str, str], directory: Path) -> Drift:
    """Compare rendered schemas with the files in `directory` named like `<kind>.v<major>.json`.

    Other files (fixtures, notes) are never counted, so `write_schemas` can't delete them.
    """
    existing = (
        {p.name: p for p in directory.iterdir() if _SCHEMA_FILE.fullmatch(p.name)}
        if directory.is_dir()
        else {}
    )
    return Drift(
        missing=tuple(sorted(name for name in rendered if name not in existing)),
        changed=tuple(
            sorted(
                name
                for name, text in rendered.items()
                if name in existing and existing[name].read_text(encoding="utf-8") != text
            )
        ),
        stale=tuple(sorted(name for name in existing if name not in rendered)),
    )


def write_schemas(rendered: Mapping[str, str], directory: Path) -> Drift:
    """Make `directory`'s `*.json` files match `rendered` exactly, and return what changed."""
    drift = find_drift(rendered, directory)
    directory.mkdir(parents=True, exist_ok=True)
    for name in (*drift.missing, *drift.changed):
        (directory / name).write_text(rendered[name], encoding="utf-8")
    for name in drift.stale:
        (directory / name).unlink()
    return drift
