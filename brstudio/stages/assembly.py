"""Stage 11, assembly v0: render the edit plan's 16:9 master with FFmpeg and measure it.

`run` builds the plan with the FFmpeg editor in the stage's scratch folder, renders the master
(VideoToolbox, falling back to libx264), names the file by its hash under `renders/` and reads
it back with FFprobe into the `Render` artifact. The runner moves the file into the production
folder when the artifact is saved (ADR 0024), so nothing reaches `renders/` before gate 11 has
passed. Gate 11 v0 compares that measurement with the plan: the same frame size, and frame rate
and length within the `gates.yaml` drifts. A retry renders with the next encoder. Loudness and
caption drift join the gate with #50 and #49.
"""

import asyncio
import os
from dataclasses import dataclass
from pathlib import Path

from brstudio.contracts.edit_plan import Aspect, EditPlan, Export
from brstudio.contracts.gate import GateResult
from brstudio.contracts.render import RENDERS_FOLDER, Render, RenderSpec
from brstudio.editors.ffmpeg.adapter import H264_ENCODERS, FFmpegAdapter
from brstudio.errors import RenderError, StageInputError
from brstudio.hashing import sha256_file
from brstudio.media.video import probe_render
from brstudio.stages.base import Made, ScratchFile, StageContext, StageSpec, Upstream, schema_gate

NAME = "assembly"
MAX_DURATION_DRIFT_S = "max_duration_drift_s"
MAX_FPS_DRIFT = "max_fps_drift"


@dataclass(frozen=True, slots=True)
class AssemblyInputs:
    """The plan to render and the export that is its master."""

    plan: EditPlan
    export: Export


@dataclass(frozen=True, slots=True)
class Drifts:
    """How far a render may be from the plan and still pass gate 11."""

    duration_s: float
    fps: float


def inputs(ctx: StageContext, upstream: Upstream) -> AssemblyInputs:
    """The edit plan and its master: the first export of the full film at 16:9."""
    plan = upstream.require(EditPlan)
    master = next(e for e in plan.exports if e.is_full and e.aspect is Aspect.WIDE)
    return AssemblyInputs(plan, master)


def drifts(ctx: StageContext) -> Drifts:
    """Gate 11's thresholds from `gates.yaml`."""
    return Drifts(ctx.gate.threshold(MAX_DURATION_DRIFT_S), ctx.gate.threshold(MAX_FPS_DRIFT))


# --- the checks ----------------------------------------------------------------------------


def find_problems(spec: RenderSpec, plan: EditPlan, allowed: Drifts) -> tuple[str, ...]:
    """Everything about a render measured as `spec` that doesn't match `plan`, as feedback."""
    problems = []
    want = plan.production.resolution
    got = spec.resolution
    if (got.width, got.height) != (want.width, want.height):
        problems.append(
            f"The master is {got.width}x{got.height}, but the plan's frame is "
            f"{want.width}x{want.height}."
        )
    if abs(spec.fps - plan.production.fps) > allowed.fps:
        problems.append(
            f"The master runs at {spec.fps:g} fps, but the plan's rate is "
            f"{plan.production.fps:g} fps (allowed drift {allowed.fps:g})."
        )
    # Each track on its own: the file lasts as long as its longest, and the sound is always cut
    # to the plan, so the file's length alone would hide a short picture.
    for label, length in (("picture", spec.video_duration_s), ("sound", spec.audio_duration_s)):
        drift = length - plan.duration_s
        if abs(drift) > allowed.duration_s:
            problems.append(
                f"The master's {label} lasts {length:.3f} s, {drift:+.3f} s from the plan's "
                f"{plan.duration_s:.3f} s (allowed drift {allowed.duration_s:g} s)."
            )
    return tuple(problems)


def _scores(spec: RenderSpec, plan: EditPlan) -> dict[str, float]:
    want = plan.production.resolution
    return {
        "resolution_match": float(
            (spec.resolution.width, spec.resolution.height) == (want.width, want.height)
        ),
        "fps_drift": round(abs(spec.fps - plan.production.fps), 4),
        "duration_drift_s": round(
            max(abs(t - plan.duration_s) for t in (spec.video_duration_s, spec.audio_duration_s)),
            4,
        ),
    }


# --- the stage -----------------------------------------------------------------------------


async def gate(ctx: StageContext, artifact: Render) -> GateResult:
    """Gate 11 v0: schema, then the master's frame size, frame rate and length against the plan."""
    schema = schema_gate(artifact)
    if not schema.passed:
        return schema
    plan = ctx.upstream.require(EditPlan)
    problems = find_problems(artifact.spec, plan, drifts(ctx))
    return GateResult(
        schema_version="1.0",
        passed=not problems,
        scores={**schema.scores, **_scores(artifact.spec, plan)},
        feedback=problems,
        escalate=False,
    )


async def run(ctx: StageContext, inputs: AssemblyInputs) -> Made[Render]:
    """Render the master into the scratch folder and measure it."""
    if ctx.scratch is None:
        raise StageInputError("the assembly stage needs a scratch folder from the runner")
    drifts(ctx)  # thresholds missing from gates.yaml fail before minutes of rendering
    adapter = FFmpegAdapter(ctx.production.folder, encoders=encoders(ctx))
    build = adapter.build(inputs.plan, ctx.scratch / "work")
    for note in build.skipped:
        ctx.log.info("assembly.skipped", what=note)
    try:
        rendered = await adapter.render(build, inputs.export)
    except RenderError as error:
        if not ctx.feedback:
            raise
        notes = " ".join(ctx.feedback)
        raise RenderError(f"{error} (this was the retry after gate 11 failed: {notes})") from error
    sha256 = await asyncio.to_thread(sha256_file, rendered.path)
    moved = ScratchFile(f"{RENDERS_FOLDER}/{inputs.export.name}-{sha256[:8]}.mp4", sha256)
    name = moved.name
    target = _place(rendered.path, ctx.scratch / name)
    spec = await probe_render(target)
    ctx.log.info(
        "assembly.rendered",
        encoder=rendered.encoder,
        duration_s=round(spec.duration_s, 3),
        plan_duration_s=round(inputs.plan.duration_s, 3),
    )
    render = Render(
        schema_version="1.0",
        export=inputs.export.name,
        editor=adapter.name,
        encoder=rendered.encoder,
        file=moved.ref,
        spec=spec,
    )
    return Made(render, moves=(moved,))


def encoders(ctx: StageContext) -> tuple[str, ...]:
    """The encoders to try: all of them, or on a retry the ones after the last attempt's."""
    previous = ctx.previous_as(Render) if ctx.attempt > 1 else None
    if previous is None:
        return H264_ENCODERS
    ctx.log.info("assembly.retry", previous_encoder=previous.encoder, feedback=list(ctx.feedback))
    used = previous.encoder
    remaining = H264_ENCODERS[H264_ENCODERS.index(used) + 1 :] if used in H264_ENCODERS else ()
    if not remaining:
        raise RenderError(
            f"gate 11 failed with {previous.encoder} and no other encoder is left to try: "
            + " ".join(ctx.feedback)
        )
    return remaining


def _place(rendered: Path, target: Path) -> Path:
    """Rename the render to its hash-named place within the scratch folder."""
    target.parent.mkdir(parents=True, exist_ok=True)
    os.replace(rendered, target)
    return target


STAGE = StageSpec(name=NAME, output=Render, inputs=inputs, run=run, gate=gate)
