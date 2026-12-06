from itertools import pairwise

import pytest

from brstudio.contracts.alignment import Alignment
from brstudio.contracts.brand import BrandBible
from brstudio.contracts.narration import Narration
from brstudio.contracts.samples import load_sample
from brstudio.contracts.script import Line, Script
from brstudio.contracts.storyboard import CameraMove, Scene, Shot, ShotTier, Storyboard
from brstudio.errors import StageOutputError
from brstudio.hashing import sha256_file
from brstudio.providers.base import WordTiming
from brstudio.providers.fakes import FakeProviders
from brstudio.stages import narration
from brstudio.stages.base import Made, StageContext, Upstream
from tests.stages.conftest import MakeContext

SCRIPT = load_sample(Script)
BOARD = load_sample(Storyboard)
SAMPLE = load_sample(Narration)  # 3.0 s: hook 0-1 s, ch1 1-3 s; shots sh1, sh2, sh3
# The fake voice reads 2.5 words a second: the sample script's 27 words take 10.8 s.
FAKE_NARRATION_S = 10.8


def _shot(shot_id: str, line_ids: tuple[str, ...], duration_s: float) -> Shot:
    return Shot(
        id=shot_id,
        line_ids=line_ids,
        duration_s=duration_s,
        prompt="Rings over a city.",
        negative_prompt=None,
        camera_move=CameraMove.STATIC,
        atmosphere="dusk",
        motion="Clouds drift slowly; the ring stays still.",
        tier=ShotTier.MOTION,
        subjects=(),
    )


def _board(total_s: float) -> Storyboard:
    """A storyboard of the sample narration's three shots, `total_s` long in all."""
    third = total_s / 3
    shots = tuple(
        _shot(shot_id, (line_id,), third)
        for shot_id, line_id in (("sh1", "h1"), ("sh2", "ch1-l1"), ("sh3", "ch1-l1"))
    )
    return Storyboard(
        schema_version="2.3",
        style="Kodak Portra 400 look, natural colour, fine grain",
        visual_notes=(),
        scenes=(Scene(id="sc1", description="The sky.", shots=shots),),
    )


def _context(make_context: MakeContext, board: Storyboard, **kwargs: object) -> StageContext:
    upstream = Upstream().adding(SCRIPT).adding(board)
    return make_context("narration", upstream=upstream, **kwargs)


async def _run(ctx: StageContext) -> Made[Narration]:
    return await narration.run(ctx, narration.inputs(ctx, ctx.upstream))


def _clipping(track: int, peak_dbfs: float) -> Narration:
    tracks = list(SAMPLE.tracks)
    tracks[track] = tracks[track].model_copy(update={"peak_dbfs": peak_dbfs})
    return SAMPLE.model_copy(update={"tracks": tuple(tracks)})


# --- gate ---------------------------------------------------------------------------------


async def test_narration_gate_passes_a_narration_as_long_as_its_storyboard(
    make_context: MakeContext,
) -> None:
    result = await narration.gate(_context(make_context, _board(3.0)), SAMPLE)

    assert result.passed, result.feedback
    assert result.scores["headroom_db"] == pytest.approx(5.8)
    assert result.scores["duration_ratio"] == pytest.approx(1.0)
    assert result.scores["alignment_loss"] == pytest.approx(0.12)


async def test_narration_gate_fails_a_track_that_clips(make_context: MakeContext) -> None:
    result = await narration.gate(_context(make_context, _board(3.0)), _clipping(1, -0.4))

    assert not result.passed
    assert result.feedback == (
        "Track ch1 peaks at -0.4 dBFS, above the -1 dBFS limit, so it clips: re-synthesize it "
        "as another take.",
    )
    assert result.scores["headroom_db"] == pytest.approx(0.4)


async def test_narration_gate_fails_a_narration_longer_than_the_storyboard_allows(
    make_context: MakeContext,
) -> None:
    result = await narration.gate(_context(make_context, _board(2.8)), SAMPLE)

    assert not result.passed
    assert result.feedback == (
        "The narration runs 3.0 s, but the storyboard plans 2.8 s: keep it within 5% "
        "(2.66-2.94 s) by changing the speaking rate.",
    )


async def test_narration_gate_fails_a_narration_shorter_than_the_storyboard_allows(
    make_context: MakeContext,
) -> None:
    result = await narration.gate(_context(make_context, _board(3.2)), SAMPLE)

    assert not result.passed
    assert "but the storyboard plans 3.2 s" in result.feedback[0]


async def test_narration_gate_allows_a_length_inside_the_tolerance(
    make_context: MakeContext,
) -> None:
    result = await narration.gate(_context(make_context, _board(3.1)), SAMPLE)

    assert result.passed, result.feedback


async def test_narration_gate_fails_shots_that_arent_the_storyboards(
    make_context: MakeContext,
) -> None:
    result = await narration.gate(_context(make_context, BOARD), SAMPLE)

    assert "The fitted shots aren't the storyboard's shots in its order." in result.feedback


# --- run ----------------------------------------------------------------------------------


async def test_narration_run_speaks_the_hook_and_each_chapter_as_a_track(
    make_context: MakeContext, brand: BrandBible
) -> None:
    made = await _run(_context(make_context, BOARD))

    artifact = Narration.model_validate_json(made.artifact.model_dump_json())
    assert [t.id for t in artifact.tracks] == ["hook", "ch1", "ch2"]
    assert artifact.duration_s == pytest.approx(FAKE_NARRATION_S)
    assert artifact.voice_id == brand.narrator.primary.voice_id


async def test_narration_run_hands_over_each_tracks_audio_under_the_name_it_refers_to(
    make_context: MakeContext,
) -> None:
    made = await _run(_context(make_context, BOARD))

    assert [m.name for m in made.media] == [t.audio.path for t in made.artifact.tracks]
    for named, track in zip(made.media, made.artifact.tracks, strict=True):
        assert named.name == f"audio/narration-{track.id}-{track.audio.sha256[:8]}.wav"
        assert sha256_file(named.media.path) == track.audio.sha256
        assert named.model_key == "elevenlabs_tts"


async def test_narration_run_writes_each_tracks_alignment_as_a_file_it_names(
    make_context: MakeContext,
) -> None:
    made = await _run(_context(make_context, BOARD))

    files = {derived.name: derived for derived in made.files}
    for track in made.artifact.tracks:
        ref = track.alignment_file
        assert ref is not None
        assert ref.path == f"audio/align-{track.id}-{ref.sha256[:8]}.json"
        derived = files[ref.path]
        assert derived.sha256 == ref.sha256
        assert Alignment.model_validate_json(derived.data) == track.alignment


async def test_narration_run_writes_the_whole_narrations_alignment_for_captions(
    make_context: MakeContext,
) -> None:
    made = await _run(_context(make_context, BOARD))

    ref = made.artifact.alignment_file
    assert ref is not None
    (derived,) = [d for d in made.files if d.name == ref.path]
    assert ref.path.startswith("audio/align-full-")
    assert derived.sha256 == ref.sha256
    assert Alignment.model_validate_json(derived.data) == made.artifact.combined_alignment()
    assert len(made.files) == len(made.artifact.tracks) + 1


async def test_narration_run_gives_every_word_its_script_line(make_context: MakeContext) -> None:
    made = await _run(_context(make_context, BOARD))

    combined = made.artifact.combined_alignment()
    assert list(combined.line_spans) == [line.id for line in SCRIPT.lines]
    assert " ".join(w.text for w in combined.words) == " ".join(line.text for line in SCRIPT.lines)


async def test_narration_run_measures_each_tracks_peak(make_context: MakeContext) -> None:
    made = await _run(_context(make_context, BOARD))

    # The fake voice is a sine at 1/8 of full scale: about -18 dBFS.
    assert all(t.peak_dbfs == pytest.approx(-18.06, abs=0.1) for t in made.artifact.tracks)


async def test_narration_run_fits_the_storyboards_shots_to_the_narration(
    make_context: MakeContext,
) -> None:
    made = await _run(_context(make_context, BOARD))

    shots = made.artifact.shots
    assert [s.id for s in shots] == [s.id for s in BOARD.shots]
    assert shots[0].at_s == 0
    for before, after in pairwise(shots):
        assert after.at_s == pytest.approx(before.end_s)
    assert shots[-1].end_s == pytest.approx(FAKE_NARRATION_S)
    # sh4 is the only shot showing ch2-l1, so it starts when chapter 2 does.
    assert shots[-1].at_s == pytest.approx(made.artifact.tracks[2].at_s, abs=0.001)


async def test_narration_run_speaks_in_the_brand_voice_with_its_settings(
    make_context: MakeContext, fakes: FakeProviders
) -> None:
    ctx = _context(make_context, BOARD)

    await _run(ctx)

    voice = ctx.brand.narrator.primary
    first = fakes.speech.requests[0]
    assert (first.voice_id, first.seed, first.production_id) == (voice.voice_id, None, 7)
    assert first.settings == voice.settings.model_dump()
    assert first.text == "Look up. Imagine a bright arc of ice."
    assert [r.text for r in fakes.aligner.requests] == [r.text for r in fakes.speech.requests]


async def test_narration_run_twice_makes_identical_requests(
    make_context: MakeContext, fakes: FakeProviders
) -> None:
    await _run(_context(make_context, BOARD))
    first = (list(fakes.speech.requests), list(fakes.aligner.requests))
    fakes.speech.requests.clear()
    fakes.aligner.requests.clear()

    await _run(_context(make_context, BOARD))

    assert (fakes.speech.requests, fakes.aligner.requests) == first


# --- retry --------------------------------------------------------------------------------


async def test_narration_retry_speaks_faster_when_the_narration_ran_long(
    make_context: MakeContext, fakes: FakeProviders
) -> None:
    previous = (await _run(_context(make_context, _board(9.0)))).artifact  # 10.8 s: 20% long
    fakes.speech.requests.clear()
    ctx = _context(make_context, _board(9.0), attempt=2, feedback=("too long",), previous=previous)

    made = await _run(ctx)

    assert {r.settings["speed"] for r in fakes.speech.requests} == {1.2}
    assert made.artifact.duration_s == pytest.approx(9.0, abs=0.01)
    assert {t.speed for t in made.artifact.tracks} == {1.2}


async def test_narration_retry_corrects_the_length_into_the_tolerance(
    make_context: MakeContext,
) -> None:
    ctx = _context(make_context, BOARD)  # the fake narration is 10.8 s, the storyboard 13 s
    first = (await _run(ctx)).artifact
    assert not (await narration.gate(ctx, first)).passed

    retry = _context(make_context, BOARD, attempt=2, feedback=("too short",), previous=first)
    second = (await _run(retry)).artifact

    assert (await narration.gate(retry, second)).passed
    assert {t.speed for t in second.tracks} == {0.831}


async def test_narration_retry_takes_a_clipped_track_again_with_a_new_seed(
    make_context: MakeContext, fakes: FakeProviders
) -> None:
    board = _four_shots(FAKE_NARRATION_S)  # as long as the narration: only clipping to fix
    first = (await _run(_context(make_context, board))).artifact
    tracks = list(first.tracks)
    tracks[1] = tracks[1].model_copy(update={"peak_dbfs": -0.1})
    clipped = first.model_copy(update={"tracks": tuple(tracks)})
    fakes.speech.requests.clear()
    ctx = _context(make_context, board, attempt=2, feedback=("clips",), previous=clipped)

    made = await _run(ctx)

    assert [r.seed for r in fakes.speech.requests] == [None, 2, None]
    assert [t.seed for t in made.artifact.tracks] == [None, 2, None]
    assert {r.settings["speed"] for r in fakes.speech.requests} == {1.0}


def _four_shots(total_s: float) -> Storyboard:
    """The sample storyboard's shots, scaled to `total_s`."""
    scale = total_s / BOARD.duration_s
    scenes = tuple(
        scene.model_copy(
            update={
                "shots": tuple(
                    s.model_copy(update={"duration_s": s.duration_s * scale}) for s in scene.shots
                )
            }
        )
        for scene in BOARD.scenes
    )
    return BOARD.model_copy(update={"scenes": scenes})


# --- assign_lines -------------------------------------------------------------------------

LINES = (
    Line(id="h1", text="Look up.", claim_ids=(), estimated_s=1.0),
    Line(id="h2", text="Rings, everywhere!", claim_ids=(), estimated_s=1.0),
)


def _words(*texts: str) -> tuple[WordTiming, ...]:
    return tuple(WordTiming(text, i * 0.5, i * 0.5 + 0.4) for i, text in enumerate(texts))


def test_assign_lines_gives_each_word_the_line_its_text_is_in() -> None:
    words = narration.assign_lines(LINES, _words("Look", "up.", "Rings,", "everywhere!"))

    assert [(w.text, w.line_id) for w in words] == [
        ("Look", "h1"),
        ("up.", "h1"),
        ("Rings,", "h2"),
        ("everywhere!", "h2"),
    ]


def test_assign_lines_ignores_how_the_aligner_splits_and_cases_words() -> None:
    words = narration.assign_lines(LINES, _words("look", "up", "RINGS", "everywhere"))

    assert [w.line_id for w in words] == ["h1", "h1", "h2", "h2"]


def test_assign_lines_refuses_a_word_that_isnt_in_the_text() -> None:
    with pytest.raises(StageOutputError, match="'moons'"):
        narration.assign_lines(LINES, _words("Look", "moons"))
