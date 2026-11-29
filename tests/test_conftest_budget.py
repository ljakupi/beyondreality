"""The --budget-usd guard in tests/conftest.py, exercised in an isolated pytest run."""

from pathlib import Path

import pytest

CONFTEST = Path(__file__).with_name("conftest.py")

LIVE_TEST = """
import pytest

@pytest.mark.live
def test_paid(live_budget_usd):
    assert live_budget_usd > 0

def test_free():
    pass
"""


@pytest.fixture
def live_suite(pytester: pytest.Pytester) -> pytest.Pytester:
    pytester.makeconftest(CONFTEST.read_text())
    pytester.makeini(
        "[pytest]\nasyncio_default_fixture_loop_scope = function\n"
        "markers =\n    unit\n    integration\n    live\n"
    )
    pytester.makepyfile(test_suite=LIVE_TEST)
    return pytester


def test_live_run_without_budget_refuses(live_suite: pytest.Pytester) -> None:
    result = live_suite.runpytest("-m", "live")

    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(["*--budget-usd*"])


def test_live_run_with_budget_runs(live_suite: pytest.Pytester) -> None:
    result = live_suite.runpytest("-m", "live", "--budget-usd", "2")

    result.assert_outcomes(passed=1, deselected=1)


@pytest.mark.parametrize("markexpr", ["live", "unit or live", "live and not integration"])
def test_live_markexpr_without_budget_refuses_even_with_no_live_tests(
    pytester: pytest.Pytester, markexpr: str
) -> None:
    pytester.makeconftest(CONFTEST.read_text())
    pytester.makepyfile(test_suite="def test_free():\n    pass\n")

    result = pytester.runpytest("-m", markexpr)

    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(["*--budget-usd*"])


@pytest.mark.parametrize("budget", ["0", "-1", "two", "NaN", "Infinity", "0.004", "1e30"])
def test_live_run_with_invalid_budget_refuses(live_suite: pytest.Pytester, budget: str) -> None:
    result = live_suite.runpytest("-m", "live", f"--budget-usd={budget}")

    assert result.ret == pytest.ExitCode.USAGE_ERROR


def test_offline_run_without_budget_runs(live_suite: pytest.Pytester) -> None:
    result = live_suite.runpytest("-m", "not live")

    result.assert_outcomes(passed=1, deselected=1)


def test_unmarked_tests_get_unit_marker(live_suite: pytest.Pytester) -> None:
    result = live_suite.runpytest("-m", "unit")

    result.assert_outcomes(passed=1, deselected=1)
