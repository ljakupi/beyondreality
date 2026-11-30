"""A valid sample of every artifact kind, shipped with the package.

Contract tests check them, docs point at them, and the fake providers return them as
structured output, so offline runs work from an installed package (ADR 0011).
"""

from pathlib import Path

from brstudio.contracts.base import Artifact

SAMPLES_DIR = Path(__file__).parent


def sample_path(kind: str) -> Path:
    """Where the sample for an artifact kind lives (`<kind>.json` next to this module)."""
    return SAMPLES_DIR / f"{kind}.json"


def load_sample[A: Artifact](model: type[A]) -> A:
    """The sample for `model`'s kind, validated by `model`."""
    return model.model_validate_json(sample_path(model.kind).read_bytes())
