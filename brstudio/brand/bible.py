"""Load and check `brand/brand_bible.yaml`, which every stage reads for voice, look and pacing."""

from pathlib import Path

from pydantic import ValidationError

from brstudio.config.yaml_file import read_yaml_as_json
from brstudio.contracts.base import validation_problems
from brstudio.contracts.brand import BrandBible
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
