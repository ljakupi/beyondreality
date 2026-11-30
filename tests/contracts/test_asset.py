import json
from typing import Any

import pytest
from pydantic import ValidationError

from brstudio.contracts.asset import AssetRef, MediaKind, Resolution
from brstudio.contracts.base import schema_version_of

VIDEO: dict[str, Any] = {
    "schema_version": "1.0",
    "media": "video",
    "path": "video/sh1_v2.mp4",
    "sha256": "3f" * 32,
    "duration_s": 5.0,
    "resolution": {"width": 1920, "height": 1080},
    "fps": 30.0,
    "provider": "higgsfield",
    "model": "kling-2.1",
}
IMAGE = VIDEO | {"media": "image", "path": "images/sh1.png", "duration_s": None, "fps": None}
AUDIO = VIDEO | {
    "media": "audio",
    "path": "audio/ch01.wav",
    "resolution": None,
    "fps": None,
    "provider": "elevenlabs",
    "model": "eleven_multilingual_v2",
}


def _validate(data: dict[str, Any]) -> AssetRef:
    return AssetRef.model_validate_json(json.dumps(data))


@pytest.mark.parametrize(
    ("data", "media"),
    [(VIDEO, MediaKind.VIDEO), (IMAGE, MediaKind.IMAGE), (AUDIO, MediaKind.AUDIO)],
)
def test_asset_ref_accepts_each_kind_of_media(data: dict[str, Any], media: MediaKind) -> None:
    assert _validate(data).media is media


def test_asset_ref_accepts_a_file_we_made_ourselves() -> None:
    asset = _validate(VIDEO | {"provider": None, "model": None})

    assert asset.provider is None


@pytest.mark.parametrize(
    ("data", "field", "message"),
    [
        (IMAGE | {"duration_s": 2.0}, "duration_s", "an image has no duration_s"),
        (IMAGE | {"fps": 30.0}, "fps", "an image has no fps"),
        (IMAGE | {"resolution": None}, "resolution", "an image needs a resolution"),
        (VIDEO | {"duration_s": None}, "duration_s", "a video needs a duration_s"),
        (VIDEO | {"fps": None}, "fps", "a video needs an fps"),
        (VIDEO | {"resolution": None}, "resolution", "a video needs a resolution"),
        (AUDIO | {"duration_s": None}, "duration_s", "an audio file needs a duration_s"),
        (AUDIO | {"fps": 30.0}, "fps", "an audio file has no fps"),
        (AUDIO | {"resolution": {"width": 1, "height": 1}}, "resolution", "an audio file has no"),
    ],
)
def test_asset_ref_checks_the_fields_each_kind_needs(
    data: dict[str, Any], field: str, message: str
) -> None:
    with pytest.raises(ValidationError, match=message):
        _validate(data)


@pytest.mark.parametrize("provider", [None, "higgsfield"])
def test_asset_ref_needs_provider_and_model_together(provider: str | None) -> None:
    model = "kling-2.1" if provider is None else None

    with pytest.raises(ValidationError, match="provider and model are both set or both null"):
        _validate(VIDEO | {"provider": provider, "model": model})


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("path", "/Users/x/video.mp4"),
        ("path", "../video.mp4"),
        ("sha256", "3F" * 32),
        ("sha256", "abc"),
        ("provider", "Higgs Field"),
        ("fps", 0),
        ("duration_s", -1.0),
        ("resolution", {"width": 0, "height": 1080}),
        ("media", "text"),
    ],
)
def test_asset_ref_rejects_bad_values(field: str, value: Any) -> None:
    with pytest.raises(ValidationError, match=field):
        _validate(VIDEO | {field: value})


def test_asset_ref_needs_every_field_stated_even_when_null() -> None:
    data = dict(IMAGE)
    del data["fps"]

    with pytest.raises(ValidationError, match="fps"):
        _validate(data)


def test_asset_ref_json_does_not_coerce_types() -> None:
    with pytest.raises(ValidationError, match="width"):
        _validate(VIDEO | {"resolution": {"width": "1920", "height": 1080}})


def test_asset_ref_round_trips_through_json() -> None:
    asset = _validate(VIDEO)

    assert AssetRef.model_validate_json(asset.model_dump_json()) == asset


def test_asset_ref_reports_its_kind_and_version() -> None:
    assert (AssetRef.kind, schema_version_of(AssetRef)) == ("asset_ref", "1.0")


@pytest.mark.parametrize("model", [AssetRef, Resolution])
def test_asset_ref_documents_every_field(model: type[AssetRef | Resolution]) -> None:
    assert [name for name, f in model.model_fields.items() if not f.description] == []
