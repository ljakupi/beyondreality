"""The pure edit plan compiler, on inputs the fake stages made (tests/fixtures/edit_plan/)."""

from dataclasses import replace
from pathlib import Path

import pytest

from brstudio.contracts.base import Artifact
from brstudio.contracts.edit_plan import LutFile, TransitionType
from brstudio.contracts.music import Music
from brstudio.contracts.narration import Narration
from brstudio.contracts.script import Script
from brstudio.contracts.storyboard import CameraMove, Storyboard
from brstudio.contracts.visuals import Visuals
from brstudio.errors import StageInputError
from brstudio.stages.edit_compile import EditSources, compile_edit_plan

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "edit_plan"
SNAPSHOT = FIXTURES / "rings.edit_plan.json"


def _load[A: Artifact](model: type[A]) -> A:
    return model.model_validate_json((FIXTURES / f"{model.kind}.json").read_bytes())


# Three scenes: sc1 (sh1, sh2), sc2 (sh3), sc3 (sh4); clips 5, 4, 5 and 3 s long; 13 s of narration.
SOURCES = EditSources(
    slug="what-if-earth-had-rings",
    title="What if Earth had rings",
    script=_load(Script),
    storyboard=_load(Storyboard),
    narration=_load(Narration),
    visuals=_load(Visuals),
    music=_load(Music),
    lut=LutFile(path="brand/br_cinematic.cube", sha256="ab" * 32),
    loudness_lufs=-14.0,
)


def _with_clip_length(shot_id: str, length_s: float) -> EditSources:
    shots = tuple(
        s.model_copy(update={"spec": s.spec.model_copy(update={"duration_s": length_s})})
        if s.id == shot_id
        else s
        for s in SOURCES.visuals.shots
    )
    return replace(SOURCES, visuals=SOURCES.visuals.model_copy(update={"shots": shots}))


def _dumped(sources: EditSources) -> str:
    return compile_edit_plan(sources).model_dump_json(indent=2) + "\n"


def test_compile_edit_plan_matches_the_golden_snapshot_byte_for_byte() -> None:
    first, second = _dumped(SOURCES), _dumped(SOURCES)

    assert first == second
    assert first == SNAPSHOT.read_text(encoding="utf-8")


def test_compile_edit_plan_places_each_fitted_shots_clip_where_the_narration_put_it() -> None:
    plan = compile_edit_plan(SOURCES)

    fitted = SOURCES.narration.shots
    assert [(c.id, c.at_s) for c in plan.tracks.v1] == [(s.id, s.at_s) for s in fitted]
    assert [c.duration_s for c in plan.tracks.v1] == pytest.approx([s.duration_s for s in fitted])
    assert plan.duration_s == pytest.approx(SOURCES.narration.duration_s)
    assert {c.motion for c in plan.tracks.v1} == {CameraMove.STATIC}


def test_compile_edit_plan_crossfades_where_the_scene_changes_and_cuts_within_one() -> None:
    plan = compile_edit_plan(SOURCES)

    kinds = [c.transition_out.type if c.transition_out else None for c in plan.tracks.v1]
    assert kinds == [
        None,  # sh1 -> sh2, both in sc1
        TransitionType.CROSSFADE,
        TransitionType.CROSSFADE,
        TransitionType.DIP_TO_BLACK,  # the end
    ]
    assert [c.in_s for c in plan.tracks.v1] == [0.0, 0.0, 0.25, 0.25]  # half a crossfade in


def test_compile_edit_plan_cuts_where_the_outgoing_clip_lacks_the_source_to_crossfade() -> None:
    sh2 = SOURCES.narration.shots[1]
    plan = compile_edit_plan(_with_clip_length("sh2", sh2.duration_s + 0.1))  # 0.1 s < 0.25 s

    (clip,) = [c for c in plan.tracks.v1 if c.id == "sh2"]
    assert clip.transition_out is None
    assert plan.tracks.v1[2].in_s == 0.0


def test_compile_edit_plan_refuses_a_clip_shorter_than_its_shot() -> None:
    sh1 = SOURCES.narration.shots[0]

    with pytest.raises(StageInputError, match=r"clip 'sh1' is .* too short"):
        compile_edit_plan(_with_clip_length("sh1", sh1.duration_s - 0.5))


def test_compile_edit_plan_lays_each_narration_track_with_its_alignment_file() -> None:
    plan = compile_edit_plan(SOURCES)

    tracks = SOURCES.narration.tracks
    assert [(c.asset, c.at_s, c.alignment) for c in plan.tracks.a1_narration] == [
        (t.audio, t.at_s, t.alignment_file) for t in tracks
    ]
    assert plan.captions.source == SOURCES.narration.alignment_file
    assert (plan.captions.burn_in, plan.captions.sidecar) == (False, "srt")


def test_compile_edit_plan_refuses_a_narration_without_alignment_files() -> None:
    track = SOURCES.narration.tracks[0].model_copy(update={"alignment_file": None})
    tracks = (track, *SOURCES.narration.tracks[1:])
    sources = replace(SOURCES, narration=SOURCES.narration.model_copy(update={"tracks": tracks}))

    with pytest.raises(StageInputError, match="track 'hook' names no alignment file"):
        compile_edit_plan(sources)


def test_compile_edit_plan_trims_the_music_to_the_film_and_ducks_it() -> None:
    plan = compile_edit_plan(SOURCES)

    (bed,) = plan.tracks.a2_music
    assert SOURCES.music.beds[0].duration_s > plan.duration_s  # the bed has a 2 s tail
    assert (bed.at_s, bed.duck_db) == (0.0, -12.0)
    assert bed.duration_s == pytest.approx(plan.duration_s)


def test_compile_edit_plan_marks_the_intro_and_each_chapter_where_its_track_starts() -> None:
    plan = compile_edit_plan(SOURCES)

    starts = {t.id: t.at_s for t in SOURCES.narration.tracks}
    assert [(m.at_s, m.title) for m in plan.chapters] == [
        (0.0, "Intro"),
        (starts["ch1"], "What rings are made of"),
        (starts["ch2"], "Our sky, changed"),
    ]


def test_compile_edit_plan_records_the_master_format_the_look_and_one_master_export() -> None:
    plan = compile_edit_plan(SOURCES)

    # 24 fps, the clip models' own rate: converting 24 fps clips to 30 judders (#133).
    assert (plan.production.fps, plan.production.resolution.width) == (24.0, 1920)
    assert (plan.brand.lut, plan.brand.loudness_lufs) == (SOURCES.lut, -14.0)
    assert [(e.name, e.is_full) for e in plan.exports] == [("master", True)]


def test_compile_edit_plan_accepts_a_clip_within_gate_8s_length_tolerance() -> None:
    sh1 = SOURCES.narration.shots[0]

    plan = compile_edit_plan(_with_clip_length("sh1", sh1.duration_s - 0.0005))

    assert plan.tracks.v1[0].id == "sh1"


def test_compile_edit_plan_refuses_a_shot_the_storyboard_doesnt_have() -> None:
    scenes = SOURCES.storyboard.scenes
    first = scenes[0].model_copy(update={"shots": scenes[0].shots[:1]})  # drops sh2
    board = SOURCES.storyboard.model_copy(update={"scenes": (first, *scenes[1:])})

    with pytest.raises(StageInputError, match="shot 'sh2' isn't in the storyboard"):
        compile_edit_plan(replace(SOURCES, storyboard=board))
