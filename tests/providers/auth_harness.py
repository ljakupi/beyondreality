"""Doctor auth checks on a scripted vendor: answers by method and path, and a fake clock."""

import json
import random
from collections.abc import Callable

import httpx

from brstudio.config.models import ModelRegistry, Provider
from brstudio.config.secrets import Secret, SecretName, SecretStore
from brstudio.providers.auth import AUTH_RETRY
from brstudio.providers.retry import RetryingSender
from tests.fakes.clock import FakeClock
from tests.fakes.keyring import InMemoryKeyring

type Answer = httpx.Response | Exception | Callable[[httpx.Request], httpx.Response]


class Router:
    """A MockTransport handler: each (method, path) has an answer; anything else is a 599."""

    def __init__(self, answers: dict[tuple[str, str], Answer]) -> None:
        self.answers = answers
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        request.read()
        self.requests.append(request)
        answer = self.answers.get((request.method, request.url.path))
        if answer is None:
            return httpx.Response(599, text=f"unscripted {request.method} {request.url.path}")
        if isinstance(answer, Exception):
            raise answer
        if callable(answer):
            return answer(request)
        return answer

    def paths(self) -> list[str]:
        return [f"{r.method} {r.url.path}" for r in self.requests]


def sender(router: Router, provider: Provider) -> RetryingSender:
    """A sender with the auth checks' retry policy on the router, never really sleeping."""
    return RetryingSender(
        httpx.AsyncClient(transport=httpx.MockTransport(router)),
        provider=provider,
        clock=FakeClock(),
        policy=AUTH_RETRY,
        rng=random.Random(2),
    )


def store(keyring: InMemoryKeyring, name: SecretName, value: str) -> SecretStore:
    """A secret store on the fake keyring holding one key."""
    secrets = SecretStore(keyring)
    secrets.store(name, Secret(value))
    return secrets


def registry(*entries: tuple[str, str, str]) -> ModelRegistry:
    """A registry of (key, provider, model_id) entries, each with a made-up price (and Soul's
    body format for a Higgsfield image model)."""
    prices = {"openai": "input_mtok", "anthropic": "input_mtok", "higgsfield": "image"}
    formats = {"higgsfield": {"request_format": "soul"}}
    models = {
        key: {
            "provider": provider,
            "model_id": model_id,
            **formats.get(provider, {}),
            "billing": "metered",
            "prices": {prices.get(provider, "audio_second"): "1"},
            "priced_at": "2026-12-01",
            "source": "https://example.org/pricing",
        }
        for key, provider, model_id in entries
    }
    return ModelRegistry.model_validate_json(json.dumps({"models": models}))


def refused(status: int, body: object) -> httpx.Response:
    """A vendor's error answer."""
    return httpx.Response(status, json=body)
