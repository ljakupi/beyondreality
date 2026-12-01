"""ElevenLabsSpeech: narration in a brand-bible voice, as 48 kHz WAV, through the call pipeline.

Docs read 2026-11-30 are listed in `wire.py` and `costs.py`. The text, voice and settings are
checked before anything is reserved, so a placeholder voice leaves no ledger row. So is the
speed: a model without a speed range in `models.yaml` ignores it (Eleven v4 does), so any speed
but 1.0 is refused instead of coming back unchanged (#121). The reply
must be 48 kHz WAV and not empty; `media.AudioRunner` checks and stores it inside the call.
"""

from brstudio.config.models import PriceUnit
from brstudio.config.secrets import SecretStore
from brstudio.config.settings import Settings
from brstudio.errors import UnusableInputError
from brstudio.providers.base import GeneratedMedia, SpeechRequest
from brstudio.providers.cache import ResponseCache
from brstudio.providers.calls import CallSpec
from brstudio.providers.elevenlabs.common import PROVIDER, ElevenLabsConfig
from brstudio.providers.elevenlabs.costs import speech_usd
from brstudio.providers.elevenlabs.media import AudioRunner, wav_reply
from brstudio.providers.elevenlabs.wire import SAMPLE_RATE_HZ, AudioCall, speech_call
from brstudio.providers.offline import require_online
from brstudio.providers.pipeline import CallPipeline
from brstudio.providers.retry import RetryingSender


class ElevenLabsSpeech:
    """A SpeechSynthesizer backed by ElevenLabs. Models are registry keys priced per `kchar`."""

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
        require_online(settings, "ElevenLabsSpeech")
        self._config = config
        self._runner = AudioRunner(
            secrets=secrets, pipeline=pipeline, sender=sender, cache=cache, config=config
        )

    async def synthesize(self, request: SpeechRequest) -> GeneratedMedia:
        """The narration as a 48 kHz WAV file in the blob cache, with the terms it's under."""
        call, pipeline_call = _plan(self._config, request)
        return await self._runner.run(
            call, pipeline_call, wav_reply(SAMPLE_RATE_HZ), self._config.speech_terms
        )


def estimate_cost(config: ElevenLabsConfig, request: SpeechRequest) -> CallSpec:
    """The call ElevenLabsSpeech would make for `request`, with its estimate. Pure: no key, no
    network (a dry run prices with it)."""
    return _plan(config, request)[1]


def _plan(config: ElevenLabsConfig, request: SpeechRequest) -> tuple[AudioCall, CallSpec]:
    """The request to send and the pipeline's call for it, once the text is known to fit."""
    spec = config.model(request.model_key, PriceUnit.KCHAR)
    limit = spec.limits.max_chars
    if limit is not None and len(request.text) > limit:
        raise UnusableInputError(
            f"{len(request.text)} characters, but {request.model_key!r} speaks at most "
            f"{limit} in one request; split the narration"
        )
    speed = request.settings.get("speed")
    problem = None if speed is None else spec.limits.speed_problem(speed)
    if problem is not None:
        # Sent anyway, the model would speak at 1.0 and the take would come back the same length.
        raise UnusableInputError(
            f"{request.model_key!r} ({spec.model_id}): {problem}; give it a speech model with "
            "min_speed and max_speed in models.yaml"
        )
    call = speech_call(
        text=request.text,
        voice_id=request.voice_id,
        settings=request.settings,
        model_id=spec.model_id,
        seed=request.seed,
    )
    pipeline_call = CallSpec(
        provider=PROVIDER,
        model=spec.model_id,
        params=call.params(),
        estimate_usd=speech_usd(spec, request.text),
        production_id=request.production_id,
    )
    return call, pipeline_call
