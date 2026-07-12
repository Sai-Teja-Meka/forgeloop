"""Ports: the only doors through which kernel atoms reach the outside world.

Adapters live outside kernel/ (app/adapters, app/providers) and implement
these Protocols; atoms receive them as arguments and never construct them.
"""

import uuid
from collections.abc import Sequence
from typing import Protocol

from .types import Answer, Prompt, ProviderName, RetrievalFilters, ScoredChunk, Vector


class Embedder(Protocol):
    @property
    def dim(self) -> int: ...

    async def embed(self, texts: Sequence[str]) -> list[Vector]: ...


class VectorSearch(Protocol):
    async def search(
        self,
        workspace_id: uuid.UUID,
        query_vec: Vector,
        top_k: int,
        filters: RetrievalFilters,
    ) -> list[ScoredChunk]: ...


class ChatProvider(Protocol):
    @property
    def name(self) -> ProviderName: ...

    async def complete(
        self, prompt: Prompt, *, model: str, temperature: float, max_tokens: int
    ) -> Answer: ...
