"""The ElevenLabs smoke steps and checks, shared by the live tests and the tests replaying them."""

import json
from dataclasses import dataclass
from typing import Final
from urllib.parse import urlsplit

from vcr.serializers import yamlserializer

from brstudio.providers.base import (
    AlignRequest,
    AlignResult,
    GeneratedMedia,
    SoundRequest,
    SpeechRequest,
)
from brstudio.providers.elevenlabs.aligner import ElevenLabsAligner
from brstudio.providers.elevenlabs.audio import read_wav_info
from brstudio.providers.elevenlabs.sound import ElevenLabsMusic, ElevenLabsSfx
from brstudio.providers.elevenlabs.speech import ElevenLabsSpeech
from tests.providers.cassettes import CASSETTES

SPEECH_CASSETTE: Final = "speak_and_align.yaml"
SOUND_CASSETTE: Final = "music_and_sfx.yaml"
TEXT: Final = "Saturn's rings are mostly water ice."
MUSIC_PROMPT: Final = "Slow ambient synth pads, a sense of awe, no drums."
SFX_PROMPT: Final = "A deep spacecraft engine rumble."
MUSIC_SECONDS: Final = 3.0  # the API's minimum
SFX_SECONDS: Final = 1.0


@dataclass(frozen=True, slots=True)
class Voice:
    voice_id: str
    settings: dict[str, float]


def recorded_voice() -> Voice:
    """The voice and settings the recorded speech used (the brand voice may change later)."""
    text = (CASSETTES / "elevenlabs" / "live" / SPEECH_CASSETTE).read_text(encoding="utf-8")
    first = yamlserializer.deserialize(text)["interactions"][0]["request"]
    voice_id = urlsplit(first["uri"]).path.rsplit("/", 1)[-1]
    settings = json.loads(first["body"]).get("voice_settings", {})
    return Voice(voice_id, settings)


def recorded_speech_model() -> str:
    """The speech model id the recorded speech asked for (models.yaml may name another since)."""
    text = (CASSETTES / "elevenlabs" / "live" / SPEECH_CASSETTE).read_text(encoding="utf-8")
    first = yamlserializer.deserialize(text)["interactions"][0]["request"]
    model_id = json.loads(first["body"])["model_id"]
    if not isinstance(model_id, str):
        raise TypeError(f"the recorded speech request names no model: {model_id!r}")
    return model_id


async def speak_and_align(
    speech: ElevenLabsSpeech, aligner: ElevenLabsAligner, voice: Voice, production_id: int
) -> tuple[GeneratedMedia, AlignResult]:
    """Speak the line, then align the words to the audio."""
    media = await speech.synthesize(
        SpeechRequest("elevenlabs_tts", TEXT, voice.voice_id, voice.settings, production_id)
    )
    aligned = await aligner.align(AlignRequest("elevenlabs_align", media.path, TEXT, production_id))
    return media, aligned


def check_speech(media: GeneratedMedia, aligned: AlignResult) -> None:
    """What every spoken and aligned line must show."""
    assert media.duration_s is not None
    assert media.duration_s > 1.0
    assert [w.text for w in aligned.words] == TEXT.split()
    assert aligned.words[-1].end_s <= media.duration_s


async def music_and_effect(
    composer: ElevenLabsMusic, foley: ElevenLabsSfx, production_id: int
) -> tuple[GeneratedMedia, GeneratedMedia]:
    """The shortest music bed and a short effect."""
    music = await composer.compose(
        SoundRequest("elevenlabs_music", MUSIC_PROMPT, MUSIC_SECONDS, production_id)
    )
    effect = await foley.generate(
        SoundRequest("elevenlabs_sfx", SFX_PROMPT, SFX_SECONDS, production_id)
    )
    return music, effect


def check_sound(music: GeneratedMedia, effect: GeneratedMedia) -> None:
    """Both are 48 kHz WAV of about the length asked for."""
    for media, seconds in ((music, MUSIC_SECONDS), (effect, SFX_SECONDS)):
        info = read_wav_info(media.path.read_bytes())
        assert info.sample_rate_hz == 48_000
        assert media.duration_s is not None
        assert media.duration_s >= seconds * 0.8
