import json

import pytest

from brstudio.config.models import ModelSpec
from brstudio.errors import UnusableInputError, UnusableModelError
from brstudio.providers.higgsfield.bodies import (
    ImageFormat,
    VideoFormat,
    aspect_ratio,
    image_format,
    image_request,
    soul_resolution,
    still_resolution,
    video_format,
    video_params,
)
from tests.providers.higgsfield.harness import REGISTRY


def _with_format(request_format: str | None) -> ModelSpec:
    return REGISTRY.get("higgsfield_image").model_copy(update={"request_format": request_format})


@pytest.mark.parametrize(
    ("width", "height", "ratio"),
    [(1920, 1080, "16:9"), (1080, 1920, "9:16"), (1024, 1024, "1:1"), (1440, 1080, "4:3")],
)
def test_aspect_ratio_names_the_shape_soul_makes(width: int, height: int, ratio: str) -> None:
    assert aspect_ratio(ImageFormat.SOUL, width, height) == ratio


def test_aspect_ratio_refuses_a_shape_soul_does_not_make() -> None:
    with pytest.raises(UnusableInputError, match=r"2560x1080 .*Soul makes .*16:9"):
        aspect_ratio(ImageFormat.SOUL, 2560, 1080)


@pytest.mark.parametrize(
    ("width", "height", "ratio"), [(1920, 1080, "16:9"), (2016, 864, "21:9"), (1536, 2048, "3:4")]
)
def test_aspect_ratio_names_the_shape_kling_image_makes(
    width: int, height: int, ratio: str
) -> None:
    assert aspect_ratio(ImageFormat.KLING_IMAGE, width, height) == ratio


@pytest.mark.parametrize(
    ("width", "height", "expected"),
    [(1280, 720, "720p"), (512, 512, "720p"), (1920, 1080, "1080p"), (1080, 1350, "1080p")],
)
def test_soul_resolution_follows_the_short_edge(width: int, height: int, expected: str) -> None:
    assert soul_resolution(width, height) == expected


@pytest.mark.parametrize(("width", "height"), [(1280, 720), (1920, 1080), (2048, 1152)])
def test_still_resolution_is_2k_up_to_a_2048_pixel_long_edge(width: int, height: int) -> None:
    assert still_resolution(width, height) == "2k"


def test_still_resolution_refuses_a_size_priced_higher() -> None:
    with pytest.raises(UnusableInputError, match=r"3840x2160 is larger than the 2k still"):
        still_resolution(3840, 2160)


def test_kling_image_request_sends_only_the_documented_fields() -> None:
    body, params = image_request(
        ImageFormat.KLING_IMAGE, endpoint="e", prompt="p", width=1920, height=1080, seed=None
    )

    assert body == {"prompt": "p", "resolution": "2k", "aspect_ratio": "16:9"}
    assert params == {"endpoint": "e", "body": body}


def test_kling_image_request_hashes_a_seed_as_the_take_without_sending_it() -> None:
    body, params = image_request(
        ImageFormat.KLING_IMAGE, endpoint="e", prompt="p", width=1920, height=1080, seed=2
    )

    assert "seed" not in json.dumps(body)
    assert params == {"endpoint": "e", "body": body, "take": 2}


def test_soul_request_sends_the_seed_and_hashes_only_the_body() -> None:
    body, params = image_request(
        ImageFormat.SOUL, endpoint="e", prompt="p", width=1920, height=1080, seed=7
    )

    assert body["seed"] == 7
    assert params == {"endpoint": "e", "body": body}


def test_video_params_name_the_keyframe_by_its_input_role() -> None:
    params = video_params(
        VideoFormat.KLING_SOUND, endpoint="some/endpoint", prompt="p", duration_s=5
    )

    assert params == {
        "endpoint": "some/endpoint",
        "body": {
            "prompt": "p",
            "image_url": "input:keyframe",
            "duration": 5,
            "sound": "off",
            "cfg_scale": 0.5,
        },
    }


def test_kling_resolution_video_params_pin_1080p_sdr() -> None:
    params = video_params(VideoFormat.KLING_RESOLUTION, endpoint="e", prompt="p", duration_s=30)

    assert params == {
        "endpoint": "e",
        "body": {
            "prompt": "p",
            "image_url": "input:keyframe",
            "duration": 30,
            "resolution": "1080p",
            "dynamic_range": "sdr",
        },
    }


def test_reference_image_request_names_each_reference_by_its_input_role() -> None:
    body, params = image_request(
        ImageFormat.REFERENCE_IMAGE,
        endpoint="e",
        prompt="@image_1 in the style of @image_2",
        width=1920,
        height=1080,
        seed=None,
        references=2,
    )

    assert body == {
        "prompt": "@image_1 in the style of @image_2",
        "image_urls": ["input:reference_1", "input:reference_2"],
        "resolution": "2k",
        "aspect_ratio": "16:9",
    }
    assert params == {"endpoint": "e", "body": body}


def test_reference_image_request_hashes_a_seed_as_the_take_without_sending_it() -> None:
    body, params = image_request(
        ImageFormat.REFERENCE_IMAGE,
        endpoint="e",
        prompt="p",
        width=1920,
        height=1080,
        seed=4,
        references=1,
    )

    assert "seed" not in json.dumps(body)
    assert params["take"] == 4


def test_reference_image_request_needs_a_reference() -> None:
    with pytest.raises(UnusableInputError, match="needs at least one reference image"):
        image_request(
            ImageFormat.REFERENCE_IMAGE,
            endpoint="e",
            prompt="p",
            width=1920,
            height=1080,
            seed=None,
        )


@pytest.mark.parametrize("fmt", [ImageFormat.SOUL, ImageFormat.KLING_IMAGE])
def test_text_only_image_request_refuses_references(fmt: ImageFormat) -> None:
    with pytest.raises(UnusableInputError, match="takes no reference images"):
        image_request(
            fmt, endpoint="e", prompt="p", width=1920, height=1080, seed=None, references=1
        )


def test_kling_resolution_video_params_name_the_end_frame_by_its_input_role() -> None:
    params = video_params(
        VideoFormat.KLING_RESOLUTION, endpoint="e", prompt="p", duration_s=5, end_frame=True
    )

    assert params["body"] == {
        "prompt": "p",
        "image_url": "input:keyframe",
        "end_image_url": "input:end_frame",
        "duration": 5,
        "resolution": "1080p",
        "dynamic_range": "sdr",
    }


@pytest.mark.parametrize("end_frame", [False, True])
def test_seedance_video_params_pin_1080p_high_bitrate_and_no_audio(end_frame: bool) -> None:
    params = video_params(
        VideoFormat.SEEDANCE, endpoint="e", prompt="p", duration_s=4, end_frame=end_frame
    )

    expected: dict[str, object] = {
        "prompt": "p",
        "image_url": "input:keyframe",
        "duration": 4,
        "resolution": "1080p",
        "bitrate_mode": "high",
        "generate_audio": False,
    }
    if end_frame:
        expected["end_image_url"] = "input:end_frame"
    assert params == {"endpoint": "e", "body": expected}


def test_kling_sound_video_body_refuses_an_end_frame() -> None:
    with pytest.raises(UnusableInputError, match="kling_sound body takes no end frame"):
        video_params(
            VideoFormat.KLING_SOUND, endpoint="e", prompt="p", duration_s=5, end_frame=True
        )


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("soul", ImageFormat.SOUL),
        ("kling_image", ImageFormat.KLING_IMAGE),
        ("reference_image", ImageFormat.REFERENCE_IMAGE),
    ],
)
def test_image_format_reads_the_registry_entry(name: str, expected: ImageFormat) -> None:
    assert image_format("k", _with_format(name)) is expected


@pytest.mark.parametrize("name", [None, "kling_sound", "nano"])
def test_image_format_refuses_a_format_the_adapter_does_not_build(name: str | None) -> None:
    with pytest.raises(
        UnusableModelError,
        match=r"'k' has request_format .*builds soul, kling_image, reference_image",
    ):
        image_format("k", _with_format(name))


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("kling_sound", VideoFormat.KLING_SOUND),
        ("kling_resolution", VideoFormat.KLING_RESOLUTION),
        ("seedance", VideoFormat.SEEDANCE),
    ],
)
def test_video_format_reads_the_registry_entry(name: str, expected: VideoFormat) -> None:
    assert video_format("k", _with_format(name)) is expected


@pytest.mark.parametrize("name", [None, "kling_image"])
def test_video_format_refuses_a_format_the_adapter_does_not_build(name: str | None) -> None:
    with pytest.raises(UnusableModelError, match=r"builds kling_sound, kling_resolution, seedance"):
        video_format("k", _with_format(name))
