"""The Anthropic live smoke test: one real critique of text and an image, capped at $0.50.

Run it only on request (it costs money, about $0.05):

    uv run pytest -m live --budget-usd 0.5 tests/providers/anthropic/test_live.py

It needs the key in the Keychain (`uv run br secrets set anthropic`) and Postgres. Its call is
recorded in the run's smoke production (`tests/live_ledger.py`), capped at --budget-usd for
the whole run; this test's own share is asserted under SMOKE_CAP_USD at the end. The call is
recorded into `tests/cassettes/anthropic/live/`.
"""

import base64
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from brstudio.config.models import Provider, load_models
from brstudio.config.secrets import SecretStore
from brstudio.config.settings import Settings
from brstudio.contracts.gate import GateResult
from brstudio.db.models import CostSource
from brstudio.providers.anthropic.critic import AnthropicConfig, AnthropicCritic
from brstudio.providers.base import CriticRequest
from brstudio.providers.cache import ResponseCache
from brstudio.providers.clock import SystemClock
from brstudio.providers.pipeline import CallPipeline
from brstudio.providers.retry import RetryingSender
from tests.live_ledger import LiveLedger
from tests.providers.cassettes import recording_vcr

pytestmark = pytest.mark.live

SMOKE_CAP_USD = Decimal("0.50")
MODEL_KEY = "anthropic_critic"
CASSETTE = "critique_image.json"
RECORD = recording_vcr("anthropic")
# One transparent pixel: the cheapest image there is.
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
)
RUBRIC = (
    "You grade a documentary keyframe and its caption. Score caption_accuracy (does the caption "
    "state facts correctly?) and image_match (does the image show what the caption says?) from "
    "0 to 1. Pass only if both are at least 0.7. When it fails, give feedback that names the "
    "problem and the fix."
)
SUBJECT = "Caption: Saturn's rings are made of solid rock."


async def test_live_anthropic_critique_with_an_image(
    tmp_path: Path, live_ledger: LiveLedger, live_secrets: SecretStore
) -> None:
    before = await live_ledger.spent()
    clock = SystemClock()
    pipeline = CallPipeline(
        cache=ResponseCache(tmp_path / "_cache"), ledger=live_ledger.ledger, clock=clock
    )
    frame = tmp_path / "frame.png"
    frame.write_bytes(PNG)
    request = CriticRequest(
        MODEL_KEY,
        RUBRIC,
        SUBJECT,
        images=(frame,),
        production_id=live_ledger.production_id,
        max_output_tokens=4000,
    )

    with RECORD.use_cassette(CASSETTE):
        async with httpx.AsyncClient(timeout=httpx.Timeout(300.0)) as client:
            critic = AnthropicCritic(
                settings=Settings(offline=False, _env_file=None),
                secrets=live_secrets,
                pipeline=pipeline,
                sender=RetryingSender(client, provider=Provider.ANTHROPIC, clock=clock),
                config=AnthropicConfig(registry=load_models(), effort="low"),
            )
            result = await critic.critique(request, GateResult)

    gate = result.value
    assert not gate.passed  # the caption is wrong and the image shows nothing
    assert gate.scores
    assert gate.feedback
    assert result.receipt.cost_source is CostSource.REPORTED
    assert await live_ledger.spent() - before < SMOKE_CAP_USD
