"""Stage 9, music v0: one instrumental bed under the whole narration, measured and licensed.

The bed is asked for the narration's length plus a short tail for the fade, within the music
model's length limits. `run` measures its loudness with FFmpeg into the artifact, so the gate
is a pure check: the bed starts at 0 s and lasts at least as long as the narration, its
integrated loudness is within `min_lufs`..`max_lufs`, and it carries licence terms that allow
commercial use, which the runner records as its `licences` row when the artifact is saved. A
fake's media has no licence, so offline a missing licence passes (ADR 0022). A retry regenerates
the bed: longer when it came back short, asked to sit softer or louder when its loudness was off.
Licence problems escalate, since regenerating from the same provider brings the same terms.
"""

import math
from dataclasses import dataclass
from enum import StrEnum

from brstudio.contracts.base import TIME_TOLERANCE_S, FileRef
from brstudio.contracts.gate import GateResult
from brstudio.contracts.music import LicenceTerms, Music, MusicBed
from brstudio.contracts.narration import Narration
from brstudio.errors import GatesConfigError, StageInputError, StageOutputError
from brstudio.media.loudness import measure_loudness
from brstudio.providers import licences
from brstudio.providers.base import SoundRequest
from brstudio.stages.base import Made, NamedMedia, StageContext, StageSpec, Upstream, schema_gate
from brstudio.stages.prompts import load_prompt

NAME = "music"
MUSIC_MODEL_KEY = "elevenlabs_music"  # a registry key from models.yaml (red line 8)
PROMPT = "music/bed.v1"
BED_ID = "bed"
# Music asked for beyond the narration's end, so the edit can fade the bed out after the last word.
TAIL_S = 2.0
MIN_LUFS = "min_lufs"
MAX_LUFS = "max_lufs"


class Level(StrEnum):
    """How loud the prompt asks the bed to sit: as planned, or corrected after a failed gate."""

    STEADY = "steady"
    SOFTER = "softer"
    LOUDER = "louder"


@dataclass(frozen=True, slots=True)
class LoudnessRange:
    """The integrated loudness a bed may have, in LUFS."""

    min_lufs: float
    max_lufs: float


@dataclass(frozen=True, slots=True)
class MusicInputs:
    """The narration's length to cover, the title for the prompt and the model's length limits."""

    narration_s: float
    title: str
    min_s: float
    max_s: float


@dataclass(frozen=True, slots=True)
class Take:
    """One bed to ask for: its length and the level its prompt asks for."""

    requested_s: float
    level: Level


def loudness_range(ctx: StageContext) -> LoudnessRange:
    """The gate's loudness thresholds; GatesConfigError if they make an empty range."""
    low, high = ctx.gate.threshold(MIN_LUFS), ctx.gate.threshold(MAX_LUFS)
    if low > high:
        raise GatesConfigError(
            f"gates.yaml music: {MIN_LUFS} ({low:g}) is above {MAX_LUFS} ({high:g}), so no bed "
            "could pass"
        )
    return LoudnessRange(low, high)


def inputs(ctx: StageContext, upstream: Upstream) -> MusicInputs:
    """The narration's length and the music model's limits; StageInputError if one bed can't
    cover the narration (chapter beds arrive with long-form, M8).

    The gate's loudness range is checked here too, so a range no bed could pass is refused
    before a bed is paid for.
    """
    loudness_range(ctx)
    narration = upstream.require(Narration)
    limits = ctx.registry.get(MUSIC_MODEL_KEY).limits
    min_s = limits.min_clip_s or TAIL_S
    max_s = limits.max_clip_s or math.inf
    if narration.duration_s > max_s:
        raise StageInputError(
            f"the narration runs {narration.duration_s:.1f} s, longer than the longest bed "
            f"{MUSIC_MODEL_KEY} makes ({max_s:g} s); chapter beds arrive with long-form (M8)"
        )
    return MusicInputs(narration.duration_s, ctx.production.title, min_s, max_s)


# --- the checks ------------------------------------------------------------------------


def find_problems(
    music: Music, narration_s: float, loudness: LoudnessRange, *, offline: bool
) -> tuple[tuple[str, ...], bool]:
    """Everything wrong with `music` as the bed of a `narration_s` narration, as feedback, and
    whether a problem needs a human (a licence that regenerating won't change)."""
    problems = [*_timing_problems(music, narration_s)]
    escalate = False
    for bed in music.beds:
        problems.extend(_loudness_problems(bed, loudness))
        if licence_problem := _licence_problem(bed, offline=offline):
            problems.append(licence_problem)
            escalate = True
    return tuple(problems), escalate


def _timing_problems(music: Music, narration_s: float) -> list[str]:
    problems = []
    first, last = music.beds[0], music.beds[-1]
    if first.at_s > TIME_TOLERANCE_S:
        problems.append(f"The music starts at {first.at_s:g} s: the first bed must start at 0 s.")
    if last.end_s < narration_s - TIME_TOLERANCE_S:
        problems.append(
            f"The music ends at {last.end_s:.2f} s, but the narration runs {narration_s:.2f} s: "
            f"regenerate the bed at least {narration_s - last.end_s:.2f} s longer."
        )
    return problems


def _loudness_problems(bed: MusicBed, loudness: LoudnessRange) -> list[str]:
    lufs = bed.loudness.integrated_lufs
    if lufs < loudness.min_lufs:
        return [
            f"Bed {bed.id} measures {lufs:.1f} LUFS, quieter than the {loudness.min_lufs:g} LUFS "
            "floor: regenerate it fuller and clearly audible throughout."
        ]
    if lufs > loudness.max_lufs:
        return [
            f"Bed {bed.id} measures {lufs:.1f} LUFS, louder than the {loudness.max_lufs:g} LUFS "
            "ceiling: regenerate it softer, with gentler dynamics."
        ]
    return []


def _licence_problem(bed: MusicBed, *, offline: bool) -> str | None:
    if bed.licence is None:
        if offline:
            return None  # a fake's media: it has no licence and can never be published
        return (
            f"Bed {bed.id} has no licence terms, so no licence row can be recorded for it: "
            "it can't be used."
        )
    if not bed.licence.commercial_ok:
        terms = bed.licence
        return (
            f"Bed {bed.id} was made under {terms.provider} terms {terms.terms_version} "
            f"({terms.terms_url}), which don't allow commercial use."
        )
    return None


def _scores(music: Music, narration_s: float) -> dict[str, float]:
    licensed = sum(1 for bed in music.beds if bed.licence and bed.licence.commercial_ok)
    return {
        "coverage_ratio": round(music.beds[-1].end_s / narration_s, 4),
        "integrated_lufs": max(bed.loudness.integrated_lufs for bed in music.beds),
        "true_peak_dbtp": max(bed.loudness.true_peak_dbtp for bed in music.beds),
        "licensed": round(licensed / len(music.beds), 4),
    }


# --- the stage -----------------------------------------------------------------------


async def gate(ctx: StageContext, artifact: Music) -> GateResult:
    """Gate v0: schema, the bed covering the narration, its loudness in range, and its licence."""
    schema = schema_gate(artifact)
    if not schema.passed:
        return schema
    narration_s = ctx.upstream.require(Narration).duration_s
    problems, escalate = find_problems(
        artifact, narration_s, loudness_range(ctx), offline=ctx.offline
    )
    return GateResult(
        schema_version="1.0",
        passed=not problems,
        scores={**schema.scores, **_scores(artifact, narration_s)},
        feedback=problems,
        escalate=escalate,
    )


async def run(ctx: StageContext, inputs: MusicInputs) -> Made[Music]:
    """Compose one bed for the whole narration, and measure its loudness."""
    take = plan_take(ctx, inputs)
    prompt = bed_prompt(inputs.title, take.level)
    media = await ctx.providers.music.compose(
        SoundRequest(MUSIC_MODEL_KEY, prompt, take.requested_s, ctx.production.id)
    )
    if media.duration_s is None:
        raise StageOutputError("the music came back without a length")
    name = f"audio/music-{BED_ID}-{media.sha256[:8]}.wav"
    bed = MusicBed(
        id=BED_ID,
        audio=FileRef(path=name, sha256=media.sha256),
        at_s=0.0,
        duration_s=media.duration_s,
        requested_s=take.requested_s,
        prompt=prompt,
        loudness=await measure_loudness(media.path),
        licence=_terms(media.licence),
    )
    ctx.log.info(
        "music.composed",
        requested_s=take.requested_s,
        duration_s=round(media.duration_s, 2),
        narration_s=round(inputs.narration_s, 2),
        integrated_lufs=bed.loudness.integrated_lufs,
        level=take.level.value,
    )
    music = Music(schema_version="1.0", beds=(bed,))
    return Made(music, (NamedMedia(name, media, MUSIC_MODEL_KEY, prompt=prompt),))


def plan_take(ctx: StageContext, inputs: MusicInputs) -> Take:
    """The bed to ask for: the narration plus a tail at a steady level, corrected on a retry.

    A retry reads the previous attempt's bed: a short one is asked for again longer by what it
    lacked plus the tail, and one whose loudness was out of range is asked to sit softer or
    louder. An unchanged take repeats its request, so the cache answers it.
    """
    first = Take(_within(inputs, inputs.narration_s + TAIL_S), Level.STEADY)
    previous = ctx.previous_as(Music) if ctx.attempt > 1 else None
    if previous is None:
        return first
    ctx.log.info("music.retry", feedback=list(ctx.feedback))
    bed = previous.beds[0]
    requested = bed.requested_s
    if bed.end_s < inputs.narration_s - TIME_TOLERANCE_S:
        requested = _within(inputs, requested + (inputs.narration_s - bed.end_s) + TAIL_S)
    return Take(requested, _next_level(ctx, bed, inputs.title))


def _next_level(ctx: StageContext, bed: MusicBed, title: str) -> Level:
    """The level the retry asks for: corrected if the bed's loudness was off, else as before."""
    loudness = loudness_range(ctx)
    if bed.loudness.integrated_lufs > loudness.max_lufs:
        return Level.SOFTER
    if bed.loudness.integrated_lufs < loudness.min_lufs:
        return Level.LOUDER
    return next((lvl for lvl in Level if bed_prompt(title, lvl) == bed.prompt), Level.STEADY)


def _within(inputs: MusicInputs, seconds: float) -> float:
    """`seconds` rounded up to a tenth, inside the music model's length limits."""
    return min(inputs.max_s, max(inputs.min_s, math.ceil(round(seconds * 10, 6)) / 10))


def bed_prompt(title: str, level: Level) -> str:
    """What the music model is asked for: the documentary underscore at `level`."""
    return load_prompt(PROMPT).render(title=title, level=level.value).strip()


def _terms(licence: licences.LicenceTerms | None) -> LicenceTerms | None:
    """The provider's terms as the artifact records them; None for a fake's media."""
    if licence is None:
        return None
    return LicenceTerms(
        provider=licence.provider.value,
        terms_url=licence.terms_url,
        terms_version=licence.terms_version,
        commercial_ok=licence.commercial_ok,
    )


STAGE = StageSpec(name=NAME, output=Music, inputs=inputs, run=run, gate=gate)
