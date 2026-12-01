import httpx
import pytest

from brstudio.config.models import Provider
from brstudio.config.secrets import Secret
from brstudio.doctor.base import Status
from brstudio.errors import MalformedSecretError, ProviderRequestError
from brstudio.providers.higgsfield.auth import HiggsfieldAuthProbe
from tests.providers.auth_harness import Router, refused, registry, sender

KEY = Secret("hf-test-id:hf-test-secret-not-real")
MODELS = registry(("higgsfield_image", "higgsfield", "higgsfield-ai/soul/v2/standard"))
ESTIMATE = "/estimate/higgsfield-ai/soul/v2/standard"


async def _probe(answer: httpx.Response, key: Secret = KEY) -> tuple[Router, Status, str]:
    router = Router({("POST", ESTIMATE): answer})
    finding = await HiggsfieldAuthProbe(MODELS)(sender(router, Provider.HIGGSFIELD), key)
    return router, finding.status, finding.detail


async def test_higgsfield_probe_passes_with_the_quote() -> None:
    _, status, detail = await _probe(httpx.Response(200, json={"usd": "0.004"}))

    assert (status, detail) == (Status.OK, "key works; a 1280x720 still quotes $0.004")


async def test_higgsfield_probe_sends_the_key_id_and_secret() -> None:
    router, _, _ = await _probe(httpx.Response(200, json={"usd": "0.004"}))

    assert router.requests[0].headers["Authorization"] == f"Key {KEY.reveal()}"


async def test_higgsfield_probe_passes_when_the_quote_is_in_words() -> None:
    answer = httpx.Response(200, json={"type": "description", "pricing_description": "..."})

    _, status, detail = await _probe(answer)

    assert (status, detail) == (Status.OK, "key works; image model open to it")


async def test_higgsfield_probe_explains_a_403() -> None:
    _, status, detail = await _probe(refused(403, {"detail": "Forbidden"}))

    assert status is Status.FAIL
    assert "balance is empty" in detail


async def test_higgsfield_probe_fails_a_model_the_key_cannot_use() -> None:
    _, status, detail = await _probe(refused(404, {"detail": "Not found"}))

    assert (status, detail) == (
        Status.FAIL,
        "the key works, but can't use higgsfield-ai/soul/v2/standard",
    )


async def test_higgsfield_probe_lets_a_refused_key_through_to_the_check() -> None:
    with pytest.raises(ProviderRequestError):
        await _probe(refused(401, {"detail": "Invalid credentials"}))


async def test_higgsfield_probe_refuses_a_key_not_stored_as_id_and_secret() -> None:
    with pytest.raises(MalformedSecretError):
        await _probe(httpx.Response(200), Secret("no-colon"))
