"""Storyboard stage v0 (stage 6): the script as shots, gated on coverage, clip limits and length."""

import json
import re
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
from brstudio.stages import storyboard, visuals
from brstudio.stages.base import StageContext, Upstream
from brstudio.stages.storyboard import ClipLimits, find_problems, splice
from tests.stages.conftest import MakeContext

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


def _messages(board: Storyboard) -> list[str]:
    return [p.message for p in find_problems(board, load_sample(Script), LIMITS, TOLERANCE)]


# --- the deterministic checks ----------------------------------------------------------


def test_find_problems_passes_the_packaged_samples() -> None:
    assert _messages(load_sample(Storyboard)) == []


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


async def test_clip_limits_reads_the_video_models_limits(
    make_context: MakeContext,
) -> None:
    ctx = _ctx(make_context)
    limits = ctx.registry.get(storyboard.VIDEO_MODEL_KEY).limits

    assert storyboard.clip_limits(ctx) == ClipLimits(limits.min_clip_s, limits.max_clip_s)


async def test_storyboard_gate_needs_the_script(make_context: MakeContext) -> None:
    with pytest.raises(StageInputError, match="no script"):
        await storyboard.gate(make_context("storyboard"), load_sample(Storyboard))


# --- run -----------------------------------------------------------------------------


def _without_brand_style(ctx: StageContext) -> StageContext:
    """`ctx` with a brand bible that leaves each film's style to the storyboard."""
    look = ctx.brand.look.model_copy(update={"style": None})
    return replace(ctx, brand=ctx.brand.model_copy(update={"look": look}))


async def test_storyboard_run_returns_the_storyboard_the_text_model_wrote(
    make_context: MakeContext,
) -> None:
    ctx = _without_brand_style(_ctx(make_context))

    result = await storyboard.run(ctx, storyboard.inputs(ctx, ctx.upstream))

    assert result == load_sample(Storyboard)


async def test_storyboard_run_sets_the_brand_style_as_the_films_style(
    make_context: MakeContext,
) -> None:
    ctx = _ctx(make_context)

    result = await storyboard.run(ctx, storyboard.inputs(ctx, ctx.upstream))

    assert result == load_sample(Storyboard).model_copy(update={"style": ctx.brand.look.style})


async def test_storyboard_run_gives_every_keyframe_prompt_the_brand_style(
    make_context: MakeContext,
) -> None:
    ctx = _ctx(make_context)
    style = ctx.brand.look.style
    assert style is not None

    board = await storyboard.run(ctx, storyboard.inputs(ctx, ctx.upstream))

    prompts = [visuals.keyframe_prompt(shot, board.style) for shot in board.shots]
    assert [style in prompt for prompt in prompts] == [True] * len(board.shots)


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

    assert result.style == ctx.brand.look.style


async def test_storyboard_retry_keeps_the_brand_style_when_the_splice_falls_back(
    make_context: MakeContext, tmp_path: Path
) -> None:
    broken = _board(**{"scenes.2.shots.0.line_ids": ["h1"], "scenes.1": _DROP, "scenes.0": _DROP})
    fakes = fake_providers(ResponseCache(tmp_path / "broken"), samples={Storyboard: broken})
    previous = _board(**{"scenes.2.shots.0.duration_s": 2.0})
    ctx = _ctx(make_context, attempt=2, feedback=("too short",), previous=previous)
    ctx = replace(ctx, providers=fakes.providers())

    result = await storyboard.run(ctx, storyboard.inputs(ctx, ctx.upstream))

    assert (len(fakes.text.requests), result.style) == (2, ctx.brand.look.style)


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
    ctx = _without_brand_style(_ctx(make_context, attempt=2, feedback=(note,), previous=previous))

    result = await storyboard.run(ctx, storyboard.inputs(ctx, ctx.upstream))

    prompt = fakes.text.requests[0].messages[-1].content
    assert "Regenerate only" not in prompt
    assert f"- {note}" in prompt
    assert result == load_sample(Storyboard)


async def test_storyboard_retry_regenerates_everything_for_lines_out_of_order(
    make_context: MakeContext, fakes: FakeProviders
) -> None:
    previous = _board(
        **{"scenes.1.shots.0.line_ids": ["ch2-l1"], "scenes.2.shots.0.line_ids": ["ch1-l2"]}
    )
    ctx = _ctx(make_context, attempt=2, feedback=("out of order",), previous=previous)
    ctx = _without_brand_style(ctx)

    result = await storyboard.run(ctx, storyboard.inputs(ctx, ctx.upstream))

    assert "Regenerate only" not in fakes.text.requests[0].messages[-1].content
    assert result == load_sample(Storyboard)


async def test_storyboard_retry_falls_back_to_a_whole_storyboard_when_the_splice_breaks_it(
    make_context: MakeContext, tmp_path: Path
) -> None:
    # The model's new sc3 shows h1 again, after the narration moved on: it can't be spliced in.
    broken = _board(**{"scenes.2.shots.0.line_ids": ["h1"], "scenes.1": _DROP, "scenes.0": _DROP})
    fakes = fake_providers(ResponseCache(tmp_path / "broken"), samples={Storyboard: broken})
    previous = _board(**{"scenes.2.shots.0.duration_s": 2.0})
    ctx = _ctx(make_context, attempt=2, feedback=("too short",), previous=previous)
    ctx = _without_brand_style(replace(ctx, providers=fakes.providers()))

    result = await storyboard.run(ctx, storyboard.inputs(ctx, ctx.upstream))

    scenes_request, whole_request = fakes.text.requests
    assert "Regenerate only these scenes: sc3" in scenes_request.messages[-1].content
    assert "Regenerate only" not in whole_request.messages[-1].content
    assert result == broken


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


def _storyboard_prompt(make_context: MakeContext) -> str:
    ctx = _ctx(make_context)
    return storyboard.render_prompt(ctx, storyboard.inputs(ctx, ctx.upstream))


def _scenes_prompt(make_context: MakeContext) -> str:
    previous = _board(**{"scenes.2.shots.0.duration_s": 2.0})
    feedback = ("Shot sh4 runs 2 s, shorter than the 3 s the video model can make.",)
    ctx = _ctx(make_context, attempt=2, feedback=feedback, previous=previous)
    return storyboard.render_scenes_prompt(
        ctx, storyboard.inputs(ctx, ctx.upstream), previous, ("sc3",)
    )


def _shot_rules(prompt: str) -> str:
    """The shot-writing rules and examples, which both storyboard prompts carry."""
    return prompt[prompt.index("## Writing the keyframe") : prompt.index("</examples>")]


def _example_fields(prompt: str, field: str) -> list[str]:
    """Each example's text for `field`, such as every example's prompt."""
    examples = prompt[prompt.index("<examples>") : prompt.index("</examples>")]
    pattern = rf"^{field}: (.*?)(?=^\w+: )"
    return [m.group(1) for m in re.finditer(pattern, examples, re.MULTILINE | re.DOTALL)]


def test_storyboard_prompt_v3_renders_as_its_fixture(make_context: MakeContext) -> None:
    text = _storyboard_prompt(make_context)

    assert text == (FIXTURES / "storyboard.v3.rings.txt").read_text(encoding="utf-8")


def test_storyboard_scenes_prompt_v3_renders_as_its_fixture(make_context: MakeContext) -> None:
    text = _scenes_prompt(make_context)

    assert text == (FIXTURES / "scenes.v3.rings.txt").read_text(encoding="utf-8")


def test_storyboard_scenes_prompt_v3_carries_the_same_shot_rules(
    make_context: MakeContext,
) -> None:
    whole, scenes = _storyboard_prompt(make_context), _scenes_prompt(make_context)

    assert _shot_rules(scenes) == _shot_rules(whole)


@pytest.mark.parametrize(
    "rule",
    [
        pytest.param("60 to 90 words including the lead-in", id="word-limit"),
        pytest.param(
            "Open every `prompt` with a cinema-still lead-in that names a large-format cinema "
            "camera and lens",
            id="cinema-still",
        ),
        pytest.param(
            "Film still from a large-format science documentary, shot on ARRI Alexa 65 with a "
            "24 mm lens:",
            id="lead-in",
        ),
        pytest.param(
            'Leave out "render", "CGI", "digital art", "4K" and "8K"', id="no-generated-look"
        ),
        pytest.param(
            "Build every shot, `still` shots included, around one hero idea", id="hero-idea"
        ),
        pytest.param("a scale contrast (a lone figure", id="scale-contrast"),
        pytest.param("an unusual vantage point", id="vantage-point"),
        pytest.param(
            "the impossible thing itself as the subject of the frame", id="impossible-subject"
        ),
        pytest.param("Name the light source and where it comes from", id="motivated-light"),
        pytest.param("backlight and rim light around the subject", id="rim-light"),
        pytest.param("Compose in three layers", id="layered"),
        pytest.param("with a leading line", id="leading-line"),
        pytest.param(
            "Describe what the eye sees, never the physics behind it", id="seen-not-physics"
        ),
        pytest.param("the arc of the rings fades into darkness near its top", id="seen-example"),
        pytest.param("Shadows always fall away from the light source.", id="shadow-direction"),
        pytest.param(
            "Rings seen from the ground rise from the horizon as a band", id="rings-from-ground"
        ),
        pytest.param("The colour grade lives in `style`, never in `prompt`.", id="grade-in-style"),
        pytest.param('"ruler-straight" produced a ruler', id="literal-not-figurative"),
        pytest.param("rings like Saturn's, seen from the ground on Earth", id="familiar-anchor"),
        pytest.param("Golden hour, blue-hour twilight and daylight", id="prefer-daylight"),
        pytest.param("on a wide lens wide open (14 to 24 mm): pin-sharp stars", id="night-sky"),
        pytest.param("IMAX 65 mm footage from a spacecraft", id="space"),
        pytest.param("leave both out of `prompt`, and out of its word count", id="prompt-alone"),
        pytest.param("name it in the shot's `negative_prompt`", id="exclusions-in-negative"),
        pytest.param(
            'added to both the keyframe and the clip prompt as "Must not', id="exclusions-sent"
        ),
        pytest.param("describe it with the same words every time", id="one-design"),
        pytest.param("rings, planets, moons, stars, mountains, rocks and buildings", id="rigid"),
        pytest.param("no astronomical object visibly moves", id="sky-holds-still"),
        pytest.param("clouds, water, plants and people move", id="nature-moves"),
        pytest.param("the foreground trees sway in the same wind", id="motion-matches-camera"),
        pytest.param("No morphing, no new objects", id="nothing-appears"),
        pytest.param("one slow, gentle move", id="gentle-camera"),
    ],
)
def test_storyboard_prompt_v3_teaches_the_shot_rule(make_context: MakeContext, rule: str) -> None:
    text = " ".join(_storyboard_prompt(make_context).split())

    assert rule in text


def test_storyboard_prompt_v3_gives_the_brand_style_as_the_fixed_look(
    make_context: MakeContext,
) -> None:
    ctx = _ctx(make_context)

    text = " ".join(storyboard.render_prompt(ctx, storyboard.inputs(ctx, ctx.upstream)).split())

    fixed = f'The channel\'s look is fixed: return `style` exactly as "{ctx.brand.look.style}"'
    assert fixed in text
    assert "Write `style` once, for the whole storyboard" not in text


def test_storyboard_prompt_v3_lets_the_model_write_a_style_without_a_brand_style(
    make_context: MakeContext,
) -> None:
    ctx = _without_brand_style(_ctx(make_context))

    text = " ".join(storyboard.render_prompt(ctx, storyboard.inputs(ctx, ctx.upstream)).split())

    assert "Write `style` once, for the whole storyboard" in text
    assert "The channel's look is fixed" not in text


def test_storyboard_prompt_v3_examples_keep_the_word_limit(make_context: MakeContext) -> None:
    prompts = _example_fields(_storyboard_prompt(make_context), "prompt")

    assert [60 <= len(p.split()) <= 90 for p in prompts] == [True, True, True]


def test_storyboard_prompt_v3_examples_open_as_cinema_stills(make_context: MakeContext) -> None:
    prompts = _example_fields(_storyboard_prompt(make_context), "prompt")

    assert [p.startswith("Film still from a large-format") for p in prompts] == [True] * 3


def test_storyboard_scenes_prompt_v3_keeps_the_films_style(make_context: MakeContext) -> None:
    text = " ".join(_scenes_prompt(make_context).split())

    assert "Return the storyboard's `style` exactly as it is above" in text


def test_storyboard_prompt_v3_examples_leave_style_and_exclusions_out_of_prompt(
    make_context: MakeContext,
) -> None:
    text = _storyboard_prompt(make_context)
    examples = zip(
        _example_fields(text, "style"),
        _example_fields(text, "prompt"),
        re.findall(r"^negative_prompt: (.*)$", text, re.MULTILINE),
        strict=True,
    )

    leaks = [
        term
        for style, prompt, negative in examples
        for term in (*style.strip().split(", "), *negative.split(", "))
        if term.lower() in " ".join(prompt.split()).lower()
    ]

    assert leaks == []


def test_storyboard_prompt_v3_examples_avoid_generated_look_words(
    make_context: MakeContext,
) -> None:
    prompts = " ".join(_example_fields(_storyboard_prompt(make_context), "prompt")).lower()

    banned = ("render", "cgi", "digital art", "4k", "8k")
    assert [w for w in banned if re.search(rf"\b{w}\b", prompts)] == []


def test_storyboard_prompt_v3_examples_direct_motion_in_two_sentences(
    make_context: MakeContext,
) -> None:
    motions = _example_fields(_storyboard_prompt(make_context), "motion")

    assert [len(re.split(r"(?<=\.)\s+", m.strip())) for m in motions] == [2, 2, 2]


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
