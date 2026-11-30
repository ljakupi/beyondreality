import importlib
import pkgutil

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
    with pytest.raises(KeyError, match=r"Unknown artifact kind 'nope'\. Known: gate_result"):
        artifact_model("nope")
