"""Golden evaluation set: manual CRUD, canonize-up, and the review queue.

All paths carry {workspace_id}, so the tenancy wall auto-probes every route
here. The regression-down creation path lives in the feedback route (it fires
on thumbs-down), not here.
"""

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.db import SessionDep
from app.golden import (
    AlreadyCanonizedError,
    NotThumbsUpError,
    canonize_trace,
    missing_document_ids,
)
from app.models import GoldenItem, GoldenOrigin, GoldenStatus, Trace
from app.tenancy import WorkspaceDep

router = APIRouter(prefix="/workspaces/{workspace_id}", tags=["golden"])

Fact = Annotated[str, Field(min_length=1, max_length=500)]


class GoldenItemIn(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    expected_facts: list[Fact] = Field(default=[], max_length=50)
    required_citation_doc_ids: list[uuid.UUID] = Field(default=[], max_length=20)
    forbidden_claims: list[Fact] = Field(default=[], max_length=50)
    canon: bool = False


class GoldenItemPatch(BaseModel):
    """PATCH semantics: only provided fields change."""

    question: str | None = Field(default=None, min_length=1, max_length=2000)
    expected_facts: list[Fact] | None = Field(default=None, max_length=50)
    required_citation_doc_ids: list[uuid.UUID] | None = Field(default=None, max_length=20)
    forbidden_claims: list[Fact] | None = Field(default=None, max_length=50)
    canon: bool | None = None


class CanonizeIn(BaseModel):
    """Canonize a thumbs-up trace. Facts default to the trace's full answer."""

    expected_facts: list[Fact] | None = Field(default=None, max_length=50)
    canon: bool = True


class GoldenItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    question: str
    expected_facts: list[str]
    required_citation_doc_ids: list[uuid.UUID]
    forbidden_claims: list[str]
    origin: GoldenOrigin
    canon: bool
    status: GoldenStatus
    source_trace_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


async def _get_item(session: SessionDep, workspace_id: uuid.UUID, item_id: uuid.UUID) -> GoldenItem:
    item = (
        await session.execute(
            select(GoldenItem).where(
                GoldenItem.id == item_id, GoldenItem.workspace_id == workspace_id
            )
        )
    ).scalar_one_or_none()
    if item is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Golden item not found")
    return item


async def _require_workspace_documents(
    session: SessionDep, workspace_id: uuid.UUID, document_ids: list[uuid.UUID]
) -> None:
    missing = await missing_document_ids(session, workspace_id, document_ids)
    if missing:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"required_citation_doc_ids not in this workspace: {missing}",
        )


@router.get("/golden-items")
async def list_golden_items(
    workspace: WorkspaceDep,
    session: SessionDep,
    status_filter: Annotated[GoldenStatus | None, Query(alias="status")] = None,
    origin: GoldenOrigin | None = None,
) -> list[GoldenItemOut]:
    """Newest first. status=pending_review is the review queue."""
    stmt = (
        select(GoldenItem)
        .where(GoldenItem.workspace_id == workspace.id)
        .order_by(GoldenItem.created_at.desc(), GoldenItem.id)
    )
    if status_filter is not None:
        stmt = stmt.where(GoldenItem.status == status_filter)
    if origin is not None:
        stmt = stmt.where(GoldenItem.origin == origin)
    items = (await session.execute(stmt)).scalars().all()
    return [GoldenItemOut.model_validate(item) for item in items]


@router.post("/golden-items", status_code=status.HTTP_201_CREATED)
async def create_golden_item(
    body: GoldenItemIn, workspace: WorkspaceDep, session: SessionDep
) -> GoldenItemOut:
    await _require_workspace_documents(session, workspace.id, body.required_citation_doc_ids)
    item = GoldenItem(
        workspace_id=workspace.id,
        question=body.question,
        expected_facts=body.expected_facts,
        required_citation_doc_ids=[str(d) for d in body.required_citation_doc_ids],
        forbidden_claims=body.forbidden_claims,
        origin="manual",
        canon=body.canon,
        status="active",
        source_trace_id=None,
    )
    session.add(item)
    await session.flush()
    return GoldenItemOut.model_validate(item)


async def _apply_patch(
    session: SessionDep, workspace_id: uuid.UUID, item: GoldenItem, body: GoldenItemPatch
) -> None:
    if body.question is not None:
        item.question = body.question
    if body.expected_facts is not None:
        item.expected_facts = body.expected_facts
    if body.required_citation_doc_ids is not None:
        await _require_workspace_documents(session, workspace_id, body.required_citation_doc_ids)
        item.required_citation_doc_ids = [str(d) for d in body.required_citation_doc_ids]
    if body.forbidden_claims is not None:
        item.forbidden_claims = body.forbidden_claims
    if body.canon is not None:
        item.canon = body.canon


@router.patch("/golden-items/{item_id}")
async def update_golden_item(
    item_id: uuid.UUID, body: GoldenItemPatch, workspace: WorkspaceDep, session: SessionDep
) -> GoldenItemOut:
    item = await _get_item(session, workspace.id, item_id)
    await _apply_patch(session, workspace.id, item, body)
    await session.flush()
    # onupdate=func.now() runs server-side; refresh so updated_at is loaded
    # eagerly (async sessions cannot lazy-load expired attributes).
    await session.refresh(item)
    return GoldenItemOut.model_validate(item)


@router.delete("/golden-items/{item_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_golden_item(
    item_id: uuid.UUID, workspace: WorkspaceDep, session: SessionDep
) -> None:
    item = await _get_item(session, workspace.id, item_id)
    await session.delete(item)
    await session.flush()


@router.post("/golden-items/{item_id}/confirm")
async def confirm_golden_item(
    item_id: uuid.UUID, body: GoldenItemPatch, workspace: WorkspaceDep, session: SessionDep
) -> GoldenItemOut:
    """Human review of an auto-drafted regression item: apply edits, activate."""
    item = await _get_item(session, workspace.id, item_id)
    if item.status != "pending_review":
        raise HTTPException(
            status.HTTP_409_CONFLICT, detail="Only a pending_review item can be confirmed"
        )
    await _apply_patch(session, workspace.id, item, body)
    item.status = "active"
    await session.flush()
    await session.refresh(item)
    return GoldenItemOut.model_validate(item)


@router.post("/traces/{trace_id}/canonize", status_code=status.HTTP_201_CREATED)
async def canonize(
    trace_id: uuid.UUID, body: CanonizeIn, workspace: WorkspaceDep, session: SessionDep
) -> GoldenItemOut:
    """Snapshot a thumbs-up trace into an active golden item."""
    trace = (
        await session.execute(
            select(Trace).where(Trace.id == trace_id, Trace.workspace_id == workspace.id)
        )
    ).scalar_one_or_none()
    if trace is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Trace not found")
    try:
        item = await canonize_trace(
            session, workspace, trace, expected_facts=body.expected_facts, canon=body.canon
        )
    except NotThumbsUpError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    except AlreadyCanonizedError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return GoldenItemOut.model_validate(item)
