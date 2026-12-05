"""Saved artifacts of an older minor version read as the current one (#152, ADR 0034)."""

import json

from brstudio.contracts.samples import sample_path
from brstudio.contracts.storyboard import Storyboard
from brstudio.contracts.upgrades import upgraded


def _storyboard_2_0() -> bytes:
    """The sample storyboard as a 2.0 file: no visual notes."""
    data = json.loads(sample_path("storyboard").read_text())
    data["schema_version"] = "2.0"
    del data["visual_notes"]
    return json.dumps(data).encode()


def test_upgraded_reads_a_2_0_storyboard_as_2_1_without_visual_notes() -> None:
    board = Storyboard.model_validate_json(upgraded("storyboard", _storyboard_2_0()))

    assert (board.schema_version, board.visual_notes) == ("2.1", ())


def test_upgraded_keeps_the_rest_of_a_2_0_storyboard() -> None:
    old = json.loads(_storyboard_2_0())

    new = json.loads(upgraded("storyboard", _storyboard_2_0()))

    assert {key: new[key] for key in old if key != "schema_version"} == {
        key: value for key, value in old.items() if key != "schema_version"
    }


def test_upgraded_leaves_a_current_storyboard_as_it_is() -> None:
    current = sample_path("storyboard").read_bytes()

    assert upgraded("storyboard", current) == current


def test_upgraded_leaves_other_kinds_as_they_are() -> None:
    script = sample_path("script").read_bytes()

    assert upgraded("script", script) == script


def test_upgraded_leaves_a_version_it_cant_upgrade_for_validation_to_refuse() -> None:
    data = json.loads(_storyboard_2_0())
    data["schema_version"] = "1.1"
    old = json.dumps(data).encode()

    assert upgraded("storyboard", old) == old
