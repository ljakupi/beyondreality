import pytest

from brstudio.errors import UnusableInputError
from brstudio.providers.elevenlabs.wire import (
    OUTPUT_FORMAT,
    alignment_params,
    multipart_boundary,
    speech_call,
)
from tests.providers.elevenlabs.samples import SPEECH_SETTINGS, VOICE_ID

MODEL = "vendor-model"


def test_elevenlabs_speech_call_maps_text_model_and_sorted_settings() -> None:
    call = speech_call(
        text="Ice.", voice_id=VOICE_ID, settings={"speed": 1.0, "stability": 0.5}, model_id=MODEL
    )

    assert call.path() == f"/text-to-speech/{VOICE_ID}"
    assert call.output_format == OUTPUT_FORMAT == "wav_48000"
    assert call.body == {
        "text": "Ice.",
        "model_id": MODEL,
        "voice_settings": {"speed": 1.0, "stability": 0.5},
    }
    assert list(call.body["voice_settings"]) == ["speed", "stability"]  # type: ignore[call-overload]


def test_elevenlabs_speech_call_leaves_out_voice_settings_when_none_are_given() -> None:
    call = speech_call(text="Ice.", voice_id=VOICE_ID, settings={}, model_id=MODEL)

    assert "voice_settings" not in call.body


def test_elevenlabs_speech_call_params_cover_voice_format_and_body() -> None:
    call = speech_call(text="Ice.", voice_id=VOICE_ID, settings=SPEECH_SETTINGS, model_id=MODEL)

    assert call.params() == {
        "voice_id": VOICE_ID,
        "output_format": OUTPUT_FORMAT,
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
