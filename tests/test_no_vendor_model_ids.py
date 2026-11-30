"""Red line 8: vendor model ids live in brstudio/config/models.yaml, never in Python code."""

import re
from pathlib import Path

import pytest

from brstudio.config.models import load_models

PACKAGE = Path(__file__).resolve().parents[1] / "brstudio"

# Shapes of vendor model ids, so the check bites even for models not in the registry yet.
ID_SHAPES = re.compile(
    r"""
    \b(?:gpt|chatgpt|o[1-9]|dall-e|whisper|tts|text-embedding)-[0-9a-z]   # OpenAI
    | \bclaude-[0-9a-z]                                                    # Anthropic
    | \b(?:eleven|scribe)_[a-z0-9]                                         # ElevenLabs
    | \b(?:kling|seedance|wan|minimax|hailuo|veo|soul)[-_ ]?v?[0-9]        # video and image
    """,
    re.IGNORECASE | re.VERBOSE,
)


def _python_files() -> list[Path]:
    return sorted(PACKAGE.rglob("*.py"))


@pytest.mark.parametrize(
    "text",
    [
        'model = "gpt-4o"',
        "claude-sonnet-4-5",
        "eleven_multilingual_v2",
        "scribe_v1",
        "Kling 2.5 on Higgsfield",
        "kling-v2-1",
        "seedance-1-pro",
        "o3-mini",
        "whisper-1",
    ],
)
def test_id_shapes_catch_vendor_model_ids(text: str) -> None:
    assert ID_SHAPES.search(text)


@pytest.mark.parametrize("text", ["describe(settings)", "Claude critic", "soul of the film"])
def test_id_shapes_ignore_ordinary_words(text: str) -> None:
    assert not ID_SHAPES.search(text)


def test_no_python_file_contains_a_vendor_model_id_shape() -> None:
    found = [
        f"{path.relative_to(PACKAGE.parent)}:{n}: {line.strip()}"
        for path in _python_files()
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1)
        if ID_SHAPES.search(line)
    ]

    assert found == [], "Move these to brstudio/config/models.yaml:\n" + "\n".join(found)


def test_no_python_file_contains_a_registered_model_id() -> None:
    ids = {spec.model_id for spec in load_models().models.values()}
    found = [
        f"{path.relative_to(PACKAGE.parent)}: {model_id}"
        for path in _python_files()
        for model_id in sorted(ids)
        if model_id in path.read_text(encoding="utf-8")
    ]

    assert found == []
