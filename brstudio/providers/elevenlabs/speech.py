"""ElevenLabsSpeech: narration in a brand-bible voice, as 48 kHz WAV, through the call pipeline.

Docs read 2026-11-30 are listed in `wire.py` and `costs.py`. The text, voice and settings are
checked, and the key is read from the Keychain, before the pipeline reserves budget, so a
placeholder voice or a missing key leaves no ledger row. The audio is checked (RIFF/WAVE at
48 kHz, not empty) and stored in the blob cache inside the call, before the pipeline caches the
response, so a cached response always names audio that was stored. Audio that fails the check
is never cached; the ledger records the call as failed at its estimate.
"""

import httpx
from pydantic import ValidationError

from brstudio.config.models import PriceUnit
from brstudio.config.secrets import Secret, SecretName, SecretStore
from brstudio.config.settings import Settings
from brstudio.contracts.base import validation_problems
from brstudio.errors import CacheError, UnusableInputError
from brstudio.providers.base import GeneratedMedia, SpeechRequest
from brstudio.providers.cache import ResponseCache
from brstudio.providers.calls import CallOutcome, CallReceipt, CallSpec
from brstudio.providers.elevenlabs.audio import read_wav_info
from brstudio.providers.elevenlabs.common import (
    PROVIDER,
    ElevenLabsConfig,
    unexpected,
    unreadable_cache_entry,
)
from brstudio.providers.elevenlabs.costs import speech_usd
from brstudio.providers.elevenlabs.wire import (
    KEY_HEADER,
    SAMPLE_RATE_HZ,
    CachedSpeech,
    SpeechCall,
    speech_call,
)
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
        self._secrets = secrets
        self._pipeline = pipeline
        self._sender = sender
        self._cache = cache
        self._config = config

    async def synthesize(self, request: SpeechRequest) -> GeneratedMedia:
        """The narration as a 48 kHz WAV file in the blob cache, with the terms it's under."""
        spec = self._config.model(request.model_key, PriceUnit.KCHAR)
        limit = spec.limits.max_chars
        if limit is not None and len(request.text) > limit:
            raise UnusableInputError(
                f"{len(request.text)} characters, but {request.model_key!r} speaks at most "
                f"{limit} in one request; split the narration"
            )
        speech = speech_call(
            text=request.text,
            voice_id=request.voice_id,
            settings=request.settings,
            model_id=spec.model_id,
        )
        call = CallSpec(
            provider=PROVIDER,
            model=spec.model_id,
            params=speech.params(),
            estimate_usd=speech_usd(spec, request.text),
            production_id=request.production_id,
        )
        key = self._secrets.require(SecretName.ELEVENLABS)

        async def send() -> CallOutcome:
            return await self._send(speech, key)

        result = await self._pipeline.run(call, send)
        audio = _cached_speech(result.response, result.receipt)
        try:
            path = self._cache.blob_path(audio.sha256, verify=True)
        except CacheError as error:
            raise unreadable_cache_entry(result.receipt, str(error)) from error
        if path is None:
            raise unreadable_cache_entry(result.receipt, "its audio is missing from the cache")
        return GeneratedMedia(
            path, audio.sha256, result.receipt, self._config.terms, duration_s=audio.duration_s
        )

    async def _send(self, speech: SpeechCall, key: Secret) -> CallOutcome:
        """POST the request; check the audio and store it before the pipeline caches the answer."""
        response = await self._sender.send(
            httpx.Request(
                "POST",
                self._config.url(speech.path()),
                params={"output_format": speech.output_format},
                json=speech.body,
                headers={KEY_HEADER: key.reveal()},
                extensions={"timeout": self._config.timeout()},
            )
        )
        audio = response.content
        try:
            info = read_wav_info(audio)
        except ValueError as error:
            raise unexpected(f"the audio isn't usable WAV: {error}") from error
        if info.sample_rate_hz != SAMPLE_RATE_HZ:
            raise unexpected(f"the audio is {info.sample_rate_hz} Hz, not {SAMPLE_RATE_HZ} Hz")
        if info.data_bytes == 0:
            raise unexpected("the audio is empty")
        digest = self._cache.put_blob(audio)
        cached = CachedSpeech(
            sha256=digest,
            duration_s=round(info.duration_s, 6),
            sample_rate_hz=info.sample_rate_hz,
        )
        return CallOutcome(cached.model_dump(mode="json"))


def _cached_speech(response: object, receipt: CallReceipt) -> CachedSpeech:
    try:
        return CachedSpeech.model_validate(response)
    except ValidationError as error:  # an entry written by an older adapter
        problems = "; ".join(validation_problems(error))
        raise unreadable_cache_entry(receipt, problems[:300]) from error
