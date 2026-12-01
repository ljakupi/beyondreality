"""The Anthropic smoke step and checks, shared by the live test and the test replaying it."""

import base64
from pathlib import Path
from typing import Final

from brstudio.contracts.gate import GateResult
from brstudio.db.models import CostSource
from brstudio.providers.anthropic.critic import AnthropicCritic
from brstudio.providers.base import CriticRequest, StructuredResult

CASSETTE: Final = "critique_image.json"
MODEL_KEY: Final = "anthropic_critic"
EFFORT: Final = "low"
# One transparent pixel: the cheapest image there is.
PNG: Final = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
)
RUBRIC: Final = (
    "You grade a documentary keyframe and its caption. Score caption_accuracy (does the caption "
    "state facts correctly?) and image_match (does the image show what the caption says?) from "
    "0 to 1. Pass only if both are at least 0.7. When it fails, give feedback that names the "
    "problem and the fix."
)
SUBJECT: Final = "Caption: Saturn's rings are made of solid rock."


async def run(
    critic: AnthropicCritic, production_id: int, workdir: Path
) -> StructuredResult[GateResult]:
    """One critique of a wrong caption and an empty image."""
    frame = workdir / "frame.png"
    frame.write_bytes(PNG)
    request = CriticRequest(
        MODEL_KEY,
        RUBRIC,
        SUBJECT,
        images=(frame,),
        production_id=production_id,
        max_output_tokens=4000,
    )
    return await critic.critique(request, GateResult)


def check(result: StructuredResult[GateResult]) -> None:
    """What every smoke run must show."""
    gate = result.value
    assert not gate.passed  # the caption is wrong and the image shows nothing
    assert gate.scores
    assert gate.feedback
    assert result.receipt.cost_source is CostSource.REPORTED
