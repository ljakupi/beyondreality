"""Stage 10, edit plan: compile `edit_plan.json` from the earlier stages, then check its files.

No model is involved (red line 7): `run` calls the pure compiler (`edit_compile`). The only
file it reads is the brand's LUT, to record its hash. Gate 10 re-checks the schema, then that
every file the plan names exists with its recorded hash (the media and alignments in the
production folder, the LUT in the repository) and that every crossfade has the source it needs
after its outgoing clip (`edit_checks`). A plan that fails is a bug in the compiler or the
library, not something a retry fixes, so the gate raises EditPlanError and the run stops.
"""

import asyncio
from pathlib import Path

from brstudio.contracts.edit_plan import EditPlan, LutFile, TransitionType
from brstudio.contracts.gate import GateResult
from brstudio.contracts.music import Music
from brstudio.contracts.narration import Narration
from brstudio.contracts.script import Script
from brstudio.contracts.storyboard import Storyboard
from brstudio.contracts.visuals import Visuals
from brstudio.errors import EditPlanError, StageInputError
from brstudio.hashing import sha256_file
from brstudio.stages.base import StageContext, StageSpec, Upstream, schema_gate
from brstudio.stages.edit_checks import find_problems
from brstudio.stages.edit_compile import EditSources, compile_edit_plan

NAME = "edit_plan"
# The repository root, which the plan's LUT path is relative to. brstudio runs from a checkout
# (`uv run`), like the brand bible and prompts/; resolving from this file lets `br` run anywhere.
REPO_ROOT = Path(__file__).resolve().parents[2]


def inputs(ctx: StageContext, upstream: Upstream) -> EditSources:
    """The earlier stages' artifacts, and the brand's LUT with its hash."""
    return EditSources(
        slug=ctx.production.slug,
        title=ctx.production.title,
        script=upstream.require(Script),
        storyboard=upstream.require(Storyboard),
        narration=upstream.require(Narration),
        visuals=upstream.require(Visuals),
        music=upstream.require(Music),
        lut=lut_file(ctx.brand_dir / ctx.brand.look.lut, REPO_ROOT),
        loudness_lufs=ctx.brand.audio.loudness_lufs,
    )


def lut_file(path: Path, repo_root: Path) -> LutFile:
    """The LUT at `path` as the plan records it: relative to `repo_root`, with its hash."""
    resolved = path.resolve()
    if not resolved.is_relative_to(repo_root):
        raise StageInputError(f"the LUT {path} must be inside the repository ({repo_root})")
    if not resolved.is_file():
        raise StageInputError(f"the LUT {path} is missing")
    relative = resolved.relative_to(repo_root).as_posix()
    return LutFile(path=relative, sha256=sha256_file(resolved))


async def run(ctx: StageContext, inputs: EditSources) -> EditPlan:
    """Compile the edit plan."""
    plan = compile_edit_plan(inputs)
    ctx.log.info(
        "edit_plan.compiled",
        clips=len(plan.tracks.v1),
        crossfades=sum(
            1
            for c in plan.tracks.v1
            if c.transition_out is not None and c.transition_out.type is TransitionType.CROSSFADE
        ),
        duration_s=round(plan.duration_s, 2),
    )
    return plan


async def gate(ctx: StageContext, artifact: EditPlan) -> GateResult:
    """Gate 10: schema, every named file with its hash, and the crossfades' source. Any
    problem raises EditPlanError: it's a bug, not something a retry fixes."""
    schema = schema_gate(artifact)
    if not schema.passed:
        raise EditPlanError(schema.feedback)
    lengths = {s.clip.path: s.spec.duration_s for s in ctx.upstream.require(Visuals).shots}
    # Hashing every clip and audio file reads a lot: off the event loop.
    problems = await asyncio.to_thread(
        find_problems, artifact, ctx.production.folder, REPO_ROOT, lengths
    )
    if problems:
        raise EditPlanError(problems)
    return GateResult(
        schema_version="1.0",
        passed=True,
        scores={**schema.scores, "files_verified": 1.0},
        feedback=(),
        escalate=False,
    )


STAGE = StageSpec(name=NAME, output=EditPlan, inputs=inputs, run=run, gate=gate)
