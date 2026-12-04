"""The artifact kinds brstudio knows, so tools like `br validate` find a model by name."""

from collections.abc import Mapping
from types import MappingProxyType

from brstudio.contracts.alignment import Alignment
from brstudio.contracts.asset import AssetRef
from brstudio.contracts.base import Artifact
from brstudio.contracts.brand import BrandBible
from brstudio.contracts.edit_plan import EditPlan
from brstudio.contracts.fact_check import FactCheckReport
from brstudio.contracts.gate import GateResult
from brstudio.contracts.keyframes import Keyframes
from brstudio.contracts.music import Music
from brstudio.contracts.narration import Narration
from brstudio.contracts.packaging import Packaging
from brstudio.contracts.qc import QCReport
from brstudio.contracts.render import Render
from brstudio.contracts.research import Dossier
from brstudio.contracts.script import Script
from brstudio.contracts.sound import SoundPlan
from brstudio.contracts.storyboard import Storyboard
from brstudio.contracts.visuals import Visuals

_MODELS: tuple[type[Artifact], ...] = (
    Alignment,
    AssetRef,
    BrandBible,
    Dossier,
    EditPlan,
    FactCheckReport,
    GateResult,
    Keyframes,
    Music,
    Narration,
    Packaging,
    QCReport,
    Render,
    Script,
    SoundPlan,
    Storyboard,
    Visuals,
)

ARTIFACTS: Mapping[str, type[Artifact]] = MappingProxyType({m.kind: m for m in _MODELS})


def artifact_model(kind: str) -> type[Artifact]:
    """Return the model for `kind`, or raise KeyError naming the kinds that exist."""
    try:
        return ARTIFACTS[kind]
    except KeyError:
        known = ", ".join(sorted(ARTIFACTS))
        raise KeyError(f"Unknown artifact kind {kind!r}. Known: {known}") from None
