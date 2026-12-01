import errno
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from brstudio.errors import LibraryError
from brstudio.library import (
    PRODUCTION_SUBFOLDERS,
    create_numbered_folder,
    create_production_folder,
    folder_number,
    link_into,
    numbered_folder_name,
    safe_relative_path,
)


def test_create_numbered_folder_starts_at_0001(tmp_path: Path) -> None:
    folder = create_numbered_folder(tmp_path / "library", "what-if-earth-had-rings")

    assert folder == tmp_path / "library" / "0001-what-if-earth-had-rings"
    assert folder.is_dir()


def test_create_numbered_folder_takes_the_number_after_the_highest(tmp_path: Path) -> None:
    for name in ["0001-rings", "0007-moons", "_cache", "notes.txt", "12-short"]:
        (tmp_path / name).mkdir()

    folder = create_numbered_folder(tmp_path, "comets")

    assert folder.name == "0008-comets"


def test_create_numbered_folder_counts_across_slugs(tmp_path: Path) -> None:
    names = [create_numbered_folder(tmp_path, slug).name for slug in ["a", "b", "a"]]

    assert names == ["0001-a", "0002-b", "0003-a"]


@pytest.mark.parametrize("slug", ["", "Rings", "a b", "../up", "a/b", "-a", "a-", "a--b"])
def test_create_numbered_folder_rejects_a_bad_slug(tmp_path: Path, slug: str) -> None:
    with pytest.raises(LibraryError, match="slug"):
        create_numbered_folder(tmp_path, slug)


def test_create_numbered_folder_never_hands_out_a_number_twice(tmp_path: Path) -> None:
    slugs = [f"run-{i}" for i in range(16)]

    with ThreadPoolExecutor(max_workers=8) as pool:
        folders = list(pool.map(lambda slug: create_numbered_folder(tmp_path, slug), slugs))

    numbers = sorted(folder.name[:4] for folder in folders)
    assert numbers == [f"{n:04d}" for n in range(1, 17)]


def test_link_into_hard_links_the_file_under_its_new_name(tmp_path: Path) -> None:
    blob = tmp_path / "blobs" / "ab" / ("ab" * 32)
    blob.parent.mkdir(parents=True)
    blob.write_bytes(b"clip")

    linked = link_into(blob, tmp_path / "0001-demo" / "video" / "clip.mp4")

    assert linked.read_bytes() == b"clip"
    assert linked.stat().st_ino == blob.stat().st_ino


def test_link_into_copies_when_the_folder_is_on_another_disk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    blob = tmp_path / "blob"
    blob.write_bytes(b"clip")

    def cross_device(src: object, dst: object) -> None:
        raise OSError(errno.EXDEV, "Invalid cross-device link")

    monkeypatch.setattr(os, "link", cross_device)
    linked = link_into(blob, tmp_path / "out" / "clip.mp4")

    assert linked.read_bytes() == b"clip"
    assert linked.stat().st_ino != blob.stat().st_ino


def test_link_into_refuses_to_replace_a_file(tmp_path: Path) -> None:
    blob, target = tmp_path / "blob", tmp_path / "clip.mp4"
    blob.write_bytes(b"new")
    target.write_bytes(b"old")

    with pytest.raises(LibraryError, match="already exists"):
        link_into(blob, target)


def test_link_into_reports_a_failed_copy_as_a_library_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    blob = tmp_path / "blob"
    blob.write_bytes(b"clip")

    def no_space(src: object, dst: object) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(os, "link", no_space)

    with pytest.raises(LibraryError, match="No space left"):
        link_into(blob, tmp_path / "out" / "clip.mp4")


def test_create_numbered_folder_starts_at_least_at_the_number_given(tmp_path: Path) -> None:
    (tmp_path / "0002-rings").mkdir()

    folder = create_numbered_folder(tmp_path, "comets", at_least=9)

    assert folder.name == "0009-comets"


def test_create_numbered_folder_ignores_a_lower_at_least(tmp_path: Path) -> None:
    (tmp_path / "0004-rings").mkdir()

    folder = create_numbered_folder(tmp_path, "comets", at_least=2)

    assert folder.name == "0005-comets"


def test_create_production_folder_makes_every_subfolder(tmp_path: Path) -> None:
    folder = create_production_folder(tmp_path, "rings")

    assert folder.name == "0001-rings"
    assert sorted(p.name for p in folder.iterdir()) == sorted(PRODUCTION_SUBFOLDERS)


def test_folder_number_reads_the_number_from_the_name() -> None:
    assert folder_number(Path("library") / "0042-rings") == 42


def test_folder_number_refuses_an_unnumbered_folder() -> None:
    with pytest.raises(LibraryError, match="numbered"):
        folder_number(Path("rings"))


@pytest.mark.parametrize(("number", "name"), [(1, "0001-rings"), (12345, "12345-rings")])
def test_numbered_folder_name_pads_to_four_digits(number: int, name: str) -> None:
    assert numbered_folder_name(number, "rings") == name


@pytest.mark.parametrize("path", ["video/sh01.mp4", "script/script.v1.json", "a", "a_b/c-d.e"])
def test_safe_relative_path_accepts_a_path_inside_the_folder(path: str) -> None:
    assert str(safe_relative_path(path)) == path


@pytest.mark.parametrize(
    ("path", "problem"),
    [
        ("", "empty"),
        ("/etc/passwd", "absolute"),
        ("../secrets", r"\.\."),
        ("video/../../up", r"\.\."),
        ("video/..", r"\.\."),
        ("./video/a.mp4", "segment"),
        ("video//a.mp4", "segment"),
        ("video/.hidden", "segment"),
        ("video\\a.mp4", "segment"),
        ("video/a b.mp4", "segment"),
    ],
)
def test_safe_relative_path_rejects_traversal_and_odd_names(path: str, problem: str) -> None:
    with pytest.raises(LibraryError, match=problem):
        safe_relative_path(path)
