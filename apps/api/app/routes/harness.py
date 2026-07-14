"""Versioned harness API: active config, history, key-level diff, create, activate.

The request model for new versions IS the kernel Harness type, so the schema
whitelist (extra="forbid", bounds, length caps) rejects bad harnesses at the
door with Pydantic's precise error locations. Humans are the only writers for
now — created_by is pinned to "user" until the self-improvement loop lands.
"""

from datetime import datetime

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field

from app.db import SessionDep
from app.harness.diff import HarnessChange, harness_diff
from app.harness.service import (
    HarnessVersionNotFoundError,
    activate_version,
    create_version,
    get_active,
    get_version,
    list_versions,
    parse_harness,
)
from app.kernel.types import Harness
from app.models import HarnessCreator, HarnessVersion, Workspace
from app.tenancy import WorkspaceDep

router = APIRouter(prefix="/workspaces/{workspace_id}/harness", tags=["harness"])


class HarnessVersionOut(BaseModel):
    version: int
    created_by: HarnessCreator
    parent_version: int | None
    comment: str | None
    schema_valid: bool
    active: bool
    created_at: datetime


class HarnessVersionDetailOut(HarnessVersionOut):
    harness: Harness


class HarnessDiffOut(BaseModel):
    from_version: int
    to_version: int
    changes: list[HarnessChange]


class HarnessVersionCreate(BaseModel):
    harness: Harness
    comment: str | None = Field(default=None, max_length=500)


class HarnessActivate(BaseModel):
    version: int = Field(ge=1)


def _out(row: HarnessVersion, workspace: Workspace) -> HarnessVersionOut:
    return HarnessVersionOut(
        version=row.version,
        created_by="loop" if row.created_by == "loop" else "user",
        parent_version=row.parent_version,
        comment=row.comment,
        schema_valid=row.schema_valid,
        active=row.version == workspace.active_harness_version,
        created_at=row.created_at,
    )


def _detail(row: HarnessVersion, workspace: Workspace) -> HarnessVersionDetailOut:
    return HarnessVersionDetailOut(
        **_out(row, workspace).model_dump(), harness=parse_harness(row.yaml)
    )


async def _version_or_404(
    session: SessionDep, workspace: Workspace, version: int
) -> HarnessVersion:
    try:
        return await get_version(session, workspace, version)
    except HarnessVersionNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get("")
async def get_active_harness(
    workspace: WorkspaceDep, session: SessionDep
) -> HarnessVersionDetailOut:
    try:
        row = await get_active(session, workspace)
    except HarnessVersionNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return _detail(row, workspace)


@router.get("/versions")
async def get_history(
    workspace: WorkspaceDep, session: SessionDep
) -> list[HarnessVersionOut]:
    rows = await list_versions(session, workspace)
    return [_out(row, workspace) for row in rows]


@router.get("/versions/{version}")
async def get_one_version(
    version: int, workspace: WorkspaceDep, session: SessionDep
) -> HarnessVersionDetailOut:
    row = await _version_or_404(session, workspace, version)
    return _detail(row, workspace)


@router.get("/diff")
async def diff_versions(
    from_version: int,
    to_version: int,
    workspace: WorkspaceDep,
    session: SessionDep,
) -> HarnessDiffOut:
    """Key-level diff (never a text diff) between any two versions."""
    from_row = await _version_or_404(session, workspace, from_version)
    to_row = await _version_or_404(session, workspace, to_version)
    return HarnessDiffOut(
        from_version=from_row.version,
        to_version=to_row.version,
        changes=harness_diff(parse_harness(from_row.yaml), parse_harness(to_row.yaml)),
    )


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_harness_version(
    body: HarnessVersionCreate, workspace: WorkspaceDep, session: SessionDep
) -> HarnessVersionDetailOut:
    """Append the next version (human path). Activation is a separate, explicit step."""
    row = await create_version(
        session, workspace, body.harness, created_by="user", comment=body.comment
    )
    return _detail(row, workspace)


@router.post("/activate")
async def activate_harness_version(
    body: HarnessActivate, workspace: WorkspaceDep, session: SessionDep
) -> HarnessVersionDetailOut:
    """Move the active pointer; pointing at an older version IS the rollback."""
    try:
        row = await activate_version(session, workspace, body.version)
    except HarnessVersionNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return _detail(row, workspace)
