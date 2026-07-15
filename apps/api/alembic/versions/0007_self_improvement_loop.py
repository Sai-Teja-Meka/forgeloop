"""self-improvement loop: weakness reports, harness proposals, loop runs

Revision ID: 0007
Revises: 0006
Create Date: 2026-07-15

"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "weakness_reports",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "workspace_id",
            sa.Uuid(),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("harness_version", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        # Snapshots (query text, answer summary, prompt hash, feedback) — the
        # trace ids inside are breadcrumbs; traces are swept by retention.
        sa.Column("exemplars", JSONB(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "kind IN ('retrieval_miss', 'wrong_answer', 'uncited_answer', 'thumbs_down')",
            name="valid_kind",
        ),
    )
    op.create_index("ix_weakness_reports_workspace_id", "weakness_reports", ["workspace_id"])

    op.create_table(
        "harness_proposals",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "workspace_id",
            sa.Uuid(),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "weakness_report_id",
            sa.Uuid(),
            sa.ForeignKey("weakness_reports.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("base_version", sa.Integer(), nullable=False),
        sa.Column("changes", JSONB(), nullable=False),
        sa.Column("rationale", sa.Text(), nullable=False),
        sa.Column("candidate_yaml", sa.Text(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint("status IN ('proposed', 'promoted', 'rejected')", name="valid_status"),
    )
    op.create_index("ix_harness_proposals_workspace_id", "harness_proposals", ["workspace_id"])

    op.create_table(
        "loop_runs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "workspace_id",
            sa.Uuid(),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("incumbent_version", sa.Integer(), nullable=True),
        sa.Column("promoted_version", sa.Integer(), nullable=True),
        sa.Column(
            "weakness_report_id",
            sa.Uuid(),
            sa.ForeignKey("weakness_reports.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "proposal_id",
            sa.Uuid(),
            sa.ForeignKey("harness_proposals.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("evaluator_config_hash", sa.String(64), nullable=True),
        sa.Column("verdict", JSONB(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'running', 'no_weakness', 'no_proposal', 'promoted', "
            "'rejected', 'aborted', 'error')",
            name="valid_status",
        ),
    )
    op.create_index("ix_loop_runs_workspace_id", "loop_runs", ["workspace_id"])


def downgrade() -> None:
    op.drop_index("ix_loop_runs_workspace_id", table_name="loop_runs")
    op.drop_table("loop_runs")
    op.drop_index("ix_harness_proposals_workspace_id", table_name="harness_proposals")
    op.drop_table("harness_proposals")
    op.drop_index("ix_weakness_reports_workspace_id", table_name="weakness_reports")
    op.drop_table("weakness_reports")
