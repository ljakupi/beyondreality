"""The stage building blocks: upstream artifacts, the stage spec and the schema gate."""

import pytest

from brstudio.contracts.base import FileRef
from brstudio.contracts.gate import GateResult
from brstudio.contracts.samples import load_sample
from brstudio.contracts.script import Script
from brstudio.contracts.storyboard import Storyboard
from brstudio.errors import StageInputError
from brstudio.hashing import sha256_hex
from brstudio.stages.base import DerivedFile, StageContext, StageSpec, Upstream, schema_gate
from tests.stages.conftest import FLAT, FLAT_LOOK, MakeContext


def test_upstream_require_returns_an_artifact_an_earlier_stage_made() -> None:
    upstream = Upstream().adding(load_sample(Script))

    assert upstream.require(Script) == load_sample(Script)


def test_upstream_require_names_the_kind_no_stage_made() -> None:
    with pytest.raises(StageInputError, match="no storyboard"):
        Upstream().adding(load_sample(Script)).require(Storyboard)


def test_upstream_adding_leaves_the_original_unchanged() -> None:
    upstream = Upstream()

    upstream.adding(load_sample(Script))

    with pytest.raises(StageInputError):
        upstream.require(Script)


def test_schema_gate_passes_a_valid_artifact() -> None:
    result = schema_gate(load_sample(Script))

    assert (result.passed, dict(result.scores), result.feedback) == (
        True,
        {"schema_valid": 1.0},
        (),
    )


def test_schema_gate_fails_an_invalid_artifact_with_the_problems() -> None:
    broken = Script.model_construct(schema_version="1.0", title=" ", hook=(), chapters=())

    result = schema_gate(broken)

    assert (result.passed, result.escalate) == (False, False)
    assert any(note.startswith("schema: title") for note in result.feedback)


async def test_stage_spec_attempt_runs_then_gates_what_the_stage_made(
    make_context: MakeContext,
) -> None:
    seen: list[str] = []

    async def run(ctx: StageContext, topic: str) -> Script:
        seen.append(topic)
        return load_sample(Script)

    async def gate(ctx: StageContext, artifact: Script) -> GateResult:
        return schema_gate(artifact)

    spec = StageSpec(
        name="script",
        output=Script,
        inputs=lambda ctx, upstream: ctx.production.title,
        run=run,
        gate=gate,
    )

    attempt = await spec.attempt(make_context())

    assert (seen, attempt.artifact, attempt.gate.passed) == (
        ["What if Earth had rings"],
        load_sample(Script),
        True,
    )


def test_derived_file_refers_to_itself_by_name_and_hash() -> None:
    derived = DerivedFile("audio/align-hook.json", b"{}")

    assert derived.ref == FileRef(path="audio/align-hook.json", sha256=sha256_hex(b"{}"))


def test_stage_context_look_is_the_bibles_default_for_a_production_without_one(
    make_context: MakeContext,
) -> None:
    ctx = make_context()

    default = ctx.brand.default_look
    assert (ctx.look_name, ctx.look) == (default, ctx.brand.looks[default])


def test_stage_context_look_is_the_productions_own(make_context: MakeContext) -> None:
    ctx = make_context(look=FLAT)

    assert (ctx.look_name, ctx.look) == (FLAT, FLAT_LOOK)


def test_stage_context_look_refuses_a_look_the_bible_lacks_naming_the_known_ones(
    make_context: MakeContext,
) -> None:
    ctx = make_context(look="gone-look")

    with pytest.raises(StageInputError, match=", ".join(sorted(ctx.brand.looks))):
        _ = ctx.look
