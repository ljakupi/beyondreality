"""ElevenLabsMusic and ElevenLabsSfx: music beds and sound effects, as 48 kHz WAV.

Docs read 2026-11-30 are listed in `wire.py`, `costs.py` and `common.py` (terms). The prompt
and length are checked against the model's limits before anything is reserved. Both are
priced per second of the length asked for (notional, ADR 0015).

- Music always asks for an instrumental (music cues carry no lyrics). The Music API has no
  WAV output, so it asks for raw 48 kHz PCM, which `media.pcm_reply` wraps as WAV; the length
  asked for tells mono from stereo. Its licence is the Music Terms (no film, TV, radio or
  games outside Enterprise; YouTube is fine).
- Sound effects come as 48 kHz WAV, under the ElevenCreative Terms (never resold standalone).
"""

from brstudio.config.models import ModelSpec, PriceUnit
from brstudio.config.secrets import SecretStore
from brstudio.config.settings import Settings
from brstudio.providers.base import GeneratedMedia, SoundRequest
from brstudio.providers.cache import ResponseCache
from brstudio.providers.calls import CallSpec
from brstudio.providers.elevenlabs.common import (
    PROVIDER,
    ElevenLabsConfig,
    require_clip_length,
    require_prompt,
)
from brstudio.providers.elevenlabs.costs import per_second_usd
from brstudio.providers.elevenlabs.media import AudioRunner, pcm_reply, wav_reply
from brstudio.providers.elevenlabs.wire import (
    SAMPLE_RATE_HZ,
    AudioCall,
    music_call,
    sfx_call,
)
from brstudio.providers.offline import require_online
from brstudio.providers.pipeline import CallPipeline
from brstudio.providers.retry import RetryingSender

_MS_PER_S = 1000


def _checked(config: ElevenLabsConfig, request: SoundRequest) -> ModelSpec:
    """The request's model, once its prompt and length are known to be usable."""
    spec = config.model(request.model_key, PriceUnit.AUDIO_SECOND)
    require_prompt(request.prompt)
    require_clip_length(request.model_key, spec, request.duration_s)
    return spec


def _pipeline_call(
    spec: ModelSpec, call: AudioCall, request: SoundRequest, seconds: float
) -> CallSpec:
    return CallSpec(
        provider=PROVIDER,
        model=spec.model_id,
        params=call.params(),
        estimate_usd=per_second_usd(spec, seconds),
        production_id=request.production_id,
    )


class ElevenLabsMusic:
    """A MusicGenerator backed by ElevenLabs. Models are registry keys priced per `audio_second`."""

    def __init__(  # noqa: PLR0913  (every adapter's five, plus the blob cache for the audio)
        self,
        *,
        settings: Settings,
        secrets: SecretStore,
        pipeline: CallPipeline,
        sender: RetryingSender,
        cache: ResponseCache,
        config: ElevenLabsConfig,
    ) -> None:
        require_online(settings, "ElevenLabsMusic")
        self._config = config
        self._runner = AudioRunner(
            secrets=secrets, pipeline=pipeline, sender=sender, cache=cache, config=config
        )

    async def compose(self, request: SoundRequest) -> GeneratedMedia:
        """An instrumental bed of about `request.duration_s`, as 48 kHz WAV in the blob cache."""
        call, pipeline_call = _music_plan(self._config, request)
        return await self._runner.run(
            call,
            pipeline_call,
            pcm_reply(SAMPLE_RATE_HZ, _music_seconds(request)),
            self._config.music_terms,
            timeout_s=self._config.music_timeout_s,
        )


class ElevenLabsSfx:
    """An SfxGenerator backed by ElevenLabs. Models are registry keys priced per `audio_second`."""

    def __init__(  # noqa: PLR0913  (every adapter's five, plus the blob cache for the audio)
        self,
        *,
        settings: Settings,
        secrets: SecretStore,
        pipeline: CallPipeline,
        sender: RetryingSender,
        cache: ResponseCache,
        config: ElevenLabsConfig,
    ) -> None:
        require_online(settings, "ElevenLabsSfx")
        self._config = config
        self._runner = AudioRunner(
            secrets=secrets, pipeline=pipeline, sender=sender, cache=cache, config=config
        )

    async def generate(self, request: SoundRequest) -> GeneratedMedia:
        """An effect `request.duration_s` long, as 48 kHz WAV in the blob cache."""
        call, pipeline_call = _sfx_plan(self._config, request)
        return await self._runner.run(
            call,
            pipeline_call,
            wav_reply(SAMPLE_RATE_HZ),
            self._config.sfx_terms,
        )


def estimate_music_cost(config: ElevenLabsConfig, request: SoundRequest) -> CallSpec:
    """The call ElevenLabsMusic would make for `request`, with its estimate. Pure: no key, no
    network (a dry run prices with it)."""
    return _music_plan(config, request)[1]


def estimate_sfx_cost(config: ElevenLabsConfig, request: SoundRequest) -> CallSpec:
    """The call ElevenLabsSfx would make for `request`, with its estimate. Pure: no key, no
    network (a dry run prices with it)."""
    return _sfx_plan(config, request)[1]


def _music_seconds(request: SoundRequest) -> float:
    """The length a bed is asked for: whole milliseconds, as the Music API takes it."""
    return round(request.duration_s * _MS_PER_S) / _MS_PER_S


def _music_plan(config: ElevenLabsConfig, request: SoundRequest) -> tuple[AudioCall, CallSpec]:
    spec = _checked(config, request)
    length_ms = round(request.duration_s * _MS_PER_S)
    call = music_call(prompt=request.prompt, length_ms=length_ms, model_id=spec.model_id)
    return call, _pipeline_call(spec, call, request, _music_seconds(request))


def _sfx_plan(config: ElevenLabsConfig, request: SoundRequest) -> tuple[AudioCall, CallSpec]:
    spec = _checked(config, request)
    seconds = round(request.duration_s, 3)
    call = sfx_call(prompt=request.prompt, duration_s=seconds, model_id=spec.model_id)
    return call, _pipeline_call(spec, call, request, seconds)
