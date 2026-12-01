from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

import brstudio.config
from brstudio.config.models import (
    DEFAULT_MODELS_PATH,
    Billing,
    Limits,
    ModelRegistry,
    PriceUnit,
    Provider,
    load_models,
)
from brstudio.db.models.enums import ProviderName
from brstudio.errors import ModelRegistryError, UnknownModelError

REGISTRY = """\
models:
  motion_video:
    provider: higgsfield
    model_id: vendor-video-1
    billing: metered
    prices: {video_second: 0.042}
    limits: {min_clip_s: 2, max_clip_s: 10}
    priced_at: "2026-11-29"
    source: https://example.com/pricing
  script_llm:
    provider: openai
    model_id: vendor-text-1
    billing: metered
    prices: {input_mtok: "1.25", output_mtok: 10}
    priced_at: "2026-11-30"
    source: https://example.com/llm-pricing
  narration:
    provider: elevenlabs
    model_id: vendor-voice-1
    billing: subscription
    prices: {kchar: 0.1}
    limits: {max_chars: 5000, min_speed: 0.7, max_speed: 1.2}
    priced_at: "2026-11-30"
    source: https://example.com/tts-pricing
"""


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "models.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def _load(tmp_path: Path, text: str = REGISTRY) -> ModelRegistry:
    return load_models(_write(tmp_path, text))


def test_load_models_reads_each_entry(tmp_path: Path) -> None:
    spec = _load(tmp_path).get("motion_video")

    assert (spec.provider, spec.model_id, spec.billing) == (
        Provider.HIGGSFIELD,
        "vendor-video-1",
        Billing.METERED,
    )
    assert (spec.limits.min_clip_s, spec.limits.max_clip_s) == (2.0, 10.0)
    assert spec.priced_at == date(2026, 11, 29)


def test_load_models_reads_prices_as_exact_decimals(tmp_path: Path) -> None:
    prices = _load(tmp_path).get("script_llm").prices

    assert prices == {PriceUnit.INPUT_MTOK: Decimal("1.25"), PriceUnit.OUTPUT_MTOK: Decimal("10")}
    assert _load(tmp_path).get("motion_video").prices[PriceUnit.VIDEO_SECOND] == Decimal("0.042")


def test_load_models_reads_vision_limits_and_cache_write_prices(tmp_path: Path) -> None:
    text = REGISTRY + (
        "  critic:\n"
        "    provider: anthropic\n"
        "    model_id: vendor-critic-1\n"
        "    billing: metered\n"
        "    prices: {input_mtok: 4, cache_write_mtok: 5, output_mtok: 20}\n"
        "    limits: {max_images: 600, max_image_tokens: 4784}\n"
        '    priced_at: "2026-11-30"\n'
        "    source: https://example.com/critic-pricing\n"
    )

    spec = _load(tmp_path, text).get("critic")

    assert (spec.limits.max_images, spec.limits.max_image_tokens) == (600, 4784)
    assert spec.prices[PriceUnit.CACHE_WRITE_MTOK] == Decimal("5")


def test_model_without_limits_has_none(tmp_path: Path) -> None:
    assert _load(tmp_path).get("script_llm").limits.max_clip_s is None


def test_unknown_registry_key_raises_and_names_the_known_keys(tmp_path: Path) -> None:
    with pytest.raises(UnknownModelError, match="'hero_video'") as caught:
        _load(tmp_path).get("hero_video")

    assert "motion_video, narration, script_llm" in str(caught.value)
    assert caught.value.key == "hero_video"


def test_registry_lists_its_keys_in_order(tmp_path: Path) -> None:
    assert _load(tmp_path).keys() == ("motion_video", "narration", "script_llm")


@pytest.mark.parametrize(
    ("old", "new", "where"),
    [
        ("provider: higgsfield", "provider: midjourney", "models.motion_video.provider"),
        ("billing: metered\n    prices: {video", "billing: free\n    prices: {video", "billing"),
        ("{video_second: 0.042}", "{video_minute: 0.042}", "models.motion_video.prices"),
        ("{video_second: 0.042}", "{video_second: -0.01}", "models.motion_video.prices"),
        ("{video_second: 0.042}", "{}", "models.motion_video.prices"),
        ("model_id: vendor-video-1", 'model_id: " "', "models.motion_video.model_id"),
        ("source: https://example.com/pricing", "source: pricing page", "source"),
        ('priced_at: "2026-11-29"', 'priced_at: "last week"', "priced_at"),
        ("max_clip_s: 10", "max_clip_s: 0", "max_clip_s"),
        ("  motion_video:", "  Motion Video:", "models.Motion Video.[key]"),
        (
            "    billing: metered\n    prices: {video",
            "    vendor: x\n    billing: metered\n    prices: {video",
            "vendor",
        ),
    ],
)
def test_load_models_names_each_problem(tmp_path: Path, old: str, new: str, where: str) -> None:
    assert old in REGISTRY

    with pytest.raises(ModelRegistryError) as caught:
        _load(tmp_path, REGISTRY.replace(old, new, 1))

    assert any(where in problem for problem in caught.value.problems), caught.value.problems


def test_load_models_rejects_limits_where_min_is_not_below_max(tmp_path: Path) -> None:
    with pytest.raises(ModelRegistryError) as caught:
        _load(tmp_path, REGISTRY.replace("min_clip_s: 2", "min_clip_s: 10"))

    assert any("min_clip_s must be below max_clip_s" in p for p in caught.value.problems)


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("models: {a: 1}\nmodels: {}\n", "duplicate key 'models'"),
        ("models: [\n", "line"),
        ("models: {}\npriced: 2026-11-29\n", "quote dates"),
    ],
)
def test_load_models_reports_yaml_problems(tmp_path: Path, text: str, problem: str) -> None:
    with pytest.raises(ModelRegistryError) as caught:
        _load(tmp_path, text)

    assert problem in caught.value.problems[0]


def test_load_models_reports_a_missing_file(tmp_path: Path) -> None:
    with pytest.raises(ModelRegistryError, match="not a valid model registry") as caught:
        load_models(tmp_path / "absent.yaml")

    assert "can't read the file" in caught.value.problems[0]


def test_the_shipped_registry_is_valid() -> None:
    assert isinstance(load_models(DEFAULT_MODELS_PATH), ModelRegistry)


def test_the_default_registry_is_the_file_shipped_in_the_package() -> None:
    assert Path(brstudio.config.__file__).parent / "models.yaml" == DEFAULT_MODELS_PATH
    assert DEFAULT_MODELS_PATH.is_file()


def test_provider_matches_the_database_enum() -> None:
    assert {p.value for p in Provider} == {p.value for p in ProviderName}


def test_registry_is_read_only(tmp_path: Path) -> None:
    registry = _load(tmp_path)

    with pytest.raises(TypeError):
        registry.models["other"] = registry.get("narration")  # type: ignore[index]


def test_registry_reads_a_providers_concurrency_limit(tmp_path: Path) -> None:
    registry = _load(tmp_path, REGISTRY + "providers:\n  higgsfield: {max_concurrent: 3}\n")

    assert registry.max_concurrent(Provider.HIGGSFIELD) == 3


def test_registry_runs_one_call_at_a_time_for_a_provider_without_a_limit(tmp_path: Path) -> None:
    assert _load(tmp_path).max_concurrent(Provider.OPENAI) == 1


def test_load_models_rejects_a_concurrency_limit_below_one(tmp_path: Path) -> None:
    text = REGISTRY + "providers:\n  higgsfield: {max_concurrent: 0}\n"

    with pytest.raises(ModelRegistryError, match=r"providers\.higgsfield\.max_concurrent"):
        _load(tmp_path, text)


def test_the_shipped_registry_limits_higgsfield_concurrency() -> None:
    assert Provider.HIGGSFIELD in load_models().providers


def test_load_models_reads_a_voice_models_speed_range(tmp_path: Path) -> None:
    limits = _load(tmp_path).get("narration").limits

    assert (limits.min_speed, limits.max_speed) == (0.7, 1.2)


def test_a_model_without_a_speed_range_has_none(tmp_path: Path) -> None:
    limits = _load(tmp_path).get("motion_video").limits

    assert (limits.min_speed, limits.max_speed) == (None, None)


@pytest.mark.parametrize(
    ("speeds", "problem"),
    [
        pytest.param("min_speed: 0.7", "set min_speed and max_speed together", id="min-only"),
        pytest.param("max_speed: 1.2", "set min_speed and max_speed together", id="max-only"),
        pytest.param(
            "min_speed: 1.2, max_speed: 0.7", "min_speed must be below max_speed", id="reversed"
        ),
    ],
)
def test_load_models_rejects_a_bad_speed_range(tmp_path: Path, speeds: str, problem: str) -> None:
    text = REGISTRY.replace("min_speed: 0.7, max_speed: 1.2", speeds)

    with pytest.raises(ModelRegistryError) as caught:
        _load(tmp_path, text)

    assert any(problem in p for p in caught.value.problems), caught.value.problems


def test_load_models_reads_a_request_format(tmp_path: Path) -> None:
    text = REGISTRY.replace(
        "model_id: vendor-video-1", "model_id: vendor-video-1\n    request_format: clip_body"
    )

    assert _load(tmp_path, text).get("motion_video").request_format == "clip_body"


def test_a_model_without_a_request_format_has_none(tmp_path: Path) -> None:
    assert _load(tmp_path).get("script_llm").request_format is None


def test_load_models_rejects_a_request_format_that_is_not_snake_case(tmp_path: Path) -> None:
    text = REGISTRY.replace(
        "model_id: vendor-video-1", "model_id: vendor-video-1\n    request_format: Clip-Body"
    )

    with pytest.raises(ModelRegistryError) as caught:
        _load(tmp_path, text)

    assert any("models.motion_video.request_format" in p for p in caught.value.problems)


def test_the_shipped_keyframe_model_is_kling_image_at_its_2k_list_price() -> None:
    spec = load_models(DEFAULT_MODELS_PATH).get("higgsfield_image")

    assert (spec.provider, spec.model_id, spec.request_format) == (
        Provider.HIGGSFIELD,
        "kling-image/v4.0/text-to-image",
        "kling_image",
    )
    assert spec.prices == {PriceUnit.IMAGE: Decimal("0.063")}
    assert spec.limits.max_chars == 50_000
    assert spec.priced_at == date(2026, 12, 1)
    assert str(spec.source) == "https://open.higgsfield.ai/models/kling-image/v4.0/text-to-image"


def test_the_shipped_clip_model_is_kling_video_at_its_1080p_list_price() -> None:
    spec = load_models(DEFAULT_MODELS_PATH).get("higgsfield_video")

    assert (spec.provider, spec.model_id, spec.request_format) == (
        Provider.HIGGSFIELD,
        "kling-video/v4.0/image-to-video",
        "kling_resolution",
    )
    assert spec.prices == {PriceUnit.VIDEO_SECOND: Decimal("0.1879")}
    assert (spec.limits.min_clip_s, spec.limits.max_clip_s) == (3.0, 30.0)
    assert spec.priced_at == date(2026, 12, 1)
    assert str(spec.source) == "https://open.higgsfield.ai/models/kling-video/v4.0/image-to-video"


def test_the_shipped_narration_model_applies_voice_speed() -> None:
    spec = load_models(DEFAULT_MODELS_PATH).get("elevenlabs_tts")

    assert (spec.provider, spec.model_id) == (Provider.ELEVENLABS, "eleven_multilingual_v2")
    assert (spec.limits.min_speed, spec.limits.max_speed) == (0.7, 1.2)
    assert spec.prices[PriceUnit.KCHAR] > 0
    assert spec.limits.max_chars == 10_000


@pytest.mark.parametrize(
    ("min_speed", "max_speed", "speed", "works"),
    [
        pytest.param(0.7, 1.2, 0.7, True, id="lowest"),
        pytest.param(0.7, 1.2, 1.2, True, id="highest"),
        pytest.param(0.7, 1.2, 0.69, False, id="below"),
        pytest.param(0.7, 1.2, 1.21, False, id="above"),
        pytest.param(None, None, 1.0, True, id="default-without-a-range"),
        pytest.param(None, None, 0.9, False, id="any-other-without-a-range"),
    ],
)
def test_limits_speed_problem_accepts_the_inclusive_range_and_one_without_it(
    min_speed: float | None, max_speed: float | None, speed: float, works: bool
) -> None:
    limits = Limits(min_speed=min_speed, max_speed=max_speed)

    assert (limits.speed_problem(speed) is None) is works
