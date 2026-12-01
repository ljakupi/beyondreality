from dataclasses import replace
from pathlib import Path

import pytest

from brstudio.contracts.base import FileRef
from brstudio.contracts.music import LicenceTerms, Loudness, Music, MusicBed
from brstudio.contracts.narration import Narration
from brstudio.contracts.samples import load_sample
from brstudio.errors import GatesConfigError, StageInputError
from brstudio.hashing import sha256_file
from brstudio.providers.fakes import FakeProviders
from brstudio.stages import music
from brstudio.stages.base import Made, StageContext, Upstream
from tests.stages.conftest import MakeContext

NARRATION = load_sample(Narration)  # 3.0 s: a hook and one chapter
TITLE = "What if Earth had rings"
TERMS = LicenceTerms(
    provider="elevenlabs",
    terms_url="https://elevenlabs.io/music-terms",
    terms_version="2026-10-09",
    commercial_ok=True,
)
GOOD_BED = MusicBed(
    id="bed",
    audio=FileRef(path="audio/music-bed-c1c1c1c1.wav", sha256="c1" * 32),
    at_s=0.0,
    duration_s=5.0,
    requested_s=5.0,
    prompt=music.bed_prompt(TITLE, music.Level.STEADY),
    loudness=Loudness(integrated_lufs=-18.0, true_peak_dbtp=-3.0),
    licence=TERMS,
)
PROMPTS = Path(__file__).resolve().parents[1] / "fixtures" / "prompts" / "music"


def _context(make_context: MakeContext, *, offline: bool = False, **kwargs: object) -> StageContext:
    ctx = make_context("music", upstream=Upstream().adding(NARRATION), **kwargs)
    return replace(ctx, offline=offline)


async def _run(ctx: StageContext) -> Made[Music]:
    return await music.run(ctx, music.inputs(ctx, ctx.upstream))


def _music(**bed: object) -> Music:
    """A one-bed artifact: the good bed with `bed`'s fields changed."""
    return Music(schema_version="1.0", beds=(GOOD_BED.model_copy(update=bed),))


def _loud(lufs: float) -> Loudness:
    return Loudness(integrated_lufs=lufs, true_peak_dbtp=-1.0)


# --- gate ---------------------------------------------------------------------------------


async def test_music_gate_passes_a_licensed_bed_covering_the_narration(
    make_context: MakeContext,
) -> None:
    result = await music.gate(_context(make_context), _music())

    assert result.passed, result.feedback
    assert result.scores["coverage_ratio"] == pytest.approx(5.0 / 3.0, abs=1e-3)
    assert result.scores["licensed"] == 1.0


async def test_music_gate_fails_a_bed_shorter_than_the_narration(
    make_context: MakeContext,
) -> None:
    result = await music.gate(_context(make_context), _music(duration_s=2.5))

    assert not result.passed
    assert not result.escalate
    (problem,) = result.feedback
    assert "ends at 2.50 s, but the narration runs 3.00 s" in problem
    assert "at least 0.50 s longer" in problem


async def test_music_gate_fails_a_bed_that_starts_after_the_film(
    make_context: MakeContext,
) -> None:
    result = await music.gate(_context(make_context), _music(at_s=1.0))

    assert not result.passed
    assert "first bed must start at 0 s" in result.feedback[0]


async def test_music_gate_fails_a_bed_without_a_licence(make_context: MakeContext) -> None:
    result = await music.gate(_context(make_context), _music(licence=None))

    assert not result.passed
    assert result.escalate  # regenerating from the same provider brings the same terms
    (problem,) = result.feedback
    assert "no licence terms, so no licence row can be recorded" in problem
    assert result.scores["licensed"] == 0.0


async def test_music_gate_fails_terms_that_forbid_commercial_use(
    make_context: MakeContext,
) -> None:
    terms = TERMS.model_copy(update={"commercial_ok": False})

    result = await music.gate(_context(make_context), _music(licence=terms))

    assert not result.passed
    assert result.escalate
    assert "don't allow commercial use" in result.feedback[0]


async def test_music_gate_passes_a_fakes_bed_without_a_licence_offline(
    make_context: MakeContext,
) -> None:
    result = await music.gate(_context(make_context, offline=True), _music(licence=None))

    assert result.passed, result.feedback
    assert result.scores["licensed"] == 0.0


async def test_music_gate_refuses_terms_that_forbid_commercial_use_offline_too(
    make_context: MakeContext,
) -> None:
    terms = TERMS.model_copy(update={"commercial_ok": False})

    result = await music.gate(_context(make_context, offline=True), _music(licence=terms))

    assert not result.passed


@pytest.mark.parametrize(
    ("lufs", "problem"),
    [
        pytest.param(-31.0, "quieter than the -30 LUFS floor", id="too-quiet"),
        pytest.param(-7.5, "louder than the -8 LUFS ceiling", id="too-loud"),
    ],
)
async def test_music_gate_fails_a_bed_whose_loudness_is_out_of_range(
    make_context: MakeContext, lufs: float, problem: str
) -> None:
    result = await music.gate(_context(make_context), _music(loudness=_loud(lufs)))

    assert not result.passed
    assert not result.escalate
    assert problem in result.feedback[0]


@pytest.mark.parametrize("lufs", [-30.0, -8.0])
async def test_music_gate_passes_loudness_on_the_range_edges(
    make_context: MakeContext, lufs: float
) -> None:
    result = await music.gate(_context(make_context), _music(loudness=_loud(lufs)))

    assert result.passed, result.feedback


async def test_music_gate_fails_an_artifact_that_breaks_its_schema(
    make_context: MakeContext,
) -> None:
    # model_copy skips validation, as a stage's bug could: two beds with one id.
    bad = _music().model_copy(update={"beds": (GOOD_BED, GOOD_BED)})

    result = await music.gate(_context(make_context), bad)

    assert not result.passed
    assert result.feedback[0].startswith("schema:")


async def test_music_gate_refuses_a_loudness_range_no_bed_could_pass(
    make_context: MakeContext,
) -> None:
    ctx = _context(make_context)
    swapped = ctx.gate.model_copy(update={"thresholds": {"min_lufs": -8.0, "max_lufs": -30.0}})

    with pytest.raises(GatesConfigError, match=r"min_lufs \(-8\) is above max_lufs \(-30\)"):
        await music.gate(replace(ctx, gate=swapped), _music())


def test_music_inputs_refuse_a_loudness_range_before_any_bed_is_made(
    make_context: MakeContext,
) -> None:
    ctx = _context(make_context)
    swapped = replace(
        ctx,
        gate=ctx.gate.model_copy(update={"thresholds": {"min_lufs": -8.0, "max_lufs": -30.0}}),
    )

    with pytest.raises(GatesConfigError, match="no bed could pass"):
        music.inputs(swapped, swapped.upstream)


# --- run ----------------------------------------------------------------------------------


async def test_music_run_makes_one_bed_covering_the_narration_with_a_tail(
    make_context: MakeContext,
) -> None:
    made = await _run(_context(make_context, offline=True))

    artifact = Music.model_validate_json(made.artifact.model_dump_json())
    (bed,) = artifact.beds
    assert (bed.id, bed.at_s, bed.requested_s) == ("bed", 0.0, 5.0)  # 3.0 s + the 2 s tail
    assert bed.duration_s == pytest.approx(5.0)
    assert bed.licence is None  # a fake's media


async def test_music_run_hands_over_the_file_the_artifact_names(
    make_context: MakeContext,
) -> None:
    made = await _run(_context(make_context, offline=True))

    (bed,) = made.artifact.beds
    (named,) = made.media
    assert named.name == bed.audio.path == f"audio/music-bed-{bed.audio.sha256[:8]}.wav"
    assert sha256_file(named.media.path) == bed.audio.sha256
    assert (named.model_key, named.prompt) == ("elevenlabs_music", bed.prompt)


async def test_music_run_records_the_loudness_ffmpeg_measures(
    make_context: MakeContext,
) -> None:
    made = await _run(_context(make_context, offline=True))

    loudness = made.artifact.beds[0].loudness
    assert loudness.integrated_lufs == pytest.approx(-21.9, abs=0.5)  # the fake's 330 Hz tone


async def test_music_run_offline_passes_its_own_gate(make_context: MakeContext) -> None:
    ctx = _context(make_context, offline=True)

    result = await music.gate(ctx, (await _run(ctx)).artifact)

    assert result.passed, result.feedback


async def test_music_run_asks_for_an_instrumental_bed_titled_for_the_film(
    make_context: MakeContext, fakes: FakeProviders
) -> None:
    await _run(_context(make_context, offline=True))

    (request,) = fakes.music.requests
    assert (request.model_key, request.duration_s, request.production_id) == (
        "elevenlabs_music",
        5.0,
        7,
    )
    assert request.prompt == (PROMPTS / "bed.v1.rings.txt").read_text(encoding="utf-8").strip()


async def test_music_run_twice_makes_identical_requests(
    make_context: MakeContext, fakes: FakeProviders
) -> None:
    first = await _run(_context(make_context, offline=True))
    second = await _run(_context(make_context, offline=True))

    assert fakes.music.requests[0] == fakes.music.requests[1]
    assert first.artifact == second.artifact


async def test_music_retry_asks_for_a_short_bed_again_longer(
    make_context: MakeContext, fakes: FakeProviders
) -> None:
    short = _music(duration_s=2.5, requested_s=5.0)
    ctx = _context(make_context, offline=True, attempt=2, feedback=("short",), previous=short)

    await _run(ctx)

    (request,) = fakes.music.requests
    assert request.duration_s == 7.5  # 5.0 asked + 0.5 missing + the 2 s tail
    assert request.prompt == GOOD_BED.prompt


@pytest.mark.parametrize(
    ("lufs", "wording"),
    [
        pytest.param(-6.0, "Mix it softer than before", id="too-loud"),
        pytest.param(-40.0, "Make it fuller than before", id="too-quiet"),
    ],
)
async def test_music_retry_asks_a_bed_out_of_range_to_sit_softer_or_louder(
    make_context: MakeContext, fakes: FakeProviders, lufs: float, wording: str
) -> None:
    previous = _music(loudness=_loud(lufs))
    ctx = _context(make_context, offline=True, attempt=2, feedback=("level",), previous=previous)

    await _run(ctx)

    (request,) = fakes.music.requests
    assert wording in request.prompt
    assert request.duration_s == 5.0


async def test_music_retry_keeps_a_corrected_level_when_only_the_length_failed(
    make_context: MakeContext, fakes: FakeProviders
) -> None:
    previous = _music(duration_s=2.5, prompt=music.bed_prompt(TITLE, music.Level.SOFTER))
    ctx = _context(make_context, offline=True, attempt=3, feedback=("short",), previous=previous)

    await _run(ctx)

    (request,) = fakes.music.requests
    assert "Mix it softer than before" in request.prompt


# --- inputs -------------------------------------------------------------------------------


def test_music_inputs_refuse_a_narration_longer_than_one_bed(make_context: MakeContext) -> None:
    track = NARRATION.tracks[-1].model_copy(update={"at_s": 400.0})
    # model_copy skips validation: only the narration's end matters here.
    long = NARRATION.model_copy(update={"tracks": (*NARRATION.tracks[:-1], track)})
    ctx = make_context("music", upstream=Upstream().adding(long))

    with pytest.raises(StageInputError, match=r"longer than the longest bed .* \(300 s\)"):
        music.inputs(ctx, ctx.upstream)


async def test_music_run_keeps_a_request_within_the_models_shortest_bed(
    make_context: MakeContext, fakes: FakeProviders
) -> None:
    hook = NARRATION.tracks[0]
    brief = NARRATION.model_copy(update={"tracks": (hook,)})  # a 1 s narration
    ctx = replace(make_context("music", upstream=Upstream().adding(brief)), offline=True)

    await _run(ctx)

    assert fakes.music.requests[0].duration_s == 3.0  # 1 s + tail, raised to the 3 s floor
