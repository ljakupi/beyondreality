import json
import shutil
import subprocess
from pathlib import Path

import pytest

from brstudio.brand.bible import (
    DEFAULT_PATH,
    load_brand_bible,
    look_model_problems,
    missing_files,
    placeholder_warnings,
    reference_warnings,
)
from brstudio.config.models import load_models
from brstudio.contracts.brand import BrandBible, LookMotion
from brstudio.contracts.samples import sample_path
from brstudio.errors import BrandBibleError

REPO = Path(__file__).resolve().parents[2]
COMMITTED = REPO / DEFAULT_PATH
VALID_JSON = sample_path("brand_bible")


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "brand_bible.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def _valid_yaml(tmp_path: Path) -> Path:
    # JSON is YAML, so the valid contract fixture doubles as a valid YAML bible.
    return _write(tmp_path, VALID_JSON.read_text(encoding="utf-8"))


def test_load_brand_bible_reads_the_committed_file() -> None:
    bible = load_brand_bible(COMMITTED)

    assert bible.audio.loudness_lufs == -14
    assert bible.look.lut == "br_cinematic.cube"


def test_load_brand_bible_reads_the_default_realism_look_from_the_committed_file() -> None:
    bible = load_brand_bible(COMMITTED)
    realism = bible.looks[bible.default_look]

    assert (bible.default_look, realism.motion, realism.references) == (
        "cinematic-realism",
        LookMotion.RESTRAINED,
        (),
    )
    assert realism.style.startswith("Cinematic grade")
    assert realism.lead_in.startswith("Film still from a large-format science documentary")


def test_load_brand_bible_accepts_yaml_lists_as_arrays(tmp_path: Path) -> None:
    bible = load_brand_bible(_valid_yaml(tmp_path))

    assert bible.banned.words == ("shocking", "you won't believe")


def test_load_brand_bible_lists_each_validation_problem(tmp_path: Path) -> None:
    data = json.loads(VALID_JSON.read_text())
    data["audio"]["loudness_lufs"] = 0
    data["pillars"]["mix"]["science"] = 0.5
    path = _write(tmp_path, json.dumps(data))

    with pytest.raises(BrandBibleError) as caught:
        load_brand_bible(path)

    assert str(caught.value) == f"{path} is not a valid brand bible"
    assert caught.value.problems == (
        "audio.loudness_lufs: Input should be less than or equal to -5",
        "pillars: the pillar shares must add up to 1 (they add up to 1.10)",
    )


def test_load_brand_bible_rejects_duplicate_keys(tmp_path: Path) -> None:
    path = _write(tmp_path, "audio:\n  loudness_lufs: -14\naudio:\n  loudness_lufs: -16\n")

    with pytest.raises(BrandBibleError) as caught:
        load_brand_bible(path)

    assert caught.value.problems == ("line 3, column 1: duplicate key 'audio'",)


def test_load_brand_bible_reports_an_unhashable_key_as_a_problem(tmp_path: Path) -> None:
    path = _write(tmp_path, "? [a, b]\n: 1\n")

    with pytest.raises(BrandBibleError) as caught:
        load_brand_bible(path)

    assert caught.value.problems == ("line 1, column 3: found unhashable key",)


def test_load_brand_bible_supports_yaml_merge_keys(tmp_path: Path) -> None:
    # Anchors and merge keys are a natural way to share settings between the two voices. The
    # merged value (0) is what validation sees, so its error proves the merge happened.
    text = "shared: &audio\n  loudness_lufs: 0\naudio:\n  <<: *audio\n"

    with pytest.raises(BrandBibleError) as caught:
        load_brand_bible(_write(tmp_path, text))

    assert "audio.loudness_lufs: Input should be less than or equal to -5" in caught.value.problems


def test_load_brand_bible_reports_yaml_syntax_errors_with_a_line(tmp_path: Path) -> None:
    path = _write(tmp_path, "audio: [unclosed\n")

    with pytest.raises(BrandBibleError) as caught:
        load_brand_bible(path)

    assert caught.value.problems[0].startswith("line ")


@pytest.mark.parametrize("value", ["2026-11-30", ".inf"])
def test_load_brand_bible_rejects_values_json_cannot_hold(tmp_path: Path, value: str) -> None:
    path = _write(tmp_path, f"ai_disclosure: {value}\n")

    with pytest.raises(BrandBibleError) as caught:
        load_brand_bible(path)

    assert "only strings, numbers, booleans, lists and mappings" in caught.value.problems[0]


def test_load_brand_bible_rejects_an_unquoted_version(tmp_path: Path) -> None:
    text = VALID_JSON.read_text().replace('"schema_version": "2.0"', '"schema_version": 2.0')
    path = _write(tmp_path, text)

    with pytest.raises(BrandBibleError) as caught:
        load_brand_bible(path)

    assert caught.value.problems[0].startswith("schema_version: ")


def test_load_brand_bible_rejects_an_empty_file(tmp_path: Path) -> None:
    with pytest.raises(BrandBibleError):
        load_brand_bible(_write(tmp_path, ""))


def test_missing_files_lists_the_lut_font_and_reference_files(tmp_path: Path) -> None:
    bible = load_brand_bible(_valid_yaml(tmp_path))

    assert missing_files(bible, tmp_path) == [
        f"look.lut: {tmp_path / 'br_cinematic.cube'} not found",
        f"look.fonts.body.file: {tmp_path / 'fonts' / 'Inter.ttf'} not found",
        "looks.luminous-flat.references[0]: "
        f"{tmp_path / 'looks' / 'luminous-flat' / 'style.png'} not found",
    ]


def test_missing_files_is_empty_when_every_file_exists(tmp_path: Path) -> None:
    bible = load_brand_bible(_valid_yaml(tmp_path))
    (tmp_path / "br_cinematic.cube").write_text("LUT_3D_SIZE 2\n")
    (tmp_path / "fonts").mkdir()
    (tmp_path / "fonts" / "Inter.ttf").write_bytes(b"")
    (tmp_path / "looks" / "luminous-flat").mkdir(parents=True)
    (tmp_path / "looks" / "luminous-flat" / "style.png").write_bytes(b"")

    assert missing_files(bible, tmp_path) == []


def test_missing_files_is_empty_for_the_committed_bible() -> None:
    assert missing_files(load_brand_bible(COMMITTED), COMMITTED.parent) == []


def test_placeholder_warnings_name_each_placeholder_voice(tmp_path: Path) -> None:
    bible = load_brand_bible(_valid_yaml(tmp_path))

    assert placeholder_warnings(bible) == [
        "the narrator backup voice is a placeholder (placeholder-backup). Choose the ElevenLabs "
        "voice and check its commercial terms before video #1."
    ]


def _with_look(tmp_path: Path, **fields: object) -> BrandBible:
    """The sample bible with its luminous-flat look's fields replaced."""
    data = json.loads(VALID_JSON.read_text())
    data["looks"]["luminous-flat"].update(fields)
    return load_brand_bible(_write(tmp_path, json.dumps(data)))


def test_look_model_problems_is_empty_for_the_sample_and_the_shipped_models(
    tmp_path: Path,
) -> None:
    assert look_model_problems(load_brand_bible(_valid_yaml(tmp_path)), load_models()) == []


def test_look_model_problems_is_empty_for_the_committed_bible() -> None:
    assert look_model_problems(load_brand_bible(COMMITTED), load_models()) == []


@pytest.mark.parametrize(
    ("fields", "problem"),
    [
        (
            {"image_model": "no_such_model"},
            "looks.luminous-flat.image_model: 'no_such_model' isn't in models.yaml",
        ),
        (
            {"video_model": "no_such_model"},
            "looks.luminous-flat.video_model: 'no_such_model' isn't in models.yaml",
        ),
        (
            {"image_model": "higgsfield_video"},
            "looks.luminous-flat.image_model: 'higgsfield_video' doesn't make images",
        ),
        (
            {"video_model": "higgsfield_image"},
            "looks.luminous-flat.video_model: 'higgsfield_image' doesn't make video",
        ),
        (
            {"image_model": "higgsfield_image"},
            "looks.luminous-flat.references: 'higgsfield_image' takes no reference images; "
            "use a reference-image model or drop the references",
        ),
        (
            {"references": [], "style": "Flat vector shapes"},
            "looks.luminous-flat.references: 'higgsfield_image_references' needs at least one "
            "reference image",
        ),
        (
            {"references": [f"looks/luminous-flat/{n}.png" for n in range(11)]},
            "looks.luminous-flat.references: 'higgsfield_image_references' takes at most 10 "
            "reference images, not 11",
        ),
    ],
)
def test_look_model_problems_names_each_problem(
    tmp_path: Path, fields: dict[str, object], problem: str
) -> None:
    bible = _with_look(tmp_path, **fields)

    assert look_model_problems(bible, load_models()) == [problem]


def test_reference_warnings_name_references_no_prompt_words_mention(tmp_path: Path) -> None:
    bible = _with_look(
        tmp_path, references=["looks/luminous-flat/style.png", "looks/luminous-flat/probe.png"]
    )

    assert reference_warnings(bible) == [
        "look luminous-flat: reference 2 (looks/luminous-flat/probe.png) isn't named in its "
        "lead-in or style (@image_2), so the image model may not follow it"
    ]


def test_reference_warnings_is_empty_when_every_reference_is_named(tmp_path: Path) -> None:
    assert reference_warnings(load_brand_bible(_valid_yaml(tmp_path))) == []


@pytest.mark.integration
@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg on PATH")
def test_committed_lut_is_an_identity_ffmpeg_can_read() -> None:
    def frame(filters: str) -> bytes:
        command = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error"]
        command += ["-f", "lavfi", "-i", "testsrc2=size=32x32:rate=1:duration=1"]
        command += ["-vf", filters, "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
        result = subprocess.run(command, cwd=COMMITTED.parent, capture_output=True, check=True)
        return result.stdout

    plain = frame("format=rgb24")
    graded = frame("format=rgb24,lut3d=file=br_cinematic.cube")

    assert len(graded) == len(plain) == 32 * 32 * 3
    assert max(abs(a - b) for a, b in zip(plain, graded, strict=True)) <= 1
