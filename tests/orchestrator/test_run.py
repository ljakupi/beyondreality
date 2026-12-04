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
from brstudio.config.models import Provider, load_models
from brstudio.contracts.gate import GateResult
from brstudio.contracts.samples import load_sample
from brstudio.contracts.script import Script
from brstudio.contracts.storyboard import Storyboard
from brstudio.db.models import ArtifactRecord, Asset, Production, ProviderName
from brstudio.errors import GatesConfigError, LibraryIntegrityError, StageGateError
from brstudio.hashing import sha256_file
from brstudio.orchestrator.run import PIPELINE, run_production, stages_through
from brstudio.orchestrator.runner import RunSetup
from brstudio.providers.base import GeneratedMedia, SpeechRequest
from brstudio.providers.fakes import FakeProviders
from brstudio.providers.licences import LicenceTerms
from brstudio.stages import script
from brstudio.stages.base import (
    DerivedFile,
    Made,
    NamedMedia,
    StageContext,
    StageSpec,
    schema_gate,
)
from brstudio.store.productions import NewProduction
from tests.orchestrator.conftest import REPO, MakeSetup

pytestmark = pytest.mark.integration

RINGS = NewProduction("What if Earth had rings", 1.5)
FOLDER = "0001-what-if-earth-had-rings"


async def _artifact_rows(
    sessions: async_sessionmaker[AsyncSession],
) -> list[tuple[str, int, str, str]]:
    async with sessions() as session:
        rows = await session.scalars(select(ArtifactRecord).order_by(ArtifactRecord.id))
        return [(r.kind, r.version, r.path, r.sha256) for r in rows]


def test_pipeline_runs_each_m3_stage_in_order() -> None:
    assert [stage.name for stage in PIPELINE] == [
        "script",
        "storyboard",
        "keyframes",
        "narration",
        "visuals",
        "music",
        "edit_plan",
        "assembly",
    ]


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

    assert len(first.text.requests) == 2  # the script and the storyboard
    assert first.speech.requests
    assert first.aligner.requests
    assert (second.text.requests, second.speech.requests, second.aligner.requests) == ([], [], [])
    assert (report.created, report.outcomes[0].reused, report.outcomes[0].version) == (
        False,
        True,
        1,
    )
    assert [row[:2] for row in await _artifact_rows(sessions)] == [
        (stage.output.kind, 1) for stage in PIPELINE
    ]


async def test_run_production_stopped_after_keyframes_saves_stills_and_requests_no_clips(
    make_setup: MakeSetup,
    new_fakes: Callable[[], FakeProviders],
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    fakes = new_fakes()

    report = await run_production(make_setup(fakes), RINGS, stages_through("keyframes"))

    assert [o.stage for o in report.outcomes] == ["script", "storyboard", "keyframes"]
    assert (len(fakes.image.requests) > 0, fakes.video.requests, fakes.speech.requests) == (
        True,
        [],
        [],
    )
    assert [row[0] for row in await _artifact_rows(sessions)] == [
        "script",
        "storyboard",
        "keyframes",
    ]


async def test_run_production_after_keyframes_makes_the_clips_with_no_image_calls(
    make_setup: MakeSetup, new_fakes: Callable[[], FakeProviders]
) -> None:
    await run_production(make_setup(new_fakes()), RINGS, stages_through("keyframes"))
    rest = new_fakes()

    report = await run_production(make_setup(rest), RINGS)

    keyframes = next(o for o in report.outcomes if o.stage == "keyframes")
    assert keyframes.reused
    assert (rest.image.requests, len(rest.video.requests) > 0) == ([], True)


def test_stages_through_stops_after_the_named_stage() -> None:
    assert [stage.name for stage in stages_through("keyframes")] == [
        "script",
        "storyboard",
        "keyframes",
    ]


def test_stages_through_runs_every_stage_without_a_name() -> None:
    assert stages_through(None) == PIPELINE


def test_stages_through_refuses_an_unknown_stage_naming_the_stages() -> None:
    with pytest.raises(ValueError, match="no stage 'clips'; the stages are script, storyboard"):
        stages_through("clips")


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


TERMS = LicenceTerms(Provider.ELEVENLABS, "https://elevenlabs.io/terms", "2026-11", True)


async def _speech(fakes: FakeProviders, *, licensed: bool) -> GeneratedMedia:
    media = await fakes.speech.synthesize(SpeechRequest("elevenlabs_tts", "Look up.", "v1"))
    return replace(media, licence=TERMS) if licensed else media


def _media_stage(named: NamedMedia, *, passes: bool = True) -> StageSpec[None, Script]:
    """A script stage that also makes one media file, for the runner to register."""

    async def run(ctx: StageContext, inputs: None) -> Made[Script]:
        return Made(load_sample(Script), (named,))

    async def gate(ctx: StageContext, artifact: Script) -> GateResult:
        return _verdict(passed=passes)

    return StageSpec(
        name="script", output=Script, inputs=lambda ctx, upstream: None, run=run, gate=gate
    )


async def _asset_rows(
    sessions: async_sessionmaker[AsyncSession],
) -> list[tuple[str, str, ProviderName | None, str | None, bool]]:
    async with sessions() as session:
        rows = await session.scalars(select(Asset).order_by(Asset.id))
        return [(a.path, a.sha256, a.provider, a.model, a.licence_id is not None) for a in rows]


async def test_run_production_registers_a_stages_media_with_its_artifact(
    make_setup: MakeSetup,
    new_fakes: Callable[[], FakeProviders],
    sessions: async_sessionmaker[AsyncSession],
    library_root: Path,
) -> None:
    fakes = new_fakes()
    media = await _speech(fakes, licensed=True)
    named = NamedMedia("audio/narration-hook.wav", media, "elevenlabs_tts", prompt="Look up.")
    model_id = load_models().get("elevenlabs_tts").model_id

    await run_production(_gates(make_setup(fakes), 1), RINGS, stages=(_media_stage(named),))

    assert await _asset_rows(sessions) == [
        ("audio/narration-hook.wav", media.sha256, ProviderName.ELEVENLABS, model_id, True)
    ]
    assert sha256_file(library_root / FOLDER / "audio" / "narration-hook.wav") == media.sha256


async def test_run_production_records_no_maker_for_a_fakes_media(
    make_setup: MakeSetup,
    new_fakes: Callable[[], FakeProviders],
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    fakes = new_fakes()
    media = await _speech(fakes, licensed=False)
    named = NamedMedia("audio/narration-hook.wav", media, "elevenlabs_tts")

    await run_production(_gates(make_setup(fakes), 1), RINGS, stages=(_media_stage(named),))

    assert await _asset_rows(sessions) == [
        ("audio/narration-hook.wav", media.sha256, None, None, False)
    ]


async def test_run_production_registers_no_media_when_the_gate_fails(
    make_setup: MakeSetup,
    new_fakes: Callable[[], FakeProviders],
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    fakes = new_fakes()
    named = NamedMedia("audio/narration-hook.wav", await _speech(fakes, licensed=False), "k")
    stage = _media_stage(named, passes=False)

    with pytest.raises(StageGateError):
        await run_production(_gates(make_setup(fakes), 1), RINGS, stages=(stage,))

    assert await _asset_rows(sessions) == []


async def test_run_production_hands_a_retry_the_media_the_failed_attempt_made(
    make_setup: MakeSetup, new_fakes: Callable[[], FakeProviders]
) -> None:
    fakes = new_fakes()
    named = NamedMedia("audio/narration-hook.wav", await _speech(fakes, licensed=False), "k")
    seen: list[StageContext] = []

    async def run(ctx: StageContext, inputs: None) -> Made[Script]:
        seen.append(ctx)
        return Made(load_sample(Script), (named,))

    async def gate(ctx: StageContext, artifact: Script) -> GateResult:
        return _verdict(passed=ctx.attempt >= 2)

    stage = StageSpec(
        name="script", output=Script, inputs=lambda ctx, upstream: None, run=run, gate=gate
    )

    await run_production(_gates(make_setup(fakes), 2), RINGS, stages=(stage,))

    assert [ctx.previous_media for ctx in seen] == [(), (named,)]


@pytest.mark.parametrize("offline", [True, False])
async def test_run_production_tells_each_stage_whether_its_providers_are_fakes(
    make_setup: MakeSetup, new_fakes: Callable[[], FakeProviders], offline: bool
) -> None:
    seen: list[StageContext] = []

    async def run(ctx: StageContext, inputs: None) -> Script:
        seen.append(ctx)
        return load_sample(Script)

    stage = StageSpec(
        name="script",
        output=Script,
        inputs=lambda ctx, upstream: None,
        run=run,
        gate=script.gate,
    )
    setup = replace(make_setup(new_fakes()), offline=offline)

    await run_production(setup, RINGS, stages=(stage,))

    assert [ctx.offline for ctx in seen] == [offline]


def _derived_stage(derived: DerivedFile, *, passes: bool = True) -> StageSpec[None, Script]:
    """A script stage that also derives one file, for the runner to write."""

    async def run(ctx: StageContext, inputs: None) -> Made[Script]:
        return Made(load_sample(Script), files=(derived,))

    async def gate(ctx: StageContext, artifact: Script) -> GateResult:
        return _verdict(passed=passes)

    return StageSpec(
        name="script", output=Script, inputs=lambda ctx, upstream: None, run=run, gate=gate
    )


async def test_run_production_writes_the_files_a_stage_derived(
    make_setup: MakeSetup, new_fakes: Callable[[], FakeProviders], library_root: Path
) -> None:
    derived = DerivedFile("audio/align-hook-1a2b3c4d.json", b'{"words": []}\n')

    await run_production(
        _gates(make_setup(new_fakes()), 1), RINGS, stages=(_derived_stage(derived),)
    )

    assert (library_root / FOLDER / "audio" / "align-hook-1a2b3c4d.json").read_bytes() == (
        derived.data
    )


async def test_run_production_writes_no_derived_file_when_the_gate_fails(
    make_setup: MakeSetup, new_fakes: Callable[[], FakeProviders], library_root: Path
) -> None:
    derived = DerivedFile("audio/align-hook-1a2b3c4d.json", b'{"words": []}\n')
    stage = _derived_stage(derived, passes=False)

    with pytest.raises(StageGateError):
        await run_production(_gates(make_setup(new_fakes()), 1), RINGS, stages=(stage,))

    assert not (library_root / FOLDER / "audio" / "align-hook-1a2b3c4d.json").exists()


async def test_run_production_tells_each_stage_its_folder_and_the_brands(
    make_setup: MakeSetup, new_fakes: Callable[[], FakeProviders], library_root: Path
) -> None:
    seen: list[StageContext] = []

    async def run(ctx: StageContext, inputs: None) -> Script:
        seen.append(ctx)
        return load_sample(Script)

    stage = StageSpec(
        name="script", output=Script, inputs=lambda ctx, upstream: None, run=run, gate=script.gate
    )

    await run_production(make_setup(new_fakes()), RINGS, stages=(stage,))

    (ctx,) = seen
    assert ctx.production.folder == library_root / FOLDER
    assert ctx.brand_dir == REPO / "brand"
