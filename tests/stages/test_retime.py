from itertools import pairwise

import pytest

from brstudio.contracts.narration import ShotTiming
from brstudio.contracts.storyboard import CameraMove, Scene, Shot, ShotTier, Storyboard
from brstudio.errors import StageOutputError
from brstudio.stages.retime import retime


def _shot(shot_id: str, line_ids: tuple[str, ...], duration_s: float) -> Shot:
    return Shot(
        id=shot_id,
        line_ids=line_ids,
        duration_s=duration_s,
        prompt="Rings over a city.",
        negative_prompt=None,
        camera_move=CameraMove.STATIC,
        atmosphere="dusk",
        motion="Clouds drift slowly; the ring stays still.",
        tier=ShotTier.MOTION,
        subjects=(),
    )


def _board(*shots: Shot) -> Storyboard:
    return Storyboard(
        schema_version="2.2",
        style="Kodak Portra 400 look, natural colour, fine grain",
        visual_notes=(),
        scenes=(Scene(id="sc1", description="The sky.", shots=shots),),
    )


BOARD = _board(
    _shot("sh1", ("h1",), 3.0),
    _shot("sh2", ("l1",), 2.0),  # l1 runs over sh2 and sh3
    _shot("sh3", ("l1",), 2.0),
    _shot("sh4", ("l2", "l3"), 4.0),
    _shot("sh5", ("l3",), 1.0),
)
STARTS = {"h1": 0.2, "l1": 4.0, "l2": 9.0, "l3": 11.0}
TOTAL_S = 14.0


def _spans(timings: tuple[ShotTiming, ...]) -> list[tuple[str, float, float]]:
    return [(t.id, round(t.at_s, 3), round(t.end_s, 3)) for t in timings]


def test_retime_keeps_shots_contiguous_from_zero_to_the_narration_end() -> None:
    timings = retime(BOARD, STARTS, TOTAL_S)

    assert timings[0].at_s == 0
    for before, after in pairwise(timings):
        assert after.at_s == pytest.approx(before.end_s)
    assert timings[-1].end_s == pytest.approx(TOTAL_S)


def test_retime_preserves_shot_order() -> None:
    timings = retime(BOARD, STARTS, TOTAL_S)

    assert [t.id for t in timings] == [s.id for s in BOARD.shots]


def test_retime_starts_a_shot_where_its_first_new_line_is_heard() -> None:
    spans = _spans(retime(BOARD, STARTS, TOTAL_S))

    assert spans[1][1] == 4.0  # sh2 starts l1
    assert spans[3][1] == 9.0  # sh4 starts l2 (l3, which it also shows, doesn't move it)


def test_retime_splits_a_line_over_its_shots_by_their_planned_lengths() -> None:
    spans = _spans(retime(BOARD, STARTS, TOTAL_S))

    # l1 is heard from 4.0 s until l2 starts at 9.0 s; sh2 and sh3 were planned 2 s each.
    assert spans[1] == ("sh2", 4.0, 6.5)
    assert spans[2] == ("sh3", 6.5, 9.0)


def test_retime_gives_the_last_shots_the_rest_of_the_narration() -> None:
    spans = _spans(retime(BOARD, STARTS, TOTAL_S))

    # sh4 (planned 4 s) and sh5 (1 s) share the 5 s from 9.0 s, as planned 4:1.
    assert spans[3:] == [("sh4", 9.0, 13.0), ("sh5", 13.0, 14.0)]


def test_retime_ignores_a_line_the_aligner_found_no_words_for() -> None:
    starts = {"h1": 0.2, "l2": 9.0, "l3": 11.0}  # no l1

    timings = retime(BOARD, starts, TOTAL_S)

    assert [t.id for t in timings] == [s.id for s in BOARD.shots]
    assert timings[3].at_s == pytest.approx(9.0)


def test_retime_skips_an_anchor_that_would_run_backwards() -> None:
    starts = {"h1": 0.2, "l1": 10.0, "l2": 9.0, "l3": 11.0}  # l2 heard before l1: ignore l2

    timings = retime(BOARD, starts, TOTAL_S)

    assert all(t.duration_s > 0 for t in timings)
    assert timings[-1].end_s == pytest.approx(TOTAL_S)


def test_retime_refuses_a_narration_too_short_for_every_shot() -> None:
    with pytest.raises(StageOutputError, match="too short"):
        retime(BOARD, {}, 0.002)
