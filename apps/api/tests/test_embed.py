"""embed(): delegates to the Embedder port and validates the result shape."""

from collections.abc import Sequence

import pytest

from app.kernel.embed import embed
from app.kernel.errors import KernelError
from app.kernel.types import Vector
from tests.fakes import FakeEmbedder


class WrongCountEmbedder:
    dim = 4

    async def embed(self, texts: Sequence[str]) -> list[Vector]:
        return [[0.0] * 4]  # always one vector, whatever was asked


class WrongDimEmbedder:
    dim = 4

    async def embed(self, texts: Sequence[str]) -> list[Vector]:
        return [[0.0] * 3 for _ in texts]


async def test_embeds_each_text_deterministically() -> None:
    embedder = FakeEmbedder()
    vectors = await embed(["alpha", "beta", "alpha"], embedder)
    assert len(vectors) == 3
    assert all(len(v) == embedder.dim for v in vectors)
    assert vectors[0] == vectors[2]  # equal texts embed identically
    assert vectors[0] != vectors[1]


async def test_empty_input_returns_empty_list() -> None:
    assert await embed([], FakeEmbedder()) == []


async def test_count_mismatch_raises() -> None:
    with pytest.raises(KernelError, match="1 vectors for 2 texts"):
        await embed(["a", "b"], WrongCountEmbedder())


async def test_dimension_mismatch_raises() -> None:
    with pytest.raises(KernelError, match="dim 3"):
        await embed(["a"], WrongDimEmbedder())
