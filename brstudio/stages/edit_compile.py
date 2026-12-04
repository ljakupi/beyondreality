"""The edit plan compiler: storyboard, narration, alignment and assets in, `EditPlan` out.

Pure and deterministic (red line 7): the same inputs always make the same plan, byte for byte,
with no clock, no randomness and no I/O. The picture is one clip per shot, placed where the
narration fitted it. Transitions sit on the cut (ADR 0009): a crossfade where the storyboard
changes scene, a straight cut within a scene, and a dip to black at the end. A crossfade needs
half its length of source beyond the cut on both sides, which visuals leaves as a handle
(`HANDLE_S`); where a clip lacks it, the cut stays straight. Music is trimmed to the film and
ducked under the narration. Titles arrive with captions (#49).
"""

from collections.abc import Mapping
from dataclasses import dataclass

from brstudio.contracts.asset import Resolution
from brstudio.contracts.base import TIME_TOLERANCE_S, FileRef
from brstudio.contracts.edit_plan import (
    Aspect,
    BrandLook,
    Captions,
    EditPlan,
    Export,
    LutFile,
    MusicClip,
    NarrationClip,
    Production,
    Tracks,
    Transition,
    TransitionType,
    VideoClip,
)
from brstudio.contracts.music import Music
from brstudio.contracts.narration import Narration, ShotTiming
from brstudio.contracts.packaging import ChapterMarker
from brstudio.contracts.script import Script
from brstudio.contracts.storyboard import CameraMove, Storyboard
from brstudio.contracts.visuals import ShotVisual, Visuals
from brstudio.errors import StageInputError
from brstudio.stages.visual_checks import LENGTH_TOLERANCE_S
from brstudio.stages.visuals import HANDLE_S

# The master's frame: 1920x1080 at 24 fps, the clip models' own rate. The plan's default was
# 30 fps, but converting 24 fps clips to 30 repeats every fourth frame and pans judder (#133).
MASTER_FPS = 24.0
MASTER_RESOLUTION = Resolution(width=1920, height=1080)
# A crossfade between scenes. Half of it is shown beyond the cut on each side, so it's at most
# the handle visuals leaves after each shot, even for a clip that crossfades at both ends.
CROSSFADE_S = HANDLE_S
END_FADE_S = 1.0  # the dip to black that ends the film
MUSIC_DUCK_DB = -12.0  # how far the music drops under the narration
INTRO_TITLE = "Intro"  # the chapter the hook opens; YouTube wants the first chapter at 0:00


@dataclass(frozen=True, slots=True)
class EditSources:
    """Everything the compiler reads: the earlier stages' artifacts and the brand's look."""

    slug: str
    title: str
    script: Script
    storyboard: Storyboard
    narration: Narration
    visuals: Visuals
    music: Music
    lut: LutFile
    loudness_lufs: float


def compile_edit_plan(sources: EditSources) -> EditPlan:
    """The edit plan for `sources`. StageInputError when they can't make a valid one."""
    narration = sources.narration
    film_end = narration.duration_s
    return EditPlan(
        schema_version="1.0",
        production=Production(
            slug=sources.slug,
            title=sources.title,
            fps=MASTER_FPS,
            resolution=MASTER_RESOLUTION,
        ),
        brand=BrandLook(lut=sources.lut, loudness_lufs=sources.loudness_lufs),
        tracks=Tracks(
            v1=picture(sources.storyboard, narration.shots, sources.visuals),
            a1_narration=narration_clips(narration),
            a2_music=music_clips(sources.music, film_end),
            a3_sfx=(),
            t1_titles=(),
        ),
        captions=Captions(source=_required_file(narration), burn_in=False, sidecar="srt"),
        chapters=chapters(sources.script, narration),
        exports=(Export(name="master", aspect=Aspect.WIDE, from_s=None, to_s=None, reframe=None),),
    )


def picture(
    storyboard: Storyboard, shots: tuple[ShotTiming, ...], visuals: Visuals
) -> tuple[VideoClip, ...]:
    """One clip per fitted shot, back to back, with a crossfade where the scene changes."""
    clips_by_id = {visual.id: visual for visual in visuals.shots}
    scene_of = {shot.id: scene.id for scene in storyboard.scenes for shot in scene.shots}
    sources = [_visual(clips_by_id, shot) for shot in shots]
    clips: list[VideoClip] = []
    in_s = 0.0
    for n, (shot, visual) in enumerate(zip(shots, sources, strict=True)):
        _require_body(shot, visual, in_s)
        transition = _transition_out(shots, sources, n, in_s, scene_of)
        clips.append(
            VideoClip(
                id=shot.id,
                asset=visual.clip,
                in_s=in_s,
                out_s=in_s + shot.duration_s,
                at_s=shot.at_s,
                motion=CameraMove.STATIC,  # the clip carries its camera move already
                transition_out=transition,
            )
        )
        crossfades = transition is not None and transition.type is TransitionType.CROSSFADE
        in_s = CROSSFADE_S / 2 if crossfades else 0.0
    return tuple(clips)


def _visual(clips_by_id: Mapping[str, ShotVisual], shot: ShotTiming) -> ShotVisual:
    visual = clips_by_id.get(shot.id)
    if visual is None:
        raise StageInputError(f"shot {shot.id!r} has no clip from the visuals stage")
    return visual


def _require_body(shot: ShotTiming, visual: ShotVisual, in_s: float) -> None:
    """Refuse a clip whose source can't cover the shot's time on screen from `in_s`, with
    gate 8's tolerance, so a clip visuals passed is always usable."""
    if in_s + shot.duration_s > visual.spec.duration_s + LENGTH_TOLERANCE_S:
        raise StageInputError(
            f"clip {shot.id!r} is {visual.spec.duration_s:g} s long, too short for its "
            f"{shot.duration_s:g} s on screen from {in_s:g} s into it"
        )


def _transition_out(
    shots: tuple[ShotTiming, ...],
    sources: list[ShotVisual],
    n: int,
    in_s: float,
    scene_of: Mapping[str, str],
) -> Transition | None:
    """How shot `n` gives way: a dip to black at the end, a crossfade into a new scene when
    both clips have the source for it, otherwise a straight cut."""
    shot = shots[n]
    if n == len(shots) - 1:
        if shot.duration_s > END_FADE_S:
            return Transition(type=TransitionType.DIP_TO_BLACK, duration_s=END_FADE_S)
        return None
    following, half = shots[n + 1], CROSSFADE_S / 2
    if _scene(scene_of, shot) == _scene(scene_of, following):
        return None
    fits = (
        shot.duration_s > CROSSFADE_S
        and following.duration_s > CROSSFADE_S
        and in_s + shot.duration_s + half <= sources[n].spec.duration_s + TIME_TOLERANCE_S
        and half + following.duration_s <= sources[n + 1].spec.duration_s + TIME_TOLERANCE_S
    )
    return Transition(type=TransitionType.CROSSFADE, duration_s=CROSSFADE_S) if fits else None


def _scene(scene_of: Mapping[str, str], shot: ShotTiming) -> str:
    scene = scene_of.get(shot.id)
    if scene is None:
        raise StageInputError(f"shot {shot.id!r} isn't in the storyboard")
    return scene


def narration_clips(narration: Narration) -> tuple[NarrationClip, ...]:
    """Each narration track where it plays, with its alignment file."""
    clips = []
    for track in narration.tracks:
        if track.alignment_file is None:
            raise StageInputError(
                f"narration track {track.id!r} names no alignment file, which the edit plan needs"
            )
        clips.append(
            NarrationClip(
                asset=track.audio,
                at_s=track.at_s,
                duration_s=track.duration_s,
                alignment=track.alignment_file,
            )
        )
    return tuple(clips)


def music_clips(music: Music, film_end: float) -> tuple[MusicClip, ...]:
    """Each bed that starts within the film, trimmed to its end and ducked under the voice."""
    return tuple(
        MusicClip(
            asset=bed.audio,
            at_s=bed.at_s,
            duration_s=min(bed.duration_s, film_end - bed.at_s),
            duck_db=MUSIC_DUCK_DB,
        )
        for bed in music.beds
        if bed.at_s < film_end - TIME_TOLERANCE_S
    )


def chapters(script: Script, narration: Narration) -> tuple[ChapterMarker, ...]:
    """ "Intro" at 0 s, then each script chapter where its narration track starts."""
    starts = {track.id: track.at_s for track in narration.tracks}
    markers = [ChapterMarker(at_s=0.0, title=INTRO_TITLE)]
    for chapter in script.chapters:
        at_s = starts.get(chapter.id)
        if at_s is None:
            raise StageInputError(f"chapter {chapter.id!r} has no narration track")
        if at_s > 0:
            markers.append(ChapterMarker(at_s=at_s, title=chapter.title))
    return tuple(markers)


def _required_file(narration: Narration) -> FileRef:
    if narration.alignment_file is None:
        raise StageInputError(
            "the narration names no alignment file for the whole narration, which captions need"
        )
    return narration.alignment_file
