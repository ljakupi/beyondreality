"""GateResult: the verdict every stage gate returns, which drives retry, fallback and escalation."""

from collections.abc import Mapping
from typing import Annotated, ClassVar, Literal, Self

from pydantic import AfterValidator, Field, PlainSerializer, StringConstraints, model_validator

from brstudio.contracts.base import Artifact, FrozenMap

ScoreName = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]*$")]
Score = Annotated[float, Field(allow_inf_nan=False)]
# Frozen models still hold a mutable dict; a FrozenMap keeps the scores as validated.
# Pydantic doesn't know how to serialize it, so it's written out as a plain dict.
Scores = Annotated[
    Mapping[ScoreName, Score],
    AfterValidator(FrozenMap),
    # The return type keeps the key pattern in the serialization-mode schema (FastAPI uses it).
    PlainSerializer(dict, return_type=dict[ScoreName, Score]),
]
# Not blank. A pattern (rather than strip + min_length) keeps the exported schema as strict.
FeedbackItem = Annotated[str, StringConstraints(pattern=r"\S")]


class GateResult(Artifact):
    """The outcome of one gate check on one stage attempt."""

    kind: ClassVar[str] = "gate_result"

    schema_version: Literal["1.0"] = Field(description='Version of this contract. Always "1.0".')
    passed: bool = Field(description="True when the output meets every threshold of the gate.")
    scores: Scores = Field(
        description=(
            "The measured value of each criterion, keyed by a snake_case name such as "
            "hook_strength or alignment_loss. The gate's thresholds decide what passes."
        ),
        # Pydantic exports only patternProperties; this makes the schema reject other names too.
        json_schema_extra={"additionalProperties": False},
    )
    feedback: tuple[FeedbackItem, ...] = Field(
        description=(
            "Specific, actionable notes on what to change. A retry puts them in the prompt, "
            "so each item names the problem and the fix."
        )
    )
    escalate: bool = Field(
        description=(
            "True when retrying can't fix the output and a human has to decide. "
            "Only a failed gate escalates."
        )
    )

    @model_validator(mode="after")
    def _check_outcome(self) -> Self:
        if self.passed and self.escalate:
            raise ValueError("a passed gate can't escalate")
        if not self.passed and not self.feedback:
            raise ValueError(
                "a failed gate needs at least one feedback item, so the retry knows what to change"
            )
        return self
