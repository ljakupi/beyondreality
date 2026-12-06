import json
from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from brstudio.contracts.gate import GateResult
from brstudio.contracts.registry import ARTIFACTS
from brstudio.contracts.samples import load_sample
from brstudio.contracts.script import Script
from brstudio.contracts.storyboard import Storyboard
from brstudio.db.models import Production
from brstudio.errors import LibraryError, LibraryIntegrityError
from brstudio.hashing import sha256_file
from brstudio.library import PRODUCTION_SUBFOLDERS
from brstudio.store.artifacts import ARTIFACT_FOLDERS, ArtifactStore

pytestmark = pytest.mark.integration


def _store(db_session: AsyncSession, library_root: Path) -> ArtifactStore:
    return ArtifactStore(db_session, library_root)


def test_artifact_folders_are_production_subfolders_of_registered_kinds() -> None:
    assert set(ARTIFACT_FOLDERS) <= set(ARTIFACTS)
    assert set(ARTIFACT_FOLDERS.values()) <= set(PRODUCTION_SUBFOLDERS)


async def test_artifact_store_save_then_load_latest_round_trips(
    db_session: AsyncSession, library_root: Path, production: Production
) -> None:
    store = _store(db_session, library_root)
    script = load_sample(Script)

    await store.save(production, script)

    assert await store.load_latest(production, Script) == script


async def test_artifact_store_save_writes_the_file_its_row_describes(
    db_session: AsyncSession, library_root: Path, production: Production
) -> None:
    record = await _store(db_session, library_root).save(production, load_sample(Script))

    file = library_root / "0001-rings" / record.path
    assert (record.kind, record.version, record.schema_version, record.path) == (
        "script",
        1,
        "1.0",
        "script/script.v1.json",
    )
    assert record.sha256 == sha256_file(file)


async def test_artifact_store_save_adds_a_version_each_time(
    db_session: AsyncSession, library_root: Path, production: Production
) -> None:
    store = _store(db_session, library_root)
    first = load_sample(Script)
    second = first.model_copy(update={"title": "Rings, revised"})

    records = [await store.save(production, script) for script in (first, second)]

    assert [r.path for r in records] == ["script/script.v1.json", "script/script.v2.json"]
    assert await store.load_latest(production, Script) == second


async def test_artifact_store_counts_versions_per_kind(
    db_session: AsyncSession, library_root: Path, production: Production
) -> None:
    store = _store(db_session, library_root)
    await store.save(production, load_sample(Script))

    record = await store.save(production, load_sample(Storyboard))

    assert (record.version, record.path) == (1, "storyboard/storyboard.v1.json")


async def test_artifact_store_load_latest_is_none_before_any_save(
    db_session: AsyncSession, library_root: Path, production: Production
) -> None:
    assert await _store(db_session, library_root).load_latest(production, Script) is None


async def test_artifact_store_load_latest_detects_a_hash_mismatch(
    db_session: AsyncSession, library_root: Path, production: Production
) -> None:
    store = _store(db_session, library_root)
    record = await store.save(production, load_sample(Script))
    file = library_root / "0001-rings" / record.path
    file.write_bytes(file.read_bytes() + b" ")  # still valid JSON, other bytes

    with pytest.raises(LibraryIntegrityError, match="SHA-256"):
        await store.load_latest(production, Script)


async def test_artifact_store_load_reads_a_storyboard_saved_before_visual_notes(
    db_session: AsyncSession, library_root: Path, production: Production
) -> None:
    # A production made before storyboard 2.1 still reruns and retakes (#152, ADR 0034).
    store = _store(db_session, library_root)
    record = await store.save(production, load_sample(Storyboard))
    file = library_root / "0001-rings" / record.path
    data = json.loads(file.read_bytes())
    data["schema_version"] = "2.0"
    del data["visual_notes"]
    for scene in data["scenes"]:
        for shot in scene["shots"]:
            del shot["subjects"]
    file.write_bytes(json.dumps(data).encode())
    record.sha256 = sha256_file(file)

    board = await store.load_latest(production, Storyboard)

    assert board is not None
    assert (board.schema_version, board.visual_notes) == ("2.3", ())
    assert {shot.subjects for shot in board.shots} == {()}


async def test_artifact_store_load_latest_detects_a_missing_file(
    db_session: AsyncSession, library_root: Path, production: Production
) -> None:
    store = _store(db_session, library_root)
    record = await store.save(production, load_sample(Script))
    (library_root / "0001-rings" / record.path).unlink()

    with pytest.raises(LibraryIntegrityError, match="missing"):
        await store.load_latest(production, Script)


async def test_artifact_store_refuses_a_kind_that_is_not_a_production_artifact(
    db_session: AsyncSession, library_root: Path, production: Production
) -> None:
    with pytest.raises(LibraryError, match="gate_result"):
        await _store(db_session, library_root).save(production, load_sample(GateResult))


async def test_artifact_store_lists_every_saved_version(
    db_session: AsyncSession, library_root: Path, production: Production
) -> None:
    store = _store(db_session, library_root)
    for artifact in (load_sample(Storyboard), load_sample(Script), load_sample(Script)):
        await store.save(production, artifact)

    records = await store.list(production)

    assert [(r.kind, r.version) for r in records] == [
        ("script", 1),
        ("script", 2),
        ("storyboard", 1),
    ]


async def test_artifact_store_load_reads_the_version_its_record_names(
    db_session: AsyncSession, library_root: Path, production: Production
) -> None:
    store = _store(db_session, library_root)
    first = load_sample(Script)
    record = await store.save(production, first)
    await store.save(production, first.model_copy(update={"title": "Rings, revised"}))

    assert store.load(production, record, Script) == first


async def test_artifact_store_load_refuses_a_record_of_another_kind(
    db_session: AsyncSession, library_root: Path, production: Production
) -> None:
    store = _store(db_session, library_root)
    record = await store.save(production, load_sample(Script))

    with pytest.raises(LibraryError, match="is a script, not a storyboard"):
        store.load(production, record, Storyboard)
