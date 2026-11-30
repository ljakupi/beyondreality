import json
from typing import Any

import pytest
from pydantic import ValidationError

from brstudio.contracts.base import schema_version_of
from brstudio.contracts.sound import MusicCue, SfxCue, SoundPlan
from tests.contracts.paths import with_value

VALID: dict[str, Any] = {
    "schema_version": "1.0",
    "music": [
        {"id": "m1", "at_s": 0, "duration_s": 45.0, "prompt": "Slow ambient synth, awe, no drums"},
        {"id": "m2", "at_s": 45.0, "duration_s": 45.0, "prompt": "Warm strings, rising"},
    ],
    "sfx": [
        {
            "id": "x1",
            "shot_id": "sh3",
            "offset_s": 0.5,
            "duration_s": 2.0,
            "prompt": "Ice cracking in vacuum",
        },
    ],
}


def _validate(data: dict[str, Any]) -> SoundPlan:
    return SoundPlan.model_validate_json(json.dumps(data))


def _with(path: str, value: Any) -> dict[str, Any]:
    return with_value(VALID, path, value)


def test_sound_plan_accepts_music_and_effects() -> None:
    plan = _validate(VALID)

    assert [c.id for c in plan.music] == ["m1", "m2"]
    assert plan.sfx[0].shot_id == "sh3"


def test_sound_plan_accepts_no_effects() -> None:
    assert _validate(_with("sfx", [])).sfx == ()


def test_sound_plan_needs_at_least_one_music_cue() -> None:
    with pytest.raises(ValidationError, match="music"):
        _validate(_with("music", []))


def test_sound_plan_rejects_a_cue_id_used_twice_across_music_and_effects() -> None:
    with pytest.raises(ValidationError, match="duplicate cue id 'm1'"):
        _validate(_with("sfx.0.id", "m1"))


def test_sound_plan_rejects_music_cues_that_overlap() -> None:
    with pytest.raises(
        ValidationError, match=r"music cue 'm2' starts at 40\.0 s, before 'm1' ends at 45\.0 s"
    ):
        _validate(_with("music.1.at_s", 40.0))


def test_sound_plan_rejects_music_cues_out_of_order() -> None:
    data = _with("music.1.at_s", 0)
    data["music"][0]["at_s"] = 50.0

    with pytest.raises(ValidationError, match="music cue 'm2' starts at 0"):
        _validate(data)


@pytest.mark.parametrize(
    ("path", "value"),
    [
        ("music.0.at_s", -1.0),
        ("music.0.duration_s", 0),
        ("sfx.0.offset_s", -0.1),
        ("sfx.0.duration_s", -2.0),
        ("sfx.0.shot_id", "Shot 3"),
        ("sfx.0.prompt", " "),
    ],
)
def test_sound_plan_rejects_bad_values(path: str, value: Any) -> None:
    with pytest.raises(ValidationError, match=path.rsplit(".", maxsplit=1)[-1]):
        _validate(_with(path, value))


def test_sound_plan_json_does_not_coerce_types() -> None:
    with pytest.raises(ValidationError, match="duration_s"):
        _validate(_with("music.0.duration_s", "45"))


def test_sound_plan_round_trips_through_json() -> None:
    plan = _validate(VALID)

    assert SoundPlan.model_validate_json(plan.model_dump_json()) == plan


def test_sound_plan_reports_its_kind_and_version() -> None:
    assert (SoundPlan.kind, schema_version_of(SoundPlan)) == ("sound_plan", "1.0")


@pytest.mark.parametrize("model", [SoundPlan, MusicCue, SfxCue])
def test_sound_plan_documents_every_field(model: type[SoundPlan | MusicCue | SfxCue]) -> None:
    assert [name for name, f in model.model_fields.items() if not f.description] == []


def test_sound_plan_accepts_a_cue_that_starts_exactly_where_the_last_ends() -> None:
    data = _with("music.0.at_s", 0.1)
    data["music"][0]["duration_s"] = 0.2
    data["music"][1]["at_s"] = 0.3

    assert _validate(data).music[1].at_s == 0.3
