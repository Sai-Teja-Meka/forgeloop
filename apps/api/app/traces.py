"""The trace ledger: async post-response writes plus retention cleanup.

Traces replace guesswork with evidence for the future self-improvement loop.
Writing is strictly fire-and-forget: the query route builds a TraceDraft,
a background task enqueues it into arq AFTER the answer is sent, and any
failure on that path logs loudly and is swallowed — a trace may be lost,
a user answer never. Traces reference chunk ids; document text stays out.
"""

import hashlib
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import structlog
from pydantic import BaseModel, Field
from sqlalchemy import CursorResult, delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_sessionmaker
from app.kernel import build_prompt
from app.kernel.types import Harness, Prompt, QueryResult
from app.models import Trace, Workspace
from app.queue import Enqueuer
from app.settings import get_settings

log = structlog.get_logger()


def prompt_fingerprint(prompt: Prompt) -> str:
    """The canonical prompt hash stored on traces. The arena recomputes it
    through build_prompt to prove an incumbent replay reproduced the traced
    prompt exactly (replay fidelity)."""
    return hashlib.sha256(f"{prompt.system}\0{prompt.user}".encode()).hexdigest()


class RetrievedRef(BaseModel, frozen=True):
    """A retrieval hit by reference: id and score, never text."""

    chunk_id: uuid.UUID
    score: float


class CitationRef(BaseModel, frozen=True):
    marker: int
    chunk_id: uuid.UUID
    claim: str


class TraceDraft(BaseModel, frozen=True):
    """The wire format between the API process and the arq trace writer."""

    # The originating request's correlation id, so a trace written on the
    # worker can be tied back to the query that produced it across processes.
    request_id: str | None = None
    workspace_id: uuid.UUID
    harness_version: int
    mode: str
    raw_query: str
    rewritten_query: str
    retrieved: tuple[RetrievedRef, ...]
    prompt_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    answer: str
    citations: tuple[CitationRef, ...]
    provider: str
    model: str
    tokens_in: int = Field(ge=0)
    tokens_out: int = Field(ge=0)
    cost_usd: float = Field(ge=0.0)
    latency_ms: int = Field(ge=0)


def draft_from_result(
    workspace: Workspace,
    harness: Harness,
    harness_version: int,
    question: str,
    result: QueryResult,
) -> TraceDraft:
    """Assemble the full pipeline record. build_prompt is pure, so recomputing
    it from the result's own inputs reproduces the exact prompt that ran."""
    from app.obs import current_request_id

    prompt = build_prompt(harness, result.rewritten_query, result.chunks)
    answer = result.cited.answer
    return TraceDraft(
        request_id=current_request_id(),
        workspace_id=workspace.id,
        harness_version=harness_version,
        mode=workspace.mode,
        raw_query=question,
        rewritten_query=result.rewritten_query,
        retrieved=tuple(
            RetrievedRef(chunk_id=c.chunk_id, score=c.score) for c in result.chunks
        ),
        prompt_hash=prompt_fingerprint(prompt),
        answer=answer.text,
        citations=tuple(
            CitationRef(marker=c.marker, chunk_id=c.chunk_id, claim=c.claim)
            for c in result.cited.citations
        ),
        provider=answer.provider,
        model=answer.model,
        tokens_in=answer.usage.input_tokens,
        tokens_out=answer.usage.output_tokens,
        cost_usd=answer.usage.cost_usd,
        latency_ms=answer.usage.latency_ms,
    )


async def enqueue_trace(enqueuer: Enqueuer, draft: TraceDraft) -> None:
    """Background task body: failures log loudly and never propagate.

    A failed enqueue is a LOST trace — counted, not just logged. A starving
    miner (all its fuel dropped on the floor) is otherwise indistinguishable
    from a healthy workspace with nothing to improve (rider 2)."""
    try:
        await enqueuer.enqueue("write_trace", draft.model_dump_json())
    except Exception as exc:
        from app.obs import COUNTER_TRACES_LOST, incr_counter

        await incr_counter(COUNTER_TRACES_LOST)
        log.error(
            "trace.enqueue_failed",
            workspace_id=str(draft.workspace_id),
            harness_version=draft.harness_version,
            error=str(exc),
        )


async def run_write_trace(draft: TraceDraft, session: AsyncSession) -> uuid.UUID:
    # Metering rides the write: the org's counter moves with the row, in the
    # same transaction, keyed to the org's current billing period.
    from app.billing.entitlements import increment_usage

    org_id = (
        await session.execute(
            select(Workspace.org_id).where(Workspace.id == draft.workspace_id)
        )
    ).scalar_one()
    await increment_usage(session, org_id, "traces")
    row = Trace(
        workspace_id=draft.workspace_id,
        harness_version=draft.harness_version,
        mode=draft.mode,
        raw_query=draft.raw_query,
        rewritten_query=draft.rewritten_query,
        retrieved=[
            {"chunk_id": str(r.chunk_id), "score": r.score} for r in draft.retrieved
        ],
        prompt_hash=draft.prompt_hash,
        answer=draft.answer,
        citations=[
            {"marker": c.marker, "chunk_id": str(c.chunk_id), "claim": c.claim}
            for c in draft.citations
        ],
        provider=draft.provider,
        model=draft.model,
        tokens_in=draft.tokens_in,
        tokens_out=draft.tokens_out,
        cost_usd=draft.cost_usd,
        latency_ms=draft.latency_ms,
    )
    session.add(row)
    await session.commit()
    from app.obs import COUNTER_TRACES_WRITTEN, incr_counter

    await incr_counter(COUNTER_TRACES_WRITTEN)
    log.info("trace.written", trace_id=str(row.id), workspace_id=str(row.workspace_id))
    return row.id


async def write_trace(ctx: dict[str, Any], draft_json: str) -> str:
    """arq task: persist one trace. A write that raises is a LOST trace —
    counted here (the worker-side failure site) as well as at enqueue."""
    from app.obs import COUNTER_TRACES_LOST, bind_request_id, incr_counter

    try:
        draft = TraceDraft.model_validate_json(draft_json)
        # Re-bind the originating request id so worker logs correlate with the
        # query that produced this trace across the process boundary.
        if draft.request_id:
            bind_request_id(draft.request_id)
        async with get_sessionmaker()() as session:
            trace_id = await run_write_trace(draft, session)
    except Exception:
        await incr_counter(COUNTER_TRACES_LOST)
        raise
    return str(trace_id)


async def run_cleanup_traces(
    session: AsyncSession, *, now: datetime, ttl_days: int
) -> int:
    """Delete traces older than the TTL; returns how many were removed."""
    cutoff = now - timedelta(days=ttl_days)
    result = await session.execute(delete(Trace).where(Trace.created_at < cutoff))
    await session.commit()
    # DELETE always yields a CursorResult; Result[Any] is just the wider
    # signature of AsyncSession.execute.
    return int(cast(CursorResult[Any], result).rowcount or 0)


async def cleanup_traces(ctx: dict[str, Any]) -> str:
    """arq daily cron: enforce FORGELOOP_TRACE_TTL_DAYS retention."""
    ttl_days = get_settings().trace_ttl_days
    async with get_sessionmaker()() as session:
        deleted = await run_cleanup_traces(
            session, now=datetime.now(UTC), ttl_days=ttl_days
        )
    log.info("traces.cleanup", deleted=deleted, ttl_days=ttl_days)
    return f"deleted {deleted}"
