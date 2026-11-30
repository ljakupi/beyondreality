import copy
import json
import math
from typing import Any

import pytest
from pydantic import ValidationError

from brstudio.contracts.base import schema_version_of
from brstudio.contracts.packaging import ChapterMarker, Packaging, ThumbnailConcept

VALID: dict[str, Any] = {
    "schema_version": "1.0",
    "titles": [f"What if Earth had rings? Take {n}" for n in range(1, 11)],
    "description": "Sources:\n- Saturn's Rings, nasa.gov",
    "tags": ["space", "saturn", "planetary rings"],
    "chapters": [
        {"at_s": 0.0, "title": "Intro"},
        {"at_s": 15.0, "title": "What rings are made of"},
        {"at_s": 62.5, "title": "Our sky, changed"},
    ],
    "thumbnail_concepts": [
        {"idea": "Earth with a bright ring", "overlay_text": "RINGS?", "palette": ["accent"]},
        {"idea": "A city skyline under a ring arc", "overlay_text": None, "palette": ["text"]},
        {
            "idea": "Saturn and Earth side by side",
            "overlay_text": "EARTH 2.0",
            "palette": ["background", "accent"],
        },
    ],
}


def _validate(data: dict[str, Any]) -> Packaging:
    return Packaging.model_validate_json(json.dumps(data))


def _with(field: str, value: Any) -> dict[str, Any]:
    data = copy.deepcopy(VALID)
    data[field] = value
    return data


def test_packaging_accepts_titles_description_tags_chapters_and_thumbnails() -> None:
    packaging = _validate(VALID)

    assert len(packaging.titles) == 10
    assert packaging.thumbnail_concepts[1].overlay_text is None


@pytest.mark.parametrize("count", [9, 11])
def test_packaging_needs_exactly_ten_titles(count: int) -> None:
    titles = [f"Title {n}" for n in range(count)]

    with pytest.raises(ValidationError, match="titles"):
        _validate(_with("titles", titles))


@pytest.mark.parametrize("count", [2, 4])
def test_packaging_needs_exactly_three_thumbnail_concepts(count: int) -> None:
    concepts = [VALID["thumbnail_concepts"][0]] * count

    with pytest.raises(ValidationError, match="thumbnail_concepts"):
        _validate(_with("thumbnail_concepts", concepts))


def test_packaging_rejects_a_title_that_differs_only_in_case() -> None:
    titles = [*VALID["titles"][:9], VALID["titles"][0].upper()]

    with pytest.raises(ValidationError, match="duplicate title"):
        _validate(_with("titles", titles))


def test_packaging_rejects_a_duplicate_tag() -> None:
    with pytest.raises(ValidationError, match="duplicate tag 'Space'"):
        _validate(_with("tags", ["space", "Space"]))


def test_packaging_rejects_a_tag_that_differs_only_in_spacing() -> None:
    with pytest.raises(ValidationError, match="duplicate tag 'planetary  rings '"):
        _validate(_with("tags", ["planetary rings", "planetary  rings "]))


def test_packaging_rejects_the_same_thumbnail_idea_twice() -> None:
    concepts = copy.deepcopy(VALID["thumbnail_concepts"])
    concepts[2]["idea"] = concepts[0]["idea"].upper()

    with pytest.raises(ValidationError, match="duplicate thumbnail idea"):
        _validate(_with("thumbnail_concepts", concepts))


@pytest.mark.parametrize("field", ["tags", "chapters"])
def test_packaging_needs_at_least_one(field: str) -> None:
    with pytest.raises(ValidationError, match=field):
        _validate(_with(field, []))


def test_packaging_rejects_chapters_that_do_not_start_at_zero() -> None:
    chapters = [{"at_s": 5.0, "title": "Intro"}]

    with pytest.raises(ValidationError, match="the first chapter must start at 0 s"):
        _validate(_with("chapters", chapters))


def test_packaging_rejects_two_chapters_at_the_same_time() -> None:
    chapters = [{"at_s": 0.0, "title": "Intro"}, {"at_s": 0.0, "title": "Next"}]

    with pytest.raises(ValidationError, match=r"chapter 'Next' at 0\.0 s must start after 0\.0 s"):
        _validate(_with("chapters", chapters))


def test_packaging_names_the_chapter_that_is_out_of_order() -> None:
    chapters = [
        {"at_s": 0.0, "title": "Intro"},
        {"at_s": 30.0, "title": "Middle"},
        {"at_s": 20.0, "title": "End"},
    ]

    with pytest.raises(ValidationError, match=r"chapter 'End' at 20\.0 s must start after 30\.0 s"):
        _validate(_with("chapters", chapters))


def test_packaging_rejects_a_non_finite_chapter_time() -> None:
    data = _with("chapters", [{"at_s": 0.0, "title": "Intro"}, {"at_s": math.inf, "title": "X"}])

    with pytest.raises(ValidationError, match="at_s"):
        Packaging.model_validate(data, strict=False)


def test_packaging_needs_a_palette_role_per_thumbnail() -> None:
    concepts = copy.deepcopy(VALID["thumbnail_concepts"])
    concepts[0]["palette"] = []

    with pytest.raises(ValidationError, match="palette"):
        _validate(_with("thumbnail_concepts", concepts))


def test_packaging_needs_overlay_text_stated_even_when_null() -> None:
    concepts = copy.deepcopy(VALID["thumbnail_concepts"])
    del concepts[1]["overlay_text"]

    with pytest.raises(ValidationError, match="overlay_text"):
        _validate(_with("thumbnail_concepts", concepts))


def test_packaging_rejects_a_blank_description() -> None:
    with pytest.raises(ValidationError, match="description"):
        _validate(_with("description", "\n"))


def test_packaging_json_does_not_coerce_types() -> None:
    with pytest.raises(ValidationError, match="at_s"):
        _validate(_with("chapters", [{"at_s": "0", "title": "Intro"}]))


def test_packaging_round_trips_through_json() -> None:
    packaging = _validate(VALID)

    assert Packaging.model_validate_json(packaging.model_dump_json()) == packaging


def test_packaging_reports_its_kind_and_version() -> None:
    assert (Packaging.kind, schema_version_of(Packaging)) == ("packaging", "1.0")


@pytest.mark.parametrize("model", [Packaging, ChapterMarker, ThumbnailConcept])
def test_packaging_documents_every_field(
    model: type[Packaging | ChapterMarker | ThumbnailConcept],
) -> None:
    assert [name for name, f in model.model_fields.items() if not f.description] == []
