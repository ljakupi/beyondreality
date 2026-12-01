"""The stage runner's scratch folders: where a stage writes a big file the runner moves on save."""

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest

from brstudio.config.gates import Autonomy, GatesConfig, StageGate
from brstudio.contracts.gate import GateResult
from brstudio.contracts.samples import load_sample
from brstudio.contracts.script import Script
from brstudio.errors import LibraryIntegrityError, StageGateError
from brstudio.hashing import sha256_hex
from brstudio.orchestrator.run import run_production
from brstudio.orchestrator.runner import SCRATCH_FOLDER, RunSetup
from brstudio.providers.fakes import FakeProviders
from brstudio.stages.base import Made, ScratchFile, StageContext, StageSpec
from brstudio.store.productions import NewProduction
from tests.orchestrator.conftest import MakeSetup

pytestmark = pytest.mark.integration

RINGS = NewProduction("What if Earth had rings", 1.5)
FOLDER = "0001-what-if-earth-had-rings"
NAME = "renders/master-1a2b3c4d.mp4"
DATA = b"not really an mp4"


def _setup(setup: RunSetup) -> RunSetup:
    entry = StageGate(autonomy=Autonomy.L2, max_attempts=1)
    return replace(setup, gates=GatesConfig(stages={"script": entry}))


def _verdict(*, passed: bool) -> GateResult:
    return GateResult(
        schema_version="1.0",
        passed=passed,
        scores={"ok": 1.0 if passed else 0.0},
        feedback=() if passed else ("The render is the wrong size.",),
        escalate=False,
    )


def _rendering_stage(
    seen: list[Path], *, passes: bool = True, sha256: str | None = None
) -> StageSpec[None, Script]:
    """A script stage that writes DATA into its scratch folder and asks for it to be moved."""

    async def run(ctx: StageContext, inputs: None) -> Made[Script]:
        assert ctx.scratch is not None
        seen.append(ctx.scratch)
        target = ctx.scratch / NAME
        target.parent.mkdir(parents=True)
        target.write_bytes(DATA)
        return Made(load_sample(Script), moves=(ScratchFile(NAME, sha256 or sha256_hex(DATA)),))

    async def gate(ctx: StageContext, artifact: Script) -> GateResult:
        assert ctx.scratch is not None
        assert (ctx.scratch / NAME).is_file()  # the gate can read what run left there
        return _verdict(passed=passes)

    return StageSpec(
        name="script", output=Script, inputs=lambda ctx, upstream: None, run=run, gate=gate
    )


async def test_run_production_moves_a_stages_scratch_file_into_the_production(
    make_setup: MakeSetup, new_fakes: Callable[[], FakeProviders], library_root: Path
) -> None:
    seen: list[Path] = []

    await run_production(_setup(make_setup(new_fakes())), RINGS, stages=(_rendering_stage(seen),))

    assert (library_root / FOLDER / NAME).read_bytes() == DATA
    (scratch,) = seen
    assert scratch.parent == library_root / SCRATCH_FOLDER
    assert not scratch.exists()


async def test_run_production_moves_nothing_and_clears_scratch_when_the_gate_fails(
    make_setup: MakeSetup, new_fakes: Callable[[], FakeProviders], library_root: Path
) -> None:
    seen: list[Path] = []
    stage = _rendering_stage(seen, passes=False)

    with pytest.raises(StageGateError):
        await run_production(_setup(make_setup(new_fakes())), RINGS, stages=(stage,))

    assert not (library_root / FOLDER / NAME).exists()
    assert not seen[0].exists()


async def test_run_production_refuses_a_scratch_file_whose_hash_changed(
    make_setup: MakeSetup, new_fakes: Callable[[], FakeProviders], library_root: Path
) -> None:
    stage = _rendering_stage([], sha256="0" * 64)

    with pytest.raises(LibraryIntegrityError, match="no longer has the hash"):
        await run_production(_setup(make_setup(new_fakes())), RINGS, stages=(stage,))

    assert not (library_root / FOLDER / NAME).exists()
