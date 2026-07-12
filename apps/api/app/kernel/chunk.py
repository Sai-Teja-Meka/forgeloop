"""chunk(): split a Document into overlapping word windows with stable hashes."""

import hashlib

from .types import Chunk, Document

# Version-stamps the recipe: changing ANY part of chunking or hashing must bump
# this prefix, or previously stored hashes would silently collide with new ones.
_HASH_PREFIX = b"forgeloop.chunk.v1\x00"


def chunk_hash(text: str) -> str:
    """Content-addressed chunk hash; `ord` is stored beside it, never hashed in."""
    return hashlib.sha256(_HASH_PREFIX + text.encode("utf-8")).hexdigest()


def chunk(document: Document, size: int, overlap: int) -> list[Chunk]:
    """Word-window chunking: windows of `size` words advancing by `size - overlap`.

    Deterministic by construction: `str.split()` collapses all whitespace, the
    windowing is pure arithmetic, and the hash is sha256 over UTF-8 bytes.
    """
    if size < 1:
        raise ValueError("size must be >= 1")
    if overlap < 0 or overlap >= size:
        raise ValueError("overlap must satisfy 0 <= overlap < size")

    words = document.text.split()
    if not words:
        return []

    step = size - overlap
    chunks: list[Chunk] = []
    start = 0
    while start < len(words):
        text = " ".join(words[start : start + size])
        chunks.append(Chunk(ord=len(chunks), text=text, hash=chunk_hash(text)))
        if start + size >= len(words):
            # This window reached the end; another would be a pure suffix of it.
            break
        start += step
    return chunks
