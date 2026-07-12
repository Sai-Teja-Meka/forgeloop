"""Blob storage: the BlobStore Protocol and its local-filesystem implementation.

Content-addressed (key = sha256 of the bytes), so writes are idempotent and a
re-uploaded file lands on the same key. S3/GCS adapters can implement the same
Protocol later without touching callers.
"""

import hashlib
from pathlib import Path
from typing import Protocol

import anyio


class BlobStore(Protocol):
    async def put(self, data: bytes) -> str: ...

    async def get(self, key: str) -> bytes: ...


class LocalBlobStore:
    """Sharded local store: <root>/<key[:2]>/<key>."""

    def __init__(self, root: Path) -> None:
        self._root = root

    async def put(self, data: bytes) -> str:
        key = hashlib.sha256(data).hexdigest()
        await anyio.to_thread.run_sync(self._write, self._path(key), data)
        return key

    async def get(self, key: str) -> bytes:
        return await anyio.to_thread.run_sync(self._path(key).read_bytes)

    def _path(self, key: str) -> Path:
        return self._root / key[:2] / key

    @staticmethod
    def _write(path: Path, data: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
