"""The OpenAI doctor probe: `GET /models/{id}` for each OpenAI model in models.yaml (free)."""

from dataclasses import dataclass

import httpx

from brstudio.config.models import ModelRegistry, Provider
from brstudio.config.secrets import Secret
from brstudio.doctor.base import Status
from brstudio.providers.auth import (
    Finding,
    auth_request,
    model_ids,
    models_finding,
    unavailable_models,
)
from brstudio.providers.openai.text import API_BASE
from brstudio.providers.retry import RetryingSender


@dataclass(frozen=True, slots=True)
class OpenAIAuthProbe:
    """The key works, and every OpenAI model models.yaml names is open to it."""

    registry: ModelRegistry
    base_url: str = API_BASE

    async def __call__(self, sender: RetryingSender, key: Secret) -> Finding:
        ids = model_ids(self.registry, Provider.OPENAI)
        if not ids:
            return Finding(Status.SKIP, "models.yaml has no openai models")

        def request(model_id: str) -> httpx.Request:
            url = f"{self.base_url.rstrip('/')}/models/{model_id}"
            return auth_request("GET", url, headers={"Authorization": f"Bearer {key.reveal()}"})

        gone = await unavailable_models(sender, ids, request)
        return models_finding(Provider.OPENAI, ids, gone)
