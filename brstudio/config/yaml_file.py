"""Read a hand-edited YAML config file as JSON text, so a strict Pydantic model can validate it.

The brand bible and the model registry are both YAML that people edit by hand. Turning the YAML
into JSON first keeps their models strict (ADR 0008) while YAML lists still become arrays, and a
repeated key is an error instead of silently keeping the last value.
"""

import json
from collections.abc import Hashable
from pathlib import Path

import yaml

from brstudio.errors import YamlFileError

_MERGE_TAG = "tag:yaml.org,2002:merge"


class _UniqueKeyLoader(yaml.SafeLoader):
    """SafeLoader that rejects a repeated key instead of silently keeping the last one."""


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


def read_yaml_as_json(path: Path) -> str:
    """The file's YAML as JSON text, or YamlFileError saying what's wrong and where."""
    try:
        data = yaml.load(path.read_text(encoding="utf-8"), Loader=_UniqueKeyLoader)
    except (OSError, UnicodeDecodeError) as error:
        raise YamlFileError(path, f"can't read the file: {error}") from error
    except yaml.YAMLError as error:
        raise YamlFileError(path, _yaml_problem(error)) from error
    try:
        return json.dumps(data, allow_nan=False)
    except (TypeError, ValueError) as error:
        problem = (
            "only strings, numbers, booleans, lists and mappings are allowed; quote dates and "
            f"use finite numbers ({error})"
        )
        raise YamlFileError(path, problem) from error
