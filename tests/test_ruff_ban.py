"""The project's ruff config bans environment access outside brstudio/config/settings.py."""

import subprocess
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).parents[1]
RUFF = Path(sys.executable).with_name("ruff")


def _ruff_banned_api(source: str, filename: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(RUFF), "check", "--no-cache", "--select", "TID251", "--stdin-filename", filename, "-"],
        input=source,
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize(
    "source",
    [
        "import os\nos.environ['BR_X']\n",
        "import os\nos.getenv('BR_X')\n",
        "from os import environ\n",
    ],
)
def test_ruff_bans_environment_reads_outside_settings(source: str) -> None:
    result = _ruff_banned_api(source, "brstudio/stages/example.py")

    assert result.returncode == 1
    assert "TID251" in result.stdout


def test_ruff_allows_environment_reads_in_settings() -> None:
    result = _ruff_banned_api("import os\nos.environ['BR_X']\n", "brstudio/config/settings.py")

    assert result.returncode == 0, result.stdout
