"""Script stage v0 (stage 3): OpenAI structured output into a Script, with a schema-only gate."""

from pathlib import Path

import pytest

from brstudio.contracts.brand import BrandBible
from brstudio.contracts.samples import load_sample
from brstudio.contracts.script import Script
from brstudio.providers.fakes import FakeProviders
from brstudio.stages import script
from brstudio.stages.base import Upstream
from brstudio.stages.prompts import load_prompt
from tests.stages.conftest import MakeContext

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "prompts" / "script"


def test_script_inputs_derive_the_target_from_the_production_and_brand_bible(
    make_context: MakeContext, brand: BrandBible
) -> None:
    inputs = script.inputs(make_context(), Upstream())

    assert (inputs.topic, inputs.target_words, inputs.target_seconds) == (
        "What if Earth had rings",
        round(1.5 * brand.pacing.words_per_minute),
        90,
    )


async def test_script_run_returns_the_script_the_text_model_wrote(
    make_context: MakeContext,
) -> None:
    ctx = make_context()

    result = await script.run(ctx, script.inputs(ctx, Upstream()))

    assert result == load_sample(Script)


async def test_script_run_asks_the_text_model_for_the_topic_at_the_target_length(
    make_context: MakeContext, fakes: FakeProviders
) -> None:
    ctx = make_context()

    await script.run(ctx, script.inputs(ctx, Upstream()))

    [request] = fakes.text.requests
    prompt = request.messages[-1].content
    assert (request.model_key, request.production_id) == (script.MODEL_KEY, 7)
    assert "<topic>\nWhat if Earth had rings\n</topic>" in prompt
    assert "about 225 words" in prompt


async def test_script_run_makes_the_same_request_for_the_same_inputs(
    make_context: MakeContext, fakes: FakeProviders
) -> None:
    ctx = make_context()

    await script.run(ctx, script.inputs(ctx, Upstream()))
    await script.run(ctx, script.inputs(ctx, Upstream()))

    first, second = fakes.text.requests
    assert first == second


async def test_script_run_puts_the_last_gate_feedback_in_a_retry_prompt(
    make_context: MakeContext, fakes: FakeProviders
) -> None:
    ctx = make_context(attempt=2, feedback=("The hook lands too late; open on the rings.",))

    await script.run(ctx, script.inputs(ctx, Upstream()))

    prompt = fakes.text.requests[0].messages[-1].content
    assert "- The hook lands too late; open on the rings." in prompt


async def test_script_run_leaves_feedback_out_of_a_first_attempt(
    make_context: MakeContext, fakes: FakeProviders
) -> None:
    ctx = make_context(feedback=("stale note",))

    await script.run(ctx, script.inputs(ctx, Upstream()))

    assert "stale note" not in fakes.text.requests[0].messages[-1].content


async def test_script_gate_passes_a_valid_script(make_context: MakeContext) -> None:
    result = await script.gate(make_context(), load_sample(Script))

    assert (result.passed, dict(result.scores)) == (True, {"schema_valid": 1.0})


@pytest.mark.parametrize(
    ("fixture", "attempt", "feedback"),
    [
        pytest.param("script.v1.rings.txt", 1, (), id="first-attempt"),
        pytest.param(
            "script.v1.rings-retry.txt",
            2,
            ("The hook lands too late; open on the rings.", "Chapter 2 runs long."),
            id="retry",
        ),
    ],
)
def test_script_prompt_v1_renders_as_its_fixture(
    make_context: MakeContext, fixture: str, attempt: int, feedback: tuple[str, ...]
) -> None:
    ctx = make_context(attempt=attempt, feedback=feedback)

    text = script.render_prompt(ctx, script.inputs(ctx, Upstream()))

    assert text == (FIXTURES / fixture).read_text(encoding="utf-8")


def test_script_prompt_is_a_generator_prompt_for_a_script() -> None:
    prompt = load_prompt(script.PROMPT)

    assert (prompt.output_schema, prompt.model_role.value) == ("script", "generator")
