"""End to end: `br run --offline` on Postgres, fake providers and the shipped config ($0).

This grows with the pipeline: each stage an M3 issue adds to `br run` gets its checks here. The
last one renders the master, so every run here makes an MP4 of the short offline film.
"""

import asyncio
import re
import shutil
from pathlib import Path

import httpx
import pytest
import yaml
from sqlalchemy import URL, create_engine, text
from sqlalchemy.pool import NullPool
from typer.testing import CliRunner

from brstudio.brand.bible import load_brand_bible
from brstudio.cli import app
from brstudio.contracts.base import Artifact
from brstudio.contracts.edit_plan import EditPlan
from brstudio.contracts.keyframes import Keyframes
from brstudio.contracts.music import Music
from brstudio.contracts.narration import Narration
from brstudio.contracts.render import Render
from brstudio.contracts.script import Script
from brstudio.contracts.storyboard import Storyboard
from brstudio.contracts.visuals import Visuals
from brstudio.hashing import sha256_file
from brstudio.media.video import probe_render

runner = CliRunner()

pytestmark = pytest.mark.usefixtures("isolated_config")

REPO = Path(__file__).resolve().parents[2]
BRAND = str(REPO / "brand" / "brand_bible.yaml")
RINGS = "What if Earth had rings"
FOLDER = "0001-what-if-earth-had-rings"
# What each stage of `br run` saves, in pipeline order: the stage, the artifact's kind, its file
# and contract. Each M3 stage adds its row (#24-#29).
ARTIFACTS: tuple[tuple[str, str, str, type[Artifact]], ...] = (
    ("script", "script", "script/script.v1.json", Script),
    ("storyboard", "storyboard", "storyboard/storyboard.v1.json", Storyboard),
    ("keyframes", "keyframes", "images/keyframes.v1.json", Keyframes),
    ("narration", "narration", "audio/narration.v1.json", Narration),
    ("visuals", "visuals", "video/visuals.v1.json", Visuals),
    ("music", "music", "audio/music.v1.json", Music),
    ("edit_plan", "edit_plan", "edit/edit_plan.v1.json", EditPlan),
    ("assembly", "render", "renders/render.v1.json", Render),
)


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


def _run(
    url: URL, library: Path, *args: str, brand: str = BRAND, answer: str | None = None
) -> tuple[int, str, str]:
    result = runner.invoke(app, [*args, "--brand", brand], env=_env(url, library), input=answer)
    return result.exit_code, result.stdout, result.stderr


def _brand_with_voices(folder: Path, primary: str, backup: str) -> str:
    """The shipped brand bible with the given voice ids, whatever the shipped file holds, its
    LUT and its looks' reference images (the default look sends one with every still)."""
    folder.mkdir()
    # The edit plan takes a LUT from inside the repository only; a link resolves there.
    (folder / "br_cinematic.cube").symlink_to(REPO / "brand" / "br_cinematic.cube")
    (folder / "looks").symlink_to(REPO / "brand" / "looks")
    data = yaml.safe_load((REPO / "brand" / "brand_bible.yaml").read_text())
    data["narrator"]["primary"]["voice_id"] = primary
    data["narrator"]["backup"]["voice_id"] = backup
    bible = folder / "brand_bible.yaml"
    bible.write_text(yaml.safe_dump(data, sort_keys=False))
    return str(bible)


@pytest.fixture
def chosen_voices(tmp_path: Path) -> str:
    """A brand bible with real-looking voice ids, as a live run needs."""
    return _brand_with_voices(tmp_path / "brand", "Br4ndNarr4torV01ce00", "Br4ndNarr4torV01ce01")


@pytest.fixture
def placeholder_voices(tmp_path: Path) -> str:
    """A brand bible whose voices are still placeholders, which a live run refuses."""
    return _brand_with_voices(tmp_path / "brand", "placeholder-primary", "placeholder-backup")


@pytest.fixture
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail any HTTP request a test makes, so passing proves it made none."""

    async def refuse(self: httpx.AsyncClient, request: httpx.Request, **_: object) -> None:
        raise AssertionError(f"the test reached the network: {request.method} {request.url}")

    monkeypatch.setattr(httpx.AsyncClient, "send", refuse)


def test_br_run_has_help() -> None:
    result = runner.invoke(app, ["run", "--help"])

    assert result.exit_code == 0, result.output
    # Rich colours help where the environment forces colour (as on CI), which splits option
    # names with escape codes. Drop them before matching.
    assert "--offline" in re.sub(r"\x1b\[[0-9;]*m", "", result.stdout)


@pytest.mark.integration
@pytest.mark.parametrize(
    "args",
    [
        pytest.param(["run", RINGS, "--minutes", "1.5", "--offline"], id="flag-after-command"),
        pytest.param(["--offline", "run", RINGS, "--minutes", "1.5"], id="global-flag"),
    ],
)
def test_br_run_offline_writes_each_stage_artifact_with_its_row(
    fresh_database_migrated: URL, tmp_path: Path, args: list[str]
) -> None:
    library = tmp_path / "library"

    code, stdout, stderr = _run(fresh_database_migrated, library, *args)

    assert code == 0, stderr
    expected = []
    for stage, kind, relative, model in ARTIFACTS:
        path = library / FOLDER / relative
        model.model_validate_json(path.read_bytes())
        expected.append((kind, 1, relative, sha256_file(path)))
        assert f"{stage}: {relative} (written, v1)" in stdout
    rows = _query(
        fresh_database_migrated, "SELECT kind, version, path, sha256 FROM artifacts ORDER BY id"
    )
    assert rows == expected


@pytest.mark.integration
def test_br_run_offline_registers_each_narration_track_as_an_asset(
    fresh_database_migrated: URL, tmp_path: Path
) -> None:
    library = tmp_path / "library"

    code, _, stderr = _run(
        fresh_database_migrated, library, "run", RINGS, "--minutes", "1.5", "--offline"
    )

    assert code == 0, stderr
    folder = library / FOLDER
    narration = Narration.model_validate_json((folder / "audio/narration.v1.json").read_bytes())
    tracks = [(t.audio.path, t.audio.sha256) for t in narration.tracks]
    rows = _query(
        fresh_database_migrated,
        "SELECT path, sha256, kind::text, provider FROM assets "
        "WHERE path LIKE 'audio/narration-%' ORDER BY id",
    )
    assert rows == [(path, sha, "audio", None) for path, sha in tracks]
    assert all(sha256_file(folder / path) == sha for path, sha in tracks)
    assert [t.id for t in narration.tracks] == ["hook", "ch1", "ch2"]
    assert narration.shots[-1].end_s == pytest.approx(narration.duration_s)


@pytest.mark.integration
def test_br_run_offline_registers_each_shots_keyframe_and_clip_as_assets(
    fresh_database_migrated: URL, tmp_path: Path
) -> None:
    library = tmp_path / "library"

    code, _, stderr = _run(
        fresh_database_migrated, library, "run", RINGS, "--minutes", "1.5", "--offline"
    )

    assert code == 0, stderr
    folder = library / FOLDER
    visuals = Visuals.model_validate_json((folder / "video/visuals.v1.json").read_bytes())
    narration = Narration.model_validate_json((folder / "audio/narration.v1.json").read_bytes())
    keyframes = Keyframes.model_validate_json((folder / "images/keyframes.v1.json").read_bytes())
    assert [shot.id for shot in visuals.shots] == [shot.id for shot in narration.shots]
    # The shipped look takes reference images, so the sample's ring got a reference still (#158).
    assert [ref.subject for ref in keyframes.references] == ["The ring"]
    expected = sorted(
        [
            *(
                (ref.path, ref.sha256, kind)
                for shot in visuals.shots
                for ref, kind in ((shot.keyframe, "image"), (shot.clip, "video"))
            ),
            *((ref.still.path, ref.still.sha256, "image") for ref in keyframes.references),
        ]
    )
    rows = _query(
        fresh_database_migrated,
        "SELECT path, sha256, kind::text FROM assets WHERE path NOT LIKE 'audio/%' ORDER BY path",
    )
    assert rows == expected
    assert all(sha256_file(folder / path) == sha for path, sha, _ in expected)
    fitted = {shot.id: shot.duration_s for shot in narration.shots}
    assert all(shot.spec.duration_s >= fitted[shot.id] for shot in visuals.shots)


@pytest.mark.integration
def test_br_run_offline_registers_a_music_bed_covering_the_narration(
    fresh_database_migrated: URL, tmp_path: Path
) -> None:
    library = tmp_path / "library"

    code, _, stderr = _run(
        fresh_database_migrated, library, "run", RINGS, "--minutes", "1.5", "--offline"
    )

    assert code == 0, stderr
    folder = library / FOLDER
    music = Music.model_validate_json((folder / "audio/music.v1.json").read_bytes())
    narration = Narration.model_validate_json((folder / "audio/narration.v1.json").read_bytes())
    (bed,) = music.beds
    assert bed.at_s == 0
    assert bed.end_s >= narration.duration_s
    assert -30 <= bed.loudness.integrated_lufs <= -8
    assert bed.licence is None  # a fake's media: no licence row, never publishable
    rows = _query(
        fresh_database_migrated,
        "SELECT path, sha256, kind::text, provider, licence_id FROM assets "
        "WHERE path LIKE 'audio/music-%'",
    )
    assert rows == [(bed.audio.path, bed.audio.sha256, "audio", None, None)]
    assert sha256_file(folder / bed.audio.path) == bed.audio.sha256


@pytest.mark.integration
def test_br_run_offline_compiles_an_edit_plan_whose_files_all_match(
    fresh_database_migrated: URL, tmp_path: Path
) -> None:
    library = tmp_path / "library"

    code, _, stderr = _run(
        fresh_database_migrated, library, "run", RINGS, "--minutes", "1.5", "--offline"
    )

    assert code == 0, stderr
    folder = library / FOLDER
    plan = EditPlan.model_validate_json((folder / "edit/edit_plan.v1.json").read_bytes())
    narration = Narration.model_validate_json((folder / "audio/narration.v1.json").read_bytes())
    assert [clip.id for clip in plan.tracks.v1] == [shot.id for shot in narration.shots]
    assert plan.duration_s == pytest.approx(narration.duration_s)
    refs = [
        *(clip.asset for clip in plan.tracks.v1),
        *(ref for clip in plan.tracks.a1_narration for ref in (clip.asset, clip.alignment)),
        *(clip.asset for clip in plan.tracks.a2_music),
        plan.captions.source,
    ]
    assert all(sha256_file(folder / ref.path) == ref.sha256 for ref in refs)
    assert sha256_file(REPO / plan.brand.lut.path) == plan.brand.lut.sha256
    assert plan.captions.source == narration.alignment_file


@pytest.mark.integration
def test_br_run_offline_renders_an_mp4_master_ffprobe_matches_to_the_plan(
    fresh_database_migrated: URL, tmp_path: Path
) -> None:
    library = tmp_path / "library"

    code, stdout, stderr = _run(
        fresh_database_migrated, library, "run", RINGS, "--minutes", "1.5", "--offline"
    )

    assert code == 0, stderr
    folder = library / FOLDER
    plan = EditPlan.model_validate_json((folder / "edit/edit_plan.v1.json").read_bytes())
    render = Render.model_validate_json((folder / "renders/render.v1.json").read_bytes())
    (master,) = (folder / "renders").glob("*.mp4")
    assert master.relative_to(folder).as_posix() == render.file.path
    assert sha256_file(master) == render.file.sha256
    assert f"master render: {master}" in stdout
    spec = asyncio.run(probe_render(master))  # `br run` ran its own loop, so this test is sync
    assert (spec.resolution.width, spec.resolution.height) == (1920, 1080)
    assert spec.fps == pytest.approx(plan.production.fps, abs=0.01)
    assert spec.fps == pytest.approx(24, abs=0.01)  # the clip models' rate (#133)
    assert spec.duration_s == pytest.approx(plan.duration_s, abs=0.1)
    assert (spec.video_codec, spec.audio_codec, spec.sample_rate_hz) == ("h264", "aac", 48000)
    assert spec == render.spec
    assert not any((library / ".scratch").iterdir())


@pytest.mark.integration
def test_br_run_offline_prints_a_zero_cost_report(
    fresh_database_migrated: URL, tmp_path: Path
) -> None:
    code, stdout, stderr = _run(
        fresh_database_migrated,
        tmp_path / "library",
        "run",
        RINGS,
        "--minutes",
        "1.5",
        "--offline",
    )

    assert code == 0, stderr
    assert "This run: 0 calls, $0.0000" in stdout
    assert "what-if-earth-had-rings: $0.0000 of $20.0000 spent (0.0%), 0 calls" in stdout


@pytest.mark.integration
def test_br_run_offline_again_reuses_every_saved_artifact(
    fresh_database_migrated: URL, tmp_path: Path
) -> None:
    library = tmp_path / "library"
    args = ("run", RINGS, "--minutes", "1.5", "--offline")
    _run(fresh_database_migrated, library, *args)

    code, stdout, stderr = _run(fresh_database_migrated, library, *args)

    assert code == 0, stderr
    for stage, _, relative, _ in ARTIFACTS:
        assert f"{stage}: {relative} (reused)" in stdout
    assert "This run: 0 calls, $0.0000" in stdout
    versions = _query(fresh_database_migrated, "SELECT kind, version FROM artifacts ORDER BY id")
    assert versions == [(kind, 1) for _, kind, _, _ in ARTIFACTS]


@pytest.mark.integration
def test_br_run_refuses_another_length_for_an_existing_production(
    fresh_database_migrated: URL, tmp_path: Path
) -> None:
    library = tmp_path / "library"
    _run(fresh_database_migrated, library, "run", RINGS, "--minutes", "1.5", "--offline")

    code, _, stderr = _run(
        fresh_database_migrated, library, "run", RINGS, "--minutes", "3", "--offline"
    )

    assert code == 1
    assert "is 1.5 minutes, not 3" in stderr


# --- looks and --stop-after (#139) ---------------------------------------------------------

FLAT = "test-flat"
REFERENCE_IMAGE = REPO / "tests" / "fixtures" / "media" / "reference_640x360.png"


@pytest.fixture
def flat_look(tmp_path: Path) -> str:
    """The shipped brand bible with a second look on the reference-image model."""
    folder = tmp_path / "brand"
    folder.mkdir()
    (folder / "br_cinematic.cube").symlink_to(REPO / "brand" / "br_cinematic.cube")
    (folder / "looks" / FLAT).mkdir(parents=True)
    shutil.copy(REFERENCE_IMAGE, folder / "looks" / FLAT / "style.png")
    data = yaml.safe_load((REPO / "brand" / "brand_bible.yaml").read_text())
    data["looks"][FLAT] = {
        "style": "Flat vector shapes, soft gradients and glows",
        "lead_in": "Flat vector illustration, in the style of @image_1:",
        "references": [f"looks/{FLAT}/style.png"],
        "motion": "animated",
        "image_model": "higgsfield_image_references",
        "video_model": "higgsfield_video",
    }
    bible = folder / "brand_bible.yaml"
    bible.write_text(yaml.safe_dump(data, sort_keys=False))
    return str(bible)


def test_br_run_refuses_an_unknown_look_listing_the_known_ones(tmp_path: Path) -> None:
    result = runner.invoke(
        app,
        ["run", RINGS, "--minutes", "1.5", "--offline", "--look", "neon", "--brand", BRAND],
        env={"BR_LIBRARY_ROOT": str(tmp_path / "library")},
    )

    assert result.exit_code == 1
    assert result.stderr.splitlines()[-2:] == [
        f"br: {BRAND} has no look 'neon':",
        f"  - known looks: {', '.join(sorted(load_brand_bible(Path(BRAND)).looks))}",
    ]
    assert not (tmp_path / "library").exists()


def test_br_run_refuses_an_unknown_stage_to_stop_after(tmp_path: Path) -> None:
    result = runner.invoke(
        app,
        ["run", RINGS, "--minutes", "1.5", "--offline", "--stop-after", "clips"],
        env={"BR_LIBRARY_ROOT": str(tmp_path / "library")},
    )

    assert result.exit_code == 2
    assert "no stage 'clips'" in result.stderr


@pytest.mark.integration
def test_br_run_stop_after_keyframes_writes_stills_and_requests_no_clips(
    fresh_database_migrated: URL, tmp_path: Path
) -> None:
    library = tmp_path / "library"
    args = ("run", RINGS, "--minutes", "1.5", "--offline", "--stop-after", "keyframes")

    code, stdout, stderr = _run(fresh_database_migrated, library, *args)

    assert code == 0, stderr
    folder = library / FOLDER
    keyframes = Keyframes.model_validate_json((folder / "images/keyframes.v1.json").read_bytes())
    assert all(sha256_file(folder / s.keyframe.path) == s.keyframe.sha256 for s in keyframes.shots)
    kinds = _query(fresh_database_migrated, "SELECT kind FROM artifacts ORDER BY id")
    assert kinds == [("script",), ("storyboard",), ("keyframes",)]
    assets = _query(fresh_database_migrated, "SELECT DISTINCT kind::text FROM assets")
    assert assets == [("image",)]
    assert list((folder / "video").iterdir()) == []
    assert "Stopped after keyframes." in stdout


@pytest.mark.integration
def test_br_run_after_stopping_at_keyframes_makes_the_clips_from_the_saved_stills(
    fresh_database_migrated: URL, tmp_path: Path
) -> None:
    library = tmp_path / "library"
    args = ("run", RINGS, "--minutes", "1.5", "--offline")
    _run(fresh_database_migrated, library, *args, "--stop-after", "keyframes")
    stills = _query(fresh_database_migrated, "SELECT path FROM assets WHERE kind = 'image'")

    code, stdout, stderr = _run(fresh_database_migrated, library, *args)

    assert code == 0, stderr
    assert "keyframes: images/keyframes.v1.json (reused)" in stdout
    assert _query(fresh_database_migrated, "SELECT path FROM assets WHERE kind = 'image'") == stills
    folder = library / FOLDER
    keyframes = Keyframes.model_validate_json((folder / "images/keyframes.v1.json").read_bytes())
    visuals = Visuals.model_validate_json((folder / "video/visuals.v1.json").read_bytes())
    assert [v.keyframe for v in visuals.shots] == [k.keyframe for k in keyframes.shots]
    assert (folder / "renders").is_dir()


@pytest.mark.integration
def test_br_run_records_the_look_and_a_rerun_keeps_it(
    fresh_database_migrated: URL, tmp_path: Path, flat_look: str
) -> None:
    library = tmp_path / "library"
    args = ("run", RINGS, "--minutes", "1.5", "--offline", "--stop-after", "keyframes")
    _run(fresh_database_migrated, library, *args, "--look", FLAT, brand=flat_look)

    code, _, stderr = _run(fresh_database_migrated, library, *args, brand=flat_look)

    assert code == 0, stderr
    assert _query(fresh_database_migrated, "SELECT look FROM productions") == [(FLAT,)]
    folder = library / FOLDER
    keyframes = Keyframes.model_validate_json((folder / "images/keyframes.v1.json").read_bytes())
    assert keyframes.look == FLAT


@pytest.mark.integration
def test_br_run_refuses_another_look_for_an_existing_production(
    fresh_database_migrated: URL, tmp_path: Path, flat_look: str
) -> None:
    library = tmp_path / "library"
    args = ("run", RINGS, "--minutes", "1.5", "--offline", "--stop-after", "keyframes")
    _run(fresh_database_migrated, library, *args, "--look", FLAT, brand=flat_look)

    code, _, stderr = _run(
        fresh_database_migrated, library, *args, "--look", "cinematic-realism", brand=flat_look
    )

    assert code == 1
    assert "was made in the test-flat look, not cinematic-realism" in stderr


@pytest.mark.integration
def test_br_run_online_without_a_key_stops_before_any_call(
    fresh_database_migrated: URL, tmp_path: Path, chosen_voices: str
) -> None:
    code, _, stderr = _run(
        fresh_database_migrated,
        tmp_path / "library",
        *("run", RINGS, "--minutes", "1.5", "--yes"),
        brand=chosen_voices,
    )

    assert code == 1
    assert "openai" in stderr.lower()
    assert _query(fresh_database_migrated, "SELECT count(*) FROM provider_calls") == [(0,)]
    assert _query(fresh_database_migrated, "SELECT count(*) FROM artifacts") == [(0,)]


def test_br_run_reports_an_unreadable_brand_bible(tmp_path: Path) -> None:
    result = runner.invoke(
        app,
        ["run", RINGS, "--minutes", "1.5", "--offline", "--brand", str(tmp_path / "none.yaml")],
        env={"BR_LIBRARY_ROOT": str(tmp_path / "library")},
    )

    assert result.exit_code == 1
    assert "brand bible" in result.stderr


# --- the estimate: br run --dry-run, and the question a live run asks (#30) -----------------


@pytest.mark.integration
@pytest.mark.usefixtures("no_network")
def test_br_run_dry_run_prints_planned_calls_and_an_estimate_without_network(
    fresh_database_migrated: URL, tmp_path: Path, chosen_voices: str
) -> None:
    library = tmp_path / "library"

    code, stdout, stderr = _run(
        fresh_database_migrated,
        library,
        *("run", RINGS, "--minutes", "1.5", "--dry-run"),
        brand=chosen_voices,
    )

    assert code == 0, stderr
    assert "Estimate for what-if-earth-had-rings (new production" in stdout
    assert "asset.registered" not in stderr  # the rehearsal's own logs show only with -v
    for provider in ("openai", "elevenlabs", "higgsfield"):
        assert re.search(rf"^  {provider} \S+: \d+ calls?, \$\d+\.\d{{4}}$", stdout, re.M)
    estimate = re.search(r"^Estimated cost: \$(\d+\.\d{4}) for (\d+) planned calls", stdout, re.M)
    assert estimate is not None
    assert float(estimate.group(1)) > 0
    assert int(estimate.group(2)) > 0


@pytest.mark.integration
@pytest.mark.usefixtures("no_network")
@pytest.mark.parametrize(
    ("budget", "warned"), [pytest.param("0.01", True, id="too-small"), ("100", False)]
)
def test_br_run_dry_run_checks_the_estimate_against_the_budget_asked_for(
    fresh_database_migrated: URL, tmp_path: Path, chosen_voices: str, budget: str, warned: bool
) -> None:
    code, stdout, stderr = _run(
        fresh_database_migrated,
        tmp_path / "library",
        *("run", RINGS, "--minutes", "1.5", "--dry-run", "--budget", budget),
        brand=chosen_voices,
    )

    assert code == 0, stderr
    assert f"(budget ${float(budget):.4f}, $0.0000 spent)" in stdout
    assert ("Warning: that's over the budget left" in stdout) is warned


@pytest.mark.integration
@pytest.mark.usefixtures("no_network")
def test_br_run_live_warns_against_the_budget_asked_for_and_declining_keeps_none(
    fresh_database_migrated: URL, tmp_path: Path, chosen_voices: str
) -> None:
    code, stdout, stderr = _run(
        fresh_database_migrated,
        tmp_path / "library",
        *("run", RINGS, "--minutes", "1.5", "--budget", "0.01"),
        brand=chosen_voices,
        answer="n\n",
    )

    assert code == 1
    assert "(budget $0.0100, $0.0000 spent)" in stdout
    assert "Warning: that's over the budget left" in stdout
    assert "Nothing was spent." in stderr
    assert _query(fresh_database_migrated, "SELECT count(*) FROM productions") == [(0,)]


@pytest.mark.integration
def test_br_run_changes_an_existing_productions_budget(
    fresh_database_migrated: URL, tmp_path: Path
) -> None:
    library = tmp_path / "library"
    args = ("run", RINGS, "--minutes", "1.5", "--offline", "--stop-after", "script")
    _run(fresh_database_migrated, library, *args)

    code, stdout, stderr = _run(fresh_database_migrated, library, *args, "--budget", "45")

    assert code == 0, stderr
    assert "of $45.0000 spent" in stdout
    assert _query(fresh_database_migrated, "SELECT budget_usd::text FROM productions") == [
        ("45.0000",)
    ]


@pytest.mark.integration
def test_br_run_dry_run_keeps_no_production_and_spends_nothing(
    fresh_database_migrated: URL, tmp_path: Path, chosen_voices: str
) -> None:
    library = tmp_path / "library"

    code, _, stderr = _run(
        fresh_database_migrated,
        library,
        *("run", RINGS, "--minutes", "1.5", "--dry-run"),
        brand=chosen_voices,
    )

    assert code == 0, stderr
    for table in ("productions", "artifacts", "assets", "provider_calls"):
        assert _query(fresh_database_migrated, f"SELECT count(*) FROM {table}") == [(0,)]
    assert not (library / FOLDER).exists()
    assert not any((library / ".scratch").iterdir())


@pytest.mark.integration
def test_br_run_dry_run_lists_the_placeholder_voices_a_live_run_would_stop_at(
    fresh_database_migrated: URL, tmp_path: Path, placeholder_voices: str
) -> None:
    code, stdout, stderr = _run(
        fresh_database_migrated,
        tmp_path / "library",
        *("run", RINGS, "--minutes", "1.5", "--dry-run"),
        brand=placeholder_voices,
    )

    assert code == 1
    assert "Estimated cost: $" in stdout
    assert "a live run would stop at these requests" in stderr
    assert "placeholder-primary" in stderr


@pytest.mark.integration
def test_br_run_live_asks_before_spending_and_declining_spends_nothing(
    fresh_database_migrated: URL, tmp_path: Path, chosen_voices: str
) -> None:
    code, stdout, stderr = _run(
        fresh_database_migrated,
        tmp_path / "library",
        *("run", RINGS, "--minutes", "1.5"),
        brand=chosen_voices,
        answer="n\n",
    )

    assert code == 1
    assert re.search(r"Spend about \$\d+\.\d{2} on what-if-earth-had-rings\?", stdout)
    assert "Nothing was spent." in stderr
    assert _query(fresh_database_migrated, "SELECT count(*) FROM provider_calls") == [(0,)]
    assert _query(fresh_database_migrated, "SELECT count(*) FROM productions") == [(0,)]


@pytest.mark.integration
def test_br_run_live_without_an_answer_spends_nothing_and_points_at_yes(
    fresh_database_migrated: URL, tmp_path: Path, chosen_voices: str
) -> None:
    code, _, stderr = _run(
        fresh_database_migrated,
        tmp_path / "library",
        *("run", RINGS, "--minutes", "1.5"),
        brand=chosen_voices,
    )

    assert code == 1
    assert "Nothing was spent: no answer. Pass --yes to spend without asking." in stderr
    assert _query(fresh_database_migrated, "SELECT count(*) FROM provider_calls") == [(0,)]


@pytest.mark.integration
@pytest.mark.usefixtures("no_network")
def test_br_run_live_rerun_of_a_completed_production_costs_nothing_without_asking(
    fresh_database_migrated: URL, tmp_path: Path, chosen_voices: str
) -> None:
    library = tmp_path / "library"
    args = ("run", RINGS, "--minutes", "1.5")
    _run(fresh_database_migrated, library, *args, "--offline", brand=chosen_voices)

    code, stdout, stderr = _run(fresh_database_migrated, library, *args, brand=chosen_voices)

    assert code == 0, stderr
    assert "Nothing to pay for: every planned call is saved, cached or free." in stdout
    assert "Spend about" not in stdout
    assert "This run: 0 calls, $0.0000 (estimated $0.0000)" in stdout
    assert _query(fresh_database_migrated, "SELECT count(*) FROM provider_calls") == [(0,)]
