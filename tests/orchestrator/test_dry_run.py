"""`estimate_run`: the pipeline rehearsed on priced fakes, with nothing kept."""

import shutil
from collections.abc import Callable
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from brstudio.brand.bible import load_brand_bible
from brstudio.config.gates import load_gates
from brstudio.config.models import ModelRegistry, Provider, load_models
from brstudio.contracts.brand import BrandBible
from brstudio.contracts.samples import load_sample
from brstudio.contracts.storyboard import Storyboard
from brstudio.db.models import ArtifactRecord, Asset, Production
from brstudio.hashing import sha256_file
from brstudio.orchestrator.dry_run import estimate_run
from brstudio.orchestrator.run import PIPELINE, PipelineConfig, run_production, stages_through
from brstudio.providers.estimates import Capability
from brstudio.providers.fakes import FakeProviders
from brstudio.stages import script
from brstudio.stages.stills import recurring_subjects
from brstudio.store.productions import NewProduction
from tests.orchestrator.conftest import REPO, MakeSetup
from tests.stages.conftest import FLAT, FLAT_LOOK, REFERENCE_IMAGE

pytestmark = pytest.mark.integration

RINGS = NewProduction("What if Earth had rings", 1.5)
FOLDER = "0001-what-if-earth-had-rings"
STAGES = tuple(stage.name for stage in PIPELINE)


VOICE_ID = "Br4ndNarr4torV01ce00"  # 20 characters, like a chosen ElevenLabs voice


def _with_voices(bible: BrandBible, primary: str, backup: str) -> BrandBible:
    """The shipped brand bible with the given voice ids, whatever the shipped file holds."""
    narrator = bible.narrator
    voices = {
        "primary": narrator.primary.model_copy(update={"voice_id": primary}),
        "backup": narrator.backup.model_copy(update={"voice_id": backup}),
    }
    return bible.model_copy(update={"narrator": narrator.model_copy(update=voices)})


def _with_chosen_voices(bible: BrandBible) -> BrandBible:
    """The shipped brand bible with real-looking voice ids, as a live run needs."""
    return _with_voices(bible, VOICE_ID, VOICE_ID)


def _config(library_root: Path, bible: BrandBible) -> PipelineConfig:
    return PipelineConfig(
        library_root, bible, load_gates(), load_models(), brand_dir=REPO / "brand"
    )


SHIPPED = load_brand_bible(REPO / "brand" / "brand_bible.yaml")


@pytest.fixture
def config(library_root: Path) -> PipelineConfig:
    return _config(library_root, _with_chosen_voices(SHIPPED))


async def _counts(sessions: async_sessionmaker[AsyncSession]) -> tuple[int, int, int]:
    async with sessions() as session:
        counts = [
            await session.scalar(select(func.count()).select_from(model))
            for model in (Production, ArtifactRecord, Asset)
        ]
    return counts[0] or 0, counts[1] or 0, counts[2] or 0


def _hashes(folder: Path) -> dict[str, str]:
    """Every file under `folder` with its SHA-256, to show a rehearsal left it as it was."""
    return {
        path.relative_to(folder).as_posix(): sha256_file(path)
        for path in sorted(folder.rglob("*"))
        if path.is_file()
    }


async def test_estimate_run_plans_a_priced_call_for_each_capability_a_new_run_uses(
    engine: AsyncEngine, config: PipelineConfig
) -> None:
    estimate = await estimate_run(engine, config, RINGS)

    capabilities = {call.capability for call in estimate.plan.calls}
    assert capabilities >= {
        Capability.TEXT,
        Capability.SPEECH,
        Capability.ALIGNER,
        Capability.MUSIC,
        Capability.IMAGE,
        Capability.VIDEO,
    }
    assert {line.provider for line in estimate.plan.lines()} >= {
        Provider.OPENAI,
        Provider.ELEVENLABS,
        Provider.HIGGSFIELD,
    }
    assert all(call.estimate_usd > 0 and not call.cached for call in estimate.plan.calls)
    assert estimate.plan.total_usd > 0
    assert estimate.stages_to_run == STAGES


async def test_estimate_run_plans_keyframes_and_clips_on_the_shipped_visual_models(
    engine: AsyncEngine, config: PipelineConfig
) -> None:
    estimate = await estimate_run(engine, config, replace(RINGS, target_minutes=0.5))

    models = {
        call.capability: call.model
        for call in estimate.plan.calls
        if call.capability in {Capability.IMAGE, Capability.VIDEO}
    }
    look = SHIPPED.looks[SHIPPED.default_look]
    assert models == {
        Capability.IMAGE: config.registry.get(look.image_model).model_id,
        Capability.VIDEO: config.registry.get(look.video_model).model_id,
    }
    assert estimate.plan.problems() == ()


async def test_estimate_run_prices_the_looks_image_and_video_models(
    engine: AsyncEngine, library_root: Path, tmp_path: Path
) -> None:
    brand_dir = tmp_path / "brand"
    (brand_dir / "looks" / FLAT).mkdir(parents=True)
    shutil.copy(REFERENCE_IMAGE, brand_dir / "looks" / FLAT / "style.png")
    bible = SHIPPED.model_copy(update={"looks": {**SHIPPED.looks, FLAT: FLAT_LOOK}})
    config = replace(_config(library_root, bible), brand_dir=brand_dir)
    # The fake storyboard's shots run 3 s; Seedance starts at 4 s. Only its price matters here.
    seedance = config.registry.get("higgsfield_video_seedance")
    limits = seedance.limits.model_copy(update={"min_clip_s": 3.0})
    entries = {
        **config.registry.models,
        "higgsfield_video_seedance": seedance.model_copy(update={"limits": limits}),
    }
    config = replace(config, registry=config.registry.model_copy(update={"models": entries}))

    estimate = await estimate_run(
        engine, config, replace(RINGS, target_minutes=0.5, look=FLAT), stages_through("visuals")
    )

    models = {
        call.capability: call.model
        for call in estimate.plan.calls
        if call.capability in {Capability.IMAGE, Capability.VIDEO}
    }
    assert models == {
        Capability.IMAGE: config.registry.get("higgsfield_image_references").model_id,
        Capability.VIDEO: config.registry.get("higgsfield_video_seedance").model_id,
    }


async def test_estimate_run_stopped_after_keyframes_plans_no_clips(
    engine: AsyncEngine, config: PipelineConfig
) -> None:
    estimate = await estimate_run(
        engine, replace(config, stages=stages_through("keyframes")), RINGS
    )

    capabilities = {call.capability for call in estimate.plan.calls}
    assert (Capability.IMAGE in capabilities, Capability.VIDEO in capabilities) == (True, False)
    assert estimate.stages_to_run == ("script", "storyboard", "keyframes")


async def test_estimate_run_prices_no_reference_still_for_a_subject_that_needs_none(
    engine: AsyncEngine, config: PipelineConfig
) -> None:
    # The painterly look's image model takes reference images, and the fake storyboard's ring is
    # in three shots; but a ring is an object its words hold, so its note asks for no reference
    # still and only the shots' own stills are priced (#172).
    painterly = replace(RINGS, look="painterly-matte")

    estimate = await estimate_run(engine, config, painterly, stages_through("keyframes"))

    board = load_sample(Storyboard)
    images = [call for call in estimate.plan.calls if call.capability is Capability.IMAGE]
    assert recurring_subjects(board) == ()
    assert len(images) == len(board.shots)
    assert all(call.estimate_usd > 0 for call in images)


async def test_estimate_run_keeps_no_rows_and_no_files(
    engine: AsyncEngine, sessions: async_sessionmaker[AsyncSession], config: PipelineConfig
) -> None:
    await estimate_run(engine, config, RINGS)

    library_root = config.library_root
    assert await _counts(sessions) == (0, 0, 0)
    assert not (library_root / FOLDER).exists()
    assert not any((library_root / ".scratch").iterdir())
    assert not (library_root / "_cache").exists()


async def test_estimate_run_of_a_finished_production_plans_nothing(
    engine: AsyncEngine,
    sessions: async_sessionmaker[AsyncSession],
    config: PipelineConfig,
    make_setup: MakeSetup,
    new_fakes: Callable[[], FakeProviders],
) -> None:
    await run_production(make_setup(new_fakes()), RINGS)
    before = await _counts(sessions)
    folder = config.library_root / FOLDER
    files = _hashes(folder)

    estimate = await estimate_run(engine, config, RINGS)

    assert (estimate.plan.calls, estimate.plan.total_usd) == ([], Decimal(0))
    assert estimate.stages_to_run == ()
    assert not estimate.report.created
    assert await _counts(sessions) == before
    assert _hashes(folder) == files


async def test_estimate_run_plans_only_the_stages_a_production_has_not_saved(
    engine: AsyncEngine,
    config: PipelineConfig,
    make_setup: MakeSetup,
    new_fakes: Callable[[], FakeProviders],
) -> None:
    await run_production(make_setup(new_fakes()), RINGS, stages=(script.STAGE,))
    folder = config.library_root / FOLDER
    files = _hashes(folder)

    estimate = await estimate_run(engine, config, RINGS)

    assert estimate.stages_to_run == STAGES[1:]
    assert estimate.plan.total_usd > 0
    assert _hashes(folder) == files  # the rehearsal wrote beside the links, never through them


async def test_estimate_run_lists_the_placeholder_voice_a_live_run_would_stop_at(
    engine: AsyncEngine, library_root: Path
) -> None:
    placeholders = _with_voices(SHIPPED, "placeholder-primary", "placeholder-backup")

    estimate = await estimate_run(engine, _config(library_root, placeholders), RINGS)

    assert any("placeholder-primary" in problem for problem in estimate.plan.problems())
    assert Capability.SPEECH not in {call.capability for call in estimate.plan.calls}


def _speech_ignoring_speed(registry: ModelRegistry) -> ModelRegistry:
    """The shipped models with a speech model that ignores voice speed, as Eleven v4 does."""
    tts = registry.get("elevenlabs_tts")
    limits = tts.limits.model_copy(update={"min_speed": None, "max_speed": None})
    speech = tts.model_copy(update={"model_id": "eleven_v4", "limits": limits})
    return registry.model_copy(update={"models": {**registry.models, "elevenlabs_tts": speech}})


async def test_estimate_run_lists_a_retime_the_speech_model_would_ignore(
    engine: AsyncEngine, config: PipelineConfig
) -> None:
    ignoring = replace(config, registry=_speech_ignoring_speed(config.registry))

    estimate = await estimate_run(engine, ignoring, RINGS)

    # The fakes' first take is off the storyboard, so the retry asks for another speed (#121).
    assert any("doesn't apply voice speed" in problem for problem in estimate.plan.problems())
