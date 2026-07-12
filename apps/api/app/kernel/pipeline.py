"""answer_question(): the composed RAG pipeline over injected ports.

rewrite -> embed -> retrieve -> build_prompt -> generate -> cite. Callers
(the query route today, the sealed evaluator in later prompts) supply the
ports; the composition itself never changes per caller.
"""

import uuid

from .build_prompt import build_prompt
from .cite import cite
from .embed import embed
from .generate import generate
from .ports import ChatProvider, Embedder, VectorSearch
from .retrieve import retrieve
from .rewrite_query import rewrite_query
from .types import Harness, QueryResult, RetrievalFilters


async def answer_question(
    question: str,
    workspace_id: uuid.UUID,
    harness: Harness,
    *,
    embedder: Embedder,
    search: VectorSearch,
    provider: ChatProvider,
    filters: RetrievalFilters | None = None,
) -> QueryResult:
    rewritten = rewrite_query(question, harness)
    [query_vec] = await embed([rewritten], embedder)
    chunks = await retrieve(
        workspace_id,
        query_vec,
        harness.retrieval.top_k,
        filters if filters is not None else RetrievalFilters(),
        search,
    )
    prompt = build_prompt(harness, rewritten, chunks)
    answer = await generate(provider, prompt, harness.generation)
    return QueryResult(
        cited=cite(answer, chunks),
        chunks=tuple(chunks),
        rewritten_query=rewritten,
    )
