"""Tenancy enforcement helpers."""

import uuid
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import select

from app.auth import CurrentUserDep
from app.db import SessionDep
from app.models import Workspace


async def require_workspace(
    workspace_id: uuid.UUID,
    request: Request,
    user: CurrentUserDep,
    session: SessionDep,
) -> Workspace:
    """Resolve a workspace the caller's org owns, or 404.

    Deliberately 404 (not 403) when the workspace belongs to another org, so
    existence is never leaked across tenants: "not yours" and "not there" must
    be indistinguishable. An API key narrows further: it is pinned to ONE
    workspace, and any other workspace in the same org is 404 too.
    """
    stmt = select(Workspace).where(
        Workspace.id == workspace_id, Workspace.org_id == user.org_id
    )
    workspace = (await session.execute(stmt)).scalar_one_or_none()
    if workspace is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found")
    pinned = getattr(request.state, "api_key_workspace_id", None)
    if pinned is not None and pinned != workspace.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found")
    return workspace


WorkspaceDep = Annotated[Workspace, Depends(require_workspace)]
