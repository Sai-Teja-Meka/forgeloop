"""POST /workspaces/{workspace_id}/query — run the RAG pipeline for a workspace."""

import uuid

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field

from app.adapters.vector_search import PgVectorSearch
from app.db import SessionDep
from app.deps import EmbedderDep, ProviderFactoryDep
from app.kernel import answer_question
from app.kernel.errors import ProviderError
from app.kernel.types import Harness
from app.modes import UnknownModeError, load_mode
from app.providers.factory import ProviderNotConfiguredError
from app.settings import get_settings
from app.tenancy import WorkspaceDep

router = APIRouter(prefix="/workspaces/{workspace_id}/query", tags=["query"])


class QueryIn(BaseModel):
    question: str = Field(min_length=1, max_length=2000)


class UsageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    input_tokens: int
    output_tokens: int
    cost_usd: float
    latency_ms: int


class CitationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    marker: int
    chunk_id: uuid.UUID
    claim: str


class RetrievedChunkOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    chunk_id: uuid.UUID
    document_id: uuid.UUID
    ord: int
    score: float
    text: str


class QueryOut(BaseModel):
    answer: str
    provider: str
    model: str
    rewritten_query: str
    usage: UsageOut
    citations: list[CitationOut]
    chunks: list[RetrievedChunkOut]


def _effective_harness(mode: str) -> Harness:
    """The workspace's mode template, with optional global provider overrides."""
    harness = load_mode(mode)
    settings = get_settings()
    updates: dict[str, str] = {}
    if settings.llm_provider is not None:
        updates["provider"] = settings.llm_provider
    if settings.llm_model is not None:
        updates["model"] = settings.llm_model
    if not updates:
        return harness
    return harness.model_copy(
        update={"generation": harness.generation.model_copy(update=updates)}
    )


@router.post("")
async def query_workspace(
    body: QueryIn,
    workspace: WorkspaceDep,
    session: SessionDep,
    embedder: EmbedderDep,
    provider_factory: ProviderFactoryDep,
) -> QueryOut:
    try:
        harness = _effective_harness(workspace.mode)
    except UnknownModeError as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"workspace mode {workspace.mode!r} has no template",
        ) from exc

    try:
        provider = provider_factory(harness.generation.provider)
    except ProviderNotConfiguredError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc

    try:
        result = await answer_question(
            body.question,
            workspace.id,
            harness,
            embedder=embedder,
            search=PgVectorSearch(session),
            provider=provider,
        )
    except ProviderError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    answer = result.cited.answer
    return QueryOut(
        answer=answer.text,
        provider=answer.provider,
        model=answer.model,
        rewritten_query=result.rewritten_query,
        usage=UsageOut.model_validate(answer.usage),
        citations=[CitationOut.model_validate(c) for c in result.cited.citations],
        chunks=[RetrievedChunkOut.model_validate(c) for c in result.chunks],
    )
