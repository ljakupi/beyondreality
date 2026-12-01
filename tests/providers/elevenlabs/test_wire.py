import pytest

from brstudio.errors import UnusableInputError
from brstudio.providers.elevenlabs.wire import (
    OUTPUT_FORMAT,
    alignment_params,
    multipart_boundary,
    music_call,
    sfx_call,
    speech_call,
)
from tests.providers.elevenlabs.samples import SPEECH_SETTINGS, VOICE_ID

MODEL = "vendor-model"


def test_elevenlabs_speech_call_maps_text_model_and_sorted_settings() -> None:
    call = speech_call(
        text="Ice.", voice_id=VOICE_ID, settings={"speed": 1.0, "stability": 0.5}, model_id=MODEL
    )

    assert call.path == f"/text-to-speech/{VOICE_ID}"
    assert call.query == {"output_format": "wav_48000"}
    assert call.body == {
        "text": "Ice.",
        "model_id": MODEL,
        "voice_settings": {"speed": 1.0, "stability": 0.5},
    }
    assert list(call.body["voice_settings"]) == ["speed", "stability"]  # type: ignore[call-overload]


def test_elevenlabs_speech_call_leaves_out_voice_settings_when_none_are_given() -> None:
    call = speech_call(text="Ice.", voice_id=VOICE_ID, settings={}, model_id=MODEL)

    assert "voice_settings" not in call.body


def test_elevenlabs_speech_call_sends_a_seed_for_another_take() -> None:
    call = speech_call(text="Ice.", voice_id=VOICE_ID, settings={}, model_id=MODEL, seed=2)

    assert call.body == {"text": "Ice.", "model_id": MODEL, "seed": 2}


def test_elevenlabs_speech_call_leaves_out_the_seed_when_none_is_given() -> None:
    call = speech_call(text="Ice.", voice_id=VOICE_ID, settings={}, model_id=MODEL)

    assert "seed" not in call.body


def test_elevenlabs_speech_call_params_cover_voice_format_and_body() -> None:
    call = speech_call(text="Ice.", voice_id=VOICE_ID, settings=SPEECH_SETTINGS, model_id=MODEL)

    assert call.params() == {
        "path": f"/text-to-speech/{VOICE_ID}",
        "query": {"output_format": OUTPUT_FORMAT},
        "body": call.body,
    }


def test_elevenlabs_speech_call_refuses_a_placeholder_voice() -> None:
    with pytest.raises(UnusableInputError, match=r"placeholder.*brand_bible\.yaml"):
        speech_call(text="Ice.", voice_id="placeholder-narrator", settings={}, model_id=MODEL)


@pytest.mark.parametrize("voice_id", ["", "../voices", "abc def"])
def test_elevenlabs_speech_call_refuses_a_malformed_voice_id(voice_id: str) -> None:
    with pytest.raises(UnusableInputError, match="isn't an ElevenLabs voice id"):
        speech_call(text="Ice.", voice_id=voice_id, settings={}, model_id=MODEL)


def test_elevenlabs_speech_call_refuses_unknown_settings() -> None:
    with pytest.raises(UnusableInputError, match="unknown voice settings: stabilty"):
        speech_call(text="Ice.", voice_id=VOICE_ID, settings={"stabilty": 0.5}, model_id=MODEL)


def test_elevenlabs_alignment_params_name_the_audio_by_its_role() -> None:
    assert alignment_params("Ice.") == {"text": "Ice.", "file": "input:audio"}


def test_elevenlabs_multipart_boundary_is_the_same_for_the_same_audio() -> None:
    digest = "ab" * 32

    assert multipart_boundary(digest) == multipart_boundary(digest)
    assert multipart_boundary(digest) != multipart_boundary("cd" * 32)


def test_elevenlabs_music_call_asks_for_an_instrumental_as_48_khz_pcm() -> None:
    call = music_call(prompt="Slow ambient pads.", length_ms=30_000, model_id=MODEL)

    assert call.path == "/music"
    assert call.query == {"output_format": "pcm_48000"}
    assert call.body == {
        "prompt": "Slow ambient pads.",
        "music_length_ms": 30_000,
        "model_id": MODEL,
        "force_instrumental": True,
    }


def test_elevenlabs_sfx_call_asks_for_a_one_shot_as_48_khz_wav() -> None:
    call = sfx_call(prompt="A heavy door slams.", duration_s=1.5, model_id=MODEL)

    assert call.path == "/sound-generation"
    assert call.query == {"output_format": "wav_48000"}
    assert call.body == {
        "text": "A heavy door slams.",
        "duration_seconds": 1.5,
        "model_id": MODEL,
        "prompt_influence": 0.3,
        "loop": False,
    }


def test_elevenlabs_audio_call_params_cover_path_query_and_body() -> None:
    call = sfx_call(prompt="Rain.", duration_s=2.0, model_id=MODEL)

    assert call.params() == {"path": call.path, "query": dict(call.query), "body": call.body}
