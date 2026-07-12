"""PgVectorSearch against real pgvector: cosine ordering, tenancy, filters."""

import math
import uuid

import pytest

from app.adapters.vector_search import PgVectorSearch
from app.db import get_sessionmaker
from app.kernel.types import RetrievalFilters
from app.models import EMBEDDING_DIM, Chunk, Document, Organization, Workspace


def unit(*components: tuple[int, float]) -> list[float]:
    """A unit vector with the given (index, value) components."""
    vec = [0.0] * EMBEDDING_DIM
    for index, value in components:
        vec[index] = value
    norm = math.sqrt(sum(x * x for x in vec))
    return [x / norm for x in vec]


def _chunk(ws: uuid.UUID, doc: uuid.UUID, ord_: int, text: str, emb: list[float]) -> Chunk:
    return Chunk(
        workspace_id=ws,
        document_id=doc,
        ord=ord_,
        text=text,
        chunk_hash="0" * 64,
        embedding=emb,
    )


async def test_cosine_ordering_tenancy_and_filters() -> None:
    org_id = f"org_{uuid.uuid4().hex[:12]}"
    async with get_sessionmaker()() as session:
        # Two workspaces in one org; the second exists to prove tenancy scoping.
        ws = Workspace(org_id=org_id, name="mine", mode="docs_qa")
        other_ws = Workspace(org_id=org_id, name="theirs", mode="docs_qa")
        session.add(Organization(id=org_id))
        session.add_all([ws, other_ws])
        await session.flush()

        doc_a = Document(workspace_id=ws.id, filename="a.txt", kind="txt", blob_key="0" * 64)
        doc_b = Document(workspace_id=ws.id, filename="b.txt", kind="txt", blob_key="0" * 64)
        alien = Document(workspace_id=other_ws.id, filename="x.txt", kind="txt", blob_key="0" * 64)
        session.add_all([doc_a, doc_b, alien])
        await session.flush()

        query_vec = unit((0, 1.0))
        session.add_all(
            [
                # Known angles to the query: 0° (sim 1), 45° (sim ~0.707), 90° (sim 0).
                _chunk(ws.id, doc_a.id, 0, "exact match", unit((0, 1.0))),
                _chunk(ws.id, doc_b.id, 0, "diagonal", unit((0, 1.0), (1, 1.0))),
                _chunk(ws.id, doc_a.id, 1, "orthogonal", unit((1, 1.0))),
                # Same-org but different workspace: must never be returned.
                _chunk(other_ws.id, alien.id, 0, "alien exact", unit((0, 1.0))),
            ]
        )
        await session.flush()

        search = PgVectorSearch(session)

        # Ordering by true cosine similarity, scores = 1 - distance.
        rows = await search.search(ws.id, query_vec, 10, RetrievalFilters())
        assert [r.text for r in rows] == ["exact match", "diagonal", "orthogonal"]
        assert rows[0].score == pytest.approx(1.0, abs=1e-6)
        assert rows[1].score == pytest.approx(1 / math.sqrt(2), abs=1e-6)
        assert rows[2].score == pytest.approx(0.0, abs=1e-6)

        # top_k limits at the SQL level.
        assert len(await search.search(ws.id, query_vec, 1, RetrievalFilters())) == 1

        # document_ids filter.
        only_b = await search.search(
            ws.id, query_vec, 10, RetrievalFilters(document_ids=(doc_b.id,))
        )
        assert [r.text for r in only_b] == ["diagonal"]
        assert only_b[0].document_id == doc_b.id
        assert only_b[0].chunk_hash == "0" * 64
        # Session context exits without commit: nothing persists past the test.
