"""What the Higgsfield adapters share: config, the terms outputs are made under, lookups, errors.

Terms read 2026-12-01 at https://higgsfield.ai/terms-of-use-agreement ("Last updated: October
23, 2026"). Section 4.4: Higgsfield "does not claim ownership of any of your Inputs or Outputs,
nor does it restrict your commercial use of Outputs", so they're recorded with commercial use
allowed. Outputs may be used to train Higgsfield's models (4.4), and the user is responsible for
rights clearances before publishing (13.2). The API key is two values, an id and a secret,
stored in the Keychain as one `id:secret` entry.
"""

from dataclasses import dataclass
from typing import Final

import httpx

from brstudio.config.models import ModelRegistry, ModelSpec, PriceUnit, Provider
from brstudio.config.secrets import Secret, SecretName
from brstudio.errors import (
    MalformedSecretError,
    ProviderResponseError,
    UnusableInputError,
    UnusableModelError,
)
from brstudio.providers.calls import CallReceipt
from brstudio.providers.higgsfield.costs import require_price
from brstudio.providers.higgsfield.wire import API_BASE
from brstudio.providers.jobs import PollPolicy
from brstudio.providers.licences import LicenceTerms

PROVIDER: Final = Provider.HIGGSFIELD
TERMS: Final = LicenceTerms(
    provider=PROVIDER,
    terms_url="https://higgsfield.ai/terms-of-use-agreement",
    terms_version="2026-10-23",
    commercial_ok=True,
)
# Higgsfield's polling guide: start at 2 s, grow 1.5x, cap at 10 s. A clip takes minutes.
IMAGE_POLL: Final = PollPolicy(
    first_interval_s=2.0, multiplier=1.5, max_interval_s=10.0, deadline_s=600.0
)
VIDEO_POLL: Final = PollPolicy(
    first_interval_s=5.0, multiplier=1.5, max_interval_s=10.0, deadline_s=1800.0
)
# Long enough to download a 30 s 1080p clip; submits and polls answer at once.
DEFAULT_TIMEOUT_S: Final = 120.0
CONNECT_TIMEOUT_S: Final = 10.0


@dataclass(frozen=True, slots=True)
class HiggsfieldConfig:
    """Which models exist, where the API is, the terms outputs are under, and poll timing."""

    registry: ModelRegistry
    base_url: str = API_BASE
    terms: LicenceTerms = TERMS
    image_poll: PollPolicy = IMAGE_POLL
    video_poll: PollPolicy = VIDEO_POLL
    timeout_s: float = DEFAULT_TIMEOUT_S

    def url(self, path: str) -> str:
        """The full URL of an endpoint path such as `/files/generate-upload-url`."""
        return f"{self.base_url.rstrip('/')}/{path.lstrip('/')}"

    def timeout(self) -> dict[str, float | None]:
        """The per-request timeout, as an httpx request extension."""
        return httpx.Timeout(self.timeout_s, connect=CONNECT_TIMEOUT_S).as_dict()

    def model(self, key: str, unit: PriceUnit) -> ModelSpec:
        """The Higgsfield model for `key`, priced in `unit`, or UnusableModelError."""
        spec = self.registry.get(key)
        if spec.provider is not PROVIDER:
            raise UnusableModelError(f"models.yaml {key!r} is a {spec.provider.value} model")
        require_price(key, spec, unit)
        return spec


def require_prompt(key: str, spec: ModelSpec, prompt: str) -> None:
    """Refuse a blank prompt, or one longer than the model's `max_chars`."""
    if not prompt.strip():
        raise UnusableInputError("a generation needs a prompt describing it")
    limit = spec.limits.max_chars
    if limit is not None and len(prompt) > limit:
        raise UnusableInputError(
            f"the prompt is {len(prompt)} characters; {key!r} takes at most {limit}"
        )


def require_references(key: str, spec: ModelSpec, count: int) -> None:
    """Refuse more reference images than the model's `max_images` (unset: not checked here; the
    body format refuses references a model can't take at all)."""
    limit = spec.limits.max_images
    if limit is not None and count > limit:
        raise UnusableInputError(f"{count} reference images; {key!r} takes at most {limit}")


def require_clip_length(key: str, spec: ModelSpec, seconds: int) -> None:
    """Refuse a clip length outside the model's `min_clip_s`/`max_clip_s`."""
    low, high = spec.limits.min_clip_s, spec.limits.max_clip_s
    if low is not None and seconds < low:
        raise UnusableInputError(f"{seconds} s is shorter than {key!r} makes ({low:g} s)")
    if high is not None and seconds > high:
        raise UnusableInputError(f"{seconds} s is longer than {key!r} makes ({high:g} s)")


def authorization(key: Secret) -> Secret:
    """The `Authorization` header value for a stored `id:secret` key, still wrapped."""
    key_id, colon, secret = key.reveal().strip().partition(":")
    if not (colon and key_id and secret):
        raise MalformedSecretError(
            "The higgsfield key must be stored as <key id>:<key secret>. "
            f"Store it again with: uv run br secrets set {SecretName.HIGGSFIELD.value}"
        )
    return Secret(f"Key {key_id}:{secret}")


def unexpected(problem: str) -> ProviderResponseError:
    """An answer from Higgsfield this adapter can't use."""
    return ProviderResponseError(
        f"higgsfield: unexpected response: {problem}"[:400], provider=PROVIDER.value
    )


def unreadable_cache_entry(receipt: CallReceipt, problem: str) -> ProviderResponseError:
    """A cache entry (or its media) that can't be used: say how to ask again."""
    entry = receipt.request_hash
    return ProviderResponseError(
        f"higgsfield: cache entry {entry} can't be used ({problem}); to ask again, delete "
        f"responses/{entry[:2]}/{entry}.json under the provider cache (library/_cache)",
        provider=PROVIDER.value,
    )
