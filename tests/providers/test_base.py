from collections.abc import Callable
from dataclasses import FrozenInstanceError, fields
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import BaseModel

from brstudio.providers.base import (
    Critic,
    CriticRequest,
    ImageRequest,
    Message,
    SoundRequest,
    SpeechRequest,
    StructuredResult,
    TextLLM,
    TextRequest,
    TextResult,
    VideoRequest,
)
from brstudio.providers.calls import CallReceipt, CallResult

RECEIPT = CallReceipt("a" * 64, cached=True, cost_usd=Decimal(0), cost_source=None, call_id=None)


class Verdict(BaseModel):
    passed: bool


class EchoModel:
    """Satisfies TextLLM and Critic; mypy checks the protocol signatures below."""

    async def generate(self, request: TextRequest) -> TextResult:
        return TextResult(request.messages[-1].content, RECEIPT)

    async def generate_structured[T: BaseModel](
        self, request: TextRequest, schema: type[T]
    ) -> StructuredResult[T]:
        return StructuredResult(schema.model_validate_json(request.messages[-1].content), RECEIPT)

    async def critique[T: BaseModel](
        self, request: CriticRequest, schema: type[T]
    ) -> StructuredResult[T]:
        return StructuredResult(schema.model_validate_json(request.subject), RECEIPT)


async def test_text_llm_protocol_returns_validated_structured_output() -> None:
    llm: TextLLM = EchoModel()
    request = TextRequest("script_writer", (Message("user", '{"passed": true}'),))

    result = await llm.generate_structured(request, Verdict)

    assert result.value == Verdict(passed=True)


async def test_critic_protocol_grades_into_the_requested_schema() -> None:
    critic: Critic = EchoModel()

    result = await critic.critique(
        CriticRequest("critic", rubric="Is it true?", subject='{"passed": false}'), Verdict
    )

    assert result.value.passed is False


@pytest.mark.parametrize(
    ("build", "problem"),
    [
        (lambda: TextRequest("m", ()), "at least one message"),
        (lambda: SpeechRequest("m", "  ", voice_id="v"), "text to speak"),
        (lambda: SpeechRequest("m", "Ice.", voice_id="v", seed=-1), "seed"),
        (lambda: SpeechRequest("m", "Ice.", voice_id="v", seed=2**32), "seed"),
        (lambda: SoundRequest("m", "rain", duration_s=0), "positive duration"),
        (lambda: ImageRequest("m", "rings", width=0, height=1080), "positive size"),
        (lambda: VideoRequest("m", "rings", duration_s=-1, keyframe=Path("k.png")), "duration"),
        (lambda: CriticRequest("m", rubric=" ", subject="text"), "a rubric"),
        (lambda: CriticRequest("m", rubric="Is it true?", subject=" "), "something to grade"),
        (lambda: CriticRequest("m", "Is it true?", "t", max_output_tokens=0), "output cap"),
    ],
)
def test_capability_requests_reject_impossible_values(
    build: Callable[[], object], problem: str
) -> None:
    with pytest.raises(ValueError, match=problem):
        build()


def test_capability_requests_are_immutable() -> None:
    request = TextRequest("m", (Message("user", "hi"),))

    with pytest.raises(FrozenInstanceError):
        request.model_key = "other"  # type: ignore[misc]


def test_call_result_carries_its_receipt() -> None:
    result = CallResult({"big": "payload"}, RECEIPT)

    assert (result.response, result.receipt.cached) == ({"big": "payload"}, True)


def test_critic_request_carries_only_the_rubric_and_the_artifact() -> None:
    # Red line 6: a critic sees the rubric and the work, never the generator's reasoning.
    names = {f.name for f in fields(CriticRequest)}

    assert names == {
        "model_key",
        "rubric",
        "subject",
        "images",
        "production_id",
        "max_output_tokens",
    }


def test_critic_request_may_grade_images_alone() -> None:
    request = CriticRequest("m", rubric="Is the frame sharp?", subject="", images=(Path("f.png"),))

    assert request.images == (Path("f.png"),)
