"""Where the suite keeps the --budget-usd cap, shared by conftest.py and the live-run plugin.

A module of its own: importing a conftest from a plugin can load it twice under two names, and
each copy would hold a different stash key.
"""

from decimal import Decimal

import pytest

BUDGET_KEY = pytest.StashKey[Decimal | None]()
