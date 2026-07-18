"""Org-scoped workspace CRUD."""

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select

from app.auth import CurrentUserDep
from app.billing.entitlements import Entitled, require_entitlement
from app.db import SessionDep
from app.harness.service import seed_harness_v1
from app.models import Workspace
from app.modes import available_modes
from app.tenancy import WorkspaceDep

router = APIRouter(prefix="/workspaces", tags=["workspaces"])


class WorkspaceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    mode: str = Field(default="docs_qa", min_length=1, max_length=50)

    @field_validator("mode")
    @classmethod
    def _mode_must_have_a_template(cls, value: str) -> str:
        if value not in available_modes():
            raise ValueError(
                f"unknown mode {value!r}; available: {', '.join(sorted(available_modes()))}"
            )
        return value


class WorkspaceRename(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class WorkspaceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    org_id: str
    name: str
    mode: str
    active_harness_version: int
    created_at: datetime


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_workspace(
    body: WorkspaceCreate,
    user: CurrentUserDep,
    session: SessionDep,
    # Org-scoped: there is no workspace in this path yet to 404 on.
    entitled: Annotated[
        Entitled, Depends(require_entitlement("create_workspace", scope="org"))
    ],
) -> WorkspaceOut:
    workspace = Workspace(org_id=user.org_id, name=body.name, mode=body.mode)
    session.add(workspace)
    await session.flush()
    await seed_harness_v1(session, workspace)
    return WorkspaceOut.model_validate(workspace)


@router.get("")
async def list_workspaces(user: CurrentUserDep, session: SessionDep) -> list[WorkspaceOut]:
    stmt = (
        select(Workspace)
        .where(Workspace.org_id == user.org_id)
        .order_by(Workspace.created_at, Workspace.id)
    )
    workspaces = (await session.execute(stmt)).scalars().all()
    return [WorkspaceOut.model_validate(w) for w in workspaces]


@router.get("/{workspace_id}")
async def get_workspace(workspace: WorkspaceDep) -> WorkspaceOut:
    return WorkspaceOut.model_validate(workspace)


@router.patch("/{workspace_id}")
async def rename_workspace(
    body: WorkspaceRename, workspace: WorkspaceDep, session: SessionDep
) -> WorkspaceOut:
    workspace.name = body.name
    await session.flush()
    return WorkspaceOut.model_validate(workspace)


@router.delete("/{workspace_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_workspace(workspace: WorkspaceDep, session: SessionDep) -> None:
    await session.delete(workspace)
    await session.flush()
