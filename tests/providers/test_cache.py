import hashlib
import os
from pathlib import Path
from typing import Any

import pytest

from brstudio.errors import CacheError
from brstudio.providers.cache import ResponseCache

HASH = "1" * 64
RESPONSE = {"id": "job-42", "output": {"url": "https://example.com/x.mp4"}, "usage": [1, 2]}


def _files(root: Path) -> list[Path]:
    return sorted(p for p in root.rglob("*") if p.is_file())


@pytest.fixture
def cache(tmp_path: Path) -> ResponseCache:
    return ResponseCache(tmp_path / "_cache")


# --- JSON responses -------------------------------------------------------------------


def test_cache_round_trips_a_json_response(cache: ResponseCache) -> None:
    cache.put_json(HASH, RESPONSE)

    assert cache.get_json(HASH) == RESPONSE


def test_cache_misses_an_unknown_request(cache: ResponseCache) -> None:
    assert cache.get_json(HASH) is None


def test_cache_files_responses_by_hash_prefix(cache: ResponseCache) -> None:
    cache.put_json(HASH, RESPONSE)

    assert _files(cache.root) == [cache.root / "responses" / "11" / f"{HASH}.json"]


def test_cache_replaces_an_entry_written_again(cache: ResponseCache) -> None:
    cache.put_json(HASH, RESPONSE)
    cache.put_json(HASH, {"id": "job-43"})

    assert cache.get_json(HASH) == {"id": "job-43"}


def test_cache_failed_rename_leaves_no_entry_and_no_temp_file(
    cache: ResponseCache, monkeypatch: pytest.MonkeyPatch
) -> None:
    def crash(src: object, dst: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", crash)

    with pytest.raises(OSError, match="disk full"):
        cache.put_json(HASH, RESPONSE)

    monkeypatch.undo()
    assert cache.get_json(HASH) is None
    assert _files(cache.root) == []


def test_cache_failed_flush_leaves_the_previous_entry_intact(
    cache: ResponseCache, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache.put_json(HASH, RESPONSE)

    def crash(fd: int) -> None:
        raise OSError("I/O error")

    monkeypatch.setattr(os, "fsync", crash)

    with pytest.raises(OSError, match="I/O error"):
        cache.put_json(HASH, {"id": "half-written"})

    monkeypatch.undo()
    assert cache.get_json(HASH) == RESPONSE
    assert len(_files(cache.root)) == 1


def test_cache_never_reads_a_temp_file_left_by_a_crash(cache: ResponseCache) -> None:
    shard = cache.root / "responses" / "11"
    shard.mkdir(parents=True)
    (shard / f".tmp-{HASH}.json-crash").write_text('{"id": "jo', encoding="utf-8")

    assert cache.get_json(HASH) is None
    cache.put_json(HASH, RESPONSE)
    assert cache.get_json(HASH) == RESPONSE


@pytest.mark.parametrize("content", [b"{not json", b"\xff\xfe"], ids=["bad-json", "bad-utf8"])
def test_cache_reports_a_corrupt_entry_instead_of_missing_it(
    cache: ResponseCache, content: bytes
) -> None:
    path = cache.root / "responses" / "11" / f"{HASH}.json"
    path.parent.mkdir(parents=True)
    path.write_bytes(content)

    with pytest.raises(CacheError, match="corrupt"):
        cache.get_json(HASH)


@pytest.mark.parametrize("key", ["../" + "1" * 61, "A" * 64, "1" * 63, ""])
def test_cache_rejects_a_key_that_is_not_a_sha256(cache: ResponseCache, key: str) -> None:
    with pytest.raises(CacheError, match="not a SHA-256"):
        cache.get_json(key)


def test_cache_rejects_a_response_json_cannot_hold(cache: ResponseCache) -> None:
    with pytest.raises(TypeError):
        cache.put_json(HASH, {"when": object()})

    assert _files(cache.root) == []


# --- Media blobs ----------------------------------------------------------------------


def test_cache_stores_a_blob_under_its_own_hash(cache: ResponseCache) -> None:
    data = b"\x00fake mp4 bytes"

    digest = cache.put_blob(data)

    assert digest == hashlib.sha256(data).hexdigest()
    path = cache.blob_path(digest)
    assert path == cache.root / "blobs" / digest[:2] / digest
    assert path.read_bytes() == data


def test_cache_copies_a_file_into_the_blob_store(cache: ResponseCache, tmp_path: Path) -> None:
    source = tmp_path / "download.part"
    data = os.urandom(300_000)
    source.write_bytes(data)

    digest = cache.put_blob_file(source)

    assert digest == hashlib.sha256(data).hexdigest()
    path = cache.blob_path(digest)
    assert path is not None
    assert path.read_bytes() == data
    assert source.read_bytes() == data  # the source is copied, not moved


def test_cache_stores_identical_blobs_once(cache: ResponseCache) -> None:
    first = cache.put_blob(b"same")
    second = cache.put_blob(b"same")

    assert first == second
    assert len(_files(cache.root)) == 1


def test_cache_misses_an_unknown_blob(cache: ResponseCache) -> None:
    assert cache.blob_path("2" * 64) is None


def test_cache_failed_blob_copy_leaves_nothing_readable(
    cache: ResponseCache, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "download.part"
    source.write_bytes(b"x" * 10_000)

    def crash(fd: int) -> None:
        raise OSError("I/O error")

    monkeypatch.setattr(os, "fsync", crash)

    with pytest.raises(OSError, match="I/O error"):
        cache.put_blob_file(source)

    monkeypatch.undo()
    assert cache.blob_path(hashlib.sha256(b"x" * 10_000).hexdigest()) is None
    assert _files(cache.root) == []


def test_cache_verifies_a_blob_on_request(cache: ResponseCache) -> None:
    digest = cache.put_blob(b"original")
    path = cache.blob_path(digest)
    assert path is not None
    _tamper(path)

    assert cache.blob_path(digest) == path  # a plain lookup trusts the name
    with pytest.raises(CacheError, match="no longer matches its hash"):
        cache.blob_path(digest, verify=True)


def test_cache_storing_a_blob_again_repairs_a_damaged_copy(cache: ResponseCache) -> None:
    digest = cache.put_blob(b"original")
    path = cache.blob_path(digest)
    assert path is not None
    _tamper(path)

    assert cache.put_blob(b"original") == digest
    assert cache.blob_path(digest, verify=True) == path


def test_cache_copying_a_file_again_repairs_a_damaged_copy(
    cache: ResponseCache, tmp_path: Path
) -> None:
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"original")
    digest = cache.put_blob_file(source)
    path = cache.blob_path(digest)
    assert path is not None
    _tamper(path)

    cache.put_blob_file(source)

    assert cache.blob_path(digest, verify=True) == path


def test_cache_files_a_changing_source_under_the_hash_of_what_it_stored(
    cache: ResponseCache, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A download still being written: each time the file is opened it has grown.
    source = tmp_path / "download.part"
    source.write_bytes(b"first part")
    real_open = Path.open
    opened = 0

    def growing_open(self: Path, mode: str = "r", *args: Any, **kwargs: Any) -> Any:
        nonlocal opened
        if self == source and "r" in mode:
            opened += 1
            with real_open(self, "ab") as writer:
                writer.write(b" and more" * opened)
        return real_open(self, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", growing_open)

    digest = cache.put_blob_file(source)

    monkeypatch.undo()
    assert cache.blob_path(digest, verify=True) is not None


def test_cache_storing_a_file_again_keeps_the_intact_blob_in_place(
    cache: ResponseCache, tmp_path: Path
) -> None:
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"clip bytes")
    digest = cache.put_blob_file(source)
    path = cache.blob_path(digest)
    assert path is not None
    inode = path.stat().st_ino

    cache.put_blob_file(source)

    assert path.stat().st_ino == inode  # hard links to the blob stay shared


def test_cache_storing_bytes_again_keeps_the_intact_blob_in_place(cache: ResponseCache) -> None:
    digest = cache.put_blob(b"same")
    path = cache.blob_path(digest)
    assert path is not None
    inode = path.stat().st_ino

    cache.put_blob(b"same")

    assert path.stat().st_ino == inode


def _tamper(path: Path) -> None:
    """Damage a blob the way a bad disk (or a forced write) would; blobs are read-only."""
    path.chmod(0o644)
    path.write_bytes(b"tampered")


def test_cache_blobs_are_read_only(cache: ResponseCache, tmp_path: Path) -> None:
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"clip")
    paths = [
        cache.blob_path(cache.put_blob(b"bytes")),
        cache.blob_path(cache.put_blob_file(source)),
    ]

    for path in paths:
        assert path is not None
        with pytest.raises(PermissionError):
            path.write_bytes(b"edited in place")
