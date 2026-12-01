"""Stage 7, narration v0: speak each part of the script, time every word, fit the shots to it.

The hook and each chapter are one track: synthesized in the brand's primary voice, then
force-aligned, with each word given its script line. The tracks play back to back, and the
storyboard's shots are retimed to them (`retime`). The gate is deterministic: no track clips
(its peak keeps `min_headroom_db` below full scale) and the narration runs within
`duration_tolerance` of the storyboard. A retry re-synthesizes what failed: every track at a
speed scaled toward the storyboard's length, and a clipped track as another take (a new seed).
Each track's alignment, and the whole narration's, are also written as Alignment JSON files the
artifact names, for the edit plan and captions (ADR 0023).
"""

import asyncio
import re
from bisect import bisect_right
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from brstudio.contracts.alignment import Alignment, Word
from brstudio.contracts.base import FileRef
from brstudio.contracts.brand import MAX_SPEED, MIN_SPEED, Voice
from brstudio.contracts.gate import GateResult
from brstudio.contracts.narration import Narration, NarrationTrack
from brstudio.contracts.script import Line, Script
from brstudio.contracts.storyboard import Storyboard
from brstudio.errors import StageOutputError
from brstudio.hashing import sha256_hex
from brstudio.media.audio import peak_dbfs
from brstudio.providers.base import AlignRequest, SpeechRequest, WordTiming
from brstudio.stages.base import (
    DerivedFile,
    Made,
    NamedMedia,
    StageContext,
    StageSpec,
    Upstream,
    schema_gate,
)
from brstudio.stages.retime import retime

NAME = "narration"
# Registry keys from models.yaml (red line 8).
SPEECH_MODEL_KEY = "elevenlabs_tts"
ALIGN_MODEL_KEY = "elevenlabs_align"
MIN_HEADROOM_DB = "min_headroom_db"
DURATION_TOLERANCE = "duration_tolerance"
HOOK_ID = "hook"


@dataclass(frozen=True, slots=True)
class Part:
    """One track's worth of the script: the hook, or one chapter."""

    id: str
    lines: tuple[Line, ...]

    @property
    def text(self) -> str:
        """What the narrator reads: the lines, one after another."""
        return " ".join(line.text for line in self.lines)


@dataclass(frozen=True, slots=True)
class Take:
    """How a track is synthesized: its speaking rate, and a seed for another take (or None)."""

    speed: float
    seed: int | None = None


@dataclass(frozen=True, slots=True)
class NarrationInputs:
    """The script to speak, the storyboard to fit, the voice, and the gate's limits."""

    script: Script
    storyboard: Storyboard
    voice: Voice
    headroom_db: float
    tolerance: float

    @property
    def parts(self) -> tuple[Part, ...]:
        """The hook, then each chapter, in reading order."""
        script = self.script
        return (Part(HOOK_ID, script.hook), *(Part(c.id, c.lines) for c in script.chapters))


def _gate_settings(ctx: StageContext) -> tuple[float, float]:
    """The headroom and length tolerance, the same for the inputs and the gate."""
    return ctx.gate.threshold(MIN_HEADROOM_DB), ctx.gate.threshold(DURATION_TOLERANCE)


def inputs(ctx: StageContext, upstream: Upstream) -> NarrationInputs:
    """The script and storyboard from earlier stages, the primary voice and the limits."""
    headroom_db, tolerance = _gate_settings(ctx)
    return NarrationInputs(
        script=upstream.require(Script),
        storyboard=upstream.require(Storyboard),
        voice=ctx.brand.narrator.primary,
        headroom_db=headroom_db,
        tolerance=tolerance,
    )


# --- the checks ------------------------------------------------------------------------


def clipped_tracks(narration: Narration, headroom_db: float) -> tuple[NarrationTrack, ...]:
    """The tracks whose peak comes closer to full scale than `headroom_db`."""
    return tuple(t for t in narration.tracks if t.peak_dbfs > -headroom_db)


def duration_off(narration: Narration, board: Storyboard, tolerance: float) -> bool:
    """True when the narration's length is further than `tolerance` from the storyboard's."""
    return abs(narration.duration_s - board.duration_s) > tolerance * board.duration_s


def find_problems(
    narration: Narration, board: Storyboard, headroom_db: float, tolerance: float
) -> tuple[str, ...]:
    """Everything wrong with `narration` as the voice of `board`, as feedback."""
    problems = [
        f"Track {track.id} peaks at {track.peak_dbfs:.1f} dBFS, above the {-headroom_db:g} dBFS "
        "limit, so it clips: re-synthesize it as another take."
        for track in clipped_tracks(narration, headroom_db)
    ]
    if duration_off(narration, board, tolerance):
        target = board.duration_s
        low, high = target * (1 - tolerance), target * (1 + tolerance)
        problems.append(
            f"The narration runs {narration.duration_s:.1f} s, but the storyboard plans "
            f"{target:.1f} s: keep it within {tolerance:.0%} ({low:.2f}-{high:.2f} s) by "
            "changing the speaking rate."
        )
    if [s.id for s in narration.shots] != [s.id for s in board.shots]:
        problems.append("The fitted shots aren't the storyboard's shots in its order.")
    return tuple(problems)


def _scores(narration: Narration, board: Storyboard) -> dict[str, float]:
    scores = {
        "headroom_db": round(-max(t.peak_dbfs for t in narration.tracks), 2),
        "duration_ratio": round(narration.duration_s / board.duration_s, 4),
    }
    losses = [t.alignment_loss for t in narration.tracks if t.alignment_loss is not None]
    if losses:  # recorded, not yet gated: no threshold until we've seen real losses
        scores["alignment_loss"] = max(losses)
    return scores


# --- the stage -----------------------------------------------------------------------


async def gate(ctx: StageContext, artifact: Narration) -> GateResult:
    """Gate v0: schema, no clipping, and the length within tolerance of the storyboard."""
    schema = schema_gate(artifact)
    if not schema.passed:
        return schema
    board = ctx.upstream.require(Storyboard)
    headroom_db, tolerance = _gate_settings(ctx)
    problems = find_problems(artifact, board, headroom_db, tolerance)
    return GateResult(
        schema_version="1.0",
        passed=not problems,
        scores={**schema.scores, **_scores(artifact, board)},
        feedback=problems,
        escalate=False,
    )


async def run(ctx: StageContext, inputs: NarrationInputs) -> Made[Narration]:
    """Speak and align every part, lay the tracks end to end, and fit the shots to them."""
    takes = plan_takes(ctx, inputs)
    tracks: list[NarrationTrack] = []
    media: list[NamedMedia] = []
    files: list[DerivedFile] = []
    at_s = 0.0
    for part in inputs.parts:  # one at a time: the voice's concurrency is the plan's to set
        track, named, derived = await _speak(ctx, inputs.voice, part, takes[part.id], at_s)
        tracks.append(track)
        media.append(named)
        files.append(derived)
        at_s = track.end_s
    starts = {
        line_id: track.at_s + start
        for track in tracks
        for line_id, (start, _) in track.alignment.line_spans.items()
    }
    narration = Narration(
        schema_version="1.1",
        voice_id=inputs.voice.voice_id,
        tracks=tuple(tracks),
        shots=retime(inputs.storyboard, starts, at_s),
        alignment_file=None,
    )
    full = alignment_file("full", narration.combined_alignment())
    narration = narration.model_copy(update={"alignment_file": full.ref})
    files.append(full)
    ctx.log.info(
        "narration.spoken",
        tracks=len(tracks),
        duration_s=round(narration.duration_s, 2),
        storyboard_s=round(inputs.storyboard.duration_s, 2),
        takes={part_id: (take.speed, take.seed) for part_id, take in takes.items()},
    )
    return Made(narration, tuple(media), tuple(files))


def plan_takes(ctx: StageContext, inputs: NarrationInputs) -> dict[str, Take]:
    """Each part's take: the voice's own on the first attempt, corrected on a retry.

    A retry reads the previous attempt's narration: when its length was off, every track is
    re-synthesized at a speed scaled by how far off it was (a long narration speaks faster); a
    clipped track gets this attempt's number as a seed, for another take. Unchanged takes
    repeat their request, so the cache answers them.
    """
    first = Take(inputs.voice.settings.speed)
    previous = ctx.previous_as(Narration) if ctx.attempt > 1 else None
    if previous is None:
        return {part.id: first for part in inputs.parts}
    ctx.log.info("narration.retry", feedback=list(ctx.feedback))
    before = {track.id: track for track in previous.tracks}
    clipped = {track.id for track in clipped_tracks(previous, inputs.headroom_db)}
    ratio = 1.0
    if duration_off(previous, inputs.storyboard, inputs.tolerance):
        ratio = previous.duration_s / inputs.storyboard.duration_s
    takes = {}
    for part in inputs.parts:
        track = before.get(part.id)
        take = first if track is None else Take(track.speed, track.seed)
        speed = min(MAX_SPEED, max(MIN_SPEED, round(take.speed * ratio, 3)))
        takes[part.id] = Take(speed, ctx.attempt if part.id in clipped else take.seed)
    return takes


async def _speak(
    ctx: StageContext, voice: Voice, part: Part, take: Take, at_s: float
) -> tuple[NarrationTrack, NamedMedia, DerivedFile]:
    """One part, synthesized and aligned, as a track starting at `at_s`, with its audio file
    and its alignment file."""
    settings: Mapping[str, float] = {**voice.settings.model_dump(), "speed": take.speed}
    speech = SpeechRequest(
        model_key=SPEECH_MODEL_KEY,
        text=part.text,
        voice_id=voice.voice_id,
        settings=settings,
        production_id=ctx.production.id,
        seed=take.seed,
    )
    media = await ctx.providers.speech.synthesize(speech)
    if media.duration_s is None:
        raise StageOutputError(f"the speech for {part.id} came back without a length")
    aligned = await ctx.providers.aligner.align(
        AlignRequest(ALIGN_MODEL_KEY, media.path, part.text, ctx.production.id)
    )
    name = f"audio/narration-{part.id}-{media.sha256[:8]}.wav"
    alignment = Alignment(
        schema_version="1.0",
        duration_s=media.duration_s,
        words=assign_lines(part.lines, aligned.words),
    )
    derived = alignment_file(part.id, alignment)
    track = NarrationTrack(
        id=part.id,
        audio=FileRef(path=name, sha256=media.sha256),
        at_s=at_s,
        peak_dbfs=await asyncio.to_thread(peak_dbfs, media.path),
        speed=take.speed,
        seed=take.seed,
        alignment_loss=aligned.loss,
        alignment=alignment,
        alignment_file=derived.ref,
    )
    return track, NamedMedia(name, media, SPEECH_MODEL_KEY, prompt=part.text), derived


def alignment_file(stem: str, alignment: Alignment) -> DerivedFile:
    """`alignment` as an Alignment JSON file, `audio/align-<stem>-<sha8>.json`."""
    data = (alignment.model_dump_json(indent=2) + "\n").encode("utf-8")
    return DerivedFile(f"audio/align-{stem}-{sha256_hex(data)[:8]}.json", data)


def assign_lines(lines: Sequence[Line], words: Sequence[WordTiming]) -> tuple[Word, ...]:
    """Each aligned word with the id of the script line it's in.

    The words are found in the lines' text in order (ignoring case), so how the aligner splits
    words doesn't matter. A word that isn't anywhere after the one before raises
    StageOutputError: the alignment doesn't belong to these lines.
    """
    starts: list[int] = []
    text = ""
    for line in lines:
        text += " " if text else ""
        starts.append(len(text))
        text += line.text
    cursor = 0
    assigned = []
    for word in words:
        found = re.compile(re.escape(word.text), re.IGNORECASE).search(text, cursor)
        if found is None:
            raise StageOutputError(
                f"the aligner returned {word.text!r}, which isn't in the text after the word before"
            )
        line = lines[bisect_right(starts, found.start()) - 1]
        assigned.append(
            Word(text=word.text, start_s=word.start_s, end_s=word.end_s, line_id=line.id)
        )
        cursor = found.end()
    return tuple(assigned)


STAGE = StageSpec(name=NAME, output=Narration, inputs=inputs, run=run, gate=gate)
