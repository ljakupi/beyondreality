"""Fitting the storyboard's shots to the real narration: deterministic, pure, no provider.

The storyboard plans each shot's length from the script's estimate. Once the narration is
spoken and aligned, `retime` warps that planned timeline onto the real one, piecewise
linearly. Each shot that starts a new line is pinned to when that line is first heard; shots
between two pins share the time in proportion to their planned lengths. The first shot starts
at 0 s and the last ends with the narration, so the shots stay back to back and in order.
"""

from collections.abc import Mapping, Sequence
from itertools import accumulate, pairwise

from brstudio.contracts.narration import ShotTiming
from brstudio.contracts.storyboard import Storyboard
from brstudio.errors import StageOutputError

_DECIMALS = 3  # cut points to the millisecond, as the word timings are
type Anchor = tuple[float, float]  # (planned time, real time)


def retime(
    board: Storyboard, line_starts: Mapping[str, float], total_s: float
) -> tuple[ShotTiming, ...]:
    """Each shot of `board`, in order, with when it's on screen against the real narration.

    `line_starts` maps a script line to when it's first heard; `total_s` is the narration's
    length. Raises StageOutputError when the narration is too short to give every shot time.
    """
    shots = board.shots
    planned = list(accumulate((shot.duration_s for shot in shots), initial=0.0))
    anchors = _anchors(board, planned, line_starts, total_s)
    cuts = [0.0, *(round(_warp(t, anchors), _DECIMALS) for t in planned[1:-1]), total_s]
    timings = []
    for shot, (start, end) in zip(shots, pairwise(cuts), strict=True):
        if end - start <= 0:
            raise StageOutputError(
                f"the narration ({total_s:g} s) is too short to give shot {shot.id} any time"
            )
        timings.append(ShotTiming(id=shot.id, at_s=start, duration_s=end - start))
    return tuple(timings)


def _anchors(
    board: Storyboard, planned: Sequence[float], line_starts: Mapping[str, float], total_s: float
) -> list[Anchor]:
    """The pins: (0, 0), each shot that starts a heard line, and (planned end, real end).

    A pin that would run backwards or past the end (a line heard out of order) is dropped, so
    both columns rise strictly and every interval between pins has room.
    """
    anchors: list[Anchor] = [(0.0, 0.0)]
    seen: set[str] = set()
    for shot, start in zip(board.shots, planned, strict=False):
        new = [line_id for line_id in shot.line_ids if line_id not in seen]
        seen.update(shot.line_ids)
        if not new or new[0] not in line_starts:
            continue
        real = line_starts[new[0]]
        last_planned, last_real = anchors[-1]
        if start > last_planned and last_real < real < total_s:
            anchors.append((start, real))
    anchors.append((planned[-1], total_s))
    return anchors


def _warp(planned_s: float, anchors: Sequence[Anchor]) -> float:
    """Where `planned_s` falls on the real timeline, between the pins around it."""
    for (p0, r0), (p1, r1) in pairwise(anchors):
        if planned_s <= p1:
            return r0 + (planned_s - p0) / (p1 - p0) * (r1 - r0)
    return anchors[-1][1]
