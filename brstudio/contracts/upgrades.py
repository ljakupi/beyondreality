"""Saved artifacts of an older minor version, read as the current one (#152, ADR 0034).

A contract accepts one version (ADR 0008). When a minor bump adds a field that older files can
be given safely, the file is upgraded as it's read, so a production made before the bump still
reruns and retakes. A version without an upgrade is left as it is, for validation to refuse.
"""

import json
from collections.abc import Callable

type Upgrade = Callable[[dict[str, object]], dict[str, object]]


def _storyboard_2_0(data: dict[str, object]) -> dict[str, object]:
    """2.0 to 2.1: a storyboard written before visual notes has none."""
    return {**data, "schema_version": "2.1", "visual_notes": []}


# (kind, the version a file says) to the step that brings it one version on.
UPGRADES: dict[tuple[str, str], Upgrade] = {
    ("storyboard", "2.0"): _storyboard_2_0,
}


def upgraded(kind: str, data: bytes) -> bytes:
    """`data`, a saved `kind`, upgraded to its contract's current version where a step exists."""
    try:
        parsed = json.loads(data)
    except ValueError:
        return data  # not JSON: validation reports it
    if not isinstance(parsed, dict):
        return data
    changed = False
    while isinstance(version := parsed.get("schema_version"), str) and (
        step := UPGRADES.get((kind, version))
    ):
        parsed, changed = step(parsed), True
    return json.dumps(parsed).encode() if changed else data
