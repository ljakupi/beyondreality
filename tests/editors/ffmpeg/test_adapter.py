import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from brstudio.contracts.edit_plan import Aspect, EditPlan, Export
from brstudio.editors.base import Capability
from brstudio.editors.ffmpeg.adapter import H264_ENCODERS, FFmpegAdapter, skipped
from brstudio.errors import EditorCapabilityError, RenderError
from brstudio.media.video import probe_render
from tests.contracts.paths import with_value
from tests.editors.ffmpeg.plans import RINGS, five_second_plan

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
MASTER = Export(name="master", aspect=Aspect.WIDE, from_s=None, to_s=None, reframe=None)


def _plan(data: dict[str, Any]) -> EditPlan:
    return EditPlan.model_validate_json(json.dumps(data))


class _Runner:
    """Records commands; fails the encoders in `failing`, else writes a stand-in output file."""

    def __init__(self, failing: Sequence[str] = ()) -> None:
        self.failing = set(failing)
        self.encoders: list[str] = []

    async def __call__(self, args: Sequence[str]) -> tuple[int, bytes]:
        encoder = args[list(args).index("-c:v") + 1]
        self.encoders.append(encoder)
        if encoder in self.failing:
            return 1, f"Unknown encoder '{encoder}'".encode()
        Path(args[-1]).write_bytes(b"mp4")
        return 0, b""


def test_ffmpeg_adapter_declares_what_v0_renders() -> None:
    adapter = FFmpegAdapter(Path("media"))

    assert adapter.name == "ffmpeg"
    assert Capability.CROSSFADE in adapter.capabilities()
    assert Capability.TITLES not in adapter.capabilities()


@pytest.mark.parametrize(
    ("path", "value", "problem"),
    [
        ("tracks.v1.0.motion", "push_in", r"camera moves \(push_in\)"),
        (
            "tracks.t1_titles",
            [{"text": "Intro", "at_s": 0, "duration_s": 2, "style": "chapter"}],
            "titles",
        ),
        (
            "tracks.a3_sfx",
            [{"asset": RINGS["tracks"]["a2_music"][0]["asset"], "at_s": 1, "duration_s": 1}],
            "sound effects",
        ),
        ("captions.burn_in", True, "burned-in captions"),
    ],
)
def test_ffmpeg_adapter_build_refuses_what_v0_cant_render(
    tmp_path: Path, path: str, value: object, problem: str
) -> None:
    with pytest.raises(EditorCapabilityError, match=problem):
        FFmpegAdapter(tmp_path).build(_plan(with_value(RINGS, path, value)), tmp_path / "work")


def test_ffmpeg_adapter_build_writes_the_filtergraph(tmp_path: Path) -> None:
    build = FFmpegAdapter(tmp_path).build(_plan(RINGS), tmp_path / "work")

    assert build.script.read_text() == (FIXTURES / "editors" / "rings.filtergraph.txt").read_text()


def test_skipped_names_the_lut_loudness_ducking_and_sidecar() -> None:
    notes = " ".join(skipped(_plan(RINGS)))

    assert all(word in notes for word in ("LUT", "-14 LUFS", "duck", "srt"))


@pytest.mark.parametrize(
    ("export", "problem"),
    [
        ({"aspect": "9:16", "from_s": None, "to_s": None, "reframe": "center"}, "9:16 export"),
        ({"aspect": "16:9", "from_s": 1.0, "to_s": 3.0, "reframe": None}, "range export"),
    ],
)
async def test_ffmpeg_adapter_render_refuses_exports_v0_cant_make(
    tmp_path: Path, export: dict[str, object], problem: str
) -> None:
    adapter = FFmpegAdapter(tmp_path, runner=_Runner())
    build = adapter.build(_plan(RINGS), tmp_path / "work")
    short = Export.model_validate_json(json.dumps({"name": "short", **export}))

    with pytest.raises(EditorCapabilityError, match=problem):
        await adapter.render(build, short)


async def test_ffmpeg_adapter_falls_back_to_libx264_when_videotoolbox_fails(tmp_path: Path) -> None:
    runner = _Runner(failing=["h264_videotoolbox"])
    adapter = FFmpegAdapter(tmp_path, runner=runner)
    build = adapter.build(_plan(RINGS), tmp_path / "work")

    rendered = await adapter.render(build, MASTER)

    assert runner.encoders == ["h264_videotoolbox", "libx264"]
    assert (rendered.encoder, rendered.path) == ("libx264", tmp_path / "work" / "master.mp4")
    assert rendered.path.read_bytes() == b"mp4"
    assert not list((tmp_path / "work").glob(".partial-*"))


async def test_ffmpeg_adapter_render_fails_when_every_encoder_fails(tmp_path: Path) -> None:
    adapter = FFmpegAdapter(tmp_path, runner=_Runner(failing=H264_ENCODERS))
    build = adapter.build(_plan(RINGS), tmp_path / "work")

    with pytest.raises(
        RenderError, match=r"no encoder could render master.*Unknown encoder 'libx264'"
    ):
        await adapter.render(build, MASTER)
    assert not list((tmp_path / "work").glob("*.mp4"))


def test_ffmpeg_adapter_refuses_an_unknown_encoder() -> None:
    with pytest.raises(RenderError, match=r"unknown or no H\.264 encoders"):
        FFmpegAdapter(Path("media"), encoders=("h265",))


def test_ffmpeg_adapter_command_opens_each_input_from_the_media_root(tmp_path: Path) -> None:
    adapter = FFmpegAdapter(tmp_path / "prod")
    build = adapter.build(_plan(RINGS), tmp_path / "work")

    args = adapter.command(build, "libx264", tmp_path / "out.mp4")

    assert args[:4] == ["ffmpeg", "-nostdin", "-hide_banner", "-y"]
    first = args.index("-i")
    assert args[first + 1] == str(tmp_path / "prod" / RINGS["tracks"]["v1"][0]["asset"]["path"])
    assert args[args.index("-c:v") + 1] == "libx264"
    assert args[args.index("-r") + 1] == "30"


# --- a real render ----------------------------------------------------------------------


@pytest.mark.integration
async def test_ffmpeg_adapter_renders_a_five_second_plan_ffprobe_accepts(tmp_path: Path) -> None:
    plan = await five_second_plan(tmp_path / "prod")
    adapter = FFmpegAdapter(tmp_path / "prod")
    build = adapter.build(plan, tmp_path / "work")

    rendered = await adapter.render(build, MASTER)

    spec = await probe_render(rendered.path)
    assert rendered.encoder in H264_ENCODERS
    assert (spec.resolution.width, spec.resolution.height) == (1920, 1080)
    assert spec.fps == pytest.approx(30, abs=0.01)
    assert spec.duration_s == pytest.approx(5.0, abs=0.1)
    assert (spec.video_codec, spec.audio_codec, spec.sample_rate_hz) == ("h264", "aac", 48000)


@pytest.mark.parametrize(
    ("encoder", "option", "value"),
    [
        pytest.param("h264_videotoolbox", "-b:v", "24M", id="videotoolbox-bitrate"),
        pytest.param("libx264", "-crf", "16", id="libx264-quality"),
    ],
)
def test_ffmpeg_adapter_encodes_the_master_well_above_the_clips_bitrate_loss(
    tmp_path: Path, encoder: str, option: str, value: str
) -> None:
    adapter = FFmpegAdapter(tmp_path / "prod")
    build = adapter.build(_plan(RINGS), tmp_path / "work")

    args = adapter.command(build, encoder, tmp_path / "out.mp4")

    # The 1080p clips arrive at 15-21 Mbps; a 12 Mbps master visibly softened them (#133).
    assert args[args.index(option) + 1] == value
