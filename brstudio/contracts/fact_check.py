"""FactCheckReport: an independent model's verdict on each claim the script makes."""

from enum import StrEnum
from typing import ClassVar, Literal, Self

from pydantic import Field, model_validator

from brstudio.contracts.base import Artifact, ContractModel, ItemId, NonBlank, duplicates


class Verdict(StrEnum):
    """What the fact-check decided about a claim.

    supported: the source excerpts back the claim as written.
    contested: the excerpts don't back it, or other evidence disputes it.
    removed: the claim was cut from the narration.
    """

    SUPPORTED = "supported"
    CONTESTED = "contested"
    REMOVED = "removed"


class ClaimCheck(ContractModel):
    """The verdict on one claim, and why."""

    claim_id: ItemId = Field(description="The id of the dossier claim that was checked.")
    verdict: Verdict = Field(description="Whether the claim stands.")
    rationale: NonBlank = Field(
        description="Why, in one or two sentences that point at the evidence in the excerpts."
    )
    confidence: float = Field(
        ge=0, le=1, description="How sure the verdict is, from 0 (a guess) to 1 (certain)."
    )


class FactCheckReport(Artifact):
    """The fact-check of a script: one verdict for each claim it cites."""

    kind: ClassVar[str] = "fact_check_report"

    schema_version: Literal["1.0"] = Field(description='Version of this contract. Always "1.0".')
    checks: tuple[ClaimCheck, ...] = Field(
        min_length=1, description="One check per claim, each claim checked once."
    )

    @property
    def contested(self) -> tuple[str, ...]:
        """The ids of the claims whose verdict is contested, in report order."""
        return tuple(c.claim_id for c in self.checks if c.verdict is Verdict.CONTESTED)

    @model_validator(mode="after")
    def _each_claim_once(self) -> Self:
        if repeated := duplicates(c.claim_id for c in self.checks):
            raise ValueError(f"claim {repeated[0]!r} is checked more than once")
        return self
