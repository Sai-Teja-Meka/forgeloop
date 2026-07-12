"""retrieve(): nearest chunks for a query vector through the VectorSearch port.

The port is trusted for WHAT it returns (rows already scoped to the workspace)
but not for HOW it orders them: results are re-sorted score-desc with a
deterministic tie-break and truncated, so every adapter behaves identically.
"""

import uuid

from .ports import VectorSearch
from .types import RetrievalFilters, ScoredChunk, Vector


async def retrieve(
    workspace_id: uuid.UUID,
    query_vec: Vector,
    top_k: int,
    filters: RetrievalFilters,
    search: VectorSearch,
) -> list[ScoredChunk]:
    if top_k < 1:
        raise ValueError("top_k must be >= 1")
    if not query_vec:
        raise ValueError("query_vec must be non-empty")
    rows = await search.search(workspace_id, query_vec, top_k, filters)
    rows.sort(key=lambda c: (-c.score, str(c.chunk_id)))
    return rows[:top_k]
