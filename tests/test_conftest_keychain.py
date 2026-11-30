from pathlib import Path

import keyring
import pytest

from tests.fakes.keyring import InMemoryKeyring, require_fake_keyring, unavailable_keyring


def test_conftest_installs_the_in_memory_keyring() -> None:
    assert type(keyring.get_keyring()) is InMemoryKeyring


def test_conftest_gives_each_test_an_empty_keyring(fake_keyring: InMemoryKeyring) -> None:
    assert fake_keyring.passwords == {}


def test_conftest_fixture_is_the_active_backend(fake_keyring: InMemoryKeyring) -> None:
    assert keyring.get_keyring() is fake_keyring


def test_require_fake_keyring_fails_for_a_real_backend() -> None:
    with pytest.raises(pytest.fail.Exception, match="must never touch the real Keychain"):
        require_fake_keyring(unavailable_keyring())


def test_in_memory_keyring_is_never_auto_detected() -> None:
    assert InMemoryKeyring not in set(InMemoryKeyring.get_viable_backends())


# --- The guard in an isolated pytest run --------------------------------------------

CONFTEST = Path(__file__).with_name("conftest.py")

TEST_LEAVES_A_REAL_BACKEND = """
import keyring
from tests.fakes.keyring import unavailable_keyring

def test_installs_a_real_backend():
    keyring.set_keyring(unavailable_keyring())

def test_after_it():
    pass
"""

MODULE_INSTALLS_A_REAL_BACKEND = """
import keyring
from tests.fakes.keyring import unavailable_keyring

keyring.set_keyring(unavailable_keyring())

def test_anything():
    pass
"""


@pytest.fixture
def suite(pytester: pytest.Pytester) -> pytest.Pytester:
    pytester.makeconftest(CONFTEST.read_text())
    # Mirrors the markers and asyncio scope in pyproject's [tool.pytest.ini_options], as
    # test_conftest_budget.py does. Keep it in step when those change.
    pytester.makeini(
        "[pytest]\nasyncio_default_fixture_loop_scope = function\n"
        "markers =\n    unit\n    integration\n    live\n"
    )
    return pytester


def test_guard_fails_a_test_that_leaves_a_real_backend(suite: pytest.Pytester) -> None:
    suite.makepyfile(test_suite=TEST_LEAVES_A_REAL_BACKEND)

    result = suite.runpytest()

    result.assert_outcomes(passed=2, errors=1)
    result.stdout.fnmatch_lines(["*ERROR at teardown of test_installs_a_real_backend*"])


def test_guard_fails_when_a_real_backend_is_active_before_a_test(suite: pytest.Pytester) -> None:
    suite.makepyfile(test_suite=MODULE_INSTALLS_A_REAL_BACKEND)

    result = suite.runpytest()

    result.assert_outcomes(errors=1)
    result.stdout.fnmatch_lines(["*must never touch the real Keychain*"])


TEST_ASKS_FOR_LIVE_SECRETS = """
def test_not_live(live_secrets):
    pass
"""


def test_live_secrets_refuses_a_test_not_marked_live(suite: pytest.Pytester) -> None:
    suite.makepyfile(test_suite=TEST_ASKS_FOR_LIVE_SECRETS)

    result = suite.runpytest()

    result.assert_outcomes(errors=1)
    result.stdout.fnmatch_lines(["*only tests marked live may use it*"])
