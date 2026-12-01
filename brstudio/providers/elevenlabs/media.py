"""The path every ElevenLabs call that makes audio takes: send, check, store, cache, return.

Speech, music and sound effects differ only in the request and in how the reply becomes a WAV
file (`Decode`). The audio is checked and stored in the blob cache *inside* the pipeline call,
before the pipeline caches the response, so a cached response always names stored audio, and
audio that fails the check is never cached (the ledger records the call as failed at its
estimate). The key is read from the Keychain before the pipeline reserves budget, so a missing
key leaves no ledger row.
"""

from collections.abc import Callable
from dataclasses import dataclass

import httpx
from pydantic import ValidationError

from brstudio.config.secrets import Secret, SecretName, SecretStore
from brstudio.contracts.base import validation_problems
from brstudio.errors import CacheError
from brstudio.providers.base import GeneratedMedia
from brstudio.providers.cache import ResponseCache
from brstudio.providers.calls import CallOutcome, CallReceipt, CallSpec
from brstudio.providers.elevenlabs.audio import (
    WavInfo,
    pcm_channels,
    pcm_to_wav,
    read_wav_info,
)
from brstudio.providers.elevenlabs.common import (
    ElevenLabsConfig,
    unexpected,
    unreadable_cache_entry,
)
from brstudio.providers.elevenlabs.wire import KEY_HEADER, AudioCall, CachedAudio
from brstudio.providers.licences import LicenceTerms
from brstudio.providers.pipeline import CallPipeline
from brstudio.providers.retry import RetryingSender


@dataclass(frozen=True, slots=True)
class Wav:
    """A WAV file ready to store, with its header."""

    data: bytes
    info: WavInfo


# Turns a reply's bytes into a WAV file, or raises ProviderResponseError saying why it can't.
type Decode = Callable[[bytes], Wav]


def wav_reply(rate_hz: int) -> Decode:
    """A reply that should already be WAV at `rate_hz`, and not empty."""

    def decode(data: bytes) -> Wav:
        try:
            info = read_wav_info(data)
        except ValueError as error:
            raise unexpected(f"the audio isn't usable WAV: {error}") from error
        if info.sample_rate_hz != rate_hz:
            raise unexpected(f"the audio is {info.sample_rate_hz} Hz, not {rate_hz} Hz")
        if info.data_bytes == 0:
            raise unexpected("the audio is empty")
        return Wav(data, info)

    return decode


def pcm_reply(rate_hz: int, expected_s: float) -> Decode:
    """A reply of raw 16-bit PCM at `rate_hz`, about `expected_s` long, wrapped as WAV."""

    def decode(data: bytes) -> Wav:
        try:
            channels = pcm_channels(len(data), rate_hz=rate_hz, expected_s=expected_s)
        except ValueError as error:
            raise unexpected(f"the PCM audio isn't usable: {error}") from error
        wav = pcm_to_wav(data, rate_hz=rate_hz, channels=channels)
        return Wav(wav, read_wav_info(wav))

    return decode


class AudioRunner:
    """Runs one AudioCall through the pipeline and returns the stored WAV with its terms."""

    def __init__(
        self,
        *,
        secrets: SecretStore,
        pipeline: CallPipeline,
        sender: RetryingSender,
        cache: ResponseCache,
        config: ElevenLabsConfig,
    ) -> None:
        self._secrets = secrets
        self._pipeline = pipeline
        self._sender = sender
        self._cache = cache
        self._config = config

    async def run(
        self,
        call: AudioCall,
        spec: CallSpec,
        decode: Decode,
        terms: LicenceTerms,
        *,
        timeout_s: float | None = None,
    ) -> GeneratedMedia:
        """The audio for `call`, from the cache or from ElevenLabs (waiting up to `timeout_s`)."""
        key = self._secrets.require(SecretName.ELEVENLABS)

        async def send() -> CallOutcome:
            return await self._send(call, key, decode, timeout_s)

        result = await self._pipeline.run(spec, send)
        audio = _cached_audio(result.response, result.receipt)
        try:
            path = self._cache.blob_path(audio.sha256, verify=True)
        except CacheError as error:
            raise unreadable_cache_entry(result.receipt, str(error)) from error
        if path is None:
            raise unreadable_cache_entry(result.receipt, "its audio is missing from the cache")
        return GeneratedMedia(
            path, audio.sha256, result.receipt, terms, duration_s=audio.duration_s
        )

    async def _send(
        self, call: AudioCall, key: Secret, decode: Decode, timeout_s: float | None
    ) -> CallOutcome:
        """POST the request; check the audio and store it before the pipeline caches the answer."""
        response = await self._sender.send(
            httpx.Request(
                "POST",
                self._config.url(call.path),
                params=dict(call.query),
                json=call.body,
                headers={KEY_HEADER: key.reveal()},
                extensions={"timeout": self._config.timeout(timeout_s)},
            )
        )
        wav = decode(response.content)
        cached = CachedAudio(
            sha256=self._cache.put_blob(wav.data),
            duration_s=round(wav.info.duration_s, 6),
            sample_rate_hz=wav.info.sample_rate_hz,
        )
        return CallOutcome(cached.model_dump(mode="json"))


def _cached_audio(response: object, receipt: CallReceipt) -> CachedAudio:
    try:
        return CachedAudio.model_validate(response)
    except ValidationError as error:  # an entry written by an older adapter
        problems = "; ".join(validation_problems(error))
        raise unreadable_cache_entry(receipt, problems[:300]) from error
