import json
from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from brstudio.contracts.base import schema_version_of
from brstudio.contracts.edit_plan import (
    BrandLook,
    Captions,
    EditPlan,
    Export,
    FileRef,
    LutFile,
    MusicClip,
    NarrationClip,
    Production,
    SfxClip,
    TitleCard,
    Tracks,
    Transition,
    VideoClip,
)
from tests.contracts.paths import with_value


def _file(path: str, digit: str) -> dict[str, str]:
    return {"path": path, "sha256": digit * 64}


VALID: dict[str, Any] = {
    "schema_version": "1.0",
    "production": {
        "slug": "earth-rings",
        "title": "What If Earth Had Rings Like Saturn?",
        "fps": 30.0,
        "resolution": {"width": 1920, "height": 1080},
    },
    "brand": {"lut": _file("brand/br_cinematic.cube", "3"), "loudness_lufs": -14.0},
    "tracks": {
        "v1": [
            {
                "id": "sh1",
                "asset": _file("video/sh1_v2.mp4", "a"),
                "in_s": 0.0,
                "out_s": 4.2,
                "at_s": 0.0,
                "motion": "push_in",
                "transition_out": {"type": "crossfade", "duration_s": 0.5},
            },
            {
                "id": "sh2",
                "asset": _file("video/sh2_v1.mp4", "b"),
                "in_s": 1.0,
                "out_s": 6.0,
                "at_s": 4.2,
                "motion": "static",
                "transition_out": None,
            },
            {
                "id": "sh3",
                "asset": _file("video/sh3_v1.mp4", "c"),
                "in_s": 0.0,
                "out_s": 4.8,
                "at_s": 9.2,
                "motion": "pan_left",
                "transition_out": {"type": "dip_to_black", "duration_s": 1.0},
            },
        ],
        "a1_narration": [
            {
                "asset": _file("audio/ch01.wav", "d"),
                "at_s": 0.5,
                "duration_s": 13.0,
                "alignment": _file("audio/ch01.align.json", "e"),
            }
        ],
        "a2_music": [
            {
                "asset": _file("audio/music_m1.wav", "f"),
                "at_s": 0.0,
                "duration_s": 14.0,
                "duck_db": -12.0,
            }
        ],
        "a3_sfx": [{"asset": _file("audio/sfx_x1.wav", "1"), "at_s": 9.5, "duration_s": 2.0}],
        "t1_titles": [
            {
                "text": "Chapter 1 — The Day the Sky Changed",
                "at_s": 4.2,
                "duration_s": 3.0,
                "style": "chapter",
            }
        ],
    },
    "captions": {
        "source": _file("audio/full.align.json", "2"),
        "burn_in": False,
        "sidecar": "srt",
    },
    "chapters": [
        {"at_s": 0.0, "title": "Intro"},
        {"at_s": 4.2, "title": "The Day the Sky Changed"},
    ],
    "exports": [
        {"name": "master", "aspect": "16:9", "from_s": None, "to_s": None, "reframe": None},
        {
            "name": "short_01",
            "aspect": "9:16",
            "from_s": 2.0,
            "to_s": 12.0,
            "reframe": "subject_track",
        },
    ],
}


def _validate(data: dict[str, Any]) -> EditPlan:
    return EditPlan.model_validate_json(json.dumps(data))


def _with(path: str, value: Any) -> dict[str, Any]:
    return with_value(VALID, path, value)


def test_edit_plan_accepts_the_example_plan() -> None:
    plan = _validate(VALID)

    assert [c.id for c in plan.tracks.v1] == ["sh1", "sh2", "sh3"]
    assert plan.tracks.v1[1].duration_s == pytest.approx(5.0)


def test_edit_plan_lasts_until_the_last_video_clip_ends() -> None:
    assert _validate(VALID).duration_s == pytest.approx(14.0)


# --- V1: order, gaps, overlaps, durations -------------------------------------------------


def test_edit_plan_needs_a_video_clip() -> None:
    with pytest.raises(ValidationError, match="v1"):
        _validate(_with("tracks.v1", []))


def test_edit_plan_rejects_a_first_clip_that_does_not_start_at_zero() -> None:
    with pytest.raises(ValidationError, match=r"v1 must start at 0 s; 'sh1' starts at 0\.5 s"):
        _validate(_with("tracks.v1.0.at_s", 0.5))


def test_edit_plan_rejects_a_gap_on_v1() -> None:
    with pytest.raises(
        ValidationError,
        match=r"v1 has a gap of 0\.3 s between 'sh1' \(ends 4\.2 s\) and 'sh2' \(starts 4\.5 s\)",
    ):
        _validate(_with("tracks.v1.1.at_s", 4.5))


def test_edit_plan_rejects_overlapping_clips_on_v1() -> None:
    with pytest.raises(
        ValidationError,
        match=r"v1 clips 'sh1' \(ends 4\.2 s\) and 'sh2' \(starts 4 s\) overlap by 0\.2 s",
    ):
        _validate(_with("tracks.v1.1.at_s", 4.0))


def test_edit_plan_accepts_clips_that_meet_within_float_rounding() -> None:
    # sh1 lasts 0.1 + 0.2 s, a hair over 0.3 s; sh2 starts at 0.3 s and runs to 9.2 s.
    data = _with("tracks.v1.0.out_s", 0.1 + 0.2)
    data["tracks"]["v1"][0]["transition_out"] = None
    data["tracks"]["v1"][1]["at_s"] = 0.3
    data["tracks"]["v1"][1]["out_s"] = 9.9

    assert _validate(data).tracks.v1[1].at_s == 0.3


@pytest.mark.parametrize("out_s", [1.0, 0.0])
def test_edit_plan_rejects_a_clip_without_a_positive_duration(out_s: float) -> None:
    data = _with("tracks.v1.0.in_s", 1.0)
    data["tracks"]["v1"][0]["out_s"] = out_s

    with pytest.raises(ValidationError, match=r"clip 'sh1' must end after it starts: in_s 1 s"):
        _validate(data)


def test_edit_plan_rejects_a_clip_id_used_twice() -> None:
    with pytest.raises(ValidationError, match="duplicate v1 clip id 'sh1'"):
        _validate(_with("tracks.v1.1.id", "sh1"))


# --- Transitions -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "value", "message"),
    [
        ("tracks.v1.0.transition_out.duration_s", 4.2, "'sh1' .4.2 s. and 'sh2' .5 s."),
        (
            "tracks.v1.1.transition_out",
            {"type": "crossfade", "duration_s": 5.0},
            "'sh2' .5 s. and 'sh3' .4.8 s.",
        ),
    ],
)
def test_edit_plan_rejects_a_transition_not_shorter_than_both_clips(
    path: str, value: Any, message: str
) -> None:
    with pytest.raises(
        ValidationError, match=f"transition after .* must be shorter than {message}"
    ):
        _validate(_with(path, value))


def test_edit_plan_rejects_a_crossfade_into_a_clip_without_a_lead_in_handle() -> None:
    # The crossfade after sh1 lasts 0.5 s, centred on the cut, so sh2 needs 0.25 s before in_s.
    data = _with("tracks.v1.1.in_s", 0.2)
    data["tracks"]["v1"][1]["out_s"] = 5.2

    with pytest.raises(
        ValidationError,
        match=r"crossfade into 'sh2' needs 0\.25 s of its source before in_s, which is 0\.2 s",
    ):
        _validate(data)


def test_edit_plan_accepts_a_dip_to_black_into_a_clip_that_starts_at_zero() -> None:
    data = _with("tracks.v1.0.transition_out.type", "dip_to_black")
    data["tracks"]["v1"][1]["in_s"] = 0.0
    data["tracks"]["v1"][1]["out_s"] = 5.0

    assert _validate(data).tracks.v1[1].in_s == 0.0


def test_edit_plan_rejects_a_transition_on_the_last_clip_not_shorter_than_it() -> None:
    with pytest.raises(ValidationError, match="transition after 'sh3' must be shorter than 'sh3'"):
        _validate(_with("tracks.v1.2.transition_out.duration_s", 4.8))


def test_edit_plan_rejects_a_crossfade_out_of_the_last_clip() -> None:
    with pytest.raises(ValidationError, match="the last clip 'sh3' can't crossfade"):
        _validate(_with("tracks.v1.2.transition_out.type", "crossfade"))


# --- Other tracks ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "value", "message"),
    [
        ("tracks.a1_narration.0.duration_s", 14.0, "narration clip 1 ends at 14.5 s"),
        ("tracks.a2_music.0.duration_s", 15.0, "music clip 1 ends at 15 s"),
        ("tracks.a3_sfx.0.at_s", 13.0, "sfx clip 1 ends at 15 s"),
        ("tracks.t1_titles.0.at_s", 12.0, "title 1 ends at 15 s"),
    ],
)
def test_edit_plan_rejects_anything_that_ends_after_the_film(
    path: str, value: float, message: str
) -> None:
    with pytest.raises(ValidationError, match=rf"{message}, after the film ends at 14 s"):
        _validate(_with(path, value))


@pytest.mark.parametrize(
    ("track", "message"),
    [
        ("a1_narration", "narration clip 2 starts at 5 s, before clip 1 ends at 6.5 s"),
        ("a2_music", "music clip 2 starts at 5 s, before clip 1 ends at 6 s"),
        ("t1_titles", "title 2 starts at 5 s, before title 1 ends at 10.2 s"),
    ],
)
def test_edit_plan_rejects_overlaps_on_a_track_that_forbids_them(track: str, message: str) -> None:
    data = _with(f"tracks.{track}.0.duration_s", 6.0)
    second = dict(data["tracks"][track][0]) | {"at_s": 5.0, "duration_s": 3.0}
    data["tracks"][track].append(second)

    with pytest.raises(ValidationError, match=message.replace(".", r"\.")):
        _validate(data)


def test_edit_plan_accepts_overlapping_sound_effects() -> None:
    data = _with("tracks.a3_sfx", [VALID["tracks"]["a3_sfx"][0]] * 2)

    assert len(_validate(data).tracks.a3_sfx) == 2


@pytest.mark.parametrize("value", [-41.0, 1.0])
def test_edit_plan_rejects_a_duck_level_out_of_range(value: float) -> None:
    with pytest.raises(ValidationError, match="duck_db"):
        _validate(_with("tracks.a2_music.0.duck_db", value))


def test_edit_plan_rejects_captions_that_go_nowhere() -> None:
    data = _with("captions.sidecar", None)

    with pytest.raises(ValidationError, match="captions must be burned in or written as a sidecar"):
        _validate(data)


# --- Chapters ----------------------------------------------------------------------------


def test_edit_plan_rejects_chapters_that_do_not_start_at_zero() -> None:
    with pytest.raises(ValidationError, match="the first chapter must start at 0 s"):
        _validate(_with("chapters.0.at_s", 1.0))


def test_edit_plan_rejects_chapters_out_of_order() -> None:
    with pytest.raises(ValidationError, match=r"chapter 'The Day the Sky Changed' at 0 s must"):
        _validate(_with("chapters.1.at_s", 0.0))


def test_edit_plan_rejects_a_chapter_that_starts_after_the_film() -> None:
    with pytest.raises(
        ValidationError, match=r"chapter 'The Day the Sky Changed' starts at 14 s, at or after"
    ):
        _validate(_with("chapters.1.at_s", 14.0))


# --- Exports -----------------------------------------------------------------------------


def test_edit_plan_rejects_an_export_range_past_the_end_of_the_film() -> None:
    with pytest.raises(
        ValidationError, match=r"export 'short_01' ends at 20 s, after the film ends at 14 s"
    ):
        _validate(_with("exports.1.to_s", 20.0))


@pytest.mark.parametrize("to_s", [2.0, 1.0])
def test_edit_plan_rejects_an_export_range_that_ends_before_it_starts(to_s: float) -> None:
    with pytest.raises(ValidationError, match="export 'short_01' must end after it starts"):
        _validate(_with("exports.1.to_s", to_s))


def test_edit_plan_rejects_an_export_with_half_a_range() -> None:
    with pytest.raises(ValidationError, match="export 'short_01' needs both from_s and to_s"):
        _validate(_with("exports.1.to_s", None))


@pytest.mark.parametrize(
    ("aspect", "reframe", "message"),
    [
        ("9:16", None, "export 'short_01' is 9:16, so it needs a reframe"),
        ("16:9", "center", "export 'short_01' is 16:9, so it has no reframe"),
    ],
)
def test_edit_plan_checks_reframe_against_the_aspect(
    aspect: str, reframe: str | None, message: str
) -> None:
    data = _with("exports.1.aspect", aspect)
    data["exports"][1]["reframe"] = reframe

    with pytest.raises(ValidationError, match=message):
        _validate(data)


def test_edit_plan_needs_a_full_length_master_export() -> None:
    with pytest.raises(ValidationError, match="at least one export must be the full film at 16:9"):
        _validate(_with("exports", [VALID["exports"][1]]))


def test_edit_plan_rejects_an_export_name_used_twice() -> None:
    with pytest.raises(ValidationError, match="duplicate export name 'master'"):
        _validate(_with("exports.1.name", "master"))


# --- Values, strictness, round trip ------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "value"),
    [
        ("production.slug", "Earth Rings"),
        ("production.fps", 0),
        ("brand.lut.path", "luts/look.png"),
        ("brand.lut.sha256", "abc"),
        ("production.slug", "x" * 121),
        ("brand.loudness_lufs", 0.0),
        ("tracks.v1.0.asset.sha256", "abc"),
        ("tracks.v1.0.asset.path", "/abs/sh1.mp4"),
        ("tracks.v1.0.in_s", -1.0),
        ("tracks.v1.0.motion", "zoom"),
        ("tracks.v1.0.transition_out.type", "wipe"),
        ("tracks.t1_titles.0.style", "Chapter"),
        ("exports.0.aspect", "4:3"),
    ],
)
def test_edit_plan_rejects_bad_values(path: str, value: Any) -> None:
    field = next(part for part in reversed(path.split(".")) if not part.isdigit())
    with pytest.raises(ValidationError, match=field):
        _validate(_with(path, value))


def test_edit_plan_json_does_not_coerce_types() -> None:
    with pytest.raises(ValidationError, match="at_s"):
        _validate(_with("tracks.v1.0.at_s", "0"))


def test_edit_plan_round_trips_through_json() -> None:
    plan = _validate(VALID)

    assert EditPlan.model_validate_json(plan.model_dump_json()) == plan


def test_edit_plan_schema_leaves_out_the_derived_values() -> None:
    assert set(EditPlan.model_json_schema()["properties"]) == {
        "schema_version",
        "production",
        "brand",
        "tracks",
        "captions",
        "chapters",
        "exports",
    }


def test_edit_plan_reports_its_kind_and_version() -> None:
    assert (EditPlan.kind, schema_version_of(EditPlan)) == ("edit_plan", "1.0")


@pytest.mark.parametrize(
    "model",
    [
        EditPlan,
        Production,
        BrandLook,
        LutFile,
        FileRef,
        Tracks,
        VideoClip,
        Transition,
        NarrationClip,
        MusicClip,
        SfxClip,
        TitleCard,
        Captions,
        Export,
    ],
)
def test_edit_plan_documents_every_field(model: type[BaseModel]) -> None:
    assert [name for name, f in model.model_fields.items() if not f.description] == []
