import copy
import pickle
from collections.abc import Callable
from typing import ClassVar, Literal

import pytest

from brstudio.contracts.base import Artifact, FrozenMap, schema_major, schema_version_of


class _Good(Artifact):
    kind: ClassVar[str] = "good"
    schema_version: Literal["3.2"]


class _NoLiteral(Artifact):
    kind: ClassVar[str] = "no_literal"
    schema_version: str


class _BadFormat(Artifact):
    kind: ClassVar[str] = "bad_format"
    schema_version: Literal["v1"]


def test_frozen_map_reads_like_the_dict_it_wraps() -> None:
    frozen = FrozenMap({"a": 1.0, "b": 2.0})

    assert (frozen["a"], list(frozen), len(frozen)) == (1.0, ["a", "b"], 2)
    assert frozen == {"a": 1.0, "b": 2.0}


def test_frozen_map_rejects_item_assignment() -> None:
    frozen = FrozenMap({"a": 1.0})

    with pytest.raises(TypeError):
        frozen["a"] = 2.0  # type: ignore[index]


def test_frozen_map_is_detached_from_its_source() -> None:
    source = {"a": 1.0}
    frozen = FrozenMap(source)

    source["a"] = 2.0

    assert frozen["a"] == 1.0


def test_frozen_map_hashes_equal_maps_alike() -> None:
    assert hash(FrozenMap({"a": 1.0, "b": 2.0})) == hash(FrozenMap({"b": 2.0, "a": 1.0}))


@pytest.mark.parametrize(
    "clone", [copy.copy, copy.deepcopy, lambda m: pickle.loads(pickle.dumps(m))]
)
def test_frozen_map_survives_copy_and_pickle(clone: Callable[[object], object]) -> None:
    frozen = FrozenMap({"a": 1.0})

    assert clone(frozen) == frozen


def test_schema_version_of_reads_the_literal() -> None:
    assert schema_version_of(_Good) == "3.2"


def test_schema_major_is_the_part_before_the_dot() -> None:
    assert schema_major(_Good) == 3


def test_schema_version_of_rejects_a_version_that_is_not_one_literal() -> None:
    with pytest.raises(TypeError, match=r"_NoLiteral\.schema_version must be one Literal"):
        schema_version_of(_NoLiteral)


def test_schema_version_of_rejects_a_version_not_shaped_major_minor() -> None:
    with pytest.raises(TypeError, match=r"'v1' is not <major>\.<minor>"):
        schema_version_of(_BadFormat)
