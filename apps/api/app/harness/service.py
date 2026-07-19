"""Harness version ledger operations.

Rows are immutable — creation appends, activation moves the workspace's
pointer. Nothing here ever updates or deletes a harness_versions row.
"""

import yaml as pyyaml
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.kernel.types import Harness
from app.models import HarnessCreator, HarnessVersion, Workspace
from app.modes import mode_template_yaml

MAX_COMMENT_LENGTH = 500


class HarnessVersionNotFoundError(LookupError):
    """The workspace has no harness row at the requested version."""


def parse_harness(yaml_text: str) -> Harness:
    return Harness.model_validate(pyyaml.safe_load(yaml_text))


def dump_harness(harness: Harness) -> str:
    # sort_keys=False keeps the kernel field order (chunking, retrieval,
    # query, prompt, generation) so stored yaml reads like the templates.
    return pyyaml.safe_dump(harness.model_dump(), sort_keys=False, allow_unicode=True)


async def seed_harness_v1(session: AsyncSession, workspace: Workspace) -> HarnessVersion:
    """Version 1, verbatim from the workspace's mode template."""
    row = HarnessVersion(
        workspace_id=workspace.id,
        version=1,
        yaml=mode_template_yaml(workspace.mode),
        schema_valid=True,
        created_by="user",
        parent_version=None,
        comment=f"seeded from mode template {workspace.mode!r}",
    )
    session.add(row)
    workspace.active_harness_version = 1
    await session.flush()
    return row


async def get_version(session: AsyncSession, workspace: Workspace, version: int) -> HarnessVersion:
    stmt = select(HarnessVersion).where(
        HarnessVersion.workspace_id == workspace.id, HarnessVersion.version == version
    )
    row = (await session.execute(stmt)).scalar_one_or_none()
    if row is None:
        raise HarnessVersionNotFoundError(f"workspace has no harness version {version}")
    return row


async def get_active(session: AsyncSession, workspace: Workspace) -> HarnessVersion:
    return await get_version(session, workspace, workspace.active_harness_version)


async def load_active_harness(session: AsyncSession, workspace: Workspace) -> tuple[Harness, int]:
    """The parsed harness the pipeline must run, plus its version number."""
    row = await get_active(session, workspace)
    return parse_harness(row.yaml), row.version


def apply_settings_overrides(harness: Harness) -> Harness:
    """Optional global provider/model overrides from the environment.

    Shared by the query route and the evaluator so evaluation always measures
    the configuration real queries actually run under.

    Deliberately re-VALIDATES rather than model_copy(update=...): copies skip
    validation, which would let an env-supplied value bypass the whitelist's
    bounds (e.g. a model string longer than the schema cap). The effective
    harness must satisfy the same law the stored one does.
    """
    from app.settings import get_settings

    settings = get_settings()
    updates: dict[str, str] = {}
    if settings.llm_provider is not None:
        updates["provider"] = settings.llm_provider
    if settings.llm_model is not None:
        updates["model"] = settings.llm_model
    if not updates:
        return harness
    generation = harness.generation.model_dump()
    generation.update(updates)
    return Harness.model_validate({**harness.model_dump(), "generation": generation})


async def list_versions(session: AsyncSession, workspace: Workspace) -> list[HarnessVersion]:
    stmt = (
        select(HarnessVersion)
        .where(HarnessVersion.workspace_id == workspace.id)
        .order_by(HarnessVersion.version.desc())
    )
    return list((await session.execute(stmt)).scalars().all())


async def create_version(
    session: AsyncSession,
    workspace: Workspace,
    harness: Harness,
    *,
    created_by: HarnessCreator,
    comment: str | None,
) -> HarnessVersion:
    """Append the next version. Does NOT activate it — activation is explicit."""
    current_max = (
        await session.execute(
            select(func.max(HarnessVersion.version)).where(
                HarnessVersion.workspace_id == workspace.id
            )
        )
    ).scalar_one()
    row = HarnessVersion(
        workspace_id=workspace.id,
        version=(current_max or 0) + 1,
        yaml=dump_harness(harness),
        schema_valid=True,
        created_by=created_by,
        parent_version=workspace.active_harness_version,
        comment=comment,
    )
    session.add(row)
    await session.flush()
    return row


async def activate_version(
    session: AsyncSession, workspace: Workspace, version: int
) -> HarnessVersion:
    """Move the active pointer (activation and rollback are the same move)."""
    row = await get_version(session, workspace, version)
    workspace.active_harness_version = row.version
    await session.flush()
    return row
