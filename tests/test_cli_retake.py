"""`br retake` (#147): one shot's still redone before the clips, priced and confirmed first."""

from pathlib import Path

import httpx
import pytest
from sqlalchemy import URL, create_engine, text
from sqlalchemy.pool import NullPool
from typer.testing import CliRunner

from brstudio.cli import app
from brstudio.contracts.keyframes import Keyframes
from brstudio.contracts.storyboard import Storyboard
from brstudio.contracts.visuals import Visuals

runner = CliRunner()

pytestmark = [pytest.mark.usefixtures("isolated_config"), pytest.mark.integration]

REPO = Path(__file__).resolve().parents[1]
BRAND = str(REPO / "brand" / "brand_bible.yaml")
RINGS = "What if Earth had rings"
FOLDER = "0001-what-if-earth-had-rings"
SLUG = "what-if-earth-had-rings"
# Realism takes no reference images, so the plain retakes need none.
RUN = ("run", RINGS, "--minutes", "1.5", "--look", "cinematic-realism", "--offline")


def _env(url: URL, library: Path) -> dict[str, str]:
    return {
        "BR_DATABASE_URL": url.render_as_string(hide_password=False),
        "BR_LIBRARY_ROOT": str(library),
    }


def _invoke(url: URL, library: Path, *args: str, answer: str | None = None) -> tuple[int, str, str]:
    result = runner.invoke(app, [*args, "--brand", BRAND], env=_env(url, library), input=answer)
    return result.exit_code, result.stdout, result.stderr


def _versions(url: URL, kind: str) -> list[int]:
    engine = create_engine(url, poolclass=NullPool)
    try:
        with engine.begin() as connection:
            rows = connection.execute(
                text("SELECT version FROM artifacts WHERE kind = :k ORDER BY version"), {"k": kind}
            )
            return [int(row[0]) for row in rows]
    finally:
        engine.dispose()


def _stills(url: URL, library: Path) -> None:
    code, _, stderr = _invoke(url, library, *RUN, "--stop-after", "keyframes")
    assert code == 0, stderr


@pytest.fixture
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail any HTTP request a test makes, so passing proves it made none."""

    async def refuse(self: httpx.AsyncClient, request: httpx.Request, **_: object) -> None:
        raise AssertionError(f"the test reached the network: {request.method} {request.url}")

    monkeypatch.setattr(httpx.AsyncClient, "send", refuse)


def test_br_retake_offline_saves_a_new_take_of_the_named_shot(
    fresh_database_migrated: URL, tmp_path: Path
) -> None:
    library = tmp_path / "library"
    _stills(fresh_database_migrated, library)

    code, stdout, stderr = _invoke(
        fresh_database_migrated, library, "retake", SLUG, "sh1", "--offline"
    )

    assert code == 0, stderr
    folder = library / FOLDER
    keyframes = Keyframes.model_validate_json((folder / "images/keyframes.v2.json").read_bytes())
    new = keyframes.shots[0]
    assert (new.id, new.seed) == ("sh1", 2)
    assert f"Retook sh1 (take 2): {folder / new.keyframe.path}" in stdout
    assert "Saved keyframes v2; the next br run makes the clips from them." in stdout
    assert _versions(fresh_database_migrated, "keyframes") == [1, 2]


def test_br_retake_with_a_prompt_file_saves_the_storyboard_with_it(
    fresh_database_migrated: URL, tmp_path: Path
) -> None:
    library = tmp_path / "library"
    _stills(fresh_database_migrated, library)
    prompt = tmp_path / "sh1.txt"
    prompt.write_text("A broad band of ice and rock spans the night sky, highest at the centre.")

    code, stdout, stderr = _invoke(
        fresh_database_migrated,
        library,
        *("retake", SLUG, "sh1", "--prompt-file", str(prompt), "--offline"),
    )

    assert code == 0, stderr
    board = Storyboard.model_validate_json(
        (library / FOLDER / "storyboard/storyboard.v2.json").read_bytes()
    )
    assert board.shots[0].prompt == prompt.read_text()
    assert "Saved keyframes v2 and storyboard v2" in stdout


def test_br_retake_with_a_note_saves_the_storyboard_with_it_appended(
    fresh_database_migrated: URL, tmp_path: Path
) -> None:
    library = tmp_path / "library"
    _stills(fresh_database_migrated, library)
    folder = library / FOLDER
    before = Storyboard.model_validate_json((folder / "storyboard/storyboard.v1.json").read_bytes())

    code, stdout, stderr = _invoke(
        fresh_database_migrated,
        library,
        *("retake", SLUG, "sh1", "--note", "The band is smooth", "--note", "No moon."),
        "--offline",
    )

    assert code == 0, stderr
    board = Storyboard.model_validate_json((folder / "storyboard/storyboard.v2.json").read_bytes())
    original = before.shots[0].prompt.removesuffix(".")
    assert board.shots[0].prompt == f"{original}. The band is smooth. No moon."
    assert "Saved keyframes v2 and storyboard v2" in stdout


def test_br_retake_refuses_a_note_with_a_prompt_file(
    fresh_database_migrated: URL, tmp_path: Path
) -> None:
    library = tmp_path / "library"
    _stills(fresh_database_migrated, library)
    prompt = tmp_path / "sh1.txt"
    prompt.write_text("A broad band of ice and rock spans the night sky.")

    code, _, stderr = _invoke(
        fresh_database_migrated,
        library,
        *("retake", SLUG, "sh1", "--prompt-file", str(prompt), "--note", "No moon."),
        "--offline",
    )

    assert code == 1
    assert "use --note or --prompt-file, not both" in stderr
    assert _versions(fresh_database_migrated, "storyboard") == [1]


def test_br_retake_refuses_once_the_narration_is_saved(
    fresh_database_migrated: URL, tmp_path: Path
) -> None:
    library = tmp_path / "library"
    _invoke(fresh_database_migrated, library, *RUN, "--stop-after", "narration")

    code, _, stderr = _invoke(fresh_database_migrated, library, "retake", SLUG, "sh1", "--offline")

    assert code == 1
    assert "already has narration, built on the old stills" in stderr
    assert _versions(fresh_database_migrated, "keyframes") == [1]


@pytest.mark.parametrize(
    ("args", "problem"),
    [
        pytest.param(("retake", "nope", "sh1"), "no production with slug 'nope'", id="slug"),
        pytest.param(("retake", SLUG, "sh9"), "no shot sh9", id="shot"),
    ],
)
def test_br_retake_refuses_an_unknown_production_or_shot(
    fresh_database_migrated: URL, tmp_path: Path, args: tuple[str, ...], problem: str
) -> None:
    library = tmp_path / "library"
    _stills(fresh_database_migrated, library)

    code, _, stderr = _invoke(fresh_database_migrated, library, *args, "--offline")

    assert code == 1
    assert problem in stderr


@pytest.mark.usefixtures("no_network")
def test_br_retake_prints_the_estimate_and_declining_spends_nothing(
    fresh_database_migrated: URL, tmp_path: Path
) -> None:
    library = tmp_path / "library"
    _stills(fresh_database_migrated, library)

    code, stdout, stderr = _invoke(
        fresh_database_migrated, library, "retake", SLUG, "sh1", "sh2", answer="n\n"
    )

    assert code == 1
    assert "Estimate: higgsfield kling-image/v4.0/text-to-image: 2 stills, $0.1260" in stdout
    assert f"Spend about $0.13 on {SLUG}?" in stdout
    assert "Nothing was spent." in stderr
    assert _versions(fresh_database_migrated, "keyframes") == [1]


@pytest.mark.usefixtures("no_network")
def test_br_retake_without_an_answer_spends_nothing(
    fresh_database_migrated: URL, tmp_path: Path
) -> None:
    library = tmp_path / "library"
    _stills(fresh_database_migrated, library)

    code, _, stderr = _invoke(fresh_database_migrated, library, "retake", SLUG, "sh1")

    assert code == 1
    assert "Nothing was spent: no answer. Pass --yes to spend without asking." in stderr
    assert _versions(fresh_database_migrated, "keyframes") == [1]


@pytest.mark.usefixtures("no_network")
def test_br_retake_with_yes_doesnt_ask_and_stops_at_the_missing_key(
    fresh_database_migrated: URL, tmp_path: Path
) -> None:
    library = tmp_path / "library"
    _stills(fresh_database_migrated, library)

    code, stdout, stderr = _invoke(fresh_database_migrated, library, "retake", SLUG, "sh1", "--yes")

    assert code == 1
    assert "Spend about" not in stdout
    assert "higgsfield" in stderr.lower()
    assert _versions(fresh_database_migrated, "keyframes") == [1]


def test_br_run_after_a_retake_makes_the_film_from_the_new_still(
    fresh_database_migrated: URL, tmp_path: Path
) -> None:
    library = tmp_path / "library"
    _stills(fresh_database_migrated, library)
    _invoke(fresh_database_migrated, library, "retake", SLUG, "sh1", "--offline")
    folder = library / FOLDER
    retaken = Keyframes.model_validate_json((folder / "images/keyframes.v2.json").read_bytes())

    code, stdout, stderr = _invoke(fresh_database_migrated, library, *RUN)

    assert code == 0, stderr
    assert "keyframes: images/keyframes.v2.json (reused)" in stdout
    visuals = Visuals.model_validate_json((folder / "video/visuals.v1.json").read_bytes())
    assert visuals.shots[0].keyframe == retaken.shots[0].keyframe
    assert (folder / "renders").is_dir()


def test_br_retake_refuses_an_empty_prompt_file(
    fresh_database_migrated: URL, tmp_path: Path
) -> None:
    library = tmp_path / "library"
    _stills(fresh_database_migrated, library)
    empty = tmp_path / "empty.txt"
    empty.write_text("  \n")

    code, _, stderr = _invoke(
        fresh_database_migrated,
        library,
        *("retake", SLUG, "sh1", "--prompt-file", str(empty), "--offline"),
    )

    assert code == 2
    assert "the prompt is empty" in stderr
    assert _versions(fresh_database_migrated, "storyboard") == [1]


def test_br_run_after_a_prompt_retake_reuses_the_edited_storyboard(
    fresh_database_migrated: URL, tmp_path: Path
) -> None:
    library = tmp_path / "library"
    _stills(fresh_database_migrated, library)
    prompt = tmp_path / "sh1.txt"
    prompt.write_text("A broad band of ice and rock spans the night sky, highest at the centre.")
    _invoke(
        fresh_database_migrated,
        library,
        *("retake", SLUG, "sh1", "--prompt-file", str(prompt), "--offline"),
    )

    code, stdout, stderr = _invoke(fresh_database_migrated, library, *RUN)

    assert code == 0, stderr
    assert "storyboard: storyboard/storyboard.v2.json (reused)" in stdout
    assert "keyframes: images/keyframes.v2.json (reused)" in stdout


def test_br_retake_refuses_a_reference_on_a_look_without_reference_images(
    fresh_database_migrated: URL, tmp_path: Path
) -> None:
    library = tmp_path / "library"
    _stills(fresh_database_migrated, library)
    extra = REPO / "tests" / "fixtures" / "media" / "reference_640x360.png"

    code, _, stderr = _invoke(
        fresh_database_migrated,
        library,
        *("retake", SLUG, "sh1", "--reference", str(extra), "--offline"),
    )

    assert code == 1
    assert "takes no reference images" in stderr


# --- br retake --subject (#162) ------------------------------------------------------------

# The painterly look takes reference images, so the sample's ring gets a reference still.
PAINTED = ("run", RINGS, "--minutes", "1.5", "--look", "painterly-matte", "--offline")


def test_br_retake_subject_offline_saves_the_reference_and_the_shots_that_show_it(
    fresh_database_migrated: URL, tmp_path: Path
) -> None:
    library = tmp_path / "library"
    code, _, stderr = _invoke(
        fresh_database_migrated, library, *PAINTED, "--stop-after", "keyframes"
    )
    assert code == 0, stderr

    code, stdout, stderr = _invoke(
        fresh_database_migrated, library, "retake", SLUG, "--subject", "The ring", "--offline"
    )

    assert code == 0, stderr
    folder = library / FOLDER
    before = Keyframes.model_validate_json((folder / "images/keyframes.v1.json").read_bytes())
    after = Keyframes.model_validate_json((folder / "images/keyframes.v2.json").read_bytes())
    assert [r.seed for r in after.references] == [2]
    changed = [a.id for a, b in zip(after.shots, before.shots, strict=True) if a != b]
    assert changed == ["sh1", "sh2", "sh4"]
    assert "Retook the reference of The ring (take 2)" in stdout
    assert "Retook sh4 (take 2)" in stdout


@pytest.mark.parametrize(
    ("args", "problem"),
    [
        pytest.param((), "name the shots to redo, or a subject with --subject", id="neither"),
        pytest.param(("sh1", "--subject", "The ring"), "not both", id="both"),
        pytest.param(
            ("--subject", "The ring", "--reference", BRAND),
            "--prompt-file and --reference edit a shot",
            id="reference",
        ),
        pytest.param(
            ("--subject", "The ring", "--prompt-file", BRAND),
            "--prompt-file and --reference edit a shot",
            id="prompt-file",
        ),
    ],
)
def test_br_retake_refuses_a_subject_mixed_with_shot_options(
    fresh_database_migrated: URL, tmp_path: Path, args: tuple[str, ...], problem: str
) -> None:
    library = tmp_path / "library"

    code, _, stderr = _invoke(fresh_database_migrated, library, "retake", SLUG, *args, "--offline")

    assert code == 1
    assert problem in stderr
