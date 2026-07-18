"""POST /workspaces/{workspace_id}/query — run the RAG pipeline for a workspace."""

import uuid
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field

from app.adapters.vector_search import PgVectorSearch
from app.billing.entitlements import Entitled, require_entitlement
from app.db import SessionDep
from app.deps import EmbedderDep, EnqueuerDep, ProviderFactoryDep
from app.harness.service import (
    HarnessVersionNotFoundError,
    apply_settings_overrides,
    load_active_harness,
)
from app.kernel import answer_question
from app.kernel.errors import ProviderError
from app.providers.factory import ProviderNotConfiguredError
from app.ratelimit import rate_limit
from app.tenancy import WorkspaceDep
from app.traces import draft_from_result, enqueue_trace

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
    # The harness version that produced this answer — response metadata so
    # every answer is attributable to an exact, immutable configuration.
    harness_version: int
    rewritten_query: str
    usage: UsageOut
    citations: list[CitationOut]
    chunks: list[RetrievedChunkOut]


@router.post("")
async def query_workspace(
    body: QueryIn,
    workspace: WorkspaceDep,
    session: SessionDep,
    embedder: EmbedderDep,
    provider_factory: ProviderFactoryDep,
    enqueuer: EnqueuerDep,
    background: BackgroundTasks,
    # Every answer records a trace, so the trace cap gates the query itself;
    # the token bucket rides the same request. Both resolve tenancy first.
    entitled: Annotated[Entitled, Depends(require_entitlement("record_trace"))],
    rate_limited: Annotated[None, Depends(rate_limit("query"))],
) -> QueryOut:
    try:
        active, harness_version = await load_active_harness(session, workspace)
    except HarnessVersionNotFoundError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    harness = apply_settings_overrides(active)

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

    # Fire-and-forget: runs AFTER the response is sent, so tracing can never
    # add latency or break an answer (failures log loudly in enqueue_trace).
    background.add_task(
        enqueue_trace,
        enqueuer,
        draft_from_result(workspace, harness, harness_version, body.question, result),
    )

    answer = result.cited.answer
    return QueryOut(
        answer=answer.text,
        provider=answer.provider,
        model=answer.model,
        harness_version=harness_version,
        rewritten_query=result.rewritten_query,
        usage=UsageOut.model_validate(answer.usage),
        citations=[CitationOut.model_validate(c) for c in result.cited.citations],
        chunks=[RetrievedChunkOut.model_validate(c) for c in result.chunks],
    )
