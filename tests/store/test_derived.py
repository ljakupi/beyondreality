from pathlib import Path

import pytest

from brstudio.errors import LibraryError
from brstudio.hashing import sha256_hex
from brstudio.store.derived import place_derived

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
