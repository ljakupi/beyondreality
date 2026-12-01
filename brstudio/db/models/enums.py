"""Value sets stored in the database. Adding or removing a value needs a migration."""

from enum import StrEnum


class Pillar(StrEnum):
    """The channel's content pillars."""

    SCIENCE = "science"
    FUTURE = "future"
    HISTORY = "history"


class IdeaStatus(StrEnum):
    """Where an idea is in the backlog."""

    BACKLOG = "backlog"
    IN_PRODUCTION = "in_production"
    DONE = "done"
    REJECTED = "rejected"


class ProductionFormat(StrEnum):
    """What a production makes."""

    DOCUMENTARY = "documentary"
    SHORT = "short"


class ProductionState(StrEnum):
    """Lifecycle of a production. The orchestrator (M5) owns the transitions and may revise it."""

    CREATED = "created"
    RUNNING = "running"
    PAUSED = "paused"  # e.g. spending reached 90% of the budget
    AWAITING_REVIEW = "awaiting_review"
    APPROVED = "approved"
    PUBLISHED = "published"
    FAILED = "failed"


class ProviderName(StrEnum):
    """Vendors whose calls cost money and go through the cost ledger."""

    OPENAI = "openai"
    ANTHROPIC = "anthropic"
    ELEVENLABS = "elevenlabs"
    HIGGSFIELD = "higgsfield"


class ProviderCallStatus(StrEnum):
    """Where a provider call is. `submitted` rows hold an async job ID until it finishes."""

    SUBMITTED = "submitted"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class CostSource(StrEnum):
    """Where a call's cost came from: the provider's reported usage, or our estimate."""

    ESTIMATE = "estimate"
    REPORTED = "reported"


class MediaKind(StrEnum):
    """What a media file holds. Mirrors `contracts.asset.MediaKind`; a test keeps them equal."""

    IMAGE = "image"
    VIDEO = "video"
    AUDIO = "audio"
