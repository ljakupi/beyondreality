"""`br try still` and `br try clip` (#144): one still or clip, priced and confirmed first."""

from pathlib import Path

import httpx
import pytest
from sqlalchemy import URL, create_engine, text
from sqlalchemy.pool import NullPool
from typer.testing import CliRunner

from brstudio import cli
from brstudio.cli import app
from brstudio.config.models import Limits, load_models
from brstudio.hashing import sha256_file

runner = CliRunner()

pytestmark = pytest.mark.usefixtures("isolated_config")

REPO = Path(__file__).resolve().parents[1]
REFERENCE = str(REPO / "tests" / "fixtures" / "media" / "reference_640x360.png")
PROMPT = "Flat vector illustration of Earth with a thin ring, soft gradients."
STILL = ("still", "--prompt", PROMPT)
CLIP = ("clip", "--keyframe", REFERENCE, "--prompt", "The ring turns.")


def _env(url: URL, library_root: Path) -> dict[str, str]:
    return {
        "BR_DATABASE_URL": url.render_as_string(hide_password=False),
        "BR_LIBRARY_ROOT": str(library_root),
    }


def _query(url: URL, sql: str) -> list[tuple[object, ...]]:
    engine = create_engine(url, poolclass=NullPool)
    try:
        with engine.begin() as connection:
            return [tuple(row) for row in connection.execute(text(sql))]
    finally:
        engine.dispose()


def _try(url: URL, library: Path, *args: str, answer: str | None = None) -> tuple[int, str, str]:
    result = runner.invoke(app, ["try", *args], env=_env(url, library), input=answer)
    return result.exit_code, result.stdout, result.stderr


@pytest.fixture
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail any HTTP request a test makes, so passing proves it made none."""

    async def refuse(self: httpx.AsyncClient, request: httpx.Request, **_: object) -> None:
        raise AssertionError(f"the test reached the network: {request.method} {request.url}")

    monkeypatch.setattr(httpx.AsyncClient, "send", refuse)


def test_br_try_has_help() -> None:
    result = runner.invoke(app, ["try", "--help"])

    assert result.exit_code == 0
    assert "still" in result.stdout
    assert "clip" in result.stdout


# --- offline: through the fakes ------------------------------------------------------------


@pytest.mark.integration
def test_br_try_still_offline_saves_the_still_under_the_try_production(
    fresh_database_migrated: URL, tmp_path: Path
) -> None:
    library = tmp_path / "library"

    code, stdout, stderr = _try(
        fresh_database_migrated,
        library,
        *("still", "--prompt", PROMPT, "--offline", "--budget", "5"),
    )

    assert code == 0, stderr
    [(path, sha)] = _query(fresh_database_migrated, "SELECT path, sha256 FROM assets")
    saved = library / "0001-try" / str(path)
    assert str(path).startswith("images/try-")
    assert sha256_file(saved) == sha
    assert f"Saved {saved}" in stdout
    assert "try: $0.0000 of $5.0000 spent" in stdout


@pytest.mark.integration
def test_br_try_clip_offline_saves_the_clip_from_a_keyframe(
    fresh_database_migrated: URL, tmp_path: Path
) -> None:
    library = tmp_path / "library"

    code, _, stderr = _try(
        fresh_database_migrated,
        library,
        *("clip", "--keyframe", REFERENCE, "--prompt", "The ring turns.", "--offline"),
        *("--slug", "shoot-out", "--seconds", "5"),
    )

    assert code == 0, stderr
    [(path,)] = _query(fresh_database_migrated, "SELECT path FROM assets")
    assert str(path).startswith("video/try-")
    assert (library / "0001-shoot-out" / str(path)).is_file()


@pytest.mark.integration
def test_br_try_still_reads_the_prompt_from_a_file(
    fresh_database_migrated: URL, tmp_path: Path
) -> None:
    prompt = tmp_path / "prompt.txt"
    prompt.write_text(PROMPT, encoding="utf-8")

    code, _, stderr = _try(
        fresh_database_migrated,
        tmp_path / "library",
        *("still", "--prompt-file", str(prompt), "--offline"),
    )

    assert code == 0, stderr
    [(saved_prompt,)] = _query(fresh_database_migrated, "SELECT prompt FROM assets")
    assert saved_prompt is None  # a fake's still has no maker, so no prompt is recorded


@pytest.mark.parametrize(
    "args",
    [
        pytest.param(("still",), id="no-prompt"),
        pytest.param(("still", "--prompt", PROMPT, "--prompt-file", "p.txt"), id="both"),
        pytest.param(("still", "--prompt", "   "), id="blank"),
        pytest.param(("still", "--prompt", PROMPT, "--size", "1920"), id="bad-size"),
        pytest.param((*CLIP, "--seconds", "nan"), id="nan-seconds"),
        pytest.param((*CLIP, "--seconds", "inf"), id="inf-seconds"),
        pytest.param((*CLIP, "--seconds", "0"), id="no-seconds"),
    ],
)
def test_br_try_refuses_a_bad_option(tmp_path: Path, args: tuple[str, ...]) -> None:
    result = runner.invoke(
        app, ["try", *args, "--offline"], env={"BR_LIBRARY_ROOT": str(tmp_path / "library")}
    )

    assert result.exit_code == 2


# --- refused before any call -----------------------------------------------------------------


def _with_a_clip_model_without_end_frames(monkeypatch: pytest.MonkeyPatch) -> None:
    """models.yaml plus `old_clip`, a Kling 3.0 standard entry, whose body takes no end frame."""
    shipped = load_models()
    old = shipped.get("higgsfield_video").model_copy(
        update={
            "model_id": "kling-video/v3.0/std/image-to-video",
            "request_format": "kling_sound",
            "limits": Limits(min_clip_s=3, max_clip_s=15),
        }
    )
    registry = shipped.model_copy(update={"models": {**shipped.models, "old_clip": old}})
    monkeypatch.setattr(cli, "load_models", lambda: registry)


@pytest.mark.parametrize(
    ("args", "problem"),
    [
        pytest.param(
            (*STILL, "--reference", REFERENCE),
            "takes no reference images",
            id="reference-on-a-model-without-references",
        ),
        pytest.param(
            (*STILL, "--model", "higgsfield_image_references", "--reference", "missing.png"),
            "can't read the reference image 1",
            id="missing-reference",
        ),
        pytest.param(
            (*CLIP, "--model", "old_clip", "--end-frame", REFERENCE),
            "end frame",
            id="end-frame-on-a-model-without-one",
        ),
        pytest.param(
            (*CLIP, "--model", "higgsfield_image"),
            "higgsfield_image",
            id="image-model-for-a-clip",
        ),
        pytest.param(
            (*STILL, "--model", "no_such_model"),
            "no_such_model",
            id="unknown-model",
        ),
    ],
)
@pytest.mark.usefixtures("no_network")
def test_br_try_refuses_a_request_before_any_call(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, args: tuple[str, ...], problem: str
) -> None:
    _with_a_clip_model_without_end_frames(monkeypatch)

    result = runner.invoke(
        app, ["try", *args, "--yes"], env={"BR_LIBRARY_ROOT": str(tmp_path / "library")}
    )

    assert result.exit_code == 1
    assert result.stderr.startswith("br: nothing was sent: ")
    assert problem in result.stderr
    assert not (tmp_path / "library").exists()


# --- asks before spending --------------------------------------------------------------------


@pytest.mark.integration
@pytest.mark.usefixtures("no_network")
def test_br_try_prints_the_estimate_and_declining_spends_nothing(
    fresh_database_migrated: URL, tmp_path: Path
) -> None:
    code, stdout, stderr = _try(fresh_database_migrated, tmp_path / "library", *STILL, answer="n\n")

    assert code == 1
    assert "Estimate: higgsfield kling-image/v4.0/text-to-image: $0.0630" in stdout
    assert "Spend about $0.07 on try?" in stdout
    assert "Nothing was spent." in stderr
    assert _query(fresh_database_migrated, "SELECT count(*) FROM productions") == [(0,)]


@pytest.mark.integration
@pytest.mark.usefixtures("no_network")
def test_br_try_without_an_answer_spends_nothing_and_points_at_yes(
    fresh_database_migrated: URL, tmp_path: Path
) -> None:
    code, _, stderr = _try(fresh_database_migrated, tmp_path / "library", *STILL)

    assert code == 1
    assert "Nothing was spent: no answer. Pass --yes to spend without asking." in stderr
    assert _query(fresh_database_migrated, "SELECT count(*) FROM provider_calls") == [(0,)]


@pytest.mark.integration
@pytest.mark.usefixtures("no_network")
def test_br_try_with_yes_doesnt_ask_and_stops_at_the_missing_key(
    fresh_database_migrated: URL, tmp_path: Path
) -> None:
    code, stdout, stderr = _try(fresh_database_migrated, tmp_path / "library", *STILL, "--yes")

    assert code == 1
    assert "Spend about" not in stdout
    assert "higgsfield" in stderr.lower()
    assert _query(fresh_database_migrated, "SELECT count(*) FROM assets") == [(0,)]
