"""The Higgsfield doctor probe: the free `/estimate` for a 1280x720 still on the image model.

Higgsfield has no account endpoint. `/estimate` takes the key, starts nothing, and says the
model is open to the account. It answers 401 for a bad key and 403 for a disabled or expired
key, or an empty balance (https://docs.higgsfield.ai/docs/concepts/errors.md, read 2026-12-01).
The body is the image model's own (its `request_format`, `bodies.py`).
"""

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Final

import httpx

from brstudio.config.models import ModelRegistry
from brstudio.config.secrets import Secret
from brstudio.doctor.base import Status
from brstudio.errors import ProviderRequestError
from brstudio.providers.auth import Finding, auth_request
from brstudio.providers.higgsfield.bodies import image_format, image_request
from brstudio.providers.higgsfield.common import authorization
from brstudio.providers.higgsfield.wire import API_BASE, AUTH_HEADER
from brstudio.providers.retry import RetryingSender

IMAGE_KEY: Final = "higgsfield_image"
PROBE_PROMPT: Final = "doctor"
WIDTH, HEIGHT = 1280, 720


@dataclass(frozen=True, slots=True)
class HiggsfieldAuthProbe:
    """The key works, and the image model in models.yaml quotes a price for it."""

    registry: ModelRegistry
    base_url: str = API_BASE

    async def __call__(self, sender: RetryingSender, key: Secret) -> Finding:
        auth = authorization(key)  # MalformedSecretError for a key not stored as id:secret
        spec = self.registry.get(IMAGE_KEY)
        endpoint = spec.model_id
        body, _ = image_request(
            image_format(IMAGE_KEY, spec),
            endpoint=endpoint,
            prompt=PROBE_PROMPT,
            width=WIDTH,
            height=HEIGHT,
            seed=None,
        )
        url = f"{self.base_url.rstrip('/')}/estimate/{endpoint}"
        try:
            response = await sender.send(
                auth_request("POST", url, headers={AUTH_HEADER: auth.reveal()}, json=body)
            )
        except ProviderRequestError as error:
            return _refused(error, endpoint)
        return Finding(Status.OK, f"key works; {_quote(response)}")


def _refused(error: ProviderRequestError, endpoint: str) -> Finding:
    if error.status_code == httpx.codes.FORBIDDEN:
        return Finding(
            Status.FAIL,
            "refused (HTTP 403): the key is disabled or expired, or the balance is empty",
            "Check the key and the balance in Higgsfield's console.",
        )
    if error.status_code == httpx.codes.NOT_FOUND:
        return Finding(
            Status.FAIL,
            f"the key works, but can't use {endpoint}",
            f"Check {IMAGE_KEY} in brstudio/config/models.yaml.",
        )
    raise error


def _quote(response: httpx.Response) -> str:
    try:
        answer = response.json()
        usd = Decimal(str(answer["usd"]))
    except (ValueError, KeyError, TypeError, InvalidOperation):
        return "image model open to it"
    return f"a {WIDTH}x{HEIGHT} still quotes ${usd}"
