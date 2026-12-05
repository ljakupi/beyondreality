"""ArtifactStore: save a contract as a versioned JSON file plus a row, and load the latest back."""

from collections.abc import Mapping, Sequence
from pathlib import Path
from types import MappingProxyType

from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from brstudio.contracts.base import Artifact, validation_problems
from brstudio.contracts.upgrades import upgraded
from brstudio.db.models import ArtifactRecord, Production
from brstudio.db.productions import lock_production
from brstudio.errors import LibraryError, LibraryIntegrityError
from brstudio.files import atomic_write_bytes
from brstudio.hashing import sha256_hex
from brstudio.logging import get_logger
from brstudio.store.integrity import read_verified, recorded_path
from brstudio.store.productions import production_folder

# Which production subfolder each kind's files go in. Kinds left out aren't saved per
# production: gate results live on `stage_runs`, media on `assets`, the brand bible in `brand/`.
ARTIFACT_FOLDERS: Mapping[str, str] = MappingProxyType(
    {
        "dossier": "research",
        "fact_check_report": "research",
        "script": "script",
        "packaging": "publish",
        "storyboard": "storyboard",
        "keyframes": "images",
        "visuals": "video",
        "alignment": "audio",
        "narration": "audio",
        "music": "audio",
        "sound_plan": "audio",
        "edit_plan": "edit",
        "render": "renders",
        "qc_report": "renders",
    }
)


class ArtifactStore:
    """Artifacts of productions, as `<subfolder>/<kind>.v<N>.json` files and `artifacts` rows.

    Works in the caller's session, and the caller commits. Saving locks the production row
    until then, so two saves of one kind can't claim the same version.
    """

    def __init__(self, session: AsyncSession, library_root: Path) -> None:
        self._session = session
        self._library_root = library_root

    async def save(self, production: Production, artifact: Artifact) -> ArtifactRecord:
        """Write the next version of `artifact`'s kind and record it with its SHA-256."""
        folder_name = ARTIFACT_FOLDERS.get(artifact.kind)
        if folder_name is None:
            raise LibraryError(f"{artifact.kind} isn't saved as a production artifact")
        await lock_production(self._session, production.id)
        version = (await self._highest_version(production.id, artifact.kind)) + 1
        relative = f"{folder_name}/{artifact.kind}.v{version}.json"
        data = (artifact.model_dump_json(indent=2) + "\n").encode("utf-8")
        # A file left by a save whose row was never committed is simply replaced.
        path = recorded_path(production_folder(self._library_root, production), relative)
        atomic_write_bytes(path, data)
        record = ArtifactRecord(
            production_id=production.id,
            kind=artifact.kind,
            version=version,
            schema_version=artifact.schema_version,
            path=relative,
            sha256=sha256_hex(data),
        )
        self._session.add(record)
        await self._session.flush()
        get_logger().info(
            "artifact.saved", production_id=production.id, kind=artifact.kind, version=version
        )
        return record

    async def latest(self, production: Production, kind: str) -> ArtifactRecord | None:
        """The row of the newest version of `kind`, or None if none was saved."""
        return await self._session.scalar(
            select(ArtifactRecord)
            .where(ArtifactRecord.production_id == production.id, ArtifactRecord.kind == kind)
            .order_by(ArtifactRecord.version.desc())
            .limit(1)
        )

    async def load_latest[A: Artifact](self, production: Production, model: type[A]) -> A | None:
        """The newest saved `model`, or None. Its file must still match its recorded hash."""
        record = await self.latest(production, model.kind)
        if record is None:
            return None
        return self.load(production, record, model)

    def load[A: Artifact](
        self, production: Production, record: ArtifactRecord, model: type[A]
    ) -> A:
        """The artifact `record` points at. Its file must still match the recorded hash; an older
        minor version is upgraded as it's read (`contracts/upgrades.py`)."""
        if record.kind != model.kind:
            raise LibraryError(f"{record.path} is a {record.kind}, not a {model.kind}")
        folder = production_folder(self._library_root, production)
        data = read_verified(folder, record.path, record.sha256)
        try:
            return model.model_validate_json(upgraded(model.kind, data))
        except ValidationError as error:
            problems = "; ".join(validation_problems(error))
            raise LibraryIntegrityError(
                f"{record.path} isn't a valid {model.kind} any more: {problems}"
            ) from error

    async def list(self, production: Production) -> Sequence[ArtifactRecord]:
        """Every saved version, by kind then version."""
        rows = await self._session.scalars(
            select(ArtifactRecord)
            .where(ArtifactRecord.production_id == production.id)
            .order_by(ArtifactRecord.kind, ArtifactRecord.version)
        )
        return rows.all()

    async def _highest_version(self, production_id: int, kind: str) -> int:
        highest = await self._session.scalar(
            select(func.max(ArtifactRecord.version)).where(
                ArtifactRecord.production_id == production_id, ArtifactRecord.kind == kind
            )
        )
        return highest or 0
