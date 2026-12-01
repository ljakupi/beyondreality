import httpx

from brstudio.config.models import Provider
from brstudio.config.secrets import Secret
from brstudio.doctor.base import Status
from brstudio.providers.openai.auth import OpenAIAuthProbe
from tests.providers.auth_harness import Router, refused, registry, sender

KEY = Secret("sk-test-not-a-real-key")
MODELS = registry(("text", "openai", "gpt-a"), ("mini", "openai", "gpt-b"), ("x", "anthropic", "c"))
MODEL = {"object": "model", "owned_by": "openai"}


async def test_openai_probe_passes_when_every_model_is_open_to_the_key() -> None:
    router = Router(
        {
            ("GET", "/v1/models/gpt-a"): httpx.Response(200, json={"id": "gpt-a", **MODEL}),
            ("GET", "/v1/models/gpt-b"): httpx.Response(200, json={"id": "gpt-b", **MODEL}),
        }
    )

    finding = await OpenAIAuthProbe(MODELS)(sender(router, Provider.OPENAI), KEY)

    assert (finding.status, finding.detail) == (
        Status.OK,
        "key works; 2 models in models.yaml available",
    )


async def test_openai_probe_sends_the_key_as_a_bearer_token() -> None:
    router = Router({("GET", "/v1/models/gpt-a"): httpx.Response(200, json=MODEL)})

    await OpenAIAuthProbe(registry(("t", "openai", "gpt-a")))(sender(router, Provider.OPENAI), KEY)

    assert router.requests[0].headers["Authorization"] == f"Bearer {KEY.reveal()}"


async def test_openai_probe_fails_naming_a_model_the_key_cannot_use() -> None:
    router = Router(
        {
            ("GET", "/v1/models/gpt-a"): httpx.Response(200, json=MODEL),
            ("GET", "/v1/models/gpt-b"): refused(404, {"error": {"code": "model_not_found"}}),
        }
    )

    finding = await OpenAIAuthProbe(MODELS)(sender(router, Provider.OPENAI), KEY)

    assert (finding.status, finding.detail) == (
        Status.FAIL,
        "the key works, but can't use: gpt-b",
    )


async def test_openai_probe_skips_without_openai_models() -> None:
    router = Router({})

    finding = await OpenAIAuthProbe(registry())(sender(router, Provider.OPENAI), KEY)

    assert (finding.status, router.requests) == (Status.SKIP, [])
