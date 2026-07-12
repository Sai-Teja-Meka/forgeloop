"""fastembed-backed Embedder adapter (BAAI/bge-small-en-v1.5, 384 dims)."""

from collections.abc import Sequence
from functools import lru_cache

import anyio
from fastembed import TextEmbedding

from app.kernel.types import Vector
from app.models import EMBEDDING_DIM

MODEL_NAME = "BAAI/bge-small-en-v1.5"


@lru_cache(maxsize=1)
def _model() -> TextEmbedding:
    # Downloads ~130 MB of ONNX weights on first use, then cached per process.
    return TextEmbedding(model_name=MODEL_NAME)


class FastembedEmbedder:
    @property
    def dim(self) -> int:
        return EMBEDDING_DIM

    async def embed(self, texts: Sequence[str]) -> list[Vector]:
        items = list(texts)
        if not items:
            return []
        # fastembed is sync and CPU-bound; keep it off the event loop.
        return await anyio.to_thread.run_sync(self._embed_sync, items)

    @staticmethod
    def _embed_sync(texts: list[str]) -> list[Vector]:
        return [vector.tolist() for vector in _model().embed(texts)]
