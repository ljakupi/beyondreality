"""The artifact kinds brstudio knows, so tools like `br validate` find a model by name."""

from collections.abc import Mapping
from types import MappingProxyType

from brstudio.contracts.base import Artifact
from brstudio.contracts.brand import BrandBible
from brstudio.contracts.fact_check import FactCheckReport
from brstudio.contracts.gate import GateResult
from brstudio.contracts.packaging import Packaging
from brstudio.contracts.research import Dossier
from brstudio.contracts.script import Script

_MODELS: tuple[type[Artifact], ...] = (
    BrandBible,
    Dossier,
    FactCheckReport,
    GateResult,
    Packaging,
    Script,
)

ARTIFACTS: Mapping[str, type[Artifact]] = MappingProxyType({m.kind: m for m in _MODELS})


def artifact_model(kind: str) -> type[Artifact]:
    """Return the model for `kind`, or raise KeyError naming the kinds that exist."""
    try:
        return ARTIFACTS[kind]
    except KeyError:
        known = ", ".join(sorted(ARTIFACTS))
        raise KeyError(f"Unknown artifact kind {kind!r}. Known: {known}") from None
