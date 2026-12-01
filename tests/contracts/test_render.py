import json
from typing import Any

import pytest
from pydantic import ValidationError

from brstudio.contracts.base import schema_version_of
from brstudio.contracts.render import Render
from brstudio.contracts.samples import sample_path
from tests.contracts.paths import with_value

VALID: dict[str, Any] = json.loads(sample_path("render").read_text())


def _validate(data: dict[str, Any]) -> Render:
    return Render.model_validate_json(json.dumps(data))


def test_render_schema_version_is_1_0() -> None:
    assert schema_version_of(Render) == "1.0"


def test_render_reads_the_sample() -> None:
    render = _validate(VALID)

    assert (render.export, render.file.path, render.spec.fps) == (
        "master",
        "renders/master-9c9c9c9c.mp4",
        30.0,
    )


@pytest.mark.parametrize("path", ["video/master.mp4", "renders/old/master.mp4", "master.mp4"])
def test_render_must_sit_directly_in_the_renders_folder(path: str) -> None:
    with pytest.raises(ValidationError, match="must be directly in renders/"):
        _validate(with_value(VALID, "file.path", path))


@pytest.mark.parametrize(
    ("path", "value"),
    [
        ("spec.fps", 0),
        ("spec.duration_s", 0),
        ("spec.resolution.height", 0),
        ("spec.sample_rate_hz", 100),
        ("spec.video_codec", " "),
        ("export", "Master"),
    ],
)
def test_render_rejects_an_impossible_value(path: str, value: object) -> None:
    with pytest.raises(ValidationError, match=path.rsplit(".", 1)[-1]):
        _validate(with_value(VALID, path, value))
