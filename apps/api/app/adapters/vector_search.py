"""pgvector-backed VectorSearch adapter — the ONLY place retrieval SQL lives."""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.kernel.types import RetrievalFilters, ScoredChunk, Vector
from app.models import Chunk


class PgVectorSearch:
    """Cosine-distance search over the chunks table, tenancy-scoped by row."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def search(
        self,
        workspace_id: uuid.UUID,
        query_vec: Vector,
        top_k: int,
        filters: RetrievalFilters,
    ) -> list[ScoredChunk]:
        distance = Chunk.embedding.cosine_distance(query_vec).label("distance")
        stmt = (
            select(Chunk, distance)
            .where(Chunk.workspace_id == workspace_id)
            .order_by(distance, Chunk.id)
            .limit(top_k)
        )
        if filters.document_ids is not None:
            stmt = stmt.where(Chunk.document_id.in_(filters.document_ids))
        rows = (await self._session.execute(stmt)).all()
        return [
            ScoredChunk(
                chunk_id=chunk.id,
                document_id=chunk.document_id,
                ord=chunk.ord,
                text=chunk.text,
                chunk_hash=chunk.chunk_hash,
                score=1.0 - distance_value,
            )
            for chunk, distance_value in rows
        ]
