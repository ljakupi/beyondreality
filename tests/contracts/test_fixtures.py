"""Every contract has a valid and an invalid fixture, and each behaves as its name says."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from brstudio.contracts.registry import ARTIFACTS

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "contracts"


def _fixtures(suffix: str) -> list[Path]:
    return sorted(FIXTURES.glob(f"*.{suffix}*.json"))


@pytest.mark.parametrize("kind", ARTIFACTS)
def test_fixtures_exist_for_every_kind(kind: str) -> None:
    assert (FIXTURES / f"{kind}.valid.json").is_file()
    assert (FIXTURES / f"{kind}.invalid.json").is_file()


@pytest.mark.parametrize("path", _fixtures("valid"), ids=lambda p: p.name)
def test_valid_fixture_validates(path: Path) -> None:
    kind = path.name.split(".")[0]

    ARTIFACTS[kind].model_validate_json(path.read_bytes())


@pytest.mark.parametrize("path", _fixtures("invalid"), ids=lambda p: p.name)
def test_invalid_fixture_is_rejected(path: Path) -> None:
    kind = path.name.split(".")[0]

    with pytest.raises(ValidationError):
        ARTIFACTS[kind].model_validate_json(path.read_bytes())
