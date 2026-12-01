"""An edit plan as one FFmpeg filtergraph: the picture track cut and crossfaded, the sound mixed.

Pure: the same plan always makes the same graph, which a snapshot test pins. Times become frame
numbers on the master's timeline (`round(t * fps)`) and clips are trimmed by frame, so rounding
never accumulates and the film is exactly as many frames as the plan is long.

- Picture: each clip is conformed to the master (frame rate, size with letterboxing, square
  pixels, yuv420p) and trimmed to its frames. Clips are joined in order: `xfade` where the plan
  crossfades, `concat` for a straight cut.
- A crossfade is centred on the cut (ADR 0009): each clip runs half its length into the handle
  beyond the cut, and the fade starts half its length before the cut, so the film keeps its
  length. The half is whole frames rounded down, so it never needs more source than the plan
  promises. A dip to black fades each clip within its own frames, half the dip on each side of the
  cut; the dip that ends the film fades the last clip out over its whole length.
- Sound: every narration and music clip is resampled to 48 kHz stereo, trimmed, delayed to its
  place by sample and mixed at unity. Until ducking arrives (#50), music plays at a constant
  `duck_db` below its level. The mix is padded or cut to the film's exact length.
"""

import math
from dataclasses import dataclass

from brstudio.contracts.edit_plan import EditPlan, Transition, TransitionType, VideoClip
from brstudio.editors.ffmpeg.graph import Filter, FilterGraph, filter_

SAMPLE_RATE = 48_000
VIDEO_OUT = "vout"
AUDIO_OUT = "aout"
# Absorbs float noise when a time is a whole number of frames (0.2 * 30 = 6.000000000000001).
_FRAME_EPSILON = 1e-6


@dataclass(frozen=True, slots=True)
class PlanGraph:
    """A plan's filtergraph, the files to open as FFmpeg inputs (in `-i` order, relative to the
    production folder) and the film's length in frames."""

    inputs: tuple[str, ...]
    graph: FilterGraph
    frames: int
    fps: float

    @property
    def duration_s(self) -> float:
        """The film's length in seconds: its whole frames at the master's rate."""
        return self.frames / self.fps


def plan_graph(plan: EditPlan) -> PlanGraph:
    """The filtergraph rendering `plan`'s picture to [vout] and its sound to [aout]."""
    fps = plan.production.fps
    graph = FilterGraph()
    inputs: list[str] = []
    cuts = [_frame(clip.at_s, fps) for clip in plan.tracks.v1]
    total = _frame(plan.duration_s, fps)
    cuts.append(total)
    _picture(plan, graph, inputs, cuts)
    _sound(plan, graph, inputs, total / fps)
    return PlanGraph(tuple(inputs), graph, total, fps)


# --- picture -------------------------------------------------------------------------------


def _picture(plan: EditPlan, graph: FilterGraph, inputs: list[str], cuts: list[int]) -> None:
    """Conform and trim each clip, then join them: [vout] is the whole picture track."""
    fps = plan.production.fps
    clips = plan.tracks.v1
    pads = []
    for n, clip in enumerate(clips):
        before = clips[n - 1].transition_out if n > 0 else None
        is_last = n == len(clips) - 1
        inputs.append(clip.asset.path)
        filters = _clip_filters(plan, clip, cuts[n + 1] - cuts[n], before, is_last=is_last)
        pads.append(graph.add([f"{len(inputs) - 1}:v"], filters, f"v{n}"))
    joined = pads[0]
    for n in range(1, len(clips)):
        transition = clips[n - 1].transition_out
        if transition is not None and transition.type is TransitionType.CROSSFADE:
            half = _half(transition, fps)
            xfade = filter_(
                "xfade",
                transition="fade",
                duration=2 * half / fps,
                offset=(cuts[n] - half) / fps,
            )
            joined = graph.add([joined, pads[n]], [xfade], f"j{n}")
        else:
            concat = filter_("concat", n=2, v=1, a=0)
            joined = graph.add([joined, pads[n]], [concat], f"j{n}")
    ends = [filter_("trim", end_frame=cuts[-1]), filter_("setpts", "PTS-STARTPTS")]
    graph.add([joined], ends, VIDEO_OUT)


def _clip_filters(
    plan: EditPlan,
    clip: VideoClip,
    length: int,
    before: Transition | None,
    *,
    is_last: bool,
) -> list[Filter]:
    """One clip's filters: conform it, trim its frames (with any crossfade handles), fade it."""
    fps = plan.production.fps
    size = plan.production.resolution
    after = clip.transition_out
    lead = _half(before, fps) if _is(before, TransitionType.CROSSFADE) else 0
    tail = _half(after, fps) if _is(after, TransitionType.CROSSFADE) else 0
    start = max(0, _frame(clip.in_s, fps) - lead)
    frames = lead + length + tail
    filters = [
        filter_("fps", fps),
        filter_("trim", start_frame=start, end_frame=start + frames),
        filter_("setpts", "PTS-STARTPTS"),
        # concat outputs FFmpeg's default timebase and xfade needs both inputs on one, so every
        # clip uses that timebase from the start.
        filter_("settb", "AVTB"),
        filter_("scale", size.width, size.height, force_original_aspect_ratio="decrease"),
        filter_("pad", size.width, size.height, "(ow-iw)/2", "(oh-ih)/2", color="black"),
        filter_("setsar", 1),
        filter_("format", "yuv420p"),
    ]
    if before is not None and _is(before, TransitionType.DIP_TO_BLACK):
        filters.append(filter_("fade", type="in", start_frame=0, nb_frames=_half(before, fps)))
    if after is not None and _is(after, TransitionType.DIP_TO_BLACK):
        fade = min(frames, _frame(after.duration_s, fps)) if is_last else _half(after, fps)
        fade = max(1, fade)
        filters.append(filter_("fade", type="out", start_frame=frames - fade, nb_frames=fade))
    return filters


def _is(transition: Transition | None, kind: TransitionType) -> bool:
    return transition is not None and transition.type is kind


def _half(transition: Transition | None, fps: float) -> int:
    """Half a transition in whole frames, rounded down (at least one): its share on each side of
    the cut. Rounding down keeps a crossfade within the handles the plan promises (ADR 0009)."""
    if transition is None:
        return 0
    return max(1, math.floor(transition.duration_s * fps / 2 + _FRAME_EPSILON))


def _frame(seconds: float, fps: float) -> int:
    """The frame of the master's timeline nearest `seconds`."""
    return round(seconds * fps)


# --- sound ---------------------------------------------------------------------------------


def _sound(plan: EditPlan, graph: FilterGraph, inputs: list[str], length_s: float) -> None:
    """Place every narration and music clip and mix them: [aout] is the film's sound."""
    tracks = plan.tracks
    pads = []
    placed: list[tuple[str, float, float, float | None]] = [
        (clip.asset.path, clip.at_s, clip.duration_s, None) for clip in tracks.a1_narration
    ]
    placed += [(c.asset.path, c.at_s, c.duration_s, c.duck_db) for c in tracks.a2_music]
    for n, (path, at_s, duration_s, gain_db) in enumerate(placed):
        inputs.append(path)
        filters = _placed_filters(at_s, duration_s, gain_db)
        pads.append(graph.add([f"{len(inputs) - 1}:a"], filters, f"a{n}"))
    samples = round(length_s * SAMPLE_RATE)
    if not pads:
        silence = [filter_("anullsrc", r=SAMPLE_RATE, cl="stereo")]
        pads.append(graph.add([], silence, "silence"))
    mix = [
        filter_("amix", inputs=len(pads), duration="longest", dropout_transition=0, normalize=0),
        filter_("apad", whole_len=samples),
        filter_("atrim", end_sample=samples),
        filter_("asetpts", "PTS-STARTPTS"),
    ]
    graph.add(pads, mix, AUDIO_OUT)


def _placed_filters(at_s: float, duration_s: float, gain_db: float | None) -> list[Filter]:
    """One audio clip as 48 kHz stereo, its length trimmed, delayed to `at_s` to the sample."""
    filters = [
        filter_("aresample", SAMPLE_RATE),
        filter_("aformat", sample_fmts="fltp", channel_layouts="stereo"),
        filter_("atrim", end_sample=round(duration_s * SAMPLE_RATE)),
        filter_("asetpts", "PTS-STARTPTS"),
    ]
    if gain_db is not None:
        filters.append(filter_("volume", f"{gain_db:g}dB"))
    filters.append(filter_("adelay", delays=f"{round(at_s * SAMPLE_RATE)}S", all=1))
    return filters
