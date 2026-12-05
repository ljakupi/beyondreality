"""`br sketch rings` (#149): a computed composition sketch, offline and free."""

import struct
from pathlib import Path

import pytest
from typer.testing import CliRunner

from brstudio.cli import app

runner = CliRunner()
pytestmark = pytest.mark.usefixtures("isolated_config")
CAMERA = ("sketch", "rings", "--latitude", "15", "--azimuth", "180", "--altitude", "40")


def test_br_sketch_rings_writes_a_full_hd_png(tmp_path: Path) -> None:
    out = tmp_path / "sh1.png"

    result = runner.invoke(
        app,
        [*CAMERA, "--fov", "100", "--hour", "0", "--out", str(out)],
    )

    assert result.exit_code == 0, result.output
    assert result.stdout == f"Wrote {out} (1920x1080)\n"
    data = out.read_bytes()
    assert struct.unpack(">II", data[16:24]) == (1920, 1080)


def test_br_sketch_rings_refuses_an_outer_edge_inside_the_inner(tmp_path: Path) -> None:
    result = runner.invoke(
        app,
        [*CAMERA, "--inner", "2", "--outer", "1.5", "--out", str(tmp_path / "x.png")],
    )

    assert result.exit_code == 2
    assert "outer edge must lie beyond the inner edge" in result.stderr
