import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from brstudio.contracts.edit_plan import EditPlan
from brstudio.contracts.render import Render
from brstudio.contracts.samples import sample_path
from brstudio.errors import RenderError, StageInputError
from brstudio.hashing import sha256_file
from brstudio.stages import assembly
from brstudio.stages.base import StageContext, Upstream
from tests.contracts.paths import with_value
from tests.editors.ffmpeg.plans import RINGS as RINGS_PLAN
from tests.editors.ffmpeg.plans import five_second_plan
from tests.stages.conftest import MakeContext

PLAN = EditPlan.model_validate_json(json.dumps(RINGS_PLAN))
SAMPLE: dict[str, Any] = json.loads(sample_path("render").read_text())


def _render(**spec: object) -> Render:
    """The sample render, every length the plan's, with `spec` fields changed."""
    lengths = ("duration_s", "video_duration_s", "audio_duration_s")
    changes = {**dict.fromkeys(lengths, PLAN.duration_s), **spec}
    data = SAMPLE
    for key, value in changes.items():
        data = with_value(data, f"spec.{key}", value)
    return Render.model_validate_json(json.dumps(data))


def _ctx(make_context: MakeContext, **kwargs: Any) -> StageContext:
    return make_context("assembly", upstream=Upstream().adding(PLAN), **kwargs)


def test_inputs_picks_the_full_16_9_export_as_the_master(make_context: MakeContext) -> None:
    ctx = _ctx(make_context)

    picked = assembly.inputs(ctx, ctx.upstream)

    assert (picked.plan, picked.export.name) == (PLAN, "master")


async def test_gate_passes_a_render_that_matches_the_plan(make_context: MakeContext) -> None:
    verdict = await assembly.gate(_ctx(make_context), _render())

    assert verdict.passed
    assert verdict.scores["resolution_match"] == 1.0
    assert verdict.scores["duration_drift_s"] == 0.0


@pytest.mark.parametrize(
    ("spec", "problem"),
    [
        ({"resolution": {"width": 1280, "height": 720}}, "is 1280x720, but the plan's frame is"),
        ({"fps": 25.0}, "runs at 25 fps, but the plan's rate is 30 fps"),
        ({"video_duration_s": PLAN.duration_s + 0.5}, "+0.500 s from the plan's"),
        ({"audio_duration_s": PLAN.duration_s - 0.2}, "-0.200 s from the plan's"),
    ],
)
async def test_gate_fails_a_render_that_doesnt_match_the_plan(
    make_context: MakeContext, spec: dict[str, object], problem: str
) -> None:
    verdict = await assembly.gate(_ctx(make_context), _render(**spec))

    assert not verdict.passed
    assert not verdict.escalate
    (feedback,) = verdict.feedback
    assert problem in feedback


async def test_gate_allows_the_configured_duration_drift(make_context: MakeContext) -> None:
    verdict = await assembly.gate(
        _ctx(make_context), _render(video_duration_s=PLAN.duration_s + 0.09)
    )

    assert verdict.passed


def test_encoders_tries_videotoolbox_then_libx264_first(make_context: MakeContext) -> None:
    assert assembly.encoders(_ctx(make_context)) == ("h264_videotoolbox", "libx264")


def test_encoders_on_a_retry_moves_past_the_last_attempts_encoder(
    make_context: MakeContext,
) -> None:
    ctx = _ctx(make_context, attempt=2, feedback=("wrong size",), previous=_render())

    assert assembly.encoders(ctx) == ("libx264",)


def test_encoders_on_a_retry_after_libx264_has_none_left(make_context: MakeContext) -> None:
    previous = Render.model_validate_json(json.dumps(with_value(SAMPLE, "encoder", "libx264")))
    ctx = _ctx(make_context, attempt=2, feedback=("The master lasts 9 s.",), previous=previous)

    with pytest.raises(RenderError, match=r"no other encoder.*The master lasts 9 s\."):
        assembly.encoders(ctx)


async def test_run_needs_a_scratch_folder(make_context: MakeContext) -> None:
    ctx = _ctx(make_context)

    with pytest.raises(StageInputError, match="scratch folder"):
        await assembly.run(ctx, assembly.inputs(ctx, ctx.upstream))


@pytest.mark.integration
async def test_run_renders_the_master_into_scratch_and_measures_it(
    make_context: MakeContext, tmp_path: Path
) -> None:
    plan = await five_second_plan(tmp_path / "prod")
    base = make_context("assembly", upstream=Upstream().adding(plan))
    ctx = replace(
        base,
        production=replace(base.production, folder=tmp_path / "prod"),
        scratch=tmp_path / "scratch",
    )

    made = await assembly.run(ctx, assembly.inputs(ctx, ctx.upstream))

    render = made.artifact
    (moved,) = made.moves
    assert render.file == moved.ref
    assert render.file.path == f"renders/master-{render.file.sha256[:8]}.mp4"
    assert sha256_file(tmp_path / "scratch" / render.file.path) == render.file.sha256
    assert not (tmp_path / "prod" / "renders").exists()  # the runner moves it, not the stage
    assert render.spec.duration_s == pytest.approx(5.0, abs=0.1)
    assert (await assembly.gate(ctx, render)).passed


@pytest.mark.parametrize(
    ("track", "label"), [("video_duration_s", "picture"), ("audio_duration_s", "sound")]
)
async def test_gate_fails_a_track_shorter_than_the_plan_even_if_the_file_isnt(
    make_context: MakeContext, track: str, label: str
) -> None:
    verdict = await assembly.gate(_ctx(make_context), _render(**{track: PLAN.duration_s - 0.5}))

    assert not verdict.passed
    assert any(f"The master's {label} lasts" in note for note in verdict.feedback)


@pytest.mark.integration
async def test_run_names_gate_11s_feedback_when_its_retry_cant_render(
    make_context: MakeContext, tmp_path: Path
) -> None:
    feedback = ("The master's picture lasts 9.000 s.",)
    ctx = replace(
        _ctx(make_context, attempt=2, feedback=feedback, previous=_render()),
        scratch=tmp_path / "scratch",
    )  # the plan's media isn't in the production folder, so libx264 can't render it either

    with pytest.raises(RenderError, match=r"the retry after gate 11 failed: The master's picture"):
        await assembly.run(ctx, assembly.inputs(ctx, ctx.upstream))
