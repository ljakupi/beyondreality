"""Gate config: each stage's autonomy level, retry budget and thresholds (red line 8).

Thresholds live in `gates.yaml` next to this module, never in code. A stage reads its own entry
through `GatesConfig.stage(name)`; the orchestrator reads the autonomy level and retry budget.
"""

from collections.abc import Mapping
from enum import StrEnum
from pathlib import Path
from typing import Annotated

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    field_validator,
)

from brstudio.config.yaml_file import read_yaml_as_json
from brstudio.errors import GatesConfigError, YamlFileError

DEFAULT_GATES_PATH = Path(__file__).with_name("gates.yaml")

StageName = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]*$")]
# A gate limit: a finite number. Only a level in LUFS (a name ending in SIGNED_SUFFIX) may be
# negative; anything else (a tolerance, a minimum score, a headroom) is refused below zero, so a
# mistyped sign can't quietly loosen a gate.
Threshold = Annotated[float, Field(allow_inf_nan=False)]
SIGNED_SUFFIX = "_lufs"


class Autonomy(StrEnum):
    """How much a stage may decide alone: L0 needs a human approval, L3 runs unattended."""

    L0 = "L0"
    L1 = "L1"
    L2 = "L2"
    L3 = "L3"

    @property
    def needs_human(self) -> bool:
        """Whether passing this stage's gate takes an `approvals` row (red line 4)."""
        return self is Autonomy.L0


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class StageGate(_Strict):
    """One stage's entry: who may pass its gate and how many attempts it gets."""

    autonomy: Autonomy = Field(description="L0 (human) to L3 (unattended).")
    max_attempts: int = Field(ge=1, le=10, description="Runs of the stage before its fallback.")
    thresholds: Mapping[StageName, Threshold] = Field(
        default_factory=dict, description="The gate's numeric limits, by name."
    )

    @field_validator("thresholds", mode="after")
    @classmethod
    def _signs(cls, thresholds: Mapping[str, float]) -> Mapping[str, float]:
        for name, value in thresholds.items():
            if value < 0 and not name.endswith(SIGNED_SUFFIX):
                raise ValueError(
                    f"threshold {name!r} is {value:g}: only a level in LUFS "
                    f"(a name ending in {SIGNED_SUFFIX}) may be negative"
                )
        return thresholds

    def threshold(self, name: str) -> float:
        """The named threshold, or GatesConfigError if this stage's entry doesn't set it."""
        value = self.thresholds.get(name)
        if value is None:
            known = ", ".join(sorted(self.thresholds)) or "none"
            raise GatesConfigError(f"gates.yaml sets no threshold {name!r} here. Known: {known}")
        return value


class GatesConfig(_Strict):
    """Every stage's gate entry, keyed by stage name."""

    stages: Mapping[StageName, StageGate] = Field(min_length=1)

    def stage(self, name: str) -> StageGate:
        """The entry for `name`, or GatesConfigError naming the stages that have one."""
        entry = self.stages.get(name)
        if entry is None:
            known = ", ".join(sorted(self.stages))
            raise GatesConfigError(f"gates.yaml has no entry for stage {name!r}. Known: {known}")
        return entry


def load_gates(path: Path = DEFAULT_GATES_PATH) -> GatesConfig:
    """Parse and validate the gate config, raising GatesConfigError with every problem found."""
    try:
        text = read_yaml_as_json(path)
    except YamlFileError as error:
        raise GatesConfigError(f"{path}: {error.problem}") from error
    try:
        # JSON mode: the enum and the mapping come from JSON values, strict everywhere else.
        return GatesConfig.model_validate_json(text)
    except ValidationError as error:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in e['loc']) or '(whole file)'}: {e['msg']}"
            for e in error.errors(include_url=False)
        )
        raise GatesConfigError(f"{path} is not a valid gate config: {problems}") from error
