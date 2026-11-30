"""Load and check `brand/brand_bible.yaml`, which every stage reads for voice, look and pacing."""

import json
from collections.abc import Hashable
from pathlib import Path

import yaml
from pydantic import ValidationError

from brstudio.contracts.base import validation_problems
from brstudio.contracts.brand import BrandBible
from brstudio.errors import BrandBibleError

DEFAULT_PATH = Path("brand") / "brand_bible.yaml"


class _UniqueKeyLoader(yaml.SafeLoader):
    """SafeLoader that rejects a repeated key instead of silently keeping the last one."""


_MERGE_TAG = "tag:yaml.org,2002:merge"


def _construct_mapping(loader: _UniqueKeyLoader, node: yaml.MappingNode) -> dict[object, object]:
    seen: set[object] = set()
    for key_node, _ in node.value:
        if key_node.tag == _MERGE_TAG:
            continue  # `<<: *anchor`; construct_mapping below expands it
        key = loader.construct_object(key_node)
        if not isinstance(key, Hashable):
            raise yaml.constructor.ConstructorError(
                None, None, "found unhashable key", key_node.start_mark
            )
        if key in seen:
            raise yaml.constructor.ConstructorError(
                None, None, f"duplicate key {key!r}", key_node.start_mark
            )
        seen.add(key)
    return loader.construct_mapping(node)


_UniqueKeyLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_mapping)


def _yaml_problem(error: yaml.YAMLError) -> str:
    if isinstance(error, yaml.MarkedYAMLError) and error.problem_mark is not None:
        mark = error.problem_mark
        return f"line {mark.line + 1}, column {mark.column + 1}: {error.problem}"
    return f"not valid YAML: {error}"


def load_brand_bible(path: Path) -> BrandBible:
    """Parse and validate the bible, raising BrandBibleError with every problem found.

    The YAML is turned into JSON and validated as JSON, so the contract stays strict (ADR 0008)
    while YAML lists still become arrays. Values JSON can't hold, such as dates, are rejected.
    """
    try:
        data = yaml.load(path.read_text(encoding="utf-8"), Loader=_UniqueKeyLoader)
    except (OSError, UnicodeDecodeError) as error:
        raise BrandBibleError(path, (f"can't read the file: {error}",)) from error
    except yaml.YAMLError as error:
        raise BrandBibleError(path, (_yaml_problem(error),)) from error
    try:
        text = json.dumps(data, allow_nan=False)
    except (TypeError, ValueError) as error:
        problem = (
            "only strings, numbers, booleans, lists and mappings are allowed; quote dates and "
            f"use finite numbers ({error})"
        )
        raise BrandBibleError(path, (problem,)) from error
    try:
        return BrandBible.model_validate_json(text)
    except ValidationError as error:
        raise BrandBibleError(path, tuple(validation_problems(error))) from error


def missing_files(bible: BrandBible, base_dir: Path) -> list[str]:
    """List each file the bible refers to that doesn't exist, relative to `base_dir`."""
    referenced = [("look.lut", bible.look.lut)]
    referenced += [
        (f"look.fonts.{role}.file", font.file)
        for role, font in bible.look.fonts.items()
        if font.file is not None
    ]
    return [
        f"{where}: {base_dir / relative} not found"
        for where, relative in referenced
        if not (base_dir / relative).is_file()
    ]


def placeholder_warnings(bible: BrandBible) -> list[str]:
    """Warn about values that are fine for now but must change before the first real video."""
    voices = (("primary", bible.narrator.primary), ("backup", bible.narrator.backup))
    return [
        f"the narrator {role} voice is a placeholder ({voice.voice_id}). Choose the ElevenLabs "
        "voice and check its commercial terms before video #1."
        for role, voice in voices
        if voice.is_placeholder
    ]
