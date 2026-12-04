"""The ElevenLabs live smoke runs, replayed offline from their recordings (`make smoke-live`)."""

from pathlib import Path

from brstudio.config.models import load_models
from brstudio.providers.elevenlabs.common import ElevenLabsConfig
from tests.fakes.keyring import InMemoryKeyring
from tests.providers.elevenlabs import smoke
from tests.providers.elevenlabs.harness import LIVE_VCR, PRODUCTION, Harness


def _harness(tmp_path: Path, keyring: InMemoryKeyring) -> Harness:
    """The test harness on the shipped models.yaml, with the speech model the recording used.

    models.yaml can name another speech model than the one the recording was made with (it did
    after #121). `make smoke-live` re-records it on the shipped model.
    """
    registry = load_models()
    speech = registry.get("elevenlabs_tts").model_copy(
        update={"model_id": smoke.recorded_speech_model()}
    )
    models = {**registry.models, "elevenlabs_tts": speech}
    harness = Harness(tmp_path, keyring)
    harness.config = ElevenLabsConfig(registry=registry.model_copy(update={"models": models}))
    return harness


async def test_recorded_elevenlabs_speech_and_alignment_replay_offline(
    tmp_path: Path, fake_keyring: InMemoryKeyring
) -> None:
    harness = _harness(tmp_path, fake_keyring)

    with LIVE_VCR.use_cassette(smoke.SPEECH_CASSETTE):
        media, aligned = await smoke.speak_and_align(
            harness.speech(), harness.aligner(), smoke.recorded_voice(), PRODUCTION
        )

    smoke.check_speech(media, aligned)


async def test_recorded_elevenlabs_music_and_effect_replay_offline(
    tmp_path: Path, fake_keyring: InMemoryKeyring
) -> None:
    harness = _harness(tmp_path, fake_keyring)

    with LIVE_VCR.use_cassette(smoke.SOUND_CASSETTE):
        music, effect = await smoke.music_and_effect(harness.music(), harness.sfx(), PRODUCTION)

    smoke.check_sound(music, effect)
