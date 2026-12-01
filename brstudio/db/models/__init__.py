"""Every model, imported here so `Base.metadata` is complete for Alembic and tests."""

from brstudio.db.models.artifact import ArtifactRecord
from brstudio.db.models.asset import Asset
from brstudio.db.models.base import Base, IdMixin, JsonObject, TimestampMixin
from brstudio.db.models.enums import (
    CostSource,
    IdeaStatus,
    MediaKind,
    Pillar,
    ProductionFormat,
    ProductionState,
    ProviderCallStatus,
    ProviderName,
)
from brstudio.db.models.idea import Idea
from brstudio.db.models.licence import Licence
from brstudio.db.models.production import Production
from brstudio.db.models.provider_call import ProviderCall

__all__ = [
    "ArtifactRecord",
    "Asset",
    "Base",
    "CostSource",
    "IdMixin",
    "Idea",
    "IdeaStatus",
    "JsonObject",
    "Licence",
    "MediaKind",
    "Pillar",
    "Production",
    "ProductionFormat",
    "ProductionState",
    "ProviderCall",
    "ProviderCallStatus",
    "ProviderName",
    "TimestampMixin",
]
