"""arq entrypoint for the self-improvement loop.

The API enqueues "run_loop" with a committed loop_runs row id; the worker
executes the full mine -> propose -> arena -> gate pass with real adapters.
Bulk replays live here, off the request path, by design.
"""

import uuid
from typing import Any

import structlog
from sqlalchemy import select

from app.billing.entitlements import increment_usage
from app.db import get_sessionmaker
from app.kernel import ChatProvider, ProviderName
from app.models import LoopRun, OrgBilling, Workspace
from app.providers.factory import create_provider
from app.selfharness.loop import execute_loop_run
from app.settings import get_settings

log = structlog.get_logger()


async def run_loop(ctx: dict[str, Any], loop_run_id: str) -> str:
    """arq task: one end-to-end loop pass. Outcomes land on the run row;
    execute_loop_run never raises (a retry could double-promote)."""
    settings = get_settings()

    def provider_factory(name: ProviderName) -> ChatProvider:
        return create_provider(name, settings)

    # Lazy import: fastembed pulls onnxruntime; only the worker pays for it.
    from app.adapters.embedder import FastembedEmbedder

    async with get_sessionmaker()() as session:
        await execute_loop_run(
            uuid.UUID(loop_run_id),
            session=session,
            embedder=FastembedEmbedder(),
            provider_factory=provider_factory,
            judge=create_provider(settings.judge_provider, settings),
        )
    return loop_run_id


async def schedule_free_loops(ctx: dict[str, Any]) -> str:
    """arq weekly cron: the free plan's loop. One pending run per free-org
    workspace (skipping any with a run already in flight), then each executes
    in sequence on this worker."""
    started: list[uuid.UUID] = []
    async with get_sessionmaker()() as session:
        paid_orgs = select(OrgBilling.org_id).where(
            OrgBilling.plan != "free", OrgBilling.status != "canceled"
        )
        workspaces = (
            (await session.execute(select(Workspace).where(Workspace.org_id.not_in(paid_orgs))))
            .scalars()
            .all()
        )
        for workspace in workspaces:
            in_flight = (
                await session.execute(
                    select(LoopRun.id).where(
                        LoopRun.workspace_id == workspace.id,
                        LoopRun.status.in_(("pending", "running")),
                    )
                )
            ).first()
            if in_flight is not None:
                continue
            run = LoopRun(workspace_id=workspace.id, status="pending")
            session.add(run)
            await increment_usage(session, workspace.org_id, "loop_runs")
            await session.flush()
            started.append(run.id)
        await session.commit()
    for run_id in started:
        await run_loop(ctx, str(run_id))
    log.info("loop.weekly_free_sweep", started=len(started))
    return f"started {len(started)}"
