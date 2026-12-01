"""`run_production` and the stage runner, on fake providers and a real database."""

import json
from collections.abc import Callable
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from brstudio.config.gates import Autonomy, GatesConfig, StageGate
from brstudio.contracts.gate import GateResult
from brstudio.contracts.samples import load_sample
from brstudio.contracts.script import Script
from brstudio.contracts.storyboard import Storyboard
from brstudio.db.models import ArtifactRecord, Production
from brstudio.errors import GatesConfigError, LibraryIntegrityError, StageGateError
from brstudio.hashing import sha256_file
from brstudio.orchestrator.run import PIPELINE, run_production
from brstudio.orchestrator.runner import RunSetup
from brstudio.providers.fakes import FakeProviders
from brstudio.stages import script
from brstudio.stages.base import StageContext, StageSpec, schema_gate
from brstudio.store.productions import NewProduction
from tests.orchestrator.conftest import MakeSetup

pytestmark = pytest.mark.integration

RINGS = NewProduction("What if Earth had rings", 1.5)
FOLDER = "0001-what-if-earth-had-rings"


async def _artifact_rows(
    sessions: async_sessionmaker[AsyncSession],
) -> list[tuple[str, int, str, str]]:
    async with sessions() as session:
        rows = await session.scalars(select(ArtifactRecord).order_by(ArtifactRecord.id))
        return [(r.kind, r.version, r.path, r.sha256) for r in rows]


def test_pipeline_runs_the_script_then_the_storyboard() -> None:
    assert [stage.name for stage in PIPELINE] == ["script", "storyboard"]


async def test_run_production_saves_the_script_with_its_artifact_row(
    make_setup: MakeSetup,
    new_fakes: Callable[[], FakeProviders],
    sessions: async_sessionmaker[AsyncSession],
    library_root: Path,
) -> None:
    report = await run_production(make_setup(new_fakes()), RINGS, stages=(script.STAGE,))

    path = library_root / FOLDER / "script" / "script.v1.json"
    assert Script.model_validate_json(path.read_bytes()) == load_sample(Script)
    assert await _artifact_rows(sessions) == [
        ("script", 1, "script/script.v1.json", sha256_file(path))
    ]
    assert (report.created, report.outcomes[0].reused) == (True, False)


async def test_run_production_costs_nothing_on_fake_providers(
    make_setup: MakeSetup, new_fakes: Callable[[], FakeProviders]
) -> None:
    report = await run_production(make_setup(new_fakes()), RINGS)

    assert (report.run_calls, report.run_cost_usd, report.after.total_usd) == (
        0,
        Decimal(0),
        Decimal(0),
    )


async def test_run_production_twice_makes_no_provider_requests_the_second_time(
    make_setup: MakeSetup,
    new_fakes: Callable[[], FakeProviders],
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    first = new_fakes()
    await run_production(make_setup(first), RINGS)
    second = new_fakes()

    report = await run_production(make_setup(second), RINGS)

    assert len(first.text.requests) == len(PIPELINE)
    assert second.text.requests == []
    assert (report.created, report.outcomes[0].reused, report.outcomes[0].version) == (
        False,
        True,
        1,
    )
    assert [row[:2] for row in await _artifact_rows(sessions)] == [
        (stage.output.kind, 1) for stage in PIPELINE
    ]


async def test_run_production_refuses_a_saved_artifact_whose_file_changed(
    make_setup: MakeSetup, new_fakes: Callable[[], FakeProviders], library_root: Path
) -> None:
    await run_production(make_setup(new_fakes()), RINGS)
    path = library_root / FOLDER / "script" / "script.v1.json"
    path.write_text(json.dumps({"changed": True}), encoding="utf-8")

    with pytest.raises(LibraryIntegrityError, match="SHA-256"):
        await run_production(make_setup(new_fakes()), RINGS)


async def test_run_production_stops_at_a_failed_gate_and_saves_nothing(
    make_setup: MakeSetup,
    new_fakes: Callable[[], FakeProviders],
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    async def failing(ctx: StageContext, artifact: Script) -> GateResult:
        return GateResult(
            schema_version="1.0",
            passed=False,
            scores={"length": 0.2},
            feedback=("Too short: write about 225 words.",),
            escalate=False,
        )

    stage = replace(script.STAGE, gate=failing)

    with pytest.raises(StageGateError, match="Too short") as caught:
        await run_production(make_setup(new_fakes()), RINGS, stages=(stage,))

    assert (caught.value.stage, caught.value.escalate) == ("script", False)
    assert await _artifact_rows(sessions) == []


async def test_run_production_refuses_an_l0_stage_before_running_it(
    make_setup: MakeSetup, new_fakes: Callable[[], FakeProviders]
) -> None:
    fakes = new_fakes()
    setup = make_setup(fakes)
    human = GatesConfig(stages={"script": StageGate(autonomy=Autonomy.L0, max_attempts=1)})

    with pytest.raises(StageGateError, match="human approval") as caught:
        await run_production(replace(setup, gates=human), RINGS, stages=(script.STAGE,))

    assert caught.value.escalate
    assert fakes.text.requests == []


async def test_run_production_passes_the_script_to_a_later_stage(
    make_setup: MakeSetup, new_fakes: Callable[[], FakeProviders]
) -> None:
    seen: list[str] = []

    async def run(ctx: StageContext, given: Script) -> Storyboard:
        seen.append(given.title)
        return load_sample(Storyboard)

    async def gate(ctx: StageContext, artifact: Storyboard) -> GateResult:
        return schema_gate(artifact)

    later = StageSpec(
        name="storyboard",
        output=Storyboard,
        inputs=lambda ctx, upstream: upstream.require(Script),
        run=run,
        gate=gate,
    )
    setup = make_setup(new_fakes())
    gates = GatesConfig(stages={**setup.gates.stages, "storyboard": setup.gates.stage("script")})

    await run_production(replace(setup, gates=gates), RINGS, stages=(script.STAGE, later))

    assert seen == ["What if Earth had rings"]


async def test_run_production_refuses_to_reuse_a_saved_artifact_of_an_l0_stage(
    make_setup: MakeSetup, new_fakes: Callable[[], FakeProviders]
) -> None:
    setup = make_setup(new_fakes())
    await run_production(setup, RINGS, stages=(script.STAGE,))
    human = GatesConfig(stages={"script": StageGate(autonomy=Autonomy.L0, max_attempts=1)})

    with pytest.raises(StageGateError, match="human approval"):
        await run_production(replace(setup, gates=human), RINGS, stages=(script.STAGE,))


async def test_run_production_checks_every_stage_has_a_gate_entry_before_starting(
    make_setup: MakeSetup,
    new_fakes: Callable[[], FakeProviders],
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    unknown = replace(script.STAGE, name="unknown")

    with pytest.raises(GatesConfigError, match="unknown"):
        await run_production(make_setup(new_fakes()), RINGS, stages=(unknown,))

    async with sessions() as session:
        assert (await session.scalars(select(Production))).all() == []


def _verdict(*, passed: bool, escalate: bool = False) -> GateResult:
    return GateResult(
        schema_version="1.0",
        passed=passed,
        scores={"length": 1.0 if passed else 0.2},
        feedback=() if passed else ("Too short: write about 225 words.",),
        escalate=escalate,
    )


def _recording_stage(
    seen: list[StageContext], *, passes_on: int | None, escalate: bool = False
) -> StageSpec[None, Script]:
    """A script stage that records each attempt's context and passes from `passes_on` on."""

    async def run(ctx: StageContext, inputs: None) -> Script:
        seen.append(ctx)
        return load_sample(Script)

    async def gate(ctx: StageContext, artifact: Script) -> GateResult:
        passed = passes_on is not None and ctx.attempt >= passes_on
        return _verdict(passed=passed, escalate=escalate and not passed)

    return StageSpec(
        name="script", output=Script, inputs=lambda ctx, upstream: None, run=run, gate=gate
    )


def _gates(setup: RunSetup, max_attempts: int) -> RunSetup:
    entry = StageGate(autonomy=Autonomy.L2, max_attempts=max_attempts)
    return replace(setup, gates=GatesConfig(stages={"script": entry}))


async def test_run_production_retries_a_failed_gate_once_with_its_feedback(
    make_setup: MakeSetup,
    new_fakes: Callable[[], FakeProviders],
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    seen: list[StageContext] = []
    stage = _recording_stage(seen, passes_on=2)

    await run_production(_gates(make_setup(new_fakes()), 3), RINGS, stages=(stage,))

    first, second = seen
    assert (first.attempt, first.feedback, first.previous) == (1, (), None)
    assert (second.attempt, second.feedback, second.previous) == (
        2,
        ("Too short: write about 225 words.",),
        load_sample(Script),
    )
    assert [row[:2] for row in await _artifact_rows(sessions)] == [("script", 1)]


async def test_run_production_stops_after_one_retry_until_m5(
    make_setup: MakeSetup, new_fakes: Callable[[], FakeProviders]
) -> None:
    seen: list[StageContext] = []

    with pytest.raises(StageGateError, match="Too short"):
        await run_production(
            _gates(make_setup(new_fakes()), 3),
            RINGS,
            stages=(_recording_stage(seen, passes_on=None),),
        )

    assert [ctx.attempt for ctx in seen] == [1, 2]


async def test_run_production_doesnt_retry_a_stage_with_one_attempt(
    make_setup: MakeSetup, new_fakes: Callable[[], FakeProviders]
) -> None:
    seen: list[StageContext] = []

    with pytest.raises(StageGateError):
        await run_production(
            _gates(make_setup(new_fakes()), 1),
            RINGS,
            stages=(_recording_stage(seen, passes_on=2),),
        )

    assert len(seen) == 1


async def test_run_production_doesnt_retry_a_gate_that_escalates(
    make_setup: MakeSetup, new_fakes: Callable[[], FakeProviders]
) -> None:
    seen: list[StageContext] = []

    with pytest.raises(StageGateError) as caught:
        await run_production(
            _gates(make_setup(new_fakes()), 3),
            RINGS,
            stages=(_recording_stage(seen, passes_on=2, escalate=True),),
        )

    assert (len(seen), caught.value.escalate) == (1, True)
