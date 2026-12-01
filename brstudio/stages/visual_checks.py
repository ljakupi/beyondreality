"""Gate 8 v0: each clip's spec, as FFprobe read it, against the shot it has to fill.

Pure checks on the `Visuals` artifact and the narration's fitted shots, shared by the gate and
by the retry (which redoes only the shots named here). A clip must be 16:9, at least
`min_height` tall, between `min_fps` and `max_fps`, and at least as long as its shot is on
screen. A shot longer than the video model can make escalates: no retry can fix it.
"""

from dataclasses import dataclass

from brstudio.contracts.narration import Narration
from brstudio.contracts.visuals import ShotVisual, Visuals
from brstudio.stages.base import StageContext

WIDE = 16 / 9
# Two lengths this close are the same: FFprobe reports milliseconds.
LENGTH_TOLERANCE_S = 0.001


@dataclass(frozen=True, slots=True)
class SpecLimits:
    """What a clip must meet, from `gates.yaml`."""

    min_height: float
    min_fps: float
    max_fps: float
    aspect_tolerance: float


def spec_limits(ctx: StageContext) -> SpecLimits:
    """The visuals stage's thresholds."""
    return SpecLimits(
        min_height=ctx.gate.threshold("min_height"),
        min_fps=ctx.gate.threshold("min_fps"),
        max_fps=ctx.gate.threshold("max_fps"),
        aspect_tolerance=ctx.gate.threshold("aspect_tolerance"),
    )


@dataclass(frozen=True, slots=True)
class Problem:
    """One thing the gate found: the shot to redo (None: all of them), and whether to escalate."""

    shot_id: str | None
    message: str
    escalate: bool = False


def find_problems(
    visuals: Visuals, narration: Narration, limits: SpecLimits
) -> tuple[Problem, ...]:
    """Everything wrong with `visuals` as the picture for `narration`'s fitted shots."""
    fitted = [shot.id for shot in narration.shots]
    if [shot.id for shot in visuals.shots] != fitted:
        message = (
            f"The clips don't match the fitted shots {fitted} in order: make every shot again."
        )
        return (Problem(None, message),)
    lengths = {shot.id: shot.duration_s for shot in narration.shots}
    problems: list[Problem] = []
    for shot in visuals.shots:
        problems += _spec_problems(shot, limits)
        problems += _length_problems(shot, lengths[shot.id])
    return tuple(problems)


def _spec_problems(shot: ShotVisual, limits: SpecLimits) -> list[Problem]:
    spec = shot.spec
    width, height = spec.resolution.width, spec.resolution.height
    problems = []
    if abs(width / height - WIDE) > limits.aspect_tolerance * WIDE:
        problems.append(f"Shot {shot.id}'s clip is {width}x{height}, not 16:9")
    if height < limits.min_height:
        problems.append(f"Shot {shot.id}'s clip is {height}p, below {limits.min_height:g}p")
    if not limits.min_fps <= spec.fps <= limits.max_fps:
        problems.append(
            f"Shot {shot.id}'s clip runs at {spec.fps:g} fps, outside "
            f"{limits.min_fps:g}-{limits.max_fps:g} fps"
        )
    return [Problem(shot.id, f"{problem}: make it again.") for problem in problems]


def _length_problems(shot: ShotVisual, fitted_s: float) -> list[Problem]:
    if shot.spec.duration_s >= fitted_s - LENGTH_TOLERANCE_S:
        return []
    if shot.requested_s < fitted_s - LENGTH_TOLERANCE_S:
        message = (
            f"Shot {shot.id} is on screen for {fitted_s:.2f} s, longer than the "
            f"{shot.requested_s:g} s clip the video model can make: split it in the storyboard."
        )
        return [Problem(shot.id, message, escalate=True)]
    message = (
        f"Shot {shot.id}'s clip runs {shot.spec.duration_s:.2f} s, shorter than its "
        f"{fitted_s:.2f} s on screen: make it again."
    )
    return [Problem(shot.id, message)]
