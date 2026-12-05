"""The channel's looks (#140, ADR 0033): painterly matte by default, realism kept for its films."""

import re
from pathlib import Path

from brstudio.brand.bible import DEFAULT_PATH, load_brand_bible
from brstudio.contracts.brand import LookMotion

REPO = Path(__file__).resolve().parents[2]
COMMITTED = REPO / DEFAULT_PATH
LOOKS_DIR = COMMITTED.parent / "looks"
# Inspired by, never copying: no prompt names a studio, its artists or a mascot (#140).
BANNED = re.compile(
    r"kurzgesagt|in a nutshell|dettmer|ghibli|pixar|disney|dreamworks|illumination entertainment"
    r"|artstation|\bmascot|\bduck\b",
    re.IGNORECASE,
)


def _texts() -> dict[str, str]:
    """Every look's words and prompt files, by where they come from."""
    bible = load_brand_bible(COMMITTED)
    texts = {f"looks.{name}": f"{look.lead_in} {look.style}" for name, look in bible.looks.items()}
    texts |= {str(path.relative_to(REPO)): path.read_text() for path in LOOKS_DIR.rglob("*.txt")}
    return texts


def test_committed_bible_has_painterly_matte_and_realism() -> None:
    bible = load_brand_bible(COMMITTED)

    assert set(bible.looks) == {"cinematic-realism", "painterly-matte"}


def test_committed_bible_defaults_to_painterly_matte() -> None:
    bible = load_brand_bible(COMMITTED)

    assert bible.default_look == "painterly-matte"


def test_painterly_matte_is_animated_from_its_style_swatch() -> None:
    look = load_brand_bible(COMMITTED).looks["painterly-matte"]

    assert (look.motion, look.references) == (
        LookMotion.ANIMATED,
        ("looks/painterly-matte/style.jpg",),
    )


def test_looks_folder_holds_only_the_reference_images_the_bible_uses() -> None:
    # Every film shares only the style (#152): no film's prompts or test material live in brand/.
    bible = load_brand_bible(COMMITTED)
    used = {reference for look in bible.looks.values() for reference in look.references}

    held = {
        str(path.relative_to(COMMITTED.parent)) for path in LOOKS_DIR.rglob("*") if path.is_file()
    }

    assert held == used


def test_no_look_names_a_studio_an_artist_or_a_mascot() -> None:
    found = {where: m.group(0) for where, text in _texts().items() if (m := BANNED.search(text))}

    assert found == {}
