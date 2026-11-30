from decimal import Decimal

import pytest

from brstudio.config.secrets import Secret
from brstudio.errors import UnusableInputError
from brstudio.providers.higgsfield.common import authorization
from brstudio.providers.higgsfield.costs import image_usd, video_usd
from brstudio.providers.higgsfield.wire import (
    RequestStatus,
    aspect_ratio,
    image_content_type,
    is_request_id,
    resolution,
    video_params,
    whole_seconds,
)
from tests.providers.higgsfield.harness import PNG_1X1, REGISTRY


@pytest.mark.parametrize(
    ("width", "height", "ratio"),
    [(1920, 1080, "16:9"), (1080, 1920, "9:16"), (1024, 1024, "1:1"), (1440, 1080, "4:3")],
)
def test_aspect_ratio_names_the_shape_soul_makes(width: int, height: int, ratio: str) -> None:
    assert aspect_ratio(width, height) == ratio


def test_aspect_ratio_refuses_a_shape_soul_does_not_make() -> None:
    with pytest.raises(UnusableInputError, match=r"2560x1080 .*16:9"):
        aspect_ratio(2560, 1080)


@pytest.mark.parametrize(
    ("width", "height", "expected"),
    [(1280, 720, "720p"), (512, 512, "720p"), (1920, 1080, "1080p"), (1080, 1350, "1080p")],
)
def test_resolution_follows_the_short_edge(width: int, height: int, expected: str) -> None:
    assert resolution(width, height) == expected


@pytest.mark.parametrize(("seconds", "whole"), [(3.0, 3), (3.0000001, 3), (3.01, 4), (4.5, 5)])
def test_whole_seconds_rounds_up_but_ignores_float_noise(seconds: float, whole: int) -> None:
    assert whole_seconds(seconds) == whole


@pytest.mark.parametrize(
    ("data", "mime"),
    [
        (PNG_1X1, "image/png"),
        (b"\xff\xd8\xff\xe0 jfif", "image/jpeg"),
        (b"RIFF\x00\x00\x00\x00WEBPVP8 ", "image/webp"),
    ],
)
def test_image_content_type_reads_the_leading_bytes(data: bytes, mime: str) -> None:
    assert image_content_type(data) == mime


def test_video_params_name_the_keyframe_by_its_input_role() -> None:
    params = video_params(endpoint="some/endpoint", prompt="p", duration_s=5)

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


@pytest.mark.parametrize(
    ("value", "usable"),
    [("d7e6c0f3-6699-4f6c-bb45-2ad7fd9158ff", True), ("../x", False), ("a/b", False), ("", False)],
)
def test_is_request_id_allows_only_a_path_safe_id(value: str, usable: bool) -> None:
    assert is_request_id(value) is usable


def test_request_status_ignores_fields_it_does_not_use() -> None:
    parsed = RequestStatus.model_validate(
        {"status": "completed", "video": {"url": "https://x.test/v.mp4"}, "expires_at": "later"}
    )

    assert parsed.video is not None
    assert parsed.video.url == "https://x.test/v.mp4"


def test_authorization_joins_id_and_secret_after_key() -> None:
    assert authorization(Secret(" id:sec ")).reveal() == "Key id:sec"


def test_authorization_stays_masked() -> None:
    assert str(authorization(Secret("id:sec"))) == "***"


def test_image_usd_is_the_price_of_one_image() -> None:
    assert image_usd(REGISTRY.get("higgsfield_image")) == Decimal("0.0032")


@pytest.mark.parametrize(("seconds", "usd"), [(3, "0.3360"), (10, "1.1200")])
def test_video_usd_is_the_price_per_second(seconds: int, usd: str) -> None:
    assert video_usd(REGISTRY.get("higgsfield_video"), seconds) == Decimal(usd)
