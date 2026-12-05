"""The live storyboard prompts hold nothing specific to one topic (#152, ADR 0034).

A worked example from one film shows up as its subject's words repeated far more than any other
content word: v5 named rings 31 times. So the rule is a frequency cap, not a list of banned
topics, and it catches any topic. Words the prompts legitimately repeat (common English and the
pipeline's own craft words) are listed in COMMON; adding one is a reviewed change, and a topic
noun never belongs there.
"""

import re
from collections import Counter

import pytest

from brstudio.stages import storyboard
from brstudio.stages.prompts import PROMPTS_ROOT

# The most times a content word may appear in one prompt file. Topic nouns in v6 stay at 5 or
# fewer (sky, sun, water, heart…), spread over examples from many fields.
LIMIT = 6
# Jinja tags and comments, which aren't words the model reads.
_TEMPLATE_TAG = re.compile(r"\{[%{#].*?[%}#]\}", re.DOTALL)
_WORD = re.compile(r"[a-z]+")
# Common English, and the craft words a storyboard prompt is about. "wave" is here for the motion
# rules (solid things never wave). "cloud" is environment vocabulary in the motion rules (clouds
# drift) and in two examples from different fields (a storm, a tunnel breakthrough's dust).
COMMON = frozenset(
    {
        # common English
        "about", "appear", "back", "behind", "below", "change", "come", "describe", "down",
        "each", "every", "example", "fall", "familiar", "first", "from", "idea", "into", "keep",
        "leave", "like", "make", "name", "never", "nothing", "only", "over", "real", "same",
        "second", "show", "small", "something", "stay", "that", "their", "them", "they", "thing",
        "this", "through", "toward", "turn", "what", "when", "where", "with", "word", "write",
        # the craft: shots, light, motion and the pipeline's own terms
        "camera", "cloud", "colour", "dark", "draw", "film", "foreground", "frame", "ground",
        "hero", "image", "keyframe", "layer", "lead", "light", "line", "look", "model",
        "motion", "move", "narration", "negative", "night", "note", "pace", "physics",
        "pitfalls", "prompt", "scale", "scene", "shadow", "shape", "shot", "still",
        "storyboard", "style", "subject", "text", "video", "visual", "wave",
    }
)  # fmt: skip


def dominant_words(text: str, limit: int = LIMIT) -> dict[str, int]:
    """Content words of four or more letters used more than `limit` times in `text`, a plural
    counted with its singular, leaving out COMMON. Only "-s" plurals merge ("-es" ones count
    apart), which is close enough for a cap."""
    words = Counter(w for w in _WORD.findall(_TEMPLATE_TAG.sub(" ", text).lower()) if len(w) >= 4)
    merged: Counter[str] = Counter()
    for word, count in words.items():
        merged[word[:-1] if word.endswith("s") and word[:-1] in words else word] += count
    return {w: n for w, n in merged.items() if n > limit and w not in COMMON}


def _prompt(name: str) -> str:
    return (PROMPTS_ROOT / f"{name}.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("name", [storyboard.PROMPT, storyboard.SCENES_PROMPT])
def test_live_storyboard_prompts_have_no_dominant_topic_word(name: str) -> None:
    assert dominant_words(_prompt(name)) == {}


def test_dominant_words_catches_v5s_rings_worked_example() -> None:
    found = dominant_words(_prompt("storyboard/storyboard.v5"))

    assert {"ring", "earth"} <= set(found)


def test_dominant_words_counts_a_plural_with_its_singular() -> None:
    text = "whale whales " * 4  # 4 + 4 = 8 uses of one word

    assert dominant_words(text) == {"whale": 8}


def test_dominant_words_ignores_template_tags() -> None:
    text = "{% if chapter %}{% endif %}" * 10 + " shot" * 3

    assert dominant_words(text) == {}
