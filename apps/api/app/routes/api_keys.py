"""Workspace API keys: create (secret shown once), list, revoke.

Management is human-auth only by construction — these route names are not in
auth.API_KEY_ROUTE_NAMES, so a key can never mint or revoke keys.
"""

import hashlib
import secrets
import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.auth import API_KEY_TOKEN_PREFIX, CurrentUserDep
from app.db import SessionDep
from app.models import ApiKey
from app.tenancy import WorkspaceDep

router = APIRouter(prefix="/workspaces/{workspace_id}/api-keys", tags=["api-keys"])

MAX_KEYS_PER_WORKSPACE = 20


class ApiKeyIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class ApiKeyOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    prefix: str
    created_at: datetime
    revoked_at: datetime | None


class ApiKeyCreatedOut(ApiKeyOut):
    # The full secret, returned exactly once; only its sha256 is stored.
    key: str


def mint_key() -> tuple[str, str, str]:
    """(full_key, prefix, sha256) — flk_ + 40 hex, first 8 hex identify it."""
    body = secrets.token_hex(20)
    full = f"{API_KEY_TOKEN_PREFIX}{body}"
    prefix = full[: len(API_KEY_TOKEN_PREFIX) + 8]
    return full, prefix, hashlib.sha256(full.encode()).hexdigest()


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_api_key(
    body: ApiKeyIn, workspace: WorkspaceDep, user: CurrentUserDep, session: SessionDep
) -> ApiKeyCreatedOut:
    existing = (
        await session.execute(select(ApiKey).where(ApiKey.workspace_id == workspace.id))
    ).scalars()
    if sum(1 for row in existing if row.revoked_at is None) >= MAX_KEYS_PER_WORKSPACE:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail=f"Workspace already has {MAX_KEYS_PER_WORKSPACE} active keys",
        )
    full, prefix, key_hash = mint_key()
    row = ApiKey(
        workspace_id=workspace.id,
        org_id=workspace.org_id,
        name=body.name,
        prefix=prefix,
        key_hash=key_hash,
        created_by=user.user_id,
    )
    session.add(row)
    await session.flush()
    return ApiKeyCreatedOut(**ApiKeyOut.model_validate(row).model_dump(), key=full)


@router.get("")
async def list_api_keys(workspace: WorkspaceDep, session: SessionDep) -> list[ApiKeyOut]:
    rows = (
        await session.execute(
            select(ApiKey)
            .where(ApiKey.workspace_id == workspace.id)
            .order_by(ApiKey.created_at.desc(), ApiKey.id)
        )
    ).scalars()
    return [ApiKeyOut.model_validate(row) for row in rows]


@router.delete("/{key_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_api_key(
    key_id: uuid.UUID, workspace: WorkspaceDep, session: SessionDep
) -> None:
    """Revocation, not deletion: the row stays as an audit trail."""
    row = (
        await session.execute(
            select(ApiKey).where(ApiKey.id == key_id, ApiKey.workspace_id == workspace.id)
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="API key not found")
    if row.revoked_at is None:
        row.revoked_at = datetime.now(UTC)
        await session.flush()
