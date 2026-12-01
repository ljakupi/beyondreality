"""FFmpegAdapter v0: renders an edit plan's 16:9 master with one FFmpeg command.

`build` checks the plan asks only for what v0 can do, then writes its filtergraph into the
working folder (for the record and for debugging). `render` runs FFmpeg once per encoder in
`encoders` until one succeeds: VideoToolbox first (fast, on a Mac), then libx264. The file is
written under a temporary name and renamed when FFmpeg exits cleanly, so a failed render leaves
nothing that looks finished. Measuring it is the caller's job (editors don't import `media`).

What v0 leaves out, and which issue brings it: titles, burned-in and sidecar captions (#49);
spot effects, ducking, the brand LUT and loudness normalisation (#50); camera moves, ranges and
reframed exports (later milestones).
"""

import asyncio
import os
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path

from brstudio.contracts.edit_plan import Aspect, EditPlan, Export
from brstudio.contracts.storyboard import CameraMove
from brstudio.editors.base import BuildResult, Capability, RenderedExport
from brstudio.editors.ffmpeg.plan_graph import AUDIO_OUT, SAMPLE_RATE, VIDEO_OUT, plan_graph
from brstudio.errors import EditorCapabilityError, RenderError
from brstudio.files import atomic_write_bytes
from brstudio.logging import get_logger

NAME = "ffmpeg"
# H.264 encoders in the order tried: hardware first, then software (.claude/rules/media.md).
H264_ENCODERS = ("h264_videotoolbox", "libx264")
_ENCODER_OPTIONS: dict[str, tuple[str, ...]] = {
    # VideoToolbox has no constant-quality mode on every Mac, so it gets a generous bitrate: the
    # 1080p clips arrive at 15-21 Mbps, and a 12 Mbps master visibly softened them (#133).
    "h264_videotoolbox": ("-b:v", "24M", "-profile:v", "high"),
    "libx264": ("-preset", "medium", "-crf", "16", "-profile:v", "high"),
}
_AUDIO_OPTIONS = ("-c:a", "aac", "-b:a", "192k", "-ar", str(SAMPLE_RATE), "-ac", "2")
_CONTAINER_OPTIONS = ("-pix_fmt", "yuv420p", "-movflags", "+faststart")
_STDERR_CHARS = 400
CAPABILITIES = frozenset(
    {
        Capability.CUT,
        Capability.CROSSFADE,
        Capability.DIP_TO_BLACK,
        Capability.NARRATION,
        Capability.MUSIC,
    }
)

# Runs a command and returns its exit code and stderr; injected so tests can fail an encoder.
type CommandRunner = Callable[[Sequence[str]], Awaitable[tuple[int, bytes]]]


async def run_command(args: Sequence[str]) -> tuple[int, bytes]:
    """Run `args` without a shell; RenderError if the program isn't installed."""
    try:
        process = await asyncio.create_subprocess_exec(
            *args,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
    except FileNotFoundError as error:
        raise RenderError(f"{args[0]} not found; install FFmpeg (see docs/setup.md)") from error
    _, stderr = await process.communicate()
    return process.returncode or 0, stderr


class FFmpegAdapter:
    """The FFmpeg editor: one filtergraph per plan, one command per export."""

    def __init__(
        self,
        media_root: Path,
        *,
        encoders: Sequence[str] = H264_ENCODERS,
        ffmpeg: str = "ffmpeg",
        runner: CommandRunner = run_command,
    ) -> None:
        unknown = [e for e in encoders if e not in _ENCODER_OPTIONS]
        if unknown or not encoders:
            raise RenderError(f"unknown or no H.264 encoders: {list(encoders)}")
        self._media_root = media_root
        self._encoders = tuple(encoders)
        self._ffmpeg = ffmpeg
        self._run = runner

    @property
    def name(self) -> str:
        """This editor's name."""
        return NAME

    def capabilities(self) -> frozenset[Capability]:
        """What v0 renders: cuts, crossfades, dips to black, narration and music."""
        return CAPABILITIES

    def build(self, plan: EditPlan, workdir: Path) -> BuildResult:
        """Write `plan`'s filtergraph to `workdir`; EditorCapabilityError if v0 can't render it."""
        if missing := unsupported(plan):
            raise EditorCapabilityError(f"FFmpegAdapter v0 can't render {'; '.join(missing)}")
        workdir.mkdir(parents=True, exist_ok=True)
        script = workdir / "filtergraph.txt"
        atomic_write_bytes(script, (plan_graph(plan).graph.render() + "\n").encode("utf-8"))
        return BuildResult(NAME, plan, workdir, script, skipped(plan))

    async def render(self, build: BuildResult, export: Export) -> RenderedExport:
        """Render `export` into the build's folder with the first encoder that works."""
        if missing := unsupported_export(export):
            raise EditorCapabilityError(f"FFmpegAdapter v0 can't render {missing}")
        target = build.workdir / f"{export.name}.mp4"
        partial = build.workdir / f".partial-{export.name}.mp4"
        failures = []
        for encoder in self._encoders:
            code, stderr = await self._run(self.command(build, encoder, partial))
            if code == 0 and partial.is_file() and partial.stat().st_size > 0:
                os.replace(partial, target)
                return RenderedExport(export.name, target, encoder)
            partial.unlink(missing_ok=True)
            tail = stderr.decode("utf-8", "replace")[-_STDERR_CHARS:].strip()
            failures.append(f"{encoder} (exit {code}): {tail}")
            get_logger().warning("render.encoder_failed", encoder=encoder, exit_code=code)
        raise RenderError(f"no encoder could render {export.name}: {' | '.join(failures)}")

    def command(self, build: BuildResult, encoder: str, output: Path) -> list[str]:
        """The FFmpeg command rendering `build` with `encoder` to `output`."""
        graph = plan_graph(build.plan)
        args = [self._ffmpeg, "-nostdin", "-hide_banner", "-y", "-loglevel", "error"]
        for path in graph.inputs:
            args += ["-i", str(self._media_root / path)]
        args += ["-filter_complex_script", str(build.script)]
        args += ["-map", f"[{VIDEO_OUT}]", "-map", f"[{AUDIO_OUT}]"]
        args += ["-c:v", encoder, *_ENCODER_OPTIONS[encoder], "-r", f"{graph.fps:g}"]
        args += [*_AUDIO_OPTIONS, *_CONTAINER_OPTIONS, "-f", "mp4", str(output)]
        return args


def unsupported(plan: EditPlan) -> list[str]:
    """What `plan` asks for that v0 can't render, with the issue that brings each."""
    tracks = plan.tracks
    missing = []
    moves = sorted({c.motion.value for c in tracks.v1 if c.motion is not CameraMove.STATIC})
    if moves:
        missing.append(f"camera moves ({', '.join(moves)})")
    if tracks.a3_sfx:
        missing.append("sound effects (#50)")
    if tracks.t1_titles:
        missing.append("titles (#49)")
    if plan.captions.burn_in:
        missing.append("burned-in captions (#49)")
    return missing


def unsupported_export(export: Export) -> str | None:
    """Why v0 can't render `export`, or None: it renders only the full film at 16:9."""
    if export.aspect is not Aspect.WIDE:
        return f"the {export.aspect} export {export.name!r} (reframing comes later)"
    if not export.is_full:
        return f"the range export {export.name!r} (ranges come later)"
    return None


def skipped(plan: EditPlan) -> tuple[str, ...]:
    """What `plan` asks for that v0 leaves out of the render without failing it."""
    notes = [
        f"the brand LUT {plan.brand.lut.path} (#50)",
        f"loudness normalisation to {plan.brand.loudness_lufs:g} LUFS (#50)",
    ]
    if any(clip.duck_db is not None for clip in plan.tracks.a2_music):
        notes.append("ducking under narration: music plays at a constant duck_db (#50)")
    if plan.captions.sidecar is not None:
        notes.append(f"the {plan.captions.sidecar} caption sidecar (#49)")
    return tuple(notes)
