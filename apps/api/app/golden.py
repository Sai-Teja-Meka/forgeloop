"""Golden set creation paths: manual, canonize-up, regression-down.

Every trace-derived path SNAPSHOTS what it needs (question, answer, cited
document ids) because traces are ephemeral — the retention sweep may delete
the source at any time, nulling source_trace_id without loss (CLAUDE.md
field notes).
"""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Chunk, Document, GoldenItem, Trace, TraceFeedback, Workspace


class GoldenSetError(Exception):
    """Base for golden-set domain failures."""


class AlreadyCanonizedError(GoldenSetError):
    """This trace has already been canonized into a golden item."""


class NotThumbsUpError(GoldenSetError):
    """Only traces with at least one thumbs-up rating can be canonized."""


async def cited_document_ids(session: AsyncSession, trace: Trace) -> list[str]:
    """The distinct documents the trace's citations resolve to, snapshotted as
    strings (JSONB-friendly). Chunks may be gone later; documents are the
    stable requirement for future answers."""
    chunk_ids = {uuid.UUID(c["chunk_id"]) for c in trace.citations}
    if not chunk_ids:
        return []
    rows = await session.execute(
        select(Chunk.document_id).where(Chunk.id.in_(chunk_ids)).distinct()
    )
    return sorted(str(document_id) for document_id in rows.scalars())


async def canonize_trace(
    session: AsyncSession,
    workspace: Workspace,
    trace: Trace,
    *,
    expected_facts: list[str] | None,
    canon: bool,
) -> GoldenItem:
    """Turn a thumbs-up trace into an active golden item.

    expected_facts defaults to the full trace answer — editable afterwards via
    PATCH when a human wants to distill it to sharper facts.
    """
    has_up = (
        await session.execute(
            select(TraceFeedback.trace_id).where(
                TraceFeedback.trace_id == trace.id, TraceFeedback.rating == "up"
            )
        )
    ).first() is not None
    if not has_up:
        raise NotThumbsUpError("only a trace with a thumbs-up rating can be canonized")
    duplicate = (
        await session.execute(
            select(GoldenItem.id).where(
                GoldenItem.source_trace_id == trace.id, GoldenItem.origin == "canonized_up"
            )
        )
    ).first() is not None
    if duplicate:
        raise AlreadyCanonizedError("this trace has already been canonized")
    item = GoldenItem(
        workspace_id=workspace.id,
        question=trace.raw_query,
        expected_facts=expected_facts if expected_facts is not None else [trace.answer],
        required_citation_doc_ids=await cited_document_ids(session, trace),
        forbidden_claims=[],
        origin="canonized_up",
        canon=canon,
        status="active",
        source_trace_id=trace.id,
    )
    session.add(item)
    await session.flush()
    return item


async def draft_regression(
    session: AsyncSession, trace: Trace, *, correction: str | None
) -> GoldenItem | None:
    """Auto-draft a regression golden item from a thumbs-down trace.

    Lands in the review queue (status=pending_review) for a human to confirm.
    The bad answer becomes a forbidden claim; a correction, when given,
    becomes the expected fact. At most one draft per trace — repeat
    thumbs-downs return None.
    """
    duplicate = (
        await session.execute(
            select(GoldenItem.id).where(
                GoldenItem.source_trace_id == trace.id,
                GoldenItem.origin == "regression_down",
            )
        )
    ).first() is not None
    if duplicate:
        return None
    item = GoldenItem(
        workspace_id=trace.workspace_id,
        question=trace.raw_query,
        expected_facts=[correction] if correction else [],
        required_citation_doc_ids=[],
        forbidden_claims=[trace.answer],
        origin="regression_down",
        canon=False,
        status="pending_review",
        source_trace_id=trace.id,
    )
    session.add(item)
    await session.flush()
    return item


async def missing_document_ids(
    session: AsyncSession, workspace_id: uuid.UUID, document_ids: list[uuid.UUID]
) -> list[str]:
    """Which of these ids are NOT documents of this workspace (for precise 422s)."""
    if not document_ids:
        return []
    rows = await session.execute(
        select(Document.id).where(
            Document.workspace_id == workspace_id, Document.id.in_(document_ids)
        )
    )
    found = set(rows.scalars())
    return sorted(str(d) for d in document_ids if d not in found)
