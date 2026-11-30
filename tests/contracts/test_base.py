from typing import ClassVar, Literal

import pytest

from brstudio.contracts.base import Artifact, schema_major, schema_version_of


class _Good(Artifact):
    kind: ClassVar[str] = "good"
    schema_version: Literal["3.2"]


class _NoLiteral(Artifact):
    kind: ClassVar[str] = "no_literal"
    schema_version: str


class _BadFormat(Artifact):
    kind: ClassVar[str] = "bad_format"
    schema_version: Literal["v1"]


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
