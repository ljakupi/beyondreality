import json
from pathlib import Path
from typing import Any

import pytest

from brstudio.contracts.edit_plan import EditPlan
from brstudio.editors.ffmpeg.plan_graph import plan_graph
from tests.contracts.paths import with_value

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
# The compiler's golden plan, pinned to 30 fps here: the editor works at any rate, and these
# tests' frame numbers were worked out at 30 (the shipped master is 24 fps since #133).
RINGS: dict[str, Any] = with_value(
    json.loads((FIXTURES / "edit_plan" / "rings.edit_plan.json").read_text()),
    "production.fps",
    30.0,
)
SNAPSHOT = FIXTURES / "editors" / "rings.filtergraph.txt"


def _plan(data: dict[str, Any]) -> EditPlan:
    return EditPlan.model_validate_json(json.dumps(data))


def _lines(data: dict[str, Any]) -> list[str]:
    return plan_graph(_plan(data)).graph.render().split(";\n")


def test_plan_graph_matches_the_rings_snapshot(update_snapshots: bool) -> None:
    rendered = plan_graph(_plan(RINGS)).graph.render() + "\n"

    if update_snapshots:
        SNAPSHOT.write_text(rendered)
    assert rendered == SNAPSHOT.read_text(), (
        "the filtergraph changed; if that's intended, rerun with --update-snapshots and review "
        "the diff of tests/fixtures/editors/rings.filtergraph.txt"
    )


def test_plan_graph_opens_every_clip_then_narration_then_music() -> None:
    graph = plan_graph(_plan(RINGS))

    assert graph.inputs == (
        *(clip["asset"]["path"] for clip in RINGS["tracks"]["v1"]),
        *(clip["asset"]["path"] for clip in RINGS["tracks"]["a1_narration"]),
        *(clip["asset"]["path"] for clip in RINGS["tracks"]["a2_music"]),
    )


def test_plan_graph_takes_only_the_picture_from_a_clip() -> None:
    clips = len(RINGS["tracks"]["v1"])  # inputs 0..clips-1; a clip's own sound is never used

    lines = _lines(RINGS)

    assert not [line for line in lines for n in range(clips) if f"[{n}:a]" in line]


def test_plan_graph_lasts_the_plans_whole_frames() -> None:
    graph = plan_graph(_plan(RINGS))

    assert graph.frames == round(_plan(RINGS).duration_s * 30)
    assert graph.duration_s == pytest.approx(_plan(RINGS).duration_s, abs=1 / 60)


def test_plan_graph_centres_a_crossfade_on_the_cut() -> None:
    plan = _plan(RINGS)
    cut = plan.tracks.v1[2].at_s  # sh2 crossfades into sh3 (0.5 s: 7 whole frames each side)

    xfade = next(line for line in _lines(RINGS) if line.startswith("[j1][v2]xfade"))

    offset = float(xfade.split("offset=")[1].split("[")[0])
    assert offset == pytest.approx(round(cut * 30) / 30 - 7 / 30, abs=1e-6)
    assert "duration=0.466667" in xfade


def test_plan_graph_extends_both_clips_of_a_crossfade_into_their_handles() -> None:
    lines = _lines(RINGS)
    plan = _plan(RINGS)
    sh2, sh3 = plan.tracks.v1[1], plan.tracks.v1[2]
    sh2_frames = round(sh3.at_s * 30) - round(sh2.at_s * 30)

    # sh2 is cut into from sh1 (no lead) and crossfades out (7 frames of tail).
    assert (
        f"trim=start_frame={round(sh2.in_s * 30)}:end_frame={round(sh2.in_s * 30) + sh2_frames + 7}"
        in lines[1]
    )
    # sh3 starts 7 frames before its in_s.
    assert f"trim=start_frame={round(sh3.in_s * 30) - 7}:" in lines[2]


def test_plan_graph_joins_a_straight_cut_with_concat() -> None:
    assert "[v0][v1]concat=n=2:v=1:a=0[j1]" in _lines(RINGS)


def test_plan_graph_fades_the_last_clip_out_over_the_whole_final_dip() -> None:
    last = _lines(RINGS)[3]

    assert last.endswith("fade=type=out:start_frame=49:nb_frames=30[v3]")


def test_plan_graph_splits_an_inner_dip_to_black_across_the_cut() -> None:
    data = with_value(
        RINGS, "tracks.v1.0.transition_out", {"type": "dip_to_black", "duration_s": 0.4}
    )

    lines = _lines(data)

    assert "fade=type=out:start_frame=110:nb_frames=6[v0]" in lines[0]
    assert "fade=type=in:start_frame=0:nb_frames=6" in lines[1]


def test_plan_graph_places_narration_by_the_sample() -> None:
    at_s = RINGS["tracks"]["a1_narration"][1]["at_s"]

    line = next(line for line in _lines(RINGS) if line.startswith("[5:a]"))

    assert f"adelay=delays={round(at_s * 48000)}S:all=1[a1]" in line


def test_plan_graph_plays_music_at_its_duck_level() -> None:
    line = next(line for line in _lines(RINGS) if line.startswith("[7:a]"))

    assert "volume=-12dB" in line


def test_plan_graph_plays_music_at_unity_without_a_duck_level() -> None:
    data = with_value(RINGS, "tracks.a2_music.0.duck_db", None)

    line = next(line for line in _lines(data) if line.startswith("[7:a]"))

    assert "volume" not in line


def test_plan_graph_mixes_at_unity_and_cuts_the_sound_to_the_film() -> None:
    mix = _lines(RINGS)[-1]

    assert mix.startswith("[a0][a1][a2][a3]amix=inputs=4:duration=longest")
    assert "normalize=0" in mix
    assert mix.endswith("apad=whole_len=624000,atrim=end_sample=624000,asetpts=PTS-STARTPTS[aout]")


def test_plan_graph_makes_silence_for_a_plan_without_sound() -> None:
    data = with_value(with_value(RINGS, "tracks.a1_narration", []), "tracks.a2_music", [])

    lines = _lines(data)

    assert "anullsrc=r=48000:cl=stereo[silence]" in lines
    assert lines[-1].startswith("[silence]amix=inputs=1")


def test_plan_graph_keeps_a_crossfade_within_the_handles_the_plan_promises() -> None:
    # A 0.5 s crossfade on a cut at 2 s promises 0.25 s (7.5 frames) of source on each side.
    first, second = RINGS["tracks"]["v1"][0], RINGS["tracks"]["v1"][1]
    crossfade = {"type": "crossfade", "duration_s": 0.5}
    v1 = [
        {**first, "in_s": 0.0, "out_s": 2.0, "at_s": 0.0, "transition_out": crossfade},
        {**second, "in_s": 0.25, "out_s": 1.25, "at_s": 2.0, "transition_out": None},
    ]
    data = with_value(RINGS, "tracks", {**RINGS["tracks"], "v1": v1, "a1_narration": []})
    data = with_value(
        with_value(data, "tracks.a2_music", []), "chapters", [{"at_s": 0, "title": "I"}]
    )

    lines = _lines(data)

    assert "trim=start_frame=0:end_frame=67," in lines[0]  # 60 frames and 7 of handle, not 8
    assert "trim=start_frame=1:end_frame=38," in lines[1]  # in_s at frame 8, less 7 of lead
    assert "xfade=transition=fade:duration=0.466667:offset=1.766667" in lines[2]
