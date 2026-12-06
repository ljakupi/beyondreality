"""Saved artifacts of an older minor version, read as the current one (#152, #158, #172).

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


def _storyboard_2_1(data: dict[str, object]) -> dict[str, object]:
    """2.1 to 2.2: a shot written before shots listed their subjects lists none."""
    result: dict[str, object] = {**data, "schema_version": "2.2"}
    if isinstance(scenes := data.get("scenes"), list):
        result["scenes"] = [_with_shot_subjects(scene) for scene in scenes]
    return result


def _with_shot_subjects(scene: object) -> object:
    """`scene` with `"subjects": []` on each of its shots (anything else left for validation)."""
    if not isinstance(scene, dict) or not isinstance(shots := scene.get("shots"), list):
        return scene
    return {**scene, "shots": [_with_subjects(shot) for shot in shots]}


def _with_subjects(shot: object) -> object:
    """`shot` listing no subjects, if it's an object."""
    return {**shot, "subjects": []} if isinstance(shot, dict) else shot


def _storyboard_2_2(data: dict[str, object]) -> dict[str, object]:
    """2.2 to 2.3: a note written before notes said whether they need a reference still keeps
    one, as every recurring subject then had (#172)."""
    result: dict[str, object] = {**data, "schema_version": "2.3"}
    if isinstance(notes := data.get("visual_notes"), list):
        result["visual_notes"] = [
            {**note, "reference": True} if isinstance(note, dict) else note for note in notes
        ]
    return result


def _keyframes_1_0(data: dict[str, object]) -> dict[str, object]:
    """1.0 to 1.1: stills made before subject references have none."""
    return {**data, "schema_version": "1.1", "references": []}


# (kind, the version a file says) to the step that brings it one version on.
UPGRADES: dict[tuple[str, str], Upgrade] = {
    ("storyboard", "2.0"): _storyboard_2_0,
    ("storyboard", "2.1"): _storyboard_2_1,
    ("storyboard", "2.2"): _storyboard_2_2,
    ("keyframes", "1.0"): _keyframes_1_0,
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
