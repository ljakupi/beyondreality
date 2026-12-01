"""Stage 10: the edit plan stage, and gate 10 against real files in a production folder."""

import json
from dataclasses import replace
from pathlib import Path

import pytest

from brstudio.contracts.base import Artifact
from brstudio.contracts.edit_plan import EditPlan, TransitionType
from brstudio.contracts.music import Music
from brstudio.contracts.narration import Narration
from brstudio.contracts.script import Script
from brstudio.contracts.storyboard import Storyboard
from brstudio.contracts.visuals import Visuals
from brstudio.errors import EditPlanError, StageInputError
from brstudio.hashing import sha256_file, sha256_hex
from brstudio.stages import edit_plan
from brstudio.stages.base import StageContext, Upstream
from tests.stages.conftest import RINGS, MakeContext

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "edit_plan"
REPO = Path(__file__).resolve().parents[2]
KINDS: tuple[type[Artifact], ...] = (Script, Storyboard, Narration, Visuals, Music)


def _point_at_files(node: object, folder: Path) -> object:
    """`node` (JSON) with every file reference given a real file in `folder` and its hash."""
    if isinstance(node, dict):
        if set(node) == {"path", "sha256"}:
            target = folder / node["path"]
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(f"stand-in for {node['path']}\n".encode())
            return {"path": node["path"], "sha256": sha256_file(target)}
        return {key: _point_at_files(value, folder) for key, value in node.items()}
    if isinstance(node, list):
        return [_point_at_files(item, folder) for item in node]
    return node


def _upstream(folder: Path) -> Upstream:
    """The fixture artifacts, with every file they name written into `folder`."""
    upstream = Upstream()
    for model in KINDS:
        data = json.loads((FIXTURES / f"{model.kind}.json").read_bytes())
        upstream = upstream.adding(
            model.model_validate_json(json.dumps(_point_at_files(data, folder)))
        )
    return upstream


def _context(make_context: MakeContext, folder: Path) -> StageContext:
    ctx = make_context("edit_plan", upstream=_upstream(folder))
    return replace(ctx, production=replace(RINGS, folder=folder), brand_dir=REPO / "brand")


async def _plan(ctx: StageContext) -> EditPlan:
    return await edit_plan.run(ctx, edit_plan.inputs(ctx, ctx.upstream))


# --- inputs and run -----------------------------------------------------------------------


async def test_edit_plan_run_compiles_a_plan_the_gate_passes(
    make_context: MakeContext, tmp_path: Path
) -> None:
    ctx = _context(make_context, tmp_path)

    plan = await _plan(ctx)
    result = await edit_plan.gate(ctx, plan)

    assert result.passed
    assert [clip.id for clip in plan.tracks.v1] == ["sh1", "sh2", "sh3", "sh4"]


def test_edit_plan_inputs_record_the_luts_path_in_the_repository_and_its_hash(
    make_context: MakeContext, tmp_path: Path
) -> None:
    ctx = _context(make_context, tmp_path)

    sources = edit_plan.inputs(ctx, ctx.upstream)

    assert sources.lut.path == "brand/br_cinematic.cube"
    assert sources.lut.sha256 == sha256_file(REPO / "brand" / "br_cinematic.cube")
    assert sources.loudness_lufs == ctx.brand.audio.loudness_lufs


def test_edit_plan_lut_file_refuses_a_lut_outside_the_repository(tmp_path: Path) -> None:
    lut = tmp_path / "look.cube"
    lut.write_text("LUT_3D_SIZE 2\n")

    with pytest.raises(StageInputError, match="must be inside the repository"):
        edit_plan.lut_file(lut, REPO)


def test_edit_plan_lut_file_refuses_a_missing_lut() -> None:
    with pytest.raises(StageInputError, match="is missing"):
        edit_plan.lut_file(REPO / "brand" / "gone.cube", REPO)


# --- gate ---------------------------------------------------------------------------------


async def test_edit_plan_gate_fails_loudly_on_a_changed_asset_hash(
    make_context: MakeContext, tmp_path: Path
) -> None:
    ctx = _context(make_context, tmp_path)
    plan = await _plan(ctx)
    changed = plan.tracks.v1[1].asset.path
    (tmp_path / changed).write_bytes(b"other bytes\n")

    with pytest.raises(EditPlanError, match=rf"clip 'sh2': {changed} no longer matches") as caught:
        await edit_plan.gate(ctx, plan)

    assert len(caught.value.problems) == 1


async def test_edit_plan_gate_fails_loudly_on_a_missing_alignment_file(
    make_context: MakeContext, tmp_path: Path
) -> None:
    ctx = _context(make_context, tmp_path)
    plan = await _plan(ctx)
    (tmp_path / plan.captions.source.path).unlink()

    with pytest.raises(EditPlanError, match=r"the captions' alignment: .* is missing"):
        await edit_plan.gate(ctx, plan)


async def test_edit_plan_gate_fails_a_crossfade_without_source_after_the_outgoing_clip(
    make_context: MakeContext, tmp_path: Path
) -> None:
    ctx = _context(make_context, tmp_path)
    plan = await _plan(ctx)
    (outgoing,) = [c for c in plan.tracks.v1 if c.id == "sh3"]
    assert outgoing.transition_out is not None
    assert outgoing.transition_out.type is TransitionType.CROSSFADE
    # The clip file turns out to end 0.1 s after out_s: less than half the 0.5 s crossfade.
    visuals = ctx.upstream.require(Visuals)
    shots = tuple(
        s.model_copy(
            update={"spec": s.spec.model_copy(update={"duration_s": outgoing.out_s + 0.1})}
        )
        if s.id == "sh3"
        else s
        for s in visuals.shots
    )
    shorter = replace(
        ctx, upstream=ctx.upstream.adding(visuals.model_copy(update={"shots": shots}))
    )

    with pytest.raises(EditPlanError, match=r"crossfade after clip 'sh3' needs 0\.25 s") as caught:
        await edit_plan.gate(shorter, plan)

    assert "has 0.1 s" in str(caught.value)


async def test_edit_plan_gate_fails_loudly_on_a_changed_lut(
    make_context: MakeContext, tmp_path: Path
) -> None:
    ctx = _context(make_context, tmp_path)
    plan = await _plan(ctx)
    lut = plan.brand.lut.model_copy(update={"sha256": sha256_hex(b"another grade")})
    stale = plan.model_copy(update={"brand": plan.brand.model_copy(update={"lut": lut})})

    with pytest.raises(EditPlanError, match=r"the LUT: brand/br_cinematic\.cube no longer matches"):
        await edit_plan.gate(ctx, stale)


async def test_edit_plan_gate_fails_loudly_on_a_plan_that_breaks_its_schema(
    make_context: MakeContext, tmp_path: Path
) -> None:
    ctx = _context(make_context, tmp_path)
    plan = await _plan(ctx)
    # model_copy skips validation, as a compiler bug could: the picture repeats a clip.
    clips = (*plan.tracks.v1, plan.tracks.v1[0])
    broken = plan.model_copy(update={"tracks": plan.tracks.model_copy(update={"v1": clips})})

    with pytest.raises(EditPlanError, match="schema:"):
        await edit_plan.gate(ctx, broken)


async def test_edit_plan_gate_fails_a_clip_that_runs_past_the_end_of_its_file(
    make_context: MakeContext, tmp_path: Path
) -> None:
    ctx = _context(make_context, tmp_path)
    plan = await _plan(ctx)
    first = plan.tracks.v1[0]  # sh1 cuts straight to sh2, so only the length check applies
    visuals = ctx.upstream.require(Visuals)
    shots = tuple(
        s.model_copy(update={"spec": s.spec.model_copy(update={"duration_s": first.out_s - 0.5})})
        if s.id == "sh1"
        else s
        for s in visuals.shots
    )
    shorter = replace(
        ctx, upstream=ctx.upstream.adding(visuals.model_copy(update={"shots": shots}))
    )

    with pytest.raises(
        EditPlanError, match=r"clip 'sh1' ends at out_s .* past the end of"
    ) as caught:
        await edit_plan.gate(shorter, plan)

    assert len(caught.value.problems) == 1
