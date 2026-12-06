"""Storyboard stage v0 (stage 6): the script as shots, gated on coverage, clip limits and length."""

import json
import re
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from brstudio.contracts.samples import load_sample
from brstudio.contracts.script import Script
from brstudio.contracts.storyboard import Storyboard
from brstudio.errors import StageInputError, StageOutputError
from brstudio.providers.cache import ResponseCache
from brstudio.providers.fakes import FakeProviders, fake_providers
from brstudio.stages import storyboard
from brstudio.stages.base import StageContext, Upstream
from brstudio.stages.shot_prompts import keyframe_prompt
from brstudio.stages.storyboard import ClipLimits, find_problems, splice
from tests.stages.conftest import FLAT, FLAT_LOOK, MakeContext

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "prompts" / "storyboard"
LIMITS = ClipLimits(min_s=3.0, max_s=15.0)
TOLERANCE = 0.15


def _board(**changes: Any) -> Storyboard:
    """The sample storyboard with `changes` applied: {"scenes.1.shots.0.duration_s": 16.0}."""
    data = load_sample(Storyboard).model_dump(mode="json")
    for path, value in changes.items():
        *parents, last = path.split(".")
        node: Any = data
        for part in parents:
            node = node[int(part)] if part.isdigit() else node[part]
        if value is _DROP:
            del node[int(last)]
        else:
            node[int(last) if last.isdigit() else last] = value
    return Storyboard.model_validate_json(json.dumps(data))


_DROP = object()


def _ctx(make_context: MakeContext, **kwargs: Any) -> StageContext:
    upstream = Upstream().adding(load_sample(Script))
    return make_context("storyboard", upstream=upstream, **kwargs)


def _in_look_style(ctx: StageContext, board: Storyboard) -> Storyboard:
    """`board` with the production's look's style, which the stage always sets."""
    return board.model_copy(update={"style": ctx.look.style})


def _messages(board: Storyboard) -> list[str]:
    return [p.message for p in find_problems(board, load_sample(Script), LIMITS, TOLERANCE)]


# --- the deterministic checks ----------------------------------------------------------


def test_find_problems_passes_the_packaged_samples() -> None:
    assert _messages(load_sample(Storyboard)) == []


def test_find_problems_asks_for_the_films_visual_notes_when_there_are_none() -> None:
    [problem] = find_problems(_board(visual_notes=[]), load_sample(Script), LIMITS, TOLERANCE)

    assert problem.scene_id is None  # the notes come first, so the whole board is redone
    assert "visual notes" in problem.message


def test_find_problems_names_an_uncovered_line_and_where_it_goes() -> None:
    # Drop scene sc3 (ch2-l1's only shot) and lengthen sh3 so the total still fits.
    board = _board(**{"scenes.2": _DROP, "scenes.1.shots.0.duration_s": 7.0})

    [problem] = find_problems(board, load_sample(Script), LIMITS, TOLERANCE)

    assert problem.scene_id == "sc2"
    assert problem.message == (
        'Line ch2-l1 ("Nights would never be dark.") has no shot: add one after the shots '
        "for ch1-l2."
    )


def test_find_problems_names_an_over_long_shot_and_how_to_fix_it() -> None:
    board = _board(**{"scenes.1.shots.0.duration_s": 16.0})

    problems = find_problems(board, load_sample(Script), LIMITS, TOLERANCE)

    assert problems[0].scene_id == "sc2"
    assert problems[0].message == (
        "Shot sh3 runs 16 s, longer than the 15 s the video model can make: split it into "
        "shots of 15 s or less."
    )


def test_find_problems_names_a_too_short_shot() -> None:
    board = _board(**{"scenes.0.shots.0.duration_s": 2.0})

    [problem] = find_problems(board, load_sample(Script), LIMITS, TOLERANCE)

    assert (problem.scene_id, problem.message) == (
        "sc1",
        "Shot sh1 runs 2 s, shorter than the 3 s the video model can make: lengthen it or "
        "merge it with the next shot.",
    )


def test_find_problems_names_a_total_off_the_narration_length() -> None:
    board = _board(
        **{f"scenes.{s}.shots.{i}.duration_s": 6.0 for s, i in ((0, 0), (0, 1), (1, 0), (2, 0))}
    )

    [problem] = find_problems(board, load_sample(Script), LIMITS, TOLERANCE)

    assert problem.scene_id is None
    assert problem.message == (
        "The shots add up to 24.0 s, but the narration runs about 13.0 s: "
        "keep the total within 15% (11.05-14.95 s)."
    )


def test_find_problems_names_a_line_the_script_doesnt_have() -> None:
    board = _board(**{"scenes.2.shots.0.line_ids": ["ch2-l1", "ch9-l9"]})

    [problem] = find_problems(board, load_sample(Script), LIMITS, TOLERANCE)

    assert (problem.scene_id, problem.message) == (
        "sc3",
        "Shot sh4 shows line ch9-l9, which isn't in the script: use only the script's line ids.",
    )


def test_find_problems_names_a_shot_subject_no_visual_note_has() -> None:
    board = _board(**{"scenes.2.shots.0.subjects": ["The ring", "the rings"]})

    [problem] = find_problems(board, load_sample(Script), LIMITS, TOLERANCE)

    assert (problem.scene_id, problem.message) == (
        "sc3",
        "Shot sh4 lists the subject 'the rings', which no visual note has: list only the "
        "visual notes' subjects, each written exactly as its note writes it ('The ring'), or "
        "leave it out.",
    )


def test_find_problems_names_lines_out_of_script_order() -> None:
    board = _board(
        **{"scenes.1.shots.0.line_ids": ["ch2-l1"], "scenes.2.shots.0.line_ids": ["ch1-l2"]}
    )

    problems = find_problems(board, load_sample(Script), LIMITS, TOLERANCE)

    # Fixing an order problem can move lines between scenes, so it's one for the whole board.
    assert [(p.scene_id, p.message) for p in problems] == [
        (None, "Shot sh3 shows line ch2-l1 before ch1-l2: follow the script's order.")
    ]


def test_find_problems_skips_a_limit_the_model_doesnt_set() -> None:
    board = _board(**{"scenes.1.shots.0.duration_s": 7.0, "scenes.0.shots.0.duration_s": 0.5})

    problems = find_problems(board, load_sample(Script), ClipLimits(None, None), 1.0)

    assert problems == ()


@pytest.mark.parametrize(
    ("brand", "limits", "expected"),
    [
        pytest.param((3.0, 8.0), ClipLimits(3.0, 15.0), (3.0, 8.0), id="brand-inside-clip"),
        pytest.param((2.0, 20.0), ClipLimits(3.0, 15.0), (3.0, 15.0), id="clip-narrows-it"),
        pytest.param((1.0, 2.0), ClipLimits(3.0, 15.0), (3.0, 15.0), id="no-overlap-uses-clip"),
        pytest.param((3.0, 8.0), ClipLimits(None, None), (3.0, 8.0), id="no-clip-limits"),
        pytest.param((20.0, 30.0), ClipLimits(None, 15.0), (15.0, 15.0), id="only-max-no-overlap"),
        pytest.param((3.0, 8.0), ClipLimits(25.0, None), (25.0, 25.0), id="only-min-no-overlap"),
    ],
)
def test_shot_range_keeps_the_brand_lengths_inside_the_clip_limits(
    brand: tuple[float, float], limits: ClipLimits, expected: tuple[float, float]
) -> None:
    assert storyboard.shot_range(*brand, limits) == expected


# --- the gate ------------------------------------------------------------------------


async def test_storyboard_gate_passes_the_packaged_samples(make_context: MakeContext) -> None:
    result = await storyboard.gate(_ctx(make_context), load_sample(Storyboard))

    assert (result.passed, result.feedback) == (True, ())
    assert dict(result.scores) == {
        "schema_valid": 1.0,
        "line_coverage": 1.0,
        "shots_within_clip_limits": 1.0,
        "duration_ratio": 1.0,
    }


async def test_storyboard_gate_fails_an_uncovered_line_with_its_feedback(
    make_context: MakeContext,
) -> None:
    board = _board(**{"scenes.2": _DROP, "scenes.1.shots.0.duration_s": 7.0})

    result = await storyboard.gate(_ctx(make_context), board)

    assert (result.passed, result.escalate) == (False, False)
    assert result.scores["line_coverage"] == 0.75
    assert result.feedback == (
        'Line ch2-l1 ("Nights would never be dark.") has no shot: add one after the shots '
        "for ch1-l2.",
    )


async def test_storyboard_gate_fails_an_over_long_shot_with_its_feedback(
    make_context: MakeContext,
) -> None:
    board = _board(**{"scenes.1.shots.0.duration_s": 31.0})

    result = await storyboard.gate(_ctx(make_context), board)

    assert not result.passed
    assert result.scores["shots_within_clip_limits"] == 0.75
    assert result.feedback[0].startswith("Shot sh3 runs 31 s, longer than the 30 s")


@pytest.mark.parametrize(
    ("look", "model_key"),
    [(None, "higgsfield_video"), (FLAT, "higgsfield_video_seedance")],
)
async def test_clip_limits_reads_the_looks_video_models_limits(
    make_context: MakeContext, look: str | None, model_key: str
) -> None:
    ctx = _ctx(make_context, look=look)
    limits = ctx.registry.get(model_key).limits

    assert storyboard.clip_limits(ctx) == ClipLimits(limits.min_clip_s, limits.max_clip_s)


async def test_storyboard_gate_needs_the_script(make_context: MakeContext) -> None:
    with pytest.raises(StageInputError, match="no script"):
        await storyboard.gate(make_context("storyboard"), load_sample(Storyboard))


# --- run -----------------------------------------------------------------------------


@pytest.mark.parametrize("look", [None, FLAT])
async def test_storyboard_run_returns_what_the_model_wrote_in_the_looks_style(
    make_context: MakeContext, look: str | None
) -> None:
    ctx = _ctx(make_context, look=look)

    result = await storyboard.run(ctx, storyboard.inputs(ctx, ctx.upstream))

    assert result == load_sample(Storyboard).model_copy(update={"style": ctx.look.style})


async def test_storyboard_run_gives_every_keyframe_prompt_the_looks_lead_in_and_style(
    make_context: MakeContext,
) -> None:
    ctx = _ctx(make_context, look=FLAT)

    board = await storyboard.run(ctx, storyboard.inputs(ctx, ctx.upstream))

    prompts = [
        keyframe_prompt(shot, lead_in=ctx.look.lead_in, style=board.style) for shot in board.shots
    ]
    assert all(p.startswith(FLAT_LOOK.lead_in) and FLAT_LOOK.style in p for p in prompts)


@pytest.mark.parametrize(
    "changes",
    [
        pytest.param({"scenes.2.shots.0.duration_s": 2.0}, id="scene-splice"),
        pytest.param(
            {f"scenes.{s}.shots.{i}.duration_s": 6.0 for s, i in ((0, 0), (0, 1), (1, 0), (2, 0))},
            id="whole-board-length",
        ),
        pytest.param(
            {"scenes.1.shots.0.line_ids": ["ch2-l1"], "scenes.2.shots.0.line_ids": ["ch1-l2"]},
            id="whole-board-order",
        ),
    ],
)
async def test_storyboard_retry_ends_with_the_brand_style(
    make_context: MakeContext, changes: dict[str, Any]
) -> None:
    previous = _board(**changes)
    ctx = _ctx(make_context, attempt=2, feedback=("a problem",), previous=previous)

    result = await storyboard.run(ctx, storyboard.inputs(ctx, ctx.upstream))

    assert result.style == ctx.look.style


async def test_storyboard_retry_keeps_the_brand_style_when_the_splice_falls_back(
    make_context: MakeContext, tmp_path: Path
) -> None:
    broken = _board(**{"scenes.2.shots.0.line_ids": ["h1"], "scenes.1": _DROP, "scenes.0": _DROP})
    fakes = fake_providers(ResponseCache(tmp_path / "broken"), samples={Storyboard: broken})
    previous = _board(**{"scenes.2.shots.0.duration_s": 2.0})
    ctx = _ctx(make_context, attempt=2, feedback=("too short",), previous=previous)
    ctx = replace(ctx, providers=fakes.providers())

    result = await storyboard.run(ctx, storyboard.inputs(ctx, ctx.upstream))

    assert (len(fakes.text.requests), result.style) == (2, ctx.look.style)


async def test_storyboard_run_asks_for_every_script_line(
    make_context: MakeContext, fakes: FakeProviders
) -> None:
    ctx = _ctx(make_context)

    await storyboard.run(ctx, storyboard.inputs(ctx, ctx.upstream))

    [request] = fakes.text.requests
    prompt = request.messages[-1].content
    assert (request.model_key, request.production_id) == (storyboard.MODEL_KEY, 7)
    assert '<line id="ch2-l1" estimated_s="2.5">Nights would never be dark.</line>' in prompt


async def test_storyboard_run_makes_the_same_request_for_the_same_inputs(
    make_context: MakeContext, fakes: FakeProviders
) -> None:
    ctx = _ctx(make_context)

    for _ in range(2):
        await storyboard.run(ctx, storyboard.inputs(ctx, ctx.upstream))

    first, second = fakes.text.requests
    assert first == second


async def test_storyboard_retry_regenerates_only_the_failing_scene(
    make_context: MakeContext, fakes: FakeProviders
) -> None:
    previous = _board(**{"scenes.2.shots.0.duration_s": 2.0, "scenes.0.description": "Kept."})
    ctx = _ctx(make_context, attempt=2, feedback=("Shot sh4 runs 2 s ...",), previous=previous)

    result = await storyboard.run(ctx, storyboard.inputs(ctx, ctx.upstream))

    prompt = fakes.text.requests[0].messages[-1].content
    assert "Regenerate only these scenes: sc3" in prompt
    assert result.scenes[0].description == "Kept."
    assert result.scenes[2] == load_sample(Storyboard).scenes[2]


async def test_storyboard_retry_regenerates_everything_for_a_problem_of_the_whole(
    make_context: MakeContext, fakes: FakeProviders
) -> None:
    previous = _board(
        **{f"scenes.{s}.shots.{i}.duration_s": 6.0 for s, i in ((0, 0), (0, 1), (1, 0), (2, 0))}
    )
    note = "The shots add up to 24.0 s ..."
    ctx = _ctx(make_context, attempt=2, feedback=(note,), previous=previous)

    result = await storyboard.run(ctx, storyboard.inputs(ctx, ctx.upstream))

    prompt = fakes.text.requests[0].messages[-1].content
    assert "Regenerate only" not in prompt
    assert f"- {note}" in prompt
    assert result == _in_look_style(ctx, load_sample(Storyboard))


async def test_storyboard_retry_regenerates_everything_for_lines_out_of_order(
    make_context: MakeContext, fakes: FakeProviders
) -> None:
    previous = _board(
        **{"scenes.1.shots.0.line_ids": ["ch2-l1"], "scenes.2.shots.0.line_ids": ["ch1-l2"]}
    )
    ctx = _ctx(make_context, attempt=2, feedback=("out of order",), previous=previous)

    result = await storyboard.run(ctx, storyboard.inputs(ctx, ctx.upstream))

    assert "Regenerate only" not in fakes.text.requests[0].messages[-1].content
    assert result == _in_look_style(ctx, load_sample(Storyboard))


async def test_storyboard_retry_falls_back_to_a_whole_storyboard_when_the_splice_breaks_it(
    make_context: MakeContext, tmp_path: Path
) -> None:
    # The model's new sc3 shows h1 again, after the narration moved on: it can't be spliced in.
    broken = _board(**{"scenes.2.shots.0.line_ids": ["h1"], "scenes.1": _DROP, "scenes.0": _DROP})
    fakes = fake_providers(ResponseCache(tmp_path / "broken"), samples={Storyboard: broken})
    previous = _board(**{"scenes.2.shots.0.duration_s": 2.0})
    ctx = _ctx(make_context, attempt=2, feedback=("too short",), previous=previous)
    ctx = replace(ctx, providers=fakes.providers())

    result = await storyboard.run(ctx, storyboard.inputs(ctx, ctx.upstream))

    scenes_request, whole_request = fakes.text.requests
    assert "Regenerate only these scenes: sc3" in scenes_request.messages[-1].content
    assert "Regenerate only" not in whole_request.messages[-1].content
    assert result == _in_look_style(ctx, broken)


# --- splice --------------------------------------------------------------------------


def test_splice_replaces_scenes_by_id_and_keeps_the_rest() -> None:
    previous = _board(**{"scenes.0.description": "Old hook.", "scenes.2.description": "Old."})
    replacement = _board(**{"scenes.1": _DROP, "scenes.0": _DROP})

    result = splice(previous, replacement, ("sc3",))

    assert [s.description for s in result.scenes] == [
        "Old hook.",
        "What the rings are made of.",
        "Our night sky with a ring across it.",
    ]


def test_splice_keeps_the_boards_visual_notes() -> None:
    # The retry rewrites scenes; the film's notes, which every shot follows, stay as they were.
    previous = _board()
    replacement = _board(**{"visual_notes.0.subject": "Something else", "scenes.0": _DROP})

    result = splice(previous, replacement, ("sc2",))

    assert result.visual_notes == previous.visual_notes


def test_splice_renumbers_a_new_shot_id_another_scene_already_has() -> None:
    previous = _board(**{"scenes.2.shots.0.duration_s": 2.0})
    replacement = _board(**{"scenes.2.shots.0.id": "sh1", "scenes.1": _DROP, "scenes.0": _DROP})

    result = splice(previous, replacement, ("sc3",))

    assert [shot.id for shot in result.shots] == ["sh1", "sh2", "sh3", "sh5"]


def test_splice_raises_when_the_new_scenes_break_the_narration_order() -> None:
    replacement = _board(
        **{"scenes.2.shots.0.line_ids": ["h1"], "scenes.1": _DROP, "scenes.0": _DROP}
    )

    with pytest.raises(StageOutputError, match="returns to line 'h1'"):
        splice(load_sample(Storyboard), replacement, ("sc3",))


def test_splice_keeps_a_scene_the_model_didnt_send_back() -> None:
    previous = _board(**{"scenes.2.description": "Old."})

    result = splice(previous, _board(**{"scenes.2": _DROP}), ("sc3",))

    assert result.scenes[2].description == "Old."


# --- prompts -------------------------------------------------------------------------


def _storyboard_prompt(make_context: MakeContext, look: str | None = None) -> str:
    ctx = _ctx(make_context, look=look)
    return storyboard.render_prompt(ctx, storyboard.inputs(ctx, ctx.upstream))


def _scenes_prompt(make_context: MakeContext, look: str | None = None) -> str:
    previous = _board(**{"scenes.2.shots.0.duration_s": 2.0})
    feedback = ("Shot sh4 runs 2 s, shorter than the 3 s the video model can make.",)
    ctx = _ctx(make_context, attempt=2, feedback=feedback, previous=previous, look=look)
    return storyboard.render_scenes_prompt(
        ctx, storyboard.inputs(ctx, ctx.upstream), previous, ("sc3",)
    )


def _flat(text: str) -> str:
    """`text` with its whitespace runs joined, as the rules read across line breaks."""
    return " ".join(text.split())


def _shot_rules(prompt: str) -> str:
    """The shot-writing rules and examples, which both storyboard prompts carry."""
    return prompt[prompt.index("## Writing the keyframe") : prompt.index("</examples>")]


def _example_fields(prompt: str, field: str) -> list[str]:
    """Each example's text for `field`, such as every example's prompt."""
    examples = prompt[prompt.index("<examples>") : prompt.index("</examples>")]
    pattern = rf"^{field}: (.*?)(?=^\w+: )"
    return [m.group(1) for m in re.finditer(pattern, examples, re.MULTILINE | re.DOTALL)]


def _note_fields(prompt: str, field: str) -> list[str]:
    """Each worked visual note's text for `field`, such as every note's appearance."""
    notes = prompt[prompt.index("<note_examples>") : prompt.index("</note_examples>")]
    pattern = rf"^{field}: (.*?)(?=^\w+: |^</note>)"
    return [m.group(1) for m in re.finditer(pattern, notes, re.MULTILINE | re.DOTALL)]


LOOKS = [pytest.param(None, id="restrained"), pytest.param(FLAT, id="animated")]


@pytest.mark.parametrize(
    ("look", "fixture"),
    [
        pytest.param(None, "storyboard.v13.rings.txt", id="restrained"),
        pytest.param(FLAT, "storyboard.v13.animated.rings.txt", id="animated"),
    ],
)
def test_storyboard_prompt_v13_renders_as_its_fixture(
    make_context: MakeContext, look: str | None, fixture: str
) -> None:
    text = _storyboard_prompt(make_context, look)

    assert text == (FIXTURES / fixture).read_text(encoding="utf-8")


def test_storyboard_scenes_prompt_v12_renders_as_its_fixture(make_context: MakeContext) -> None:
    text = _scenes_prompt(make_context)

    assert text == (FIXTURES / "scenes.v12.rings.txt").read_text(encoding="utf-8")


@pytest.mark.parametrize("look", LOOKS)
def test_storyboard_scenes_prompt_v12_carries_the_same_shot_rules(
    make_context: MakeContext, look: str | None
) -> None:
    whole, scenes = _storyboard_prompt(make_context, look), _scenes_prompt(make_context, look)

    assert _shot_rules(scenes) == _shot_rules(whole)


# Rules every look gets: the lead-in written in code, the word limit without it, varied scale
# cues, and the shared rules from v3 (#123, #136).
EVERY_LOOK = [
    pytest.param("Never repeat or paraphrase the lead-in", id="lead-in-not-repeated"),
    pytest.param("50 to 90 words", id="word-limit"),
    pytest.param("leave all three out of `prompt`, and out of its word count", id="prompt-alone"),
    pytest.param(
        "Never use the same kind of scale cue in two consecutive shots.", id="scale-cues-vary"
    ),
    pytest.param("A person appears only where it serves the shot", id="person-when-it-serves"),
    pytest.param(
        "a boat, a house, a road, a tree line, a bridge, a train or a town's lights",
        id="scale-cue-kinds",
    ),
    pytest.param("a scale contrast (something familiar, small against the subject)", id="hero"),
    pytest.param("Build every shot, `still` shots included, around one hero idea", id="hero-idea"),
    pytest.param("Name the light source and where it comes from", id="motivated-light"),
    pytest.param("Describe what the eye sees, never the physics behind it", id="seen"),
    pytest.param('"ruler-straight" produced a ruler', id="literal-not-figurative"),
    pytest.param("Shadows always fall away from the light source.", id="shadow-direction"),
    pytest.param("name it in the shot's `negative_prompt`", id="exclusions-in-negative"),
    pytest.param('Write "its middle fades into darkness"', id="seen-wording"),
    pytest.param("describe it with the same words every time", id="one-design"),
    pytest.param("one slow, gentle move", id="gentle-camera"),
]
# Physics and geometry for every element, in every look: the user's standing rule (#141). v6
# keeps the method and drops the one film's worked example (#152); a subject's specifics come
# from the film's visual notes.
PHYSICS = [
    pytest.param("Physics and geometry matter for every element in the frame.", id="rule"),
    pytest.param("The style may be painted or flat; the physics may not be wrong.", id="any-style"),
    pytest.param(
        "work out how each impossible or unfamiliar subject would really look from that exact "
        "camera position and time of day",
        id="work-out-the-view",
    ),
    pytest.param("things recede toward a vanishing point; nearer is larger", id="perspective"),
    pytest.param("distant land turns paler and bluer by day", id="haze"),
    pytest.param(
        "Each shot has one light source, or one main one, and every shadow, highlight and rim "
        "light agrees with it.",
        id="one-light",
    ),
    pytest.param("the subject's size follows from its real distance", id="scale"),
    pytest.param(
        "The horizon is level, and a reflection sits straight below what it reflects.",
        id="level-and-reflections",
    ),
    pytest.param(
        "An image model draws the shape a word suggests, not the shape nature makes",
        id="shape-a-word-suggests",
    ),
    pytest.param(
        "A shot that shows a subject with a visual note names it in `subjects`, describes it in "
        "the note's words, and puts the note's pitfalls in its `negative_prompt`.",
        id="follow-the-note",
    ),
    pytest.param(
        "its note's pitfalls, and any this vantage invites. For a crowd: \"identical faces, extra "
        'fingers, people merging into one another"',
        id="usual-mistakes-named",
    ),
    pytest.param(
        'name "the camera", never a vehicle, unless the narration names one', id="camera-viewpoint"
    ),
    pytest.param("falling things fall, orbits are steady and keep their direction", id="motion"),
    pytest.param("The narrated phenomenon stays visible.", id="phenomenon-visible"),
    pytest.param(
        "make it part of the hero subject so it comes first in the prompt", id="phenomenon-first"
    ),
    pytest.param(
        "Anchor what a thing is made of, never its shape when the shape differs, or the image "
        "model draws the familiar thing's whole shape",
        id="anchor-material-not-shape",
    ),
    pytest.param(
        "a thin crack runs up the dam wall from its base, dark against the sunlit concrete",
        id="phenomenon-seen",
    ),
]
# The film's visual notes, written before any shot (#152): the method, in the whole prompt only.
VISUAL_NOTES = [
    pytest.param(
        "one note for each subject that recurs across shots or that no one has photographed",
        id="which-subjects",
    ),
    pytest.param(
        "Write at least one: the film's main subject always gets a note", id="at-least-one"
    ),
    pytest.param(
        "Words alone call up the shape a word suggests, not the one nature makes, so each note "
        "works the real shape out from physics, geometry and scale",
        id="why",
    ),
    pytest.param(
        "Spell out the geometry: how big it looks, which way it leans, where it is widest",
        id="concrete-geometry",
    ),
    pytest.param(
        "For anything never photographed, anchor it in a real material and look.", id="material"
    ),
    pytest.param(
        "For a particular species or kind that has look-alikes, name the features that tell it "
        "apart from its look-alikes, or the image model draws the commonest one.",
        id="species",
    ),
    pytest.param("or that it stays perfectly still and rigid", id="motion"),
    pytest.param("the wrong shapes image models tend to draw for it", id="pitfalls"),
    pytest.param(
        "Then every shot that shows a subject follows its note: the same descriptive words, and "
        "its pitfalls in that shot's `negative_prompt`.",
        id="shots-follow-notes",
    ),
]
# The film's impossible trait stays visible (#159): #0014's note toned photosynthetic skin down to
# a "barely discernible" undertone to dodge body paint, and the premise never showed on screen.
# Each shot lists the visual notes' subjects it shows, and carries their full traits (#158): code
# sends a recurring subject's reference image with every shot that lists it.
SUBJECTS = [
    pytest.param("list the visual notes' subjects it shows in `subjects`", id="list"),
    pytest.param("exactly as the note's `subject` is written", id="exact-names"),
    pytest.param(
        "carries the note's defining traits for every part of the subject in frame", id="full"
    ),
]
VISIBLE_TRAIT = [
    pytest.param("shows it clearly, at the strength physics gives it", id="clearly"),
    pytest.param(
        "A colour a surface reflects, unlike a glow, grows stronger in bright light.",
        id="reflected-colour",
    ),
    pytest.param("Never soften the trait until the viewer can't see it", id="never-soften"),
    pytest.param(
        "rule out the cartoon version of the trait, never the trait itself", id="pitfalls"
    ),
]
# Words that tone a trait down until it disappears.
SOFTENING = ("subtle", "faint", "slight", "barely", "hint of", "hardly", "almost invisible")
# The restrained look's motion and medium rules: #123's realism, which keeps photoreal clips
# from glitching.
RESTRAINED_ONLY = [
    "This look is restrained.",
    "mountains, rocks, buildings, bridges, bones, machines at rest and planets",
    "no astronomical object visibly moves",
    "clouds, water, plants and people move",
    "the foreground trees sway in the same wind",
    "Stillness is a direction too.",
    "This look is photographic",
    'Leave out "render", "CGI", "digital art", "4K" and "8K"',
    "IMAX 65 mm footage shot from orbit",
    "The spacecraft is only the vantage: leave it out of the frame unless the narration names one.",
]
# The animated look's: action and performance, travel, secondary motion, characters (#139).
ANIMATED_ONLY = [
    "This look is animated.",
    "Direct it like an animator",
    "**Action and performance.**",
    "Things travel through the frame.",
    "Secondary motion.",
    "Characters, animals and vehicles appear when the topic calls for them",
    "Solid things keep their shape.",
    "A new thing enters only from the edge of the frame",
    "This look isn't photographic",
    "Never name an artist, a studio or a show.",
]


@pytest.mark.parametrize("look", LOOKS)
@pytest.mark.parametrize("rule", EVERY_LOOK)
def test_storyboard_prompt_v13_teaches_every_look_the_shot_rule(
    make_context: MakeContext, look: str | None, rule: str
) -> None:
    assert rule in _flat(_storyboard_prompt(make_context, look))


@pytest.mark.parametrize("look", LOOKS)
@pytest.mark.parametrize("rule", PHYSICS)
def test_storyboard_prompt_v13_teaches_every_look_physics_and_geometry(
    make_context: MakeContext, look: str | None, rule: str
) -> None:
    assert rule in _flat(_storyboard_prompt(make_context, look))


@pytest.mark.parametrize("look", LOOKS)
def test_storyboard_scenes_prompt_v12_carries_the_physics_rules(
    make_context: MakeContext, look: str | None
) -> None:
    text = _flat(_scenes_prompt(make_context, look))

    rules = [str(rule.values[0]) for rule in PHYSICS]

    assert [rule for rule in rules if rule not in text] == []


@pytest.mark.parametrize("look", LOOKS)
@pytest.mark.parametrize("rule", VISUAL_NOTES)
def test_storyboard_prompt_v13_teaches_the_visual_notes_method(
    make_context: MakeContext, look: str | None, rule: str
) -> None:
    assert rule in _flat(_storyboard_prompt(make_context, look))


@pytest.mark.parametrize("look", LOOKS)
@pytest.mark.parametrize("rule", VISIBLE_TRAIT)
def test_storyboard_prompt_v13_keeps_the_impossible_trait_visible(
    make_context: MakeContext, look: str | None, rule: str
) -> None:
    assert rule in _flat(_storyboard_prompt(make_context, look))


@pytest.mark.parametrize("look", LOOKS)
@pytest.mark.parametrize("rule", SUBJECTS)
@pytest.mark.parametrize(
    "render",
    [pytest.param(_storyboard_prompt, id="whole"), pytest.param(_scenes_prompt, id="scenes")],
)
def test_storyboard_prompts_v13_ask_each_shot_for_its_subjects(
    make_context: MakeContext,
    render: Callable[[MakeContext, str | None], str],
    look: str | None,
    rule: str,
) -> None:
    assert rule in _flat(render(make_context, look))


# A painted look's shots describe forms and light, not microscopic texture, which the image model
# renders as a photograph whatever the style says (#157).
PAINTED_FORMS = "not microscopic surface texture"
RENDERS = [
    pytest.param(_storyboard_prompt, id="whole"),
    pytest.param(_scenes_prompt, id="scenes"),
]


@pytest.mark.parametrize("render", RENDERS)
def test_storyboard_prompts_v13_ask_a_painted_look_for_forms_not_surface_texture(
    make_context: MakeContext, render: Callable[[MakeContext, str | None], str]
) -> None:
    assert PAINTED_FORMS in _flat(render(make_context, FLAT))


@pytest.mark.parametrize("render", RENDERS)
def test_storyboard_prompts_v13_leave_the_surface_texture_rule_out_of_a_photographic_look(
    make_context: MakeContext, render: Callable[[MakeContext, str | None], str]
) -> None:
    assert PAINTED_FORMS not in _flat(render(make_context, None))


# Bodies, species and lighting as they really are (#166): in #0018 a shot gave a figure three
# arms, a note's leaf came out as a look-alike species, and a backlit trait vanished.
ACCURACY = [
    pytest.param("which hand does what", id="which-hand"),
    pytest.param("An arm can tend the same person's other arm, never itself", id="own-arm"),
    pytest.param("Every shot showing it repeats those features", id="species"),
    pytest.param(
        "When no note covers it, each shot that shows it names them", id="species-unnoted"
    ),
    pytest.param("is never lit only from behind", id="silhouette"),
    pytest.param("a rim light alone shows only its outline", id="rim-light"),
]


@pytest.mark.parametrize("look", LOOKS)
@pytest.mark.parametrize("rule", ACCURACY)
@pytest.mark.parametrize("render", RENDERS)
def test_storyboard_prompts_v13_keep_bodies_species_and_traits_true(
    make_context: MakeContext,
    render: Callable[[MakeContext, str | None], str],
    look: str | None,
    rule: str,
) -> None:
    assert rule in _flat(render(make_context, look))


# Close shots of a body part (#170): in #0023 a hand-sized cuff became a loose sheet two hands
# wrung, and a forearm meant to lie on a sill floated above it from a sleeve with no body.
CLOSE_SHOTS = [
    pytest.param("one simple action", id="action"),
    pytest.param("its size next to the fingers or palm", id="size"),
    pytest.param("puts its weight on its support", id="contact"),
    pytest.param("runs out of the frame toward its body", id="attached"),
    pytest.param("keep its `motion` to the same simple action", id="motion"),
]


@pytest.mark.parametrize("look", LOOKS)
@pytest.mark.parametrize("rule", CLOSE_SHOTS)
@pytest.mark.parametrize("render", RENDERS)
def test_storyboard_prompts_v13_keep_close_shots_of_a_body_part_drawable(
    make_context: MakeContext,
    render: Callable[[MakeContext, str | None], str],
    look: str | None,
    rule: str,
) -> None:
    assert rule in _flat(render(make_context, look))


# Only a living subject whose identity drifts gets a reference still (#172): a reference fixes its
# subject's pose and framing, so in #0024 a leaf asked for edge-on copied its reference's view.
REFERENCE_SENT = "only for a note whose `reference` is true"
REFERENCE_RULES = [
    pytest.param("Set `reference` to true only for a person or animal", id="who"),
    pytest.param("a reference still would fix its pose and framing", id="why"),
    pytest.param("reference: false", id="examples"),
]


@pytest.mark.parametrize("look", LOOKS)
@pytest.mark.parametrize("render", RENDERS)
def test_storyboard_prompts_v13_send_a_reference_only_where_a_note_asks(
    make_context: MakeContext, render: Callable[[MakeContext, str | None], str], look: str | None
) -> None:
    assert REFERENCE_SENT in _flat(render(make_context, look))


@pytest.mark.parametrize("look", LOOKS)
@pytest.mark.parametrize("rule", REFERENCE_RULES)
def test_storyboard_prompt_v13_says_which_notes_need_a_reference(
    make_context: MakeContext, look: str | None, rule: str
) -> None:
    assert rule in _flat(_storyboard_prompt(make_context, look))


# Plain shot prompts (#173): in #0024 the clause "the bench edge leads past her brown shoes toward
# a shaded doorway" left a lone shoe by the doorway, while a plain retake of the same shot came
# out right. Objects go where they touch the subject; framing replaces the leading line.
PLAIN = [
    pytest.param("in a few short sentences", id="short"),
    pytest.param("the subject and what it does, then where it is, then the light", id="order"),
    pytest.param("one thing per sentence", id="one-thing"),
    pytest.param("never a list of anatomy", id="no-anatomy"),
    pytest.param("one colour per surface", id="one-colour"),
    pytest.param("by what it touches, or by where it is next to the subject", id="contact"),
    pytest.param("both feet flat on the paving below her knees", id="contact-example"),
    pytest.param("never along a line", id="no-chain"),
    pytest.param("the subject sits on the right third", id="framing"),
    pytest.param("leave light and shade to each shot's light sentence", id="note-one-colour"),
    pytest.param("always in full, in the note's words; trim the rest", id="note-trimmed"),
]
# Gone from v13: the leading line that strung objects along a path, and the subject's fixed place
# in the frame, which pulled every shot of a recurring object back to one layout (#172's review).
NOT_PLAIN = [
    pytest.param("leading line", id="leading-line"),
    pytest.param("carries the eye", id="carries-the-eye"),
    pytest.param("place in the frame", id="place-in-frame"),
    pytest.param("where it sits in the frame", id="sits-in-frame"),
    pytest.param("overlapping layers", id="overlapping-layers"),
]


@pytest.mark.parametrize("look", LOOKS)
@pytest.mark.parametrize("rule", PLAIN)
@pytest.mark.parametrize("render", RENDERS)
def test_storyboard_prompts_v13_keep_shot_prompts_plain(
    make_context: MakeContext,
    render: Callable[[MakeContext, str | None], str],
    look: str | None,
    rule: str,
) -> None:
    assert rule in _flat(render(make_context, look))


@pytest.mark.parametrize("look", LOOKS)
@pytest.mark.parametrize("phrase", NOT_PLAIN)
@pytest.mark.parametrize("render", RENDERS)
def test_storyboard_prompts_v13_drop_the_leading_line_and_fixed_framing(
    make_context: MakeContext,
    render: Callable[[MakeContext, str | None], str],
    look: str | None,
    phrase: str,
) -> None:
    assert phrase not in _flat(render(make_context, look))


def test_storyboard_prompt_v13_examples_place_nothing_along_a_line(
    make_context: MakeContext,
) -> None:
    prompts = _example_fields(_storyboard_prompt(make_context), "prompt")

    assert [p for p in prompts if re.search(r"\blead(s|ing)?\b", p)] == []


def test_storyboard_prompt_v13_examples_list_their_subjects(make_context: MakeContext) -> None:
    subjects = _example_fields(_storyboard_prompt(make_context), "subjects")

    assert [s.strip() for s in subjects] == ["[]", "[]", "[]"]


def test_storyboard_prompt_v13_introduces_the_third_note_as_a_what_if_premise(
    make_context: MakeContext,
) -> None:
    text = _flat(_storyboard_prompt(make_context))

    assert (
        "These notes from three other films show the method, not subjects or wording to reuse; "
        'the third shows a "what if" premise at full strength.'
    ) in text


def test_storyboard_prompt_v13_third_note_is_an_impossible_subject(
    make_context: MakeContext,
) -> None:
    subjects = _note_fields(_storyboard_prompt(make_context), "subject")

    assert [_flat(s) for s in subjects] == ["the heart", "the supercell storm", "the mercury river"]


@pytest.mark.parametrize("note", [0, 1, 2])
def test_storyboard_prompt_v13_note_examples_never_soften_appearance(
    make_context: MakeContext, note: int
) -> None:
    appearance = _flat(_note_fields(_storyboard_prompt(make_context), "appearance")[note]).lower()

    assert [word for word in SOFTENING if word in appearance] == []


def test_storyboard_prompt_v13_impossible_note_pitfalls_name_the_cartoon_version(
    make_context: MakeContext,
) -> None:
    pitfalls = _note_fields(_storyboard_prompt(make_context), "pitfalls")[2]

    assert "cartoon" in pitfalls


def test_storyboard_prompt_v13_impossible_note_keeps_its_pitfalls_out_of_its_appearance(
    make_context: MakeContext,
) -> None:
    text = _storyboard_prompt(make_context)
    appearance = _flat(_note_fields(text, "appearance")[2]).lower()
    pitfalls = [item.strip() for item in _flat(_note_fields(text, "pitfalls")[2]).split(",")]

    assert [item for item in pitfalls if item.lower() in appearance] == []


@pytest.mark.parametrize(
    ("render", "ask"),
    [
        pytest.param(
            _storyboard_prompt,
            "Before you write any shot, write this film's `visual_notes`",
            id="whole",
        ),
        pytest.param(
            _scenes_prompt,
            "Before the scenes, return the storyboard's `visual_notes` exactly as they are above: "
            "every note, unchanged and in the same order.",
            id="scenes",
        ),
    ],
)
def test_storyboard_prompts_v13_ask_for_the_visual_notes_before_the_shots(
    make_context: MakeContext, render: Callable[[MakeContext], str], ask: str
) -> None:
    text = _flat(render(make_context))

    assert 0 <= text.find(ask) < text.index("## Writing the keyframe")


@pytest.mark.parametrize(
    ("example", "mistake"),
    [
        pytest.param(0, "vertical fish tails", id="whale-flukes-are-horizontal"),
        pytest.param(1, "shadows in two directions", id="one-light"),
        pytest.param(2, "a drill bit", id="cutting-head-not-a-drill"),
    ],
)
def test_storyboard_prompt_v13_examples_name_their_physics_mistakes(
    make_context: MakeContext, example: int, mistake: str
) -> None:
    text = _storyboard_prompt(make_context)
    negatives = re.findall(r"^negative_prompt: (.*)$", text, re.MULTILINE)

    assert mistake in negatives[example]


@pytest.mark.parametrize("rule", RESTRAINED_ONLY)
def test_storyboard_prompt_v13_keeps_todays_restraint_for_a_restrained_look(
    make_context: MakeContext, rule: str
) -> None:
    restrained, animated = (_flat(_storyboard_prompt(make_context, look)) for look in (None, FLAT))

    assert (rule in restrained, rule in animated) == (True, False)


@pytest.mark.parametrize("rule", ANIMATED_ONLY)
def test_storyboard_prompt_v13_directs_action_for_an_animated_look(
    make_context: MakeContext, rule: str
) -> None:
    restrained, animated = (_flat(_storyboard_prompt(make_context, look)) for look in (None, FLAT))

    assert (rule in animated, rule in restrained) == (True, False)


@pytest.mark.parametrize("look", LOOKS)
def test_storyboard_prompt_v13_shows_the_looks_lead_in_as_written_by_code(
    make_context: MakeContext, look: str | None
) -> None:
    ctx = _ctx(make_context, look=look)

    text = _flat(storyboard.render_prompt(ctx, storyboard.inputs(ctx, ctx.upstream)))

    assert (
        f'Code opens every keyframe prompt with the look\'s lead-in, "{ctx.look.lead_in}", and '
        "your `prompt` continues right after those words."
    ) in text


@pytest.mark.parametrize("look", LOOKS)
def test_storyboard_prompt_v13_gives_the_looks_style_as_fixed(
    make_context: MakeContext, look: str | None
) -> None:
    ctx = _ctx(make_context, look=look)

    text = _flat(storyboard.render_prompt(ctx, storyboard.inputs(ctx, ctx.upstream)))

    assert f'return `style` exactly as "{ctx.look.style}"' in text
    assert "Write `style` once, for the whole storyboard" not in text


def test_storyboard_scenes_prompt_v12_keeps_the_films_style(make_context: MakeContext) -> None:
    text = _flat(_scenes_prompt(make_context))

    assert "Return the storyboard's `style` exactly as it is above" in text


def test_storyboard_prompt_v13_examples_keep_the_word_limit(make_context: MakeContext) -> None:
    prompts = _example_fields(_storyboard_prompt(make_context), "prompt")

    assert [50 <= len(p.split()) <= 90 for p in prompts] == [True, True, True]


@pytest.mark.parametrize("look", LOOKS)
def test_storyboard_prompt_v13_examples_leave_out_the_lead_in(
    make_context: MakeContext, look: str | None
) -> None:
    ctx = _ctx(make_context, look=look)
    prompts = _example_fields(
        storyboard.render_prompt(ctx, storyboard.inputs(ctx, ctx.upstream)), "prompt"
    )

    assert [p.lower().startswith(("film still", "flat vector")) for p in prompts] == [False] * 3


@pytest.mark.parametrize("look", LOOKS)
def test_storyboard_prompt_v13_examples_leave_style_and_exclusions_out_of_prompt(
    make_context: MakeContext, look: str | None
) -> None:
    ctx = _ctx(make_context, look=look)
    text = storyboard.render_prompt(ctx, storyboard.inputs(ctx, ctx.upstream))
    examples = zip(
        _example_fields(text, "prompt"),
        re.findall(r"^negative_prompt: (.*)$", text, re.MULTILINE),
        strict=True,
    )

    leaks = [
        term
        for prompt, negative in examples
        for term in (*ctx.look.style.split(", "), *negative.split(", "))
        if term.lower() in _flat(prompt).lower()
    ]

    assert leaks == []


def test_storyboard_prompt_v13_examples_avoid_generated_look_words(
    make_context: MakeContext,
) -> None:
    prompts = " ".join(_example_fields(_storyboard_prompt(make_context), "prompt")).lower()

    banned = ("render", "cgi", "digital art", "4k", "8k")
    assert [w for w in banned if re.search(rf"\b{w}\b", prompts)] == []


@pytest.mark.parametrize("field", ["motion_restrained", "motion_animated"])
def test_storyboard_prompt_v13_examples_direct_motion_for_both_looks(
    make_context: MakeContext, field: str
) -> None:
    motions = _example_fields(_storyboard_prompt(make_context), field)

    assert [len(re.split(r"(?<=\.)\s+", m.strip())) for m in motions] == [2, 2, 2]


@pytest.mark.parametrize(
    ("look", "motion"), [pytest.param(None, "restrained"), pytest.param(FLAT, "animated")]
)
def test_storyboard_prompt_v13_tells_the_model_which_example_motion_to_follow(
    make_context: MakeContext, look: str | None, motion: str
) -> None:
    text = _flat(_storyboard_prompt(make_context, look))

    assert f"write each `motion` the way `motion_{motion}` does" in text


def test_find_problems_flags_a_keyframe_prompt_over_the_word_limit() -> None:
    long_prompt = " ".join(["word"] * 91)
    board = _board(**{"scenes.1.shots.0.prompt": long_prompt})

    problems = find_problems(
        board, load_sample(Script), ClipLimits(None, None), 1.0, max_prompt_words=90
    )

    [problem] = problems
    assert problem.scene_id == board.scenes[1].id
    assert "91 words" in problem.message
    assert "90" in problem.message


def test_find_problems_accepts_a_prompt_at_the_word_limit() -> None:
    board = _board(**{"scenes.1.shots.0.prompt": " ".join(["word"] * 90)})

    assert (
        find_problems(board, load_sample(Script), ClipLimits(None, None), 1.0, max_prompt_words=90)
        == ()
    )


LEAD_IN = "Film still from a large-format science documentary, shot on ARRI Alexa 65:"


def test_find_problems_leaves_the_lead_in_out_of_the_word_count() -> None:
    # 90 words of subject: with the lead-in added, the keyframe prompt runs past 90.
    board = _board(**{"scenes.1.shots.0.prompt": " ".join(["word"] * 90)})

    problems = find_problems(
        board,
        load_sample(Script),
        ClipLimits(None, None),
        1.0,
        max_prompt_words=90,
        lead_in=LEAD_IN,
    )

    assert problems == ()


@pytest.mark.parametrize(
    "prompt",
    [
        f"{LEAD_IN} a lone farmhouse under the rings at dusk.",
        "film still from a large-format science documentary shot on ARRI Alexa 65 with a 24 mm "
        "lens: a farmhouse.",
    ],
)
def test_find_problems_flags_a_prompt_that_repeats_the_lead_in(prompt: str) -> None:
    board = _board(**{"scenes.1.shots.0.prompt": prompt})

    [problem] = find_problems(
        board, load_sample(Script), ClipLimits(None, None), 1.0, lead_in=LEAD_IN
    )

    assert problem.scene_id == board.scenes[1].id
    assert problem.message.startswith("Shot sh3's prompt repeats the lead-in")
    assert "start with the hero subject" in problem.message


def test_find_problems_accepts_a_prompt_that_names_a_lens_without_the_lead_in() -> None:
    board = _board(**{"scenes.1.shots.0.prompt": "Low to the ground on a 24 mm lens, a farmhouse."})

    assert (
        find_problems(board, load_sample(Script), ClipLimits(None, None), 1.0, lead_in=LEAD_IN)
        == ()
    )


async def test_storyboard_gate_flags_a_prompt_that_repeats_the_looks_lead_in(
    make_context: MakeContext,
) -> None:
    ctx = _ctx(make_context, look=FLAT)
    board = _board(**{"scenes.1.shots.0.prompt": f"{FLAT_LOOK.lead_in} a ringed planet."})

    result = await storyboard.gate(ctx, board)

    assert not result.passed
    # The test look's Seedance clips start at 4 s, so the sample's 3 s shot is flagged too.
    assert [note for note in result.feedback if "repeats the lead-in" in note] != []
