"""review queue: pending_review proposals, queued_for_human loop runs

The kernel gate now returns a promotion tier; passing runs whose diff is not
knob-only park their proposal for a human. Widens the two status check
constraints (0007 is merged and stays untouched).

Revision ID: 0008
Revises: 0007
Create Date: 2026-07-17

"""

from collections.abc import Sequence

from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint("valid_status", "harness_proposals", type_="check")
    op.create_check_constraint(
        "valid_status",
        "harness_proposals",
        "status IN ('proposed', 'pending_review', 'promoted', 'rejected')",
    )
    op.drop_constraint("valid_status", "loop_runs", type_="check")
    op.create_check_constraint(
        "valid_status",
        "loop_runs",
        "status IN ('pending', 'running', 'no_weakness', 'no_proposal', 'promoted', "
        "'queued_for_human', 'rejected', 'aborted', 'error')",
    )


def downgrade() -> None:
    op.drop_constraint("valid_status", "loop_runs", type_="check")
    op.create_check_constraint(
        "valid_status",
        "loop_runs",
        "status IN ('pending', 'running', 'no_weakness', 'no_proposal', 'promoted', "
        "'rejected', 'aborted', 'error')",
    )
    op.drop_constraint("valid_status", "harness_proposals", type_="check")
    op.create_check_constraint(
        "valid_status",
        "harness_proposals",
        "status IN ('proposed', 'promoted', 'rejected')",
    )
