"""Load and check `brand/brand_bible.yaml`, which every stage reads for voice, look and pacing."""

from pathlib import Path

from pydantic import ValidationError

from brstudio.config.models import ModelRegistry, ModelSpec, PriceUnit
from brstudio.config.yaml_file import read_yaml_as_json
from brstudio.contracts.base import validation_problems
from brstudio.contracts.brand import BrandBible, FilmLook
from brstudio.errors import BrandBibleError, YamlFileError

DEFAULT_PATH = Path("brand") / "brand_bible.yaml"


def load_brand_bible(path: Path) -> BrandBible:
    """Parse and validate the bible, raising BrandBibleError with every problem found.

    The YAML is turned into JSON and validated as JSON, so the contract stays strict (ADR 0008)
    while YAML lists still become arrays. Values JSON can't hold, such as dates, are rejected.
    """
    try:
        text = read_yaml_as_json(path)
    except YamlFileError as error:
        raise BrandBibleError(path, (error.problem,)) from error
    try:
        return BrandBible.model_validate_json(text)
    except ValidationError as error:
        raise BrandBibleError(path, tuple(validation_problems(error))) from error


def missing_files(bible: BrandBible, base_dir: Path) -> list[str]:
    """List each file the bible refers to that doesn't exist, relative to `base_dir`."""
    referenced = [("look.lut", bible.look.lut)]
    referenced += [
        (f"look.fonts.{role}.file", font.file)
        for role, font in bible.look.fonts.items()
        if font.file is not None
    ]
    referenced += [
        (f"looks.{name}.references[{index}]", path)
        for name, look in bible.looks.items()
        for index, path in enumerate(look.references)
    ]
    return [
        f"{where}: {base_dir / relative} not found"
        for where, relative in referenced
        if not (base_dir / relative).is_file()
    ]


def placeholder_warnings(bible: BrandBible) -> list[str]:
    """Warn about values that are fine for now but must change before the first real video."""
    voices = (("primary", bible.narrator.primary), ("backup", bible.narrator.backup))
    return [
        f"the narrator {role} voice is a placeholder ({voice.voice_id}). Choose the ElevenLabs "
        "voice and check its commercial terms before video #1."
        for role, voice in voices
        if voice.is_placeholder
    ]


def look_model_problems(bible: BrandBible, registry: ModelRegistry) -> list[str]:
    """Each look's models that aren't in `registry`, or don't fit the look.

    An image model must make images and a video model video. Only a reference-image model (one
    with `max_images`) takes references, and it needs at least one, up to its `max_images`.
    """
    problems: list[str] = []
    for name, look in bible.looks.items():
        where = f"looks.{name}"
        image = _spec(registry, look.image_model)
        video = _spec(registry, look.video_model)
        if image is None:
            problems.append(f"{where}.image_model: {look.image_model!r} isn't in models.yaml")
        elif PriceUnit.IMAGE not in image.prices:
            problems.append(f"{where}.image_model: {look.image_model!r} doesn't make images")
        else:
            problems += _reference_problems(where, look, image)
        if video is None:
            problems.append(f"{where}.video_model: {look.video_model!r} isn't in models.yaml")
        elif PriceUnit.VIDEO_SECOND not in video.prices:
            problems.append(f"{where}.video_model: {look.video_model!r} doesn't make video")
    return problems


def _spec(registry: ModelRegistry, key: str) -> ModelSpec | None:
    return registry.models.get(key)


def _reference_problems(where: str, look: FilmLook, image: ModelSpec) -> list[str]:
    """Whether `look`'s references suit its image model: none, or within its `max_images`."""
    count, most, model = len(look.references), image.limits.max_images, look.image_model
    if most is None:
        if count:
            return [
                f"{where}.references: {model!r} takes no reference images; use a "
                "reference-image model or drop the references"
            ]
        return []
    if count == 0:
        return [f"{where}.references: {model!r} needs at least one reference image"]
    if count > most:
        return [f"{where}.references: {model!r} takes at most {most} reference images, not {count}"]
    return []


def reference_warnings(bible: BrandBible) -> list[str]:
    """Warn about references a look's words never name: the image model may not follow them."""
    return [
        f"look {name}: reference {number} ({path}) isn't named in its lead-in or style "
        f"(@image_{number}), so the image model may not follow it"
        for name, look in bible.looks.items()
        for number, path in enumerate(look.references, start=1)
        if number not in look.named_references
    ]
