"""The self-improvement loop API: trigger runs, browse their artifacts.

POST /workspaces/{id}/loop/run enqueues one mine -> propose -> arena -> gate
pass onto the worker (bulk replays never run on the request path) and returns
the pending run row for polling. Everything else is read-only history.
"""

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from app.billing.entitlements import Entitled, increment_usage, require_entitlement
from app.db import SessionDep
from app.deps import EnqueuerDep
from app.harness.service import (
    HarnessVersionNotFoundError,
    activate_version,
    create_version,
    get_active,
    parse_harness,
)
from app.models import HarnessProposal, LoopRun, WeaknessReport
from app.obs import COUNTER_LOOP_RUNS_STARTED, incr_counter
from app.ratelimit import rate_limit
from app.tenancy import WorkspaceDep

router = APIRouter(prefix="/workspaces/{workspace_id}", tags=["loop"])


class LoopRunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    status: str
    incumbent_version: int | None
    promoted_version: int | None
    weakness_report_id: uuid.UUID | None
    proposal_id: uuid.UUID | None
    evaluator_config_hash: str | None
    verdict: dict[str, Any] | None
    error: str | None
    created_at: datetime
    updated_at: datetime


class WeaknessReportOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    harness_version: int
    kind: str
    summary: str
    exemplars: list[dict[str, Any]]
    created_at: datetime


class ProposalOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    weakness_report_id: uuid.UUID | None
    base_version: int
    changes: list[dict[str, Any]]
    rationale: str
    candidate_yaml: str
    status: str
    created_at: datetime
    updated_at: datetime


@router.post("/loop/run", status_code=status.HTTP_202_ACCEPTED)
async def start_loop_run(
    workspace: WorkspaceDep,
    session: SessionDep,
    queue: EnqueuerDep,
    # Free gets the weekly scheduled run only; on-demand is a paid feature.
    entitled: Annotated[Entitled, Depends(require_entitlement("on_demand_loop"))],
    rate_limited: Annotated[None, Depends(rate_limit("loop_run"))],
) -> LoopRunOut:
    try:
        await get_active(session, workspace)
    except HarnessVersionNotFoundError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    running = (
        await session.execute(
            select(LoopRun.id).where(
                LoopRun.workspace_id == workspace.id, LoopRun.status.in_(("pending", "running"))
            )
        )
    ).first()
    if running is not None:
        raise HTTPException(
            status.HTTP_409_CONFLICT, detail="A loop run is already in progress for this workspace"
        )
    run = LoopRun(workspace_id=workspace.id, status="pending")
    session.add(run)
    await increment_usage(session, entitled.org_id, "loop_runs")
    await incr_counter(COUNTER_LOOP_RUNS_STARTED)
    await session.flush()
    # Deliberate commit BEFORE enqueue (the session dep normally commits at
    # request end): the worker may pick the job up within milliseconds and
    # must see the row. Do not "clean this up" to flush-only.
    await session.commit()
    await queue.enqueue("run_loop", str(run.id))
    return LoopRunOut.model_validate(run)


@router.get("/loop/runs")
async def list_loop_runs(workspace: WorkspaceDep, session: SessionDep) -> list[LoopRunOut]:
    """Newest first."""
    rows = (
        await session.execute(
            select(LoopRun)
            .where(LoopRun.workspace_id == workspace.id)
            .order_by(LoopRun.created_at.desc(), LoopRun.id)
        )
    ).scalars()
    return [LoopRunOut.model_validate(row) for row in rows]


@router.get("/loop/runs/{run_id}")
async def get_loop_run(
    run_id: uuid.UUID, workspace: WorkspaceDep, session: SessionDep
) -> LoopRunOut:
    row = (
        await session.execute(
            select(LoopRun).where(LoopRun.id == run_id, LoopRun.workspace_id == workspace.id)
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Loop run not found")
    return LoopRunOut.model_validate(row)


@router.get("/weakness-reports")
async def list_weakness_reports(
    workspace: WorkspaceDep, session: SessionDep
) -> list[WeaknessReportOut]:
    """Newest first."""
    rows = (
        await session.execute(
            select(WeaknessReport)
            .where(WeaknessReport.workspace_id == workspace.id)
            .order_by(WeaknessReport.created_at.desc(), WeaknessReport.id)
        )
    ).scalars()
    return [WeaknessReportOut.model_validate(row) for row in rows]


@router.get("/weakness-reports/{report_id}")
async def get_weakness_report(
    report_id: uuid.UUID, workspace: WorkspaceDep, session: SessionDep
) -> WeaknessReportOut:
    row = (
        await session.execute(
            select(WeaknessReport).where(
                WeaknessReport.id == report_id, WeaknessReport.workspace_id == workspace.id
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Weakness report not found")
    return WeaknessReportOut.model_validate(row)


@router.get("/proposals")
async def list_proposals(workspace: WorkspaceDep, session: SessionDep) -> list[ProposalOut]:
    """Newest first."""
    rows = (
        await session.execute(
            select(HarnessProposal)
            .where(HarnessProposal.workspace_id == workspace.id)
            .order_by(HarnessProposal.created_at.desc(), HarnessProposal.id)
        )
    ).scalars()
    return [ProposalOut.model_validate(row) for row in rows]


async def _proposal_or_404(
    session: SessionDep, workspace_id: uuid.UUID, proposal_id: uuid.UUID
) -> HarnessProposal:
    row = (
        await session.execute(
            select(HarnessProposal).where(
                HarnessProposal.id == proposal_id, HarnessProposal.workspace_id == workspace_id
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Proposal not found")
    return row


@router.get("/proposals/{proposal_id}")
async def get_proposal(
    proposal_id: uuid.UUID, workspace: WorkspaceDep, session: SessionDep
) -> ProposalOut:
    return ProposalOut.model_validate(await _proposal_or_404(session, workspace.id, proposal_id))


@router.post("/proposals/{proposal_id}/approve")
async def approve_proposal(
    proposal_id: uuid.UUID,
    workspace: WorkspaceDep,
    session: SessionDep,
    entitled: Annotated[Entitled, Depends(require_entitlement("review_proposals"))],
) -> ProposalOut:
    """Consume the review queue: land a gate-passed, human-tier proposal.

    The arena already validated it; the human is the second gate, not a
    second arena. Landing is the standard ledger move - append a version,
    move the pointer - so rollback stays one click.
    """
    row = await _proposal_or_404(session, workspace.id, proposal_id)
    if row.status != "pending_review":
        raise HTTPException(
            status.HTTP_409_CONFLICT, detail="Only a pending_review proposal can be approved"
        )
    if workspace.active_harness_version != row.base_version:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail="The workspace moved on since this proposal was validated "
            f"(active v{workspace.active_harness_version}, proposal based on "
            f"v{row.base_version}); re-run the loop",
        )
    version_row = await create_version(
        session,
        workspace,
        parse_harness(row.candidate_yaml),
        created_by="loop",
        comment=f"human-approved loop proposal {row.id}: {row.rationale}"[:500],
    )
    await activate_version(session, workspace, version_row.version)
    row.status = "promoted"
    await session.flush()
    await session.refresh(row)
    return ProposalOut.model_validate(row)


@router.post("/proposals/{proposal_id}/reject")
async def reject_proposal(
    proposal_id: uuid.UUID,
    workspace: WorkspaceDep,
    session: SessionDep,
    entitled: Annotated[Entitled, Depends(require_entitlement("review_proposals"))],
) -> ProposalOut:
    row = await _proposal_or_404(session, workspace.id, proposal_id)
    if row.status != "pending_review":
        raise HTTPException(
            status.HTTP_409_CONFLICT, detail="Only a pending_review proposal can be rejected"
        )
    row.status = "rejected"
    await session.flush()
    await session.refresh(row)
    return ProposalOut.model_validate(row)
