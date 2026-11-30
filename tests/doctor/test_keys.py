from brstudio.config.secrets import SERVICE, SecretName, SecretStore
from brstudio.doctor.base import Status
from brstudio.doctor.keys import KeyCheck, key_checks
from tests.fakes.keyring import InMemoryKeyring, unavailable_keyring

KEY = "sk-test-0123456789abcdef"


async def test_key_check_warns_when_a_key_is_missing(fake_keyring: InMemoryKeyring) -> None:
    result = await KeyCheck(SecretName.OPENAI, SecretStore(fake_keyring)).run()

    assert (result.name, result.status, result.detail) == ("openai key", Status.WARN, "missing")
    assert result.hint == "uv run br secrets set openai"


async def test_key_check_passes_when_a_key_is_stored(fake_keyring: InMemoryKeyring) -> None:
    fake_keyring.set_password(SERVICE, "anthropic", KEY)

    result = await KeyCheck(SecretName.ANTHROPIC, SecretStore(fake_keyring)).run()

    assert (result.status, result.detail) == (Status.OK, "present")


async def test_key_check_never_reports_the_value(fake_keyring: InMemoryKeyring) -> None:
    fake_keyring.set_password(SERVICE, "openai", KEY)

    result = await KeyCheck(SecretName.OPENAI, SecretStore(fake_keyring)).run()

    assert KEY not in repr(result)


async def test_key_check_fails_when_the_keychain_cannot_be_read() -> None:
    result = await KeyCheck(SecretName.OPENAI, SecretStore(unavailable_keyring())).run()

    assert result.status is Status.FAIL


def test_key_checks_cover_every_secret_name(fake_keyring: InMemoryKeyring) -> None:
    checks = key_checks(SecretStore(fake_keyring))

    assert [check.name for check in checks] == [f"{name} key" for name in SecretName]
