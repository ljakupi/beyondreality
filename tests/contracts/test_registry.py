import importlib
import pkgutil
import re

import pytest

import brstudio.contracts
from brstudio.contracts.base import Artifact, schema_version_of
from brstudio.contracts.gate import GateResult
from brstudio.contracts.registry import ARTIFACTS, artifact_model


def _artifact_classes() -> set[type[Artifact]]:
    for module in pkgutil.walk_packages(brstudio.contracts.__path__, "brstudio.contracts."):
        importlib.import_module(module.name)
    found: set[type[Artifact]] = set()
    pending = list(Artifact.__subclasses__())
    while pending:
        cls = pending.pop()
        pending.extend(cls.__subclasses__())
        if cls.__module__.startswith("brstudio.contracts."):
            found.add(cls)
    return found


def test_registry_holds_every_artifact_in_the_contracts_package() -> None:
    assert set(ARTIFACTS.values()) == _artifact_classes()


@pytest.mark.parametrize("kind", ARTIFACTS)
def test_registry_kinds_are_snake_case(kind: str) -> None:
    # The schema export only recognises `<snake_case kind>.v<major>.json` files.
    assert re.fullmatch(r"[a-z][a-z0-9_]*", kind)


def test_registry_keys_are_each_models_kind() -> None:
    assert all(kind == model.kind for kind, model in ARTIFACTS.items())


@pytest.mark.parametrize("model", ARTIFACTS.values(), ids=ARTIFACTS.keys())
def test_registry_models_have_a_major_minor_version(model: type[Artifact]) -> None:
    assert schema_version_of(model)


def test_registry_is_read_only() -> None:
    with pytest.raises(TypeError):
        ARTIFACTS["other"] = GateResult  # type: ignore[index]


def test_artifact_model_finds_a_kind() -> None:
    assert artifact_model("gate_result") is GateResult


def test_artifact_model_names_the_known_kinds_for_an_unknown_one() -> None:
    known = (
        r"Unknown artifact kind 'nope'\. Known: brand_bible, dossier, fact_check_report, "
        r"gate_result, packaging, script"
    )
    with pytest.raises(KeyError, match=known):
        artifact_model("nope")
