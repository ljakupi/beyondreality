from pathlib import Path

import pytest

from brstudio.errors import LibraryError, LibraryIntegrityError
from brstudio.hashing import sha256_hex
from brstudio.store.derived import place_derived, place_scratch

DATA = b'{"schema_version": "1.0"}\n'


def test_place_derived_writes_the_file_under_its_name(tmp_path: Path) -> None:
    created = place_derived(tmp_path, "audio/align-hook-1a2b3c4d.json", DATA)

    assert created
    assert (tmp_path / "audio" / "align-hook-1a2b3c4d.json").read_bytes() == DATA


def test_place_derived_again_with_the_same_bytes_leaves_the_file(tmp_path: Path) -> None:
    place_derived(tmp_path, "audio/align-hook.json", DATA)

    assert not place_derived(tmp_path, "audio/align-hook.json", DATA)
    assert sha256_hex((tmp_path / "audio" / "align-hook.json").read_bytes()) == sha256_hex(DATA)


def test_place_derived_never_replaces_other_bytes(tmp_path: Path) -> None:
    place_derived(tmp_path, "audio/align-hook.json", DATA)

    with pytest.raises(LibraryError, match="already holds other bytes"):
        place_derived(tmp_path, "audio/align-hook.json", b"{}")


@pytest.mark.parametrize("name", ["align.json", "../audio/x.json", "notes/x.json"])
def test_place_derived_keeps_files_inside_a_production_subfolder(tmp_path: Path, name: str) -> None:
    with pytest.raises(LibraryError):
        place_derived(tmp_path, name, DATA)


def _scratch_file(scratch: Path, name: str, data: bytes) -> str:
    path = scratch / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return sha256_hex(data)


def test_place_scratch_moves_the_file_under_its_name(tmp_path: Path) -> None:
    sha = _scratch_file(tmp_path / "scratch", "renders/master.mp4", DATA)

    created = place_scratch(tmp_path / "prod", tmp_path / "scratch", "renders/master.mp4", sha)

    assert created
    assert (tmp_path / "prod" / "renders" / "master.mp4").read_bytes() == DATA
    assert not (tmp_path / "scratch" / "renders" / "master.mp4").exists()


def test_place_scratch_again_with_the_same_bytes_drops_the_scratch_copy(tmp_path: Path) -> None:
    sha = _scratch_file(tmp_path / "scratch", "renders/master.mp4", DATA)
    place_scratch(tmp_path / "prod", tmp_path / "scratch", "renders/master.mp4", sha)
    _scratch_file(tmp_path / "scratch", "renders/master.mp4", DATA)

    assert not place_scratch(tmp_path / "prod", tmp_path / "scratch", "renders/master.mp4", sha)
    assert not (tmp_path / "scratch" / "renders" / "master.mp4").exists()


def test_place_scratch_never_replaces_other_bytes(tmp_path: Path) -> None:
    sha = _scratch_file(tmp_path / "scratch", "renders/master.mp4", DATA)
    place_derived(tmp_path / "prod", "renders/master.mp4", b"other")

    with pytest.raises(LibraryError, match="already holds other bytes"):
        place_scratch(tmp_path / "prod", tmp_path / "scratch", "renders/master.mp4", sha)


def test_place_scratch_refuses_a_file_whose_hash_changed(tmp_path: Path) -> None:
    _scratch_file(tmp_path / "scratch", "renders/master.mp4", DATA)

    with pytest.raises(LibraryIntegrityError, match="no longer has the hash"):
        place_scratch(tmp_path / "prod", tmp_path / "scratch", "renders/master.mp4", "0" * 64)
