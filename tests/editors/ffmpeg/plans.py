"""A real five-second edit plan, with media FFmpeg makes, for render tests."""

import json
import shutil
from pathlib import Path
from typing import Any

from brstudio.contracts.edit_plan import EditPlan
from brstudio.providers.cache import ResponseCache
from brstudio.providers.fakes.media import MediaMaker, StoredMedia
from tests.contracts.paths import with_value

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
# The compiler's golden plan, pinned to 30 fps here: the editor works at any rate, and these
# tests' frame numbers were worked out at 30 (the shipped master is 24 fps since #133).
RINGS: dict[str, Any] = with_value(
    json.loads((FIXTURES / "edit_plan" / "rings.edit_plan.json").read_text()),
    "production.fps",
    30.0,
)


async def _place(media: StoredMedia, root: Path, name: str) -> dict[str, str]:
    target = root / name
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(media.path, target)
    return {"path": name, "sha256": media.sha256}


async def five_second_plan(root: Path) -> EditPlan:
    """Three clips joined by a cut at 1.5 s, a crossfade at 3.25 s and a dip to black at 5 s,
    with narration and a music bed: every kind of join v0 makes, in the order FFmpeg finds hard."""
    maker = MediaMaker(ResponseCache(root / "_cache"))
    a = await _place(await maker.clip(2.0), root, "video/a.mp4")
    b = await _place(await maker.clip(2.5), root, "video/b.mp4")
    c = await _place(await maker.clip(3.0), root, "video/c.mp4")
    voice = await _place(await maker.tone(4.0, 440), root, "audio/voice.wav")
    bed = await _place(await maker.tone(5.5, 220), root, "audio/bed.wav")
    crossfade = {"type": "crossfade", "duration_s": 0.5}
    dip = {"type": "dip_to_black", "duration_s": 0.5}
    v1 = [
        _clip("a", a, (0.0, 1.5, 0.0), None),
        _clip("b", b, (0.0, 1.75, 1.5), crossfade),
        _clip("c", c, (0.25, 2.0, 3.25), dip),
    ]
    data = with_value(
        RINGS,
        "tracks",
        {
            "v1": v1,
            "a1_narration": [{"asset": voice, "at_s": 0.5, "duration_s": 4.0, "alignment": voice}],
            "a2_music": [{"asset": bed, "at_s": 0.0, "duration_s": 5.0, "duck_db": -12.0}],
            "a3_sfx": [],
            "t1_titles": [],
        },
    )
    return EditPlan.model_validate_json(
        json.dumps(with_value(data, "chapters", [{"at_s": 0.0, "title": "Intro"}]))
    )


def _clip(
    clip_id: str,
    asset: dict[str, str],
    times: tuple[float, float, float],
    transition: dict[str, object] | None,
) -> dict[str, object]:
    """A picture clip; `times` is its in_s, out_s and at_s."""
    in_s, out_s, at_s = times
    return {
        "id": clip_id,
        "asset": asset,
        "in_s": in_s,
        "out_s": out_s,
        "at_s": at_s,
        "motion": "static",
        "transition_out": transition,
    }
