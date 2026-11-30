import copy
import io
import logging
import pickle
from collections.abc import Callable

import pytest

from brstudio.config.secrets import SERVICE, Secret, SecretName, SecretStore
from brstudio.errors import MissingSecretError, SecretStoreError
from brstudio.logging import LogFormat, LogLevel, configure_logging, get_logger
from tests.fakes.keyring import InMemoryKeyring, unavailable_keyring

VALUE = "sk-test-0123456789abcdef"


# --- The Secret wrapper ---------------------------------------------------------


def test_secret_reveal_returns_the_value() -> None:
    assert Secret(VALUE).reveal() == VALUE


@pytest.mark.parametrize(
    "render",
    [
        str,
        repr,
        ascii,
        lambda s: f"{s}",
        lambda s: f"{s!r}",
        lambda s: f"{s:>40}",
        lambda s: format(s, ""),
        lambda s: "%s" % s,  # noqa: UP031  (old-style formatting is a real leak path)
        lambda s: str([s]),
        lambda s: str({"key": s}),
    ],
    ids=[
        "str",
        "repr",
        "ascii",
        "fstring",
        "fstring-repr",
        "format-spec",
        "format",
        "percent",
        "list",
        "dict",
    ],
)
def test_secret_rendering_never_contains_the_value(render: Callable[[Secret], str]) -> None:
    shown = render(Secret(VALUE))

    assert VALUE not in shown


def test_secret_print_never_contains_the_value(capsys: pytest.CaptureFixture[str]) -> None:
    print(Secret(VALUE))

    assert VALUE not in capsys.readouterr().out


def test_secret_refuses_to_be_pickled() -> None:
    with pytest.raises(TypeError, match="pickle"):
        pickle.dumps(Secret(VALUE))


def test_secret_deepcopy_keeps_the_value() -> None:
    assert copy.deepcopy(Secret(VALUE)).reveal() == VALUE


# --- Logging a secret -------------------------------------------------------------


@pytest.mark.parametrize("fmt", [LogFormat.JSON, LogFormat.CONSOLE])
def test_structlog_never_writes_a_secret_value(fmt: LogFormat) -> None:
    out = io.StringIO()
    configure_logging(LogLevel.DEBUG, fmt, stream=out)

    get_logger().info("provider.call", api_key=Secret(VALUE), keys=[Secret(VALUE)])

    assert "provider.call" in out.getvalue()
    assert VALUE not in out.getvalue()


def test_stdlib_logging_never_writes_a_secret_value() -> None:
    out = io.StringIO()
    configure_logging(LogLevel.DEBUG, LogFormat.JSON, stream=out)

    logging.getLogger("httpx").warning("auth with %s", Secret(VALUE))

    assert "auth with" in out.getvalue()
    assert VALUE not in out.getvalue()


# --- SecretStore ------------------------------------------------------------------


def test_secret_names_are_the_four_providers() -> None:
    assert {name.value for name in SecretName} == {
        "openai",
        "anthropic",
        "elevenlabs",
        "higgsfield",
    }


def test_secret_store_has_is_false_when_missing(fake_keyring: InMemoryKeyring) -> None:
    assert SecretStore(fake_keyring).has(SecretName.OPENAI) is False


def test_secret_store_get_returns_none_when_missing(fake_keyring: InMemoryKeyring) -> None:
    assert SecretStore(fake_keyring).get(SecretName.OPENAI) is None


def test_secret_store_keeps_keys_under_the_brstudio_service(fake_keyring: InMemoryKeyring) -> None:
    SecretStore(fake_keyring).store(SecretName.OPENAI, Secret(VALUE))

    assert fake_keyring.passwords == {(SERVICE, "openai"): VALUE}
    assert SERVICE == "brstudio"


def test_secret_store_get_returns_a_stored_secret(fake_keyring: InMemoryKeyring) -> None:
    store = SecretStore(fake_keyring)
    store.store(SecretName.ANTHROPIC, Secret(VALUE))

    secret = store.get(SecretName.ANTHROPIC)

    assert secret is not None
    assert secret.reveal() == VALUE


def test_secret_store_has_is_true_after_store(fake_keyring: InMemoryKeyring) -> None:
    store = SecretStore(fake_keyring)
    store.store(SecretName.ELEVENLABS, Secret(VALUE))

    assert store.has(SecretName.ELEVENLABS) is True


def test_secret_store_require_returns_a_stored_secret(fake_keyring: InMemoryKeyring) -> None:
    store = SecretStore(fake_keyring)
    store.store(SecretName.HIGGSFIELD, Secret(VALUE))

    assert store.require(SecretName.HIGGSFIELD).reveal() == VALUE


def test_secret_store_require_names_the_fix_command(fake_keyring: InMemoryKeyring) -> None:
    with pytest.raises(MissingSecretError, match="uv run br secrets set openai"):
        SecretStore(fake_keyring).require(SecretName.OPENAI)


def test_secret_store_status_lists_every_name(fake_keyring: InMemoryKeyring) -> None:
    store = SecretStore(fake_keyring)
    store.store(SecretName.OPENAI, Secret(VALUE))

    assert store.status() == {
        SecretName.OPENAI: True,
        SecretName.ANTHROPIC: False,
        SecretName.ELEVENLABS: False,
        SecretName.HIGGSFIELD: False,
    }


def test_secret_store_store_reports_a_replaced_key(fake_keyring: InMemoryKeyring) -> None:
    store = SecretStore(fake_keyring)

    first = store.store(SecretName.OPENAI, Secret("sk-old"))
    second = store.store(SecretName.OPENAI, Secret(VALUE))

    assert (first, second) == (False, True)


def test_secret_store_wraps_keyring_errors() -> None:
    with pytest.raises(SecretStoreError, match="openai"):
        SecretStore(unavailable_keyring()).get(SecretName.OPENAI)


def test_secret_store_logs_the_name_but_never_the_value(fake_keyring: InMemoryKeyring) -> None:
    out = io.StringIO()
    configure_logging(LogLevel.DEBUG, LogFormat.JSON, stream=out)

    SecretStore(fake_keyring).store(SecretName.OPENAI, Secret(VALUE))

    assert "openai" in out.getvalue()
    assert VALUE not in out.getvalue()


def test_secret_cannot_be_changed_after_creation() -> None:
    secret = Secret(VALUE)

    with pytest.raises(AttributeError, match="read-only"):
        secret._value = "sk-other"


def test_secret_store_from_keychain_uses_the_active_backend(
    fake_keyring: InMemoryKeyring,
) -> None:
    fake_keyring.set_password(SERVICE, "openai", VALUE)

    secret = SecretStore.from_keychain().get(SecretName.OPENAI)

    assert secret is not None
    assert secret.reveal() == VALUE


def test_secret_value_cannot_be_deleted() -> None:
    secret = Secret(VALUE)

    with pytest.raises(AttributeError, match="read-only"):
        del secret._value
