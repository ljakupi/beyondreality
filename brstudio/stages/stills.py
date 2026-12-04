"""How a shot's still is asked for in the production's look, shared by the keyframes stage and
by visuals when a retry needs a new still.

A still is asked of the look's image model with the look's reference images, its prompt opening
with the look's lead-in (#139, ADR 0032). Equal requests are sent once (`fanout`).
"""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from brstudio.contracts.brand import FilmLook
from brstudio.contracts.storyboard import Shot, Storyboard
from brstudio.errors import StageInputError
from brstudio.media.image import image_suffix
from brstudio.providers.base import GeneratedMedia, ImageRequest
from brstudio.stages.base import NamedMedia, StageContext
from brstudio.stages.fanout import ProviderSemaphores, fan_out
from brstudio.stages.shot_prompts import keyframe_prompt

# The master's frame, the smallest keyframe asked for. The still may come back larger (2k on the
# shipped model); the clip model takes its shape, and gate 8 checks the clip, not the still.
KEYFRAME_SIZE = (1920, 1080)


@dataclass(frozen=True, slots=True)
class StillSpec:
    """How a production's stills are asked for: its look, the film's style and the references."""

    look_name: str
    look: FilmLook
    style: str  # the storyboard's style, which is the look's (storyboard.with_look)
    references: tuple[Path, ...]  # the look's reference images, resolved against the brand folder


def still_spec(ctx: StageContext, board: Storyboard) -> StillSpec:
    """The production's look and its reference images, each checked to exist before any call."""
    look = ctx.look
    references = tuple(ctx.brand_dir / relative for relative in look.references)
    missing = [str(path) for path in references if not path.is_file()]
    if missing:
        raise StageInputError(
            f"the {ctx.look_name} look's reference images are missing: {', '.join(missing)}. "
            "Run: uv run br brand check"
        )
    return StillSpec(ctx.look_name, look, board.style, references)


def still_request(ctx: StageContext, shot: Shot, spec: StillSpec, seed: int | None) -> ImageRequest:
    """One shot's still: the look's image model and references, and the full keyframe prompt."""
    width, height = KEYFRAME_SIZE
    return ImageRequest(
        model_key=spec.look.image_model,
        prompt=keyframe_prompt(shot, lead_in=spec.look.lead_in, style=spec.style),
        width=width,
        height=height,
        seed=seed,
        production_id=ctx.production.id,
        references=spec.references,
    )


async def make_stills(
    ctx: StageContext, requests: Mapping[str, ImageRequest], model_key: str
) -> Mapping[ImageRequest, GeneratedMedia]:
    """The still made for each distinct request, fanned out under the provider's cap."""
    semaphore = ProviderSemaphores(ctx.registry).for_model(model_key)
    return await fan_out(list(requests.values()), ctx.providers.image.generate, semaphore)


def still_name(shot_id: str, still: GeneratedMedia) -> str:
    """Where a shot's still goes in the production folder."""
    return f"images/kf-{shot_id}-{still.sha256[:8]}{image_suffix(still.path)}"


def named_still(shot_id: str, request: ImageRequest, still: GeneratedMedia) -> NamedMedia:
    """A shot's still under its library name, with the model and prompt that made it."""
    return NamedMedia(still_name(shot_id, still), still, request.model_key, prompt=request.prompt)
