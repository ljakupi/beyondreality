import httpx
import pytest

from brstudio.config.models import Provider
from brstudio.config.secrets import Secret
from brstudio.doctor.base import Status
from brstudio.errors import ProviderRequestError
from brstudio.providers.anthropic.auth import AnthropicAuthProbe
from brstudio.providers.anthropic.wire import API_VERSION
from tests.providers.auth_harness import Router, refused, registry, sender

KEY = Secret("sk-ant-test-not-a-real-key")
MODELS = registry(("critic", "anthropic", "claude-a"))
MODEL = {"type": "model", "id": "claude-a", "display_name": "Claude A"}


async def test_anthropic_probe_passes_when_the_critic_model_is_open_to_the_key() -> None:
    router = Router({("GET", "/v1/models/claude-a"): httpx.Response(200, json=MODEL)})

    finding = await AnthropicAuthProbe(MODELS)(sender(router, Provider.ANTHROPIC), KEY)

    assert (finding.status, finding.detail) == (
        Status.OK,
        "key works; 1 model in models.yaml available",
    )


async def test_anthropic_probe_sends_the_key_and_the_api_version() -> None:
    router = Router({("GET", "/v1/models/claude-a"): httpx.Response(200, json=MODEL)})

    await AnthropicAuthProbe(MODELS)(sender(router, Provider.ANTHROPIC), KEY)

    headers = router.requests[0].headers
    assert (headers["x-api-key"], headers["anthropic-version"]) == (KEY.reveal(), API_VERSION)


async def test_anthropic_probe_fails_naming_a_model_the_key_cannot_use() -> None:
    error = {"type": "error", "error": {"type": "not_found_error", "message": "model: claude-a"}}
    router = Router({("GET", "/v1/models/claude-a"): refused(404, error)})

    finding = await AnthropicAuthProbe(MODELS)(sender(router, Provider.ANTHROPIC), KEY)

    assert (finding.status, finding.detail) == (
        Status.FAIL,
        "the key works, but can't use: claude-a",
    )


async def test_anthropic_probe_lets_a_refused_key_through_to_the_check() -> None:
    error = {"type": "error", "error": {"type": "authentication_error", "message": "invalid"}}
    router = Router({("GET", "/v1/models/claude-a"): refused(401, error)})

    with pytest.raises(ProviderRequestError) as caught:
        await AnthropicAuthProbe(MODELS)(sender(router, Provider.ANTHROPIC), KEY)

    assert caught.value.status_code == 401
