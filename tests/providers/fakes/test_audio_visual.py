import json
import shutil
import subprocess
from decimal import Decimal
from pathlib import Path

import pytest

from brstudio.contracts.alignment import Alignment, Word
from brstudio.providers.base import (
    AlignRequest,
    GeneratedMedia,
    ImageRequest,
    SoundRequest,
    SpeechRequest,
    VideoRequest,
)
from brstudio.providers.cache import ResponseCache
from brstudio.providers.fakes import FakeProviders, fake_providers

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg is not installed"),
]

NARRATION = "What if Earth had rings like Saturn, glowing across the night sky"


def _probe(path: Path) -> tuple[dict[str, object], float]:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)],
        check=True,
        capture_output=True,
    )
    data = json.loads(out.stdout)
    return data["streams"][0], float(data["format"].get("duration", 0.0))  # a PNG has none


@pytest.fixture
def fakes(tmp_path: Path) -> FakeProviders:
    return fake_providers(ResponseCache(tmp_path / "_cache"))


def _is_fake(media: GeneratedMedia) -> None:
    assert media.licence is None
    assert media.receipt.cost_usd == Decimal(0)
    assert media.path.is_file()


async def test_fake_video_passes_ffprobe_as_1080p30_of_the_requested_length(
    fakes: FakeProviders,
) -> None:
    media = await fakes.video.generate(VideoRequest("motion_video", "rings at dusk", 5.0))

    stream, duration = _probe(media.path)
    assert (stream["width"], stream["height"], stream["r_frame_rate"]) == (1920, 1080, "30/1")
    assert duration == pytest.approx(5.0, abs=1 / 30)
    assert (media.width, media.height, media.duration_s) == (1920, 1080, 5.0)
    _is_fake(media)


async def test_fake_video_records_its_keyframe(fakes: FakeProviders, tmp_path: Path) -> None:
    keyframe = tmp_path / "k.png"
    await fakes.video.generate(VideoRequest("motion_video", "rings", 2.0, keyframe=keyframe))

    assert fakes.video.requests[0].keyframe == keyframe


async def test_fake_image_is_a_png_of_the_requested_size(fakes: FakeProviders) -> None:
    media = await fakes.image.generate(ImageRequest("keyframe", "rings", 1280, 720))

    stream, _ = _probe(media.path)
    assert (stream["codec_name"], stream["width"], stream["height"]) == ("png", 1280, 720)
    assert (media.width, media.height) == (1280, 720)
    _is_fake(media)


async def test_fake_speech_is_48khz_and_lasts_about_as_long_as_the_text(
    fakes: FakeProviders,
) -> None:
    media = await fakes.speech.synthesize(SpeechRequest("narrator", NARRATION, voice_id="v1"))

    stream, duration = _probe(media.path)
    assert stream["sample_rate"] == "48000"
    assert media.duration_s is not None
    assert duration == pytest.approx(media.duration_s, abs=0.01)
    assert media.duration_s == pytest.approx(len(NARRATION.split()) / 2.5, abs=0.01)
    _is_fake(media)


async def test_fake_speech_speaks_faster_at_a_higher_speed(fakes: FakeProviders) -> None:
    request = SpeechRequest("narrator", NARRATION, voice_id="v1", settings={"speed": 1.2})

    media = await fakes.speech.synthesize(request)

    assert media.duration_s == pytest.approx(len(NARRATION.split()) / (2.5 * 1.2), abs=0.01)


@pytest.mark.parametrize("kind", ["music", "sfx"])
async def test_fake_sound_is_48khz_of_the_requested_length(fakes: FakeProviders, kind: str) -> None:
    request = SoundRequest(f"{kind}_model", "low drone", 3.5)
    media = await (fakes.music.compose(request) if kind == "music" else fakes.sfx.generate(request))

    stream, duration = _probe(media.path)
    assert (stream["sample_rate"], media.duration_s) == ("48000", 3.5)
    assert duration == pytest.approx(3.5, abs=0.01)
    _is_fake(media)


async def test_fake_aligner_times_every_word_inside_the_audio(fakes: FakeProviders) -> None:
    speech = await fakes.speech.synthesize(SpeechRequest("narrator", NARRATION, voice_id="v1"))

    result = await fakes.aligner.align(AlignRequest("aligner", speech.path, NARRATION))

    assert [w.text for w in result.words] == NARRATION.split()
    assert speech.duration_s is not None
    alignment = Alignment(
        schema_version="1.0",
        duration_s=speech.duration_s,
        words=tuple(
            Word(text=w.text, start_s=w.start_s, end_s=w.end_s, line_id="l1") for w in result.words
        ),
    )
    assert alignment.words[-1].end_s <= speech.duration_s
    assert result.receipt.cost_usd == Decimal(0)


async def test_fake_media_is_deterministic(fakes: FakeProviders) -> None:
    request = VideoRequest("motion_video", "rings", 1.0)

    first, again = await fakes.video.generate(request), await fakes.video.generate(request)

    assert first.sha256 == again.sha256
    assert len(fakes.video.requests) == 2


async def test_fake_video_reports_its_real_length_in_whole_frames(fakes: FakeProviders) -> None:
    media = await fakes.video.generate(VideoRequest("motion_video", "rings", 0.01))

    _, duration = _probe(media.path)
    assert media.duration_s == pytest.approx(1 / 30, abs=1e-6)
    assert duration == pytest.approx(1 / 30, abs=1e-3)
