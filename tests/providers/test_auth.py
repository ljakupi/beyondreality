import asyncio

import httpx
import pytest

from brstudio.config.models import Provider
from brstudio.config.secrets import Secret, SecretName, SecretStore
from brstudio.config.settings import Settings
from brstudio.doctor.base import Status
from brstudio.errors import MalformedSecretError, ProviderServerError
from brstudio.providers.auth import (
    AuthCheck,
    Finding,
    Probe,
    model_ids,
    run_all,
)
from brstudio.providers.auth_checks import auth_checks
from brstudio.providers.retry import RetryingSender
from tests.fakes.keyring import InMemoryKeyring, unavailable_keyring
from tests.providers.auth_harness import Router, refused, registry, sender, store

KEY = "sk-test-not-a-real-key"
URL = "https://api.example.test/v1/whoami"


class GetWhoami:
    """A probe that GETs one URL and reports OK when it answers."""

    async def __call__(self, sender: RetryingSender, key: Secret) -> Finding:
        await sender.send(httpx.Request("GET", URL, headers={"Authorization": key.reveal()}))
        return Finding(Status.OK, "key works")


class Malformed:
    async def __call__(self, sender: RetryingSender, key: Secret) -> Finding:
        raise MalformedSecretError("store it as <id>:<secret>")


def _check(
    router: Router,
    secrets: SecretStore,
    *,
    offline: bool = False,
    probe: Probe | None = None,
    deadline_s: float = 8.0,
) -> AuthCheck:
    return AuthCheck(
        provider=Provider.OPENAI,
        secret=SecretName.OPENAI,
        probe=probe or GetWhoami(),
        store=secrets,
        sender=sender(router, Provider.OPENAI),
        offline=offline,
        deadline_s=deadline_s,
    )


def _with_key(keyring: InMemoryKeyring) -> SecretStore:
    return store(keyring, SecretName.OPENAI, KEY)


async def test_auth_check_reports_the_probe_finding(fake_keyring: InMemoryKeyring) -> None:
    router = Router({("GET", "/v1/whoami"): httpx.Response(200)})

    result = await _check(router, _with_key(fake_keyring)).run()

    assert (result.name, result.status, result.detail) == ("openai auth", Status.OK, "key works")


async def test_auth_check_skips_offline_without_sending(fake_keyring: InMemoryKeyring) -> None:
    router = Router({})

    result = await _check(router, _with_key(fake_keyring), offline=True).run()

    assert (result.status, router.requests) == (Status.SKIP, [])


async def test_auth_check_skips_without_a_key(fake_keyring: InMemoryKeyring) -> None:
    router = Router({})

    result = await _check(router, SecretStore(fake_keyring)).run()

    assert (result.status, result.detail, router.requests) == (Status.SKIP, "no key stored", [])


async def test_auth_check_skips_when_the_keychain_cannot_be_read() -> None:
    result = await _check(Router({}), SecretStore(unavailable_keyring())).run()

    assert result.status is Status.SKIP


@pytest.mark.parametrize("status", [401, 403])
async def test_auth_check_fails_a_refused_key_with_the_command_to_replace_it(
    fake_keyring: InMemoryKeyring, status: int
) -> None:
    body = {"error": {"message": f"Incorrect API key provided: {KEY}"}}
    router = Router({("GET", "/v1/whoami"): refused(status, body)})

    result = await _check(router, _with_key(fake_keyring)).run()

    assert (result.status, result.detail) == (Status.FAIL, f"the key was refused (HTTP {status})")
    assert result.hint is not None
    assert "uv run br secrets set openai" in result.hint


async def test_auth_check_never_reports_the_vendor_body(fake_keyring: InMemoryKeyring) -> None:
    router = Router({("GET", "/v1/whoami"): refused(401, {"error": f"bad key {KEY}"})})

    result = await _check(router, _with_key(fake_keyring)).run()

    assert KEY not in repr(result)


async def test_auth_check_fails_another_refusal_naming_its_status(
    fake_keyring: InMemoryKeyring,
) -> None:
    router = Router({("GET", "/v1/whoami"): refused(400, {"error": "bad request"})})

    result = await _check(router, _with_key(fake_keyring)).run()

    assert (result.status, result.detail) == (Status.FAIL, "unexpected answer (HTTP 400)")


@pytest.mark.parametrize(
    "answer",
    [httpx.Response(503), httpx.ConnectError("offline"), httpx.ReadTimeout("slow")],
    ids=["5xx", "no connection", "read timeout"],
)
async def test_auth_check_warns_when_the_vendor_cannot_be_reached(
    fake_keyring: InMemoryKeyring, answer: httpx.Response | Exception
) -> None:
    router = Router({("GET", "/v1/whoami"): answer})

    result = await _check(router, _with_key(fake_keyring)).run()

    assert (result.status, len(router.requests)) == (Status.WARN, 2)


async def test_auth_check_fails_a_malformed_key(fake_keyring: InMemoryKeyring) -> None:
    result = await _check(Router({}), _with_key(fake_keyring), probe=Malformed()).run()

    assert (result.status, result.detail) == (Status.FAIL, "store it as <id>:<secret>")


def test_model_ids_lists_each_vendor_model_once() -> None:
    models = registry(
        ("a", "openai", "gpt-a"),
        ("b", "anthropic", "claude-b"),
        ("c", "openai", "gpt-c"),
        ("d", "openai", "gpt-a"),
    )

    assert model_ids(models, Provider.OPENAI) == ["gpt-a", "gpt-c"]


async def test_run_all_raises_the_first_provider_error_alone() -> None:
    async def fine() -> int:
        return 1

    async def broken() -> int:
        raise ProviderServerError("down", provider="openai", status_code=503)

    with pytest.raises(ProviderServerError):
        await run_all([fine(), broken()])


def _settings(*, offline: bool) -> Settings:
    return Settings(offline=offline, _env_file=None)


def test_auth_checks_cover_every_vendor_in_order(fake_keyring: InMemoryKeyring) -> None:
    http = httpx.AsyncClient(transport=httpx.MockTransport(Router({})))
    models = registry(("img", "higgsfield", "soul"))

    checks = auth_checks(_settings(offline=False), SecretStore(fake_keyring), http, models)

    assert [c.name for c in checks] == [
        "openai auth",
        "anthropic auth",
        "elevenlabs auth",
        "higgsfield auth",
    ]


async def test_auth_checks_all_skip_offline_without_sending(fake_keyring: InMemoryKeyring) -> None:
    router = Router({})
    http = httpx.AsyncClient(transport=httpx.MockTransport(router))
    secrets = SecretStore(fake_keyring)
    for name in SecretName:
        secrets.store(name, Secret("k:v"))
    checks = auth_checks(_settings(offline=True), secrets, http, registry())

    results = [await check.run() for check in checks]

    assert ({r.status for r in results}, router.requests) == ({Status.SKIP}, [])


class Hangs:
    """A probe whose vendor never answers (a network that silently drops packets)."""

    async def __call__(self, sender: RetryingSender, key: Secret) -> Finding:
        await asyncio.Event().wait()
        raise AssertionError("unreachable")


async def test_auth_check_warns_when_the_vendor_does_not_answer_in_time(
    fake_keyring: InMemoryKeyring,
) -> None:
    check = _check(Router({}), _with_key(fake_keyring), probe=Hangs(), deadline_s=0.01)

    result = await check.run()

    assert (result.status, result.detail) == (Status.WARN, "no answer within 0.01 s")
