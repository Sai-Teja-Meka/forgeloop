"""harness_versions ledger + active pointer, backfilled from mode templates

Revision ID: 0004
Revises: 0003
Create Date: 2026-07-12

"""

import uuid
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def backfill_harness_v1(connection: sa.Connection) -> None:
    """Seed version 1 for every workspace that predates harnesses.

    Existing workspaces (the dev DB) were created before harness_versions
    existed; each gets v1 verbatim from its mode template — docs_qa for
    workspaces whose mode has no template (legacy test rows). Guarded by
    NOT-EXISTS conditions so re-running against a partially seeded database
    (the test suite's shared dev DB) stays safe.
    """
    from app.modes import available_modes, mode_template_yaml

    modes = available_modes()
    workspaces = connection.execute(
        sa.text(
            "SELECT w.id, w.mode FROM workspaces w WHERE NOT EXISTS ("
            "  SELECT 1 FROM harness_versions hv"
            "  WHERE hv.workspace_id = w.id AND hv.version = 1)"
        )
    ).all()
    for workspace_id, mode in workspaces:
        template = mode if mode in modes else "docs_qa"
        comment = f"backfilled from mode template {template!r}"
        if template != mode:
            comment += f" (workspace mode {mode!r} has no template)"
        connection.execute(
            sa.text(
                "INSERT INTO harness_versions"
                " (id, workspace_id, version, yaml, schema_valid, created_by,"
                "  parent_version, comment)"
                " VALUES (:id, :workspace_id, 1, :yaml, true, 'user', NULL, :comment)"
            ),
            {
                "id": uuid.uuid4(),
                "workspace_id": workspace_id,
                "yaml": mode_template_yaml(template),
                "comment": comment,
            },
        )
    connection.execute(
        sa.text(
            "UPDATE workspaces SET active_harness_version = 1"
            " WHERE active_harness_version IS NULL"
        )
    )


def upgrade() -> None:
    op.create_table(
        "harness_versions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "workspace_id",
            sa.Uuid(),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("yaml", sa.Text(), nullable=False),
        sa.Column("schema_valid", sa.Boolean(), nullable=False),
        sa.Column("created_by", sa.String(16), nullable=False),
        sa.Column("parent_version", sa.Integer(), nullable=True),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint(
            "workspace_id", "version", name="uq_harness_versions_workspace_version"
        ),
        sa.CheckConstraint("created_by IN ('user', 'loop')", name="valid_created_by"),
        sa.CheckConstraint("version >= 1", name="version_positive"),
    )
    op.create_index("ix_harness_versions_workspace_id", "harness_versions", ["workspace_id"])

    op.add_column(
        "workspaces", sa.Column("active_harness_version", sa.Integer(), nullable=True)
    )
    backfill_harness_v1(op.get_bind())
    op.alter_column("workspaces", "active_harness_version", nullable=False)


def downgrade() -> None:
    op.drop_column("workspaces", "active_harness_version")
    op.drop_index("ix_harness_versions_workspace_id", table_name="harness_versions")
    op.drop_table("harness_versions")
