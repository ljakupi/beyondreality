import copy
import json
from typing import Any

import pytest
from pydantic import ValidationError

from brstudio.contracts.brand import BrandBible, LookMotion, Pillar
from brstudio.db.models.enums import Pillar as DbPillar

VOICE_SETTINGS = {
    "stability": 0.5,
    "similarity_boost": 0.75,
    "style": 0.0,
    "use_speaker_boost": True,
    "speed": 1.0,
}

REALISM: dict[str, Any] = {
    "style": "Cinematic grade, rich contrast, fine 65 mm film grain",
    "lead_in": "Film still from a large-format science documentary:",
    "references": [],
    "motion": "restrained",
    "image_model": "higgsfield_image",
    "video_model": "higgsfield_video",
}
FLAT: dict[str, Any] = {
    "style": "Flat vector shapes, soft gradients, in the style of @image_1",
    "lead_in": "Flat vector illustration, like @image_1:",
    "references": ["looks/luminous-flat/style.png", "looks/luminous-flat/probe.jpg"],
    "motion": "animated",
    "image_model": "higgsfield_image_references",
    "video_model": "higgsfield_video_seedance",
}

VALID: dict[str, Any] = {
    "schema_version": "2.1",
    "narrator": {
        "primary": {"voice_id": "21m00Tcm4TlvDq8ikWAM", "name": "Main", "settings": VOICE_SETTINGS},
        "backup": {"voice_id": "placeholder-backup", "name": "Backup", "settings": VOICE_SETTINGS},
    },
    "look": {
        "lut": "luts/br_cinematic.cube",
        "palette": {"background": "#0B0E14", "text": "#F2F2F2", "accent": "#E0A526"},
        "fonts": {"title": {"family": "Inter"}, "body": {"family": "Inter", "file": "Inter.ttf"}},
        "title_styles": {
            "chapter": {
                "font": "title",
                "size_px": 72,
                "color": "text",
                "position": "center",
                "fade_s": 0.5,
            }
        },
    },
    "pacing": {
        "words_per_minute": 150,
        "shot_seconds": {"min": 3.0, "max": 8.0},
        "hook_window_s": 15.0,
        "shorts_hook_window_s": 2.0,
    },
    "looks": {"cinematic-realism": REALISM, "luminous-flat": FLAT},
    "default_look": "cinematic-realism",
    "audio": {"loudness_lufs": -14.0},
    "pillars": {"mix": {"science": 0.40, "future": 0.35, "history": 0.25}},
    "banned": {"words": ["shocking"], "claims": ["Scientists are baffled"]},
    "ai_disclosure": "Visuals and narration in this video are AI-generated.",
}


def _validate(data: dict[str, Any]) -> BrandBible:
    return BrandBible.model_validate_json(json.dumps(data))


def _with(path: str, value: Any) -> dict[str, Any]:
    """A deep copy of VALID with the dotted `path` set to `value`."""
    data = copy.deepcopy(VALID)
    *parents, last = path.split(".")
    target = data
    for key in parents:
        target = target[key]
    target[last] = value
    return data


def test_brand_bible_accepts_a_complete_bible() -> None:
    bible = _validate(VALID)

    assert bible.audio.loudness_lufs == -14.0
    assert bible.pillars.mix[Pillar.SCIENCE] == 0.40
    assert bible.look.title_styles["chapter"].font == "title"


def test_brand_bible_names_its_looks_and_the_default() -> None:
    bible = _validate(VALID)

    assert (sorted(bible.looks), bible.default_look) == (
        ["cinematic-realism", "luminous-flat"],
        "cinematic-realism",
    )


def test_brand_bible_reads_each_looks_fields() -> None:
    flat = _validate(VALID).looks["luminous-flat"]

    assert (flat.motion, flat.references, flat.image_model, flat.video_model) == (
        LookMotion.ANIMATED,
        ("looks/luminous-flat/style.png", "looks/luminous-flat/probe.jpg"),
        "higgsfield_image_references",
        "higgsfield_video_seedance",
    )


def test_brand_bible_look_reads_its_own_exclusions() -> None:
    bible = _validate(_with("looks.luminous-flat.avoid", "a photograph"))

    assert bible.looks["luminous-flat"].avoid == "a photograph"


def test_brand_bible_look_without_exclusions_has_none() -> None:
    assert _validate(VALID).looks["cinematic-realism"].avoid is None


def test_brand_bible_look_counts_the_references_its_words_name() -> None:
    flat = _validate(VALID).looks["luminous-flat"]

    assert flat.named_references == frozenset({1})


def test_brand_bible_pillars_match_the_database_enum() -> None:
    assert [p.value for p in Pillar] == [p.value for p in DbPillar]


def test_brand_bible_reports_placeholder_voices() -> None:
    bible = _validate(VALID)

    assert (bible.narrator.primary.is_placeholder, bible.narrator.backup.is_placeholder) == (
        False,
        True,
    )


@pytest.mark.parametrize(
    ("path", "value", "message"),
    [
        ("pillars.mix", {"science": 0.5, "future": 0.35, "history": 0.25}, "add up to 1"),
        ("pillars.mix", {"science": 0.65, "future": 0.35}, "every pillar"),
        ("pillars.mix", {"science": 0.4, "future": 0.35, "art": 0.25}, "mix"),
        ("narrator.backup.voice_id", "21m00Tcm4TlvDq8ikWAM", "backup voice must differ"),
        ("narrator.primary.voice_id", "not a voice", "voice_id"),
        ("narrator.primary.settings.speed", 1.5, "speed"),
        ("look.title_styles.chapter.font", "headline", "font 'headline'"),
        ("look.title_styles.chapter.color", "gold", "color 'gold'"),
        ("look.palette.text", "white", "palette"),
        ("look.lut", "luts/br_cinematic.png", "lut"),
        ("look.lut", "/etc/br.cube", "lut"),
        ("look.lut", "../br.cube", "lut"),
        ("look.fonts.body.file", "Inter.woff2", "file"),
        ("pacing.shot_seconds", {"min": 8.0, "max": 3.0}, "shorter than the longest"),
        ("pacing.words_per_minute", 400, "words_per_minute"),
        ("audio.loudness_lufs", 0.0, "loudness_lufs"),
        ("banned.words", ["shocking", "Shocking"], "duplicate"),
        ("banned.claims", ["  "], "claims"),
        ("ai_disclosure", "", "ai_disclosure"),
        ("looks.cinematic-realism.style", "   ", "style"),
        ("looks.cinematic-realism.lead_in", "", "lead_in"),
        ("looks.cinematic-realism.motion", "wild", "motion"),
        ("looks.cinematic-realism.image_model", "Higgsfield Image", "image_model"),
        ("looks.luminous-flat.references", ["looks/other-look/style.png"], "luminous-flat/"),
        ("looks.luminous-flat.references", ["looks/luminous-flat/style.gif"], "references"),
        ("looks.luminous-flat.references", ["looks/luminous-flat/../x.png"], "references"),
        (
            "looks.luminous-flat.references",
            ["looks/luminous-flat/a.png", "looks/luminous-flat/a.png"],
            "duplicate reference",
        ),
        ("looks.luminous-flat.lead_in", "Like @image_3:", "@image_3"),
        ("looks.cinematic-realism.lead_in", "Like @image_1:", "@image_1"),
        ("looks", {}, "looks"),
        ("default_look", "missing-look", "default_look 'missing-look'"),
        ("schema_version", "1.1", "schema_version"),
        ("schema_version", "3.0", "schema_version"),
    ],
)
def test_brand_bible_rejects_an_invalid_value(path: str, value: Any, message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        _validate(_with(path, value))


@pytest.mark.parametrize("name", ["Cinematic", "cinematic_realism", "-flat", "flat-", "a--b"])
def test_brand_bible_rejects_a_look_name_that_isnt_kebab_case(name: str) -> None:
    data = _with("looks", {name: REALISM})
    data["default_look"] = name

    with pytest.raises(ValidationError, match="looks"):
        _validate(data)


def test_brand_bible_rejects_unknown_fields() -> None:
    with pytest.raises(ValidationError, match="Extra inputs"):
        _validate(_with("audio.true_peak_db", -1.0))


def _described(spec: dict[str, Any], defs: dict[str, Any]) -> bool:
    # Pydantic leaves out a field description that repeats its model's docstring, which the
    # referenced definition then carries.
    target = defs.get(spec.get("$ref", "").removeprefix("#/$defs/"), {})
    return "description" in spec or "description" in target


def test_brand_bible_documents_every_field() -> None:
    schema = BrandBible.model_json_schema()
    defs = schema["$defs"]
    undocumented = [
        f"{name}.{field}"
        for name, definition in [("BrandBible", schema), *defs.items()]
        if definition.get("type") == "object"
        for field, spec in definition.get("properties", {}).items()
        if not _described(spec, defs)
    ]

    assert undocumented == []
