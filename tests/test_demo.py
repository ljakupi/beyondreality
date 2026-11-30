import asyncio
import json
import shutil
import subprocess
from dataclasses import fields
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from brstudio.cli import app
from brstudio.config.settings import Settings
from brstudio.demo import DEMO_FILES, DemoResult, run_offline_demo
from brstudio.errors import FakeProviderError
from brstudio.hashing import sha256_file
from brstudio.providers.factory import ProviderContext, RealAdapters

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg is not installed"),
]


def _online_settings(library: Path) -> Settings:
    # offline=False on purpose: the demo must force fakes, and no real adapter exists to build.
    return Settings(offline=False, library_root=library, _env_file=None)


@pytest.fixture(scope="module")
def library(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("library")


@pytest.fixture(scope="module")
def demo(library: Path) -> DemoResult:
    """One demo run shared by the module's tests, because each run renders real media."""
    return asyncio.run(run_offline_demo(_online_settings(library)))


def test_run_offline_demo_writes_every_file_into_a_numbered_folder(
    demo: DemoResult, library: Path
) -> None:
    result = demo

    assert result.folder == library / "_demos" / "0001-offline-demo"
    assert sorted(str(p.relative_to(result.folder)) for p in result.files) == sorted(DEMO_FILES)
    assert all(path.is_file() for path in result.files)


def test_run_offline_demo_video_passes_ffprobe(demo: DemoResult) -> None:
    video = demo.folder / "video" / "clip.mp4"

    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(video)],
        check=True,
        capture_output=True,
    )
    stream = json.loads(out.stdout)["streams"][0]
    assert (stream["width"], stream["height"], stream["r_frame_rate"]) == (1920, 1080, "30/1")


def test_run_offline_demo_manifest_lists_each_file_with_its_hash(demo: DemoResult) -> None:
    result = demo

    manifest = json.loads((result.folder / "manifest.json").read_text())
    assert manifest["offline"] is True
    assert manifest["total_cost_usd"] == "0"
    for entry in manifest["files"]:
        assert sha256_file(result.folder / entry["path"]) == entry["sha256"]


async def test_run_offline_demo_numbers_each_run(demo: DemoResult, library: Path) -> None:
    second = await run_offline_demo(_online_settings(library))

    assert (demo.folder.name, second.folder.name) == ("0001-offline-demo", "0002-offline-demo")


def test_run_offline_demo_links_media_to_the_shared_cache(demo: DemoResult, library: Path) -> None:
    clip = demo.folder / "video" / "clip.mp4"
    blob = library / "_cache" / "blobs" / sha256_file(clip)[:2] / sha256_file(clip)
    assert clip.stat().st_ino == blob.stat().st_ino


@pytest.mark.usefixtures("isolated_config")
def test_cli_demo_prints_the_folder_and_its_files(tmp_path: Path) -> None:
    result = CliRunner().invoke(app, ["demo"], env={"BR_LIBRARY_ROOT": str(tmp_path)})

    assert result.exit_code == 0, result.output
    assert str(tmp_path / "_demos" / "0001-offline-demo") in result.stdout
    assert "video/clip.mp4" in result.stdout


def _never(context: ProviderContext) -> Any:  # Any: stands in for every capability's adapter
    raise AssertionError("br demo built a real adapter")


async def test_run_offline_demo_never_builds_a_real_adapter(tmp_path: Path) -> None:
    every_adapter = RealAdapters(**{field.name: _never for field in fields(RealAdapters)})

    result = await run_offline_demo(_online_settings(tmp_path), real=every_adapter)

    assert result.folder.is_dir()


async def test_run_offline_demo_leaves_no_folder_when_ffmpeg_is_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path / "empty-bin"))

    with pytest.raises(FakeProviderError, match="not found"):
        await run_offline_demo(_online_settings(tmp_path / "library"))

    assert not (tmp_path / "library" / "_demos").exists()
