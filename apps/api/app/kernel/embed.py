"""embed(): texts -> vectors through the Embedder port, shape-checked."""

from collections.abc import Sequence

from .errors import KernelError
from .ports import Embedder
from .types import Vector


async def embed(texts: Sequence[str], embedder: Embedder) -> list[Vector]:
    items = list(texts)
    if not items:
        return []
    vectors = await embedder.embed(items)
    if len(vectors) != len(items):
        raise KernelError(f"embedder returned {len(vectors)} vectors for {len(items)} texts")
    for index, vector in enumerate(vectors):
        if len(vector) != embedder.dim:
            raise KernelError(f"vector {index} has dim {len(vector)}, expected {embedder.dim}")
    return vectors
