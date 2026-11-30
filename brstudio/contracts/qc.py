"""QCReport: the automated checks on a master render, which the human review reads."""

from typing import ClassVar, Literal, Self

from pydantic import Field, model_validator

from brstudio.contracts.base import (
    Artifact,
    ContractModel,
    ItemId,
    NonBlank,
    Sha256,
    SnakeName,
    duplicates,
)


class QCCheck(ContractModel):
    """The result of one check on the master."""

    name: SnakeName = Field(description="The check, in snake_case, such as transcript_diff.")
    passed: bool = Field(description="True when the master meets the check's threshold.")
    details: NonBlank = Field(
        description="What was measured and, for a failure, what is wrong and where."
    )


class QCReport(Artifact):
    """Quality control of one master render: every check, the shots to redo, and disclosure."""

    kind: ClassVar[str] = "qc_report"

    schema_version: Literal["1.0"] = Field(description='Version of this contract. Always "1.0".')
    master_sha256: Sha256 = Field(description="The SHA-256 of the render that was checked.")
    checks: tuple[QCCheck, ...] = Field(min_length=1, description="Every check that ran.")
    flagged_shot_ids: tuple[ItemId, ...] = Field(
        description="Ids of the storyboard shots to regenerate; empty when none need it."
    )
    ai_disclosure: bool = Field(
        description="True when the upload's AI-disclosure flag and description text are set."
    )

    @property
    def failed(self) -> tuple[str, ...]:
        """The names of the checks that failed, in report order."""
        return tuple(check.name for check in self.checks if not check.passed)

    @property
    def passed(self) -> bool:
        """True when every check passed and the AI disclosure is set."""
        return not self.failed and self.ai_disclosure

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if repeated := duplicates(check.name for check in self.checks):
            raise ValueError(f"duplicate check {repeated[0]!r}")
        if repeated := duplicates(self.flagged_shot_ids):
            raise ValueError(f"shot {repeated[0]!r} is flagged more than once")
        if self.flagged_shot_ids and not self.failed:
            raise ValueError("shots are flagged but every check passed")
        return self
