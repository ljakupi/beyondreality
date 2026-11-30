"""What the ElevenLabs speech and alignment adapters share: config, terms and model lookup.

Terms read 2026-11-30 at https://elevenlabs.io/terms-of-use ("Last Updated: 09 October 2026"):
paid subscribers "may use the Services for commercial purposes" and "retain all rights in and
to your Output"; free users may not use it commercially. No attribution is required. This app
runs on a paid plan, so the terms are recorded with commercial use allowed.
"""

from dataclasses import dataclass
from typing import Final

import httpx

from brstudio.config.models import ModelRegistry, ModelSpec, PriceUnit, Provider
from brstudio.errors import ProviderResponseError, UnusableModelError
from brstudio.providers.calls import CallReceipt
from brstudio.providers.elevenlabs.costs import require_price
from brstudio.providers.elevenlabs.wire import API_BASE
from brstudio.providers.licences import LicenceTerms

PROVIDER: Final = Provider.ELEVENLABS
TERMS: Final = LicenceTerms(
    provider=PROVIDER,
    terms_url="https://elevenlabs.io/terms-of-use",
    terms_version="2026-10-09",
    commercial_ok=True,
)
# Long narration takes a while to speak and to align. A read timeout shorter than the work
# would make the sender retry a call ElevenLabs is still doing (and may charge for).
DEFAULT_TIMEOUT_S: Final = 300.0
CONNECT_TIMEOUT_S: Final = 10.0


@dataclass(frozen=True, slots=True)
class ElevenLabsConfig:
    """Which models exist, where the API is, and the terms generated audio is made under."""

    registry: ModelRegistry
    base_url: str = API_BASE
    terms: LicenceTerms = TERMS
    timeout_s: float = DEFAULT_TIMEOUT_S

    def url(self, path: str) -> str:
        """The full URL of an endpoint path such as `/forced-alignment`."""
        return f"{self.base_url.rstrip('/')}{path}"

    def timeout(self) -> dict[str, float | None]:
        """The per-request timeout, as an httpx request extension."""
        return httpx.Timeout(self.timeout_s, connect=CONNECT_TIMEOUT_S).as_dict()

    def model(self, key: str, unit: PriceUnit) -> ModelSpec:
        """The ElevenLabs model for `key`, priced in `unit`, or UnusableModelError."""
        spec = self.registry.get(key)
        if spec.provider is not PROVIDER:
            raise UnusableModelError(f"models.yaml {key!r} is a {spec.provider.value} model")
        require_price(key, spec, unit)
        return spec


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
