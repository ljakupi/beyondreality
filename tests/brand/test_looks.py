"""The style test's looks (#140): four illustrated looks beside realism, with their prompts."""

import re
from pathlib import Path

import pytest

from brstudio.brand.bible import DEFAULT_PATH, load_brand_bible, look_model_problems, missing_files
from brstudio.config.models import load_models
from brstudio.contracts.brand import LookMotion

REPO = Path(__file__).resolve().parents[2]
COMMITTED = REPO / DEFAULT_PATH
LOOKS_DIR = COMMITTED.parent / "looks"
ILLUSTRATED = ("luminous-flat", "painterly-matte", "retro-scifi", "stylised-3d")
# Each look's prompts, written for the style test's paid steps.
PROMPT_FILES = ("style-frame.txt", "test-shot.txt")
# Inspired by, never copying: no prompt names the studio, its artists or its mascot (#140).
BANNED = re.compile(
    r"kurzgesagt|in a nutshell|dettmer|ghibli|pixar|disney|dreamworks|illumination entertainment"
    r"|artstation|\bmascot|\bduck\b",
    re.IGNORECASE,
)


def _texts() -> dict[str, str]:
    """Every look's words and prompt files, by where they come from."""
    bible = load_brand_bible(COMMITTED)
    texts = {
        f"looks.{name}": f"{look.lead_in} {look.style}"
        for name, look in bible.looks.items()
        if name in ILLUSTRATED
    }
    texts |= {str(path.relative_to(REPO)): path.read_text() for path in LOOKS_DIR.rglob("*.txt")}
    return texts


def test_committed_bible_has_the_four_illustrated_looks_beside_realism() -> None:
    bible = load_brand_bible(COMMITTED)

    assert set(bible.looks) == {"cinematic-realism", *ILLUSTRATED}


@pytest.mark.parametrize("name", ILLUSTRATED)
def test_each_illustrated_look_is_animated(name: str) -> None:
    assert load_brand_bible(COMMITTED).looks[name].motion is LookMotion.ANIMATED


@pytest.mark.parametrize("name", ILLUSTRATED)
@pytest.mark.parametrize("prompt", PROMPT_FILES)
def test_each_illustrated_look_has_its_prompts(name: str, prompt: str) -> None:
    text = (LOOKS_DIR / name / prompt).read_text(encoding="utf-8")

    assert text.strip()


def test_the_shoot_out_has_its_motion_prompt() -> None:
    assert (LOOKS_DIR / "luminous-flat" / "shootout-motion.txt").read_text().strip()


def test_no_look_names_a_studio_an_artist_or_a_mascot() -> None:
    found = {where: m.group(0) for where, text in _texts().items() if (m := BANNED.search(text))}

    assert found == {}


def test_committed_bible_and_its_looks_check_clean() -> None:
    bible = load_brand_bible(COMMITTED)

    assert missing_files(bible, COMMITTED.parent) == []
    assert look_model_problems(bible, load_models()) == []
