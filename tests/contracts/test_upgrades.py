"""Saved artifacts of an older minor version read as the current one (#152, #158, ADR 0034)."""

import json
from typing import Any

from brstudio.contracts.keyframes import Keyframes
from brstudio.contracts.samples import sample_path
from brstudio.contracts.storyboard import Storyboard
from brstudio.contracts.upgrades import upgraded


def _without_subjects(data: dict[str, Any]) -> dict[str, Any]:
    """`data`, a storyboard, with no shot stating its subjects."""
    for scene in data["scenes"]:
        for shot in scene["shots"]:
            del shot["subjects"]
    return data


def _without_references(data: dict[str, Any]) -> dict[str, Any]:
    """`data`, a storyboard, with no visual note saying whether it needs a reference still."""
    for note in data.get("visual_notes", []):
        del note["reference"]
    return data


def _storyboard_2_2() -> bytes:
    """The sample storyboard as a 2.2 file: no note says whether it needs a reference still."""
    data = _without_references(json.loads(sample_path("storyboard").read_text()))
    data["schema_version"] = "2.2"
    return json.dumps(data).encode()


def _storyboard_2_1() -> bytes:
    """The sample storyboard as a 2.1 file: no shot lists its subjects."""
    data = _without_subjects(json.loads(_storyboard_2_2()))
    data["schema_version"] = "2.1"
    return json.dumps(data).encode()


def _storyboard_2_0() -> bytes:
    """The sample storyboard as a 2.0 file: no visual notes, no subjects."""
    data = json.loads(_storyboard_2_1())
    data["schema_version"] = "2.0"
    del data["visual_notes"]
    return json.dumps(data).encode()


def _keyframes_1_0() -> bytes:
    """The sample keyframes as a 1.0 file: no subject references."""
    data = json.loads(sample_path("keyframes").read_text())
    data["schema_version"] = "1.0"
    del data["references"]
    return json.dumps(data).encode()


def test_upgraded_reads_a_2_0_storyboard_as_current_without_visual_notes_or_subjects() -> None:
    board = Storyboard.model_validate_json(upgraded("storyboard", _storyboard_2_0()))

    assert (board.schema_version, board.visual_notes) == ("2.3", ())
    assert {shot.subjects for shot in board.shots} == {()}


def test_upgraded_reads_a_2_1_storyboard_as_current_with_no_subjects_on_any_shot() -> None:
    board = Storyboard.model_validate_json(upgraded("storyboard", _storyboard_2_1()))

    assert board.schema_version == "2.3"
    assert {shot.subjects for shot in board.shots} == {()}


def test_upgraded_reads_a_2_2_storyboard_as_2_3_with_a_reference_for_every_note() -> None:
    # A storyboard made before #172 gave every recurring subject a reference still; it keeps them.
    board = Storyboard.model_validate_json(upgraded("storyboard", _storyboard_2_2()))

    assert board.schema_version == "2.3"
    assert board.visual_notes
    assert {note.reference for note in board.visual_notes} == {True}


def test_upgraded_keeps_the_rest_of_a_2_2_storyboard() -> None:
    old = json.loads(_storyboard_2_2())

    new = json.loads(upgraded("storyboard", _storyboard_2_2()))

    assert _without_references(new) | {"schema_version": "2.2"} == old


def test_upgraded_keeps_the_rest_of_a_2_1_storyboard() -> None:
    old = json.loads(_storyboard_2_1())

    new = json.loads(upgraded("storyboard", _storyboard_2_1()))

    assert _without_references(_without_subjects(new)) | {"schema_version": "2.1"} == old


def test_upgraded_keeps_the_rest_of_a_2_0_storyboard() -> None:
    old = json.loads(_storyboard_2_0())

    new = json.loads(upgraded("storyboard", _storyboard_2_0()))

    del new["visual_notes"]
    assert _without_subjects(new) | {"schema_version": "2.0"} == old


def test_upgraded_leaves_a_current_storyboard_as_it_is() -> None:
    current = sample_path("storyboard").read_bytes()

    assert upgraded("storyboard", current) == current


def test_upgraded_reads_1_0_keyframes_as_1_1_without_references() -> None:
    keyframes = Keyframes.model_validate_json(upgraded("keyframes", _keyframes_1_0()))

    assert (keyframes.schema_version, keyframes.references) == ("1.1", ())


def test_upgraded_keeps_the_rest_of_1_0_keyframes() -> None:
    old = json.loads(_keyframes_1_0())

    new = json.loads(upgraded("keyframes", _keyframes_1_0()))

    del new["references"]
    assert new | {"schema_version": "1.0"} == old


def test_upgraded_leaves_other_kinds_as_they_are() -> None:
    script = sample_path("script").read_bytes()

    assert upgraded("script", script) == script


def test_upgraded_leaves_a_version_it_cant_upgrade_for_validation_to_refuse() -> None:
    data = json.loads(_storyboard_2_0())
    data["schema_version"] = "1.1"
    old = json.dumps(data).encode()

    assert upgraded("storyboard", old) == old
