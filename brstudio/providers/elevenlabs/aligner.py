"""ElevenLabsAligner: forced alignment of narration audio to its text, through the call pipeline.

Docs read 2026-11-30 are listed in `wire.py` and `costs.py`. The audio must be WAV (what the
speech adapter makes): its length, read from the header, prices the call before it's made.
The audio, text and key are checked before the pipeline reserves budget, so a bad input or a
missing key leaves no ledger row.

The timings are cleaned up inside the call (`timing.clean_words`), so only an alignment the
Alignment contract can take is cached. One that can't be cleaned raises ProviderResponseError:
the ledger records the call as failed at its estimate, and nothing is cached. The result's words
carry no script line; the narration stage assigns each word its `line_id`.
"""

import httpx
from pydantic import ValidationError

from brstudio.config.models import PriceUnit
from brstudio.config.secrets import Secret, SecretName, SecretStore
from brstudio.config.settings import Settings
from brstudio.contracts.base import validation_problems
from brstudio.errors import UnusableInputError
from brstudio.providers.base import AlignRequest, AlignResult, WordTiming
from brstudio.providers.calls import CallOutcome, CallReceipt, CallSpec
from brstudio.providers.elevenlabs.audio import WavFile, load_wav
from brstudio.providers.elevenlabs.common import (
    PROVIDER,
    ElevenLabsConfig,
    unexpected,
    unreadable_cache_entry,
)
from brstudio.providers.elevenlabs.costs import per_second_usd
from brstudio.providers.elevenlabs.timing import clean_words
from brstudio.providers.elevenlabs.wire import (
    AUDIO_FILENAME,
    AUDIO_ROLE,
    KEY_HEADER,
    CachedAlignment,
    ForcedAlignment,
    alignment_params,
    multipart_boundary,
)
from brstudio.providers.offline import require_online
from brstudio.providers.pipeline import CallPipeline
from brstudio.providers.retry import RetryingSender

ENDPOINT = "/forced-alignment"


class ElevenLabsAligner:
    """An Aligner backed by ElevenLabs. Models are registry keys priced per `audio_second`."""

    def __init__(
        self,
        *,
        settings: Settings,
        secrets: SecretStore,
        pipeline: CallPipeline,
        sender: RetryingSender,
        config: ElevenLabsConfig,
    ) -> None:
        require_online(settings, "ElevenLabsAligner")
        self._secrets = secrets
        self._pipeline = pipeline
        self._sender = sender
        self._config = config

    async def align(self, request: AlignRequest) -> AlignResult:
        """Every spoken word of the text, in order, with its start and end in the audio."""
        audio, call = _plan(self._config, request)
        key = self._secrets.require(SecretName.ELEVENLABS)

        async def send() -> CallOutcome:
            return await self._send(audio, request.text, key)

        result = await self._pipeline.run(call, send)
        cached = _cached_alignment(result.response, result.receipt)
        words = tuple(WordTiming(w.text, w.start_s, w.end_s) for w in cached.words)
        return AlignResult(words, result.receipt, loss=cached.loss)

    async def _send(self, audio: WavFile, text: str, key: Secret) -> CallOutcome:
        """POST the audio and text; clean the timings up before the pipeline caches them."""
        boundary = multipart_boundary(audio.sha256)
        response = await self._sender.send(
            httpx.Request(
                "POST",
                self._config.url(ENDPOINT),
                data={"text": text},
                files={"file": (AUDIO_FILENAME, audio.data, "audio/wav")},
                headers={
                    KEY_HEADER: key.reveal(),
                    "content-type": f"multipart/form-data; boundary={boundary}",
                },
                extensions={"timeout": self._config.timeout()},
            )
        )
        try:
            parsed = ForcedAlignment.model_validate_json(response.content)
        except ValidationError as error:
            raise unexpected("; ".join(validation_problems(error))[:300]) from error
        try:
            words = clean_words(parsed.words, audio.info.duration_s)
        except ValueError as error:
            raise unexpected(f"unusable word timings: {error}") from error
        cached = CachedAlignment(words=words, loss=parsed.loss)
        return CallOutcome(cached.model_dump(mode="json"))


def _cached_alignment(response: object, receipt: CallReceipt) -> CachedAlignment:
    try:
        return CachedAlignment.model_validate(response)
    except ValidationError as error:  # an entry written by an older adapter
        problems = "; ".join(validation_problems(error))
        raise unreadable_cache_entry(receipt, problems[:300]) from error


def estimate_cost(config: ElevenLabsConfig, request: AlignRequest) -> CallSpec:
    """The call ElevenLabsAligner would make for `request`, with its estimate. It reads the
    audio (its length prices the call) but needs no key and no network (a dry run prices with
    it)."""
    return _plan(config, request)[1]


def _plan(config: ElevenLabsConfig, request: AlignRequest) -> tuple[WavFile, CallSpec]:
    """The audio to send and the pipeline's call for it, once the inputs are known to fit."""
    spec = config.model(request.model_key, PriceUnit.AUDIO_SECOND)
    if not request.text.strip():
        raise UnusableInputError("alignment needs the text the audio speaks")
    limit = spec.limits.max_chars
    if limit is not None and len(request.text) > limit:
        raise UnusableInputError(
            f"{len(request.text)} characters, but {request.model_key!r} aligns at most {limit}"
        )
    audio = load_wav(request.audio)
    call = CallSpec(
        provider=PROVIDER,
        model=spec.model_id,
        params=alignment_params(request.text),
        estimate_usd=per_second_usd(spec, audio.info.duration_s),
        production_id=request.production_id,
        inputs={AUDIO_ROLE: audio.sha256},
    )
    return audio, call
