"""golden evaluation sets + stored eval reports

Revision ID: 0006
Revises: 0005
Create Date: 2026-07-14

"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "golden_items",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "workspace_id",
            sa.Uuid(),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("expected_facts", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column(
            "required_citation_doc_ids",
            JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "forbidden_claims", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")
        ),
        sa.Column("origin", sa.String(20), nullable=False),
        sa.Column("canon", sa.Boolean(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        # Breadcrumb only: golden items snapshot trace content, so the trace
        # retention sweep may null this without loss (CLAUDE.md field notes).
        sa.Column(
            "source_trace_id",
            sa.Uuid(),
            sa.ForeignKey("traces.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "origin IN ('manual', 'canonized_up', 'regression_down')", name="valid_origin"
        ),
        sa.CheckConstraint("status IN ('pending_review', 'active')", name="valid_status"),
        sa.UniqueConstraint("source_trace_id", "origin", name="uq_golden_items_trace_origin"),
    )
    op.create_index("ix_golden_items_workspace_id", "golden_items", ["workspace_id"])

    op.create_table(
        "eval_reports",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "workspace_id",
            sa.Uuid(),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("harness_version", sa.Integer(), nullable=False),
        sa.Column("evaluator_config_hash", sa.String(64), nullable=False),
        sa.Column("overall_score", sa.Float(), nullable=False),
        sa.Column("item_count", sa.Integer(), nullable=False),
        sa.Column("items", JSONB(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index("ix_eval_reports_workspace_id", "eval_reports", ["workspace_id"])


def downgrade() -> None:
    op.drop_index("ix_eval_reports_workspace_id", table_name="eval_reports")
    op.drop_table("eval_reports")
    op.drop_index("ix_golden_items_workspace_id", table_name="golden_items")
    op.drop_table("golden_items")
