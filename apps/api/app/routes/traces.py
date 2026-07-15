"""Trace reading and feedback.

List/detail are workspace-scoped and ride the tenancy wall. Feedback lives at
/traces/{trace_id}/feedback (the pack's shape): tenancy is enforced by joining
the trace to its workspace and requiring the caller's org — a foreign trace is
a 404, indistinguishable from a missing one.
"""

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import exists, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.auth import CurrentUserDep
from app.db import SessionDep
from app.golden import draft_regression
from app.models import FeedbackRating, Trace, TraceFeedback, Workspace
from app.tenancy import WorkspaceDep

router = APIRouter(tags=["traces"])


class FeedbackIn(BaseModel):
    rating: FeedbackRating
    correction: str | None = Field(default=None, max_length=2000)
    missed_source: str | None = Field(default=None, max_length=500)


class FeedbackOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    trace_id: uuid.UUID
    user_id: str
    rating: FeedbackRating
    correction: str | None
    missed_source: str | None
    updated_at: datetime


class TraceSummaryOut(BaseModel):
    id: uuid.UUID
    created_at: datetime
    harness_version: int
    mode: str
    raw_query: str
    provider: str
    model: str
    latency_ms: int
    cost_usd: float
    ratings: dict[FeedbackRating, int]


class TraceDetailOut(TraceSummaryOut):
    rewritten_query: str
    retrieved: list[dict[str, Any]]
    prompt_hash: str
    answer: str
    citations: list[dict[str, Any]]
    tokens_in: int
    tokens_out: int
    feedback: list[FeedbackOut]


async def _ratings_by_trace(
    session: SessionDep, trace_ids: list[uuid.UUID]
) -> dict[uuid.UUID, dict[FeedbackRating, int]]:
    counts: dict[uuid.UUID, dict[FeedbackRating, int]] = {
        trace_id: {"up": 0, "down": 0} for trace_id in trace_ids
    }
    if trace_ids:
        rows = await session.execute(
            select(TraceFeedback.trace_id, TraceFeedback.rating).where(
                TraceFeedback.trace_id.in_(trace_ids)
            )
        )
        for trace_id, rating in rows.all():
            if rating in ("up", "down"):
                counts[trace_id][rating] += 1
    return counts


def _summary(trace: Trace, ratings: dict[FeedbackRating, int]) -> TraceSummaryOut:
    return TraceSummaryOut(
        id=trace.id,
        created_at=trace.created_at,
        harness_version=trace.harness_version,
        mode=trace.mode,
        raw_query=trace.raw_query,
        provider=trace.provider,
        model=trace.model,
        latency_ms=trace.latency_ms,
        cost_usd=trace.cost_usd,
        ratings=ratings,
    )


@router.get("/workspaces/{workspace_id}/traces")
async def list_traces(
    workspace: WorkspaceDep,
    session: SessionDep,
    rating: FeedbackRating | None = None,
    harness_version: int | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[TraceSummaryOut]:
    """Newest first, filterable by feedback rating, harness version, and date."""
    stmt = (
        select(Trace)
        .where(Trace.workspace_id == workspace.id)
        .order_by(Trace.created_at.desc(), Trace.id)
        .limit(limit)
        .offset(offset)
    )
    if harness_version is not None:
        stmt = stmt.where(Trace.harness_version == harness_version)
    if since is not None:
        stmt = stmt.where(Trace.created_at >= since)
    if until is not None:
        stmt = stmt.where(Trace.created_at <= until)
    if rating is not None:
        stmt = stmt.where(
            exists().where(TraceFeedback.trace_id == Trace.id, TraceFeedback.rating == rating)
        )
    traces = list((await session.execute(stmt)).scalars().all())
    ratings = await _ratings_by_trace(session, [t.id for t in traces])
    return [_summary(t, ratings[t.id]) for t in traces]


@router.get("/workspaces/{workspace_id}/traces/{trace_id}")
async def get_trace(
    trace_id: uuid.UUID, workspace: WorkspaceDep, session: SessionDep
) -> TraceDetailOut:
    trace = (
        await session.execute(
            select(Trace).where(Trace.id == trace_id, Trace.workspace_id == workspace.id)
        )
    ).scalar_one_or_none()
    if trace is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Trace not found")
    feedback = list(
        (
            await session.execute(
                select(TraceFeedback)
                .where(TraceFeedback.trace_id == trace.id)
                .order_by(TraceFeedback.updated_at.desc())
            )
        )
        .scalars()
        .all()
    )
    ratings = (await _ratings_by_trace(session, [trace.id]))[trace.id]
    return TraceDetailOut(
        **_summary(trace, ratings).model_dump(),
        rewritten_query=trace.rewritten_query,
        retrieved=trace.retrieved,
        prompt_hash=trace.prompt_hash,
        answer=trace.answer,
        citations=trace.citations,
        tokens_in=trace.tokens_in,
        tokens_out=trace.tokens_out,
        feedback=[FeedbackOut.model_validate(f) for f in feedback],
    )


@router.post("/traces/{trace_id}/feedback")
async def give_feedback(
    trace_id: uuid.UUID, body: FeedbackIn, user: CurrentUserDep, session: SessionDep
) -> FeedbackOut:
    """Upsert: one feedback row per trace per user, latest submission wins.

    A thumbs-down additionally drafts a regression golden item into the
    review queue (once per trace) — the Prompt-6 regression_down path.
    """
    trace = (
        await session.execute(
            select(Trace)
            .join(Workspace, Trace.workspace_id == Workspace.id)
            .where(Trace.id == trace_id, Workspace.org_id == user.org_id)
        )
    ).scalar_one_or_none()
    if trace is None:
        # 404, never 403: foreign traces must be indistinguishable from
        # missing ones (same doctrine as require_workspace).
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Trace not found")

    stmt = (
        pg_insert(TraceFeedback)
        .values(
            trace_id=trace_id,
            user_id=user.user_id,
            rating=body.rating,
            correction=body.correction,
            missed_source=body.missed_source,
        )
        .on_conflict_do_update(
            index_elements=[TraceFeedback.trace_id, TraceFeedback.user_id],
            set_={
                "rating": body.rating,
                "correction": body.correction,
                "missed_source": body.missed_source,
                "updated_at": func.now(),
            },
        )
    )
    await session.execute(stmt)
    await session.flush()
    if body.rating == "down":
        await draft_regression(session, trace, correction=body.correction)
    row = (
        await session.execute(
            select(TraceFeedback).where(
                TraceFeedback.trace_id == trace_id,
                TraceFeedback.user_id == user.user_id,
            )
        )
    ).scalar_one()
    return FeedbackOut.model_validate(row)
