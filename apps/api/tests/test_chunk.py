"""chunk(): deterministic word-window chunking with stable sha256 hashes."""

import hashlib

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.kernel.chunk import chunk, chunk_hash
from app.kernel.types import Document

WORD = st.text(
    alphabet=st.characters(whitelist_categories=("Ll", "Lu", "Nd")), min_size=1, max_size=8
)


def doc(text: str) -> Document:
    return Document(filename="d.txt", kind="txt", text=text)


def test_hand_computed_windows() -> None:
    chunks = chunk(doc("w0 w1 w2 w3 w4 w5 w6 w7 w8 w9"), size=5, overlap=2)
    assert [c.text for c in chunks] == ["w0 w1 w2 w3 w4", "w3 w4 w5 w6 w7", "w6 w7 w8 w9"]
    assert [c.ord for c in chunks] == [0, 1, 2]


def test_short_document_yields_one_chunk() -> None:
    chunks = chunk(doc("only three words"), size=5, overlap=2)
    assert len(chunks) == 1
    assert chunks[0].text == "only three words"


def test_zero_overlap_windows_do_not_share_words() -> None:
    chunks = chunk(doc("w0 w1 w2 w3 w4 w5"), size=3, overlap=0)
    assert [c.text for c in chunks] == ["w0 w1 w2", "w3 w4 w5"]


def test_no_trailing_pure_suffix_window() -> None:
    # step=2: window [2:6] already reaches the end; a further [4:8] window
    # would be a pure suffix of it and must not be emitted.
    chunks = chunk(doc("w0 w1 w2 w3 w4 w5"), size=4, overlap=2)
    assert [c.text for c in chunks] == ["w0 w1 w2 w3", "w2 w3 w4 w5"]


@pytest.mark.parametrize(("size", "overlap"), [(0, 0), (5, 5), (5, 6), (5, -1)])
def test_rejects_bad_parameters(size: int, overlap: int) -> None:
    with pytest.raises(ValueError):
        chunk(doc("some words here"), size=size, overlap=overlap)


def test_whitespace_only_document_yields_no_chunks() -> None:
    assert chunk(doc(" "), size=5, overlap=0) == []


def test_hash_matches_the_recipe() -> None:
    expected = hashlib.sha256(b"forgeloop.chunk.v1\x00hello world").hexdigest()
    assert chunk_hash("hello world") == expected


@given(words=st.lists(WORD, min_size=1, max_size=80), size=st.integers(1, 20), data=st.data())
def test_chunking_properties(words: list[str], size: int, data: st.DataObject) -> None:
    overlap = data.draw(st.integers(0, size - 1))
    document = doc(" ".join(words))

    first = chunk(document, size=size, overlap=overlap)
    second = chunk(document, size=size, overlap=overlap)

    # Determinism: same input, same hashes.
    assert [c.hash for c in first] == [c.hash for c in second]
    # Ords are contiguous from 0.
    assert [c.ord for c in first] == list(range(len(first)))
    # No window exceeds `size` words.
    assert all(len(c.text.split()) <= size for c in first)
    # Every word is covered: de-overlapped concatenation restores the document.
    restored = list(first[0].text.split())
    for piece in first[1:]:
        restored.extend(piece.text.split()[overlap:])
    assert restored == words
    # Hashes match the recipe.
    assert all(c.hash == chunk_hash(c.text) for c in first)
