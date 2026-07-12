"""Migration 0004's backfill: workspaces that predate harnesses get v1 rows.

The migration itself ran before any workspace existed on fresh databases, so
this exercises its backfill helper directly against workspaces created without
harness rows (the pre-Prompt-4 dev-DB state).
"""

import importlib.util
import uuid
from pathlib import Path
from types import ModuleType

import yaml
from sqlalchemy import Connection, select

from app.db import get_engine, get_sessionmaker
from app.models import HarnessVersion, Organization, Workspace
from app.modes import mode_template_yaml

MIGRATION = Path(__file__).parents[1] / "alembic" / "versions" / "0004_harness_versions.py"


def _load_migration() -> ModuleType:
    spec = importlib.util.spec_from_file_location("migration_0004", MIGRATION)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def _legacy_workspace(mode: str) -> uuid.UUID:
    """A workspace row with no harness_versions rows — the pre-0004 state."""
    async with get_sessionmaker()() as session:
        org_id = f"org_{uuid.uuid4().hex[:12]}"
        session.add(Organization(id=org_id))
        workspace = Workspace(org_id=org_id, name="legacy", mode=mode)
        session.add(workspace)
        await session.commit()
        return workspace.id


async def _v1_row(workspace_id: uuid.UUID) -> HarnessVersion:
    async with get_sessionmaker()() as session:
        return (
            await session.execute(
                select(HarnessVersion).where(
                    HarnessVersion.workspace_id == workspace_id,
                    HarnessVersion.version == 1,
                )
            )
        ).scalar_one()


async def _run_backfill() -> None:
    migration = _load_migration()

    def run(connection: Connection) -> None:
        migration.backfill_harness_v1(connection)

    async with get_engine().begin() as connection:
        await connection.run_sync(run)


async def test_backfill_seeds_v1_from_the_workspace_mode_template() -> None:
    workspace_id = await _legacy_workspace("knowledge_base")
    await _run_backfill()

    row = await _v1_row(workspace_id)
    assert row.yaml == mode_template_yaml("knowledge_base")
    assert row.created_by == "user"
    assert row.schema_valid is True
    assert row.parent_version is None
    assert row.comment is not None and "knowledge_base" in row.comment
    # The stored yaml parses into a valid kernel Harness.
    assert yaml.safe_load(row.yaml)["retrieval"]["top_k"] >= 1


async def test_backfill_falls_back_to_docs_qa_for_unknown_modes() -> None:
    workspace_id = await _legacy_workspace("ghost_mode")
    await _run_backfill()

    row = await _v1_row(workspace_id)
    assert row.yaml == mode_template_yaml("docs_qa")
    assert row.comment is not None and "ghost_mode" in row.comment


async def test_backfill_is_idempotent_and_leaves_existing_rows_alone() -> None:
    workspace_id = await _legacy_workspace("docs_qa")
    await _run_backfill()
    first = await _v1_row(workspace_id)
    await _run_backfill()  # must not violate uq_harness_versions_workspace_version
    second = await _v1_row(workspace_id)
    assert first.id == second.id
