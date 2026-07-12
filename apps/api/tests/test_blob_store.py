"""LocalBlobStore: content-addressed, sharded, idempotent."""

import hashlib
from pathlib import Path

import pytest

from app.adapters.blob import LocalBlobStore


async def test_put_get_roundtrip(tmp_path: Path) -> None:
    store = LocalBlobStore(tmp_path)
    key = await store.put(b"hello blob")
    assert await store.get(key) == b"hello blob"


async def test_key_is_the_content_sha256(tmp_path: Path) -> None:
    store = LocalBlobStore(tmp_path)
    key = await store.put(b"addressed by content")
    assert key == hashlib.sha256(b"addressed by content").hexdigest()


async def test_same_bytes_same_key_idempotent(tmp_path: Path) -> None:
    store = LocalBlobStore(tmp_path)
    first = await store.put(b"twice")
    second = await store.put(b"twice")
    assert first == second
    assert await store.get(first) == b"twice"


async def test_layout_is_sharded_by_key_prefix(tmp_path: Path) -> None:
    store = LocalBlobStore(tmp_path)
    key = await store.put(b"sharded")
    assert (tmp_path / key[:2] / key).is_file()


async def test_missing_key_raises(tmp_path: Path) -> None:
    store = LocalBlobStore(tmp_path)
    with pytest.raises(FileNotFoundError):
        await store.get("0" * 64)
