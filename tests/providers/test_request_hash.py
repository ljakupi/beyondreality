import re
from pathlib import Path
from typing import Any

import pytest

from brstudio.config.models import Provider
from brstudio.hashing import sha256_file
from brstudio.providers.request_hash import request_hash

KEYFRAME = "a" * 64
AUDIO = "b" * 64
PARAMS: dict[str, Any] = {
    "prompt": "Earth with a thin bright ring",
    "duration_s": 5,
    "camera": {"move": "push_in", "speed": 0.5},
    "seeds": [1, 2],
}


def _hash(**overrides: Any) -> str:
    fields: dict[str, Any] = {
        "provider": Provider.HIGGSFIELD,
        "model": "vendor-video-1",
        "params": PARAMS,
        "inputs": {"keyframe": KEYFRAME},
    }
    return request_hash(**(fields | overrides))


def test_request_hash_is_64_lowercase_hex() -> None:
    assert re.fullmatch(r"[0-9a-f]{64}", _hash())


def test_request_hash_is_pinned_so_cache_keys_never_drift() -> None:
    # Computed by hand: sha256 of the sorted, compact JSON of {"v": 1, provider, model, params,
    # inputs}. If this changes, every cached response is orphaned: bump FORMAT_VERSION instead.
    assert _hash() == "3f724b0d3cbe5905ad7af89d26f840e2845e4ca7fd2c5636c6681724d073bd55"


def test_request_hash_ignores_dict_ordering_at_every_level() -> None:
    reordered = {
        "seeds": [1, 2],
        "camera": {"speed": 0.5, "move": "push_in"},
        "duration_s": 5,
        "prompt": "Earth with a thin bright ring",
    }

    assert _hash(params=reordered) == _hash()


def test_request_hash_ignores_the_order_inputs_are_given_in() -> None:
    first = _hash(inputs={"keyframe": KEYFRAME, "audio": AUDIO})
    second = _hash(inputs={"audio": AUDIO, "keyframe": KEYFRAME})

    assert first == second


@pytest.mark.parametrize(
    "params",
    [
        PARAMS | {"prompt": "Earth with a thin bright ring."},
        PARAMS | {"duration_s": 6},
        PARAMS | {"camera": {"move": "push_in", "speed": 0.6}},
        PARAMS | {"seeds": [2, 1]},
        PARAMS | {"extra": None},
        {key: value for key, value in PARAMS.items() if key != "seeds"},
    ],
    ids=["text", "number", "nested", "list-order", "added", "removed"],
)
def test_request_hash_changes_when_any_param_changes(params: dict[str, Any]) -> None:
    assert _hash(params=params) != _hash()


@pytest.mark.parametrize(
    "overrides",
    [
        {"provider": Provider.OPENAI},
        {"model": "vendor-video-2"},
        {"inputs": {"keyframe": "c" * 64}},
        {"inputs": {"start_frame": KEYFRAME}},
        {"inputs": {}},
    ],
    ids=["provider", "model", "input-content", "input-role", "no-inputs"],
)
def test_request_hash_changes_with_provider_model_and_inputs(overrides: dict[str, Any]) -> None:
    assert _hash(**overrides) != _hash()


def test_request_hash_changes_when_an_input_file_changes(tmp_path: Path) -> None:
    image = tmp_path / "keyframe.png"
    image.write_bytes(b"frame one")
    before = _hash(inputs={"keyframe": sha256_file(image)})

    image.write_bytes(b"frame two")

    assert _hash(inputs={"keyframe": sha256_file(image)}) != before


def test_request_hash_without_inputs_equals_empty_inputs() -> None:
    assert request_hash(provider=Provider.OPENAI, model="m", params={}) == _hash(
        provider=Provider.OPENAI, model="m", params={}, inputs={}
    )


@pytest.mark.parametrize("digest", ["A" * 64, "a" * 63, "not-a-hash"])
def test_request_hash_rejects_an_input_that_is_not_a_sha256(digest: str) -> None:
    with pytest.raises(ValueError, match="input 'keyframe' must be a SHA-256"):
        _hash(inputs={"keyframe": digest})


def test_request_hash_rejects_a_blank_model() -> None:
    with pytest.raises(ValueError, match="model must not be blank"):
        _hash(model=" ")


@pytest.mark.parametrize("provider", ["OpenAI", "midjourney", ""])
def test_request_hash_rejects_a_provider_that_is_not_registered(provider: str) -> None:
    with pytest.raises(ValueError, match="is not a valid Provider"):
        _hash(provider=provider)


def test_request_hash_treats_a_provider_name_like_its_enum() -> None:
    assert _hash(provider="higgsfield") == _hash()
