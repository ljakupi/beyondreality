"""What the ElevenLabs adapters share: config, the terms each kind of audio is under, lookups.

Terms read 2026-11-30, each "Last Updated: 09 October 2026". This app runs on a paid plan, so
each is recorded with commercial use allowed.

- Speech, https://elevenlabs.io/terms-of-use: paid subscribers "may use the Services for
  commercial purposes" and "retain all rights in and to your Output". No attribution.
- Music, https://elevenlabs.io/music-terms (Exhibit A, Media Rights, every paid self-serve
  plan): "All online and offline commercial use permitted, except film, TV, radio, and Studio
  Games". YouTube and social video are online use. No attribution from Starter up. Starter,
  Creator and Pro are "For Individual Use Only".
- Sound effects, https://elevenlabs.io/creative-terms (Exhibit 4): output may go into "films,
  trailers, advertising, video, games" commercially where the plan permits it, but may not be
  sold or distributed "on a standalone basis" (as isolated sound files or a library).
"""

from dataclasses import dataclass
from typing import Final

import httpx

from brstudio.config.models import ModelRegistry, ModelSpec, PriceUnit, Provider
from brstudio.errors import ProviderResponseError, UnusableInputError, UnusableModelError
from brstudio.providers.calls import CallReceipt
from brstudio.providers.elevenlabs.costs import require_price
from brstudio.providers.elevenlabs.wire import API_BASE
from brstudio.providers.licences import LicenceTerms
from brstudio.providers.retry import RetryPolicy

PROVIDER: Final = Provider.ELEVENLABS
SPEECH_TERMS: Final = LicenceTerms(
    provider=PROVIDER,
    terms_url="https://elevenlabs.io/terms-of-use",
    terms_version="2026-10-09",
    commercial_ok=True,
)
MUSIC_TERMS: Final = LicenceTerms(
    provider=PROVIDER,
    terms_url="https://elevenlabs.io/music-terms",
    terms_version="2026-10-09",
    commercial_ok=True,
)
SFX_TERMS: Final = LicenceTerms(
    provider=PROVIDER,
    terms_url="https://elevenlabs.io/creative-terms",
    terms_version="2026-10-09",
    commercial_ok=True,
)
# Long narration takes a while to speak and to align. A read timeout shorter than the work
# would make the sender retry a call ElevenLabs is still doing (and may charge for).
DEFAULT_TIMEOUT_S: Final = 300.0
# Music runs up to 300 s of audio, the slowest thing ElevenLabs makes for us.
MUSIC_TIMEOUT_S: Final = 600.0
CONNECT_TIMEOUT_S: Final = 10.0
# ElevenLabs takes no idempotency key, so a request that may have reached it is never resent:
# it could be generated, and charged, twice. Connection failures are still retried.
RETRY_POLICY: Final = RetryPolicy(resend_unanswered=False)


@dataclass(frozen=True, slots=True)
class ElevenLabsConfig:
    """Which models exist, where the API is, and the terms each kind of audio is made under."""

    registry: ModelRegistry
    base_url: str = API_BASE
    speech_terms: LicenceTerms = SPEECH_TERMS
    music_terms: LicenceTerms = MUSIC_TERMS
    sfx_terms: LicenceTerms = SFX_TERMS
    timeout_s: float = DEFAULT_TIMEOUT_S
    music_timeout_s: float = MUSIC_TIMEOUT_S

    def url(self, path: str) -> str:
        """The full URL of an endpoint path such as `/forced-alignment`."""
        return f"{self.base_url.rstrip('/')}{path}"

    def timeout(self, seconds: float | None = None) -> dict[str, float | None]:
        """The per-request timeout (`timeout_s` unless given), as an httpx request extension."""
        total = self.timeout_s if seconds is None else seconds
        return httpx.Timeout(total, connect=CONNECT_TIMEOUT_S).as_dict()

    def model(self, key: str, unit: PriceUnit) -> ModelSpec:
        """The ElevenLabs model for `key`, priced in `unit`, or UnusableModelError."""
        spec = self.registry.get(key)
        if spec.provider is not PROVIDER:
            raise UnusableModelError(f"models.yaml {key!r} is a {spec.provider.value} model")
        require_price(key, spec, unit)
        return spec


def require_clip_length(key: str, spec: ModelSpec, duration_s: float) -> None:
    """Refuse a length outside the model's `min_clip_s`/`max_clip_s`, before anything is paid."""
    low, high = spec.limits.min_clip_s, spec.limits.max_clip_s
    if low is not None and duration_s < low:
        raise UnusableInputError(f"{duration_s} s is shorter than {key!r} makes ({low} s)")
    if high is not None and duration_s > high:
        raise UnusableInputError(f"{duration_s} s is longer than {key!r} makes ({high} s)")


def require_prompt(prompt: str) -> None:
    """Refuse a blank description of the sound to make."""
    if not prompt.strip():
        raise UnusableInputError("a sound needs a prompt describing it")


def unexpected(problem: str) -> ProviderResponseError:
    """An answer from ElevenLabs this adapter can't use."""
    return ProviderResponseError(
        f"elevenlabs: unexpected response: {problem}"[:400], provider=PROVIDER.value
    )


def unreadable_cache_entry(receipt: CallReceipt, problem: str) -> ProviderResponseError:
    """A cache entry (or its audio) that can't be used: say how to ask again."""
    entry = receipt.request_hash
    return ProviderResponseError(
        f"elevenlabs: cache entry {entry} can't be used ({problem}); to ask again, delete "
        f"responses/{entry[:2]}/{entry}.json under the provider cache (library/_cache)",
        provider=PROVIDER.value,
    )
